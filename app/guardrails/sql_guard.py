"""SQL guardrail for agent-issued queries.

Defence in depth:
1. single statement only, must start with SELECT / WITH,
2. no write / DDL / pragma / attach keywords, no comments,
3. every referenced table must be on the calling agent's read allow-list,
4. a row LIMIT is enforced,
5. executed on a read-only connection (SQLite ``mode=ro`` / PostgreSQL read-only transaction
   + statement timeout, optionally a SELECT-only login), so the engine itself refuses writes.
"""
from __future__ import annotations

import re

from .. import config, db
from . import audit
from .identity import current, current_run

FORBIDDEN = re.compile(
    r"\b(insert|update|delete|drop|alter|create|replace|attach|detach|vacuum|reindex|grant|revoke|truncate"
    r"|load_extension|copy|call|do|lock|listen|notify|set|reset|dblink\w*|set_config|current_setting)\b"
    r"|\bpragma\w*|\bsqlite_\w+|\bpg_\w+|\blo_\w+|\binformation_schema\b",
    re.I)
TABLE_REF = re.compile(r"\b(?:from|join)\s+([A-Za-z_][A-Za-z0-9_]*)", re.I)

# Agents never see raw customer PII: they query a masked view instead of `customers`.
_MASKED_SELECT = ("SELECT customer_id, substr(full_name,1,1) || '***' AS name_masked, region, segment "
                  "FROM customers")


class SQLGuardError(Exception):
    pass


def ensure_views() -> None:
    with db.session() as conn:
        verb = "CREATE OR REPLACE VIEW" if conn.pg else "CREATE VIEW IF NOT EXISTS"
        conn.execute(f"{verb} customers_masked AS {_MASKED_SELECT}")


def validate(query: str, allowed_tables: set[str], limit: int | None = None) -> str:
    q = (query or "").strip().rstrip(";").strip()
    limit = limit or config.SQL_ROW_LIMIT
    if not q:
        raise SQLGuardError("empty query")
    if ";" in q:
        raise SQLGuardError("multiple statements are not allowed")
    if "--" in q or "/*" in q:
        raise SQLGuardError("SQL comments are not allowed")
    if not re.match(r"^(select|with)\b", q, re.I):
        raise SQLGuardError("only SELECT queries are allowed")
    if FORBIDDEN.search(q):
        raise SQLGuardError("write/DDL keyword detected")
    tables = {t.lower() for t in TABLE_REF.findall(q)}
    ctes = {c.lower() for c in re.findall(r"\b([A-Za-z_][A-Za-z0-9_]*)\s+as\s*\(", q, re.I)}
    illegal = tables - ctes - {t.lower() for t in allowed_tables}
    if illegal:
        raise SQLGuardError(f"table(s) not permitted: {', '.join(sorted(illegal))}")
    if not re.search(r"\blimit\s+\d+\s*$", q, re.I):
        q = f"SELECT * FROM ({q}) AS guarded_subquery LIMIT {limit}"
    return q


def run_readonly(query: str, params: tuple = ()) -> list[dict]:
    ident = current()
    allowed = {p.split(":", 1)[1] for p in ident.permissions if p.startswith("read:")}
    try:
        safe = validate(query, allowed)
    except SQLGuardError as e:
        audit.log_guardrail("sql", "critical", ident.agent_id, f"{e}: {query[:200]}", "blocked", current_run())
        raise
    conn = db.connect_ro()
    try:
        return db.rows(conn, safe, params)
    finally:
        conn.close()

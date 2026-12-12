"""SQL persistence layer - SQLite (local / Colab / tests) or PostgreSQL (OCI Database
with PostgreSQL in production).

Selection:
* ``DATABASE_URL=postgresql://user:pass@host:5432/bizops``  -> PostgreSQL (psycopg 3)
* unset                                                    -> SQLite file at ``BIZOPS_DB_PATH``

Application code writes portable SQL with ``?`` placeholders; the ``Conn`` wrapper
translates for PostgreSQL, returns rows as plain dicts (Decimal -> float) and offers
``insert()`` that returns the new primary key on both engines.

Two kinds of connection are exposed:
* ``connect()``     - read/write, used by platform services,
* ``connect_ro()``  - read-only at the engine level (SQLite ``mode=ro`` / PostgreSQL
                       ``default_transaction_read_only`` + statement timeout), used for
                       agent-issued analytics so the database itself refuses writes.
"""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any, Iterable, Iterator

from . import config

SCHEMA_SQLITE = config.BASE_DIR / "sql" / "schema.sql"
SCHEMA_POSTGRES = config.BASE_DIR / "sql" / "schema_postgres.sql"

ALL_TABLES = ["outbound_messages", "guardrail_events", "agent_task_logs", "agents", "service_enquiries", "reports",
              "customer_feedback", "sales_transactions", "products", "customers"]


def utcnow() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def dialect() -> str:
    url = config.DATABASE_URL
    return "postgres" if url.startswith(("postgres://", "postgresql://")) else "sqlite"


def is_postgres() -> bool:
    return dialect() == "postgres"


def _db_path() -> Path:
    # Re-read at call time so tests can point at a temp DB via config patching.
    return Path(config.DB_PATH)


def _clean(v: Any) -> Any:
    return float(v) if isinstance(v, Decimal) else v


def _row(r) -> dict | None:
    if r is None:
        return None
    return {k: _clean(v) for k, v in (r.items() if isinstance(r, dict) else dict(r).items())}


class Cursor:
    def __init__(self, cur, lastrowid=None):
        self._cur = cur
        self.lastrowid = lastrowid

    def fetchone(self) -> dict | None:
        return _row(self._cur.fetchone())

    def fetchall(self) -> list[dict]:
        return [_row(r) for r in self._cur.fetchall()]


class Conn:
    """Thin, engine-agnostic connection wrapper."""

    def __init__(self, raw, pg: bool):
        self.raw, self.pg = raw, pg

    def _sql(self, sql: str, has_params: bool) -> str:
        if self.pg and has_params:
            return sql.replace("%", "%%").replace("?", "%s")
        return sql

    def execute(self, sql: str, params: tuple | list | None = None) -> Cursor:
        params = tuple(params) if params else None
        cur = self.raw.execute(self._sql(sql, bool(params)), params) if params else self.raw.execute(sql)
        return Cursor(cur, None if self.pg else cur.lastrowid)

    def executemany(self, sql: str, seq: Iterable) -> None:
        if self.pg:
            with self.raw.cursor() as c:
                c.executemany(self._sql(sql, True), list(seq))
        else:
            self.raw.executemany(sql, seq)

    def insert(self, sql: str, params: tuple, pk: str) -> int:
        """INSERT and return the generated primary key on either engine."""
        if self.pg:
            return self.raw.execute(self._sql(sql.rstrip().rstrip(";") + f" RETURNING {pk}", True),
                                    tuple(params)).fetchone()[pk]
        return self.raw.execute(sql, params).lastrowid

    def executescript(self, script: str) -> None:
        if self.pg:
            self.raw.execute(script)
        else:
            self.raw.executescript(script)

    def commit(self):
        self.raw.commit()

    def rollback(self):
        self.raw.rollback()

    def close(self):
        self.raw.close()


def _pg_connect(read_only: bool = False):
    import psycopg
    from psycopg.rows import dict_row
    opts = "-c default_transaction_read_only=on -c statement_timeout=5000" if read_only else None
    url = (config.DATABASE_URL_READONLY or config.DATABASE_URL) if read_only else config.DATABASE_URL
    return psycopg.connect(url, row_factory=dict_row, options=opts, connect_timeout=10, client_encoding="utf8")


def connect() -> Conn:
    if is_postgres():
        return Conn(_pg_connect(), True)
    path = _db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = sqlite3.connect(path, check_same_thread=False, timeout=10)
    raw.row_factory = sqlite3.Row
    raw.execute("PRAGMA foreign_keys = ON")
    raw.execute("PRAGMA journal_mode = WAL")
    return Conn(raw, False)


def connect_ro() -> Conn:
    if is_postgres():
        return Conn(_pg_connect(read_only=True), True)
    raw = sqlite3.connect(f"file:{_db_path().as_posix()}?mode=ro", uri=True, check_same_thread=False, timeout=10)
    raw.row_factory = sqlite3.Row
    return Conn(raw, False)


@contextmanager
def session() -> Iterator[Conn]:
    conn = connect()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_schema() -> None:
    with session() as conn:
        conn.executescript((SCHEMA_POSTGRES if conn.pg else SCHEMA_SQLITE).read_text())


def reset_schema() -> None:
    """Drop everything (used by demo re-seeding and tests)."""
    if is_postgres():
        with session() as conn:
            conn.execute("DROP VIEW IF EXISTS customers_masked")
            conn.execute("DROP TABLE IF EXISTS " + ", ".join(ALL_TABLES) + " CASCADE")
        return
    p = _db_path()
    for f in (p, p.with_name(p.name + "-wal"), p.with_name(p.name + "-shm")):
        if f.exists():
            f.unlink()


@contextmanager
def setup_lock(key: int = 4_242_001) -> Iterator[None]:
    """Cross-process exclusive lock for schema/seed work, so several API workers, replicas
    or Jobs starting together never initialise the database concurrently.
    SQLite: flock on a sibling .lock file. PostgreSQL: session-level advisory lock."""
    if is_postgres():
        conn = connect()
        try:
            conn.execute("SELECT pg_advisory_lock(?)", (key,))
            conn.commit()
            yield
        finally:
            try:
                conn.execute("SELECT pg_advisory_unlock(?)", (key,))
                conn.commit()
            finally:
                conn.close()
        return
    import fcntl
    path = _db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path.with_name(path.name + ".lock"), "w") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(fh, fcntl.LOCK_UN)


def ping() -> bool:
    try:
        with session() as conn:
            return scalar(conn, "SELECT 1") == 1
    except Exception:
        return False


def rows(conn: Conn, sql: str, params: tuple | list = ()) -> list[dict]:
    return conn.execute(sql, params).fetchall()


def scalar(conn: Conn, sql: str, params: tuple | list = ()):
    r = conn.execute(sql, params).fetchone()
    return None if r is None else next(iter(r.values()))

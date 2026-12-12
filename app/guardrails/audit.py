"""Audit trail: agent task logs and guardrail events, persisted to SQL."""
from __future__ import annotations

import json

from .. import db


def _short(v, n: int = 400) -> str | None:
    if v is None:
        return None
    s = v if isinstance(v, str) else json.dumps(v, default=str)
    return s if len(s) <= n else s[: n - 3] + "..."


def log_task(run_id: str, workflow: str, agent_id: str, task_name: str, action: str,
             outcome: str = "success", input_summary=None, output_summary=None,
             duration_ms: int | None = None, signature: str | None = None) -> None:
    with db.session() as conn:
        conn.execute(
            """INSERT INTO agent_task_logs (run_id, workflow, agent_id, task_name, action, input_summary,
               output_summary, outcome, duration_ms, signature, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
            (run_id, workflow, agent_id, task_name, action, _short(input_summary), _short(output_summary),
             outcome, duration_ms, signature, db.utcnow()))


def log_guardrail(guardrail: str, severity: str, actor: str, detail, action_taken: str,
                  run_id: str | None = None) -> None:
    with db.session() as conn:
        conn.execute(
            """INSERT INTO guardrail_events (run_id, guardrail, severity, actor, detail, action_taken, created_at)
               VALUES (?,?,?,?,?,?,?)""",
            (run_id, guardrail, severity, actor, _short(detail, 600), action_taken, db.utcnow()))

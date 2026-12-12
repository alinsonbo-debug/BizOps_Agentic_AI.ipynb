"""Identity-aware agents.

Each agent has:
* an immutable identity (id, role) registered in the ``agents`` SQL table,
* a least-privilege permission set (``read:<table>``, ``write:<table>``, ``tool:<name>``,
  ``approve:<thing>``, ``message:<agent>``),
* a private signing key derived from the master secret (HMAC-SHA256), never stored.

Inter-agent hand-offs are ``AgentMessage`` envelopes signed by the sender and verified by
the receiver (integrity, authenticity, freshness, replay protection, and an
authorisation check that the sender may message that recipient).

Tools resolve the *current* identity from a context variable set by the orchestrator,
so a tool can never be invoked "anonymously".
"""
from __future__ import annotations

import contextvars
import hashlib
import hmac
import json
import secrets
import time
from contextlib import contextmanager
from dataclasses import dataclass, field

from .. import config, db
from . import audit


class PermissionDenied(Exception):
    pass


class SignatureError(Exception):
    pass


@dataclass(frozen=True)
class AgentIdentity:
    agent_id: str
    role: str
    permissions: frozenset[str]
    description: str = ""

    def can(self, permission: str) -> bool:
        if permission in self.permissions:
            return True
        prefix = permission.split(":", 1)[0]
        return f"{prefix}:*" in self.permissions


# --- Registry: least privilege per agent -------------------------------------------
REGISTRY: dict[str, AgentIdentity] = {a.agent_id: a for a in [
    AgentIdentity("agent.manager", "Operations Manager", frozenset({
        "tool:plan_workflow", "tool:publish_report", "tool:archive_report", "approve:report", "write:reports",
        "message:agent.research", "message:agent.analysis", "message:agent.reporting", "message:agent.validation",
        "message:agent.integrations", "read:reports", "read:agent_task_logs",
    }), "Plans workflows, delegates, makes the final publish decision."),
    AgentIdentity("agent.research", "Business Data Researcher", frozenset({
        "read:sales_transactions", "read:customer_feedback", "read:products", "read:service_enquiries",
        "read:customers_masked",
        "tool:fetch_sales", "tool:fetch_feedback", "tool:run_readonly_sql", "tool:lookup_order",
        "message:agent.analysis", "message:agent.reporting", "message:agent.manager",
    }), "Retrieves facts from the SQL store. Read-only. Cannot see raw customer PII."),
    AgentIdentity("agent.analysis", "Business Analyst", frozenset({
        "tool:compute_kpis", "tool:analyse_sentiment", "tool:classify_intent", "write:customer_feedback",
        "message:agent.reporting", "message:agent.manager",
    }), "Computes KPIs, sentiment, keywords and intent. No raw table access."),
    AgentIdentity("agent.reporting", "Report & Response Writer", frozenset({
        "tool:draft_report", "tool:draft_reply", "write:reports_draft",
        "message:agent.validation", "message:agent.manager",
    }), "Writes reports and customer replies from analysed facts only."),
    AgentIdentity("agent.validation", "Quality & Compliance Validator", frozenset({
        "tool:validate_report", "tool:validate_reply", "read:reports",
        "message:agent.manager", "message:agent.reporting",
    }), "Independently checks drafts against source KPIs and policy; can reject."),
    AgentIdentity("agent.integrations", "Integrations Dispatcher", frozenset({
        "tool:dispatch_reply", "tool:send_message", "tool:notify_ops", "read:service_enquiries",
        "write:outbound_messages", "message:agent.manager",
    }), "Delivers final, validated replies via Email/WhatsApp and posts ops notifications. "
        "Cannot choose recipients or send drafts."),
]}


def signing_key(agent_id: str) -> bytes:
    return hmac.new(config.MASTER_SECRET.encode(), f"agent-key:{agent_id}".encode(), hashlib.sha256).digest()


def key_fingerprint(agent_id: str) -> str:
    return hashlib.sha256(signing_key(agent_id)).hexdigest()[:12]


def register_agents() -> None:
    with db.session() as conn:
        for a in REGISTRY.values():
            conn.execute(
                """INSERT INTO agents (agent_id, role, permissions, key_fingerprint, active, registered_at)
                   VALUES (?,?,?,?,1,?) ON CONFLICT(agent_id) DO UPDATE SET role=excluded.role,
                   permissions=excluded.permissions, key_fingerprint=excluded.key_fingerprint""",
                (a.agent_id, a.role, json.dumps(sorted(a.permissions)), key_fingerprint(a.agent_id), db.utcnow()))


def get(agent_id: str) -> AgentIdentity:
    try:
        return REGISTRY[agent_id]
    except KeyError as e:
        raise PermissionDenied(f"unknown agent identity '{agent_id}'") from e


# --- Execution context ------------------------------------------------------------
_current_agent: contextvars.ContextVar[AgentIdentity | None] = contextvars.ContextVar("current_agent", default=None)
_current_run: contextvars.ContextVar[str | None] = contextvars.ContextVar("current_run", default=None)


@contextmanager
def acting_as(agent_id: str, run_id: str | None = None):
    tok_a = _current_agent.set(get(agent_id))
    tok_r = _current_run.set(run_id or _current_run.get())
    try:
        yield get(agent_id)
    finally:
        _current_agent.reset(tok_a)
        _current_run.reset(tok_r)


def current() -> AgentIdentity:
    a = _current_agent.get()
    if a is None:
        raise PermissionDenied("no agent identity bound to this execution context")
    return a


def current_run() -> str | None:
    return _current_run.get()


def authorize(permission: str, identity: AgentIdentity | None = None) -> AgentIdentity:
    ident = identity or current()
    if not ident.can(permission):
        audit.log_guardrail("rbac", "critical", ident.agent_id,
                            f"permission '{permission}' denied", "blocked", current_run())
        raise PermissionDenied(f"{ident.agent_id} lacks permission '{permission}'")
    return ident


# --- Signed inter-agent messages -------------------------------------------------
_seen_nonces: dict[str, float] = {}


@dataclass
class AgentMessage:
    sender: str
    recipient: str
    run_id: str
    intent: str
    payload: dict
    ts: float = field(default_factory=time.time)
    nonce: str = field(default_factory=lambda: secrets.token_hex(8))
    signature: str = ""

    def canonical(self) -> bytes:
        body = {k: getattr(self, k) for k in ("sender", "recipient", "run_id", "intent", "payload", "ts", "nonce")}
        return json.dumps(body, sort_keys=True, default=str, separators=(",", ":")).encode()


def sign(msg: AgentMessage) -> AgentMessage:
    sender = get(msg.sender)
    authorize(f"message:{msg.recipient}", sender)
    msg.signature = hmac.new(signing_key(msg.sender), msg.canonical(), hashlib.sha256).hexdigest()
    return msg


def verify(msg: AgentMessage, expected_recipient: str) -> dict:
    def fail(reason: str):
        audit.log_guardrail("signature", "critical", msg.sender, reason, "blocked", msg.run_id)
        raise SignatureError(reason)

    if msg.recipient != expected_recipient:
        fail(f"message addressed to {msg.recipient}, received by {expected_recipient}")
    if msg.sender not in REGISTRY:
        fail(f"unknown sender {msg.sender}")
    expected = hmac.new(signing_key(msg.sender), msg.canonical(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, msg.signature or ""):
        fail("invalid signature (tampered or forged message)")
    if abs(time.time() - msg.ts) > config.MESSAGE_MAX_AGE_SECONDS:
        fail("stale message")
    if msg.nonce in _seen_nonces:
        fail("replayed message")
    _seen_nonces[msg.nonce] = msg.ts
    if len(_seen_nonces) > 10_000:  # bounded replay cache
        for n, _ in sorted(_seen_nonces.items(), key=lambda kv: kv[1])[:5_000]:
            _seen_nonces.pop(n, None)
    if not get(msg.sender).can(f"message:{msg.recipient}"):
        fail(f"{msg.sender} not allowed to message {msg.recipient}")
    return msg.payload

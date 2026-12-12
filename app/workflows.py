"""Workflow orchestration - the 'virtual business operations team'.

Workflows
1. weekly_report      Manager -> Research -> Analysis -> Reporting -> Validation -> Manager(publish)
2. analyse_feedback   Input guard -> Analysis (sentiment/keywords/topic) -> SQL
3. handle_enquiry     Input guard -> Analysis(intent) -> Research(order, ownership check)
                      -> Reporting(draft) -> Validation -> Manager(auto-send or escalate to a human)
                      -> Integrations(deliver via Email / WhatsApp)
Published reports are archived to OCI Object Storage and announced on the ops webhook.

Every hand-off is a signed AgentMessage verified by the receiver, and every step is
written to agent_task_logs. When LLM_MODEL is configured, the Reporting agent writes via
CrewAI (with task guardrails) using an LLM chain (e.g. Claude -> OpenAI); if every LLM
fails, the deterministic writer is used. Numbers are always computed by tools.
"""
from __future__ import annotations

import json
import time
import uuid
from datetime import date, timedelta
from typing import Any

from . import config, db, integrations, storage, tools
from .guardrails import audit, identity, input_guard, output_guard
from .guardrails.identity import AgentMessage

AUTO_REPLY_INTENTS = {"order_status", "product_info", "account_billing"}


def new_run_id(prefix: str) -> str:
    return f"{prefix}-{time.strftime('%Y%m%d%H%M%S')}-{uuid.uuid4().hex[:6]}"


class Orchestrator:
    def __init__(self, workflow: str, llm: Any = None):
        self.workflow = workflow
        self.run_id = new_run_id(workflow)
        self.llm = llm
        self.mode = "crewai-llm" if (llm is not None or config.llm_enabled()) else "offline"

    # -- signed hand-off between agents
    def handoff(self, sender: str, recipient: str, intent: str, payload: dict) -> dict:
        msg = identity.sign(AgentMessage(sender, recipient, self.run_id, intent, payload))
        received = identity.verify(msg, expected_recipient=recipient)
        audit.log_task(self.run_id, self.workflow, sender, intent, f"message->{recipient}", "success",
                       {"keys": list(payload)}, None, None, msg.signature[:16])
        return received

    def step(self, agent_id: str, task: str, fn, *args, **kwargs):
        t0 = time.perf_counter()
        with identity.acting_as(agent_id, self.run_id):
            try:
                out = fn(*args, **kwargs)
            except Exception as e:
                audit.log_task(self.run_id, self.workflow, agent_id, task, "task", "failure", None, repr(e),
                               int((time.perf_counter() - t0) * 1000))
                raise
        audit.log_task(self.run_id, self.workflow, agent_id, task, "task", "success", None,
                       tools._summary(out), int((time.perf_counter() - t0) * 1000))
        return out


# ================================================================ 1. weekly report
def latest_complete_week() -> tuple[str, str]:
    with db.session() as conn:
        mx = db.scalar(conn, "SELECT MAX(substr(transaction_ts,1,10)) FROM sales_transactions")
    end = date.fromisoformat(mx) if mx else date.today()
    end -= timedelta(days=(end.weekday() + 1) % 7)  # back to Sunday
    return (end - timedelta(days=6)).isoformat(), end.isoformat()


def weekly_report(week_end: str | None = None, requested_by: str = "scheduler", llm: Any = None,
                  auto_publish: bool = True) -> dict:
    o = Orchestrator("weekly_report", llm)
    if week_end:
        end = date.fromisoformat(week_end)
        start = end - timedelta(days=6)
    else:
        s, e = latest_complete_week()
        start, end = date.fromisoformat(s), date.fromisoformat(e)
    prev_end, prev_start = start - timedelta(days=1), start - timedelta(days=7)
    audit.log_task(o.run_id, o.workflow, "agent.manager", "plan", "decision", "success",
                   {"requested_by": requested_by, "mode": o.mode}, {"period": [start.isoformat(), end.isoformat()]})

    plan = o.handoff("agent.manager", "agent.research", "gather_data",
                     {"start": start.isoformat(), "end": end.isoformat(),
                      "prev_start": prev_start.isoformat(), "prev_end": prev_end.isoformat()})

    # Research agent
    def research():
        return {"sales_cur": tools.fetch_sales(plan["start"], plan["end"]),
                "sales_prev": tools.fetch_sales(plan["prev_start"], plan["prev_end"]),
                "fb_cur": tools.fetch_feedback(plan["start"], plan["end"]),
                "fb_prev": tools.fetch_feedback(plan["prev_start"], plan["prev_end"])}
    data = o.step("agent.research", "gather_data", research)
    data = o.handoff("agent.research", "agent.analysis", "analyse", data)

    # Analysis agent
    kpis = o.step("agent.analysis", "compute_kpis", tools.compute_kpis,
                  data["sales_cur"], data["sales_prev"], data["fb_cur"], data["fb_prev"])
    kpis = o.handoff("agent.analysis", "agent.reporting", "write_report", {"kpis": kpis})["kpis"]

    # Reporting <-> Validation loop (max 2 attempts, then deterministic fallback, then reject)
    feedback, report_md, validation, writer = None, "", {}, "template"
    for attempt in range(1, 4):
        if o.mode == "crewai-llm" and attempt <= 2:
            from . import crew
            try:
                report_md, model = o.step("agent.reporting", f"draft_report_llm#{attempt}", crew.run_with_fallback,
                                          crew.write_report_with_crew, kpis, o.run_id, feedback=feedback,
                                          llm=o.llm, audit_run_id=o.run_id)
                writer = f"llm:{model}"
            except Exception as e:  # every LLM failed / guardrail exhaustion -> deterministic fallback
                audit.log_guardrail("output", "warning", "agent.reporting",
                                    f"LLM drafting failed ({type(e).__name__}); falling back to template", "retried",
                                    o.run_id)
                report_md = o.step("agent.reporting", "draft_report", tools.draft_report, kpis)
                writer = "template"
        else:
            report_md = o.step("agent.reporting", "draft_report", tools.draft_report, kpis)
            writer = "template"
        draft = o.handoff("agent.reporting", "agent.validation", "validate", {"markdown": report_md})
        validation = o.step("agent.validation", "validate_report", tools.validate_report, draft["markdown"], kpis)
        if validation["passed"]:
            break
        feedback = "; ".join(validation["issues"])
        audit.log_guardrail("output", "warning", "agent.validation", feedback, "retried", o.run_id)
        audit.log_task(o.run_id, o.workflow, "agent.validation", "validate_report", "decision", "retry",
                       None, feedback)
        o.handoff("agent.validation", "agent.reporting", "revise", {"issues": validation["issues"]})
        if writer == "template":
            break  # the deterministic writer will not change; don't loop

    status = "validated" if validation["passed"] else "rejected"
    title = f"Weekly Performance Report {kpis['period']['start']} to {kpis['period']['end']}"
    with db.session() as conn:
        report_id = conn.insert(
            """INSERT INTO reports (run_id, report_type, period_start, period_end, title, body_markdown, kpis_json,
               status, validation_json, generated_by, mode, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
            (o.run_id, "weekly_performance", kpis["period"]["start"], kpis["period"]["end"], title, report_md,
             tools.kpis_json(kpis), status, json.dumps({**validation, "writer": writer}), "agent.reporting",
             o.mode, db.utcnow()), "report_id")

    o.handoff("agent.validation", "agent.manager", "verdict", {"report_id": report_id, "passed": validation["passed"]})
    archive_uri = None
    if validation["passed"] and auto_publish:
        o.step("agent.manager", "publish_report", tools.publish_report, report_id)
        status = "published"
        try:  # archive failure must never lose a published report
            archive_uri = o.step("agent.manager", "archive_report", storage.archive_report, report_id,
                                 kpis["period"]["end"], report_md, kpis)
            with db.session() as conn:
                conn.execute("UPDATE reports SET archive_uri=? WHERE report_id=?", (archive_uri, report_id))
        except Exception:
            pass  # already logged as a failed task by Orchestrator.step
        note = o.handoff("agent.manager", "agent.integrations", "notify",
                         {"text": f"Weekly report #{report_id} published ({kpis['period']['start']} to "
                                  f"{kpis['period']['end']}). Revenue change {kpis['revenue']['change_pct']}%."})
        o.step("agent.integrations", "notify_ops", integrations.notify_ops, note["text"])
    elif not validation["passed"]:
        audit.log_guardrail("hitl", "warning", "agent.manager", f"report {report_id} rejected; human review needed",
                            "escalated", o.run_id)
        audit.log_task(o.run_id, o.workflow, "agent.manager", "publish_report", "decision", "escalated")
    return {"run_id": o.run_id, "report_id": report_id, "status": status, "mode": o.mode, "writer": writer,
            "validation": validation, "kpis": kpis, "archive_uri": archive_uri}


# ================================================================ 2. feedback analysis
def analyse_feedback(items: list[dict], actor: str = "api") -> dict:
    o = Orchestrator("analyse_feedback")
    results = []
    for item in items:
        g = input_guard.inspect(item.get("feedback_text", ""))
        if g.blocked:
            audit.log_guardrail("input", "warning", actor, g.reasons, "blocked", o.run_id)
            results.append({"accepted": False, "reasons": g.reasons})
            continue
        if g.pii_found:
            audit.log_guardrail("pii", "info", actor, f"redacted {g.pii_found}", "redacted", o.run_id)
        if g.injection_detected:
            audit.log_guardrail("injection", "critical", actor, g.injection_patterns, "flagged", o.run_id)
        payload = o.handoff("agent.manager", "agent.analysis", "analyse_feedback", {"text": g.clean_text})
        a = o.step("agent.analysis", "analyse_sentiment", tools.analyse_sentiment, payload["text"])

        def persist():
            identity.authorize("write:customer_feedback")
            with db.session() as conn:
                return conn.insert(
                    """INSERT INTO customer_feedback (customer_id, order_ref, channel, rating, feedback_text,
                       sentiment_score, sentiment_label, keywords, topic, pii_redacted, flagged, submitted_at,
                       analysed_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (item.get("customer_id"), item.get("order_ref"), item.get("channel", "api"), item.get("rating"),
                     g.clean_text, a["score"], a["label"], ",".join(a["keywords"]), a["topic"],
                     int(bool(g.pii_found)), int(g.injection_detected), item.get("submitted_at") or db.utcnow(),
                     db.utcnow()), "feedback_id")
        fid = o.step("agent.analysis", "store_feedback", persist)
        results.append({"accepted": True, "feedback_id": fid, **a, "pii_redacted": g.pii_found,
                        "flagged": g.injection_detected, "guardrail_notes": g.reasons})
    return {"run_id": o.run_id, "results": results}


# ================================================================ 3. service enquiry
def handle_enquiry(message: str, customer_email: str | None = None, order_ref: str | None = None,
                   llm: Any = None, actor: str = "api", channel: str = "api",
                   customer_phone: str | None = None) -> dict:
    o = Orchestrator("handle_enquiry", llm)
    notes: list[str] = []
    g = input_guard.inspect(message)
    notes += g.reasons

    def save(status, intent=None, conf=None, draft=None, final=None):
        with db.session() as conn:
            return conn.insert(
                """INSERT INTO service_enquiries (channel, customer_email, customer_phone, order_ref, message, intent,
                   intent_confidence, draft_reply, final_reply, status, guardrail_notes, received_at, resolved_at,
                   resolved_by) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (channel, customer_email, customer_phone, order_ref, g.clean_text, intent, conf, draft, final, status,
                 "; ".join(notes) or None, db.utcnow(),
                 db.utcnow() if status in ("auto_replied", "blocked") else None,
                 "agent.manager" if status in ("auto_replied", "blocked") else None), "enquiry_id")

    if g.blocked:
        audit.log_guardrail("input", "warning", actor, g.reasons, "blocked", o.run_id)
        eid = save("blocked")
        return {"run_id": o.run_id, "enquiry_id": eid, "status": "blocked", "notes": notes}
    if g.pii_found:
        audit.log_guardrail("pii", "info", actor, f"redacted {g.pii_found}", "redacted", o.run_id)

    # Prompt injection: no LLM ever sees it; a human handles it.
    if g.injection_detected:
        audit.log_guardrail("injection", "critical", actor, g.injection_patterns, "escalated", o.run_id)
        audit.log_task(o.run_id, o.workflow, "agent.manager", "triage", "decision", "escalated", None,
                       "prompt injection suspected")
        eid = save("pending_approval", "suspicious", 0.0,
                   "[No automated reply drafted: message flagged by the prompt-injection guardrail.]")
        _notify_escalation(o, eid, "suspicious", ["prompt injection suspected"])
        return {"run_id": o.run_id, "enquiry_id": eid, "status": "pending_approval", "intent": "suspicious",
                "notes": notes}

    payload = o.handoff("agent.manager", "agent.analysis", "classify", {"text": g.clean_text})
    cls = o.step("agent.analysis", "classify_intent", tools.classify_intent, payload["text"])
    intent, conf = cls["intent"], cls["confidence"]

    # Manager routes the order lookup to Research (Analysis is not permitted to message Research).
    order = None
    if order_ref:
        req = o.handoff("agent.manager", "agent.research", "lookup_order",
                        {"order_ref": order_ref, "customer_email": customer_email})
        order = o.step("agent.research", "lookup_order", tools.lookup_order, req["order_ref"], req["customer_email"])
        if order.get("found") and not order.get("verified"):
            notes.append("order ownership not verified - details withheld")
            audit.log_guardrail("identity", "warning", "agent.research",
                                f"enquirer email does not own {order_ref}; details withheld", "blocked", o.run_id)
        elif not order.get("found"):
            notes.append("order reference not found")
        o.handoff("agent.research", "agent.reporting", "draft_reply", {"order": order})

    # Reporting agent drafts (LLM via CrewAI with task guardrail, else template)
    writer = "template"
    if o.mode == "crewai-llm":
        from . import crew
        try:
            draft, model = o.step("agent.reporting", "draft_reply_llm", crew.run_with_fallback,
                                  crew.write_reply_with_crew, g.clean_text, intent, order, order_ref, o.run_id,
                                  llm=o.llm, audit_run_id=o.run_id)
            writer = f"llm:{model}"
        except Exception as e:
            audit.log_guardrail("output", "warning", "agent.reporting",
                                f"LLM reply failed ({type(e).__name__}); template used", "retried", o.run_id)
            draft = o.step("agent.reporting", "draft_reply", tools.draft_reply, intent, order, order_ref)
    else:
        draft = o.step("agent.reporting", "draft_reply", tools.draft_reply, intent, order, order_ref)

    sent = o.handoff("agent.reporting", "agent.validation", "validate_reply", {"reply": draft})
    v = o.step("agent.validation", "validate_reply", tools.validate_reply, sent["reply"], order_ref, intent)
    if not v["passed"]:
        notes += v["issues"]
        audit.log_guardrail("output", "critical", "agent.validation", v["issues"], "escalated", o.run_id)
    verdict = o.handoff("agent.validation", "agent.manager", "verdict", {"passed": v["passed"]})

    # Manager decision: human-in-the-loop for risky / uncertain cases
    reasons = []
    if not verdict["passed"]:
        reasons.append("reply failed validation")
    if intent not in AUTO_REPLY_INTENTS:
        reasons.append(f"intent '{intent}' requires human approval")
    if conf < config.AUTO_REPLY_MIN_CONFIDENCE:
        reasons.append(f"low intent confidence {conf:.2f} < {config.AUTO_REPLY_MIN_CONFIDENCE:.2f}")
    if g.abusive:
        reasons.append("abusive language")
    if {"card_number", "iban", "uk_ni_number"} & set(g.pii_found):
        reasons.append("customer shared financial/identity data - security follow-up required")
    if order_ref and order and order.get("found") and not order.get("verified"):
        reasons.append("unverified order ownership")

    if reasons:
        notes += reasons
        audit.log_guardrail("hitl", "info", "agent.manager", reasons, "escalated", o.run_id)
        audit.log_task(o.run_id, o.workflow, "agent.manager", "decide", "decision", "escalated", None, reasons)
        status, final = "pending_approval", None
    else:
        audit.log_task(o.run_id, o.workflow, "agent.manager", "decide", "decision", "success", None, "auto reply")
        status, final = "auto_replied", draft
    eid = save(status, intent, conf, draft, final)
    delivery = None
    if status == "auto_replied":
        delivery = _dispatch(o, eid)
    else:
        _notify_escalation(o, eid, intent, reasons)
    return {"run_id": o.run_id, "enquiry_id": eid, "status": status, "intent": intent, "confidence": conf,
            "writer": writer, "draft_reply": draft, "validation": v, "notes": notes, "delivery": delivery}


def _dispatch(o: Orchestrator, enquiry_id: int) -> dict | None:
    req = o.handoff("agent.manager", "agent.integrations", "dispatch_reply", {"enquiry_id": enquiry_id})
    try:
        return o.step("agent.integrations", "dispatch_reply", integrations.dispatch_reply, req["enquiry_id"])
    except integrations.IntegrationError as e:
        return {"status": "blocked", "detail": str(e)}


def _notify_escalation(o: Orchestrator, enquiry_id: int, intent: str | None, reasons: list[str]) -> None:
    note = o.handoff("agent.manager", "agent.integrations", "notify",
                     {"text": f"Enquiry #{enquiry_id} ({intent}) needs human approval: {'; '.join(reasons)[:300]}"})
    o.step("agent.integrations", "notify_ops", integrations.notify_ops, note["text"])


def resolve_enquiry(enquiry_id: int, decision: str, human_role: str, edited_reply: str | None = None) -> dict:
    """Human approval step. Edited replies are re-validated: humans can't bypass policy by accident."""
    actor = f"human:{human_role}"
    with db.session() as conn:
        row = conn.execute("SELECT * FROM service_enquiries WHERE enquiry_id=?", (enquiry_id,)).fetchone()
    if not row:
        raise KeyError(enquiry_id)
    if row["status"] != "pending_approval":
        raise ValueError(f"enquiry {enquiry_id} is '{row['status']}', not pending approval")

    if decision == "approve":
        reply = (edited_reply or row["draft_reply"] or "").strip()
        if not reply or reply.startswith("[No automated reply"):
            raise ValueError("an edited reply is required for this enquiry")
        v = output_guard.validate_reply(reply, row["order_ref"], row["intent"] or "")
        if not v.passed:
            audit.log_guardrail("output", "warning", actor, v.issues, "blocked")
            return {"enquiry_id": enquiry_id, "status": "pending_approval", "validation": v.as_dict()}
        with db.session() as conn:
            conn.execute("""UPDATE service_enquiries SET status='approved', final_reply=?, resolved_at=?,
                            resolved_by=? WHERE enquiry_id=? AND status='pending_approval'""",
                         (reply, db.utcnow(), actor, enquiry_id))
        audit.log_guardrail("hitl", "info", actor, f"enquiry {enquiry_id} approved", "allowed")
        o = Orchestrator("deliver_reply")
        audit.log_task(o.run_id, o.workflow, "agent.manager", "human_approval", "decision", "success", None,
                       f"approved by {actor}")
        delivery = _dispatch(o, enquiry_id)
        return {"enquiry_id": enquiry_id, "status": "approved", "final_reply": reply, "delivery": delivery}

    with db.session() as conn:
        conn.execute("""UPDATE service_enquiries SET status='rejected', resolved_at=?, resolved_by=?
                        WHERE enquiry_id=? AND status='pending_approval'""", (db.utcnow(), actor, enquiry_id))
    audit.log_guardrail("hitl", "info", actor, f"enquiry {enquiry_id} rejected", "blocked")
    return {"enquiry_id": enquiry_id, "status": "rejected"}


def migrate() -> None:
    """Idempotent: schema, agent identity registry, masked views. Safe to run on every deploy."""
    from .guardrails import sql_guard
    db.init_schema()
    identity.register_agents()
    sql_guard.ensure_views()


def seed_demo(reset: bool = False) -> dict:
    """Load the synthetic demo dataset and run the demo workflows (skipped if data exists)."""
    from . import seed as seed_mod
    if reset:
        db.reset_schema()
        migrate()
    else:
        with db.session() as conn:
            if db.scalar(conn, "SELECT COUNT(*) FROM sales_transactions") > 0:
                return {}
    info = seed_mod.seed()
    for e in seed_mod.sample_enquiries():
        handle_enquiry(e["message"], e["customer_email"], e["order_ref"], actor="seed")
    weekly_report(requested_by="bootstrap")
    return info


def bootstrap(reset: bool = False) -> dict:
    """Local/Colab/compose convenience: migrate + demo seed in one call. Runs under a
    cross-process lock: with several uvicorn workers only the first one seeds, the
    others wait and then find the data already present."""
    with db.setup_lock():
        migrate()
        return seed_demo(reset=reset)

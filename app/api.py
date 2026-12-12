"""REST API (FastAPI) + dashboard hosting.

Human callers authenticate with an API key (header ``X-API-Key``) mapped to a role:
viewer < analyst < admin. Requests are rate limited per key, payloads are validated with
Pydantic, and every write path runs through the input guardrail.

Run:  uvicorn app.api:app --reload      Docs: http://localhost:8000/docs
"""
from __future__ import annotations

import json
import logging
import time
import uuid
from collections import Counter, defaultdict, deque
from contextlib import asynccontextmanager
from datetime import date, timedelta
from typing import Literal

from fastapi import BackgroundTasks, Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, EmailStr, Field, field_validator

from . import config, db, integrations, ml, workflows
from .guardrails import audit, identity, input_guard
from .logging_setup import configure as configure_logging

ROLE_RANK = {"viewer": 1, "analyst": 2, "admin": 3}
_hits: dict[str, deque] = defaultdict(deque)
_http_requests: Counter = Counter()
_http_seconds: Counter = Counter()
log = logging.getLogger("bizops.api")
STATIC = config.BASE_DIR / "dashboard" / "static"


@asynccontextmanager
async def lifespan(_: FastAPI):
    configure_logging()
    if config.AUTO_BOOTSTRAP:
        workflows.bootstrap(reset=False)
    log.info("startup complete (db=%s, mode=%s)", db.dialect(), "llm" if config.llm_enabled() else "offline")
    yield


app = FastAPI(title="BizOps Agentic Operations Platform", version="2.0.0", lifespan=lifespan,
              description="Agentic AI business-operations automation with layered guardrails (Project Three). "
                          "Deployable on Oracle Cloud Infrastructure (OKE).")
if config.CORS_ORIGINS:  # native/mobile/web clients on other origins (Android, iOS, desktop apps)
    app.add_middleware(CORSMiddleware, allow_origins=config.CORS_ORIGINS, allow_methods=["GET", "POST"],
                       allow_headers=["X-API-Key", "Content-Type", "X-Request-ID"], max_age=600)


app.mount("/static", StaticFiles(directory=config.BASE_DIR / "dashboard" / "static"), name="static")


@app.get("/favicon.ico", include_in_schema=False)
def favicon():
    return FileResponse(STATIC / "icon-192.png", media_type="image/png")


@app.get("/manifest.webmanifest", include_in_schema=False)
def manifest():
    return FileResponse(STATIC / "manifest.webmanifest", media_type="application/manifest+json")


@app.get("/sw.js", include_in_schema=False)
def service_worker():  # served from the root so its scope covers the whole app (PWA install)
    return FileResponse(STATIC / "sw.js", media_type="application/javascript")


def _route_label(request: Request) -> str:
    r = request.scope.get("route")
    return getattr(r, "path", "unmatched")


@app.middleware("http")
async def observe(request: Request, call_next):
    rid = request.headers.get("X-Request-ID") or uuid.uuid4().hex[:16]
    t0 = time.perf_counter()
    status = 500
    try:
        resp = await call_next(request)
        status = resp.status_code
    finally:
        dur = time.perf_counter() - t0
        label = (request.method, _route_label(request), str(status))
        _http_requests[label] += 1
        _http_seconds[label] += dur
        if request.url.path not in ("/health", "/ready", "/metrics"):
            log.info("request", extra={"request_id": rid, "method": request.method, "path": request.url.path,
                                       "status": status, "duration_ms": int(dur * 1000)})
    resp.headers["X-Request-ID"] = rid
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["X-Frame-Options"] = "DENY"
    resp.headers["Referrer-Policy"] = "no-referrer"
    resp.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    if request.url.path.startswith("/api") or request.url.path in ("/", "/ready", "/metrics"):
        resp.headers["Cache-Control"] = "no-store"
    return resp


def require(min_role: str):
    def dep(x_api_key: str | None = Header(default=None)) -> str:
        role = config.API_KEYS.get(x_api_key or "")
        if not role:
            raise HTTPException(401, "missing or invalid X-API-Key")
        q, now = _hits[x_api_key], time.time()
        while q and now - q[0] > 60:
            q.popleft()
        if len(q) >= config.RATE_LIMIT_PER_MINUTE:
            audit.log_guardrail("rate_limit", "warning", f"human:{role}", "rate limit exceeded", "blocked")
            raise HTTPException(429, "rate limit exceeded")
        q.append(now)
        if ROLE_RANK[role] < ROLE_RANK[min_role]:
            audit.log_guardrail("rbac", "warning", f"human:{role}", f"needs role {min_role}", "blocked")
            raise HTTPException(403, f"role '{role}' cannot perform this action (requires {min_role})")
        return role
    return dep


# ------------------------------------------------------------------ schemas
class FeedbackIn(BaseModel):
    feedback_text: str = Field(min_length=1, max_length=config.MAX_INPUT_CHARS)
    rating: int | None = Field(default=None, ge=1, le=5)
    channel: str = Field(default="api", pattern=r"^[a-z_]{2,20}$")
    order_ref: str | None = Field(default=None, pattern=r"^ORD-\d{4,10}$")
    customer_id: int | None = Field(default=None, ge=1)


class FeedbackBatch(BaseModel):
    items: list[FeedbackIn] = Field(min_length=1, max_length=100)


class EnquiryIn(BaseModel):
    message: str = Field(min_length=1, max_length=config.MAX_INPUT_CHARS)
    customer_email: EmailStr | None = None
    customer_phone: str | None = Field(default=None, pattern=r"^\+?[1-9]\d{7,14}$")
    order_ref: str | None = Field(default=None, pattern=r"^ORD-\d{4,10}$")
    channel: Literal["api", "web", "email", "whatsapp"] = "api"


class ResolveIn(BaseModel):
    decision: Literal["approve", "reject"]
    reply: str | None = Field(default=None, max_length=1200)


class ReportRequest(BaseModel):
    week_end: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    auto_publish: bool = True


class AskIn(BaseModel):
    question: str = Field(min_length=3, max_length=500)

    @field_validator("question")
    @classmethod
    def no_injection(cls, v: str) -> str:
        if input_guard.detect_injection(v):
            raise ValueError("question rejected by prompt-injection guardrail")
        return v


# ------------------------------------------------------------------ routes
@app.get("/", include_in_schema=False)
def dashboard():
    return FileResponse(config.BASE_DIR / "dashboard" / "index.html")


@app.get("/health")
def health():
    """Liveness: the process is up (no dependency checks, so a DB blip never restarts pods)."""
    return {"status": "ok", "version": app.version, "mode": "crewai-llm" if config.llm_enabled() else "offline"}


@app.get("/ready")
def ready():
    """Readiness: database reachable and migrated. Kubernetes only routes traffic when this is 200."""
    try:
        with db.session() as conn:
            n = db.scalar(conn, "SELECT COUNT(*) FROM agents")
        if n:
            return {"status": "ready", "database": db.dialect()}
    except Exception as e:  # noqa: BLE001
        log.warning("readiness failed: %s", type(e).__name__)
    return JSONResponse(status_code=503, content={"status": "not ready"})


@app.get("/metrics", response_class=PlainTextResponse, include_in_schema=False)
def metrics():
    """Prometheus text format (scraped by OCI Monitoring / Prometheus on OKE)."""
    out = ["# TYPE bizops_http_requests_total counter"]
    for (m, path, st), n in sorted(_http_requests.items()):
        out.append(f'bizops_http_requests_total{{method="{m}",route="{path}",status="{st}"}} {n}')
    out.append("# TYPE bizops_http_request_seconds_sum counter")
    for (m, path, st), v in sorted(_http_seconds.items()):
        out.append(f'bizops_http_request_seconds_sum{{method="{m}",route="{path}",status="{st}"}} {v:.6f}')
    try:
        with db.session() as conn:
            for name, sql in (
                ("bizops_enquiries", "SELECT status AS k, COUNT(*) AS n FROM service_enquiries GROUP BY status"),
                ("bizops_reports", "SELECT status AS k, COUNT(*) AS n FROM reports GROUP BY status"),
                ("bizops_guardrail_events", "SELECT guardrail AS k, COUNT(*) AS n FROM guardrail_events GROUP BY guardrail"),
                ("bizops_outbound_messages", "SELECT status AS k, COUNT(*) AS n FROM outbound_messages GROUP BY status"),
            ):
                out.append(f"# TYPE {name} gauge")
                out += [f'{name}{{key="{r["k"]}"}} {r["n"]}' for r in db.rows(conn, sql)]
        out.append("bizops_database_up 1")
    except Exception:  # noqa: BLE001
        out.append("bizops_database_up 0")
    return "\n".join(out) + "\n"


@app.get("/api/meta")
def meta(role: str = Depends(require("viewer"))):
    return {"role": role, "mode": "crewai-llm" if config.llm_enabled() else "offline",
            "llm_model": config.LLM_MODEL or None, "auto_reply_min_confidence": config.AUTO_REPLY_MIN_CONFIDENCE}


@app.get("/api/overview")
def overview(role: str = Depends(require("viewer"))):
    def week_end(day: str) -> str:
        d = date.fromisoformat(day[:10])
        return (d + timedelta(days=(6 - d.weekday()))).isoformat()  # bucket to Sunday

    with db.session() as conn:
        daily = db.rows(conn, """SELECT substr(transaction_ts,1,10) AS day, SUM(revenue) AS revenue,
            COUNT(*) AS orders FROM sales_transactions GROUP BY substr(transaction_ts,1,10)""")
        fb = db.rows(conn, """SELECT substr(submitted_at,1,10) AS day, SUM(sentiment_score) AS s, COUNT(*) AS n,
            SUM(CASE WHEN sentiment_label='negative' THEN 1 ELSE 0 END) AS neg
            FROM customer_feedback GROUP BY substr(submitted_at,1,10)""")
        latest = conn.execute("""SELECT report_id, title, status, kpis_json, created_at FROM reports
            WHERE status IN ('published','validated') ORDER BY report_id DESC LIMIT 1""").fetchone()
        enq = conn.execute("""SELECT COUNT(*) AS total,
            SUM(CASE WHEN status='auto_replied' THEN 1 ELSE 0 END) AS auto_replied,
            SUM(CASE WHEN status='pending_approval' THEN 1 ELSE 0 END) AS pending,
            SUM(CASE WHEN status IN ('approved','rejected') THEN 1 ELSE 0 END) AS human_resolved,
            SUM(CASE WHEN status='blocked' THEN 1 ELSE 0 END) AS blocked FROM service_enquiries""").fetchone()
        tasks = conn.execute("""SELECT COUNT(*) AS total, SUM(CASE WHEN outcome='success' THEN 1 ELSE 0 END) AS success,
            SUM(CASE WHEN outcome IN ('denied','failure') THEN 1 ELSE 0 END) AS failed,
            SUM(CASE WHEN outcome='escalated' THEN 1 ELSE 0 END) AS escalated,
            COUNT(DISTINCT run_id) AS runs FROM agent_task_logs""").fetchone()
        guard = db.rows(conn, """SELECT guardrail, COUNT(*) AS n FROM guardrail_events GROUP BY guardrail
            ORDER BY n DESC, guardrail""")
        topics = db.rows(conn, """SELECT topic, COUNT(*) AS n FROM customer_feedback WHERE sentiment_label='negative'
            GROUP BY topic ORDER BY n DESC, topic""")
        outbound = db.rows(conn, "SELECT status, COUNT(*) AS n FROM outbound_messages GROUP BY status ORDER BY status")
    wk: dict[str, dict] = defaultdict(lambda: {"revenue": 0.0, "orders": 0})
    for d in daily:
        w = wk[week_end(d["day"])]
        w["revenue"] += d["revenue"] or 0
        w["orders"] += d["orders"]
    weekly = [{"week_end": k, "revenue": round(v["revenue"], 2), "orders": v["orders"]} for k, v in sorted(wk.items())]
    ws: dict[str, list] = defaultdict(lambda: [0.0, 0, 0])
    for d in fb:
        w = ws[week_end(d["day"])]
        w[0] += d["s"] or 0
        w[1] += d["n"]
        w[2] += d["neg"] or 0
    sentiment = [{"week_end": k, "avg_sentiment": round(v[0] / v[1], 3), "responses": v[1],
                  "negative_pct": round(v[2] / v[1] * 100, 1)} for k, v in sorted(ws.items()) if v[1]]
    enq = {k: (v or 0) for k, v in enq.items()}
    tasks = {k: (v or 0) for k, v in tasks.items()}
    total = enq["total"] or 0
    return {
        "weekly_revenue": weekly, "weekly_sentiment": sentiment, "negative_topics": topics,
        "latest_report": {**{k: latest[k] for k in ("report_id", "title", "status", "created_at")},
                          "kpis": json.loads(latest["kpis_json"])} if latest else None,
        "enquiries": enq,
        "automation_rate_pct": round((enq["auto_replied"] or 0) / total * 100, 1) if total else 0.0,
        "agent_tasks": tasks, "guardrail_events": guard, "outbound_messages": outbound,
    }


@app.get("/api/sales")
def sales(start: str = Query(pattern=r"^\d{4}-\d{2}-\d{2}$"), end: str = Query(pattern=r"^\d{4}-\d{2}-\d{2}$"),
          role: str = Depends(require("analyst"))):
    with identity.acting_as("agent.research", "api"):
        from . import tools
        return tools.fetch_sales(start, end)


@app.get("/api/feedback")
def list_feedback(limit: int = Query(50, ge=1, le=500), sentiment: str | None = None,
                  role: str = Depends(require("viewer"))):
    sql = """SELECT feedback_id, channel, rating, feedback_text, sentiment_score, sentiment_label, keywords, topic,
             pii_redacted, flagged, submitted_at FROM customer_feedback"""
    params: tuple = ()
    if sentiment:
        sql += " WHERE sentiment_label = ?"
        params = (sentiment,)
    with db.session() as conn:
        return db.rows(conn, sql + " ORDER BY submitted_at DESC, feedback_id DESC LIMIT ?", params + (limit,))


@app.post("/api/feedback")
def submit_feedback(batch: FeedbackBatch, role: str = Depends(require("analyst"))):
    return workflows.analyse_feedback([i.model_dump() for i in batch.items], actor=f"human:{role}")


@app.post("/api/workflows/weekly-report")
def run_weekly_report(req: ReportRequest, role: str = Depends(require("analyst"))):
    r = workflows.weekly_report(req.week_end, requested_by=f"human:{role}", auto_publish=req.auto_publish)
    return {k: r[k] for k in ("run_id", "report_id", "status", "mode", "writer", "validation")}


@app.get("/api/reports")
def list_reports(role: str = Depends(require("viewer"))):
    with db.session() as conn:
        return db.rows(conn, """SELECT report_id, run_id, report_type, title, period_start, period_end, status, mode,
                                generated_by, approved_by, created_at FROM reports ORDER BY report_id DESC""")


@app.get("/api/reports/{report_id}")
def get_report(report_id: int, role: str = Depends(require("viewer"))):
    with db.session() as conn:
        r = conn.execute("SELECT * FROM reports WHERE report_id=?", (report_id,)).fetchone()
    if not r:
        raise HTTPException(404, "report not found")
    d = dict(r)
    d["kpis"] = json.loads(d.pop("kpis_json"))
    d["validation"] = json.loads(d.pop("validation_json") or "{}")
    return d


@app.post("/api/enquiries")
def submit_enquiry(e: EnquiryIn, role: str = Depends(require("viewer"))):
    r = workflows.handle_enquiry(e.message, e.customer_email, e.order_ref, actor=f"human:{role}",
                                 channel=e.channel, customer_phone=e.customer_phone)
    # customers only ever see an approved reply; otherwise an acknowledgement
    r["customer_visible_reply"] = r.get("draft_reply") if r["status"] == "auto_replied" else \
        "Thanks, we've received your message and a member of our team will reply shortly."
    return r


@app.get("/api/enquiries")
def list_enquiries(status: str | None = None, role: str = Depends(require("viewer"))):
    sql, params = "SELECT * FROM service_enquiries", ()
    if status:
        sql, params = sql + " WHERE status = ?", (status,)
    with db.session() as conn:
        return db.rows(conn, sql + " ORDER BY enquiry_id DESC", params)


@app.post("/api/enquiries/{enquiry_id}/resolve")
def resolve(enquiry_id: int, body: ResolveIn, role: str = Depends(require("analyst"))):
    try:
        return workflows.resolve_enquiry(enquiry_id, body.decision, role, body.reply)
    except KeyError:
        raise HTTPException(404, "enquiry not found")
    except ValueError as ex:
        raise HTTPException(409, str(ex))


@app.get("/api/agents")
def agents(role: str = Depends(require("viewer"))):
    with db.session() as conn:
        rows = db.rows(conn, "SELECT * FROM agents ORDER BY agent_id")
    for r in rows:
        r["permissions"] = json.loads(r["permissions"])
        r["description"] = identity.REGISTRY[r["agent_id"]].description
    return rows


@app.get("/api/logs")
def logs(run_id: str | None = None, limit: int = Query(100, ge=1, le=1000), role: str = Depends(require("viewer"))):
    sql, params = "SELECT * FROM agent_task_logs", ()
    if run_id:
        sql, params = sql + " WHERE run_id = ?", (run_id,)
    with db.session() as conn:
        return db.rows(conn, sql + " ORDER BY log_id DESC LIMIT ?", params + (limit,))


@app.get("/api/guardrails/events")
def guardrail_events(limit: int = Query(100, ge=1, le=1000), role: str = Depends(require("viewer"))):
    with db.session() as conn:
        return db.rows(conn, "SELECT * FROM guardrail_events ORDER BY event_id DESC LIMIT ?", (limit,))


@app.get("/api/models/metrics")
def model_metrics(role: str = Depends(require("viewer"))):
    return {"intent": ml.evaluate_intent(), "sentiment": ml.evaluate_sentiment()}


@app.get("/api/integrations/outbox")
def outbox(limit: int = Query(50, ge=1, le=500), role: str = Depends(require("viewer"))):
    with db.session() as conn:
        rows = db.rows(conn, "SELECT * FROM outbound_messages ORDER BY message_id DESC LIMIT ?", (limit,))
    for r in rows:
        r["recipient"] = integrations.mask_recipient(r["recipient"])
    return {"live": config.INTEGRATIONS_LIVE,
            "channels": {c: integrations.channel_configured(c) for c in ("email", "whatsapp", "webhook")},
            "messages": rows}


@app.get("/api/integrations/whatsapp/webhook", response_class=PlainTextResponse, include_in_schema=False)
def whatsapp_verify(request: Request):
    """Meta webhook subscription handshake."""
    q = request.query_params
    if (config.WHATSAPP_VERIFY_TOKEN and q.get("hub.mode") == "subscribe"
            and q.get("hub.verify_token") == config.WHATSAPP_VERIFY_TOKEN):
        return q.get("hub.challenge", "")
    raise HTTPException(403, "verification failed")


@app.post("/api/integrations/whatsapp/webhook", include_in_schema=False)
async def whatsapp_inbound(request: Request, background: BackgroundTasks):
    """Inbound WhatsApp messages -> service enquiries. Authenticated by Meta's HMAC signature
    (no API key); processed in the background so Meta gets a fast 200."""
    raw = await request.body()
    if not integrations.verify_whatsapp_signature(raw, request.headers.get("X-Hub-Signature-256")):
        audit.log_guardrail("signature", "critical", "whatsapp-webhook", "invalid X-Hub-Signature-256", "blocked")
        raise HTTPException(401, "invalid signature")
    try:
        messages = integrations.parse_whatsapp_messages(json.loads(raw or b"{}"))
    except json.JSONDecodeError:
        raise HTTPException(400, "invalid JSON")
    for phone, text in messages[:20]:
        background.add_task(workflows.handle_enquiry, text, None, None, None, "whatsapp", "whatsapp", phone)
    return {"received": len(messages)}


@app.post("/api/ask")
def ask(body: AskIn, role: str = Depends(require("analyst"))):
    if not config.llm_enabled():
        raise HTTPException(503, "free-form questions need an LLM: set LLM_MODEL and the provider API key")
    from . import crew
    run_id = workflows.new_run_id("ask")
    answer, model = crew.run_with_fallback(crew.ask_ops_team, body.question, run_id, audit_run_id=run_id)
    return {"run_id": run_id, "answer": answer, "model": model}


@app.post("/api/admin/reset")
def reset(role: str = Depends(require("admin"))):
    return {"seeded": workflows.bootstrap(reset=True)}


@app.exception_handler(identity.PermissionDenied)
async def _denied(_: Request, exc: identity.PermissionDenied):
    return JSONResponse(status_code=403, content={"detail": str(exc)})

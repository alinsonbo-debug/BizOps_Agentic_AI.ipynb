"""Integrations service: Email, WhatsApp and external webhooks (Slack / Teams / any API).

Owned by the ``agent.integrations`` identity. Guardrails specific to outbound traffic:
* only *final* replies are sent (enquiry status ``auto_replied`` or human ``approved``),
  and they are re-validated by the output guard immediately before sending,
* the recipient is always the enquiry's own contact - an agent cannot choose who to message,
* recipient format checks (email / E.164 phone), per-recipient hourly throttle,
* webhooks: HTTPS only and host allow-list (SSRF protection); webhook secrets in URLs are
  never stored - the outbox records only the host,
* DRY-RUN by default: messages are recorded in ``outbound_messages`` but not delivered
  until ``BIZOPS_INTEGRATIONS_LIVE=true`` and the channel credentials are configured.

Inbound WhatsApp messages arrive via a webhook authenticated with Meta's
``X-Hub-Signature-256`` HMAC and become normal service enquiries.
"""
from __future__ import annotations

import hashlib
import hmac
import re
import smtplib
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from urllib.parse import urlparse

import httpx

from . import config, db
from .guardrails import audit, identity, output_guard
from .tools import governed

EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")
E164_RE = re.compile(r"^\+?[1-9]\d{7,14}$")


class IntegrationError(Exception):
    pass


# ------------------------------------------------------------------ channels
def _send_email(recipient: str, subject: str, body: str) -> str:
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = config.SMTP_FROM, recipient, subject
    msg.set_content(body)
    with smtplib.SMTP(config.SMTP_HOST, config.SMTP_PORT, timeout=15) as s:
        s.starttls()
        if config.SMTP_USER:
            s.login(config.SMTP_USER, config.SMTP_PASSWORD)
        s.send_message(msg)
    return f"smtp:{config.SMTP_HOST}"


def _send_whatsapp(recipient: str, body: str) -> str:
    url = f"{config.WHATSAPP_API_BASE}/{config.WHATSAPP_PHONE_NUMBER_ID}/messages"
    r = httpx.post(url, timeout=15, headers={"Authorization": f"Bearer {config.WHATSAPP_TOKEN}"},
                   json={"messaging_product": "whatsapp", "to": recipient.lstrip("+"), "type": "text",
                         "text": {"preview_url": False, "body": body}})
    r.raise_for_status()
    return (r.json().get("messages") or [{}])[0].get("id", "whatsapp")


def _send_webhook(url: str, text: str) -> str:
    r = httpx.post(url, json={"text": text}, timeout=15)
    r.raise_for_status()
    return f"http:{r.status_code}"


def channel_configured(channel: str) -> bool:
    return {"email": bool(config.SMTP_HOST),
            "whatsapp": bool(config.WHATSAPP_TOKEN and config.WHATSAPP_PHONE_NUMBER_ID),
            "webhook": bool(config.OPS_WEBHOOK_URL)}.get(channel, False)


def webhook_host_allowed(url: str) -> bool:
    u = urlparse(url)
    return u.scheme == "https" and (u.hostname or "").lower() in {h.lower() for h in config.WEBHOOK_ALLOWED_HOSTS}


def mask_recipient(r: str) -> str:
    if "@" in r:
        name, _, dom = r.partition("@")
        return f"{name[:1]}***@{dom}"
    if r.startswith("webhook:"):
        return r
    return r[:3] + "*" * max(0, len(r) - 5) + r[-2:]


# ------------------------------------------------------------------ governed send
@governed("send_message")
def send_message(channel: str, recipient: str, body: str, subject: str | None = None,
                 enquiry_id: int | None = None) -> dict:
    ident = identity.authorize("write:outbound_messages")
    run_id = identity.current_run()
    stored_recipient, status, ref, detail = recipient, "dry_run", None, None

    if channel == "email" and not EMAIL_RE.match(recipient or ""):
        status, detail = "blocked", "invalid email recipient"
    elif channel == "whatsapp" and not E164_RE.match(recipient or ""):
        status, detail = "blocked", "invalid WhatsApp number (E.164 expected)"
    elif channel == "webhook":
        if not webhook_host_allowed(recipient):
            status, detail = "blocked", "webhook host not on allow-list / not HTTPS"
        stored_recipient = f"webhook:{urlparse(recipient).hostname}"  # never persist secret URL paths

    if status != "blocked" and channel in ("email", "whatsapp"):
        since = (datetime.now(timezone.utc) - timedelta(hours=1)).replace(microsecond=0).isoformat()
        with db.session() as conn:
            n = db.scalar(conn, """SELECT COUNT(*) FROM outbound_messages WHERE recipient=? AND created_at>=?
                                   AND status IN ('sent','dry_run')""", (recipient, since))
        if n >= config.MAX_MESSAGES_PER_RECIPIENT_PER_HOUR:
            status, detail = "blocked", "per-recipient hourly limit reached"

    if status == "blocked":
        audit.log_guardrail("integration", "warning", ident.agent_id, f"{channel}: {detail}", "blocked", run_id)
    elif config.INTEGRATIONS_LIVE and channel_configured(channel):
        try:
            if channel == "email":
                ref = _send_email(recipient, subject or "Your enquiry", body)
            elif channel == "whatsapp":
                ref = _send_whatsapp(recipient, body)
            else:
                ref = _send_webhook(recipient, body)
            status = "sent"
        except Exception as e:  # provider failure is recorded, never raised into the workflow
            status, detail = "failed", f"{type(e).__name__}: {str(e)[:200]}"
    else:
        detail = "dry run (integrations not live or channel not configured)"

    with db.session() as conn:
        mid = conn.insert("""INSERT INTO outbound_messages (enquiry_id, channel, recipient, subject, body, status,
                             provider_ref, detail, created_by, created_at) VALUES (?,?,?,?,?,?,?,?,?,?)""",
                          (enquiry_id, channel, stored_recipient, subject, body, status, ref, detail,
                           ident.agent_id, db.utcnow()), "message_id")
    return {"message_id": mid, "channel": channel, "status": status, "detail": detail}


@governed("dispatch_reply")
def dispatch_reply(enquiry_id: int) -> dict | None:
    """Deliver the final reply of an enquiry to the customer on the channel it came from."""
    identity.authorize("read:service_enquiries")
    with db.session() as conn:
        e = conn.execute("SELECT * FROM service_enquiries WHERE enquiry_id=?", (enquiry_id,)).fetchone()
    if not e:
        raise IntegrationError(f"enquiry {enquiry_id} not found")
    if e["status"] not in ("auto_replied", "approved") or not e["final_reply"]:
        audit.log_guardrail("integration", "critical", identity.current().agent_id,
                            f"attempt to send non-final reply for enquiry {enquiry_id} ({e['status']})", "blocked",
                            identity.current_run())
        raise IntegrationError("only auto-replied or human-approved replies can be sent")
    v = output_guard.validate_reply(e["final_reply"], e["order_ref"], e["intent"] or "")
    if not v.passed:  # defence in depth: re-check immediately before it leaves the building
        audit.log_guardrail("output", "critical", identity.current().agent_id, v.issues, "blocked",
                            identity.current_run())
        raise IntegrationError("final reply failed validation at dispatch time")
    if e["channel"] == "whatsapp" and e["customer_phone"]:
        return send_message("whatsapp", e["customer_phone"], e["final_reply"], enquiry_id=enquiry_id)
    if e["customer_email"]:
        return send_message("email", e["customer_email"], e["final_reply"],
                            subject=f"Re: your enquiry #{enquiry_id}", enquiry_id=enquiry_id)
    return None  # API/web caller receives the reply in the HTTP response


@governed("notify_ops")
def notify_ops(text: str) -> dict:
    """Post an operational notification (report published, escalation) to the ops channel."""
    url = config.OPS_WEBHOOK_URL or "https://hooks.slack.com/services/NOT-CONFIGURED"
    return send_message("webhook", url, text[:1500])


# ------------------------------------------------------------------ inbound WhatsApp
def verify_whatsapp_signature(raw_body: bytes, header: str | None) -> bool:
    if not config.WHATSAPP_APP_SECRET or not header or not header.startswith("sha256="):
        return False
    expected = hmac.new(config.WHATSAPP_APP_SECRET.encode(), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header.split("=", 1)[1])


def parse_whatsapp_messages(payload: dict) -> list[tuple[str, str]]:
    """Extract (sender_phone, text) pairs from a WhatsApp Cloud API webhook payload."""
    out = []
    for entry in payload.get("entry", []) or []:
        for change in entry.get("changes", []) or []:
            for m in (change.get("value") or {}).get("messages", []) or []:
                if m.get("type") == "text" and m.get("from"):
                    out.append(("+" + str(m["from"]).lstrip("+"), (m.get("text") or {}).get("body", "")))
    return out

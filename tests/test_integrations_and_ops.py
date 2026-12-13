"""Integrations (Email / WhatsApp / webhooks), Object Storage archive and operational CLI."""
import hashlib
import hmac
import json

import pytest
from fastapi.testclient import TestClient

from app import config, db, integrations, manage, storage, workflows
from app.api import app
from app.guardrails.identity import PermissionDenied

ANALYST = {"X-API-Key": "analyst-dev-key"}
VIEWER = {"X-API-Key": "viewer-dev-key"}


def outbox(conn, enquiry_id):
    return db.rows(conn, "SELECT * FROM outbound_messages WHERE enquiry_id=?", (enquiry_id,))


class TestDispatch:
    def test_auto_reply_is_dispatched_by_email_dry_run(self, owned_order, conn):
        ref, email = owned_order
        r = workflows.handle_enquiry("Where is my order? has it shipped", email, ref)
        assert r["status"] == "auto_replied" and r["delivery"]["status"] == "dry_run"
        msgs = outbox(conn, r["enquiry_id"])
        assert len(msgs) == 1 and msgs[0]["channel"] == "email" and msgs[0]["recipient"] == email
        assert msgs[0]["created_by"] == "agent.integrations"

    def test_pending_enquiry_is_never_sent(self, owned_order, conn, as_agent):
        ref, email = owned_order
        r = workflows.handle_enquiry("I want a refund, it is broken", email, ref)
        assert r["status"] == "pending_approval" and r["delivery"] is None
        assert outbox(conn, r["enquiry_id"]) == []
        with as_agent("agent.integrations"), pytest.raises(integrations.IntegrationError):
            integrations.dispatch_reply(r["enquiry_id"])

    def test_human_approval_triggers_dispatch(self, owned_order, conn):
        ref, email = owned_order
        r = workflows.handle_enquiry("I want a refund, it is broken", email, ref)
        res = workflows.resolve_enquiry(r["enquiry_id"], "approve", "analyst")
        assert res["status"] == "approved" and res["delivery"]["status"] == "dry_run"
        assert len(outbox(conn, r["enquiry_id"])) == 1

    def test_whatsapp_enquiry_replies_on_whatsapp(self, conn):
        r = workflows.handle_enquiry("How do I reset my password?", channel="whatsapp", customer_phone="+447700900123")
        assert r["status"] == "auto_replied"
        msgs = outbox(conn, r["enquiry_id"])
        assert msgs[0]["channel"] == "whatsapp" and msgs[0]["recipient"] == "+447700900123"

    def test_other_agents_cannot_send(self, as_agent):
        with as_agent("agent.reporting"), pytest.raises(PermissionDenied):
            integrations.send_message("email", "a@b.com", "hi")


class TestSendGuardrails:
    @pytest.mark.parametrize("channel,recipient,detail", [
        ("email", "not-an-email", "invalid email"),
        ("whatsapp", "12ab", "invalid WhatsApp"),
        ("webhook", "https://evil.example.net/hook", "allow-list"),
        ("webhook", "http://hooks.slack.com/services/x", "allow-list"),  # not HTTPS
    ])
    def test_blocked(self, as_agent, channel, recipient, detail):
        with as_agent("agent.integrations"):
            r = integrations.send_message(channel, recipient, "hello")
        assert r["status"] == "blocked" and detail in r["detail"]

    def test_webhook_secret_path_not_stored(self, as_agent, conn):
        with as_agent("agent.integrations"):
            r = integrations.send_message("webhook", "https://hooks.slack.com/services/T000/B000/SECRET", "hi")
        stored = db.scalar(conn, "SELECT recipient FROM outbound_messages WHERE message_id=?", (r["message_id"],))
        assert stored == "webhook:hooks.slack.com"

    def test_per_recipient_throttle(self, as_agent, monkeypatch):
        monkeypatch.setattr(config, "MAX_MESSAGES_PER_RECIPIENT_PER_HOUR", 2)
        with as_agent("agent.integrations"):
            res = [integrations.send_message("email", "throttle.me@example.com", "x")["status"] for _ in range(3)]
        assert res == ["dry_run", "dry_run", "blocked"]

    def test_live_mode_sends_via_provider(self, as_agent, monkeypatch):
        monkeypatch.setattr(config, "INTEGRATIONS_LIVE", True)
        monkeypatch.setattr(config, "WHATSAPP_TOKEN", "t")
        monkeypatch.setattr(config, "WHATSAPP_PHONE_NUMBER_ID", "123")
        calls = []

        class FakeResp:
            def raise_for_status(self): pass
            def json(self): return {"messages": [{"id": "wamid.TEST"}]}

        monkeypatch.setattr(integrations.httpx, "post", lambda url, **kw: calls.append((url, kw)) or FakeResp())
        with as_agent("agent.integrations"):
            r = integrations.send_message("whatsapp", "+447700900999", "Your order has shipped")
        assert r["status"] == "sent" and calls[0][0].endswith("/123/messages")
        assert calls[0][1]["json"]["to"] == "447700900999"

    def test_provider_failure_recorded_not_raised(self, as_agent, monkeypatch):
        monkeypatch.setattr(config, "INTEGRATIONS_LIVE", True)
        monkeypatch.setattr(config, "SMTP_HOST", "smtp.invalid")

        def boom(*a, **k):
            raise OSError("connection refused")
        monkeypatch.setattr(integrations.smtplib, "SMTP", boom)
        with as_agent("agent.integrations"):
            r = integrations.send_message("email", "x.y@example.com", "hi")
        assert r["status"] == "failed" and "connection refused" in r["detail"]


class TestWhatsAppWebhook:
    PAYLOAD = {"entry": [{"changes": [{"value": {"messages": [
        {"from": "447700900555", "type": "text", "text": {"body": "How do I reset my password?"}},
        {"from": "447700900555", "type": "image"}]}}]}]}

    def _sig(self, raw: bytes, secret="app-secret"):
        return "sha256=" + hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()

    def test_parse(self):
        assert integrations.parse_whatsapp_messages(self.PAYLOAD) == [("+447700900555", "How do I reset my password?")]

    def test_handshake(self, monkeypatch):
        monkeypatch.setattr(config, "WHATSAPP_VERIFY_TOKEN", "vt")
        with TestClient(app) as c:
            ok = c.get("/api/integrations/whatsapp/webhook",
                       params={"hub.mode": "subscribe", "hub.verify_token": "vt", "hub.challenge": "42"})
            bad = c.get("/api/integrations/whatsapp/webhook",
                        params={"hub.mode": "subscribe", "hub.verify_token": "nope", "hub.challenge": "42"})
        assert ok.text == "42" and bad.status_code == 403

    def test_signed_message_becomes_enquiry(self, monkeypatch, conn):
        monkeypatch.setattr(config, "WHATSAPP_APP_SECRET", "app-secret")
        raw = json.dumps(self.PAYLOAD).encode()
        with TestClient(app) as c:
            assert c.post("/api/integrations/whatsapp/webhook", content=raw,
                          headers={"X-Hub-Signature-256": self._sig(raw, "wrong")}).status_code == 401
            r = c.post("/api/integrations/whatsapp/webhook", content=raw,
                       headers={"X-Hub-Signature-256": self._sig(raw), "Content-Type": "application/json"})
        assert r.json() == {"received": 1}
        row = conn.execute("""SELECT * FROM service_enquiries WHERE channel='whatsapp'
                              AND customer_phone='+447700900555' ORDER BY enquiry_id DESC""").fetchone()
        assert row and row["status"] == "auto_replied"

    def test_unsigned_rejected_when_secret_missing(self, monkeypatch):
        monkeypatch.setattr(config, "WHATSAPP_APP_SECRET", "")
        with TestClient(app) as c:
            assert c.post("/api/integrations/whatsapp/webhook", content=b"{}").status_code == 401


class TestArchiveAndOutbox:
    def test_published_report_archived_locally(self, tmp_path, monkeypatch, conn):
        monkeypatch.setattr(config, "ARCHIVE_DIR", tmp_path)
        r = workflows.weekly_report(requested_by="pytest")
        assert r["archive_uri"].startswith("file://") and r["archive_uri"].endswith(".md")
        assert any(tmp_path.rglob("*.kpis.json"))
        assert db.scalar(conn, "SELECT archive_uri FROM reports WHERE report_id=?", (r["report_id"],)) == r["archive_uri"]

    def test_oci_object_storage_path(self, monkeypatch, as_agent):
        puts = []

        class FakeClient:
            def get_namespace(self):
                return type("R", (), {"data": "mytenancyns"})()

            def put_object(self, ns, bucket, name, body, content_type=None):
                puts.append((ns, bucket, name, content_type))

        monkeypatch.setattr(config, "OCI_BUCKET", "bizops-reports")
        monkeypatch.setattr(storage, "_client", lambda: FakeClient())
        with as_agent("agent.manager"):
            uri = storage.archive_report(7, "2026-12-06", "# r", {"a": 1})
        assert uri == "oci://bizops-reports@mytenancyns/reports/2026-12-06/report-7.md"
        assert {p[2] for p in puts} == {"reports/2026-12-06/report-7.md", "reports/2026-12-06/report-7.kpis.json"}

    def test_free_tier_par_upload(self, monkeypatch, as_agent):
        """Free-tier profile: archive through a bucket pre-authenticated request (no OCI credentials)."""
        puts = []

        class Resp:
            def raise_for_status(self):
                pass

        par = "https://objectstorage.uk-london-1.oraclecloud.com/p/SECRET-TOKEN/n/ns1/b/bizops-prod-reports/o/"
        monkeypatch.setattr(config, "OCI_BUCKET", "")
        monkeypatch.setattr(config, "ARCHIVE_PAR_URL", par)
        import httpx
        monkeypatch.setattr(httpx, "put", lambda url, **kw: puts.append((url, kw["headers"]["Content-Type"])) or Resp())
        with as_agent("agent.manager"):
            uri = storage.archive_report(9, "2026-12-06", "# r", {"a": 1})
        assert uri == "oci-par://bizops-prod-reports/reports/2026-12-06/report-9.md"
        assert "SECRET-TOKEN" not in uri  # the PAR URL is a credential and is never returned or stored
        assert sorted(puts) == [(par + "reports/2026-12-06/report-9.kpis.json", "application/json"),
                                (par + "reports/2026-12-06/report-9.md", "text/markdown")]

    def test_archive_failure_does_not_unpublish(self, monkeypatch):
        monkeypatch.setattr(config, "OCI_BUCKET", "x")
        monkeypatch.setattr(storage, "_client", lambda: (_ for _ in ()).throw(RuntimeError("no creds")))
        r = workflows.weekly_report(requested_by="pytest")
        assert r["status"] == "published" and r["archive_uri"] is None

    def test_outbox_endpoint_masks_recipients(self, owned_order):
        ref, email = owned_order
        workflows.handle_enquiry("Where is my order? has it shipped", email, ref)
        with TestClient(app) as c:
            ob = c.get("/api/integrations/outbox", headers=VIEWER).json()
        assert ob["live"] is False
        assert all(email not in m["recipient"] for m in ob["messages"])
        assert any(m["recipient"].startswith(email[0] + "***@") for m in ob["messages"])


class TestManageCLI:
    def test_check_migrate_report(self, capsys):
        assert manage.main(["check"]) == 0
        assert manage.main(["migrate"]) == 0
        assert manage.main(["seed"]) == 0  # data present -> skipped
        assert manage.main(["report"]) == 0
        out = capsys.readouterr().out
        assert '"database": "ok"' in out and "skipped" in out and '"status": "published"' in out


def test_concurrent_bootstrap_is_safe(tmp_path):
    """Regression: two uvicorn workers starting together used to both seed the database
    (UNIQUE constraint failed) and crash the server. The setup lock serialises them."""
    import os
    import subprocess
    import sys
    code = "from app import workflows; workflows.bootstrap()"
    env = {**os.environ, "BIZOPS_DB_PATH": str(tmp_path / "race.db"), "DATABASE_URL": "",
           "BIZOPS_ARCHIVE_DIR": str(tmp_path / "arch"), "LLM_MODEL": ""}
    root = str(__import__("pathlib").Path(__file__).resolve().parent.parent)
    procs = [subprocess.Popen([sys.executable, "-c", code], cwd=root, env=env,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE) for _ in range(3)]
    results = [p.communicate(timeout=180) + (p.returncode,) for p in procs]
    assert all(rc == 0 for _, _, rc in results), [err.decode()[-500:] for _, err, rc in results if rc]
    import sqlite3
    c = sqlite3.connect(tmp_path / "race.db")
    assert c.execute("SELECT COUNT(*) FROM customers").fetchone()[0] == 240
    assert c.execute("SELECT COUNT(*) FROM reports").fetchone()[0] == 1  # seeded exactly once

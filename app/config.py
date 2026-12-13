"""Central configuration. Everything is overridable through environment variables
so the same code runs locally, in Google Colab, in Docker and in CI."""
from __future__ import annotations

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent

DB_PATH = Path(os.getenv("BIZOPS_DB_PATH", BASE_DIR / "data" / "bizops.db"))

# PostgreSQL (e.g. OCI Database with PostgreSQL). When empty, SQLite at DB_PATH is used.
DATABASE_URL = os.getenv("DATABASE_URL", "").strip()
# Optional separate least-privilege login (SELECT-only role) for agent analytics.
DATABASE_URL_READONLY = os.getenv("DATABASE_URL_READONLY", "").strip()

# Run schema/seed/demo on API start-up. Kubernetes sets this to false and uses the
# migration Job instead, so several replicas never race to initialise the database.
AUTO_BOOTSTRAP = os.getenv("BIZOPS_AUTO_BOOTSTRAP", "true").lower() == "true"

# Secret used to derive each agent's signing key (identity-aware agents).
# Always override in production: export BIZOPS_MASTER_SECRET=...
MASTER_SECRET = os.getenv("BIZOPS_MASTER_SECRET", "dev-only-change-me")

# LLMs used by CrewAI. When LLM_MODEL is empty the platform runs in deterministic
# "offline" mode: the same agents, identities, tools and guardrails execute, but narrative
# text is produced from templates. The fallback model is tried if the primary fails
# (outage, quota, guardrail exhaustion) before falling back to templates. Examples:
#   LLM_MODEL=anthropic/claude-sonnet-5-5   (needs ANTHROPIC_API_KEY)
#   LLM_FALLBACK_MODEL=openai/gpt-4o-mini   (needs OPENAI_API_KEY)
LLM_MODEL = os.getenv("LLM_MODEL", "").strip()
LLM_FALLBACK_MODEL = os.getenv("LLM_FALLBACK_MODEL", "").strip()

# Human API keys -> role. Override with BIZOPS_API_KEYS="key1:admin,key2:analyst,key3:viewer"
_DEFAULT_KEYS = "admin-dev-key:admin,analyst-dev-key:analyst,viewer-dev-key:viewer"
API_KEYS: dict[str, str] = dict(
    pair.split(":", 1) for pair in os.getenv("BIZOPS_API_KEYS", _DEFAULT_KEYS).split(",") if ":" in pair
)

# Guardrail thresholds
MAX_INPUT_CHARS = int(os.getenv("BIZOPS_MAX_INPUT_CHARS", "2000"))
AUTO_REPLY_MIN_CONFIDENCE = float(os.getenv("BIZOPS_AUTO_REPLY_MIN_CONFIDENCE", "0.60"))
SQL_ROW_LIMIT = int(os.getenv("BIZOPS_SQL_ROW_LIMIT", "500"))
MESSAGE_MAX_AGE_SECONDS = int(os.getenv("BIZOPS_MESSAGE_MAX_AGE", "300"))
RATE_LIMIT_PER_MINUTE = int(os.getenv("BIZOPS_RATE_LIMIT_PER_MINUTE", "120"))

# Web / access layer
CORS_ORIGINS = [o.strip() for o in os.getenv("BIZOPS_CORS_ORIGINS", "").split(",") if o.strip()]
LOG_FORMAT = os.getenv("BIZOPS_LOG_FORMAT", "text")  # "json" in containers -> OCI Logging

# Integrations (Email / WhatsApp / external webhooks). Dry-run unless explicitly live.
INTEGRATIONS_LIVE = os.getenv("BIZOPS_INTEGRATIONS_LIVE", "false").lower() == "true"
SMTP_HOST = os.getenv("BIZOPS_SMTP_HOST", "")          # e.g. smtp.email.uk-london-1.oci.oraclecloud.com
SMTP_PORT = int(os.getenv("BIZOPS_SMTP_PORT", "587"))
SMTP_USER = os.getenv("BIZOPS_SMTP_USER", "")
SMTP_PASSWORD = os.getenv("BIZOPS_SMTP_PASSWORD", "")
SMTP_FROM = os.getenv("BIZOPS_SMTP_FROM", "support@example.com")
WHATSAPP_TOKEN = os.getenv("BIZOPS_WHATSAPP_TOKEN", "")
WHATSAPP_PHONE_NUMBER_ID = os.getenv("BIZOPS_WHATSAPP_PHONE_NUMBER_ID", "")
WHATSAPP_APP_SECRET = os.getenv("BIZOPS_WHATSAPP_APP_SECRET", "")
WHATSAPP_VERIFY_TOKEN = os.getenv("BIZOPS_WHATSAPP_VERIFY_TOKEN", "")
WHATSAPP_API_BASE = os.getenv("BIZOPS_WHATSAPP_API_BASE", "https://graph.facebook.com/v21.0")
OPS_WEBHOOK_URL = os.getenv("BIZOPS_OPS_WEBHOOK_URL", "")   # Slack / Teams / any HTTPS endpoint
WEBHOOK_ALLOWED_HOSTS = [h.strip() for h in os.getenv(
    "BIZOPS_WEBHOOK_ALLOWED_HOSTS", "hooks.slack.com,outlook.office.com,graph.facebook.com").split(",") if h.strip()]
MAX_MESSAGES_PER_RECIPIENT_PER_HOUR = int(os.getenv("BIZOPS_MAX_MESSAGES_PER_RECIPIENT_PER_HOUR", "5"))

# OCI Object Storage archive for published reports (empty bucket -> local folder)
OCI_BUCKET = os.getenv("BIZOPS_OCI_BUCKET", "")
OCI_NAMESPACE = os.getenv("BIZOPS_OCI_NAMESPACE", "")
OCI_PREFIX = os.getenv("BIZOPS_OCI_PREFIX", "reports").strip("/")
# Free-tier alternative to workload identity: a bucket pre-authenticated request (PAR) URL ending
# in "/o/". Objects are uploaded with a plain HTTPS PUT - no OCI credentials inside the cluster.
ARCHIVE_PAR_URL = os.getenv("BIZOPS_ARCHIVE_PAR_URL", "").strip()
OCI_AUTH = os.getenv("BIZOPS_OCI_AUTH", "workload_identity")  # workload_identity | instance_principal | config_file
ARCHIVE_DIR = Path(os.getenv("BIZOPS_ARCHIVE_DIR", BASE_DIR / "data" / "archive"))

# Seed data
SEED = int(os.getenv("BIZOPS_SEED", "42"))
SEED_WEEKS = int(os.getenv("BIZOPS_SEED_WEEKS", "12"))


def llm_enabled() -> bool:
    return bool(LLM_MODEL)

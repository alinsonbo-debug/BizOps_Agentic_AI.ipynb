# 7. Operations and deployment runbook

## Configuration (environment variables)
| Variable | Default | Purpose |
|---|---|---|
| `BIZOPS_MASTER_SECRET` | `dev-only-change-me` | Derives agent signing keys. **Must be changed.** |
| `BIZOPS_API_KEYS` | dev keys | `key:role,...` where role is viewer, analyst or admin |
| `LLM_MODEL` | empty (offline) | Any CrewAI/LiteLLM model string; set the provider key too |
| `BIZOPS_AUTO_REPLY_MIN_CONFIDENCE` | 0.60 | Intent confidence needed for an auto-reply |
| `BIZOPS_MAX_INPUT_CHARS` | 2000 | Input truncation limit |
| `BIZOPS_SQL_ROW_LIMIT` | 500 | Row cap for agent SQL |
| `BIZOPS_RATE_LIMIT_PER_MINUTE` | 120 | Per-key API rate limit |
| `BIZOPS_DB_PATH` | `data/bizops.db` | SQLite location (when `DATABASE_URL` is empty) |
| `DATABASE_URL` / `DATABASE_URL_READONLY` | empty | PostgreSQL connection (OCI Database with PostgreSQL); optional SELECT-only login for agents |
| `LLM_FALLBACK_MODEL` | empty | Second LLM tried if the primary fails |
| `BIZOPS_AUTO_BOOTSTRAP` | `true` | Seed on start-up (local). `false` on OKE, where the migrate Job runs instead |
| `BIZOPS_LOG_FORMAT` | `text` | `json` in containers |
| `BIZOPS_CORS_ORIGINS` | empty | Comma-separated origins for native or mobile clients |
| `BIZOPS_INTEGRATIONS_LIVE` | `false` | Actually send Email / WhatsApp / webhooks |
| `BIZOPS_SMTP_*`, `BIZOPS_WHATSAPP_*`, `BIZOPS_OPS_WEBHOOK_URL` | empty | Channel credentials |
| `BIZOPS_OCI_BUCKET` / `BIZOPS_OCI_NAMESPACE` / `BIZOPS_OCI_PREFIX` / `BIZOPS_OCI_AUTH` | empty / auto / `reports` / `workload_identity` | Report archive on Object Storage |

## Deployment options
* **OCI (production):** GitHub Actions → OCIR → OKE. See the full guide in [08_cloud_deployment_oci.md](08_cloud_deployment_oci.md).
* **Docker Compose (local, production-like):** `docker compose up --build` (PostgreSQL + migrate Job + API).
* **Colab:** notebook §11 serves the API in a thread and proxies port 8000.
* **Docker:** `docker run -p 8000:8000 -v bizops-data:/data -e BIZOPS_MASTER_SECRET=... bizops-agentic`. The container runs as a non-root user and has a built-in health check.
* **Cloud (bonus):** the image runs unchanged on Google Cloud Run, Azure Container Apps or AWS App Runner. Mount persistent storage or switch to managed PostgreSQL.

## Scheduling the weekly report
Call `POST /api/workflows/weekly-report` from any scheduler with an analyst key. For example, cron `0 7 * * MON`, or Cloud Scheduler.

## Monitoring
* `GET /health` for liveness.
* Dashboard tiles for automation rate and guardrail interventions.
* `guardrail_events` with severity `critical` should alert the on-call owner (rbac, signature, sql or injection).
* `agent_task_logs` with outcome `failure` or `denied` means investigate the run by `run_id`.

## Incident playbook
| Symptom | Likely cause | Action |
|---|---|---|
| Reports `rejected` | Data anomaly or LLM drift | Open the report's `validation_json`, fix the data or prompt, re-run the workflow |
| Spike in `injection` events | Probing or attack | Review the source; consider blocking at the API gateway |
| `signature` events | Wrong or rotated master secret, or tampering | Check secret rotation; treat unexplained events as a security incident |
| `LLM drafting failed` warnings | Provider outage or quota | Platform falls back to templates automatically; check the provider status |

## Connecting real data
Replace `app/seed.py` with an ETL job that inserts into `sales_transactions` and `customer_feedback`. The schema and the `/api/feedback` endpoint are the integration contract. Feedback posted to the API is redacted, scored and stored automatically.

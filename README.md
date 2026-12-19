# BizOps Agentic Operations Platform

**Project Three: Agentic AI Business Operations Automation Platform**, from code to cloud with **GitHub + Docker + Oracle Cloud Infrastructure (OCI)**.

Six identity-aware **CrewAI** agents (Manager, Research, Analysis, Reporting, Validation, Integrations) act as a virtual business-operations team:

1. **Weekly performance reports**, produced, validated, published and archived.
2. **Customer feedback analysis** (sentiment, keywords and topics, with PII redacted first).
3. **Routine service enquiries** over web, API, email and WhatsApp. Low-risk ones are answered automatically; risky or uncertain ones go to a human.

The work is built around **layered guardrails**, so the automation is safe to trust.

```mermaid
flowchart LR
  A["① GitHub<br/>develop"] --> B["② GitHub Actions<br/>build + test"] --> C["③ Docker<br/>package"] --> D["④ OCI Container Registry<br/>store"] --> E["⑤ OKE on OCI<br/>deploy + run"] --> F["⑥ Monitor + scale"]
```

| Desktop | Mobile (installable PWA) |
|---|---|
| ![Dashboard](docs/img/dashboard.png) | ![Mobile](docs/img/dashboard-mobile.png) |

## How it maps to the brief and the reference architecture

| Requirement | Where |
|---|---|
| Google Colab as the main environment | [`notebooks/BizOps_Agentic_Colab.ipynb`](notebooks/BizOps_Agentic_Colab.ipynb) |
| Python backend, AI models, CrewAI agents | [`app/`](app): [`crew.py`](app/crew.py), [`workflows.py`](app/workflows.py), [`ml.py`](app/ml.py) |
| AI intelligence: **Claude + OpenAI** | Claude primary, OpenAI fallback, then deterministic templates ([`crew.run_with_fallback`](app/crew.py)) |
| SQL persistence | SQLite locally / **OCI Database with PostgreSQL** in production ([`sql/`](sql), [`app/db.py`](app/db.py)) |
| REST APIs | [`app/api.py`](app/api.py) (OpenAPI at `/docs`) |
| HTML dashboard, multi-platform | [`dashboard/`](dashboard): PWA for Android, iOS, Web, Windows and macOS |
| Integrations: Email, WhatsApp, external APIs | [`app/integrations.py`](app/integrations.py) |
| Identity-aware agents | [`app/guardrails/identity.py`](app/guardrails/identity.py) |
| ② CI/CD | [`.github/workflows/`](.github/workflows): `ci.yml`, `cd-oci.yml`, `infra-oci.yml` |
| ③ Docker | [`Dockerfile`](Dockerfile), [`docker-compose.yml`](docker-compose.yml); public image [`bashir113/bizops-agentic`](https://hub.docker.com/r/bashir113/bizops-agentic) |
| ④–⑥ OCI: OCIR, OKE, PostgreSQL, Object Storage, Vault, API Gateway, LB, DNS, Logging, Monitoring, autoscaling | [`deploy/terraform/oci/`](deploy/terraform/oci) (44 resources), [`deploy/k8s/`](deploy/k8s) |
| Testing | [`tests/`](tests): 135 tests, each run against SQLite **and** PostgreSQL |
| V-Model documentation | [`docs/`](docs) |

## Application architecture

```mermaid
flowchart LR
  U[Users<br/>Android · iOS · Web<br/>Windows · macOS · WhatsApp] --> AL[Access layer · OCI<br/>DNS · HTTPS · API Gateway<br/>Load Balancer · Auth]
  AL --> S
  subgraph S[Application and AI services · Docker containers on OKE]
    API[Backend API] --- AG[AI agents<br/>Claude + OpenAI] --- BA[Business app<br/>dashboard] --- INT[Integrations<br/>Email · WhatsApp · APIs]
  end
  S --> DS[(Data and storage · OCI<br/>PostgreSQL · Object Storage<br/>Vault · Backups)]
```

### Guardrail layers
API keys and roles, rate limits, then the **input guard** (PII redaction, prompt-injection detection), **identity and RBAC** per agent, **HMAC-signed agent messages**, the **SQL guard** (read-only engine connection, allow-listed tables), the **output guard** (numeric grounding, reply policy), the **CrewAI task guardrail** with retries, the **LLM fallback chain**, the **human-in-the-loop** queue, **integration guardrails** (final replies only, fixed recipients, HTTPS allow-list, throttling, dry-run by default), and finally the **audit trail**. Details are in [docs/04](docs/04_guardrails_and_security.md).

## Quick start

| Where | Commands |
|---|---|
| **Colab** | Open the notebook, set `REPO_URL`, then choose Runtime → Run all |
| **Local (SQLite)** | `pip install -r requirements-dev.txt && python run.py`, then open http://localhost:8000 |
| **Local, production-like (PostgreSQL)** | `docker compose up --build` |
| **Published image (Docker Hub)** | `docker pull bashir113/bizops-agentic:latest` (available after the first release pipeline run) |
| **Tests** | `pytest -q`; on PostgreSQL: `BIZOPS_TEST_DATABASE_URL=postgresql://... pytest -q` |
| **OCI, free tier (≈ $0)** | GitHub **Actions** → *Infrastructure (OCI Terraform)* → **apply**, then *CD* → run. Details in [docs/08](docs/08_cloud_deployment_oci.md) §8.0. Remove everything with **destroy** |
| **OCI demo server (Always Free AMD VM)** | GitHub **Actions** → *Demo server (OCI Always Free)* → **create**; the run prints the public URL. **destroy** removes it |

Development API keys are `admin-dev-key`, `analyst-dev-key` and `viewer-dev-key`. On OCI, Terraform generates real keys and stores them in OCI Vault.

**Optional LLMs:** set `LLM_MODEL=anthropic/claude-sonnet-5-5` + `ANTHROPIC_API_KEY`, and `LLM_FALLBACK_MODEL=openai/gpt-4o-mini` + `OPENAI_API_KEY`. Without them the platform runs in offline mode: the same agents and guardrails, with template writers.

## REST API (summary)

| Method | Path | Role | Purpose |
|---|---|---|---|
| GET | `/health`, `/ready`, `/metrics` | none | Liveness, readiness (DB), Prometheus metrics |
| GET | `/api/overview` | viewer | Dashboard KPIs, trends, automation and guardrail stats |
| GET | `/api/sales` | analyst | Aggregated sales (via the Research agent) |
| GET / POST | `/api/feedback` | viewer / analyst | List feedback / analyse new feedback |
| POST | `/api/workflows/weekly-report` | analyst | Run the reporting workflow |
| GET | `/api/reports[/{id}]` | viewer | Reports with KPIs, validation and archive URI |
| POST / GET | `/api/enquiries` | viewer | Submit (api, web, email, whatsapp) / list enquiries |
| POST | `/api/enquiries/{id}/resolve` | analyst | Human approval (re-validated, then delivered) |
| GET | `/api/integrations/outbox` | viewer | Outbound Email / WhatsApp / webhook messages (masked) |
| GET / POST | `/api/integrations/whatsapp/webhook` | Meta signature | WhatsApp verification and inbound messages |
| GET | `/api/agents`, `/api/logs`, `/api/guardrails/events`, `/api/models/metrics` | viewer | Identities, audit trail, guardrails, model evaluation |
| POST | `/api/ask` | analyst | Free-form question to the crew (LLM mode) |
| POST | `/api/admin/reset` | admin | Re-seed demo data |

## Project structure
```
app/                     Python application
  api.py                 REST API, probes, metrics, dashboard/PWA hosting, WhatsApp webhook
  workflows.py           report / feedback / enquiry workflows, human-in-the-loop, delivery, migrate/seed
  crew.py                CrewAI agents, identity-bound tools, task guardrails, Claude->OpenAI fallback
  tools.py               governed tools (RBAC + audit on every call)
  integrations.py        Email (SMTP), WhatsApp Cloud API, webhooks + outbound guardrails
  storage.py             OCI Object Storage archive (workload identity) / local fallback
  db.py                  SQLite | PostgreSQL abstraction
  manage.py              CLI for Kubernetes Jobs: migrate | seed | report | check
  ml.py, seed.py, stub_llm.py, logging_setup.py, config.py
  guardrails/            input_guard, identity, sql_guard, output_guard, audit
dashboard/               index.html + static/ (Chart.js, PWA manifest, service worker, icons)
sql/                     schema.sql (SQLite), schema_postgres.sql (PostgreSQL)
deploy/
  terraform/oci/         VCN, OKE + autoscaler, OCIR, PostgreSQL, Object Storage, Vault, IAM,
                         API Gateway, DNS, Logging, Monitoring alarms
  k8s/                   Kustomize base + staging/production overlays, CI/CD RBAC
  scripts/deploy_oke.sh  Vault secrets -> k8s, migrate Job, rollout, smoke test, rollback
.github/workflows/       ci.yml, cd-oci.yml, infra-oci.yml
scripts/validate_k8s.py  offline Kubernetes schema + hardening validation
tests/                   135 tests
docs/                    V-Model documentation + cloud deployment guide
```

## Documentation
1. [Business analysis](docs/01_business_analysis.md)
2. [Requirements and traceability](docs/02_requirements.md)
3. [Architecture, agent, data and model design](docs/03_architecture.md)
4. [Guardrails, security and compliance](docs/04_guardrails_and_security.md)
5. [Testing and validation](docs/05_testing.md)
6. [V-Model mapping, plan and demo script](docs/06_vmodel_plan_demo.md)
7. [Operations runbook](docs/07_operations.md)
8. [**From code to cloud: GitHub + Docker + OCI**](docs/08_cloud_deployment_oci.md)

## Licence
MIT. Chart.js is MIT-licensed (`dashboard/static/CHARTJS_LICENSE.md`).

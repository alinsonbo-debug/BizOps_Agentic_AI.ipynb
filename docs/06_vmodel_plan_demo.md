# 6. V-Model mapping, RAD iterations, project plan and demo script

## 6.1 V-Model mapping
```mermaid
flowchart LR
  BR[Business analysis<br/>01_business_analysis] --- AT[Acceptance / KPI validation<br/>05 §5.3, notebook]
  RQ[Requirements<br/>02_requirements] --- ST[System / API tests<br/>TestAPI]
  AD[Architecture and agent design<br/>03 §3.1–3.3] --- IT[Integration and agent-behaviour tests<br/>TestTools, TestCrewAI, TestWeeklyReport, TestEnquiries]
  DD[Detailed design<br/>guardrails, models, schema] --- UT[Unit tests<br/>TestInputGuard, TestIdentity, TestSQLGuard, TestOutputGuard, TestModels]
  DD --> CODE[Implementation<br/>app/, sql/, dashboard/]
  CODE --> UT
```
| Left side (specify) | Artefact | Right side (verify) | Artefact |
|---|---|---|---|
| Business requirements | `01_business_analysis.md` (OBJ-1 to OBJ-5) | Acceptance testing | `05_testing.md` §5.3; notebook sections 5–9 |
| System requirements | `02_requirements.md` (FR/NFR) | System testing | `TestAPI` |
| Architecture design | `03_architecture.md` | Integration testing | `TestTools`, `TestCrewAI`, workflow tests |
| Module design | Guardrail and model specs | Unit testing | `test_guardrails.py`, `TestModels` |

## 6.2 Rapid application development within the V
Each RAD iteration was a short build, demo and refine loop that stayed traceable to the V:
1. **Iteration 1 (data spine):** schema, seed, read-only tools, KPI computation. Validated with SQL cross-checks.
2. **Iteration 2 (agents and identity):** registry, signed messages, governed tools, offline writers. Validated by signature and RBAC tests.
3. **Iteration 3 (guardrails):** input, SQL and output guards plus the human-in-the-loop policy. Driven by red-team examples (injection, PII, hallucination).
4. **Iteration 4 (CrewAI + LLM path):** crews, task guardrails, `ScriptedLLM` for deterministic testing, event-loop fix.
5. **Iteration 5 (experience):** REST API, dashboard, Colab notebook, docs, CI and Docker.
6. **Iteration 6 (cloud):** PostgreSQL portability, integrations (Email, WhatsApp, webhooks), Claude→OpenAI fallback, Object Storage archive, PWA, observability, then Terraform for OCI, OKE manifests, and GitHub Actions CI/CD to OCIR and OKE ([08](08_cloud_deployment_oci.md)).

## 6.3 Four-week plan
| Week | Milestones | Deliverables in this repo |
|---|---|---|
| 1 | Scenario chosen, business analysis, requirements, schema, architecture diagrams | `docs/01–03`, `sql/schema.sql` |
| 2 | Backend logic, SQL, REST API, initial agent definitions (Colab) | `app/db.py`, `seed.py`, `tools.py`, `api.py`, `guardrails/identity.py` |
| 3 | Agent orchestration, model integration, dashboard, start of systematic testing | `workflows.py`, `crew.py`, `ml.py`, `dashboard/`, `tests/` |
| 4 | Testing and validation, refinement, documentation, demo video, GitHub submission | `docs/04–07`, CI, Dockerfile, notebook |

## 6.4 Demo video script (about 6 minutes)
1. **0:00 Problem (30 s).** The company's three repetitive jobs and what they cost.
2. **0:30 Architecture (60 s).** README diagram: five agents, guardrail layers, two execution modes.
3. **1:30 Colab (60 s).** Run all; show the seeded tables and the model evaluation (accuracy and confusion matrix).
4. **2:30 Weekly report (60 s).** Click *Run weekly report*. Show the published report with all validation checks green, then open the agent activity log showing the signed hand-offs.
5. **3:30 Guardrails (90 s).** Submit an enquiry with *Try a prompt-injection* (escalated, no draft). Submit feedback with a phone number (redacted). Switch the key to `viewer` and try to run a report (403). Notebook §9: the hallucinated £1,234,567.89 rejected by the CrewAI task guardrail.
6. **5:00 Human in the loop (40 s).** In the approval queue, try to approve "your refund has been processed" (blocked), then approve the compliant draft.
7. **5:40 Quality and cloud (40 s).** `pytest -q` showing 113 passed (SQLite and PostgreSQL), the green GitHub Actions run (CI, push to OCIR, deploy to OKE), `kubectl get hpa,pods -n bizops`, and an OCI Monitoring alarm. Close on the business value.

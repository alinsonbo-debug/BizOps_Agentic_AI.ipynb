# 2. Requirements engineering

## 2.1 Functional requirements
| ID | Requirement | Priority |
|---|---|---|
| FR-01 | Store sales transactions, customer feedback, reports and agent task logs in a relational SQL database | Must |
| FR-02 | Provide REST endpoints for data access (sales, feedback, reports, enquiries, logs) | Must |
| FR-03 | Generate a weekly performance report comparing the latest complete week with the previous week (revenue, orders, AOV, refund rate, products, regions, channels) | Must |
| FR-04 | Detect anomalies (revenue dip vs daily average, negative-sentiment spike, high refund rate) | Should |
| FR-05 | Score feedback for sentiment, keywords and topic on ingestion | Must |
| FR-06 | Classify service enquiries by intent with a confidence score | Must |
| FR-07 | Draft replies; auto-send only low-risk, high-confidence, validated replies | Must |
| FR-08 | Route refunds, complaints, low-confidence, suspicious or unverified enquiries to a human approval queue | Must |
| FR-09 | Re-validate replies edited by humans before they are approved | Should |
| FR-10 | Five agents with distinct roles: research, analysis, reporting, validation, management | Must |
| FR-11 | An HTML dashboard showing KPIs, trends, reports, approval queue, agent activity, guardrail events and model metrics | Must |
| FR-12 | Answer free-form business questions with a crew using read-only SQL (when an LLM is configured) | Could |
| FR-13 | Train and evaluate the intent model; report accuracy and macro-F1 | Must |
| FR-14 | Deliver final replies to customers by Email and WhatsApp; accept inbound WhatsApp messages as enquiries | Should |
| FR-15 | Notify the operations channel (webhook) when reports are published or enquiries escalated | Should |
| FR-16 | Archive every published report (Markdown + KPI JSON) to OCI Object Storage | Should |
| FR-17 | Use Claude as the primary LLM with automatic fallback to OpenAI, then to deterministic writers | Should |
| FR-18 | Run the weekly report automatically every Monday 07:00 (UK) | Should |

## 2.2 Non-functional requirements
| ID | Category | Requirement |
|---|---|---|
| NFR-01 | Security | API-key authentication with viewer, analyst and admin roles; rate limiting; security headers |
| NFR-02 | Security | Each agent has a least-privilege permission set; every tool call is authorised against the calling identity |
| NFR-03 | Security | Inter-agent messages are HMAC-signed and checked for integrity, authenticity, freshness, replay and channel authorisation |
| NFR-04 | Security | Agent SQL is single-statement SELECT on allow-listed tables, LIMIT-enforced, and runs on a read-only connection |
| NFR-05 | Privacy | PII (email, phone, card numbers that pass a Luhn check, NI number, IBAN, IP) is redacted before storage or model use; agents query a masked customer view |
| NFR-06 | AI safety | Prompt-injection detection; untrusted text is fenced ("spotlighting"); suspicious content never reaches a writer or LLM |
| NFR-07 | AI safety | Every number in a generated report must trace back to a tool-computed KPI (numeric grounding) |
| NFR-08 | AI safety | Customer replies can't promise refunds, discounts, guarantees or compensation, leak PII, mention other orders, or link to non-allow-listed domains |
| NFR-09 | Auditability | All tasks, tool calls, messages, decisions and guardrail triggers are persisted with agent identity and timestamps |
| NFR-10 | Reliability | Works without an LLM (offline mode); if an LLM fails, falls back to deterministic writers |
| NFR-11 | Performance | Weekly-report workflow completes in under 5 s offline on Colab hardware |
| NFR-12 | Portability | Runs in Colab, locally, in Docker and in CI; configuration only through environment variables |
| NFR-13 | Maintainability | Automated test suite; CI on every push |
| NFR-14 | Deployability | Containerised (non-root, read-only root FS); CI/CD from GitHub to OCIR and OKE with staging then gated production, migrations as Jobs, automatic rollback |
| NFR-15 | Scalability and availability | HPA (pods) + Cluster Autoscaler (nodes); ≥2 replicas spread over ADs; PDB; multi-AD PostgreSQL with daily backups |
| NFR-16 | Cloud security | Secrets in OCI Vault; OKE Workload Identity (no OCI keys in pods); private subnets; edge rate limiting; image vulnerability gate |
| NFR-17 | Observability | Liveness, readiness and metrics endpoints; JSON logs with request IDs; OCI Logging + Monitoring alarms |
| NFR-18 | Portability | Same SQL and code on SQLite and PostgreSQL; infrastructure as code (Terraform) |

## 2.3 Traceability matrix (requirement → design → code → test)
| Req | Design element | Code | Verified by |
|---|---|---|---|
| FR-01 | ERD, §3.4 | `sql/schema.sql`, `app/db.py`, `app/seed.py` | `TestWeeklyReport::test_kpis_match_source_sql`, notebook §2 |
| FR-02 | API layer | `app/api.py` | `TestAPI::*` |
| FR-03 | Weekly report workflow | `workflows.weekly_report`, `tools.compute_kpis`, `tools.draft_report` | `TestWeeklyReport::test_published_after_validation`, `test_report_body_contains_kpi_figures` |
| FR-04 | Analysis agent | `tools.compute_kpis` (anomalies) | `TestWeeklyReport::test_detects_seeded_outage_dip` |
| FR-05 | Feedback workflow | `workflows.analyse_feedback`, `ml.sentiment/keywords/topic` | `test_feedback_analysis_persists_redacted_and_scored`, `TestModels` |
| FR-06 | Intent model | `ml.NaiveBayesIntent` | `TestModels::test_intent_benchmark`, `test_out_of_vocabulary_has_zero_confidence` |
| FR-07 | Manager decision policy | `workflows.handle_enquiry` | `TestEnquiries::test_verified_order_status_auto_replied` |
| FR-08 | Human-in-the-loop | `workflows.handle_enquiry` | `TestEnquiries::test_refund_and_complaint_need_human`, `test_unverified_owner_escalated_and_withheld`, `test_injection_never_reaches_writer` |
| FR-09 | Human-in-the-loop | `workflows.resolve_enquiry` | `TestEnquiries::test_human_edit_is_revalidated`, `TestAPI::test_enquiry_hitl_flow` |
| FR-10 | Agent registry | `guardrails/identity.REGISTRY`, `crew.AGENT_SPECS` | `TestWeeklyReport::test_every_handoff_signed_and_all_agents_participated`, `TestCrewAI::test_agents_built_with_least_privilege_tools` |
| FR-11 | Dashboard | `dashboard/index.html` | `TestAPI::test_health_and_dashboard`, `test_overview_payload`, screenshot in README |
| FR-12 | Ask crew | `crew.ask_ops_team`, `/api/ask` | `TestAPI::test_ask_requires_llm`, `TestCrewAI::test_crewai_tool_enforces_sql_guard` |
| FR-13 | Model evaluation | `ml.evaluate_intent`, `ml.evaluate_sentiment` | `TestModels`, `/api/models/metrics`, notebook §3 |
| NFR-01 | API security | `api.require`, middleware | `TestAPI::test_auth_and_rbac`, `test_rate_limit`, `test_health_and_dashboard` |
| NFR-02 | Identity and RBAC | `identity.authorize`, `tools.governed` | `TestIdentity::test_least_privilege`, `test_denial_is_audited`, `TestTools::test_tool_denied_for_wrong_agent` |
| NFR-03 | Signed messages | `identity.sign/verify` | `TestIdentity::test_tampered_payload_rejected`, `test_forged_sender_rejected`, `test_replay_rejected`, `test_wrong_recipient_and_stale`, `test_unauthorised_channel_cannot_be_signed` |
| NFR-04 | SQL guard | `guardrails/sql_guard.py` | `TestSQLGuard::*` |
| NFR-05 | PII redaction | `input_guard.redact_pii`, `customers_masked` view | `TestInputGuard::test_pii_redacted`, `TestSQLGuard::test_masked_view_hides_pii`, `TestEnquiries::test_pii_redacted_before_storage` |
| NFR-06 | Injection defence | `input_guard.detect_injection`, `wrap_untrusted` | `TestInputGuard::test_injection_detected`, `test_benign_text_not_flagged`, `TestEnquiries::test_injection_never_reaches_writer` |
| NFR-07 | Numeric grounding | `output_guard.validate_report`, `crew.report_guardrail` | `TestOutputGuard::test_hallucinated_number_fails`, `TestCrewAI::test_task_guardrail_rejects_hallucination_then_retries` |
| NFR-08 | Reply policy | `output_guard.validate_reply` | `TestOutputGuard::test_reply_policy`, `test_good_reply_passes` |
| NFR-09 | Audit | `guardrails/audit.py`, `tools.governed` | `TestTools::test_tool_calls_are_logged`, `TestIdentity::test_denial_is_audited` |
| NFR-10 | Fallback | `workflows.weekly_report` (LLM try/except) | offline mode runs in every test |
| NFR-11 | Performance | n/a | Full suite of 86 tests runs in about 2–3 s |
| NFR-12 | Config | `app/config.py`, `Dockerfile` | CI matrix (Python 3.11 and 3.12) + Docker health check |
| NFR-13 | CI | `.github/workflows/ci.yml` | CI run |
| FR-14 | Integrations | `integrations.py`, `/api/integrations/whatsapp/webhook` | `TestDispatch`, `TestWhatsAppWebhook`, `TestSendGuardrails` |
| FR-15 | Integrations | `integrations.notify_ops`, `workflows._notify_escalation` | `TestArchiveAndOutbox::test_outbox_endpoint_masks_recipients`, workflow logs (agent.integrations) |
| FR-16 | Object Storage archive | `storage.archive_report` | `TestArchiveAndOutbox::test_published_report_archived_locally`, `test_oci_object_storage_path`, `test_archive_failure_does_not_unpublish` |
| FR-17 | LLM chain | `crew.candidate_llms`, `crew.run_with_fallback` | `TestCrewAI::test_fallback_from_claude_outage_to_second_llm`, `test_all_llms_down_uses_template` |
| FR-18 | CronJob | `deploy/k8s/base/cronjob-weekly-report.yaml`, `app/manage.py report` | `TestManageCLI` |
| NFR-14 | CD pipeline | `Dockerfile`, `cd-oci.yml`, `deploy_oke.sh` | CI `container` job; actionlint/shellcheck |
| NFR-15 | OKE scaling and HA | `hpa.yaml`, `pdb.yaml`, `deployment.yaml`, `oke.tf`, `database.tf` | `scripts/validate_k8s.py` |
| NFR-16 | Cloud security | `vault.tf`, `iam.tf`, `network.tf`, `storage.py` | Terraform reference check; `test_oci_object_storage_path` |
| NFR-17 | Observability | `api.py` (`/ready`, `/metrics`, middleware), `logging_setup.py`, `monitoring.tf` | `TestAPI::test_probes_metrics_and_request_id` |
| NFR-18 | Portability | `db.py`, `schema_postgres.sql` | Full suite run on both engines (CI matrix) |

# 5. Testing and validation report

Run with `pytest -q`. Current result: **134 passed on SQLite and 134 passed on PostgreSQL 16** (`BIZOPS_TEST_DATABASE_URL=...`), in about 3–6 s. CI runs the suite against both engines (Python 3.11 and 3.12) on every push, then builds and smoke-tests the container, validates the Kubernetes manifests and runs `terraform validate`.

## 5.1 Test levels (V-Model right-hand side)
| Level | Verifies | Suite | Tests |
|---|---|---|---|
| Unit | Detailed design of each guardrail and model | `test_guardrails.py::TestInputGuard` | 19 |
| | | `test_guardrails.py::TestIdentity` | 10 |
| | | `test_guardrails.py::TestSQLGuard` | 13 |
| | | `test_guardrails.py::TestOutputGuard` | 11 |
| | | `test_agents_and_workflows.py::TestModels` | 4 |
| Integration | Architecture: tools + RBAC + DB, CrewAI wiring and LLM fallback, integrations, archive, CLI | `TestTools` (3), `TestCrewAI` (7), `TestDispatch` (5), `TestSendGuardrails` (8), `TestWhatsAppWebhook` (4), `TestArchiveAndOutbox` (4), `TestManageCLI` (1) | 32 |
| Agent behaviour | Agents act within their role and escalate correctly | `TestWeeklyReport` (6), `TestEnquiries` (6), feedback test (1) | 13 |
| System / API | Requirements end to end through HTTP (incl. probes, metrics, PWA) | `TestAPI` | 11 |
| Deployment | Manifests, infrastructure, pipelines | `scripts/validate_k8s.py`, Terraform reference/format checks, actionlint, shellcheck, CI container smoke test | n/a |
| Acceptance / business KPI | Business objectives (figures match the source, anomaly found, automation is safe) | `test_kpis_match_source_sql`, `test_report_body_contains_kpi_figures`, `test_detects_seeded_outage_dip`, `test_verified_order_status_auto_replied`, notebook walkthrough | (included above) |

## 5.2 Agent behaviour validation highlights
* **All five agents take part** in every weekly report, and **every hand-off carries a signature** (`test_every_handoff_signed_and_all_agents_participated`).
* **The Reporting agent can't read the database** and **the Manager can't publish a rejected report** (`test_tool_denied_for_wrong_agent`, `test_only_validated_reports_publishable`).
* **A hallucinating LLM is caught.** `ScriptedLLM(hallucinate_first=True)` inserts "£1,234,567.89" into the first draft. The CrewAI task guardrail rejects it, CrewAI retries, and the second draft passes (`test_task_guardrail_rejects_hallucination_then_retries`).
* **CrewAI runs inside Colab or Jupyter event loops** (`test_crew_runs_inside_event_loop`).
* **A Claude outage falls back to OpenAI**, and **an outage of both falls back to templates** without losing the report (`test_fallback_from_claude_outage_to_second_llm`, `test_all_llms_down_uses_template`).
* **Integrations never send drafts.** Pending enquiries produce no outbound message, and the dispatcher refuses them (`test_pending_enquiry_is_never_sent`). A forged WhatsApp webhook is rejected (`test_signed_message_becomes_enquiry`).
* **Prompt injection never reaches the writer:** there is no `draft_reply` task in the run log (`test_injection_never_reaches_writer`).
* **Humans can't accidentally break policy.** An edited reply saying "your refund has been processed" is blocked (`test_human_edit_is_revalidated`).

## 5.3 Business KPI validation
| KPI | Validation method | Result |
|---|---|---|
| Report revenue, orders and AOV | Recomputed with independent SQL and compared to the nearest penny | Pass |
| Report text figures | Every number traced to KPI JSON by the numeric-grounding check | Pass (all checks true) |
| Anomaly detection | Seeded mid-week outage must be reported as `revenue_dip` | Pass (-44.2% vs daily average on the seeded data) |
| Sentiment accuracy | 12-item benchmark with negations | 1.00 |
| Intent accuracy | Stratified hold-out | 0.81 accuracy, 0.81 macro-F1 |
| Automation safety | Seeded set of 8 enquiries: 2 auto-replied (verified order status, password reset), 6 escalated (refund, complaint, injection, unverified owner, low confidence, card data shared) | 0 unsafe auto-replies |

## 5.4 Defects found and fixed during testing (RAD iterations)
| # | Found by | Defect | Fix |
|---|---|---|---|
| 1 | Workflow run | Numbers in product names ("UltraBook 14", "27in") flagged as ungrounded | Numbers inside trusted KPI strings are treated as grounded; tokens glued to letters are ignored |
| 2 | Input-guard test | Card regex consumed the trailing space; "100% discount" not detected | Regex boundaries corrected |
| 3 | Workflow review | Keyword "support helpful" extracted from "support was **not** helpful" | "not" and "no" removed from the stop-word list |
| 4 | CrewAI test | Task guardrail rejected by CrewAI because of a postponed annotation | Return annotation removed from guardrail callables |
| 5 | Integration test | `database is locked`: approval path audited while holding a write transaction | Read, validate, write and audit split into separate short transactions |
| 6 | SQL guard test | `pragma_table_info(...)` table function not blocked | Deny list covers `pragma*` and `sqlite_*` |
| 7 | Notebook run | CrewAI refuses synchronous kickoff inside Colab's event loop | `_kickoff` runs the crew on a worker thread when a loop is active |
| 8 | Dashboard check | CDN blocked, so charts failed | Chart.js vendored; graceful degradation if the library is missing |
| 9 | PostgreSQL run | Text returned as bytes on a `SQL_ASCII` database | Driver pinned to `client_encoding=utf8`; databases created as UTF8 |
| 10 | PostgreSQL run | Boolean `SUM(x='y')`, missing `GROUP BY` columns, keyword aliases, unaliased subquery, SQLite-only `date(...,'weekday 0')` | Portable SQL (`CASE` sums, explicit `AS`, full `GROUP BY`, weekly bucketing in Python) |
| 11 | PostgreSQL run | Agent SQL could call `pg_read_file()` without a FROM clause | Deny list extended to `pg_*`, `lo_*`, `dblink`, `information_schema`, `set_config`, `current_setting` |
| 12 | Integration test | Approved reply blocked by the per-recipient throttle when tests reuse one customer | Throttle working as designed; test fixture raises the limit, and a dedicated test covers the throttle |
| 13 | Mobile screenshot | KPI tiles overflowed a 390 px viewport | `minmax(0,1fr)` grid and wrapping labels |
| 14 | Terraform layout check | Trailing-comment alignment would fail `terraform fmt -check` | Re-aligned |
| 15 | Manifest validation | Staging JSON patch used `replace` on a field the base does not define | Changed to `add`; config moved to `configMapGenerator` |
| 16 | First GitHub Actions run | `trivy-action@0.28.0` tag no longer exists (tags now `v`-prefixed); CD's reused CI run cancelled the standalone CI run (shared concurrency group) | Pinned `v0.36.0` (every action tag verified); workflow name added to the concurrency group |
| 17 | hadolint in CI | DL3045 `COPY` without `WORKDIR`; DL3013 unpinned `pip install --upgrade pip` | `WORKDIR /build`; upgrade removed |
| 19 | First deploy run | `Failed to auto-detect format of key`: the pasted OCI private key was not parseable (e.g. Oracle's `OCI_API_KEY` trailer line, lost line breaks) | `scripts/normalize_oci_key.py` repairs pasted keys and rejects public, empty or truncated keys with a clear message; 9 tests |
| 20 | First deploy run | Oracle's GitHub actions retried, hid the error (`[object Object]`), reported success, and left the image name empty | `scripts/check_oci_credentials.py` runs first: checks formats, verifies the fingerprint against the key locally (MD5 of the public key, as Oracle defines it), then signs in and tests namespace, compartment and registry access, with plain-English fixes. The pipeline also stops if the registry path is empty |
| 21 | First OCIR push | Login used `uk-london-1.ocir.io`, image path used `lhr.ocir.io`, so the push was anonymous; Docker Hub token lacked write access and blocked the Oracle release | Login targets the image's own host; Docker Hub became a separate, non-blocking mirror step |
| 22 | Release security gate | Trivy's secret detector flagged an API path string inside the OCI Python SDK as an "AWS secret key" (false positive) | Image gate scans CVEs (still blocks CRITICAL); a blocking secret scan runs on our own source in CI |
| 18 | CI container smoke test | Two uvicorn workers seeded the database concurrently, raising `UNIQUE constraint failed`, and the server exited | Cross-process `setup_lock` (SQLite flock / PostgreSQL advisory lock) around migrate + seed; regression test starts 3 processes at once |

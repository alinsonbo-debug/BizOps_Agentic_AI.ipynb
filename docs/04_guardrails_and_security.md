# 4. Guardrails, security and compliance

## 4.1 Defence in depth
| # | Layer | Threats addressed | Mechanism | Code |
|---|---|---|---|---|
| 1 | API boundary | Unauthenticated access, abuse, malformed input | API key → role (viewer, analyst, admin), per-key rate limit, Pydantic schemas (regex order refs, length caps, rating ranges), security headers | `app/api.py` |
| 2 | Input guard | PII leakage, prompt injection, control-character smuggling, oversized payloads | Regex PII redaction (cards checked with Luhn), 8 injection detectors (override, reveal prompt, role hijack, jailbreak, fake delimiters, SQL injection, privilege escalation, discount fraud), truncation, abuse flag, spotlighting fences | `guardrails/input_guard.py` |
| 3 | Identity and RBAC | Excessive agency, privilege escalation | Per-agent least-privilege permissions; `@governed` tool decorator; denials audited | `guardrails/identity.py`, `tools.py` |
| 4 | Secure agent communication | Tampering, spoofing, replay, unauthorised channels | HMAC-SHA256 signed envelopes; nonce and timestamp checks; `message:<recipient>` permission | `guardrails/identity.py` |
| 5 | Data access | SQL injection by or through an agent, data exfiltration, writes | SELECT/WITH only, single statement, no comments, keyword deny list (incl. `pragma*`, `sqlite_*`, `pg_*`, `lo_*`, `dblink`, `information_schema`, `set_config`), table allow-list per identity, LIMIT, **read-only connection** (SQLite `mode=ro` / PostgreSQL read-only transaction + 5 s statement timeout), masked PII view | `guardrails/sql_guard.py` |
| 6 | Output guard | Hallucinated figures, PII leakage, over-promising, phishing links, prompt leakage | Numeric grounding against KPIs; required sections; reply policy (no refund, discount, guarantee or compensation commitments; no foreign order refs; link allow-list); leakage markers | `guardrails/output_guard.py` |
| 7 | CrewAI task guardrail | LLM output that fails policy | Output guard wired into `Task(guardrail=...)` with `guardrail_max_retries=2`, then deterministic fallback | `crew.py` |
| 8 | Human-in-the-loop | High-impact or uncertain actions | Escalation on refund or complaint intent, confidence below threshold, injection, abuse, unverified ownership, financial PII shared, failed validation. Human edits are **re-validated** | `workflows.py` |
| 9 | Customer identity | Disclosing someone else's order | Order details released only if the enquirer's email owns the order | `tools.lookup_order` |
| 10 | Audit | Non-repudiation, forensics | `agent_task_logs` (with message signatures) and `guardrail_events` | `guardrails/audit.py` |
| 11 | Outbound integrations | Sending drafts, wrong recipient, SSRF, spam, secret leakage | Only `auto_replied` / `approved` replies, re-validated at dispatch; recipient fixed to the enquiry's own contact; email / E.164 checks; HTTPS + host allow-list for webhooks; webhook URL paths never stored; per-recipient hourly throttle; dry-run unless `BIZOPS_INTEGRATIONS_LIVE` | `integrations.py` |
| 12 | Inbound WhatsApp | Forged webhooks | `X-Hub-Signature-256` HMAC verification (rejects when no secret is configured); messages then enter the normal input guard | `api.py`, `integrations.py` |
| 13 | LLM resilience | Provider outage / degraded output | Claude → OpenAI → template chain, each fallback audited | `crew.py` |
| 14 | Cloud platform | Credential theft, lateral movement, vulnerable images | OCI Vault secrets; OKE Workload Identity scoped to one bucket; private subnets; DB reachable only from workers; restricted Pod Security; Trivy gate; least-privilege CI/CD IAM and RBAC | `deploy/terraform/oci/`, `deploy/k8s/` |

## 4.2 OWASP Top 10 for LLM Applications (2025) mapping
| OWASP LLM risk | Mitigation in this system |
|---|---|
| LLM01 Prompt injection | Input-guard detectors; suspicious enquiries never reach the writer or LLM; spotlighting fences; validation of outputs |
| LLM02 Sensitive information disclosure | PII redaction before storage or model use; masked customer view; output PII scan; ownership check |
| LLM03 Supply chain | Pinned requirement ranges; Chart.js vendored with its licence; CI builds from scratch |
| LLM04 Data and model poisoning | Training data is version-controlled code; feedback flagged as injection is marked `flagged=1` and noted in reports |
| LLM05 Improper output handling | Output guard; the dashboard escapes all HTML; markdown rendered escape-first; numbers grounded |
| LLM06 Excessive agency | Least-privilege tools; read-only DB for agents; no money movement; human approval for risky actions; only validated reports are publishable |
| LLM07 System prompt leakage | Leakage markers in the output guard; "reveal system prompt" detector |
| LLM08 Vector and embedding weaknesses | Not applicable (no RAG store); `/api/ask` uses guarded SQL instead |
| LLM09 Misinformation | Numeric grounding; independent Validation agent; KPIs computed by deterministic tools |
| LLM10 Unbounded consumption | Rate limit per key; input length caps; `max_iter` on agents; guardrail retry caps; SQL row LIMIT |

## 4.3 UK GDPR / data-protection considerations
| Principle | Implementation |
|---|---|
| Data minimisation | Agents receive aggregates and masked views, not raw customer records |
| Storage limitation | Free text is stored after redaction; card and phone numbers are never persisted |
| Integrity and confidentiality | RBAC, signed messages, read-only analytics connection, secrets via environment variables |
| Accountability | Audit trail of who (agent or human role) did what, when and why |
| Automated decision-making (Art. 22) | No legally significant decision is automated: refunds and complaints always involve a human |

## 4.4 Residual risks and recommendations
* Regex detectors can be evaded by novel phrasing. For production, add an ML injection classifier and keep human review for anything flagged.
* The dev API keys and master secret are defaults. Rotate them via environment variables, ideally from a secret manager.
* The in-memory API rate limiter is per pod. The API Gateway's per-client rate limit is the global control; add Redis if exact per-key limits across pods are needed.
* The app connects to PostgreSQL as the admin user created by Terraform. For tighter least privilege, create an application role and a SELECT-only role, then set `DATABASE_URL_READONLY` for agent analytics.

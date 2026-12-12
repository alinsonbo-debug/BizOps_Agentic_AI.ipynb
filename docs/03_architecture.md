# 3. System and architecture design

## 3.1 Logical architecture
| Layer | Responsibility | Implementation |
|---|---|---|
| Presentation | Dashboard for managers and analysts | `dashboard/index.html` (vanilla JS, Chart.js, all output HTML-escaped) |
| Integration | REST API, auth, validation, rate limiting | FastAPI (`app/api.py`), Pydantic models |
| Orchestration | Workflows, signed hand-offs, human-in-the-loop policy | `app/workflows.py` (`Orchestrator`) |
| Agents | Role, goal, backstory, tools, LLM | CrewAI (`app/crew.py`); identities in `app/guardrails/identity.py` |
| Tools | Governed capabilities | `app/tools.py` (`@governed` decorator) |
| Intelligence | Sentiment, keywords, topics, intent | `app/ml.py` |
| Guardrails | Input, identity, SQL, output, human-in-the-loop, audit | `app/guardrails/*` |
| Persistence | Relational store | SQLite locally (`sql/schema.sql`); OCI Database with PostgreSQL in production (`sql/schema_postgres.sql`) behind one `db.Conn` abstraction |
| Integrations | Outbound and inbound channels | `app/integrations.py` (SMTP, WhatsApp Cloud API, webhooks) |
| Archive | Report retention | `app/storage.py` (OCI Object Storage via workload identity) |
| Deployment | Containers on OKE | See [08_cloud_deployment_oci.md](08_cloud_deployment_oci.md) |

## 3.2 Agent design (identity-aware)
| Agent | CrewAI role | Responsibilities | Tools | Data rights | May message |
|---|---|---|---|---|---|
| `agent.manager` | Operations Manager | Plans, routes, final publish or escalate decision | `publish_report` | write `reports` (publish only validated reports) | research, analysis, reporting, validation |
| `agent.research` | Business Data Researcher | Retrieves facts | `fetch_sales`, `fetch_feedback`, `run_readonly_sql`, `lookup_order` | **read-only**: sales, feedback, products, enquiries, `customers_masked` | analysis, reporting, manager |
| `agent.analysis` | Business Analyst | KPIs, anomalies, sentiment, intent | `compute_kpis`, `analyse_sentiment`, `classify_intent` | write `customer_feedback` scores; no raw table reads | reporting, manager |
| `agent.reporting` | Report and Response Writer | Writes reports and replies from supplied facts | `draft_report`, `draft_reply` | none | validation, manager |
| `agent.validation` | Quality and Compliance Validator | Independent checks, veto power | `validate_report`, `validate_reply` | read `reports` | manager, reporting |
| `agent.integrations` | Integrations Dispatcher | Delivers final replies (Email, WhatsApp), posts ops notifications | `dispatch_reply`, `send_message`, `notify_ops` (none exposed to the LLM) | read `service_enquiries`, write `outbound_messages` | manager |

**Separation of duties:** the agent that writes can't validate, the agent that validates can't publish, and only the Manager publishes, and only reports marked *validated* (`tools.publish_report`). Only the Integrations agent can send messages, and only final (auto-replied or human-approved) replies to the enquiry's own contact. No agent can execute payments or refunds.

### Identity mechanics
* **Identity:** an immutable `AgentIdentity(agent_id, role, permissions)`, registered in the `agents` table. Only a key *fingerprint* is stored.
* **Keys:** `HMAC-SHA256(master_secret, "agent-key:" + agent_id)`, derived at runtime and never persisted.
* **Execution context:** the orchestrator binds the active identity with `identity.acting_as(...)` (a context variable). Tools resolve the caller from that context, so a tool can't run anonymously. CrewAI tool wrappers bind the owning agent's identity inside `_run`.
* **Secure communication:** each hand-off is an `AgentMessage` with sender, recipient, run_id, intent, payload, timestamp, nonce and signature. The receiver checks the signature (integrity and authenticity), the recipient, freshness (5 minutes), replay (nonce cache) and channel permission (`message:<recipient>`).
* **Decision validation:** the Validation agent independently re-checks drafts. The Manager decision policy is deterministic code, not an LLM opinion.

## 3.3 Workflow sequence (weekly report)
```mermaid
sequenceDiagram
  autonumber
  participant M as Manager
  participant R as Research
  participant A as Analysis
  participant W as Reporting
  participant V as Validation
  participant DB as SQL
  M->>R: signed(gather_data: period, previous period)
  R->>DB: read-only queries (fetch_sales ×2, fetch_feedback ×2)
  R->>A: signed(analyse: data)
  A->>A: compute_kpis (revenue, AOV, refund rate, anomalies, sentiment, themes)
  A->>W: signed(write_report: kpis)
  W->>W: draft (CrewAI+LLM with task guardrail, or deterministic writer)
  W->>V: signed(validate: markdown)
  V->>V: validate_report (sections, numeric grounding, PII, leakage, length)
  alt failed
    V->>W: signed(revise: issues)  (up to 2 retries, then template fallback)
  end
  V->>M: signed(verdict)
  M->>DB: publish_report (only if validated), else escalate to a human
```

## 3.4 Data design
```mermaid
erDiagram
  customers ||--o{ sales_transactions : places
  products ||--o{ sales_transactions : "sold in"
  customers ||--o{ customer_feedback : gives
  reports ||--o{ agent_task_logs : "same run_id"
  agents ||--o{ agent_task_logs : performs
  agents ||--o{ guardrail_events : triggers
  service_enquiries ||--o{ outbound_messages : "delivered as"
  customers {
    int customer_id PK
    text full_name
    text email UK
    text region
    text segment
  }
  products {
    int product_id PK
    text sku UK
    text name
    text category
    real unit_price
  }
  sales_transactions {
    int transaction_id PK
    text order_ref UK
    int customer_id FK
    int product_id FK
    int quantity
    real revenue
    text channel
    text region
    text status
    text transaction_ts
  }
  customer_feedback {
    int feedback_id PK
    int customer_id FK
    int rating
    text feedback_text
    real sentiment_score
    text sentiment_label
    text keywords
    text topic
    int pii_redacted
    int flagged
  }
  reports {
    int report_id PK
    text run_id
    text period_start
    text period_end
    text body_markdown
    text kpis_json
    text status
    text validation_json
    text generated_by
    text approved_by
    text mode
  }
  service_enquiries {
    int enquiry_id PK
    text order_ref
    text message
    text intent
    real intent_confidence
    text draft_reply
    text final_reply
    text status
    text channel
    text customer_phone
    text guardrail_notes
  }
  agents {
    text agent_id PK
    text role
    text permissions
    text key_fingerprint
  }
  agent_task_logs {
    int log_id PK
    text run_id
    text workflow
    text agent_id
    text task_name
    text action
    text outcome
    int duration_ms
    text signature
  }
  guardrail_events {
    int event_id PK
    text run_id
    text guardrail
    text severity
    text actor
    text detail
    text action_taken
  }
  outbound_messages {
    int message_id PK
    int enquiry_id FK
    text channel
    text recipient
    text body
    text status
    text provider_ref
    text created_by
  }
```
CHECK constraints enforce valid enums and ranges, such as rating 1–5, revenue ≥ 0 and the status vocabularies. Free text is stored **after** redaction. Agents read customers only through the `customers_masked` view, which exposes initial + `***`, region and segment.

**Seed data:** `app/seed.py` generates 12 weeks of data deterministically (seed 42): about 2,700 transactions, 240 customers, 10 products, and about 350 feedback items. It deliberately plants a promotion spike, a mid-week outage in the last week (the revenue-dip anomaly), a rise in negative sentiment, a feedback item containing PII, and a prompt-injection attempt.

## 3.5 Model selection, configuration, training and evaluation
| Model | Selection rationale | Configuration | Evaluation (current) |
|---|---|---|---|
| Sentiment: lexicon with negation (3-token window, ×-0.74), intensifiers and VADER-style normalisation | Explainable, deterministic, no download or GPU, good for short retail feedback | Labels: ≥ 0.15 positive, ≤ -0.15 negative | 12-sentence benchmark including negations: **accuracy 1.00** |
| Keywords: stop-word filtered unigram + bigram frequency with de-duplication | Cheap, interpretable themes for managers | top k = 5 per item | Visual inspection plus report usage |
| Topic: rule sets (delivery, quality, pricing, service, app) | Maps to business owners | Ties → `general` | Used in recommendations |
| Intent: Multinomial Naive Bayes (unigrams + bigrams, light stemming, Laplace α = 1) | Trains in milliseconds in Colab, gives probabilities for the human-in-the-loop threshold, works with tiny labelled sets | 5 intents, 76 labelled examples; out-of-vocabulary input → confidence 0 | Stratified 75/25 hold-out: **accuracy 0.81, macro-F1 0.81** |

**Operational integration:** an intent confidence below `BIZOPS_AUTO_REPLY_MIN_CONFIDENCE` (0.60) forces human review, so model uncertainty turns into a safe action rather than a wrong reply. **LLM** (optional) writes prose only. It gets KPI JSON as *trusted* facts and customer text inside an *untrusted* fence, and its output must pass the same validators.

**Improvement path:** add labelled enquiries from the approval queue (each human decision is a training label), re-run `ml.evaluate_intent()`, and swap in a transformer classifier if the volume justifies it. The interface (`predict → (label, confidence)`) stays the same.

## 3.6 LLM configuration
`LLM_MODEL` (primary, e.g. `anthropic/claude-sonnet-5-5`) and `LLM_FALLBACK_MODEL` (e.g. `openai/gpt-4o-mini`) form a chain tried in order by `crew.run_with_fallback`. Each failure (outage, quota, guardrail exhaustion) is logged as an `llm_fallback` guardrail event. If the whole chain fails, the deterministic writer is used, so a report is never lost to an LLM outage. The writer actually used is recorded on the report (`validation_json.writer`, e.g. `llm:openai/gpt-4o-mini`).

## 3.7 Security architecture
See [04_guardrails_and_security.md](04_guardrails_and_security.md).

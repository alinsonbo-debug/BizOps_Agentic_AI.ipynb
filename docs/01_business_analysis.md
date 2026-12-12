# 1. Business analysis

## 1.1 Context
A mid-sized digital services company runs retail, logistics and internal platforms. It can't afford dedicated analytics and customer-operations teams, so three repetitive jobs eat skilled staff time:

| Pain point | Today | Cost of the status quo |
|---|---|---|
| Weekly performance report | An analyst exports CSVs, builds pivot tables and writes the commentary by hand (around half a day a week) | Slow, inconsistent, and errors creep into the figures |
| Customer feedback analysis | Feedback is read ad hoc, and themes are spotted late | Problems such as delivery delays or app crashes surface weeks late |
| Routine service enquiries | Every email is read and answered manually | Slow replies to simple questions; staff tied up on "where is my order?" |

## 1.2 Objectives (SMART)
| ID | Objective | Measure (validated in tests or dashboard) |
|---|---|---|
| OBJ-1 | Produce the weekly report automatically, with figures that exactly match the source data | Report generated in under 5 s; 100% of figures pass the numeric-grounding check |
| OBJ-2 | Turn every feedback item into structured sentiment, keyword and topic data | 100% of new feedback scored on ingestion; sentiment benchmark ≥ 90% |
| OBJ-3 | Resolve routine, low-risk enquiries without a human | Automation rate shown on the dashboard; 0 unsafe auto-replies |
| OBJ-4 | Keep humans in control of risky actions | Refunds, complaints, low-confidence or suspicious messages always go to a human |
| OBJ-5 | Provide an auditable trail of every agent action | 100% of tool calls and hand-offs logged with the agent's identity and a signature |

## 1.3 Stakeholders
| Stakeholder | Interest | How the system serves them |
|---|---|---|
| Senior management | Trustworthy weekly KPIs and risks | Published, validated reports; dashboard KPIs |
| Operations / customer-service lead | Faster replies, fewer routine tickets | Auto-replies plus an approval queue for the rest |
| Business analyst (power user) | Ad-hoc questions, data access | REST API, read-only SQL via the Research agent, `/api/ask` |
| Customers | Fast, accurate, safe answers | Verified order details only, no over-promising |
| IT / security / DPO | Data protection, least privilege, auditability | PII redaction, RBAC, signed messages, audit tables |

## 1.4 Scope
**In scope:** sales and feedback analytics, weekly reports, feedback ingestion, routine enquiry triage and replies, human approval, audit, dashboard, REST API.
**Out of scope:** payment and refund execution (agents may never move money), outbound email delivery (the reply text is produced and stored, and an integration point is documented), real-time streaming.

## 1.5 Business process (to-be)
```mermaid
flowchart TD
  S[Monday 07:00 or button press] --> M[Manager agent plans the period]
  M --> R[Research: sales and feedback from SQL]
  R --> A[Analysis: KPIs, anomalies, sentiment themes]
  A --> W[Reporting: draft report]
  W --> V{Validation: figures grounded? policy OK?}
  V -- no --> W
  V -- yes --> P[Manager publishes]
  V -- still failing --> H[Human review]
  E[Customer enquiry] --> G[Guardrails: PII, injection]
  G -->|suspicious| H
  G --> I[Analysis: intent + confidence]
  I --> O[Research: order lookup + ownership check]
  O --> D[Reporting: reply draft]
  D --> V2{Validation + risk policy}
  V2 -- low risk --> AUTO[Auto-reply]
  V2 -- risky / uncertain --> H
```

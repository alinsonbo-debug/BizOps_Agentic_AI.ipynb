-- BizOps Agentic Platform - relational schema (SQLite dialect, ANSI-compatible types)
-- Core tables required by the brief: sales_transactions, customer_feedback, reports, agent_task_logs.
-- Supporting tables: customers, products, service_enquiries, agents, guardrail_events, outbound_messages.
-- PostgreSQL equivalent (OCI Database with PostgreSQL): sql/schema_postgres.sql

PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS customers (
    customer_id     INTEGER PRIMARY KEY,
    full_name       TEXT    NOT NULL,
    email           TEXT    NOT NULL UNIQUE,
    region          TEXT    NOT NULL,
    segment         TEXT    NOT NULL CHECK (segment IN ('consumer','smb','enterprise')),
    created_at      TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS products (
    product_id      INTEGER PRIMARY KEY,
    sku             TEXT    NOT NULL UNIQUE,
    name            TEXT    NOT NULL,
    category        TEXT    NOT NULL,
    unit_price      REAL    NOT NULL CHECK (unit_price >= 0)
);

CREATE TABLE IF NOT EXISTS sales_transactions (
    transaction_id  INTEGER PRIMARY KEY,
    order_ref       TEXT    NOT NULL UNIQUE,
    customer_id     INTEGER NOT NULL REFERENCES customers(customer_id),
    product_id      INTEGER NOT NULL REFERENCES products(product_id),
    quantity        INTEGER NOT NULL CHECK (quantity > 0),
    unit_price      REAL    NOT NULL CHECK (unit_price >= 0),
    discount        REAL    NOT NULL DEFAULT 0 CHECK (discount >= 0 AND discount < 1),
    revenue         REAL    NOT NULL CHECK (revenue >= 0),
    channel         TEXT    NOT NULL CHECK (channel IN ('web','mobile','marketplace','b2b')),
    region          TEXT    NOT NULL,
    status          TEXT    NOT NULL CHECK (status IN ('completed','shipped','processing','refunded','cancelled')),
    transaction_ts  TEXT    NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_sales_ts ON sales_transactions(transaction_ts);

CREATE TABLE IF NOT EXISTS customer_feedback (
    feedback_id     INTEGER PRIMARY KEY,
    customer_id     INTEGER REFERENCES customers(customer_id),
    order_ref       TEXT,
    channel         TEXT    NOT NULL,
    rating          INTEGER CHECK (rating BETWEEN 1 AND 5),
    feedback_text   TEXT    NOT NULL,      -- stored AFTER PII redaction
    sentiment_score REAL,                  -- -1.0 .. +1.0
    sentiment_label TEXT    CHECK (sentiment_label IN ('positive','neutral','negative')),
    keywords        TEXT,                  -- comma separated
    topic           TEXT,
    pii_redacted    INTEGER NOT NULL DEFAULT 0,
    flagged         INTEGER NOT NULL DEFAULT 0, -- 1 = guardrail flagged (e.g. prompt injection)
    submitted_at    TEXT    NOT NULL,
    analysed_at     TEXT
);
CREATE INDEX IF NOT EXISTS ix_feedback_ts ON customer_feedback(submitted_at);

CREATE TABLE IF NOT EXISTS reports (
    report_id       INTEGER PRIMARY KEY,
    run_id          TEXT    NOT NULL,
    report_type     TEXT    NOT NULL CHECK (report_type IN ('weekly_performance','feedback_insights')),
    period_start    TEXT    NOT NULL,
    period_end      TEXT    NOT NULL,
    title           TEXT    NOT NULL,
    body_markdown   TEXT    NOT NULL,
    kpis_json       TEXT    NOT NULL,
    status          TEXT    NOT NULL CHECK (status IN ('draft','validated','rejected','published')),
    validation_json TEXT,
    generated_by    TEXT    NOT NULL,      -- agent id
    approved_by     TEXT,                  -- agent id or human role
    mode            TEXT    NOT NULL,      -- 'crewai-llm' or 'offline'
    archive_uri     TEXT,                  -- OCI Object Storage (or local) copy of the published report
    created_at      TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS service_enquiries (
    enquiry_id      INTEGER PRIMARY KEY,
    channel         TEXT    NOT NULL DEFAULT 'api' CHECK (channel IN ('api','web','email','whatsapp')),
    customer_email  TEXT,
    customer_phone  TEXT,
    order_ref       TEXT,
    message         TEXT    NOT NULL,      -- stored AFTER PII redaction
    intent          TEXT,
    intent_confidence REAL,
    draft_reply     TEXT,
    final_reply     TEXT,
    status          TEXT    NOT NULL CHECK (status IN ('received','auto_replied','pending_approval','approved','rejected','blocked')),
    guardrail_notes TEXT,
    received_at     TEXT    NOT NULL,
    resolved_at     TEXT,
    resolved_by     TEXT
);

CREATE TABLE IF NOT EXISTS agents (
    agent_id        TEXT    PRIMARY KEY,
    role            TEXT    NOT NULL,
    permissions     TEXT    NOT NULL,      -- JSON array
    key_fingerprint TEXT    NOT NULL,      -- first 12 hex of HMAC key hash (never the key)
    active          INTEGER NOT NULL DEFAULT 1,
    registered_at   TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS agent_task_logs (
    log_id          INTEGER PRIMARY KEY,
    run_id          TEXT    NOT NULL,
    workflow        TEXT    NOT NULL,
    agent_id        TEXT    NOT NULL,
    task_name       TEXT    NOT NULL,
    action          TEXT    NOT NULL,      -- e.g. tool call / message / decision
    input_summary   TEXT,
    output_summary  TEXT,
    outcome         TEXT    NOT NULL CHECK (outcome IN ('success','failure','denied','retry','escalated')),
    duration_ms     INTEGER,
    signature       TEXT,                  -- HMAC of the inter-agent message, when applicable
    created_at      TEXT    NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_logs_run ON agent_task_logs(run_id);

CREATE TABLE IF NOT EXISTS guardrail_events (
    event_id        INTEGER PRIMARY KEY,
    run_id          TEXT,
    guardrail       TEXT    NOT NULL,      -- input / pii / injection / rbac / sql / output / hitl / signature / rate_limit
    severity        TEXT    NOT NULL CHECK (severity IN ('info','warning','critical')),
    actor           TEXT    NOT NULL,      -- agent id or api role
    detail          TEXT    NOT NULL,
    action_taken    TEXT    NOT NULL,      -- redacted / blocked / escalated / allowed / retried
    created_at      TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS outbound_messages (
    message_id      INTEGER PRIMARY KEY,
    enquiry_id      INTEGER REFERENCES service_enquiries(enquiry_id),
    channel         TEXT    NOT NULL CHECK (channel IN ('email','whatsapp','webhook')),
    recipient       TEXT    NOT NULL,
    subject         TEXT,
    body            TEXT    NOT NULL,
    status          TEXT    NOT NULL CHECK (status IN ('dry_run','sent','failed','blocked')),
    provider_ref    TEXT,
    detail          TEXT,
    created_by      TEXT    NOT NULL,      -- agent id
    created_at      TEXT    NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_outbound_recipient ON outbound_messages(recipient, created_at);

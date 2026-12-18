CREATE TABLE chat_visitors (
    id TEXT PRIMARY KEY,
    credential_digest TEXT UNIQUE,
    created_at REAL NOT NULL
);
CREATE TABLE chat_customers (
    id TEXT PRIMARY KEY,
    workspace TEXT NOT NULL,
    created_at REAL NOT NULL,
    UNIQUE(workspace, id)
);
CREATE TABLE chat_identities (
    workspace TEXT NOT NULL,
    customer_id TEXT NOT NULL,
    identity_kind TEXT NOT NULL CHECK(identity_kind IN ('mobile','bale')),
    identity_key TEXT NOT NULL,
    contact_ciphertext TEXT,
    verified_at REAL NOT NULL,
    UNIQUE(workspace, identity_kind, identity_key),
    UNIQUE(workspace, customer_id, identity_kind),
    FOREIGN KEY(workspace, customer_id) REFERENCES chat_customers(workspace, id)
);
CREATE TABLE chat_conversations (
    id TEXT PRIMARY KEY,
    visitor_id TEXT NOT NULL REFERENCES chat_visitors(id),
    session_id TEXT UNIQUE REFERENCES sessions(id) ON DELETE SET NULL,
    workspace TEXT,
    customer_id TEXT,
    created_at REAL NOT NULL,
    UNIQUE(workspace, id),
    FOREIGN KEY(workspace, customer_id) REFERENCES chat_customers(workspace, id)
);
CREATE TABLE chat_consents (
    workspace TEXT NOT NULL,
    customer_id TEXT NOT NULL,
    purpose TEXT NOT NULL,
    channel TEXT NOT NULL,
    notice_version TEXT NOT NULL,
    conversation_id TEXT NOT NULL,
    granted_at REAL NOT NULL,
    withdrawn_at REAL,
    FOREIGN KEY(workspace, customer_id) REFERENCES chat_customers(workspace, id),
    FOREIGN KEY(workspace, conversation_id) REFERENCES chat_conversations(workspace, id)
);
CREATE UNIQUE INDEX chat_current_consent ON chat_consents(workspace,customer_id,purpose,channel)
    WHERE withdrawn_at IS NULL;
CREATE TABLE chat_stages (
    workspace TEXT NOT NULL,
    id TEXT NOT NULL,
    label TEXT NOT NULL,
    position INTEGER NOT NULL,
    terminal INTEGER NOT NULL CHECK(terminal IN (0,1)),
    capacity INTEGER CHECK(capacity > 0),
    PRIMARY KEY(workspace,id)
);
CREATE TABLE chat_leads (
    id TEXT PRIMARY KEY,
    workspace TEXT NOT NULL,
    customer_id TEXT NOT NULL,
    conversation_id TEXT NOT NULL,
    stage TEXT NOT NULL,
    advisor_id INTEGER,
    closed_at REAL,
    created_at REAL NOT NULL,
    UNIQUE(workspace,id),
    FOREIGN KEY(workspace, customer_id) REFERENCES chat_customers(workspace,id),
    FOREIGN KEY(workspace, conversation_id) REFERENCES chat_conversations(workspace,id),
    FOREIGN KEY(workspace, stage) REFERENCES chat_stages(workspace,id)
);
CREATE UNIQUE INDEX chat_one_active_lead ON chat_leads(workspace,customer_id) WHERE closed_at IS NULL;
CREATE INDEX chat_advisor_capacity ON chat_leads(workspace,advisor_id,stage) WHERE closed_at IS NULL;
CREATE TABLE chat_requirements (
    workspace TEXT NOT NULL,
    lead_id TEXT NOT NULL,
    conversation_id TEXT NOT NULL,
    payload TEXT NOT NULL,
    created_at REAL NOT NULL,
    FOREIGN KEY(workspace, lead_id) REFERENCES chat_leads(workspace,id),
    FOREIGN KEY(workspace, conversation_id) REFERENCES chat_conversations(workspace,id)
);
CREATE TABLE chat_intake_requests (
    workspace TEXT NOT NULL,
    request_id TEXT NOT NULL,
    conversation_id TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    lead_id TEXT NOT NULL,
    PRIMARY KEY(workspace,request_id),
    FOREIGN KEY(workspace, conversation_id) REFERENCES chat_conversations(workspace,id),
    FOREIGN KEY(workspace, lead_id) REFERENCES chat_leads(workspace,id)
);
CREATE TABLE chat_activities (
    id INTEGER PRIMARY KEY,
    workspace TEXT NOT NULL,
    lead_id TEXT,
    customer_id TEXT,
    actor TEXT NOT NULL,
    action TEXT NOT NULL,
    details TEXT NOT NULL,
    created_at REAL NOT NULL,
    FOREIGN KEY(workspace, lead_id) REFERENCES chat_leads(workspace,id),
    FOREIGN KEY(workspace, customer_id) REFERENCES chat_customers(workspace,id)
);
CREATE INDEX chat_activity_workspace ON chat_activities(workspace,id);
CREATE TABLE chat_usage (
    id TEXT PRIMARY KEY,
    workspace TEXT NOT NULL,
    conversation_id TEXT NOT NULL,
    billing_month TEXT NOT NULL,
    model TEXT NOT NULL,
    reserved_usd_micros INTEGER NOT NULL CHECK(reserved_usd_micros > 0),
    input_tokens INTEGER CHECK(input_tokens >= 0),
    output_tokens INTEGER CHECK(output_tokens >= 0),
    cached_tokens INTEGER CHECK(cached_tokens >= 0),
    provider_request_id TEXT,
    estimated_usd_micros INTEGER CHECK(estimated_usd_micros >= 0),
    reported_usd_micros INTEGER CHECK(reported_usd_micros >= 0),
    reconciled_usd_micros INTEGER CHECK(reconciled_usd_micros >= 0),
    chargeable INTEGER NOT NULL DEFAULT 1 CHECK(chargeable IN (0,1)),
    FOREIGN KEY(workspace,conversation_id) REFERENCES chat_conversations(workspace,id)
);
CREATE INDEX chat_usage_month ON chat_usage(billing_month);
CREATE TABLE chat_team (
    workspace TEXT NOT NULL,
    advisor_id INTEGER NOT NULL,
    role TEXT NOT NULL CHECK(role IN ('advisor','manager')),
    PRIMARY KEY(workspace,advisor_id)
);

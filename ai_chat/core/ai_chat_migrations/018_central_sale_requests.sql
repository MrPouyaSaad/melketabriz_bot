CREATE TABLE chat_central_sale_requests (
    id TEXT PRIMARY KEY,
    workspace TEXT NOT NULL CHECK(workspace='org:melketabriz'),
    conversation_id TEXT NOT NULL,
    customer_id TEXT,
    status TEXT NOT NULL DEFAULT 'pending_assignment' CHECK(status IN ('pending_assignment','assigned')),
    advisor_tenant_id INTEGER,
    workflow_status TEXT NOT NULL DEFAULT 'submitted',
    requirements TEXT NOT NULL,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    UNIQUE(conversation_id),
    CHECK((status='pending_assignment' AND advisor_tenant_id IS NULL)
       OR (status='assigned' AND advisor_tenant_id IS NOT NULL)),
    FOREIGN KEY(workspace,customer_id) REFERENCES chat_customers(workspace,id),
    FOREIGN KEY(workspace,conversation_id) REFERENCES chat_conversations(workspace,id)
);
CREATE INDEX chat_central_sale_requests_due ON chat_central_sale_requests(status,created_at);

CREATE TABLE chat_central_sale_assignments (
    sale_id TEXT PRIMARY KEY REFERENCES chat_central_sale_requests(id),
    owner_id INTEGER NOT NULL,
    advisor_tenant_id INTEGER NOT NULL,
    created_at REAL NOT NULL
);

CREATE TABLE chat_central_sale_outbox (
    sale_id TEXT PRIMARY KEY REFERENCES chat_central_sale_requests(id),
    requirements TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','processing','sent','failed')),
    attempts INTEGER NOT NULL DEFAULT 0,
    lease_id TEXT,
    next_attempt_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    last_error TEXT,
    reporter_route TEXT NOT NULL DEFAULT 'central' CHECK(reporter_route IN ('central','ai_chat'))
);
CREATE INDEX chat_central_sale_outbox_route_due
    ON chat_central_sale_outbox(reporter_route,status,next_attempt_at);

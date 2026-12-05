CREATE TABLE chat_central_cases (
    conversation_id TEXT PRIMARY KEY REFERENCES chat_conversations(id),
    requirements TEXT NOT NULL,
    preferences TEXT NOT NULL,
    outcome TEXT,
    updated_at REAL NOT NULL
);
CREATE TRIGGER chat_central_case_namespace
BEFORE INSERT ON chat_central_cases
WHEN NOT EXISTS (
    SELECT 1 FROM chat_conversations WHERE id=NEW.conversation_id AND workspace='org:melketabriz'
)
BEGIN
    SELECT RAISE(ABORT, 'central case must belong to the organization workspace');
END;
CREATE TRIGGER chat_central_conversation_immutable
BEFORE UPDATE OF workspace ON chat_conversations
WHEN OLD.workspace='org:melketabriz' AND NEW.workspace IS NOT OLD.workspace
BEGIN
    SELECT RAISE(ABORT, 'central conversation ownership is immutable');
END;
CREATE TABLE chat_central_suggestions (
    conversation_id TEXT NOT NULL REFERENCES chat_central_cases(conversation_id),
    property_code TEXT NOT NULL,
    needs_updated_at REAL NOT NULL,
    created_at REAL NOT NULL,
    PRIMARY KEY(conversation_id,property_code)
);
CREATE TABLE chat_central_visits (
    id TEXT PRIMARY KEY,
    workspace TEXT NOT NULL CHECK(workspace='org:melketabriz'),
    conversation_id TEXT NOT NULL,
    customer_id TEXT NOT NULL,
    property_code TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending_assignment' CHECK(status IN ('pending_assignment','assigned')),
    advisor_tenant_id INTEGER,
    created_at REAL NOT NULL,
    UNIQUE(customer_id,property_code),
    CHECK((status='pending_assignment' AND advisor_tenant_id IS NULL)
       OR (status='assigned' AND advisor_tenant_id IS NOT NULL)),
    FOREIGN KEY(workspace,customer_id) REFERENCES chat_customers(workspace,id),
    FOREIGN KEY(workspace,conversation_id) REFERENCES chat_conversations(workspace,id),
    FOREIGN KEY(conversation_id,property_code) REFERENCES chat_central_suggestions(conversation_id,property_code)
);
CREATE TABLE chat_central_assignments (
    visit_id TEXT PRIMARY KEY REFERENCES chat_central_visits(id),
    owner_id INTEGER NOT NULL,
    advisor_tenant_id INTEGER NOT NULL,
    created_at REAL NOT NULL
);

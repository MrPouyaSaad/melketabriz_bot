CREATE TABLE chat_report_outbox (
    id TEXT PRIMARY KEY,
    workspace TEXT NOT NULL,
    lead_id TEXT NOT NULL,
    customer_id TEXT NOT NULL,
    conversation_id TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','processing','sent','failed')),
    attempts INTEGER NOT NULL DEFAULT 0 CHECK(attempts >= 0),
    next_attempt_at REAL NOT NULL,
    lease_id TEXT,
    last_error TEXT,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    sent_at REAL,
    UNIQUE(workspace,lead_id),
    FOREIGN KEY(workspace,lead_id) REFERENCES chat_leads(workspace,id),
    FOREIGN KEY(workspace,customer_id) REFERENCES chat_customers(workspace,id),
    FOREIGN KEY(workspace,conversation_id) REFERENCES chat_conversations(workspace,id)
);
CREATE INDEX chat_report_due ON chat_report_outbox(status,next_attempt_at);
CREATE TRIGGER chat_report_owner_immutable
BEFORE UPDATE OF workspace,lead_id,customer_id,conversation_id ON chat_report_outbox
BEGIN
    SELECT RAISE(ABORT, 'report ownership is immutable');
END;

CREATE TABLE chat_customer_intake (
    workspace TEXT NOT NULL,
    customer_id TEXT NOT NULL,
    conversation_id TEXT NOT NULL,
    name_ciphertext TEXT NOT NULL,
    source TEXT NOT NULL CHECK(source = 'AI Chat'),
    recorded_at REAL NOT NULL,
    PRIMARY KEY(workspace, customer_id),
    FOREIGN KEY(workspace, customer_id) REFERENCES chat_customers(workspace, id),
    FOREIGN KEY(workspace, conversation_id) REFERENCES chat_conversations(workspace, id)
);
CREATE INDEX chat_customer_intake_conversation ON chat_customer_intake(workspace, conversation_id);

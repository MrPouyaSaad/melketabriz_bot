CREATE TABLE IF NOT EXISTS chat_messages (
    id TEXT PRIMARY KEY,
    conversation_id TEXT NOT NULL,
    workspace TEXT,
    role TEXT NOT NULL,
    content TEXT NOT NULL DEFAULT '',
    status TEXT,
    seq INTEGER NOT NULL,
    message_json TEXT NOT NULL,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    FOREIGN KEY(conversation_id) REFERENCES chat_conversations(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS chat_messages_conversation_seq ON chat_messages(conversation_id, seq);
CREATE INDEX IF NOT EXISTS chat_messages_conversation_id ON chat_messages(conversation_id, id);

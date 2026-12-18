CREATE TABLE IF NOT EXISTS chat_message_recovery (
    id TEXT PRIMARY KEY,
    source_session_id TEXT,
    message_id TEXT NOT NULL,
    conversation_id TEXT,
    workspace TEXT,
    role TEXT NOT NULL,
    content TEXT NOT NULL DEFAULT '',
    status TEXT,
    seq INTEGER NOT NULL DEFAULT 0,
    message_json TEXT NOT NULL,
    created_at REAL NOT NULL,
    recovered_at REAL NOT NULL,
    reason TEXT NOT NULL DEFAULT 'no_valid_conversation',
    UNIQUE(source_session_id, message_id)
);
CREATE INDEX IF NOT EXISTS chat_message_recovery_session ON chat_message_recovery(source_session_id);
CREATE INDEX IF NOT EXISTS chat_message_recovery_message ON chat_message_recovery(message_id);

-- Additive checkpoint storage for the central scripted AI Chat flow.
CREATE TABLE IF NOT EXISTS central_chat_state (
    session_id TEXT PRIMARY KEY,
    conversation_id TEXT NOT NULL,
    state_json TEXT NOT NULL,
    updated_at REAL NOT NULL
);

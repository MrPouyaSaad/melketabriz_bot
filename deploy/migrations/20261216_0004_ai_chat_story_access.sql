-- advisor24: additive
-- Story capability access infrastructure (shared by AI Chat and CRM).
CREATE TABLE IF NOT EXISTS ai_chat_story_access (
    id BIGSERIAL PRIMARY KEY,
    phone VARCHAR(20) NOT NULL UNIQUE,
    bale_user_id VARCHAR(64) NOT NULL DEFAULT '',
    bale_chat_id VARCHAR(64) NOT NULL DEFAULT '',
    connection_status VARCHAR(16) NOT NULL DEFAULT 'pending',
    enabled BOOLEAN NOT NULL DEFAULT TRUE,
    created_by VARCHAR(255) NOT NULL DEFAULT '',
    created_at BIGINT NOT NULL,
    updated_at BIGINT NOT NULL,
    last_used_at BIGINT
);
CREATE TABLE IF NOT EXISTS ai_chat_story_bale_links (
    id BIGSERIAL PRIMARY KEY,
    phone VARCHAR(20) NOT NULL,
    token_hash VARCHAR(64) NOT NULL UNIQUE,
    status VARCHAR(16) NOT NULL DEFAULT 'pending',
    bale_user_id VARCHAR(64) NOT NULL DEFAULT '',
    bale_chat_id VARCHAR(64) NOT NULL DEFAULT '',
    created_at BIGINT NOT NULL,
    expires_at BIGINT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_ai_chat_story_bale_links_phone ON ai_chat_story_bale_links(phone);
CREATE TABLE IF NOT EXISTS ai_chat_story_otp (
    id BIGSERIAL PRIMARY KEY,
    phone VARCHAR(20) NOT NULL,
    code_hash VARCHAR(128) NOT NULL,
    salt VARCHAR(64) NOT NULL,
    expires_at BIGINT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    max_attempts INTEGER NOT NULL DEFAULT 5,
    used INTEGER NOT NULL DEFAULT 0,
    created_at BIGINT NOT NULL,
    ip VARCHAR(64) NOT NULL DEFAULT '',
    bale_user_id VARCHAR(64) NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS ix_ai_chat_story_otp_phone ON ai_chat_story_otp(phone);
CREATE TABLE IF NOT EXISTS ai_chat_story_sessions (
    id BIGSERIAL PRIMARY KEY,
    token_hash VARCHAR(64) NOT NULL UNIQUE,
    phone VARCHAR(20) NOT NULL,
    bale_user_id VARCHAR(64) NOT NULL DEFAULT '',
    scope VARCHAR(16) NOT NULL DEFAULT 'story',
    created_at BIGINT NOT NULL,
    expires_at BIGINT NOT NULL,
    last_used_at BIGINT,
    revoked INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS ix_ai_chat_story_sessions_phone ON ai_chat_story_sessions(phone);
CREATE TABLE IF NOT EXISTS ai_chat_story_events (
    id BIGSERIAL PRIMARY KEY,
    phone VARCHAR(20) NOT NULL DEFAULT '',
    bale_user_id VARCHAR(64) NOT NULL DEFAULT '',
    property_code VARCHAR(64) NOT NULL DEFAULT '',
    action VARCHAR(32) NOT NULL,
    result VARCHAR(32) NOT NULL,
    created_at BIGINT NOT NULL,
    ip VARCHAR(64) NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS ix_ai_chat_story_events_phone ON ai_chat_story_events(phone);

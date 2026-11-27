-- advisor24: additive
CREATE TABLE IF NOT EXISTS revoked_miniapp_sessions (
    token_hash VARCHAR(64) PRIMARY KEY,
    tenant_id BIGINT NOT NULL REFERENCES tenants(id),
    bot_id VARCHAR(80) NOT NULL,
    user_id VARCHAR(100) NOT NULL,
    feature VARCHAR(30) NOT NULL,
    expires_at TIMESTAMPTZ NOT NULL,
    revoked_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS ix_revoked_miniapp_sessions_tenant ON revoked_miniapp_sessions (tenant_id);
CREATE INDEX IF NOT EXISTS ix_revoked_miniapp_sessions_bot ON revoked_miniapp_sessions (bot_id);

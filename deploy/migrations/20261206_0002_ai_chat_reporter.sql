-- advisor24: additive
-- Additive AI Chat reporter schema. Existing central reporter rows are untouched.
CREATE TABLE IF NOT EXISTS ai_chat_reporter_admins (
    id BIGSERIAL PRIMARY KEY,
    reporter_id BIGINT NOT NULL REFERENCES reporter_bots(id),
    owner_id BIGINT NOT NULL REFERENCES owners(id),
    organization_id VARCHAR(120) NOT NULL,
    bale_user_id VARCHAR(100) NOT NULL,
    bale_chat_id VARCHAR(100),
    status VARCHAR(24) NOT NULL DEFAULT 'pending',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT uq_ai_chat_reporter_admin UNIQUE(reporter_id, owner_id, bale_user_id)
);
CREATE INDEX IF NOT EXISTS ix_ai_chat_reporter_admin_lookup
    ON ai_chat_reporter_admins(reporter_id, organization_id, status);
CREATE TABLE IF NOT EXISTS ai_chat_reporter_challenges (
    id BIGSERIAL PRIMARY KEY,
    admin_id BIGINT NOT NULL REFERENCES ai_chat_reporter_admins(id),
    nonce_hash VARCHAR(64) NOT NULL UNIQUE,
    status VARCHAR(20) NOT NULL DEFAULT 'pending',
    expires_at TIMESTAMPTZ NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    consumed_at TIMESTAMPTZ
);
CREATE TABLE IF NOT EXISTS ai_chat_advisors (
    id BIGSERIAL PRIMARY KEY,
    organization_id VARCHAR(120) NOT NULL,
    owner_id BIGINT NOT NULL REFERENCES owners(id),
    display_name VARCHAR(200) NOT NULL,
    tenant_id BIGINT REFERENCES tenants(id),
    bale_user_id VARCHAR(100),
    bale_chat_id VARCHAR(100),
    status VARCHAR(32) NOT NULL DEFAULT 'pending_connection',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT uq_ai_chat_advisor_name UNIQUE(organization_id, display_name)
);
CREATE TABLE IF NOT EXISTS ai_chat_advisor_invites (
    id BIGSERIAL PRIMARY KEY,
    advisor_id BIGINT NOT NULL REFERENCES ai_chat_advisors(id),
    token_hash VARCHAR(64) NOT NULL UNIQUE,
    expires_at TIMESTAMPTZ NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    used_at TIMESTAMPTZ,
    revoked_at TIMESTAMPTZ
);

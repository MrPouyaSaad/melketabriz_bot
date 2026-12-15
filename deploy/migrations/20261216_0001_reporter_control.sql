-- advisor24: additive
-- Reporter control center: additive columns, unified admin directory and settings.
ALTER TABLE reporter_bots ADD COLUMN IF NOT EXISTS last_contact_at TIMESTAMPTZ;
ALTER TABLE reporter_bots ADD COLUMN IF NOT EXISTS worker_heartbeat_at TIMESTAMPTZ;
CREATE TABLE IF NOT EXISTS reporter_admins (
    id BIGSERIAL PRIMARY KEY,
    reporter_id BIGINT NOT NULL REFERENCES reporter_bots(id),
    owner_id BIGINT REFERENCES owners(id),
    organization_id VARCHAR(120) NOT NULL DEFAULT 'melketabriz',
    display_name VARCHAR(200) NOT NULL DEFAULT '',
    bale_user_id VARCHAR(100),
    bale_chat_id VARCHAR(100),
    status VARCHAR(24) NOT NULL DEFAULT 'pending_connection',
    receive_enabled BOOLEAN NOT NULL DEFAULT TRUE,
    invite_token VARCHAR(120) UNIQUE,
    invite_created_at TIMESTAMPTZ,
    invite_expires_at TIMESTAMPTZ,
    connected_at TIMESTAMPTZ,
    approved_at TIMESTAMPTZ,
    approved_by BIGINT REFERENCES owners(id),
    rejected_at TIMESTAMPTZ,
    last_success_at TIMESTAMPTZ,
    last_error VARCHAR(200),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT uq_reporter_admin_bale_user UNIQUE(reporter_id, bale_user_id)
);
CREATE INDEX IF NOT EXISTS ix_reporter_admin_reporter_status
    ON reporter_admins(reporter_id, status);
CREATE INDEX IF NOT EXISTS ix_reporter_admins_invite_token
    ON reporter_admins(invite_token);
CREATE TABLE IF NOT EXISTS reporter_settings (
    reporter_id BIGINT NOT NULL REFERENCES reporter_bots(id),
    setting_key VARCHAR(120) NOT NULL,
    setting_value TEXT NOT NULL DEFAULT '',
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (reporter_id, setting_key)
);

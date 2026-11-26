-- advisor24: additive
CREATE TABLE IF NOT EXISTS share_referrals (
    id BIGSERIAL PRIMARY KEY,
    bot_id VARCHAR(80) NOT NULL REFERENCES tenants(bot_id),
    owner_fingerprint VARCHAR(64) NOT NULL,
    referral_code VARCHAR(40) NOT NULL,
    enabled BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    last_shared_at TIMESTAMPTZ NULL,
    CONSTRAINT uq_share_referral_owner UNIQUE (bot_id, owner_fingerprint),
    CONSTRAINT uq_share_referral_code UNIQUE (referral_code)
);
CREATE INDEX IF NOT EXISTS ix_share_referrals_bot_created ON share_referrals (bot_id, created_at);
CREATE TABLE IF NOT EXISTS share_events (
    id BIGSERIAL PRIMARY KEY,
    bot_id VARCHAR(80) NOT NULL REFERENCES tenants(bot_id),
    referral_id BIGINT NULL REFERENCES share_referrals(id),
    event_type VARCHAR(32) NOT NULL,
    source VARCHAR(24) NOT NULL DEFAULT 'web',
    dedupe_key VARCHAR(128) NOT NULL UNIQUE,
    occurred_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS ix_share_events_bot_created ON share_events (bot_id, occurred_at);
CREATE INDEX IF NOT EXISTS ix_share_events_referral_created ON share_events (referral_id, occurred_at);
CREATE INDEX IF NOT EXISTS ix_share_events_type_created ON share_events (event_type, occurred_at);

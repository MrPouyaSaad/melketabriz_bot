-- advisor24: additive
-- AI Chat CRM campaigns: full campaign manager columns, public link attribution and operation history.
ALTER TABLE ai_chat_crm_campaigns ADD COLUMN IF NOT EXISTS short_id VARCHAR(40);
ALTER TABLE ai_chat_crm_campaigns ADD COLUMN IF NOT EXISTS description TEXT NOT NULL DEFAULT '';
ALTER TABLE ai_chat_crm_campaigns ADD COLUMN IF NOT EXISTS filters_json TEXT NOT NULL DEFAULT '{}';
ALTER TABLE ai_chat_crm_campaigns ADD COLUMN IF NOT EXISTS filter_labels_json TEXT NOT NULL DEFAULT '[]';
ALTER TABLE ai_chat_crm_campaigns ADD COLUMN IF NOT EXISTS environment VARCHAR(20) NOT NULL DEFAULT 'production';
ALTER TABLE ai_chat_crm_campaigns ADD COLUMN IF NOT EXISTS status VARCHAR(24) NOT NULL DEFAULT 'draft';
ALTER TABLE ai_chat_crm_campaigns ADD COLUMN IF NOT EXISTS is_active BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE ai_chat_crm_campaigns ADD COLUMN IF NOT EXISTS created_by_subject VARCHAR(255) NOT NULL DEFAULT '';
ALTER TABLE ai_chat_crm_campaigns ADD COLUMN IF NOT EXISTS created_by_name VARCHAR(200) NOT NULL DEFAULT '';
ALTER TABLE ai_chat_crm_campaigns ADD COLUMN IF NOT EXISTS updated_by VARCHAR(200) NOT NULL DEFAULT '';
ALTER TABLE ai_chat_crm_campaigns ADD COLUMN IF NOT EXISTS updated_at BIGINT NOT NULL DEFAULT 0;
ALTER TABLE ai_chat_crm_campaigns ADD COLUMN IF NOT EXISTS deleted_at BIGINT;
ALTER TABLE ai_chat_crm_campaigns ADD COLUMN IF NOT EXISTS deleted_by VARCHAR(200);
ALTER TABLE ai_chat_crm_campaigns ADD COLUMN IF NOT EXISTS last_cache_refresh_at BIGINT;
ALTER TABLE ai_chat_crm_campaigns ADD COLUMN IF NOT EXISTS last_cache_attempt_at BIGINT;
ALTER TABLE ai_chat_crm_campaigns ADD COLUMN IF NOT EXISTS cache_attempts INTEGER NOT NULL DEFAULT 0;
ALTER TABLE ai_chat_crm_campaigns ADD COLUMN IF NOT EXISTS cache_status VARCHAR(24) NOT NULL DEFAULT 'pending';
ALTER TABLE ai_chat_crm_campaigns ADD COLUMN IF NOT EXISTS cache_error TEXT;
ALTER TABLE ai_chat_crm_campaigns ADD COLUMN IF NOT EXISTS cache_count INTEGER NOT NULL DEFAULT 0;
ALTER TABLE ai_chat_crm_campaigns ADD COLUMN IF NOT EXISTS cache_pages INTEGER NOT NULL DEFAULT 0;
ALTER TABLE ai_chat_crm_campaigns ADD COLUMN IF NOT EXISTS cache_lease_token VARCHAR(128);
ALTER TABLE ai_chat_crm_campaigns ADD COLUMN IF NOT EXISTS cache_lease_until BIGINT;
ALTER TABLE ai_chat_crm_campaigns ADD COLUMN IF NOT EXISTS entry_count INTEGER NOT NULL DEFAULT 0;
ALTER TABLE ai_chat_crm_campaigns ADD COLUMN IF NOT EXISTS chat_entry_count INTEGER NOT NULL DEFAULT 0;
ALTER TABLE ai_chat_crm_campaigns ADD COLUMN IF NOT EXISTS last_entry_at BIGINT;
CREATE UNIQUE INDEX IF NOT EXISTS ux_ai_chat_crm_campaigns_short_id
    ON ai_chat_crm_campaigns(short_id);
CREATE INDEX IF NOT EXISTS ix_ai_chat_crm_campaigns_status_active
    ON ai_chat_crm_campaigns(status, is_active, deleted_at);
CREATE TABLE IF NOT EXISTS ai_chat_crm_campaign_history (
    id BIGSERIAL PRIMARY KEY,
    campaign_id INTEGER NOT NULL,
    action VARCHAR(40) NOT NULL,
    actor_subject VARCHAR(255) NOT NULL DEFAULT '',
    actor_name VARCHAR(200) NOT NULL DEFAULT '',
    detail TEXT NOT NULL DEFAULT '',
    created_at BIGINT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_ai_chat_crm_campaign_history_campaign
    ON ai_chat_crm_campaign_history(campaign_id, created_at);
CREATE TABLE IF NOT EXISTS ai_chat_crm_campaign_entries (
    id BIGSERIAL PRIMARY KEY,
    campaign_id INTEGER NOT NULL,
    event_type VARCHAR(24) NOT NULL DEFAULT 'entry',
    visitor_hash VARCHAR(64) NOT NULL DEFAULT '',
    session_hash VARCHAR(64) NOT NULL DEFAULT '',
    dedupe_key VARCHAR(128) NOT NULL UNIQUE,
    created_at BIGINT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_ai_chat_crm_campaign_entries_campaign
    ON ai_chat_crm_campaign_entries(campaign_id, created_at);

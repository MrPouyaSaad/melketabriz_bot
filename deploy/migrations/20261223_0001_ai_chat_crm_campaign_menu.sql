-- advisor24: additive
-- AI Chat CRM campaigns: fixed category buckets and admin-managed two-level menu.
ALTER TABLE ai_chat_crm_campaigns ADD COLUMN IF NOT EXISTS category VARCHAR(40) NOT NULL DEFAULT '';
ALTER TABLE ai_chat_crm_campaigns ADD COLUMN IF NOT EXISTS submenu_id INTEGER;
CREATE INDEX IF NOT EXISTS ix_ai_chat_crm_campaigns_category
    ON ai_chat_crm_campaigns(category);
CREATE INDEX IF NOT EXISTS ix_ai_chat_crm_campaigns_submenu_id
    ON ai_chat_crm_campaigns(submenu_id);
CREATE TABLE IF NOT EXISTS ai_chat_crm_campaign_submenus (
    id BIGSERIAL PRIMARY KEY,
    category VARCHAR(40) NOT NULL DEFAULT '',
    parent_id INTEGER,
    title VARCHAR(200) NOT NULL DEFAULT '',
    sort_order INTEGER NOT NULL DEFAULT 0,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at BIGINT NOT NULL DEFAULT 0,
    updated_at BIGINT NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS ix_ai_chat_crm_campaign_submenus_category
    ON ai_chat_crm_campaign_submenus(category);
CREATE INDEX IF NOT EXISTS ix_ai_chat_crm_campaign_submenus_parent_id
    ON ai_chat_crm_campaign_submenus(parent_id);

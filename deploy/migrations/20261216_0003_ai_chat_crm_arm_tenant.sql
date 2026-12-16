-- Additive migration: store advisor ARM tenant id in owner links.
-- Allows visit assignment to resolve tenant id from the advisor mapping
-- instead of manual entry in the assignment window.

ALTER TABLE ai_chat_crm_owner_links ADD COLUMN arm_tenant_id INTEGER;

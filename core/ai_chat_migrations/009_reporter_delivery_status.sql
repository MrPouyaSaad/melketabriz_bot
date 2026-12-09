-- Additive migration after deployed Migration 008.
-- This migration only records routing outcomes; it never stores credentials.
CREATE TABLE ai_reporter_visit_delivery_status (
    visit_id TEXT PRIMARY KEY,
    organization_id TEXT NOT NULL,
    reporter_bot_id TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('pending','sent','not_sent')),
    reason TEXT NOT NULL,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);

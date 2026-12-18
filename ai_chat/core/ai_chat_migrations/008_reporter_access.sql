-- Prepared only for the dedicated AI Chat reporter path.
-- Do not run against shared, Staging, or Production databases without approval.
CREATE TABLE ai_reporter_admin_grants (
    id TEXT PRIMARY KEY, organization_id TEXT NOT NULL, reporter_bot_id TEXT NOT NULL,
    owner_id INTEGER NOT NULL, bale_user_id TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('active','revoked','expired')),
    granted_by INTEGER NOT NULL, created_at REAL NOT NULL, expires_at REAL, revoked_at REAL,
    UNIQUE(organization_id, reporter_bot_id, bale_user_id)
);
CREATE TABLE ai_reporter_advisor_directory (
    id TEXT PRIMARY KEY, organization_id TEXT NOT NULL, display_name TEXT NOT NULL,
    tenant_id INTEGER, connection_status TEXT NOT NULL CHECK(connection_status IN ('pending_connection','verified','revoked')),
    created_by INTEGER NOT NULL, created_at REAL NOT NULL,
    UNIQUE(organization_id, display_name)
);
CREATE TABLE ai_reporter_visit_reports (
    visit_id TEXT NOT NULL, organization_id TEXT NOT NULL, reporter_bot_id TEXT NOT NULL,
    recipient_bale_user_id TEXT NOT NULL, payload_json TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('pending','updated','not_sent')), created_at REAL NOT NULL, updated_at REAL NOT NULL,
    PRIMARY KEY(visit_id, recipient_bale_user_id)
);
CREATE TABLE ai_reporter_visit_assignments (
    visit_id TEXT PRIMARY KEY, organization_id TEXT NOT NULL, advisor_id TEXT NOT NULL,
    assigned_by_bale_user_id TEXT NOT NULL, assigned_at REAL NOT NULL
);

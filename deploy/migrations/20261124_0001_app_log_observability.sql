-- advisor24: additive
ALTER TABLE app_logs ADD COLUMN IF NOT EXISTS service VARCHAR(32) NOT NULL DEFAULT 'unknown';
ALTER TABLE app_logs ADD COLUMN IF NOT EXISTS component VARCHAR(80) NOT NULL DEFAULT 'application';
ALTER TABLE app_logs ADD COLUMN IF NOT EXISTS error_type VARCHAR(160);
ALTER TABLE app_logs ADD COLUMN IF NOT EXISTS http_status INTEGER;
ALTER TABLE app_logs ADD COLUMN IF NOT EXISTS release_version VARCHAR(100) NOT NULL DEFAULT 'unknown';
ALTER TABLE app_logs ADD COLUMN IF NOT EXISTS duration_ms INTEGER;
CREATE INDEX IF NOT EXISTS ix_app_logs_service_created ON app_logs (service, created_at);
CREATE INDEX IF NOT EXISTS ix_app_logs_status_created ON app_logs (http_status, created_at);

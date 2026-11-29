-- advisor24: additive
-- Phase D: Divar collector admin panel (named searches + admin-tunable settings
-- and the job->search link). Purely additive and backward compatible: the new
-- column is nullable and the new tables are independent. Safe to re-run.
ALTER TABLE divar_crawl_jobs ADD COLUMN IF NOT EXISTS search_id VARCHAR(32);
CREATE INDEX IF NOT EXISTS ix_divar_crawl_jobs_search ON divar_crawl_jobs (search_id);
CREATE TABLE IF NOT EXISTS divar_searches (
    id VARCHAR(32) PRIMARY KEY,
    name VARCHAR(200) NOT NULL,
    city_slug VARCHAR(80) NOT NULL DEFAULT 'tabriz',
    category_slug VARCHAR(120) NOT NULL DEFAULT 'buy-apartment',
    query_text VARCHAR(200) NOT NULL DEFAULT '',
    deal VARCHAR(16),
    min_area INTEGER,
    max_area INTEGER,
    min_price INTEGER,
    max_price INTEGER,
    rooms INTEGER,
    build_year INTEGER,
    bbox_json TEXT,
    search_url TEXT NOT NULL,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    last_run_at TIMESTAMPTZ,
    discovered_count INTEGER NOT NULL DEFAULT 0,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS ix_divar_searches_active ON divar_searches (is_active, updated_at);
CREATE TABLE IF NOT EXISTS divar_settings (
    key VARCHAR(64) PRIMARY KEY,
    value TEXT NOT NULL,
    updated_by VARCHAR(64),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
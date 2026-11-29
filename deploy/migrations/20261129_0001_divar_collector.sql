-- advisor24: additive
CREATE TABLE IF NOT EXISTS divar_crawl_jobs (
    id VARCHAR(32) PRIMARY KEY,
    submission_key VARCHAR(64) NOT NULL,
    query_fingerprint VARCHAR(64) NOT NULL,
    search_url TEXT NOT NULL,
    city_slug VARCHAR(80) NOT NULL DEFAULT 'tabriz',
    category_slug VARCHAR(120) NOT NULL DEFAULT 'buy-apartment',
    query_text VARCHAR(200) NOT NULL DEFAULT '',
    bbox_json TEXT,
    status VARCHAR(24) NOT NULL DEFAULT 'queued',
    stop_reason VARCHAR(40),
    policy_version VARCHAR(40) NOT NULL,
    parser_version VARCHAR(40) NOT NULL,
    max_pages INTEGER NOT NULL DEFAULT 1,
    max_posts INTEGER NOT NULL DEFAULT 0,
    max_runtime_seconds INTEGER NOT NULL DEFAULT 0,
    detail_fetch_enabled BOOLEAN NOT NULL DEFAULT FALSE,
    pages_seen INTEGER NOT NULL DEFAULT 0,
    cards_seen INTEGER NOT NULL DEFAULT 0,
    new_posts INTEGER NOT NULL DEFAULT 0,
    details_fetched INTEGER NOT NULL DEFAULT 0,
    errors_count INTEGER NOT NULL DEFAULT 0,
    lease_token VARCHAR(32),
    lease_until TIMESTAMPTZ,
    checkpoint_json TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    started_at TIMESTAMPTZ,
    finished_at TIMESTAMPTZ,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_divar_crawl_jobs_submission UNIQUE (submission_key)
);
CREATE INDEX IF NOT EXISTS ix_divar_crawl_jobs_status_created ON divar_crawl_jobs (status, created_at);
CREATE INDEX IF NOT EXISTS ix_divar_crawl_jobs_fingerprint ON divar_crawl_jobs (query_fingerprint);
CREATE TABLE IF NOT EXISTS divar_crawl_pages (
    id VARCHAR(32) PRIMARY KEY,
    job_id VARCHAR(32) NOT NULL REFERENCES divar_crawl_jobs(id),
    page_sequence INTEGER NOT NULL,
    page_url TEXT NOT NULL,
    cursor_fingerprint VARCHAR(64),
    response_status INTEGER,
    content_type VARCHAR(120),
    cards_count INTEGER NOT NULL DEFAULT 0,
    new_cards_count INTEGER NOT NULL DEFAULT 0,
    page_hash VARCHAR(64),
    fetched_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    parse_status VARCHAR(24) NOT NULL DEFAULT 'pending',
    error_code VARCHAR(40),
    CONSTRAINT uq_divar_crawl_pages_job_seq UNIQUE (job_id, page_sequence)
);
CREATE INDEX IF NOT EXISTS ix_divar_crawl_pages_job ON divar_crawl_pages (job_id, page_sequence);
CREATE TABLE IF NOT EXISTS divar_posts (
    id VARCHAR(32) PRIMARY KEY,
    source_post_id VARCHAR(64) NOT NULL,
    canonical_url TEXT NOT NULL,
    title_raw TEXT,
    title_normalized TEXT,
    price_text_raw TEXT,
    price_amount_normalized NUMERIC(24, 4),
    price_unit VARCHAR(24) NOT NULL DEFAULT 'unknown',
    area_sqm NUMERIC(14, 4),
    build_year INTEGER,
    rooms INTEGER,
    floor INTEGER,
    total_floors INTEGER,
    parking_status VARCHAR(16) NOT NULL DEFAULT 'UNKNOWN',
    elevator_status VARCHAR(16) NOT NULL DEFAULT 'UNKNOWN',
    storage_status VARCHAR(16) NOT NULL DEFAULT 'UNKNOWN',
    balcony_status VARCHAR(16) NOT NULL DEFAULT 'UNKNOWN',
    description_text TEXT,
    location_text_raw TEXT,
    location_candidate VARCHAR(200),
    location_confidence VARCHAR(24),
    published_at_source TIMESTAMPTZ,
    updated_at_source TIMESTAMPTZ,
    first_seen_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    last_seen_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    detail_status VARCHAR(24) NOT NULL DEFAULT 'pending',
    validation_status VARCHAR(24) NOT NULL DEFAULT 'unverified',
    parser_version VARCHAR(40) NOT NULL,
    raw_fields_json TEXT,
    CONSTRAINT uq_divar_posts_source UNIQUE (source_post_id)
);
CREATE INDEX IF NOT EXISTS ix_divar_posts_first_seen ON divar_posts (first_seen_at);
CREATE INDEX IF NOT EXISTS ix_divar_posts_last_seen ON divar_posts (last_seen_at);
CREATE INDEX IF NOT EXISTS ix_divar_posts_validation ON divar_posts (validation_status);
CREATE TABLE IF NOT EXISTS divar_post_observations (
    id VARCHAR(32) PRIMARY KEY,
    post_id VARCHAR(32) NOT NULL REFERENCES divar_posts(id),
    source_post_id VARCHAR(64) NOT NULL,
    observed_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    price_raw TEXT,
    price_normalized NUMERIC(24, 4),
    title_hash VARCHAR(64),
    detail_hash VARCHAR(64),
    availability_status VARCHAR(24) NOT NULL DEFAULT 'unknown',
    crawl_job_id VARCHAR(32) REFERENCES divar_crawl_jobs(id)
);
CREATE INDEX IF NOT EXISTS ix_divar_post_observations_post ON divar_post_observations (post_id, observed_at);
CREATE INDEX IF NOT EXISTS ix_divar_post_observations_source ON divar_post_observations (source_post_id);
CREATE TABLE IF NOT EXISTS divar_crawl_errors (
    id VARCHAR(32) PRIMARY KEY,
    job_id VARCHAR(32) REFERENCES divar_crawl_jobs(id),
    post_id VARCHAR(64),
    stage VARCHAR(40) NOT NULL,
    error_code VARCHAR(40) NOT NULL,
    http_status INTEGER,
    message_sanitized TEXT NOT NULL DEFAULT '',
    occurred_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS ix_divar_crawl_errors_job ON divar_crawl_errors (job_id, occurred_at);
CREATE INDEX IF NOT EXISTS ix_divar_crawl_errors_code ON divar_crawl_errors (error_code);
CREATE TABLE IF NOT EXISTS divar_queue_tasks (
    id VARCHAR(32) PRIMARY KEY,
    job_id VARCHAR(32) NOT NULL REFERENCES divar_crawl_jobs(id),
    kind VARCHAR(24) NOT NULL DEFAULT 'search_pages',
    status VARCHAR(24) NOT NULL DEFAULT 'pending',
    attempts INTEGER NOT NULL DEFAULT 0,
    max_attempts INTEGER NOT NULL DEFAULT 3,
    available_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    started_at TIMESTAMPTZ,
    finished_at TIMESTAMPTZ,
    lease_token VARCHAR(32),
    lease_until TIMESTAMPTZ,
    duration_ms INTEGER,
    error_code VARCHAR(40),
    checkpoint_json TEXT,
    CONSTRAINT uq_divar_queue_tasks_job_kind UNIQUE (job_id, kind),
    CONSTRAINT ck_divar_queue_tasks_attempts CHECK (attempts >= 0 AND max_attempts BETWEEN 1 AND 10)
);
CREATE INDEX IF NOT EXISTS ix_divar_queue_tasks_due ON divar_queue_tasks (status, available_at);
CREATE INDEX IF NOT EXISTS ix_divar_queue_tasks_job ON divar_queue_tasks (job_id);
CREATE INDEX IF NOT EXISTS ix_divar_queue_tasks_lease ON divar_queue_tasks (lease_until);
CREATE TABLE IF NOT EXISTS divar_worker_slots (
    id INTEGER PRIMARY KEY,
    task_id VARCHAR(32) REFERENCES divar_queue_tasks(id),
    token VARCHAR(32),
    expires_at TIMESTAMPTZ
);
CREATE TABLE IF NOT EXISTS divar_source_rates (
    key VARCHAR(64) PRIMARY KEY,
    next_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS divar_workers (
    id VARCHAR(64) PRIMARY KEY,
    heartbeat_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    state VARCHAR(24) NOT NULL,
    active_tasks INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS ix_divar_workers_heartbeat ON divar_workers (heartbeat_at);
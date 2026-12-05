-- advisor24: additive
CREATE INDEX IF NOT EXISTS ix_divar_crawl_jobs_status
    ON divar_crawl_jobs (status);
CREATE INDEX IF NOT EXISTS ix_divar_crawl_pages_job_id
    ON divar_crawl_pages (job_id);
CREATE INDEX IF NOT EXISTS ix_divar_crawl_errors_job_id
    ON divar_crawl_errors (job_id);
CREATE INDEX IF NOT EXISTS ix_divar_crawl_errors_occurred_at
    ON divar_crawl_errors (occurred_at);
CREATE INDEX IF NOT EXISTS ix_divar_post_observations_post_id
    ON divar_post_observations (post_id);

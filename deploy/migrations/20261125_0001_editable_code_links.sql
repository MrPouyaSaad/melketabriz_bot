-- advisor24: additive
ALTER TABLE bot_search_links ADD COLUMN IF NOT EXISTS created_by_bale_id VARCHAR(100) NOT NULL DEFAULT '';
ALTER TABLE bot_search_links ADD COLUMN IF NOT EXISTS content_version INTEGER NOT NULL DEFAULT 1;

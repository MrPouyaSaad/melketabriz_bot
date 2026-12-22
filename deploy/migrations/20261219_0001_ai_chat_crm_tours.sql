-- advisor24: additive
-- Roll back by restoring the previous application. Retain all rows and private media.
CREATE TABLE IF NOT EXISTS ai_chat_crm_tours (
    id VARCHAR(36) PRIMARY KEY,
    organization_id VARCHAR(255) NOT NULL,
    owner_subject VARCHAR(255) NOT NULL,
    request_id VARCHAR(36) NOT NULL,
    tour_type VARCHAR(16) NOT NULL CHECK (tour_type IN ('VIDEO_TOUR','PANORAMA_360')),
    title VARCHAR(180),
    cover_key VARCHAR(80),
    manifest TEXT NOT NULL,
    processing_status VARCHAR(16) NOT NULL CHECK (processing_status IN ('DRAFT','PENDING','PROCESSING','READY','FAILED')),
    publication_status VARCHAR(16) NOT NULL CHECK (publication_status IN ('PRIVATE','PUBLISHED','DISABLED')),
    listing_source VARCHAR(100),
    listing_id VARCHAR(255),
    confirmed_at BIGINT,
    created_at BIGINT NOT NULL,
    updated_at BIGINT NOT NULL,
    revision INTEGER NOT NULL DEFAULT 1,
    UNIQUE (organization_id, owner_subject, request_id),
    CHECK ((listing_source IS NULL AND listing_id IS NULL) OR
           (listing_source IS NOT NULL AND listing_source <> '' AND listing_id IS NOT NULL AND listing_id <> '')),
    CHECK (publication_status <> 'PUBLISHED' OR (processing_status='READY' AND confirmed_at IS NOT NULL))
);
CREATE INDEX IF NOT EXISTS ix_crm_tours_owner ON ai_chat_crm_tours (organization_id, owner_subject, updated_at);

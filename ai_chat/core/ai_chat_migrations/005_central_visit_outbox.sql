CREATE TABLE chat_central_visit_outbox (
    visit_id TEXT PRIMARY KEY REFERENCES chat_central_visits(id),
    requirements TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','processing','sent','failed')),
    attempts INTEGER NOT NULL DEFAULT 0,
    lease_id TEXT,
    next_attempt_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE INDEX chat_central_visit_outbox_due ON chat_central_visit_outbox(status,next_attempt_at);

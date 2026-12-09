ALTER TABLE chat_central_visit_outbox ADD COLUMN reporter_route TEXT NOT NULL DEFAULT 'central'
    CHECK(reporter_route IN ('central','ai_chat'));
CREATE INDEX chat_central_visit_outbox_route_due
    ON chat_central_visit_outbox(reporter_route,status,next_attempt_at);

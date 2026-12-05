CREATE TABLE chat_dot_staging_visits (
    visit_id TEXT PRIMARY KEY REFERENCES chat_central_visits(id),
    idempotency_key TEXT NOT NULL UNIQUE,
    payload TEXT NOT NULL
);

CREATE TRIGGER chat_dot_staging_no_report
BEFORE INSERT ON chat_central_visit_outbox
WHEN EXISTS (SELECT 1 FROM chat_dot_staging_visits WHERE visit_id=NEW.visit_id)
BEGIN
    SELECT RAISE(ABORT, 'synthetic visits cannot be reported');
END;

CREATE TRIGGER chat_dot_staging_no_assignment
BEFORE UPDATE OF status, advisor_tenant_id ON chat_central_visits
WHEN EXISTS (SELECT 1 FROM chat_dot_staging_visits WHERE visit_id=OLD.id)
     AND (NEW.status <> 'pending_assignment' OR NEW.advisor_tenant_id IS NOT NULL)
BEGIN
    SELECT RAISE(ABORT, 'synthetic visits cannot be assigned');
END;

CREATE TABLE chat_services (
    id TEXT PRIMARY KEY,
    assistant_id INTEGER NOT NULL UNIQUE,
    assistant_bot_id TEXT NOT NULL UNIQUE,
    bale_bot_id TEXT NOT NULL UNIQUE,
    owner_id INTEGER NOT NULL UNIQUE,
    public_key TEXT NOT NULL UNIQUE,
    enabled INTEGER NOT NULL DEFAULT 0 CHECK(enabled IN (0,1)),
    link_enabled INTEGER NOT NULL DEFAULT 0 CHECK(link_enabled IN (0,1)),
    created_at REAL NOT NULL
);
CREATE TRIGGER chat_service_owner_immutable
BEFORE UPDATE OF id,assistant_id,assistant_bot_id,bale_bot_id,owner_id,public_key ON chat_services
BEGIN
    SELECT RAISE(ABORT, 'service identity is immutable');
END;
CREATE TRIGGER chat_service_conversation_immutable
BEFORE UPDATE OF workspace ON chat_conversations
WHEN EXISTS (SELECT 1 FROM chat_services WHERE id=OLD.workspace)
     AND NEW.workspace IS NOT OLD.workspace
BEGIN
    SELECT RAISE(ABORT, 'conversation ownership is immutable');
END;
CREATE TRIGGER chat_service_lead_insert
BEFORE INSERT ON chat_leads
WHEN EXISTS (SELECT 1 FROM chat_services WHERE id=NEW.workspace) AND (
    NEW.advisor_id IS NOT NULL OR NOT EXISTS (
        SELECT 1 FROM chat_conversations
        WHERE id=NEW.conversation_id AND workspace=NEW.workspace AND customer_id=NEW.customer_id
    )
)
BEGIN
    SELECT RAISE(ABORT, 'lead must inherit service conversation ownership');
END;
CREATE TRIGGER chat_service_lead_immutable
BEFORE UPDATE OF workspace,customer_id,conversation_id,advisor_id ON chat_leads
WHEN EXISTS (SELECT 1 FROM chat_services WHERE id=OLD.workspace OR id=NEW.workspace)
BEGIN
    SELECT RAISE(ABORT, 'lead ownership is immutable');
END;

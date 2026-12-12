CREATE TABLE chat_central_visit_selections (
    workspace TEXT NOT NULL CHECK(workspace='org:melketabriz'),
    conversation_id TEXT NOT NULL,
    customer_id TEXT NOT NULL,
    property_code TEXT NOT NULL,
    summary_json TEXT NOT NULL,
    selected_at REAL NOT NULL,
    PRIMARY KEY(workspace,conversation_id,property_code),
    FOREIGN KEY(workspace,conversation_id) REFERENCES chat_conversations(workspace,id),
    FOREIGN KEY(workspace,customer_id) REFERENCES chat_customers(workspace,id),
    FOREIGN KEY(conversation_id,property_code) REFERENCES chat_central_suggestions(conversation_id,property_code)
);

CREATE TABLE chat_central_visit_groups (
    visit_id TEXT PRIMARY KEY REFERENCES chat_central_visits(id),
    workspace TEXT NOT NULL CHECK(workspace='org:melketabriz'),
    conversation_id TEXT NOT NULL,
    customer_id TEXT NOT NULL,
    selection_key TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending_assignment' CHECK(status IN ('pending_assignment','assigned','completed')),
    created_at REAL NOT NULL,
    completed_at REAL,
    UNIQUE(workspace,conversation_id,selection_key),
    FOREIGN KEY(workspace,conversation_id) REFERENCES chat_conversations(workspace,id),
    FOREIGN KEY(workspace,customer_id) REFERENCES chat_customers(workspace,id)
);

CREATE TABLE chat_central_visit_items (
    visit_id TEXT NOT NULL REFERENCES chat_central_visit_groups(visit_id),
    conversation_id TEXT NOT NULL,
    property_code TEXT NOT NULL,
    summary_json TEXT NOT NULL,
    selected_at REAL NOT NULL,
    PRIMARY KEY(visit_id,property_code),
    FOREIGN KEY(conversation_id,property_code) REFERENCES chat_central_suggestions(conversation_id,property_code)
);

CREATE TRIGGER chat_central_visit_group_status
AFTER UPDATE OF status ON chat_central_visits
WHEN EXISTS (SELECT 1 FROM chat_central_visit_groups WHERE visit_id=NEW.id)
BEGIN
    UPDATE chat_central_visit_groups SET status=NEW.status WHERE visit_id=NEW.id;
END;

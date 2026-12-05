-- advisor24: additive
CREATE TABLE IF NOT EXISTS org_units (
    id VARCHAR(32) PRIMARY KEY,
    organization_id VARCHAR(32) NOT NULL REFERENCES org_identity(id),
    name VARCHAR(100) NOT NULL,
    active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (organization_id, name)
);
CREATE TABLE IF NOT EXISTS org_members (
    id VARCHAR(32) PRIMARY KEY,
    organization_id VARCHAR(32) NOT NULL REFERENCES org_identity(id),
    account_id INTEGER NOT NULL UNIQUE REFERENCES owners(id),
    unit_id VARCHAR(32) REFERENCES org_units(id),
    manager_id VARCHAR(32) REFERENCES org_members(id),
    display_name VARCHAR(160) NOT NULL,
    kind VARCHAR(16) NOT NULL CHECK (kind IN ('ceo', 'manager', 'specialist')),
    position VARCHAR(100) NOT NULL,
    active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CHECK (manager_id IS NULL OR manager_id <> id),
    CHECK ((kind = 'ceo' AND unit_id IS NULL AND manager_id IS NULL)
           OR (kind <> 'ceo' AND unit_id IS NOT NULL AND manager_id IS NOT NULL))
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_org_hierarchy_ceo ON org_members (organization_id) WHERE kind = 'ceo' AND active;
CREATE UNIQUE INDEX IF NOT EXISTS uq_org_hierarchy_unit_manager ON org_members (unit_id) WHERE kind = 'manager' AND active;
CREATE INDEX IF NOT EXISTS ix_org_hierarchy_manager ON org_members (manager_id);
CREATE TABLE IF NOT EXISTS org_member_mission_access (
    mission_id VARCHAR(32) PRIMARY KEY REFERENCES org_missions(id),
    member_id VARCHAR(32) NOT NULL REFERENCES org_members(id)
);
CREATE INDEX IF NOT EXISTS ix_org_member_missions ON org_member_mission_access (member_id);

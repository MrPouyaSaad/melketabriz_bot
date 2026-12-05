-- advisor24: additive
-- Organization mission schema. Owner binding remains a separate, explicit operation.
CREATE TABLE IF NOT EXISTS org_identity (
    id VARCHAR(32) PRIMARY KEY,
    owner_id INTEGER REFERENCES owners(id),
    CONSTRAINT ck_org_identity_single_org CHECK (id = 'melketabriz')
);
CREATE TABLE IF NOT EXISTS org_missions (
    id VARCHAR(32) PRIMARY KEY,
    organization_id VARCHAR(32) NOT NULL REFERENCES org_identity(id),
    assignee VARCHAR(32) NOT NULL,
    title VARCHAR(160) NOT NULL,
    brief TEXT NOT NULL,
    status VARCHAR(20) NOT NULL,
    revision INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_org_missions_organization_id ON org_missions (organization_id);
CREATE INDEX IF NOT EXISTS ix_org_missions_assignee ON org_missions (assignee);
CREATE TABLE IF NOT EXISTS org_filing_briefs (
    mission_id VARCHAR(32) PRIMARY KEY REFERENCES org_missions(id),
    details JSON NOT NULL
);
CREATE TABLE IF NOT EXISTS org_mission_contracts (
    mission_id VARCHAR(32) PRIMARY KEY REFERENCES org_missions(id),
    actor VARCHAR(32) NOT NULL,
    request_key VARCHAR(80) NOT NULL,
    fingerprint VARCHAR(64) NOT NULL,
    details JSON NOT NULL,
    CONSTRAINT uq_org_mission_contracts_actor_key UNIQUE (actor, request_key)
);
CREATE TABLE IF NOT EXISTS org_mission_events (
    id SERIAL PRIMARY KEY,
    mission_id VARCHAR(32) NOT NULL REFERENCES org_missions(id),
    revision INTEGER NOT NULL,
    actor VARCHAR(32) NOT NULL,
    status VARCHAR(20) NOT NULL,
    report TEXT,
    created_at TIMESTAMPTZ NOT NULL,
    CONSTRAINT uq_org_mission_events_mission_revision UNIQUE (mission_id, revision)
);
CREATE INDEX IF NOT EXISTS ix_org_mission_events_mission_id ON org_mission_events (mission_id);
CREATE TABLE IF NOT EXISTS org_marketing_analyses (
    mission_id VARCHAR(32) PRIMARY KEY REFERENCES org_missions(id),
    snapshot JSON NOT NULL
);
CREATE TABLE IF NOT EXISTS org_mission_assessments (
    mission_id VARCHAR(32) NOT NULL REFERENCES org_missions(id),
    revision INTEGER NOT NULL,
    quality INTEGER NOT NULL,
    criteria_met BOOLEAN NOT NULL,
    PRIMARY KEY (mission_id, revision)
);
CREATE TABLE IF NOT EXISTS org_executive_decisions (
    id VARCHAR(32) PRIMARY KEY,
    run_id VARCHAR(32) NOT NULL REFERENCES org_missions(id),
    request_key VARCHAR(80) NOT NULL,
    proposal JSON NOT NULL,
    owner_id INTEGER REFERENCES owners(id),
    approved BOOLEAN,
    decided_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL,
    CONSTRAINT uq_org_executive_decisions_run_request UNIQUE (run_id, request_key)
);
CREATE INDEX IF NOT EXISTS ix_org_executive_decisions_run_id ON org_executive_decisions (run_id);
CREATE TABLE IF NOT EXISTS org_executive_cycles (
    key VARCHAR(40) PRIMARY KEY,
    config JSON NOT NULL,
    run_id VARCHAR(32) REFERENCES org_missions(id),
    status VARCHAR(20) NOT NULL,
    fence INTEGER NOT NULL,
    next_at DOUBLE PRECISION NOT NULL,
    lease_until DOUBLE PRECISION NOT NULL,
    last_error VARCHAR(80),
    report JSON
);
CREATE INDEX IF NOT EXISTS ix_org_executive_cycles_next_at ON org_executive_cycles (next_at);
CREATE TABLE IF NOT EXISTS org_automation_decisions (
    key VARCHAR(120) PRIMARY KEY,
    run_id VARCHAR(32) NOT NULL REFERENCES org_missions(id),
    details JSON NOT NULL,
    created_at TIMESTAMPTZ NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_org_automation_decisions_run_id ON org_automation_decisions (run_id);

# MT-ORG-CORE-01 — organization core

The singleton `melketabriz` is independent of all Advisor24 bot tenants. Its optional
`owner_id` refers to an existing Advisor24 Owner. Migration seeds only the
organization identifier; it does not infer an owner or provision a tenant. Access
fails closed until enabled and explicitly bound to an active account. Agent
credentials are not owner panel credentials.

## Private API

Base path: `/api/internal/org/v1`. Supply a role Bearer token; browser origins
are rejected. Set a different random token of at least 32 characters for each
enabled role in `ADVISOR24_ORG_TOKEN_<ROLE>`. The legacy property key cannot be reused.

| Method and path | Access |
| --- | --- |
| POST /missions | CEO; body: assignee, title, brief |
| GET /missions | CEO: all; specialists: own role only; optional after cursor |
| GET /missions/{id} | Same visibility; returns report and ordered history |
| POST /missions/{id}/progress | Assigned specialist only; body: status, revision, report |
| GET /properties/{code} | Filing only; sanitized published property facts via existing Advisor24 lookup |

Workflow: queued → running → completed or failed. Final states require a
report. A stale revision returns 409; mission state and event commit together.
Mission briefs and reports are visible to the CEO and assigned role. Do not
copy customer contact or transcripts into mission text. Marketing and Customer
Relations have mission access only; there is no publishing, cross-advisor chat
access, or outbound messaging.

## Visit inbox boundary

Future intake must reference a qualified request from the independent central
AI Chat and reuse its CRM identity and consent data, not copy contact data into
mission storage. Intake needs an idempotency constraint on the source request,
an initial pending_assignment state, and assignment by the bound owner via a
separate authenticated human action. No agent receives assignment permission.
Reporter integration requires a verified owner-only route; no notification,
inbox persistence or assignment endpoint is enabled by this migration.

## Isolated validation and rollback

```powershell
.\.venv\Scripts\python.exe -m unittest scripts.test_org_core scripts.test_ai_chat_crm scripts.test_ai_chat_reporting
```

For a provisioned development database only, verify the selected database has
the existing Advisor24 schema, then run
`python -m scripts.migrate_org_core`. Add `--bind-owner` with the independently
verified Owner primary key only when that binding is known; never use an advisor
tenant ID or a test ID outside the test fixture. Set
`ADVISOR24_ORG_CORE_ENABLED=1` only in the intended environment after provisioning.
Before migration, back up the target database. To roll back, disable the feature,
remove the role credentials from the runtime, and revert the application
revision if needed. The additive organization tables can remain without
affecting existing workflows, preserving mission history.

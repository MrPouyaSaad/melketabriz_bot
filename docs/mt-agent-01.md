# MT-AGENT-01 — Filing workflow

Base branch: feat/mt-org-core-01, commit a0ffea81580a858fd553d9f52ff13a97065bf462,
with the existing uncommitted organization-core implementation carried into
feat/mt-agent-01.

The role-authenticated API uses the existing organization gate. It does not
create a bot, use the shared property MCP key, expose the legacy MCP publisher,
or modify Advisor chat. No MCP server is added by this change.

Under `/api/internal/org/v1`:

1. CEO creates a mission with `POST /missions`: `title`, `brief` (objective),
   `assignee: FILING_MANAGER` and `filing` with one to five `codes`, `priority`,
   timezone-aware future `deadline`, and `acceptance_criteria`. The existing
   mission ID is the stable identifier. Older unstructured missions remain supported.
2. Filing reads `GET /missions`, claims work with `POST /missions/{id}/progress`
   using `status: running` and the current `revision`, and reads
   `GET /missions/{id}/properties`. Use `?code=123` for one authorized code,
   and `images=true` for available HTTPS gallery metadata. Without a code the
   bounded batch covers the plan. The adapter uses the tenant_001 source context
   and the existing Advisor24 transport, not the publishing server.
3. Filing submits `POST /missions/{id}/filing-report` with `revision`,
   `evidence` keyed by each mission code, `gaps`, and `advice`. Each criterion
   is a result (acceptable/adverse/unknown) and an optional internal evidence
   reference. An adverse valuation means materially above appraisal; an
   adverse purchase condition means unacceptable. References are agent
   attestations, not independently authenticated by this endpoint. No
   reference means unverified, with a suggested internal reviewer. No customer
   or seller contact information should be included in evidence or reports.
4. CEO reads `GET /missions/{id}` and posts `revision`, `decision` (accepted
   or changes_requested) and `feedback` to `POST /missions/{id}/review`.
   After changes_requested, filing starts the same mission again. Prior
   reports remain in history and the report number increments separately
   from the mission revision.

Listing output is an allowlist; raw payloads, management actions and customer
data are not exposed. Source text and images may be missing. No substitute
description, valuation, availability, or commission is invented. Missing
source price fields are omitted. A listed publication flag is not proof of
legal clearance or inventory availability.

Migration: the existing explicit organization migration adds
`org_filing_briefs` (one JSON plan per mission). No old columns change.
Structured reports reuse append-only mission events; apply on a development
database only. Roll back by disabling the feature, retaining a database
backup including all event history, and reverting the application code.
Older code will not interpret structured report JSON or new statuses, so
keep the organization API disabled while running the older revision.

Verification:

```powershell
.\.venv\Scripts\python.exe -m unittest scripts.test_org_core scripts.test_ai_chat_crm scripts.test_ai_chat_reporting
```

Live readiness still requires the verified organization owner binding,
validation of the configured tenant_001 source and approved listing fields,
and a client or a separately authorized read-only MCP integration.

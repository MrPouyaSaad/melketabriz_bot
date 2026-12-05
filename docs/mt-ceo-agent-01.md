# MT-CEO-AGENT-01 — organization daily coordination

The CEO toolset reuses the existing role-authenticated Remote MCP and
mission history. No new MCP server, direct Dot connection or automatic
schedule has been enabled.

1. CEO calls start_daily_coordination with the Tehran calendar date,
   priority and deadline. It opens linked Marketing and Customer Relations
   missions in parallel. Replaying the same day and parameters returns the
   same identifiers. A different brief for the same date conflicts.
2. Marketing records the authorized Metricool-shaped snapshot. CEO chooses
   an observed signal plus an area and budget, then calls delegate_daily_filing.
   No filing task opens before evidence is present. This keeps the market
   interpretation explicit and avoids inventing demand from engagement.
3. Filing checks Advisor24 and submits a structured approval. Marketing
   reads the linked result, revalidates approved listings, and creates
   draft content only. The child and parent IDs and filing report revision
   are preserved. The daily report flags a draft if its linked filing
   approval was superseded or returned.
4. Customer Relations submits an internal report. The CEO sees same-day
   pending visit references in the management report; the inbox remains
   a separate read tool for other dates. The management report does not
   expose contacts or transcripts. A disabled/unavailable central service
   is reported as null, not a zero-visit day.
5. CEO can review reports, return them and record a 1–5 quality assessment
   with a criteria-met result. Missing assessments are null and not counted
   as zero. The report shows received, currently completed, returned,
   overdue and assessment coverage for the linked daily missions.
6. The owner can read the CEO's daily report via the signed Owner panel
   session using GET /api/org/executive/daily/{run_id}. CEO proposes a decision
   for that owner. Only the current bound Owner can approve/reject it, using
   the human session and CSRF token on POST /api/org/executive/decisions/{id}.
   The decision and owner/timestamps are stored. With explicit approval,
   CEO can delegate an idempotent internal review. This does **not** give any
   tool permission to publish, edit a listing, assign a specialist or contact
   anyone. Existing owner controls remain independent.

CEO-only MCP tools: start_daily_coordination, delegate_daily_filing,
get_daily_management_report, propose_owner_decision, delegate_approved_review.
Existing mission tools retain their role controls. There is no Owner decision
tool in MCP and no external notifications from the daily workflow.

## Sandbox verification and rollback

The existing explicit organization migration adds org_executive_decisions
and org_mission_assessments. No production DB or migration was run.
Use a disposable database, synthetic roles, owner session, customer,
Metricool counters and listing fixtures. The test checks the daily flow,
duplicate suppression, pending visit references, approval boundaries and a
CEO MCP report read.

    .\.venv\Scripts\python.exe -m unittest scripts.test_central_customer scripts.test_org_marketing scripts.test_org_expansion scripts.test_org_mcp_oauth

To roll back, disable the organization API and revert the application revision;
keep the additive decision/assessment tables and mission audit records.
No Dot installation, production activation, scheduling or external execution
is part of this change.

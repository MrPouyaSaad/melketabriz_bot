# Advisor24 Staging — Asgar A technical handoff

Status: `mt-ceo-session-30d-01` deployed to Staging; Dot acceptance pending.
Codex does not sign in to Dot. The owner hands this document to Asgar A.

## Interfaces

- CEO browser: `https://dot-staging.advisor24.ir/dot-console/bridge`.
  Use the existing authorized CEO session; the browser never receives a manager bearer.
  GET lists Bridge missions; GET with `mission_id` displays that mission and its events.
  POST uses the same-origin form, session CSRF token, and server-resolved manager grant.
- Internal Staging Gateway: GET `/api/internal/org/v1/gateway/tools` lists the authenticated
  role's capabilities. POST `/api/internal/org/v1/gateway/call` accepts
  `{"tool":"…","arguments":{}}`. Property tools additionally require a top-level
  `mission_id` granted to the calling manager; a CEO bearer is rejected for these calls.
  Keep this interface private and the bearer server-side.
  The catalog is authoritative for the six managers; a catalog entry is not proof of a live test.
- Filing: `search_properties` accepts `filters`, `page`, `limit`.
  Use source `area_ids`, `ptype`, and `trade`; follow pagination.
  Use `get_property`, `get_property_gallery`, and `get_property_image` to check evidence.
  Asking price and comparable asking prices are not verified transaction value.
- Customer: the Gateway already has consent-scoped case/transcript reads and draft-only
  reply recording. The existing customer visit entry point can enqueue notifications;
  do not call it as a manager or use it for an operational test of a no-send workflow.
- Sales, market research, marketing and monitoring: use the per-role catalog. The catalog
  does not imply unrestricted CRM access, a valuation service, or external publishing.

## Acceptance sequence after the candidate is deployed

1. Asgar A assigns a filing mission with a goal, deadline including timezone, and explicit
   acceptance criteria. Record the Mission ID.
2. Run a read step, reload the same ID, and choose the next step from the resulting evidence.
   Pause and resume; check that earlier steps remain and replaying a successful identical
   request returns 409. A failed Gateway step should block the mission with a recorded reason.
3. Use real published listings for filing. Identify source coverage, comparable asking prices,
   missing evidence and verified/conditional/rejected listings. Do not invent candidates.
4. Submit the report for CEO review. Request a correction and verify that the replacement
   report and original revision both remain on the same ID. Accept only if the stated
   criteria are met. Record the Mission ID and event revisions in the acceptance result.
5. Use only the fixed synthetic visit fixture and check the isolated inbox.
   Do not send customer messages or assign an advisor.

The workspace candidate accepts filing reports as JSON with `summary` and `options`
(zero to ten). Each option specifies `code`, `disposition`, `reason`, and optionally
`appraisal` and `appraisal_basis`. The server builds listing facts from mission evidence.
The internal customer-manager tool `record_synthetic_visit` accepts only
`mission_id`, `request_key`, and `fixture: "staging-visit-ready-v1"`. Its receipt is
stored both in the mission contract's isolated inbox record and in mission events.
Read it via GET `/api/internal/org/v1/gateway/synthetic-visit-inbox/{mission_id}`.
It is not stored in the live visit inbox or notification outbox.
This tests isolated recording, not conversation intake or the live CRM workflow.
Complete role/domain verification and live acceptance are still open.

## Technical evidence

- On the currently deployed release, all seven internal Gateway tool catalogs
  returned the expected role. Counts: CEO 15, Filing 11, Customer Relations 12,
  Sales 8, Market Research 8, Marketing 8, Monitoring 4. This verifies identity
  and catalog availability, not every listed operation.
- On the currently deployed release, Filing's area-ID search returned five
  Advisor24 rows and reported another page. The call used no initial listing code.
- The candidate's local Bridge test verified persisted blocking on a simulated
  Gateway failure, resume, three evidence steps, report and CEO acceptance on
  the same local test ID. This is not a Staging mission ID.
- Integration release: `/opt/advisor24-staging/releases/mt-ceo-integration-01`.
  Code-only rollback target: `/opt/advisor24-staging/releases/advisor24-staging-mt-ceo-org-final-unblock-20261205-r2`.
  An operator can atomically repoint Staging's current symlink to r2, restart only
  `advisor24-staging-web.service`, verify health and check anonymous Bridge HTTP 401.
  No schema migration was applied; rollback does not erase the pilot records.
- `MT-REAL-CUSTOMER-01`: mission `aa0cb43f6f9b4dc6937b806a6ebe65fb`, visit
  `f71b3b105a354ccf960d336aa21c1709`. Idempotent replay, CEO inbox read and matching
  inbox/history digest after service restart. Audit 707. Fixed fixture; no full chat intake tested.
- `MT-REAL-FILING-01`: mission `1c12f7f0e6c142a0ac400479b3807431`, two real
  ten-row pages, detail and three-image gallery for 11761; structured report revision
  and Bridge recovery not exercised live. Audits 715 and 716 record denied role tests.
- All seven identities returned their expected role. No Dot session was used.

## Fixed CEO session acceptance

- Only a fresh HTTPS Staging login of the existing active `staging-dot-ceo`
  with active CEO membership gets a 30-day server expiry and Secure, HttpOnly,
  SameSite=Strict cookie. Reads do not renew it. Other accounts retain the
  original lifetime. Logout, session revocation and account deactivation still apply.
- In the actual Dot cloud browser, sign in once, then read the existing synthetic
  mission at `/dot-console/ceo?mission_id=c143b6294a0d485194952b5a7fa88b11`.
  After more than 60 minutes with no Advisor24 activity, read the same URL again.
  Do not submit a form or sign in again between reads. No new mission is necessary.
- Match the two successful `dot_console.workspace` GET records by mission,
  CEO audit actor and non-authenticating session reference. Confirm they match
  the initial `dot_console.login`, with no intervening successful CEO login.
  Report timestamps, statuses and audit IDs, not the credential.
- Local integration testing used an advanced session age for the 61-minute and
  30-day boundaries. It also checked logout revocation, account deactivation
  and that reads do not refresh expiry. It does not prove browser retention.
- The code rollback target is `mt-ceo-integration-01`. If rollback must also
  withdraw already-issued 30-day access, revoke the affected test CEO sessions
  explicitly in the existing session store; switching code alone does not revoke them.

## Filing execution pilot — workspace only, not approved for deployment

- Staging feature flag: `ADVISOR24_FILING_EXECUTION_PILOT=1`. Leave unset or
  set to `0` to disable. The feature also requires the existing HTTPS Staging vhost
  and existing console guards. No schema migration: the grant is stored in the
  existing mission contract. Do not deploy until the owner approves and the
  remaining integration checks pass.
- The CEO opens `/dot-console/ceo?mission_id=c143b6294a0d485194952b5a7fa88b11`
  and chooses **Authorize filing execution**. The assigned active manager is
  resolved server-side. The response sets a separate 15-minute HttpOnly cookie
  for `/dot-console/filing`; it does not change the CEO cookie. The redirect
  contains only the mission ID. CEO can revoke the grant from the same mission.
- Asgar A should verify the filing actor can use that redirected page without
  login, cannot change the mission ID, and retains CEO access in the CEO page.
  Start the mission, search, open a listing's details and choose **Open synthetic
  gallery**. The gallery contains local fixture illustrations, not listing photos.
  Then submit five conditional options; leave unused rows blank. CEO should read the report and
  request correction, then verify both revisions on the same ID. Do not execute
  on behalf of the specialist if the actual Dot cannot use the scoped cookie.
- The existing form is the submission interface; there is no parallel API.
  Compare Audit actions `organization.web_ops_grant_execution` (CEO),
  `organization.web_ops_execution_read` (Filing), `organization.web_ops_complete`
  (Filing, report ID) and `organization.web_ops_return_report` (CEO, report ID).
  Retry the same report form and expect 409 without a new report. Revoke the grant
  and verify it returns 403. The filing page also rejects expired grants and a
  different mission ID.
- After owner approval only, copy `apps/web/dot_operations.py` and
  `apps/web/templates/dot_operations.html` into a separate release based on the
  current Staging release, enable the flag in the Staging web environment, switch
  the Staging release symlink, and restart only `advisor24-staging-web.service`.
  No migration. To roll back, disable the flag, restore the previous release
  symlink, and restart the same service. Do not deploy the full dirty workspace.
- Customer and all other managers remain out of scope. Local integration tests do
  not establish that the actual Dot can use the browser flow.

### One-property read probe (workspace only)

After the owner confirms the actual Dot has a supported way to use this
interface, the only new HTTPS Staging route to allow at the edge would be the
exact path `/dot-console/filing/read-probe`; do not expose the internal Gateway.
On the original CEO mission page choose **Authorize one-property read probe**.
The response redirects to the exact path with the original `mission_id`.
The separate 15-minute HttpOnly cookie is scoped to the probe path and cannot
submit a report. The JSON returns mission metadata, one synthetic property,
the filing role and the persisted Audit ID. Compare that ID with
`organization.filing_read_probe`. CEO can revoke this grant independently.
Nothing in this probe has been deployed.

### Filing MCP synthetic read candidate (workspace only)

The additive operation `read_staging_filing` is exposed only by the existing
subject-bound OAuth organization Filing MCP in synthetic Staging mode and with
`ADVISOR24_FILING_MCP_PILOT=1`. The internal web service must also enable
that flag. It checks the existing Filing bearer and mission assignment again.
Do not point the generic Advisor24 Property connector at an unscoped role token.
The Dot connection's actual OAuth subject/role binding must be verified before
enabling this capability; its display name does not prove that binding.

First acceptance input:
`{"mission_id":"c143b6294a0d485194952b5a7fa88b11","operation":"property","code":"STG-P010"}`.
Use the fixture ID `STG-P010` (not the display code or the real listing lookup).
Other read operations: `mission`, `search` (optional structured query/cursor),
and `gallery` (empty images are valid for fixtures with no image data).
Prices are synthetic and explicitly denominated in toman. Sale asking prices
are separate from rental deposit and monthly rent. Published, draft and expired
are distinct fixture states, independent of availability. No reliable fixture
availability, viewing eligibility, appraisal amounts or appraisal dates are
available; those values are null and unsupported filters are rejected.
Search preserves stable fixture order; unsupported fields are rejected.

After approval and subject verification, stage the MCP adapter and internal API
changes on the existing Staging services; no schema migration is required for
reads. Leave the Gateway private. Roll back by turning the flag off on both
services and restoring their prior release if needed. No report write path was
added for the original mission, and no Dot acceptance run has occurred.

### Published catalog adapter on Advisor24 Property (not deployed)

- `get_property_filter_options(page=1)` reads `/areas/list/with-search`;
  nested subareas stay attached to their parent. This is not a complete options
  API for every filter. Separate city options, building age and monthly rent
  filtering were not established.
- `search_properties(query, page, limit)` reads `/properties/list`, then
  exposes only published listings. Use `next_request` unchanged for the next
  page. `price_min/max` mean deposit for rental, offer price for sale.
- `get_property_share_details(code)` reads `/properties/share/by-code/{code}`
  and projects known structured fields. Raw Share text is withheld; missing
  price/visit/appraisal evidence is not inferred. Keep using existing detail,
  batch, image and gallery tools for their prior contracts.
- Direct source smoke test: area catalog metadata, two pages with identical
  filters, successful Share for 61783 and eight images via the existing gallery.
  This does not prove the new MCP wrapper was invoked by Dot.
- Proposed scope after approval: only the existing Advisor24 Property service,
  adding the adapter and required repository imports, and setting
  `ADVISOR24_PROPERTY_PUBLISHED_CATALOG=1` (mutually exclusive with synthetic
  search). Validate deployment imports and existing tools before switching.
  Rollback: unset the flag and restore the previous release. No new HTTP API,
  schema migration, or service is needed.
- Workspace-only description candidate (not deployed): listing descriptions are
  read from the same `https://arus-api.melketabriz.ir/api/apu/properties/share/by-code/{code}`
  endpoint and `data.template` field used by the Telegram caption source helper.
  No Share batch endpoint is present in the repository, so the candidate reads
  only codes in the current page with at most four concurrent requests and
  `(3, 8)` second connect/read timeouts. Search rows and the `data` records from
  `get_property`/`get_properties_batch` carry `description`,
  `description_status`, and `description_status_label`. Missing text and
  per-code errors retain their rows; contact lines and mobile numbers are
  withheld. The candidate does not invoke or change the Telegram publisher.
  Real Roshdiyeh source validation and deployment are still required; do not
  treat this workspace candidate as the active service.

# MT-CUSTOMER-RELATIONS-02 — sandbox

This extends the [central intake](mt-customer-relations-01.md); advisor chat
continues to use the existing prompt, stream transport and session rules.
The model only extracts a typed patch from the newest redacted turn and prior
structured needs. It does not render listings, grant consent, verify identity,
choose an advisor or register a visit. Listings and monetary values come from
the scoped Advisor24 inventory adapter. Explicit confirmation and consent in
the central intake form remain mandatory even if a customer expresses interest
in chat. Only the owner can assign a queued visit.

## Opt-in dependencies

- `ADVISOR24_CENTRAL_AI_ENABLED=1` opts into the existing provider for
  central extraction. Use the provider's existing service credential, never
  add it to Git. Common phone/email/URL patterns are stripped; this is not
  a general personal-data classifier. Keep this flag off until the provider
  and data handling are approved. The separate intake form remains available.
- No operational OTP sender/validator was found in the project. The optional
  `ADVISOR24_CENTRAL_PHONE_VERIFY_URL` HTTPS adapter calls an approved
  verification service with a central conversation ID, proof and consume
  request. Inject `ADVISOR24_CENTRAL_PHONE_VERIFY_TOKEN` and
  `ADVISOR24_CENTRAL_PHONE_VERIFY_ISSUER`. The service must consume the proof
  atomically and return `verified_and_consumed: true`, `issuer`,
  `conversation_id`, `verified_phone` and integer `verified_at`. The app
  requires an exact session binding, issuer match and verification within
  five minutes. Missing configuration fails closed. No OTP generation or
  verification by a local mock is enabled in application runtime.
- Profile and output limitations: search remains purchase-only for supported
  listing kinds; other needs can be retained for staff. Ambiguous area names
  require clarification. Extracted context is retained for the current case.

## SQLite migration and Reporter

The explicit command `python -m core.ai_chat_schema <sandbox.sqlite3> --central`
now installs through schema v5. Validate on a copy and back it up first.
The advisor outbox references a lead with one row per workspace/lead; a visit
is a different event entity, so v5 adds a visit lane with one row per visit.
Visit and outbox insertion commit together. It uses the **same** AI Chat
Reporter dispatcher, retry delay policy and existing Reporter delivery ledger,
not a new worker or outbound channel. The existing AI Chat report lane
continues independently. Old v4 visits are not automatically enqueued.

The central lane is opt-in: the existing `python -m core.ai_chat_reporting`
command processes it only when `ADVISOR24_CENTRAL_REPORTER_ENABLED=1` and
`ADVISOR24_CENTRAL_REPORTER_SOURCE_BOT_ID` selects an already authorized
Reporter source matching the organization owner. The activation flags were
not enabled for a real sender. Consent and ownership are checked again before
delivery. The notice contains the visit and case references, code, a bounded
structured needs summary, time and status. Never phone, transcript or raw area
ID input. CEO's inbox displays the request and notification status.

Known failures use backoff, abandoned outbox leases are reclaimed, and the
same key is used on retries. An ambiguous crash after dispatch starts but
before the Reporter ledger records the result is **not** blindly resent:
the existing ledger's `sending` state requires reconciliation to avoid a
duplicate external message. Do not mark it failed without checking delivery.

Rollback: disable all central flags and retain the migration backup and
outbox history. No changes to the advisor AI Chat records are necessary.

## Verification

```powershell
.\.venv\Scripts\python.exe -m unittest scripts.test_central_customer scripts.test_ai_chat scripts.test_ai_chat_crm scripts.test_ai_chat_reporting scripts.test_org_core scripts.test_org_expansion scripts.test_org_mcp scripts.test_org_remote_mcp scripts.test_org_mcp_oauth
```

Acceptance uses synthetic customer turns, a fake structured model response,
verified proof adapter fixtures, mock inventory and Reporter delivery, and
a synthetic human owner session. No live provider, identity service, customer,
messages or deployment.

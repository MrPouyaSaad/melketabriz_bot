# MT-DOT-TOOLS-STAGING-UNBLOCK

The two synthetic tools reuse the organization API and the central SQLite inbox.
Advisor24 does not select investments, conduct conversations or run Dot agents.
The 36 deterministic fixtures are entirely invented. Prices are asking prices
in toman, not transaction prices. Missing values are null.

## MCP contracts

- `search_staging_properties`: optional `query` object. All fields are optional:
  `region`, `subregion`, `min_price`, `max_price`, `min_area`, `max_area`,
  `property_type` (apartment, house, office), `listing_status` (published, draft),
  `limit` (1–50, default 20), `cursor`, `dot_mission_id`. Returns `source`,
  `total`, `properties` and `next_cursor`. Pass the same filters with the cursor.
  Records are ordered by synthetic ID; numeric filters exclude unknown values.
- `create_staging_visit_request`: required `request` object, as shown below.
  Returns `id`, both synthetic IDs, `status`, `created_at`, `dot_mission_id`,
  `idempotency_result` and `external_delivery`. IDs `STG-C001`–`STG-C006`
  identify synthetic customers; only returned catalog IDs are valid properties.
  Reuse the same key and payload on retry. A different key for an already
  registered customer/property pair is rejected by the existing inbox rule.
  Neither registration nor replay creates an outbox job or assigns an advisor.

```json
{
  "request": {
    "synthetic_customer_id": "STG-C001",
    "synthetic_property_id": "STG-P001",
    "requested_date": "2099-01-10",
    "requested_time": "14:30:00",
    "customer_message": "Synthetic customer explicitly requests this visit.",
    "readiness_confirmed": true,
    "consent_confirmed": true,
    "idempotency_key": "example-visit-0001",
    "dot_mission_id": "MT-BG-CUSTOMER-01"
  }
}
```

On success, the status is `pending_assignment`, delivery is `disabled`, and
the idempotency outcome is `created` or `replayed`. The request time is
recorded as provided, not booked or sent. Do not enter real contact data.

## Staging installation and acceptance

1. Verify the target is the dedicated Staging service and database. Take a
   consistent SQLite online backup, verify its integrity and preserve the
   current versioned release and environment. No PostgreSQL schema change is
   required by this release.
2. Overlay only this release onto a new versioned copy. Run
   `python -m core.ai_chat_schema "$AI_CHAT_DB_PATH" --dot-staging` as the
   Staging service user with `BOT_ENVIRONMENT=staging` and the explicit
   `AI_CHAT_DB_PATH`. Enable `ADVISOR24_DOT_STAGING_TOOLS_ENABLED=1` only
   for the Staging web unit, then switch the release symlink and verify
   `/health`. Keep `/api/internal/org/v1/dot-staging/` private.
3. Use the existing [gateway](../../scripts/org_remote_mcp.py) with
   `--dot-staging-tools --role ROLE` and the existing [OAuth resource
   validation](../../scripts/org_mcp_oauth.py). Use a distinct HTTPS hostname
   and audience with path `/mcp` for each Staging role, trusted certificates,
   and the existing loopback API on port 8082. The process needs only its
   Staging role token and its Staging OAuth introspection client. Bind each
   gateway to an independently authenticated synthetic OAuth subject. Never
   repoint the Production connector or reuse its credentials. CEO, Filing,
   Customer Relations and Marketing can search; only Customer Relations can
   register a visit. Expose no normal organization tools in this gateway mode.
4. Connect the separate Staging app(s) in ChatGPT/Dot. CEO assigns the Filing
   mission to review at least 20 records and independently rank 10. Customer
   Relations asks for needs/budget in a synthetic conversation and records a
   visit only after explicit readiness and test consent. Repeat the exact
   request and verify the original ID. Check the inbox, the
   `chat_dot_staging_visits` and `chat_activities` rows, and absence of an
   outbox row and assignment. A successful standalone MCP test does not prove
   the agents can run with separate OAuth subjects.

## Rollback

Disable the Staging-only flag/drop-in, stop any new Staging MCP gateways,
restore the previous version symlink, restart the Staging web unit and verify
health. Keep migration 7, the synthetic inbox records and Audit by default;
the additive schema does not change the prior request path. Recover the
pre-migration SQLite backup only if required and with Staging writers
quiesced; reconcile any writes after the backup rather than discarding them.

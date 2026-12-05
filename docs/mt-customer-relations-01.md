# MT-CUSTOMER-RELATIONS-01 — central organization intake

Development branch: feat/mt-org-full-implementation-01, base
a0ffea81580a858fd553d9f52ff13a97065bf462. Existing unpublished changes are retained.

## Sandbox setup

Use an isolated platform database with a synthetic, explicitly bound
organization Owner and a separate disposable AI Chat SQLite file. Initialize
the regular ChatStore, then install the additive schema explicitly:

```powershell
.\.venv\Scripts\python.exe -m core.ai_chat_schema C:/sandbox/ai-chat.sqlite3 --central
```

Set `AI_CHAT_DB_PATH` to that isolated file and
`ADVISOR24_CENTRAL_CHAT_ENABLED=1` in the sandbox only. The central path uses a
fixed organization namespace and a separate path-scoped cookie, not an
advisor service or public advisor key. Existing advice chat routes, provider
and registrations continue to serve advisor sessions.

The phone proof route requires a trusted, server-installed async
`app.state.central_phone_verifier(conversation_id, proof)`. It must validate
and consume a proof for that precise conversation and return the independently
verified normalized mobile number, or no result. No default provider, OTP sender
or caller-supplied verified flag exists. Inject a Fernet key in
`ADVISOR24_CENTRAL_CONTACT_KEY` and an independent high-entropy index key in
`ADVISOR24_CENTRAL_CONTACT_INDEX_KEY`. The test installs a synthetic verifier;
the deployment requires a real approved integration and approved consent copy.
Number plaintext is never stored; raw central transcripts do not go to a model
provider. Central chat provides a guided intake prompt, not open-ended AI advice.

## Public and privileged contracts

| Route | Purpose |
| --- | --- |
| `/ai-chat/organization`, `/intake-form` under it | Central chat and intake form |
| `GET /areas`, `GET/PUT /intake`, `POST /suggestions` under the central prefix | Customer session: structured needs and suggestions; phone not required |
| `POST /phone-proof`, `POST /consent`, `POST /visit` under the central prefix | Server-verified phone, individually granted/withdrawn versioned consent, explicit property-specific visit confirmation |
| `GET /api/internal/org/v1/customer-cases` and `/{id}` | Customer Relations only; current advisor-share consent checked; no transcript or phone |
| `POST /api/internal/org/v1/customer-cases/{id}/suggestions` and `/outcome` | Record candidates from existing tenant_001 search or a predefined follow-up outcome |
| `GET /api/internal/org/v1/visit-inbox` | CEO read-only, no contact data |
| `POST /api/org/visit-inbox/{id}/assignment` | Signed human panel session for the bound Owner, CSRF, explicit eligible advisor tenant ID |
| `POST /api/org/visit-inbox/{id}/contact` | Same human owner checks, assigned request and current consents; audited |

For customer JSON operations use same-origin requests with `X-AI-Chat: 1`.
For Owner POST actions also supply the panel CSRF token in `X-CSRF-Token`.
The advisor tenant must be active and owned by the bound Owner; wider
organization membership is not inferred. Assignment is one-time and logged.
Assigned does not mean visited. A single case is maintained per conversation;
the verified central identity and a unique (customer, property) constraint
prevent duplicate visit requests even across sessions. Changes to needs
invalidate old suggestions until refreshed.

Automatic recommendations currently cover purchase only, using authorized
area, budget, metrage and the supported apartment/house/shop filters.
Other needs can be saved for manual review. A selected candidate is
rechecked for current publication before it can enter the visit inbox.

MCP: Customer Relations adds list_customer_cases, get_customer_case,
suggest_customer_properties and record_customer_outcome. CEO adds
list_visit_inbox. Neither role can grant consent, attest phone verification,
confirm for the customer, assign or retrieve phone through MCP.

The explicit `notify_visit_ready` integration rechecks current consent and
pending state, requires the verified Reporter source and bound owner to match,
and uses the existing Reporter idempotency ledger. It sends only a request
reference, never phone, requirements or transcript. No live dispatcher or
outbound channel is enabled by this change.

## Tests and rollback

```powershell
.\.venv\Scripts\python.exe -m unittest scripts.test_central_customer scripts.test_ai_chat scripts.test_ai_chat_crm scripts.test_ai_chat_reporting scripts.test_org_core scripts.test_org_expansion scripts.test_org_mcp scripts.test_org_remote_mcp scripts.test_org_mcp_oauth
```

Disable `ADVISOR24_CENTRAL_CHAT_ENABLED`, stop any sandbox service and retain
the database backup. Do not remove shared consent or identity tables. Reverting
code leaves the additive tables inert; the older migrator won't accept a v4 file
as a v3 target, so use the pre-change backup if rollback also requires running
that migrator. No production migration or deployment is part of this change.

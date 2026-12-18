# MT-ORG-FULL-IMPLEMENTATION-01 — development handoff

Start: feat/mt-agent-04, a0ffea81580a858fd553d9f52ff13a97065bf462. The prior
organization and MCP work was uncommitted in that checkout and was retained
when switching to feat/mt-org-full-implementation-01.

## What is implemented

- The existing explicit organization migration adds org_mission_contracts with
  a unique (actor, request_key) constraint. The same key and input returns the
  same mission ID; a different input returns 409. Clients should always supply
  a stable request key. Unkeyed legacy calls remain accepted.
- CEO can create and review specialist missions. Marketing can open a linked
  filing request given area, maximum purchase budget and deadline. Filing
  resolves the area using the existing tenant_001 area directory and searches
  the existing property adapter, returning only bounded candidate facts.
  Marketing can read a linked result, but not other Filing missions.
- Report corrections and version history reuse existing mission revisions.
  Reports and returned results are not sent outside Advisor24.
- The four role-specific MCP gateways validate separate audiences, scopes
  and explicitly configured verified OAuth subjects. The platform Owner
  binding remains explicit and independent of the bot used as an inventory source.
- The marketing metrics tool calculates ratios from supplied aggregate
  counters and their provenance. It does not fetch Instagram or publish.
- Customer Relations currently has mission tools only. No advisor transcript
  or contact data is exposed to this role.
- The optional org_reporting function uses the existing Reporter owner-only
  route and its durable idempotency key. It requires the existing verified
  organization owner and a trusted already-linked Reporter source. It is not
  wired to a live worker. No report contents or contact data are sent.

## Keycloak candidate

Keycloak is a viable candidate in design: it is open source and supports OIDC,
authorization code with S256 PKCE, introspection, revocation and refresh rotation.
Generate a placeholder-only realm template:

```powershell
.\.venv\Scripts\python.exe -m scripts.org_keycloak_realm C:/sandbox/advisor24-org-realm.json
```

Use [environment.example](../../deploy/org-sandbox/environment.example) as a guide
for values injected from outside Git. [compose.yaml](../../deploy/org-sandbox/compose.yaml)
is a sandbox-only Keycloak/Postgres template. Use pinned reviewed images (use
PostgreSQL 17 with the supplied volume path), exact redirects, dedicated TLS
and separate OAuth audiences. Configure role-to-subject mappings explicitly;
each gateway refuses to start without the configured subject. Take the platform
Owner ID only from a verified existing account; never reuse a test fixture ID.

The realm contains no accounts or usable secrets. Docker/Podman were not
available for rehearsal. Before treating Keycloak as compatible, validate the
selected release's realm import, role-restricted scopes, actual resource/audience
behavior, discovery and compatible client registration, authorization-code/PKCE
exchange, introspection response claims, immediate revocation semantics, refresh
reuse rejection, and credential rotation. Static template tests and mocked
introspection do not establish these properties. The server-side role/subject
checks must remain enabled even if the IdP is configured to restrict scope.

## Run locally and rollback

Use the [existing HTTPS launch and proxy instructions](mt-agent-04.md) for
each role. Run migration only on an isolated platform DB via
`python -m scripts.migrate_org_core`; the same migration installs the new
table without modifying the AI Chat schema. Use a synthetic Owner in tests.

```powershell
.\.venv\Scripts\python.exe -m unittest scripts.test_org_expansion scripts.test_org_mcp_oauth scripts.test_org_remote_mcp scripts.test_org_mcp scripts.test_org_core scripts.test_ai_chat_crm scripts.test_ai_chat_reporting
```

For later sandbox deployment: validate the Compose rendering and nginx
configuration, provision secret storage and isolated DB/TLS, verify IdP
behavior, then run the acceptance suite. Stop the gateways before rollback;
disable the organization feature and remove credentials. Back up and retain
organization history and the IdP volume; do not drop the additive schema.

## Not delivered or not verified

- Full central AI Chat, customer qualification and visit workflow are not
  implemented. They need an independent central service (not an advisor
  service relabeled), trusted phone proof bound to the session, versioned
  organization consent and revocation, and an owner-authenticated
  pending-assignment inbox. Do not enable assignment or expose advisor chats
  as a workaround.
- Connected Instagram analytics and approved publishing are not implemented.
  Aggregate analysis does not certify provenance. Candidate properties are
  not approval records. There is no independent publishing permission in this branch.
- Live Reporter transport, automatic durable organization notification dispatch,
  actual Keycloak integration, Nginx runtime and full organization E2E remain
  unverified. Neither ChatGPT nor Dot has been connected. No deploy was performed.

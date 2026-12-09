# Dot Operations Bridge (Staging candidate)

The new `/dot-console/bridge` page is separate from the synthetic
`/dot-console/{unit}` exercises. It is enabled only by the existing Dot Console
Staging guard plus `ADVISOR24_DOT_WEB_OPERATIONS=1` and
`ADVISOR24_ORG_CORE_ENABLED=1`. Production is not an allowed host/environment.

The CEO signs in once through the existing console. The CEO chooses an active
manager to create an idempotent mission. The server resolves the mission's
unit and active manager, checks the explicit mission grant, and calls the
**existing** `/api/internal/org/v1/gateway/call` over loopback with that role's
independent server-side `ADVISOR24_ORG_TOKEN_<ROLE>`. No browser request accepts
a role, bearer token, or alternate gateway URL. Missing, short, or duplicate
manager credentials fail closed. A repeat create returns the original mission;
a repeat run is rejected. Events and audit identify the manager member and
mission. Gateway tool authorization remains in force.

The bridge currently supports the Gateway's registered **read** tools for each
role. Filing `search_properties` reuses the Gateway's bot search adapter, and
the CEO report records only returned candidates, count, source, and observation
time. It does not claim these are the ten *best* properties. AI Chat case reads
are available only where the Gateway already authorizes them. No customer
message, visit, CRM mutation, or marketing post is sent or created by this page.
Those workflows require separate scoped tool registration and acceptance tests.

## Staging acceptance still required

1. Confirm all six independent role credentials and the existing Gateway are
   configured in the isolated Staging service; example env slots are not
   credentials. Preserve the running release and database backup.
2. Deploy only to the dedicated Dot Staging origin. From the **actual Dot
   browser**, sign in as CEO, open `/dot-console/bridge`, create a Filing
   mission, and run `search_properties` with a bounded real filter.
3. Check that returned codes exist in the authorized source, the Gateway audit
   and mission event both exist, and the CEO inbox shows the report. Repeat
   create/run and test a cross-unit tool, forged mission ID, missing session,
   and missing manager token.
4. Do not mark the bridge operational until the above browser exercise passes.

Local tests use synthetic identities and a mocked Gateway response. They prove
authorization and idempotency behavior, **not** Staging connectivity or real
data. The Dot platform's cookie persistence and need for an initial CEO sign-in
remain to be established in the actual Dot browser.

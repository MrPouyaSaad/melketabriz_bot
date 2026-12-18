# MT-CEO-WEB-OPERATIONS-V1

Only the separate Dot Staging origin is supported. Browser operations do not
call any MCP endpoint. The existing member identities, organization grants,
mission history, and synthetic visit inbox are reused.

1. Start at `https://dot-staging.advisor24.ir/dot-console` and sign in using the
   dedicated CEO staging credential. Open **Organization Management →
   عملیات سازمان**, or go to `/dot-console/ceo`.
2. Assign `MT-BG-FILING-01` to Filing and `MT-BG-CUSTOMER-01` to Customer
   Relations. The acceptance smoke can already have completed these references;
   distinguish the smoke records from later work done by an actual Dot agent.
3. Use separate browser sessions for the managers. Filing uses
   `/dot-console/filing`; Customer Relations uses
   `/dot-console/customer-relations`. Start the assigned mission and submit a
   report after completing the synthetic work. Filing priorities follow the
   order entered by the manager. The customer message is a test fixture; only
   the manager's submitted text is recorded as a reply.
4. Open the two mission records from the CEO inbox and check report IDs and
   the central synthetic visit ID. Pick an unused synthetic customer scenario
   when starting the real Dot exercise. The inbox deliberately rejects a
   second visit for a customer/property pair, even under a different mission.
   Do not treat the browser smoke as proof of autonomous Dot execution.

Other operations: `/dot-console/sales`, `/dot-console/market-research`,
`/dot-console/marketing`, and `/dot-console/monitoring`. Monitoring is
read-only and sees workflow counts and operations audit, not private reports
from other units. Review or reset test scenario data only in Staging.

## Deploy and roll back

Take a PostgreSQL dump from the isolated Staging cluster on port 55432, an
integrity-checked SQLite backup from the Staging chat database, and a copy of
the current dedicated Dot vhost and release pointer. Preserve the existing
MCP include and credential configuration. No database migration or worker is
needed. Grant only `INSERT` on `org_member_mission_access` to the Staging
web database role if that role currently only has `SELECT`. Prepare a
versioned copy of the running web release, apply the
reviewed changes, set `ADVISOR24_DOT_WEB_OPERATIONS=1` on the Staging web unit,
validate Nginx configuration, switch the Staging web pointer, restart that
unit and reload Nginx. Verify web health and the seven browser surfaces.

Rollback: remove only the web-operations feature drop-in, restore the previous
Staging web symlink and the saved Dot Staging vhost, validate with `nginx -t`,
reload Nginx and restart the Staging web unit. The mission grants and SQLite
visit audit can remain, preserving evidence without exposing the new routes.
Revoke the table's newly added `INSERT` privilege if this release added it.
Do not restore the backups over a live database as part of routine rollback.

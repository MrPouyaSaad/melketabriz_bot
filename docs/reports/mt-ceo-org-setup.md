# MT-CEO-ORG-SETUP — Staging release and rollback

Do not deploy until the owner approves the Staging deployment. This feature
does not change the Mission Queue, Filing Worker, or existing organization
bearer API. A hierarchy member session cannot access legacy console missions.
Mission membership is read-only in this phase; a missing explicit grant denies
access, and no legacy mission is automatically granted to a member. Existing
Staging missions with a member grant are excluded from role-only console,
API, reporting and executive views; switching the UI flag off does not reopen
those legacy paths while the grant table is present.

## Staging deployment

1. Build and verify a separate Staging release using the established
   [Staging runbook](../../deploy/STAGING_RELEASE.md). Take a verified Staging
   PostgreSQL backup and confirm the service and database targets. Do not
   replace the existing release in place.
2. Use the existing migration ledger. On this environment the migration may
   already be applied from MT-ORG-TECH-02; if so, require an unchanged checksum
   and no pending migration rather than forcing a re-run.

   ```sh
   export PGSERVICE=advisor24-staging-admin
   export PGSERVICEFILE=/etc/advisor24-staging/pg_service.conf
   export PGPASSFILE=/etc/advisor24-staging/migration.pgpass
   .venv/bin/python deploy/migrate.py --env-file /etc/advisor24-staging/migrate.env \
     --database advisor24_staging --plan
   # Only if the verified additive migration is pending:
   .venv/bin/python deploy/migrate.py --env-file /etc/advisor24-staging/migrate.env \
     --database advisor24_staging --apply --approval staging:MT-CEO-ORG-SETUP
   ```

3. Give the Staging web role only SELECT/INSERT/UPDATE on `org_units` and
   `org_members`, and SELECT only on `org_member_mission_access`. If default
   grants were broader, revoke excess privileges on these three tables only.
   In the Staging app environment, run
   `python -m scripts.bind_staging_hierarchy_ceo --ceo-account-id <verified-id>`
   with the verified ID of the existing synthetic `staging-dot-ceo` account.
   The account must be active, have the dedicated CEO console role, and own no
   tenants. An existing matching binding is reused; the command refuses to
   replace another binding.
4. Enable `ADVISOR24_ORG_HIERARCHY_ENABLED=1` only in the Staging web unit.
   Install the updated dedicated Dot Staging vhost from
   [the example](../../deploy/nginx/advisor24-dot-staging.conf.example), preserve the
   dedicated certificate, and validate `nginx -t` before reload. Switch the
   Staging release atomically and restart only the Staging web service.
5. Sign in using the CEO test account. Open Organization Management and, if
   necessary, initialize the six standard units — the action is idempotent.
   Select existing restricted synthetic human accounts for managers and
   specialists. Neither this page nor this release provisions identities or
   credentials. Run the role-isolation tests before making the console available.

## Rollback

Disable the hierarchy flag and restore the old dedicated vhost and Staging
release. Validate and reload Nginx, restart only the Staging web unit, and
verify the original Dot Console. Leave the additive tables and migration
ledger intact by default: nothing in the prior release needs them, and
preserving them retains the real Audit and relationships.

If schema removal is explicitly required, rehearse it against a separate
verified Staging restore first. After stopping Staging writers and backing up
the hierarchy tables, remove only `org_member_mission_access`, `org_members`,
then `org_units` in that order, without CASCADE, and remove the matching
`20261205_0001_org_hierarchy.sql` ledger row in the same transaction. Do not
remove test accounts or Audit history as part of the schema rollback. Never
run this rollback against Production.

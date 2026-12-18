# Advisor24 staging release runbook

This runbook is for an isolated staging environment only. The service files
under `deploy/org-sandbox/` are examples; they are not installed or enabled by
the release builder. Do not point staging at production databases, bot
credentials, property integrations, customer records, OAuth clients, or Dot.

## Release contents and safety

`scripts/build_release.ps1` packages the current checkout, including its
uncommitted source, while excluding Git metadata, environment files, private
keys, databases, runtime data, and local backups. It produces a ZIP and a
SHA-256 sidecar. It refuses to overwrite either output. ZIP entry ordering and
timestamps are normalized; use the same source tree and explicit `-Version`
to reproduce the same bytes. Set `SOURCE_DATE_EPOCH` when a fixed build time is
required. Keep build artifacts outside the source tree.

Example from Windows PowerShell:

```powershell
$version = "advisor24-staging-<reviewed-id>"
.\scripts\build_release.ps1 -ProjectRoot $PWD -OutputPath "..\$version.zip" -Version $version
```

Verify the archive before transfer or extraction:

```powershell
python -c "from pathlib import Path; from deploy.release import validate_archive; print(validate_archive(Path('..\advisor24-staging-<reviewed-id>.zip'), Path('..\advisor24-staging-<reviewed-id>.zip.sha256')))"
```

The package builder is not a deployment command. Never run the production
release manager against production configuration as part of staging work.

## Staging configuration and secrets

1. Provision a separate staging host/account, staging PostgreSQL database,
   staging AI Chat SQLite file, and staging-only service identities.
2. Copy `deploy/staging.env.example` to
   `/etc/advisor24-staging/app.env`; copy
   `deploy/staging-migrate.env.example` to a protected migration environment
   file, `deploy/staging-bootstrap.env.example` to a protected bootstrap
   environment file, and `deploy/staging-pg-service.conf.example` to
   `/etc/advisor24-staging/pg_service.conf`. Keep them out of Git and the
   release archive. Set app/migration environment files to
   `root:advisor24-staging`, mode `0640`; the bootstrap environment file and
   each passfile must be readable only by its operator/service identity.
3. Generate `APP_SECRET_KEY`, token/contact encryption keys, role-specific
   organization credentials, and provider credentials with the organization's
   secret manager. Do not reuse production values. Put PostgreSQL credentials
   in separate app and migration `0600` passfiles rather than command
   arguments, the service file, or `PGSERVICE` itself. The web service must not
   be able to read the migration passfile.
4. Keep every component flag at `0` until the corresponding staging-only
   integration has been independently reviewed. Blank environment values are
   intentional placeholders, not usable defaults. Do not copy production
   ReporterBot rows or tokens into staging.
5. Keep `WEB_HOST=127.0.0.1`, `WEB_PORT=8081`, and
   `FORWARDED_ALLOW_IPS=127.0.0.1,::1`. Nginx is the only public ingress.
   The internal organization MCP/API path is explicitly loopback-only.
6. Store `/etc/advisor24-staging/org-schedule.json` as root-owned, readable by
   the staging service account, and containing synthetic scheduling inputs
   only. It must not contain credentials or customer data.

## Security checklist

- [ ] Staging host, database, service account, tokens, and encryption keys are
  independent from production.
- [ ] Environment, libpq service/passfile, and schedule files are outside the
  release tree with restrictive ownership and permissions.
- [ ] The web process binds only to loopback; Nginx allows only loopback access
  to the internal organization API and applies rate limits to central chat
  and owner inbox APIs.
- [ ] `ADVISOR24_ORG_CORE_ENABLED`, autonomy, central chat, and Reporter flags
  remain disabled until a staging-only check is approved.
- [ ] Worker gate files are absent by default; no production bot identity is
  registered in the staging database.
- [ ] MCP/OAuth/Dot, Metricool, phone verification, publication, and real
  customer messaging are not configured for this release.
- [ ] Release ZIP contains no environment files, private keys, databases,
  runtime records, or backup files; SHA-256 is verified before extraction.
- [ ] PostgreSQL and SQLite backups are access-controlled, checksummed, and
  restorable before migration.

## Migration workflow

PostgreSQL and AI Chat SQLite are separate databases and must be backed up,
migrated, verified, and restored independently. The PostgreSQL bootstrap
script accepts only the password-free loopback URL for `advisor24_staging` on
port `55432`, using the separate `advisor24_staging_admin` role. It refuses to
initialize a non-empty database without its baseline marker, and it records
the initial SQLAlchemy metadata fingerprint. Repeat runs compare the current
metadata with the reflected schema and never recreate marked schema. Existing
additive migration files and their checksums remain unchanged.

1. Provision an empty `advisor24_staging` database on the isolated staging
   PostgreSQL listener. Use `advisor24_staging_admin` as the database owner
   and `advisor24_staging` as a separate login role with no superuser,
   database-creation, role-creation, replication, or membership in any other
   role.
   Install the supplied libpq service file outside the release tree, set
   `PGSERVICEFILE` to it, and create separate 0600 `app.pgpass` and
   `migration.pgpass` files. The app passfile contains only the runtime role;
   the migration passfile contains only the migration operator role and must
   match `postgres`, the staging DB, and generated rehearsal DB names on the
   loopback listener only. Set
   `PGPASSFILE` to the appropriate file for each command. Temporarily grant
   the migration operator `CREATEDB` only when running the isolated
   PostgreSQL rehearsal, then revoke it.
2. Before any DDL, quiesce staging writers and take checksummed backups using
   the staging-only admin service. Store them outside the release directory
   with restrictive permissions:

   ```sh
   export PGSERVICEFILE=/etc/advisor24-staging/pg_service.conf
   export PGPASSFILE=/etc/advisor24-staging/migration.pgpass
   pg_dump --dbname='service=advisor24-staging-admin dbname=advisor24_staging' \
     --format=custom --no-owner \
     --file="$BACKUP_DIR/postgres-$RELEASE.dump"
   sha256sum "$BACKUP_DIR/postgres-$RELEASE.dump" \
     > "$BACKUP_DIR/$RELEASE.sha256"
   if [ -f "$AI_CHAT_DB_PATH" ]; then
     sqlite3 "$AI_CHAT_DB_PATH" ".backup '$BACKUP_DIR/ai-chat-$RELEASE.sqlite3'"
     sha256sum "$BACKUP_DIR/ai-chat-$RELEASE.sqlite3" >> "$BACKUP_DIR/$RELEASE.sha256"
   fi
   ```

   SQLite's `.backup` uses the online backup API. Do not copy a live SQLite
   file directly while it has an active WAL.
3. Review the Core baseline plan without applying it. Use the bootstrap-only
   environment file with the migration passfile; do not source it into the web
   service:

   ```sh
   python scripts/bootstrap_staging_postgres.py \
     --env-file /etc/advisor24-staging/bootstrap.env --plan
   ```

   Require `status=ready`, `database_empty=true`, and the reviewed Core
   baseline counts (currently 58 tables, 582 columns, 201 indexes, 173
   constraints). Stop on any other result. Apply only after a staging
   operator approves the plan:

   ```sh
   python scripts/bootstrap_staging_postgres.py \
     --env-file /etc/advisor24-staging/bootstrap.env --apply \
     --approval staging:<change-id>
   ```

   Re-run `--plan`; require `status=initialized` and an empty
   `schema_issues` list. For a marked database, the current model/schema
   comparison catches missing tables, columns, indexes, constraints, or
   foreign keys and blocks rather than repairing drift. Future schema changes
   must continue through additive migrations, not another baseline create.
4. Review and apply the existing PostgreSQL additive migrations, with the
   `advisor24-staging-admin` service and migration passfile:

   ```sh
   PGSERVICEFILE=/etc/advisor24-staging/pg_service.conf \
   PGPASSFILE=/etc/advisor24-staging/migration.pgpass \
     python deploy/migrate.py \
       --env-file /etc/advisor24-staging/migrate.env \
       --database advisor24_staging --plan
   ```

   Require the expected pending files, no changed checksums, and the correct
   staging database. Then apply with an explicit staging approval:

   ```sh
   PGSERVICEFILE=/etc/advisor24-staging/pg_service.conf \
   PGPASSFILE=/etc/advisor24-staging/migration.pgpass \
     python deploy/migrate.py \
       --env-file /etc/advisor24-staging/migrate.env \
       --database advisor24_staging --apply \
       --approval staging:<change-id>
   ```

   `20261204_0001_org_core.sql` adds the organization tables/indexes and
   references the Core `owners` table. It does not bind an organization owner.
   `20261204_0002_divar_collector_indexes.sql` adds the standalone indexes
   required by the Divar ORM without changing prior migration checksums.
   Then run `scripts/migrate_org_core.py` with the bootstrap/migration URL and
   migration passfile; it verifies the ORM schema and seeds an **unbound**
   `melketabriz` identity:

   ```sh
   set -a
   . /etc/advisor24-staging/bootstrap.env
   set +a
   python scripts/migrate_org_core.py
   ```

   Never pass `--bind-owner` during initial staging setup. The PostgreSQL
   migration runner remains unchanged and idempotent.
   Then grant the runtime role access to application tables and sequences
   without granting it DDL or access to migration-control tables. Re-run the
   reviewed grant operation after each additive migration:

   ```sh
   set -a
   . /etc/advisor24-staging/bootstrap.env
   set +a
   python scripts/grant_staging_app_access.py --plan
   python scripts/grant_staging_app_access.py --apply \
     --approval staging:<change-id>
   ```
5. Confirm `AI_CHAT_DB_PATH` points to an existing staging file. Initialize
   only that file with `ChatStore`, then apply the central migrations:

   ```sh
   python -c "import os; from ai_chat.core.ai_chat_store import ChatStore; ChatStore(os.environ['AI_CHAT_DB_PATH'])"
   python -m ai_chat.core.ai_chat_schema "$AI_CHAT_DB_PATH" --central
   ```

   `--central` advances the dedicated AI Chat schema through migration 006;
   the default target is 003 and is not sufficient for central visit delivery.
   For an existing DB, first inspect a quiesced backup with
   `python -m ai_chat.core.ai_chat_schema <backup-path> --inspect`.
6. Run `python -m scripts.test_staging_postgres_bootstrap` and
   `python -m scripts.staging_smoke` before deploying the application. These
   verify baseline idempotency/schema guards, validate registered migrations
   without connecting to PostgreSQL, and apply ORM plus all six AI Chat SQLite
   migrations only to temporary synthetic databases. After provisioning the
   isolated staging PostgreSQL listener and its local-only service/passfiles,
   run the complete synthetic-database rehearsal:

   The runtime-grant checker remains pinned to `advisor24_staging` for its
   operator CLI. Its rehearsal-only path accepts only generated source/restore
   database names matching
   `advisor24_staging_rehearsal_{source,restore}_<12 lowercase hex characters>`.

   ```sh
   PGSERVICEFILE=/etc/advisor24-staging/pg_service.conf \
   PGPASSFILE=/etc/advisor24-staging/migration.pgpass \
     python scripts/staging_postgres_rehearsal.py --run
   ```

   This creates uniquely named rehearsal databases, applies the baseline and
   additive migrations twice, checks organization/CEO, Reporter, Divar and
   analytics metadata, migrates a temporary AI Chat SQLite database, verifies
   PostgreSQL and SQLite backup/restore, and drops only the databases created
   by that run. It refuses non-loopback or non-allowlisted service settings.
   Do not run until the host is confirmed isolated and `pg_dump`/`pg_restore`
   are installed.

There are no destructive/down migrations. Never edit an applied migration;
create a new versioned migration instead.

## Web and worker services

Install the templates only on the staging host, after substituting reviewed
paths and confirming `User`, `Group`, state directories, and environment files.
The web service binds to loopback through the staging environment. CEO
autonomy, central visit delivery, and the Reporter update poller have separate
systemd units, restart limits, restricted filesystem settings, and explicit
`ConditionPathExists` gates. `flock` prevents concurrent CEO/Reporter
instances; the CEO schedule additionally uses database leases/fences, while
central visit delivery uses the SQLite outbox lease and Reporter idempotency
key.

Keep `/etc/advisor24-staging/ENABLE_ORG_AUTONOMY`,
`ENABLE_CENTRAL_VISIT_WORKER`, and `ENABLE_REPORTER_WORKER` absent until the
staging-only configuration and synthetic checks pass. The Reporter update
poller can acknowledge commands; only run it against a synthetic staging
ReporterBot and test account. The visit worker requires the staging source bot
and central Reporter flags to be explicitly configured. Do not activate these
units during this preparation task.

The web/API ingress example applies per-IP rate limits to central chat and
organization endpoints, denies non-loopback access to
`/api/internal/org/v1/`, and returns HTTP 429 on limit. Preserve application
authentication, CSRF, and role authorization; Nginx restrictions are an
additional layer, not a replacement.

## Staging deployment and acceptance

1. Verify the release SHA-256 and manifest, then extract to a new, versioned
   directory. Never extract over an existing release. Create the application
   virtual environment from the reviewed requirements and use the staging
   dependency mirror; do not install unreviewed packages or call paid APIs.
2. Point a staging-only `current` symlink at the new release only after both
   database plans/backups and the migration steps above pass.
3. Install/reload the web unit and start only the web service. Check the
   staging `/health` endpoint and confirm requests do not reach production.
4. Run synthetic organization, central customer, and visit-outbox tests. Verify
   advisor-specific bots and CRM routes with their existing regression tests.
5. Only after separately authorized staging integration review, create the
   worker gate files and start the individual CEO, visit, and Reporter units.
   Confirm one schedule slot creates one mission, concurrent workers claim no
   duplicate slot, and each synthetic visit has one idempotency key and one
   accepted Reporter delivery.
6. Do not configure public MCP, OAuth, Secure MCP Tunnel, Dot, real messaging,
   production services, or listing publication as part of this staging release.

## Backup, restore, rollback

**Before every migration:** record the release ID, migration plan, SQLite schema
version, backup path, checksum, and operator approval in the staging change
record. Keep backups encrypted and access-controlled.

**Application rollback:** stop the four staging units, retain the failed
version for diagnosis, atomically repoint `current` to the previous verified
release, then start only the web unit and verify `/health`. Do not overwrite
either version directory.

**PostgreSQL rollback:** the organization migration is additive and has no
automatic down migration. Prefer rolling back application code while leaving
the additive schema in place. If data/schema restoration is necessary, stop
all staging writers and restore the matching backup to a **new staging-only
database**, not over the current one. Use the staging operator's libpq service
and a separate restore service entry, for example:

```sh
createdb --maintenance-db='service=advisor24-staging' \
  --owner=advisor24_staging advisor24_staging_restore_<release-id>
pg_restore --exit-on-error --no-owner --no-privileges --single-transaction \
  --dbname='service=advisor24-staging-restore' \
  "$BACKUP_DIR/postgres-<release-id>.dump"
```

Verify database identity, owner, and migration ledger; then point only the
staging environment at the restored database. Never restore a staging backup
over production.

**AI Chat SQLite rollback:** stop the web and central visit worker, preserve
the current database and its WAL for diagnosis, restore the pre-migration
SQLite backup to a fresh file, then verify the migration version and foreign
keys before switching the staging path:

```sh
sqlite3 /var/lib/advisor24-staging/ai_chat.restore.sqlite3 \
  ".restore '$BACKUP_DIR/ai-chat-<release-id>.sqlite3'"
sqlite3 /var/lib/advisor24-staging/ai_chat.restore.sqlite3 \
  "PRAGMA foreign_key_check; SELECT max(version) FROM chat_schema_versions;"
```

Preserve the old database and sidecars, atomically switch to the verified
restore file, then restart only the web unit. Do not restore an old SQLite
snapshot after new visits have been accepted without recording/reconciling
those synthetic requests.

**Worker rollback:** stop the affected unit and remove its gate file. Existing
CEO cycle leases/outbox rows remain persisted; do not delete them. The next
worker run recovers expired leases. Reporter delivery uses a stable
idempotency key; inspect its persisted delivery result before manual retry.

No staging service or migration has been activated by preparing this release.
Production deployment still requires separate explicit approval.

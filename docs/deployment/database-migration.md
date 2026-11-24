# PostgreSQL migration and preservation
No existing database was written during preparation. [core/db.py](../../core/db.py)
uses SQLAlchemy metadata, not Alembic; no authoritative migration revision ledger
exists. All services use the same environment DATABASE_URL and original Fernet
key. ADVISOR24_AUTO_SCHEMA=0 prevents startup schema/data initialization.

Use an operator-reviewed PostgreSQL release, direct/session connections for
advisory locks, separate DB roles/databases for staging/production, and a
read-only preflight role if appropriate. Transaction-pooling proxies are unsafe
for lifetime advisory locks. Ubuntu's PostgreSQL version and extensions remain
unverified. Use protected libpq service/password files so DB passwords never
appear in process arguments, history or shared logs.

Ubuntu backup during the maintenance window (PGSERVICE advisor24-production is
an operator-provisioned ~/.pg_service.conf entry; credentials in ~/.pgpass 0600):
~~~bash
umask 077
backup_dir=/var/backups/advisor24/reviewed-cutover
sudo install -d -m 0700 -o "$(id -un)" "$backup_dir"
PGSERVICE=advisor24-production pg_dump -Fc --no-owner -f "$backup_dir/postgresql.dump"
PGSERVICE=advisor24-production pg_dump --schema-only --no-owner -f "$backup_dir/schema.sql"
tar -czf "$backup_dir/shared.tgz" -C /opt/advisor24/production shared
pg_restore --list "$backup_dir/postgresql.dump" > "$backup_dir/restore-list.txt"
~~~
Also retain protected copies of environment/key files, original source DB backup,
current commit/release, Python package manifest and reviewed bot/job count
inventory. Never publish dumps or env files.

Windows PostgreSQL backup (same private libpq service setup):
~~~powershell
$env:PGSERVICE = 'advisor24-production'
pg_dump.exe -Fc --no-owner -f C:\PrivateBackup\advisor24-before.dump
pg_restore.exe --list C:\PrivateBackup\advisor24-before.dump | Set-Content C:\PrivateBackup\advisor24-restore-list.txt
~~~
If the source is SQLite, stop every writer first and create a consistent backup
using SQLite .backup (including its journal state), e.g.:
~~~powershell
sqlite3.exe .\platform.local.db ".backup 'C:/PrivateBackup/advisor24-source.sqlite'"
~~~
SQLite-to-PostgreSQL row conversion is NOT implemented or verified. Block cutover
until a reviewed importer preserves PK/FK IDs, timestamps/booleans, token
ciphertext, owners/admins, identity mappings, links/cache references, jobs and
delivery ledger, permissions/subscriptions. Import into an isolated candidate
database; compare counts and checksums without outputting personal rows.
Never overwrite a live database with SQLite or run migrate_legacy.py --preview:
that legacy preview calls init_db and can write.

Fresh empty candidate PostgreSQL:
~~~bash
cd /opt/advisor24/staging/current
set -a; source /etc/advisor24/staging.env; set +a
python_bin=/opt/advisor24/staging/.venv/bin/python
"$python_bin" scripts/migrate_deployment_schema.py
# Review missing tables, backup/permissions, then explicitly approve:
"$python_bin" scripts/migrate_deployment_schema.py --apply
"$python_bin" scripts/migrate_platform_admin.py
~~~
The schema script creates empty tables only, with no data copy or enrollment.
Its default plan can exit 0 even when tables are missing: inspect the JSON plan
and preflight, not exit status alone.

Existing candidate/production schema:
~~~bash
cd /opt/advisor24/production/current
set -a; source /etc/advisor24/production.env; set +a
python_bin=/opt/advisor24/production/.venv/bin/python
"$python_bin" scripts/migrate_deployment_schema.py
"$python_bin" scripts/migrate_platform_admin.py
~~~
If existing columns are missing, --apply BLOCKS: inspect each required change,
rehearse PostgreSQL DDL on a restored isolated DB, then run only reviewed feature
migrations. For album fields:
~~~bash
"$python_bin" scripts/migrate_publishing_albums.py
# After missing-column review and backup approval:
"$python_bin" scripts/migrate_deployment_schema.py --apply
"$python_bin" scripts/migrate_platform_admin.py --apply
~~~
These are WRITE commands, not executed in preparation. Other existing migration
scripts may call init_db or SQLite-oriented tenant normalization; do not run all
scripts in a loop. Missing legacy column migrations remain a blocker until
explicitly reviewed. Do not use core.tenant_dimensions normalization against
production as a schema shortcut.

Windows equivalent on an explicitly selected disposable/candidate URL:
~~~powershell
$env:DATABASE_URL = [System.Net.NetworkCredential]::new('', (Read-Host 'Candidate DB URL' -AsSecureString)).Password
$env:ADVISOR24_AUTO_SCHEMA = '0'
.\.venv\Scripts\python.exe scripts\migrate_deployment_schema.py
.\.venv\Scripts\python.exe scripts\migrate_platform_admin.py
# Only after plan approval:
.\.venv\Scripts\python.exe scripts\migrate_deployment_schema.py --apply
~~~
Rehearse restore, inspect constraints/indexes/types in addition to preflight's
table/column comparison, compare operational inventory before/after, and record
duration. Docker daemon was unavailable in this preparation environment, so
PostgreSQL rehearsal and production connectivity are unverified.
See [rollback](rollback.md) before approving production DDL.

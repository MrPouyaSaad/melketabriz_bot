# Preparation report — 2026-11-23
Status: REPOSITORY PREPARATION ONLY; PRODUCTION UNVERIFIED.

[deployment_preflight.py](../../scripts/deployment_preflight.py) loads only the
explicit env file (without variable interpolation or ambient .env fallback),
never imports application startup and never calls init_db. It uses PostgreSQL
read-only transactions with 5s connect/statement timeouts and closes/rolls back.
No SQLite fallback is opened. It inspects source-declared application tables and
columns, decrypts bot credentials only in memory, checks unique verified mappings,
approved staging tenants, platform registry proof chain, dirs, HTTPS origins,
trusted hosts, proxy boundary, secure-session assumptions and explicit policies.
Both environment databases are read to compare disjoint SHA256 token fingerprints;
neither tokens nor fingerprints/DB URLs/exceptions are printed. HTTP checks use
only unauthenticated GET with TLS verification and no redirects.

Isolated test command, already executed:
~~~powershell
Set-Location C:\Users\pouya\Desktop\melketabriz_bot\melketabriz_bot
.\.venv\Scripts\python.exe -B scripts\deployment_preflight.py --self-test
~~~
Final nine mocked tests passed: HTTPS URL restrictions, no ambient/fallback
DB loading, exception redaction, read-only transaction ordering/rollback,
unsafe staging defaults, missing evidence, source-only schema extraction,
peer credential hashing/read-only transaction, and registry validation including
ownerless sales bots, staging tenant compatibility and duplicate-token rejection.
Main also reported DEPLOYMENT_CORE PASS for PostgreSQL DDL compilation, scoped
job claims/recovery, empty dispatch, startup without DDL and log sanitization.
Main reported platform registry 19/19, V5 navigation 4/4, V6/multitenant Mini App
and publishing smoke passes using isolated/mocked fixtures. These are not live
Bale or PostgreSQL results. Docker CLI exists but its Linux daemon pipe was
unavailable; no PostgreSQL migration rehearsal was performed.

Future Ubuntu full preflight (reads BOTH explicitly selected DBs):
~~~bash
sudo /opt/advisor24/staging/.venv/bin/python -B /opt/advisor24/staging/current/scripts/deployment_preflight.py --root /opt/advisor24/staging/current --env-file /etc/advisor24/staging.env --peer-root /opt/advisor24/production/current --peer-env-file /etc/advisor24/production.env --evidence /etc/advisor24/staging-evidence.json --http
~~~
Windows equivalent using protected candidate configurations and actual roots:
~~~powershell
.\.venv\Scripts\python.exe -B scripts\deployment_preflight.py --root $StagingRoot --env-file $StagingEnv --peer-root $ProductionRoot --peer-env-file $ProductionEnv --evidence $EvidenceFile --http
~~~
The combined peer audit must run as a trusted operator with approved access to
both databases and both Fernet keys. Do not grant a staging service access to
production secrets merely to run this check. Directory access under that operator
does not prove service-account permissions; separately verify ownership and access
using each actual service account before approving cutover.
Set these variables to operator-reviewed absolute paths. Missing/invalid configs,
unreachable peer DB, missing schema/enrollment, overlapping tokens, unavailable
dirs or HTTPS produce explicit BLOCK entries and exit 1. Never run against an
existing DB without authorization to read its encrypted token registry.
The script never prints secrets; store reports privately anyway.

Copy [evidence template](../../deploy/cutover-evidence.example.json) privately.
The old boolean-only format is invalid and is never upgraded automatically.
The versioned format records the release under review, the observed release,
the manifest digest, and separate timestamps for read-only checks and human
attestations. During a deployment the controller runs
`--refresh-automated-evidence` against the selected environment and atomically
updates only the `automated` section; it performs no migration, restart,
network write, or Bale operation. The five final claims remain human
attestations: local HTTP/CSP checks do not prove a real Bale WebView, a local
worker snapshot does not prove other hosts have no poller, and a read-only
database query does not prove a backup/restore rehearsal. Each attestation must
target the exact reviewed release, carry a non-secret approval reference, and
is rejected after 24 hours. A stale or missing attestation is never renewed by
the automated refresh.

Remaining deployment blockers:
- No production DB/topology inventory, backups, restore rehearsal or schema check.
- No verified PostgreSQL compatibility/migration rehearsal. Existing missing
  columns require reviewed feature migrations; SQLite data conversion is absent.
- No approved secrets/env files, test-only staging registry or peer token audit.
- No Ubuntu service installation, actual file permissions or Nginx validation.
- No DNS/certificate/HTTPS route/static asset validation.
- No active operator-approved Bale Super Admin enrollment on target DB.
- No verified Windows/other-host shutdown and exclusive cutover ownership.
- No Mini App success demonstrated inside a real Bale client.

Approval-dependent next steps: inventory and back up, rehearse migrations/restore
on isolated PG, approve staging credentials and setup, validate HTTPS and Bale,
approve enrollment, then separately approve production cutover.
No deployment, DNS changes, production migrations, customer DB writes or real
Bale messages were executed by this deployment preparation work.

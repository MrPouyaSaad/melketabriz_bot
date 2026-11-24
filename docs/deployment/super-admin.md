# Platform Bale Super Admin
No identity was enrolled during preparation. Panel Owner.role=superadmin remains
the panel authority; Bale uses the separate explicit registry in
[core/platform_admin.py](../../core/platform_admin.py).

platform_administrators requires status=active, revoked_at NULL, verified_at
and approved_at nonnull. Its enrollment_hash references
platform_admin_enrollments.token_hash, with matching bale_user_id, proved_at and
approved_at nonnull, cancelled_at NULL. Username/phone/display name do not grant
authority. Live registry checks apply to tenant selection and management.

Operator-approved future commands only. First select the database privately.
Ubuntu:
~~~bash
cd /opt/advisor24/staging/current
set -a
source /etc/advisor24/staging.env
set +a
/opt/advisor24/staging/.venv/bin/python scripts/migrate_platform_admin.py
/opt/advisor24/staging/.venv/bin/python scripts/platform_admin.py --help
~~~
Windows, without echoing the DB credential:
~~~powershell
Set-Location C:\Users\pouya\Desktop\melketabriz_bot\melketabriz_bot
$env:DATABASE_URL = [System.Net.NetworkCredential]::new('', (Read-Host 'Selected PostgreSQL URL' -AsSecureString)).Password
.\.venv\Scripts\python.exe scripts\platform_admin.py --help
.\.venv\Scripts\python.exe scripts\migrate_platform_admin.py
~~~
Default migration is a read-only check (exit 1 if pending). After backup and
approval, --apply creates only two empty tables; prerequisites are tenants,
management_challenges, admin_audits. It never bootstraps an administrator.

Ubuntu enrollment (replace reviewed variables, no command was executed):
~~~bash
python_bin=/opt/advisor24/staging/.venv/bin/python
"$python_bin" scripts/migrate_platform_admin.py --apply
read -r -p 'Approved source bot ID: ' source_bot
read -r -p 'Verified numeric Bale user ID: ' bale_user
read -r -p 'Operator name: ' operator
"$python_bin" scripts/platform_admin.py issue --source-bot "$source_bot" --bale-user-id "$bale_user" --operator "$operator" --reason 'Approved initial platform enrollment'
"$python_bin" scripts/platform_admin.py list
read -r -p 'Private proof receipt hash: ' receipt
"$python_bin" scripts/platform_admin.py approve --receipt "$receipt" --operator "$operator" --reason 'Verified private Bale proof'
~~~
Between issue and list/approve, the intended user must privately send the
printed /platform_enroll TOKEN to the source bot, received through authenticated
Bale polling. Approve within the original 10 minute TTL. Knowing a numeric ID or
token alone is insufficient. Issue/proof does not elevate anyone. Keep token
output private and outside shared logs. Revocation also cancels pending proofs.

Equivalent Windows enrollment commands after explicit operator approval:
~~~powershell
.\.venv\Scripts\python.exe scripts\platform_admin.py issue --source-bot $SourceBot --bale-user-id $BaleUser --operator $Operator --reason 'Approved enrollment'
.\.venv\Scripts\python.exe scripts\platform_admin.py list
.\.venv\Scripts\python.exe scripts\platform_admin.py approve --receipt $Receipt --operator $Operator --reason 'Verified private Bale proof'
~~~
Optional later revocation, only when separately requested by the operator:
~~~bash
"$python_bin" scripts/platform_admin.py revoke --bale-user-id "$bale_user" --operator "$operator" --reason 'Operator revocation'
~~~
~~~powershell
.\.venv\Scripts\python.exe scripts\platform_admin.py revoke --bale-user-id $BaleUser --operator $Operator --reason 'Operator revocation'
~~~
Set these variables to reviewed identifiers; do not substitute a username for
a numeric Bale ID. See [migration](database-migration.md) before any --apply.

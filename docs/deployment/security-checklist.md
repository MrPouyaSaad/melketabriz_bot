# Deployment security review
No production security verification was performed. Resolve every blocker in
[preflight-report](preflight-report.md) before deployment approval.

- Use ADVISOR24_AUTO_SCHEMA=0 and reviewed explicit migrations/backups.
- Retain original production Fernet key; use distinct staging DB/key/tokens.
  App secret must be random and at least 32 characters. Never commit env files.
- Bind web to 127.0.0.1; firewall 8080/8081 from public access. Trust only local
  Nginx forwarding IPs. PANEL_TRUSTED_HOSTS must list exact public origins.
- Confirm TLS certificate chain, hostnames and expiration; HTTP redirects to
  HTTPS. DNS was not changed or verified in preparation.
- Keep app CSP/X-Frame-Options. Mini App script requires https://tapi.bale.ai;
  application frame-ancestors policy currently names https://*.bale.ai.
  Verify the actual Bale web origin (including any root domain) in a real client
  before claiming compatibility. Nginx must not add global DENY or a conflicting
  CSP. No app WebSocket endpoint requires proxy Upgrade handling.
- Secure/HttpOnly session cookies, CSRF and live RBAC are app-owned.
  ADVISOR24_LOCAL_MINIAPP_MOCKS=0 on public deployment. Verify expired/replayed
  challenges, tenant swaps, forged callbacks and registry revocation in tests.
- Keep runtime_data, receipts, catalogs and private media outside public static
  exposure. No Nginx alias to shared/private folders.
- One worker owns scheduling; no overlapping Windows/Ubuntu pollers. Advisory
  locks require same PG database/session semantics. Separate environment DBs
  require disjoint tokens verified with both keys in memory.
- Operator approves enrollment only after authenticated private Bale proof.
  Never log enrollment tokens, raw initData, cookies or full launch URLs.
- Apply OS/package updates under maintenance review; app user is unprivileged.
  Journal access and env/backup permissions are restricted.

Windows source/mock validation:
~~~powershell
.\.venv\Scripts\python.exe -B scripts\deployment_preflight.py --self-test
.\.venv\Scripts\python.exe -B scripts\smoke_platform_admin.py
~~~
Ubuntu configuration checks:
~~~bash
sudo nginx -t
sudo systemd-analyze verify /etc/systemd/system/advisor24-web@.service /etc/systemd/system/advisor24-worker@.service
sudo stat -c '%a %U %G %n' /etc/advisor24/staging.env /etc/advisor24/production.env
~~~
These checks do not prove production readiness. See [Super Admin](super-admin.md)
for the explicit operator steps; no identity is auto-enrolled.

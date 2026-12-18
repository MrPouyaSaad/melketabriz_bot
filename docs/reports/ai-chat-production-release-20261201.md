# Advisor24 AI Chat — verified production release

**DEPLOY SUCCESS**. Verified public URL: <https://advisor24.ir/ai-chat>.

- Release: `advisor24-20261201-121928-4a00ef2c0f8d`.
- Job: `advisor24-20261201-121928-4a00ef2c0f8d-d96a3c19ddd8`.
- Completed: `2026-12-01T08:53:12.265614+00:00` (12:23:12 Tehran).
- Official controller: `state=success`, `exit_code=0`, `health_verified=true`, systemd `active/exited`.
- Previous release: `advisor24-20261129-144236-divarctx`.
- Backup: `/var/backups/advisor24/20261201-085256`.
- Archive SHA256: `d96a3c19ddd8a85efbc2411b56e5f3a711955028d9a260e80d2a4c1ee148a490`.
- Archive size: 55,996 bytes.

## Recovery before deployment

Production policy had `ENABLE_LINK_REFRESH=1`. The installed refresh service/timer definitions matched the previous backup byte-for-byte. The inactive timer was started without changing either definition. Its scheduled service subsequently finished successfully with exit code 0. Existing web, worker and reporter services remained active.

`FREE_AI_API_KEY` was absent from the protected production environment. The existing project key was validated against Chabokan from the production host (three genuine SSE text chunks) and provisioned through encrypted SSH stdin. No secret appeared in command arguments, output or release files. The original environment was saved privately at `/etc/advisor24/production.env.before-ai-chat-20261201-084528`.

The initial provisioning helper wrote escaped newline separators incorrectly. This was detected before any application service restart. The protected environment was rebuilt from that exact backup with real newline separators and only the AI key line added; all other lines were compared and preserved. Existing running services were unaffected, and official preflight passed after correction. The corrected helper is local scratch tooling, not part of the release.

## Permanent deployment fixes

- [Controller](../../deploy/release.py): propagate feature scope to service selection; discover only the web template for AI Chat; validate required files and reject unrelated archive paths; reuse the installed web unit without replacing its settings; stop/start only web for this feature.
- [Builder](../../scripts/build_release.ps1): explicit dependency/template allowlist; correct `WEB_UNIT` to web template mapping; missing runtime dependencies fail the build.
- [Publisher](../../scripts/publish.ps1): mandatory focused feature tests, no SkipTests; local archive validation; backup the installed controller before atomic replacement.
- Full-release startup starts the configured timer before final runtime health verification. Rollback records/restores the prior affected runtime states before checking health; feature rollback remains web-only.
- Original deployment and rollback failures are reported together, with bounded secret redaction and enough output length to retain both.
- Feature releases overlay the actual active production source, register only the chat router, and append an additive dependency file. Existing installed package versions are pinned into a generated production lock file before creating the new environment; `pip check` must pass.
- Chat credentials and a persistent chat database path are checked before stopping services. Existing chat databases, if present, receive a consistent SQLite backup; unrelated runtime storage is not archived while its writers keep running.

There is no `deploy/systemd/` directory in this repository. Templates live directly under the deployment directory. The web template is included as a required dependency, while the actual installed web unit is preserved. Worker, reporter and scheduler templates are excluded from the feature archive.

## Exact archive contents

```text
release-manifest.json
requirements-ai-chat.txt
apps/web/ai_chat_app.py
apps/web/ai_chat_routes.py
apps/web/static/css/ai-chat.css
apps/web/static/js/ai-chat.js
apps/web/templates/ai_chat.html
core/ai_chat_provider.py
core/ai_chat_store.py
core/ai_provider.py
deploy/advisor24-web@.service
deploy/release.py
scripts/deployment_preflight.py
```

The package passed the controller's exact feature allowlist and checksum verification. Its controller bytes matched the tested local controller. An exact scan for the configured API secret found no occurrence in the archive.

The prepared release preserves the prior production source. A post-deploy hash comparison found no deleted or unrelated changed files. Existing-file changes were confined to router registration in the web main, additive requirements, manifest, and deployment infrastructure. Chat files, shared provider dependency and generated dependency lock were added. No bot, CRM, crawler, content creator, Telegram publisher or other business module code changed.

## Tests and official gates

The final official publication invocation used:

```powershell
.\scripts\publish.ps1 -Scope FEATURE_RELEASE -FeatureModule ai_chat -Follow -PollSeconds 10
```

No SkipTests option was used. Official feature evidence-plan passed before publication; candidate preflight passed before web stop and again after startup. No human assertions were fabricated or renewed. Existing feature-scope policy excludes unrelated human attestations; general configuration, HTTPS, database and security gates remained active.

| Final automated suite | Passed | Failed | Skipped |
| --- | ---: | ---: | ---: |
| Feature release regressions | 15 | 0 | 0 |
| Full/feature release flow compatibility | 28 | 0 | 0 |
| Preflight self-tests | 14 | 0 | 0 |
| AI Chat backend/protocol | 23 | 0 | 0 |
| Chromium UI | 15 | 0 | 0 |
| **Total unittest cases** | **95** | **0** | **0** |

The release pipeline smoke script and release security/control smoke script also passed; they are separate smoke suites rather than counted unittest cases. New feature regression tests cover package validation, the actual PowerShell builder, template discovery, installed unit preservation, scope isolation, timer/health ordering, rollback runtime state, original error preservation, persistent storage and missing-key rejection, and mandatory HTTPS feature checks.

## Actual production verification

| Check | Result |
| --- | --- |
| HTTPS `/health` | 200, `ok=true` |
| HTTPS `/ai-chat` | 200 |
| Chat JavaScript and CSS | Both 200 |
| Existing `/miniapp/links` | 200 |
| Anonymous cookie | HttpOnly, Secure, SameSite=Strict, scoped to `/ai-chat` |
| Real Persian question | Completed, five text delta events; first token 8.096 s |
| Real follow-up | Completed, two text delta events; first token 3.051 s; remembered budget |
| Real provider disconnect | First token 16.644 s; response closed, generation released, partial answer persisted as interrupted |
| Context/persistence | Two, four and six stored messages across those three turns |
| Separate anonymous client | No access to the prior client's messages |
| Cross-origin request | Rejected with HTTP 403 |
| Public browser | Real Persian response displayed; exact response retained after page reload |
| Mobile/desktop public browser | Widths 390 and 1280: no horizontal overflow; no observed JavaScript page errors |

These live checks were run by [production verification](../../scripts/verify_ai_chat_production.py) against the public HTTPS route, without mocking the provider, and through the integrated browser. Observed token latency varies and is not a performance guarantee.

The chat database resolves to `/opt/advisor24/runtime_data/ai_chat.sqlite3`, outside the release directory, with file mode `0600`. The web unit's installed SHA256 still matches the backup: `2f322b0d0dd14ffb3961376cc76fe663b5b289c575148aa61dabbe9a54837dfa`.

Only web restarted: previous PID 421373, new PID 425032. Worker PID **421375** and reporter PID **421379** remained unchanged, active/running, with zero reported restarts. The timer remained active; its oneshot service is normally inactive after a successful run (exit code 0). Job command logs show only web stop/start during this release.

## Rollback

The previous source release, protected environment backup, valid PostgreSQL dump, web unit snapshot, release-scope metadata and runtime-state snapshot are retained in the backup directory. No application database schema migration was performed. Rollback is available through the official controller:

```sh
sudo /usr/bin/python3 /opt/advisor24/production/tools/release.py rollback \
  --config /etc/advisor24/release.conf \
  --backup /var/backups/advisor24/20261201-085256
```

This command was not executed against the successful release. Its feature metadata selects web-only restoration and preserves unrelated running services/timers. It returns to the previous application source, which did not provide AI Chat; it does not destructively restore the production database or overwrite retained chat data. The pre-update controller is also retained beside the installed controller with the `.before-advisor24-20261201-121928-4a00ef2c0f8d` suffix.

## Limits

Physical iOS/Android keyboards and Safari were not tested. Mobile keyboard resizing was tested in Chromium automation. A live rollback of the successful release was deliberately not performed; rollback logic was tested in isolation and the concrete backup artifacts were verified. Public service checks and source comparisons were successful at release verification time.

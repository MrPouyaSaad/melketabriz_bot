# AI Chat conditional production release audit

## Human-attestation follow-up (2026-12-01 Tehran)

No human attestation has been renewed. No production source, configuration, service, or database was changed. The owner requires separate informed approval for every attestation and a separate final deployment approval.

The installed controller's `attest-human --help` confirms `--config`, one or more `--check`, `--release-version`, and `--approval-reference`. Inspection of the local controller implementation shows that it writes the selected PASS assertions with timestamps and a topology scope fingerprint; it does not perform the asserted tests. Therefore it must not be invoked merely to clear stale timestamps. Each invocation, if authorized, must contain only the individually approved check.

Read-only observations:

1. `single_worker_and_scheduler`: one production worker (PID 330067), one child `bot.main` (330071), one reporter (330105), and one refresh timer. Their configured roles are distinct. Worker/reporter have zero reported systemd restarts. The worker/reporter working directories are release `advisor24-20261129-135122-divarfp`; web PID 335171 and current symlink use `advisor24-20261129-144236-divarctx`. This mixed per-service baseline must be preserved/reviewed when preparing a release, not silently flattened by restarting unrelated services.
2. `no_peer_pollers`: the legacy `melketabriz-bot.service` is inactive on the inspected server. Windows has an active `worker.py` chain (30936/12880) and `bot.main` chain (22052/31268). These are interpreter parent/child chains, not evidence of four independent bots. Their actual credential/environment isolation is not established; the owner was asked to identify this run and any other hosts. Do not stop these user processes without authorization or attest absence of competing production pollers yet.
3. `separate_bot_credentials`: official read-only preflight passes registry token uniqueness and identity checks. Controller configuration declares `STAGING_EXISTS=0`; peer checks can therefore pass without comparing a staging database. The Windows execution and any external hosts still require actual isolation evidence. No credentials were displayed.
4. `postgres_migration_rehearsed`: actual server reports were inspected. The newest found report, `/var/backups/advisor24/preflight-advisor24-20261129-161436-d7a6597/report.json`, finished at 2026-11-29T13:06:20.076085+00:00 with PASS for backup, isolated DB creation/restore, migration plan/application, schema gate and isolated DB removal. It reports production services untouched and no application processes started. This is historical evidence for that release, not a fresh rehearsal of the forthcoming AI Chat candidate. No new rehearsal was run because it creates server-side backup files and a temporary database, which require reconciling the owner's no-production-changes restriction before execution.
5. `bale_csp_verified`: both `/miniapp/links` and `/miniapp/publishing` returned HTTPS 200. CSP allows the Bale SDK and `frame-ancestors https://*.bale.ai`; no X-Frame-Options header was present. A real authenticated launch from the intended bot inside Bale has not been observed in this follow-up and must be separately demonstrated/confirmed by the owner. No bot message was sent.

The existing five human assertions all have timestamp 2026-11-29T10:56:56.791036+00:00 and baseline `advisor24-20261129-102434-4aae2bb`. The repeated official evidence-plan still reports the five assertions expired, with fresh automated checks passing. None was re-recorded.

Packaging direction to investigate after attestations: build from the verified active production baseline, preserve unrelated files byte-for-byte, and apply an explicit AI Chat allowlist. A full-format archive can then be compatible with the controller while its actual code delta remains chat-only. The mixed running service versions and controller restart/unit-install behavior must be resolved before this is treated as safe or executable. No candidate archive or deployment approval request has been issued.

Audit timestamp: 2026-11-30 21:12:22 UTC (2026-12-01 00:42:22 Asia/Tehran).

**NOT DEPLOYED.** The official production evidence gate returned exit code 1 and `ready=false`. No upload, deployment job, service restart, source/configuration change, migration, or database overwrite was performed on production. Existing user changes were preserved.

## Observed production state

- Current symlink resolved to `/opt/advisor24/production/releases/advisor24-20261129-144236-divarctx`.
- `advisor24-web@production`: `active`.
- Official controller: `/opt/advisor24/production/tools/release.py`.
- Configuration: `/etc/advisor24/release.conf`.
- Official entry point: [publish.ps1](../../scripts/publish.ps1), using SSH/SCP, immutable job IDs, systemd deployment jobs, and controller validation.
- Read-only command executed: `/usr/bin/python3 /opt/advisor24/production/tools/release.py evidence-plan --config /etc/advisor24/release.conf`.
- Profile: `routine-release`.
- New release ID, deployment job ID, deployment timestamp, deployed file list and package SHA256: **not applicable; no release was built or submitted**.

## Mandatory blocker

The controller reported this exact reason for all five checks below:

> Human attestation freshness check failed: evidence is older than 24 hours.

| Check | Result |
| --- | --- |
| `single_worker_and_scheduler` | BLOCK |
| `no_peer_pollers` | BLOCK |
| `separate_bot_credentials` | BLOCK |
| `postgres_migration_rehearsed` | BLOCK |
| `bale_csp_verified` | BLOCK |

The other 33 controller checks passed. These included current-release manifest, trusted hosts, configured proxy boundary, private storage checks, read-only database connection/schema, fresh automated evidence, HTTPS health, existing Mini App routes, and existing static assets. These are evidence about the current application, **not proof that the new chat is production-ready**.

Required correction: a responsible operator must actually verify the five conditions and renew their scoped attestations through the official evidence process. Merely changing timestamps or treating deployment authorization as factual attestation would bypass the gate and was not done. No further deployment steps were attempted after the BLOCK result.

## Independent release-scope incompatibility

The local official controller's [archive validation](../../deploy/release.py) requires a full release: `web_server.py`, `worker.py`, `reporter_worker.py`, `deploy/release.py`, requirements, manifest, and the `core/`, `apps/`, and `bot/` trees. Its deployment path stops configured writers, installs units, and switches the application release. The [builder](../../scripts/build_release.ps1) traverses the workspace and is not a chat-only delta builder.

This does not satisfy the requested archive containing only AI Chat and necessary integration files. A full workspace package was deliberately not created. A reviewed official delta-release mechanism, or an explicit revised release scope allowing an unchanged production baseline plus a verified chat-only diff, is needed before packaging. Neither controller behavior nor the user's scope was weakened. Whether the installed remote controller has additional delta support was not established before the gate stopped this audit.

## Current working-tree inventory

At audit start: **14 tracked modified paths, 19 untracked paths, no deleted paths**. No Git reset, checkout, clean, or discard operation was used.

AI Chat additions (11 untracked paths from the previous implementation):

- [ai_chat_app.py](../../apps/web/ai_chat_app.py)
- [ai_chat_routes.py](../../apps/web/ai_chat_routes.py)
- [ai_chat.html](../../apps/web/templates/ai_chat.html)
- [ai-chat.css](../../apps/web/static/css/ai-chat.css)
- [ai-chat.js](../../apps/web/static/js/ai-chat.js)
- [ai_chat_provider.py](../../core/ai_chat_provider.py)
- [ai_chat_store.py](../../core/ai_chat_store.py)
- [test_ai_chat.py](../../scripts/test_ai_chat.py)
- [test_ai_chat_ui.py](../../scripts/test_ai_chat_ui.py)
- [probe_ai_chat_live.py](../../scripts/probe_ai_chat_live.py)
- [Implementation report](ai-chat-implementation.md)

AI Chat integration changes:

- [main.py](../../apps/web/main.py): router import and registration.
- [requirements.txt](../../requirements.txt): HTTPX dependency.

Pre-existing unrelated tracked modifications, excluded from release:

- [Compiled areas cache](../../bot/__pycache__/areas.cpython-313.pyc)
- [Bot management flow](../../bot/flows/management.py)
- [Telegram caption](../../melketabriz-telegram-publisher/caption.py)
- [Telegram main](../../melketabriz-telegram-publisher/main.py)
- [Telegram publisher](../../melketabriz-telegram-publisher/publisher.py)
- [Caption tests](../../melketabriz-telegram-publisher/test_caption.py)
- [Publish guard tests](../../melketabriz-telegram-publisher/test_publish_guard.py)
- [Property publish provider](../../property-publish-provider/main.py)
- [Property MCP](../../property_mcp_impl/main.py)
- [Release builder](../../scripts/build_release.ps1)
- [Management smoke tests](../../scripts/smoke_management.py)
- [Management v5 smoke tests](../../scripts/smoke_management_v5.py)

Other pre-existing untracked paths:

- Four price-caption archive/checksum files: `advisor24-price-caption-20261130.zip`, its `.sha256`, `advisor24-price-caption-20261130-r1.zip`, its `.sha256`.
- [Existing shared AI provider](../../core/ai_provider.py): reused dependency; not newly authored by this audit.
- [Content creator](../../core/content_creator.py)
- [MCP preview test](../../melketabriz-telegram-publisher/test_mcp_preview.py)
- [Content creator smoke tests](../../scripts/smoke_content_creator.py)

This audit adds only this report. Runtime test screenshots in ignored local test storage were refreshed.

## Tests actually run in this audit

| Suite | Passed | Failed | Skipped | Duration |
| --- | ---: | ---: | ---: | ---: |
| Backend/session/provider protocol | 23 | 0 | 0 | 30.838 s |
| Chromium browser | 15 | 0 | 0 | 56.746 s |
| **Total** | **38** | **0** | **0** | |

Backend coverage includes cookie flags under simulated HTTPS, session isolation, expiration, refresh persistence, rate limits surviving cookie reset, body/content validation, provider errors, partial persistence, context, retry, concurrent request rejection, SSE parsing and JSON fallback.

Browser coverage includes RTL, five viewport widths, simulated keyboard resizing, immediate user display, typing/streaming, stop before/after first token, cancellation reaching the fixture provider, partial persistence, refresh, manual scroll, copy, retry, reset, Markdown/XSS handling, errors, and separate browser contexts. No page JavaScript errors were observed by the test assertions. Providers are mocked in these suites; these are not live integration results.

## Not reverified / remaining gates

The mandatory production BLOCK stopped the release. This audit does not claim completion of the remaining gates:

- Live Chabokan messages, context and cancellation were not rerun in this audit. Earlier live SSE evidence remains in the implementation report but is not substituted for a fresh release check.
- Production `FREE_AI_API_KEY` availability and HTTPX installation were not inspected.
- AI Chat route/asset availability and streaming through production Nginx were not verified.
- The default chat database path is inside `runtime_data`; the documented release mechanism links that directory to persistent storage, but the actual resolved chat path, file permissions and release-to-release persistence were not verified here.
- Production chat cookies, logs, disconnect behavior, timeout behavior and abuse protection need production-path checks; passing isolated tests is insufficient.
- Full production app startup with the new route was not attempted.
- No package, secret scan of a final package, final SHA256, backup reference or rollback compatibility rehearsal exists for this candidate.
- Real iOS/Android keyboards and Safari were not tested.

No working public AI Chat URL is claimed.

## Rollback

No rollback is necessary because no deployment occurred. The observed current release remains the baseline: `advisor24-20261129-144236-divarctx`.

The documented official rollback command is:

```sh
sudo /opt/advisor24/production/tools/rollback-release.sh /etc/advisor24/release.conf /var/backups/advisor24/<verified-backup-directory>
```

The final argument is a required real backup reference, not a value to invent. No candidate-specific backup was created or verified, so an executable candidate rollback command cannot honestly be supplied. Before a future deployment, verify the controller-created backup and its previous-release/schema references, and preserve the official rollback gates.

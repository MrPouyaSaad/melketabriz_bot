# Advisor24 bottleneck analysis

## Scope

This report is based on the current checkout and isolated local measurements. No production service, database, Bale endpoint, customer data, or real advertisement was accessed. A statement is **confirmed** only when it is visible in code and reproduced by the local harness; otherwise it is marked **suspected** or **unknown**.

## Confirmed findings

| Finding | Evidence | Impact | Decision |
| --- | --- | --- | --- |
| Schema validation was repeated on ordinary messages | `bot/handler.py` reaches `has_bot_user`, `_save_user`, `owner_features`, analytics and link paths; those runtime paths previously called `core.db.init_db()` and each ran the complete Inspector walk under `ADVISOR24_AUTO_SCHEMA=0`. | The isolated before run measured roughly 25–84 ms and 110 Inspector SQL statements per call. After the fix, three ordinary guard calls measured median 0.01 ms and zero SQL; mandatory startup still performed 110 statements. PostgreSQL latency may differ. | Fixed with `ensure_db_ready()` in runtime request paths. Strict `init_db()` remains the startup/migration/test API, invalidates the guard and revalidates under an `RLock`; an engine/config key prevents reuse across engines or settings. |
| Story Maker had unnecessary startup work and immutable-path risk | The old import path loaded Story Maker from `bot/flows/story.py`; the module created artifact directories at import in the prior implementation. The isolated cold-import harness reproduced the import cost and directory side effects. | Cold Story Maker import fell from a measured median 1279 ms / 15.5 MiB traced peak to about 500 ms / 6.1 MiB after lazy dependencies and no import-time directory creation. The normal flow no longer imports Story Maker at bot startup. | Fixed locally. Runtime output and fonts use writable `BOT_DATA_DIR` when supplied. |

## Suspected or unproven findings

- `bot/main.py` handles each update serially and awaits the complete handler. A slow source API, media preparation, or Bale send can delay subsequent updates for that tenant. No live latency trace exists.
- `bot/api_client.py` contains synchronous `requests` calls and retry sleeps. Some callers use executors, but every call site needs tracing before any async conversion.
- `bot/images.py` has bounded executors and media validation, but DNS/TLS, decode and disk-cache latency are not measured here.
- `core/runtime.py` performs eligibility checks and schedules work frequently. Tenant/link counts and tick duration are unknown; no index should be added from source inspection alone.
- Publishing/reporter scans have declared indexes, but installed production indexes, row counts and `EXPLAIN` plans are unknown.
- Elevated CPU and 2–5 second `/start` reports cannot be attributed to one subsystem from this checkout alone. Bale network latency, source API latency, database wait time and media work must be sampled separately.

## Features intentionally not removed

Customer navigation, search, code lookup, details/photos, saved links, visits, contact/handoff, owner management V5, Mini App V6/Central, platform administration, publishing dry-run, reporter flows, runtime locks, cache refresh, classification and migrations were not disabled or rewritten. Unknown feature state remains treated as active. Smart-tools registry entries that are explicitly unavailable remain documented as inactive; their code was not deleted.

## Recommended next measurement

Capture a privacy-safe production observation window using [production-observation-commands.md](production-observation-commands.md), then add request-stage timings for Bale receive, handler, database, source API, media and Bale send. A PostgreSQL `EXPLAIN (ANALYZE, BUFFERS)` review should precede any index or query rewrite.

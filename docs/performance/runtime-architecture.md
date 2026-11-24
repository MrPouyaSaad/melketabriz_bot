# Advisor24 runtime architecture for performance analysis

This describes the current checkout's executable paths. It is static analysis; service presence is not proof of live deployment. For all uncertain deployment or traffic states, assume the path is active when assessing performance impact.

```text
HTTP clients -> web_server.py -> Uvicorn -> apps.web.main:app -> FastAPI routes -> core services / database
                                              | create runtime commands and jobs
                                              v
                                           shared database
                                              ^
worker.py -> RuntimeSupervisor --------------+----> one bot.main child per eligible running tenant
                     |                                  -> Bale long polling -> handler/callbacks
                     +----> production link refresh, report retry, scheduled publishing
reporter_worker.py -> central reporter Bale long polling -> reporter handler
analytics_worker.py (optional) -> analytics task queue -> bounded child extraction
```

## Process ownership and lifecycle

| Process | Startup and work | Ownership or gate |
| --- | --- | --- |
| Web | [web_server.py](../../web_server.py) runs Uvicorn on `apps.web.main:app`; [main.py](../../apps/web/main.py) initializes or validates the DB on startup and registers panel, admin and API routes, including routes from separate modules at its end. | HTTP session, role and CSRF checks are route-specific. The web process does not own the tenant polling loop. |
| Supervisor | [worker.py](../../worker.py) validates runtime environment/database, acquires a supervisor lifetime lock, then runs [RuntimeSupervisor](../../core/runtime.py). | [runtime_guards.py](../../core/runtime_guards.py) requires explicit environment and uses a PostgreSQL advisory or host-local SQLite lock. |
| Tenant Bale poller | [RuntimeSupervisor](../../core/runtime.py) launches `python -m bot.main` with tenant token, profile, source configuration and per-tenant runtime directory. [bot/main.py](../../bot/main.py) validates registration, obtains a token lock and long polls Bale with a 30-second update timeout. | Desired running state, execution mode, subscription, registered identity, token and environment policy control launch. Sales/advisor dispatch occurs in [handler.py](../../bot/handler.py). |
| Central reporter | [reporter_worker.py](../../reporter_worker.py) independently polls Bale and calls [reporter_handler.py](../../bot/reporter_handler.py). | Polling waits unless the reporter record is active, verified and has token/identity; it rechecks registration between update batches. |
| Analytics | [analytics_worker.py](../../analytics_worker.py) is a separate optional worker using [intelligence/worker.py](../../intelligence/worker.py). | Task claim/lease, tenant/source fingerprint guard and child-process deadline/memory controls; no startup from the normal supervisor. |

The deployment templates support the required instance units for web and supervisor ([advisor24-web@.service](../../deploy/advisor24-web@.service), [advisor24-worker@.service](../../deploy/advisor24-worker@.service)); the reporter and optional analytics units are separate ([advisor24-reporter.service](../../deploy/advisor24-reporter.service), [advisor24-analytics.service](../../deploy/advisor24-analytics.service)). The production instance names are `advisor24-web@production.service` and `advisor24-worker@production.service`; actual enabled units are unknown.

## Work queues and recurring work

- Web/runtime commands are persisted as `RuntimeCommand`; the supervisor processes queued commands and restores desired tenant pollers on restart ([runtime.py](../../core/runtime.py)). This makes web and worker separate processes sharing [db.py](../../core/db.py), not a direct web subprocess call.
- The supervisor loop defaults to 0.5 seconds. It checks ownership, queued commands and desired runtimes, cleans expired property cache every 60 seconds, and in production schedules link refresh every 1 second, report retry every 30 seconds and up to four due publishing jobs per 1-second dispatch ([runtime.py](../../core/runtime.py)). Staging/test skip these three dispatchers. Background tasks are not overlapped with another instance of the same named task.
- The analytics API queues tasks through [analytics_routes.py](../../apps/web/analytics_routes.py). [intelligence/worker.py](../../intelligence/worker.py) claims work, checks scope and source fingerprint, rate limits source access, spawns a killable child per extraction and records results. Its database connection pool is separate from [db.py](../../core/db.py).
- The reporter polling process and supervisor's report-retry scheduler are distinct paths ([reporter_worker.py](../../reporter_worker.py), [runtime.py](../../core/runtime.py)).

## Customer request path and performance-sensitive boundaries

1. [bot/main.py](../../bot/main.py) receives updates serially from Bale and awaits [handle_update](../../bot/handler.py) for each update. A slow handler can delay later updates in that tenant poller.
2. [handler.py](../../bot/handler.py) routes sales profile updates separately. Advisor management receives an early chance to handle an update; ordinary customer messages are restricted to private human chats, then message or callback handlers dispatch to flows.
3. Search and code flows use [api_client.py](../../bot/api_client.py) for the published property source. It has process and database result caches; source requests, stale/fresh behavior and HTTP retries need separate timing from Bale delivery. [search.py](../../bot/flows/search.py) loads pages and sends property batches, with bounded image prefetch.
4. [send.py](../../bot/send.py) and [images.py](../../bot/images.py) fetch/prepare media through bounded executors and semaphores, use disk image caching, then make Bale send calls. Media, source API, database cache and Bale latency are separate potential costs. The code supplies limits; it does not supply observed bottlenecks.
5. [db.py](../../core/db.py) creates the shared SQLAlchemy engine/session factory used by web, supervisor and pollers; each OS process has its own in-process pool. `session_scope` commits or rolls back and closes sessions. Startup and migration callers use strict `init_db()`; ordinary bot request paths use the process-local, engine/config-bound `ensure_db_ready()` guard. Schema validation/creation depends on `ADVISOR24_AUTO_SCHEMA`; deployed production/staging runtimes reject automatic schema creation ([runtime_guards.py](../../core/runtime_guards.py)).

## Limits of this map

This map cannot establish which tenant pollers are currently running, whether the optional analytics service is enabled, the number of users, queue depth, source response times, media sizes or database load. Those are operational measurements to gather before ranking optimizations. Preserve the UNKNOWN paths as active in any performance change until deployment and tenant state are verified.

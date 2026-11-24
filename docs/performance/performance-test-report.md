# Advisor24 performance and regression test report

## Environment and safety

Tests used the local `.venv` and disposable SQLite/temp directories. External Bale, property APIs and production PostgreSQL were not contacted. No Bale message, property advertisement, migration or service restart was performed.

## Passed checks

| Check | Result |
| --- | --- |
| Story Maker cold import/render/cleanup isolation | PASS: 2 tests; no network at import; no import directories; 1080×1920 render path passed |
| Schema readiness guard | PASS: one validation under 8 concurrent callers, zero repeated inspection, strict revalidation after dropped table |
| Normal Story flow import excludes Story Maker | PASS |
| Python compile for changed Story files and isolation harness | PASS |
| Management V5 | PASS: 4/4 |
| Mini App V6 | PASS |
| Multi-tenant Mini App/source HMAC/RBAC | PASS |
| Platform Admin | PASS: 19/19 |
| Platform Mini App central API | PASS |
| Runtime worker loop | PASS |
| Worker lock/supervision tests | PASS: 6/6 |

Commands used:

```powershell
& '.venv/Scripts/python.exe' -B scripts/test_story_maker_isolation.py
& '.venv/Scripts/python.exe' -B scripts/test_db_schema_guard.py
& '.venv/Scripts/python.exe' -B -m scripts.smoke_management_v5
& '.venv/Scripts/python.exe' -B -m scripts.smoke_miniapp_v6
& '.venv/Scripts/python.exe' -B -m scripts.smoke_miniapp_multitenant
& '.venv/Scripts/python.exe' -B scripts/smoke_platform_admin.py
& '.venv/Scripts/python.exe' -B -m scripts.smoke_platform_miniapp
& '.venv/Scripts/python.exe' -B scripts/smoke_runtime_worker.py
& '.venv/Scripts/python.exe' -B scripts/test_worker_supervision.py
```

## Test caveats

The first attempt to run some scripts by file path failed because those scripts import the `scripts` package and must be run with `-m`; this was an invocation error, not an assertion failure. Two copies of a SQLite-heavy feature smoke test were also stopped after they contended on temporary files. They were isolated test processes only. A Windows temporary SQLite finalizer warning occurred in the V5 run after all four assertions passed; it is retained as an environment cleanup warning, not reported as a product pass for production.

`smoke_bot_features.py` was not used as a performance gate after the parallel run was stopped; rerun it serially before any release. No production readiness claim follows from these local results.

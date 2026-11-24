# Performance benchmark: before and after

## Method

Measurements were run on Windows with the repository virtual environment, Python 3.13.5, isolated temporary directories, blocked socket connections and no production configuration. Values are application/process measurements, not service-level objectives. Cold-import values include interpreter and dependency startup variability.

## Story Maker cold import

The isolated harness copies `story_maker.py` to a fresh temporary directory and starts a new interpreter for each sample. It records wall time and peak `tracemalloc` allocation, verifies that no network is attempted, and checks for directory/module side effects.

| Metric | Before | After | Result |
| --- | ---: | ---: | --- |
| Median cold import wall time (3 samples) | 1279 ms | 500 ms in the recorded baseline run; 0.41–0.68 s in the repeat | Lower, but machine-dependent |
| Peak traced allocation | 15,499 KiB | 6,133 KiB | Lower in the isolated process |
| `fonts/` or `stories/` created during import | Yes | No | Fixed |
| `requests` / `PIL.Image` loaded during import | Yes | No | Fixed |
| Normal `bot.flows.story` import loads `story_maker` | Yes | No | Fixed |

The enabled-path probe still renders a 1080×1920 image and removes it through the existing cleanup path. With `BOT_DATA_DIR` set, `story_fonts/` and `stories/` are created below that writable runtime directory, not below the release checkout.

## Schema validation before and after

An isolated temporary SQLite database was created once with `ADVISOR24_AUTO_SCHEMA=0`. After mandatory startup validation, three ordinary calls were measured in each path:

| Path | Median per call | Total SQL for 3 calls |
| --- | ---: | ---: |
| Before: repeated `init_db()` | 29.53 ms | 330 |
| After: repeated `ensure_db_ready()` | 0.01 ms | 0 |

The startup validation still executed 110 Inspector SQL statements. Eight concurrent first callers also produced exactly one 110-statement validation in the race test. These are isolated SQLite measurements, not PostgreSQL or production latency claims.

The schema walk was intentionally not cached in this change. Existing disposable-database tests drop a table and call `init_db()` again to assert fail-closed startup. Any production optimization must introduce an explicit, tested invalidation/startup contract first.

## Reproduction commands

```powershell
& '.venv/Scripts/python.exe' -B scripts/test_story_maker_isolation.py
& '.venv/Scripts/python.exe' -B scripts/benchmark_runtime_performance.py
& '.venv/Scripts/python.exe' -B scripts/test_db_schema_guard.py
& '.venv/Scripts/python.exe' -B -c "import socket,sys; socket.socket.connect=lambda *a,**k: (_ for _ in ()).throw(AssertionError('network')); import bot.flows.story; print('STORY_FLOW_IMPORT:', 'story_maker' not in sys.modules)"
```

The first command is the authoritative local before/after harness for Story Maker isolation. The second is a smoke guard that normal flow import does not pull in the optional renderer or attempt network access.

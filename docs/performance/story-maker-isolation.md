# Story maker import isolation

## Scope and method

The previous `bot/flows/story.py` imported `create_story_for_property` while the bot loaded, so importing `story_maker.py` affected startup even when nobody requested a story. The module also created `fonts/` and `stories/`, imported Pillow and `requests`, and checked RAQM during import. Font and photo downloads were already deferred until `make_story()`.

Measurements used the configured Windows Python 3.13.5 virtual environment. `scripts/test_story_maker_isolation.py` copies `story_maker.py` into a fresh temporary directory, blocks socket connections before import, disables bytecode writes, and runs each probe in a new interpreter. Wall time is measured around module execution with `time.perf_counter()`; peak Python allocation comes from `tracemalloc`. These values include cold imports and interpreter variability, and do not represent whole bot startup or process RSS. No production service or live network was used.

| Cold import, three processes | Before | After |
| --- | ---: | ---: |
| Wall time (ms) | 1304, 1252, 1279 | 500, 491, 547 |
| Median wall time (ms) | 1279 | 500 |
| Peak traced allocation (KiB) | 15499 | 6133 |
| Creates `fonts/` and `stories/` | Yes | No |
| Loads `requests` and `PIL.Image` | Yes | No |

An earlier after run measured 1189, 1257, and 616 ms, showing substantial cold process timing variability on this machine. The allocation and side-effect observations were consistent in both runs.

## Change and behavior check

The Story flow now imports Story Maker only inside the story callback. Image and HTTP modules load on first use. The RAQM probe and optional Persian text packages load when shaping is needed. `fonts/` is created when font preparation runs, and `stories/` when exporting an image. When `BOT_DATA_DIR` or `ADVISOR24_STORY_STORAGE_DIR` is set, both directories are under that writable runtime root. Cleanup returns quietly if no story directory exists.

The public signatures of `make_story`, `create_story_for_property`, and `cleanup_old_stories` are unchanged. The isolated enabled-path test supplies a synthetic image, disables font URLs, blocks sockets, calls `make_story()`, verifies a 1080×1920 output, and verifies cleanup. Both isolated tests pass; editor diagnostics report no errors in the changed Python files. Real photo fetching, font downloads, and bot delivery were intentionally not exercised.

Run the focused check with:

```powershell
& '.venv/Scripts/python.exe' -B scripts/test_story_maker_isolation.py
```

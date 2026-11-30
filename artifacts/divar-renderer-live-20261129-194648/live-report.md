# Divar Renderer integration ? local live test

**Live extraction was not proven. The only navigation attempt failed with Chromium `net::ERR_TIMED_OUT`.**

## Implementation

- Optional module: divar_collector/browser_renderer.py, selected by Worker using the existing enabled/live-fetch/browser flags.
- Existing FetchResult contract, selectors, result parser, normalizer, deduplicator, repository and checkpoint are retained.
- Anonymous context; no proxy, solver, login, scrolling or manual endpoint/cursor requests. Browser is closed on success, block and error.
- Optional dependency: requirements-divar-browser.txt. HTTP path remains available when the browser flag is off.

## Offline gates

| Suite | Passed tests |
|---|---:|
| phase_a | 13 |
| phase_b | 62 |
| phase_c | 17 |
| phase_d | 19 |
| browser_renderer | 11 |
| Total | 122 |

Fixture tests verify five real captured IDs/titles/URLs, isolated SQLite storage and repeat observations without duplicate posts. Safety tests cover CAPTCHA, 401/403/429, timeout, size limits, cleanup, disabled flags and HTTP compatibility.

## Single live attempt

- Job: `347cacfbe9ad4e78a8bad88d84653405`.
- Search: https://divar.ir/s/tabriz/buy-apartment
- One invocation of the normal Worker transport; one Page.goto attempt; no retries or second navigation.
- Maximum one result page and five stored posts; details and pagination disabled.
- HTTP status/Content-Type: unavailable; no HTTP response was captured.
- Final DOM, parsed card count and unique listing IDs: not measured because navigation failed. They are not reported as an empty results page.
- Actual SQLite post/observation count: 0 / 0. Live deduplication and browser-title/URL comparison could not run.
- Worker duration: 33888.597 ms; total execution and cleanup: 34107.417 ms; persistence was not reached.
- Job status: `failed`; reason: `NETWORK_ERROR`; no checkpoint.

Exact captured error:

```text
Error: Page.goto: net::ERR_TIMED_OUT at https://divar.ir/s/tabriz/buy-apartment
Call log:
  - navigating to "https://divar.ir/s/tabriz/buy-apartment", waiting until "domcontentloaded"

```

The live run used error code browser_error. The later offline correction maps Chromium net::ERR_TIMED_OUT to browser_timeout and keeps it non-retryable. No further live test was attempted.

## Cleanup and scope

- Worker stopped; outstanding tasks 0; slot free; no bundled Chromium process remains.
- Child-process enabled/live-fetch/browser flags restored to 0.
- New independent SQLite only; no SSH, production access, deployment or migration runner. Previous working changes preserved.
- The attached response-073.json is map styling (sources/layers), not listing data.

Evidence: [report.json](./report.json), [independent SQLite](./collector-test.sqlite3).

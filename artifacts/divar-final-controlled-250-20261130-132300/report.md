# Final Controlled Divar Live Test — interrupted

**Incomplete: 9 real unique SQLite records; the 250-listing target was not reached.**

Job: `0210f2d03e0343379a9a5c76fe06a579`. Final status after offline cleanup: `cancelled / EXECUTION_INTERRUPTED`.

## What happened

The execution tool call was aborted. The Python Collector process and its execution session were subsequently absent. The live harness did not reach its final reporting/cleanup block. Its log contains the single job start and `CHECKPOINT 9`. This is an execution interruption; evidence does not identify a source error or Renderer timeout.

No additional job, retry, resume or navigation was launched. The only cleanup changes affected this new test SQLite, through the existing queue cancellation and worker-heartbeat functions.

## Verified evidence

| Metric | Value |
|---|---:|
| Actual SQLite records / unique IDs | 9 / 9 |
| Cards recorded in committed job state | 9 |
| Persisted result-page snapshots | 1 |
| Recorded result-page HTTP status | 200 |
| Observations | 9 |
| Duplicate main rows | 0 |
| Details fetched | 0 |
| SQLite quick_check | ok |
| Checkpoint IDs/count equal SQLite | True / True |
| Cached title and URL equal SQLite | True |
| IDs / URLs valid | True / True |
| Collector code unchanged | True |

Full parse count, total sightings/duplicates, request/response totals, scroll count, elapsed runtime and CPU/RAM samples did not survive process interruption and are **unknown**, not zero. No milestone of 50, 100, 150, 200 or 250 stored listings was reached. The single persisted HTTP 200 is not evidence that the whole test succeeded. Cache/SQLite agreement is not an independent final-DOM title/URL comparison.

## Renderer and pagination

Final scroll position, height, DOM IDs, new-ID count and separate pending result/telemetry requests were not flushed before interruption. Their values cannot be reconstructed honestly. The checkpoint contains committed IDs, not a final browser snapshot.

- Actual end of results: **unconfirmed**.
- Divar providing no more listings: **unknown**.
- Renderer failing to detect new DOM: **unknown**.
- Server pagination proven in this run: **no**.
- 250-listing success: **no**.
- Ready for the 1000-listing test based on this run: **no; a completed controlled 250 run is still needed**.

## Cleanup

Worker stopped; outstanding tasks `0`; slot free `True`. No Playwright browser/driver process was observed after interruption, although graceful browser close could not be verified. Local cleanup process flags are off. Checkpoint and the nine real records remain intact. No offline tests were repeated; Production, SSH, deploy and migrations were untouched.

[JSON report](./report.json) · [Independent SQLite](./collector-test.sqlite3) · [Live log](./live-run.log)

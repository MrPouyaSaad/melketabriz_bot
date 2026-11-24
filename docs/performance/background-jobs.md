# Background jobs and scheduling

This is a source-only inventory. Frequencies are configured checks or loop delays; work can take longer, be skipped, or be disabled by environment and deployment state. No process was started and no external endpoint or database was contacted.

| Owner | Nominal frequency | Work and bounds |
| --- | --- | --- |
| Runtime supervisor | 0.5-second loop by default | Processes runtime commands, restores eligible runtimes, cleans cache every 60 seconds, and in production schedules saved-link preparation every second, reporter retry every 30 seconds and publishing every second. |
| Saved-link preparation | Eligible every 1 second in production | Previous task is not overlapped; each invocation refreshes at most two links. |
| Reporter retry | Eligible every 30 seconds in production | Reads bounded failed log/recipient batches; attempts are capped. |
| Scheduled publishing | Eligible every 1 second in production | Recovers expired claims, claims bounded due jobs and processes delivery ledgers with leases/idempotency. |
| Full saved-link refresh | Systemd timer every minute; persisted schedule defaults to 03:30 Asia/Tehran | Uses a database lease and bounded page count; this is separate from the supervisor's small refresh task. |
| Advisor Bale pollers | Long poll, Bale timeout 30 seconds | One serial update handler per tenant process; retry/backoff is used on errors. |
| Reporter Bale poller | Long poll, 5-second disconnected/error wait | Serial intake, gated by active verified reporter registration. |
| Optional analytics worker | Bounded task loop | Separate connection pool, task lease/deadline and child extraction limits. Enablement is unknown. |

The supervisor uses one ownership lock and avoids overlapping a named task with its previous invocation. Publishing and link refresh use their own leases. The one-CPU deployment therefore depends on bounded task work and observed tick duration; nominal frequencies are not throughput guarantees. See [database-analysis.md](database-analysis.md) and [runtime-architecture.md](runtime-architecture.md).

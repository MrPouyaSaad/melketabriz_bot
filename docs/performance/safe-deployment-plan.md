# Safe performance-release plan

**Plan only.** No production service, database, migration, DNS, Bale message, publishing action or restart was performed for this task.

## Preconditions

1. Freeze a reviewed release commit and dependency manifest. Do not deploy the dirty shared workspace.
2. Observe the current host with [production-observation-commands.md](production-observation-commands.md), record release path, service states, restarts, resource pressure and fixed `/health` timing.
3. Verify exclusive ownership of every Bale poller, reporter and scheduler. Do not run duplicate workers.
4. Rehearse PostgreSQL backup/restore in an isolated database and review schema compatibility. Keep `ADVISOR24_AUTO_SCHEMA=0`.
5. Run the read-only deployment preflight and review every blocker. `/health` alone does not prove database or worker health.

## Candidate change

The local candidate only isolates the optional Story Maker renderer: normal bot startup no longer imports it; import creates no artifact directories or network activity; enabled rendering uses `BOT_DATA_DIR` for writable fonts/output. No customer flow, permission, publishing, worker ownership or database schema was changed.

## Gated rollout

1. On the inventoried Ubuntu host, stop only the specific old poller/scheduler owners after the cutover owner approves; verify child processes exit.
2. Install the reviewed release under `/opt/advisor24/production/releases/` and atomically switch `/opt/advisor24/production/current`. Keep env, keys and runtime storage in `/opt/advisor24/production/shared` or the existing protected locations.
3. Start `advisor24-web@production.service`, check unit state and the fixed local health probe.
4. Start `advisor24-worker@production.service` only after exclusive ownership is confirmed. Keep reporter/analytics/timers unchanged unless separately approved.
5. Observe the same bounded metrics as baseline. Do not send a customer test message or publish a property as part of this performance rollout.

## Rollback

If health fails, restarts grow, ownership is duplicated, schema is incompatible or unexpected outbound activity appears, hold the rollout and switch the symlink back to the last reviewed release. Restart only the explicitly inventoried units under operator approval. Do not restore a database merely to undo a code-only change. If a migration was ever applied, use the separately rehearsed database rollback/restore procedure; never run an old release against an incompatible schema.

The existing legacy deploy/rollback scripts are gated in this checkout and must not be bypassed. Production readiness remains unproven until the operator completes the observation, backup, schema and ownership gates.

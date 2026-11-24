"""Disposable supervisor-cycle DB audit; no network, production DB, or Bale calls."""
from __future__ import annotations

import asyncio
import json
import os
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

from sqlalchemy import event, select


async def main() -> None:
    with tempfile.TemporaryDirectory(prefix="advisor24-supervisor-db-") as folder:
        db_path = Path(folder) / "runtime.sqlite"
        os.environ.update({
            "DATABASE_URL": "sqlite:///" + db_path.as_posix(),
            "BOT_ENVIRONMENT": "test",
            "ADVISOR24_PUBLISHING_DRY_RUN": "true",
            "BOT_RUNTIME_ALLOWED_IDS": "test_a,test_b",
            "BOT_RUNTIME_DISABLED_IDS": "",
            "ADVISOR24_AUTO_SCHEMA": "1",
            "ADVISOR24_LATENCY_DIAGNOSTICS": "1",
            "ADVISOR24_LATENCY_DIAGNOSTICS_FILE": str(Path(folder) / "latency.jsonl"),
        })
        from core import db
        from core.models import RuntimeCommand, Tenant
        from core.runtime import RuntimeSupervisor

        db.init_db()
        with db.session_scope() as session:
            for bot_id in ("test_a", "test_b"):
                session.add(Tenant(
                    bot_id=bot_id,
                    display_name=bot_id,
                    environment="test",
                    execution_mode="central",
                    bot_type="advisor",
                    config_json=json.dumps({"desired_status": "running"}),
                ))

        session_events: list[dict[str, float | int]] = []
        sql_count = [0]
        original_observer = db.observe_db_session

        def capture(*args, **kwargs):
            session_events.append({
                "elapsed_ms": float(args[0]),
                "sql_count": int(kwargs["sql_count"]),
                "cpu_ms": float(kwargs["cpu_ms"]),
            })

        def count_sql(*_args):
            sql_count[0] += 1

        db.observe_db_session = capture
        event.listen(db.engine, "before_cursor_execute", count_sql)
        try:
            supervisor = RuntimeSupervisor(launcher=lambda *_: None, base_dir=Path(folder))
            supervisor.processes = {
                bot_id: SimpleNamespace(poll=lambda: None)
                for bot_id in ("test_a", "test_b")
            }

            # Reproduce only the old redundant call shape in this disposable
            # fixture. It is a measurement baseline, not production code.
            async def legacy_process_queued():
                with db.session_scope() as session:
                    commands = session.scalars(select(RuntimeCommand).where(
                        RuntimeCommand.status == "queued",
                        RuntimeCommand.bot_id.in_(supervisor.eligible_bot_ids()),
                    ).order_by(RuntimeCommand.requested_at)).all()
                await supervisor.refresh_runtime()
                return len(commands)

            repeats = 20
            for _ in range(repeats):
                await legacy_process_queued()
                await supervisor.restore_desired_runtimes()
            baseline_sessions = len(session_events)
            baseline_sql = sql_count[0]
            baseline_cpu = sum(float(item["cpu_ms"]) for item in session_events)
            session_events.clear()
            sql_count[0] = 0

            for _ in range(repeats):
                await supervisor.process_queued()
                await supervisor.restore_desired_runtimes()
            optimized_sessions = len(session_events)
            optimized_sql = sql_count[0]
            optimized_cpu = sum(float(item["cpu_ms"]) for item in session_events)
            session_events.clear()
            sql_count[0] = 0

            loop = asyncio.get_running_loop()
            loop_delays: list[float] = []
            started = time.perf_counter()
            loop.call_soon(lambda: loop_delays.append((time.perf_counter() - started) * 1000))
            await supervisor.process_queued()
            await supervisor.restore_desired_runtimes()
            await asyncio.sleep(0)
            elapsed_ms = (time.perf_counter() - started) * 1000
        finally:
            event.remove(db.engine, "before_cursor_execute", count_sql)
            db.observe_db_session = original_observer
            db.engine.dispose()

        assert len(session_events) == 4, session_events
        assert sum(int(item["sql_count"]) for item in session_events) == 5, session_events
        assert sql_count[0] == 5, sql_count
        assert loop_delays and loop_delays[0] >= 0
        assert elapsed_ms < 1000, elapsed_ms
        print(json.dumps({
            "cycle": "process_queued+restore_desired_runtimes",
            "measurement_repeats": repeats,
            "sessions_before": baseline_sessions,
            "sql_statements_before": baseline_sql,
            "cpu_ms_before": round(baseline_cpu, 3),
            "sessions_after": optimized_sessions,
            "sql_statements_after": optimized_sql,
            "cpu_ms_after": round(optimized_cpu, 3),
            "sessions_per_cycle": {"before": baseline_sessions / repeats, "after": optimized_sessions / repeats},
            "sql_per_cycle": {"before": baseline_sql / repeats, "after": optimized_sql / repeats},
            "cpu_ms_per_cycle": {"before": round(baseline_cpu / repeats, 3), "after": round(optimized_cpu / repeats, 3)},
            "transaction_ms": [round(float(item["elapsed_ms"]), 3) for item in session_events],
            "event_loop_delay_ms": round(loop_delays[0], 3),
            "cycle_elapsed_ms": round(elapsed_ms, 3),
            "expected_sessions_before": 5,
            "expected_sql_before": 5,
        }, indent=2))
        print("SUPERVISOR_DB_ACTIVITY_SMOKE: PASS (4 sessions, 5 SQL; disposable SQLite)")


if __name__ == "__main__":
    asyncio.run(main())

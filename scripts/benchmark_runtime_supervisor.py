"""Disposable benchmark for supervisor inventory re-use.

The fixture contains only stopped test tenants. It proves that a supervisor
cycle does not reopen one database session per tenant when no process can be
started. It never contacts Bale and never opens the configured database.
"""
from __future__ import annotations

import asyncio
import json
import os
import tempfile
import time
from pathlib import Path

from sqlalchemy import event


async def _measure(supervisor, db, count, repeats: int) -> list[dict]:
    values = []
    for _ in range(repeats):
        count[0] = 0
        started = time.perf_counter()
        result = await supervisor.restore_desired_runtimes()
        values.append({
            "elapsed_ms": round((time.perf_counter() - started) * 1000, 2),
            "sql_statements": count[0],
            "outcomes": len(result),
        })
    return values


async def main() -> None:
    with tempfile.TemporaryDirectory(prefix="advisor24-supervisor-perf-") as folder:
        os.environ.update({
            "DATABASE_URL": "sqlite:///" + (Path(folder) / "runtime.sqlite").as_posix(),
            "BOT_ENVIRONMENT": "test",
            "ADVISOR24_PUBLISHING_DRY_RUN": "true",
            "BOT_RUNTIME_ALLOWED_IDS": ",".join("b" + str(i) for i in range(60)),
            "BOT_RUNTIME_DISABLED_IDS": "",
            "ADVISOR24_AUTO_SCHEMA": "1",
        })
        from core import db
        from core.models import Tenant
        from core.runtime import RuntimeSupervisor

        db.init_db()
        with db.session_scope() as session:
            for index in range(60):
                session.add(Tenant(
                    bot_id="b" + str(index), display_name="benchmark",
                    environment="test", execution_mode="central", bot_type="advisor",
                    config_json=json.dumps({"desired_status": "stopped"}),
                ))
        count = [0]
        event.listen(db.engine, "before_cursor_execute", lambda *_: count.__setitem__(0, count[0] + 1))
        supervisor = RuntimeSupervisor(launcher=lambda *_: None, base_dir=Path(folder))
        values = await _measure(supervisor, db, count, 3)
        assert all(item["outcomes"] == 60 and item["sql_statements"] == 1 for item in values)
        print(json.dumps({"fixture_tenants": 60, "optimized": values}, indent=2))
        db.engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())

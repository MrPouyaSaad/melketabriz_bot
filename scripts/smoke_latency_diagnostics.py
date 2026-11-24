"""Opt-in latency probe smoke test; no network, Bale messages, or DB writes."""
from __future__ import annotations

import asyncio
import json
import os
import tempfile
from pathlib import Path

from core.latency_diagnostics import (
    flush_db_diagnostics,
    instrument_client,
    measure_dispatch,
    observe_db_session,
    stage,
    update_queue_ms,
)


class FakeClient:
    def __init__(self):
        self.calls = 0

    async def get_updates(self, **_kwargs):
        self.calls += 1
        return [1, 2]

    async def send_message(self, *_args, **_kwargs):
        return {"ok": True}


async def main() -> None:
    with tempfile.TemporaryDirectory(prefix="advisor24-latency-") as folder:
        target = Path(folder) / "latency.jsonl"
        old = {key: os.environ.get(key) for key in (
            "ADVISOR24_LATENCY_DIAGNOSTICS",
            "ADVISOR24_LATENCY_DIAGNOSTICS_FILE",
            "ADVISOR24_LATENCY_COMPONENTS",
        )}
        try:
            os.environ["ADVISOR24_LATENCY_DIAGNOSTICS"] = "1"
            os.environ["ADVISOR24_LATENCY_DIAGNOSTICS_FILE"] = str(target)
            client = instrument_client(FakeClient())
            assert len(await client.get_updates()) == 2
            assert len(await client.get_updates()) == 2
            await client.send_message("private-chat-id", "private message")
            await measure_dispatch(lambda: asyncio.sleep(0), queue_ms=12.5)
            with stage("update.owner_resolution"):
                pass
            records = [json.loads(line) for line in target.read_text(encoding="utf-8").splitlines()]
            components = {row["component"] for row in records}
            assert {"bale.get_updates", "bale.send_message", "update.dispatch"} <= components
            polls = [row for row in records if row["component"] == "bale.get_updates"]
            assert polls[0].get("gap_ms") is None
            assert isinstance(polls[1].get("gap_ms"), (int, float))
            dispatch = next(row for row in records if row["component"] == "update.dispatch")
            assert dispatch["queue_ms"] == 12.5
            assert any(row["component"] == "update.owner_resolution" for row in records)
            serialized = target.read_text(encoding="utf-8")
            assert "private message" not in serialized
            assert "private-chat-id" not in serialized
            class Message:
                date = 1_700_000_000
            class Update:
                effective_message = Message()
            assert update_queue_ms(Update(), now=1_700_000_001) == 1000.0
            observe_db_session(2.0, sql_count=2, sql_ms=0.4, cpu_ms=0.1)
            observe_db_session(3.0, sql_count=1, sql_ms=0.2, cpu_ms=0.2)
            flush_db_diagnostics()
            summary = [row for row in (
                json.loads(line) for line in target.read_text(encoding="utf-8").splitlines()
            ) if row["component"] == "db.session_summary"]
            assert len(summary) == 1
            assert summary[0]["count"] == 2
            assert summary[0]["sql_count"] == 3
            summary_count = len(summary)
            os.environ["ADVISOR24_LATENCY_COMPONENTS"] = "update.owner_resolution"
            observe_db_session(1.0, sql_count=1)
            flush_db_diagnostics()
            assert sum(
                1 for row in (json.loads(line) for line in target.read_text(encoding="utf-8").splitlines())
                if row["component"] == "db.session_summary"
            ) == summary_count
        finally:
            for key, value in old.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value
    print("LATENCY_DIAGNOSTICS_SMOKE: PASS (opt-in, redacted, bounded-path probe)")


if __name__ == "__main__":
    asyncio.run(main())

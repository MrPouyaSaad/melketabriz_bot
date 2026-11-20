"""Deterministic checks for worker restart recovery and runtime policy."""
from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
from pathlib import Path

from cryptography.fernet import Fernet

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


class FakeProcess:
    pid = 0

    def __init__(self, bot_id: str, calls: list[str]) -> None:
        self.bot_id = bot_id
        self.calls = calls

    def poll(self):
        return None

    def terminate(self):
        return None

    def kill(self):
        return None

    def wait(self, _timeout=None):
        return 0


async def main() -> None:
    with tempfile.TemporaryDirectory() as folder:
        os.environ["DATABASE_URL"] = f"sqlite:///{(Path(folder) / 'recovery.sqlite').as_posix()}"
        os.environ["TOKEN_ENCRYPTION_KEY"] = Fernet.generate_key().decode()

        from core.db import engine, init_db, session_scope
        from core.models import BaleBotIdentity, Tenant
        from core.runtime import RuntimeSupervisor
        from core.security import encrypt_token

        init_db()
        encrypted = encrypt_token("recovery-token")
        with session_scope() as db:
            central = Tenant(
                bot_id="central_recovery",
                display_name="Central recovery",
                bot_type="advisor",
                environment="test",
                execution_mode="central",
                token_ciphertext=encrypted,
                config_json=json.dumps({"connection_status": "verified", "desired_status": "running"}),
            )
            external = Tenant(
                bot_id="external_recovery",
                display_name="External recovery",
                bot_type="advisor",
                environment="production",
                execution_mode="external",
                token_ciphertext=encrypted,
                config_json=json.dumps({"connection_status": "verified", "desired_status": "running"}),
            )
            stopped = Tenant(
                bot_id="stopped_recovery",
                display_name="Stopped recovery",
                bot_type="advisor",
                environment="test",
                execution_mode="central",
                token_ciphertext=encrypted,
                config_json=json.dumps({"connection_status": "verified", "desired_status": "stopped"}),
            )
            db.add_all([central, external, stopped])
            db.flush()
            db.add(BaleBotIdentity(tenant_id=central.id, bale_bot_id="9001", username="central_recovery"))
            db.add(BaleBotIdentity(tenant_id=external.id, bale_bot_id="9002", username="external_recovery"))
            db.add(BaleBotIdentity(tenant_id=stopped.id, bale_bot_id="9003", username="stopped_recovery"))

        calls: list[str] = []

        def launcher(tenant, _token):
            calls.append(tenant.bot_id)
            return FakeProcess(tenant.bot_id, calls)

        supervisor = RuntimeSupervisor(launcher=launcher, base_dir=Path(folder))
        first = await supervisor.restore_desired_runtimes()
        second = await supervisor.restore_desired_runtimes()

        assert first["central_recovery"] == "started"
        assert first["external_recovery"] == "skipped_external"
        assert first["stopped_recovery"] == "skipped_not_requested"
        assert second["central_recovery"] == "already_owned"
        assert calls == ["central_recovery"]
        engine.dispose()

    print("RUNTIME_RECOVERY_SMOKE: PASS central_restart_recovered external_and_stopped_skipped duplicate_start_prevented")


if __name__ == "__main__":
    asyncio.run(main())

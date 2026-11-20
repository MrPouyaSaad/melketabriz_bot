from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

from cryptography.fernet import Fernet

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


async def main() -> None:
    with tempfile.TemporaryDirectory() as folder:
        os.environ["DATABASE_URL"] = f"sqlite:///{(Path(folder) / 'policy.sqlite').as_posix()}"
        os.environ["TOKEN_ENCRYPTION_KEY"] = Fernet.generate_key().decode()
        from core.db import engine, init_db, session_scope
        from core.models import BaleBotIdentity, RuntimeCommand, Tenant
        from core.runtime import RuntimeSupervisor
        from core.tenant_dimensions import _execution_mode, normalize_tenant_dimensions

        init_db()
        assert _execution_mode(SimpleNamespace(bot_id="tenant_001", execution_mode="external"), {"execution_mode": "central"}) == "central"
        assert _execution_mode(SimpleNamespace(bot_id="tenant_001", execution_mode="central"), {}) == "external"
        with session_scope() as db:
            db.add(Tenant(bot_id="tenant_001", display_name="External", execution_mode="external", bot_type="advisor", environment="production", status="active", token_ciphertext="not-used", config_json="{}"))
            db.add(Tenant(bot_id="first", display_name="First", execution_mode="central", bot_type="advisor", environment="test", token_ciphertext="not-used", config_json=json.dumps({"bale_bot_id": "same"})))
            db.add(Tenant(bot_id="second", display_name="Second", execution_mode="central", bot_type="advisor", environment="test", token_ciphertext="not-used", config_json=json.dumps({"bale_bot_id": "same"})))
        with session_scope() as db:
            first = db.query(Tenant).filter_by(bot_id="first").one()
            db.add(BaleBotIdentity(tenant_id=first.id, bale_bot_id="same", username="same_bot", display_name="Same"))
        assert normalize_tenant_dimensions()["created"] >= 1
        assert normalize_tenant_dimensions()["created"] == 0

        launched: list[str] = []
        supervisor = RuntimeSupervisor(launcher=lambda tenant, token: launched.append(tenant.bot_id))
        external_command = RuntimeCommand(command_id="external", bot_id="tenant_001", command="start", status="processing")
        await supervisor.execute(external_command)
        assert external_command.status == "error" and not launched
        duplicate_command = RuntimeCommand(command_id="duplicate", bot_id="second", command="start", status="processing")
        await supervisor.execute(duplicate_command)
        assert duplicate_command.status == "error" and not launched
        engine.dispose()
    print("RUNTIME_POLICY_SMOKE: PASS")


if __name__ == "__main__":
    asyncio.run(main())

"""Checks the execution-mode CLI's validation and non-starting behavior."""
from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

from cryptography.fernet import Fernet

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def main() -> None:
    with tempfile.TemporaryDirectory() as folder:
        os.environ["DATABASE_URL"] = f"sqlite:///{(Path(folder) / 'mode.sqlite').as_posix()}"
        os.environ["TOKEN_ENCRYPTION_KEY"] = Fernet.generate_key().decode()

        from core.db import engine, init_db, session_scope
        from core.models import BaleBotIdentity, RuntimeCommand, Tenant
        from core.security import encrypt_token
        from scripts.set_execution_mode import change_execution_mode

        init_db()
        with session_scope() as db:
            tenant = Tenant(
                bot_id="mode_smoke",
                display_name="Mode smoke",
                bot_type="advisor",
                environment="test",
                execution_mode="external",
                token_ciphertext=encrypt_token("mode-token"),
                config_json=json.dumps({"connection_status": "verified", "execution_mode": "external", "runtime_status": "external"}),
            )
            db.add(tenant)
            db.flush()
            db.add(BaleBotIdentity(tenant_id=tenant.id, bale_bot_id="9100", username="mode_smoke"))

        failed = False
        try:
            change_execution_mode("mode_smoke", "central", previous_stopped=False)
        except RuntimeError:
            failed = True
        assert failed

        result = change_execution_mode("mode_smoke", "central", previous_stopped=True)
        assert result["changed"] is True and result["polling_started"] is False
        with session_scope() as db:
            tenant = db.query(Tenant).filter(Tenant.bot_id == "mode_smoke").one()
            assert tenant.execution_mode == "central"
            assert json.loads(tenant.config_json)["desired_status"] == "stopped"
            assert db.query(RuntimeCommand).count() == 0
        engine.dispose()

    print("EXECUTION_MODE_SMOKE: PASS validation_verified_token_no_polling_command")


if __name__ == "__main__":
    main()

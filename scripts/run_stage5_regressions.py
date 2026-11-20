"""Run existing smoke checks in disposable processes/databases, never live data."""
from __future__ import annotations
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")

ROOT = Path(__file__).resolve().parents[1]
CHECKS = ("smoke_owner_features.py", "smoke_advisor_bot_regressions.py", "smoke_advisor_contact.py",
          "smoke_property_message_regressions.py", "smoke_admin_bots.py", "smoke_runtime_worker.py",
          "smoke_runtime_recovery.py", "smoke_runtime_policy.py", "smoke_bot_profiles.py", "smoke_search_link_filters.py")


def run_one(name):
    from cryptography.fernet import Fernet
    sys.path.insert(0, str(ROOT))
    with tempfile.TemporaryDirectory(prefix="advisor24-regression-") as directory:
        base = Path(directory)
        os.environ.update(DATABASE_URL=f"sqlite:///{(base / 'test.db').as_posix()}",
            APP_SECRET_KEY="isolated-regression-session", TOKEN_ENCRYPTION_KEY=Fernet.generate_key().decode(),
            BOT_DATA_DIR=str(base), BOT_CONFIG_PATH=str(base / "config.json"),
            APP_BASE_URL="http://127.0.0.1:8097", ADMIN_LOGIN_PATH="/login",
            RECEIPT_STORAGE_ROOT=str(base / "receipts"))
        configuration = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
        (base / "config.json").write_text(json.dumps({"main_menu": configuration.get("main_menu", [])}), encoding="utf-8")
        if name not in {"smoke_runtime_recovery.py", "smoke_execution_mode.py", "smoke_runtime_policy.py"}:
            from core.db import engine, init_db, session_scope
            from core.models import Tenant
            init_db()
            with session_scope() as db:
                for bid, kind, env in (("tenant_001", "advisor", "production"), ("sales_bot", "sales", "production"), ("test_bot", "advisor", "test")):
                    db.add(Tenant(bot_id=bid, display_name={"sales_bot": "بات فروش", "test_bot": "بات تست"}.get(bid, bid), bot_type=kind, environment=env,
                        config_json=json.dumps({"bot_type": kind, "environment": env, "execution_mode": "central"})))
        try:
            runpy.run_path(str(ROOT / "scripts" / name), run_name="__main__")
        finally:
            from core.db import engine
            engine.dispose()


if __name__ == "__main__":
    if len(sys.argv) > 1:
        run_one(sys.argv[1])
    else:
        failures = []
        for name in CHECKS:
            env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONDONTWRITEBYTECODE="1")
            result = subprocess.run([sys.executable, str(Path(__file__)), name], env=env, cwd=ROOT,
                                    capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
            print(f"{name}: {'PASS' if result.returncode == 0 else 'FAIL'}", flush=True)
            if result.returncode:
                failures.append(name)
                print(result.stderr[-3000:], flush=True)
        print(f"RESULT: {len(CHECKS) - len(failures)}/{len(CHECKS)} passed", flush=True)
        sys.exit(bool(failures))

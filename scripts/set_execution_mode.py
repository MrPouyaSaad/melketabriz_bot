"""Change a bot's execution ownership without starting polling.

Usage:
    python scripts/set_execution_mode.py tenant_001 central --previous-stopped
    python scripts/set_execution_mode.py tenant_001 external --previous-stopped
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.db import init_db, session_scope  # noqa: E402
from core.models import BaleBotIdentity, Tenant  # noqa: E402
from core.security import decrypt_token  # noqa: E402
from core.tenant_dimensions import VALID_EXECUTION_MODES  # noqa: E402


def _config(tenant: Tenant) -> dict:
    try:
        value = json.loads(tenant.config_json or "{}")
    except json.JSONDecodeError:
        value = {}
    return value if isinstance(value, dict) else {}


def change_execution_mode(bot_id: str, mode: str, *, previous_stopped: bool) -> dict[str, str | bool]:
    """Persist an execution-mode change after validating safe handover facts.

    This function never creates a RuntimeCommand and never launches a process.
    The caller must explicitly acknowledge that the previous runtime stopped.
    """
    if mode not in VALID_EXECUTION_MODES:
        raise ValueError("mode must be external or central")
    if not previous_stopped:
        raise RuntimeError("stop the previous runtime first and pass --previous-stopped")

    init_db()
    with session_scope() as db:
        tenant = db.query(Tenant).filter(Tenant.bot_id == bot_id).one_or_none()
        if tenant is None:
            raise LookupError(f"bot not found: {bot_id}")
        if not tenant.token_ciphertext:
            raise RuntimeError("encrypted bot token is not registered")
        try:
            decrypt_token(tenant.token_ciphertext)
        except Exception as exc:
            raise RuntimeError("stored bot token cannot be decrypted") from exc

        identity = db.query(BaleBotIdentity).filter(BaleBotIdentity.tenant_id == tenant.id).one_or_none()
        config = _config(tenant)
        if identity is None or config.get("connection_status") != "verified":
            raise RuntimeError("verified Bale identity is required before changing execution mode")

        current = tenant.execution_mode if tenant.execution_mode in VALID_EXECUTION_MODES else "external"
        runtime_status = config.get("runtime_status", "stopped")
        desired_status = config.get("desired_status", "stopped")
        if current == "central" and (
            runtime_status in {"running", "starting"} or desired_status in {"running", "starting"}
        ):
            raise RuntimeError("central runtime is still active; stop it before changing execution mode")

        if current == mode:
            return {
                "bot_id": bot_id,
                "previous_mode": current,
                "mode": mode,
                "changed": False,
                "polling_started": False,
                "message": "execution mode already matches",
            }

        tenant.execution_mode = mode
        config["execution_mode"] = mode
        config["desired_status"] = "stopped"
        config["runtime_status"] = "external" if mode == "external" else "stopped"
        if mode == "external":
            config.setdefault("external_health", "unknown")
        config["execution_mode_changed_at"] = datetime.now(timezone.utc).isoformat()
        tenant.config_json = json.dumps(config, ensure_ascii=False, separators=(",", ":"))
        return {
            "bot_id": bot_id,
            "previous_mode": current,
            "mode": mode,
            "changed": True,
            "polling_started": False,
            "message": "execution mode changed; start polling separately after handover",
        }


def main() -> int:
    parser = argparse.ArgumentParser(description="Change external/central execution ownership safely.")
    parser.add_argument("bot_id")
    parser.add_argument("mode", choices=sorted(VALID_EXECUTION_MODES))
    parser.add_argument(
        "--previous-stopped",
        action="store_true",
        help="acknowledge that the previous runtime was stopped; this command never stops it",
    )
    args = parser.parse_args()
    try:
        result = change_execution_mode(args.bot_id, args.mode, previous_stopped=args.previous_stopped)
    except (LookupError, RuntimeError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    print(f"bot={result['bot_id']}")
    print(f"mode={result['previous_mode']} -> {result['mode']}")
    print(f"changed={result['changed']}")
    print("polling_started=False")
    print(f"result={result['message']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

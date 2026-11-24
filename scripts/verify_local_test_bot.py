"""Read-only safety preflight for the isolated Windows test bot launcher."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path

from sqlalchemy import select

from core.db import engine, init_db, session_scope
from core.models import BaleBotIdentity, Tenant
from core.runtime import _subscription_block_reason
from core.runtime_guards import check_bot_policy, RuntimeGuardError
from core.security import decrypt_token


def _config(tenant: Tenant) -> dict:
    try:
        value = json.loads(tenant.config_json or "{}")
    except (TypeError, json.JSONDecodeError):
        return {}
    return value if isinstance(value, dict) else {}


def _configured_token() -> str:
    try:
        import config as app_config
    except Exception:
        return ""
    return str(getattr(app_config, "BALE_TOKEN", "") or "").strip()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--bot-id", default="test_bot")
    args = parser.parse_args()
    target = args.bot_id.strip()
    if target != "test_bot":
        raise SystemExit("refusing: local launcher is restricted to test_bot")
    if os.getenv("BOT_ENVIRONMENT") != "test":
        raise SystemExit("refusing: BOT_ENVIRONMENT must be test")
    if os.getenv("ADVISOR24_PUBLISHING_DRY_RUN", "").lower() not in {"1", "true", "yes", "on"}:
        raise SystemExit("refusing: publishing dry-run is not enabled")
    allowed = {item.strip() for item in os.getenv("BOT_RUNTIME_ALLOWED_IDS", "").split(",") if item.strip()}
    if allowed != {target}:
        raise SystemExit("refusing: BOT_RUNTIME_ALLOWED_IDS must contain only test_bot")

    if engine.dialect.name != "sqlite":
        raise SystemExit("refusing: local launcher requires SQLite, not a server database")
    database_path = Path(engine.url.database or "").resolve()
    repository = Path(__file__).resolve().parents[1]
    if not database_path.is_file() or repository not in database_path.parents:
        raise SystemExit("refusing: SQLite database is not inside the local repository")

    # AUTO_SCHEMA=0 is set by the PowerShell launcher; init_db is therefore a
    # strict read-only schema gate and never an implicit migration.
    init_db()
    token_hashes: dict[str, str] = {}
    with session_scope() as db:
        tenant = db.scalar(select(Tenant).where(Tenant.bot_id == target))
        if tenant is None:
            raise SystemExit("refusing: test_bot tenant is missing")
        if tenant.environment != "test" or tenant.bot_id in {"tenant_001", "sales_bot"}:
            raise SystemExit("refusing: target is not an isolated test tenant")
        if tenant.execution_mode == "external":
            raise SystemExit("refusing: test_bot is marked external")
        config = _config(tenant)
        if tenant.status != "connection_verified" or config.get("connection_status") != "verified":
            raise SystemExit("refusing: test_bot Bale connection is not verified")
        if not tenant.token_ciphertext:
            raise SystemExit("refusing: test_bot token is not registered")
        identity = db.scalar(select(BaleBotIdentity).where(BaleBotIdentity.tenant_id == tenant.id))
        if identity is None or not str(identity.bale_bot_id).strip():
            raise SystemExit("refusing: test_bot Bale identity is missing")
        if _subscription_block_reason(db, tenant):
            raise SystemExit("refusing: test_bot subscription policy blocks startup")
        try:
            target_token = decrypt_token(tenant.token_ciphertext)
        except Exception as exc:
            raise SystemExit("refusing: test_bot token cannot be decrypted") from exc
        configured_token = _configured_token()
        if not configured_token or configured_token != target_token:
            raise SystemExit("refusing: configured local Bale token does not match test_bot")
        try:
            check_bot_policy(target, tenant.environment)
        except RuntimeGuardError as exc:
            raise SystemExit(f"refusing: runtime policy rejected test_bot: {exc}") from exc

        for row in db.scalars(select(Tenant)).all():
            if not row.token_ciphertext:
                continue
            try:
                raw = decrypt_token(row.token_ciphertext)
            except Exception:
                continue
            token_hashes[row.bot_id] = hashlib.sha256(raw.encode()).hexdigest()

    target_hash = token_hashes.get(target)
    if not target_hash or sum(value == target_hash for value in token_hashes.values()) != 1:
        raise SystemExit("refusing: test_bot token collides with another tenant")

    print("LOCAL_PREFLIGHT: PASS")
    print("database: sqlite-local")
    print("schema: strict-read-only-validated")
    print("target: test_bot")
    print("environment: test")
    print("allowed_ids: test_bot")
    print("production_tenants: excluded")
    print("token: configured-and-unique (value withheld)")
    print("subscription: allowed-by-existing-advisor-policy")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

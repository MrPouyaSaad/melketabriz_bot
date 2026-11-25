"""Read-only, secret-free comparison of a live Mini App source poller and registry.

Run on the production host only after an operator has independently identified
the source bot and its live bot.main PID. The default mode makes no Bale call.
The --approved-getme mode makes two getMe requests and requires separate
operator approval; neither mode prints tokens, bot IDs, user IDs, or errors.
"""
from __future__ import annotations

import argparse
import asyncio
import hmac
import importlib.metadata
import json
import sys
from pathlib import Path


def _runtime_credentials(pid: int) -> tuple[str, bytes]:
    proc = Path("/proc") / str(pid)
    command = proc.joinpath("cmdline").read_bytes().split(b"\0")
    if not any(command[index:index + 2] == [b"-m", b"bot.main"] for index in range(len(command) - 1)):
        raise ValueError("runtime_process_unverified")
    entries = proc.joinpath("environ").read_bytes().split(b"\0")
    values = {}
    for entry in entries:
        key, separator, value = entry.partition(b"=")
        if separator and key in {b"BOT_RUNTIME_ID", b"BOT_RUNTIME_TOKEN"}:
            values[key] = value
    bot_id = values.get(b"BOT_RUNTIME_ID", b"").decode("ascii")
    token = values.get(b"BOT_RUNTIME_TOKEN", b"")
    if not bot_id or not token:
        raise ValueError("runtime_credentials_unavailable")
    return bot_id, token


def _registry_credentials(env_file: Path, source_bot_id: str) -> tuple[bytes, str | None, int | None, bool | None]:
    from cryptography.fernet import Fernet
    from dotenv import dotenv_values
    from sqlalchemy import create_engine, text

    env = dotenv_values(env_file, interpolate=False)
    database_url = env.get("DATABASE_URL") or ""
    if not database_url.startswith(("postgresql://", "postgresql+psycopg://")):
        raise ValueError("production_database_unavailable")
    fernet = Fernet((env.get("TOKEN_ENCRYPTION_KEY") or "").encode("ascii"))
    engine = create_engine(database_url, pool_pre_ping=False)
    try:
        with engine.connect() as connection:
            transaction = connection.begin()
            try:
                connection.execute(text("SET TRANSACTION READ ONLY"))
                row = connection.execute(text("""
                    SELECT t.token_ciphertext, t.config_json, i.bale_bot_id
                    FROM tenants AS t
                    LEFT JOIN bale_bot_identities AS i ON i.tenant_id = t.id
                    WHERE t.bot_id = :source_bot_id
                """), {"source_bot_id": source_bot_id}).one_or_none()
                if row is None or not row.token_ciphertext:
                    raise ValueError("source_registry_unavailable")
                config = json.loads(row.config_json or "{}")
                pid = config.get("runtime_pid")
                if not isinstance(pid, int) or pid <= 0:
                    pid = None
                binding_mismatch = None
                messages = connection.execute(text("""
                    SELECT message FROM app_logs WHERE category = 'miniapp.auth'
                    ORDER BY created_at DESC LIMIT 100
                """)).scalars()
                for message in messages:
                    try:
                        diagnostic = json.loads(message)
                    except (TypeError, ValueError):
                        continue
                    if diagnostic.get("source_bot_id") != source_bot_id:
                        continue
                    if diagnostic.get("reason") in {"challenge_feature_or_target_mismatch", "invalid_source_binding"}:
                        binding_mismatch = True
                        break
                return fernet.decrypt(row.token_ciphertext.encode("ascii")), row.bale_bot_id, pid, binding_mismatch
            finally:
                transaction.rollback()
    finally:
        engine.dispose()


async def _getme(token: bytes) -> str | None:
    from baleRobot import AsyncBaleClient

    client = AsyncBaleClient(token.decode("utf-8"), timeout=15, connect_timeout=8,
                             auto_retry=False, max_retries=0)
    try:
        me = await client.get_me()
        return str(me.id) if getattr(me, "is_bot", False) and getattr(me, "id", None) else None
    except Exception:
        return None
    finally:
        await client.aclose()


def _launch_binding(env_file: Path, correlation_id: str, source_bot_id: str,
                    target_bot_id: str) -> dict[str, object]:
    """Read one sanitized auth event for an operator-supplied correlation ID."""
    from dotenv import dotenv_values
    from sqlalchemy import create_engine, text

    env = dotenv_values(env_file, interpolate=False)
    database_url = env.get("DATABASE_URL") or ""
    if not database_url.startswith(("postgresql://", "postgresql+psycopg://")):
        raise ValueError("production_database_unavailable")
    engine = create_engine(database_url, pool_pre_ping=False)
    try:
        with engine.connect() as connection:
            transaction = connection.begin()
            try:
                connection.execute(text("SET TRANSACTION READ ONLY"))
                messages = connection.execute(text("""
                    SELECT message FROM app_logs
                    WHERE category = 'miniapp.auth' AND correlation_id = :correlation_id
                    ORDER BY created_at DESC LIMIT 20
                """), {"correlation_id": correlation_id[:64]}).scalars()
                event = None
                for message in messages:
                    try:
                        candidate = json.loads(message)
                    except (TypeError, ValueError):
                        continue
                    if isinstance(candidate, dict):
                        event = candidate
                        break
                if event is None:
                    return {"event_found": False, "source_match": None,
                            "target_match": None, "signature_failure": None,
                            "reason_codes": ["correlation_event_unavailable"]}
                source_value = event.get("source_bot_id")
                target_value = event.get("target_bot_id")
                source_match = source_value == source_bot_id if isinstance(source_value, str) else None
                target_match = target_value == target_bot_id if isinstance(target_value, str) else None
                reasons = []
                if source_match is False:
                    reasons.append("launch_source_bot_mismatch")
                if target_match is False:
                    reasons.append("launch_target_bot_mismatch")
                if source_match is None or target_match is None:
                    reasons.append("launch_binding_fields_missing")
                return {"event_found": True, "source_match": source_match,
                        "target_match": target_match,
                        "signature_failure": event.get("reason") == "init_data_invalid_signature",
                        "reason_codes": reasons}
            finally:
                transaction.rollback()
    finally:
        engine.dispose()


def _result(runtime_token: bytes, registry_token: bytes, stored_id: str | None,
            runtime_getme: str | None = None, registry_getme: str | None = None,
            *, online: bool = False) -> dict[str, object]:
    same_token = hmac.compare_digest(runtime_token, registry_token)
    reasons = []
    if not same_token:
        reasons.append("runtime_registry_token_mismatch")
    if stored_id is None:
        reasons.append("stored_identity_missing")
    if online:
        if runtime_getme is None:
            reasons.append("runtime_getme_unavailable")
        if registry_getme is None:
            reasons.append("registry_getme_unavailable")
        if runtime_getme and registry_getme and runtime_getme != registry_getme:
            reasons.append("bale_bot_identity_mismatch")
        if stored_id and runtime_getme and stored_id != runtime_getme:
            reasons.append("runtime_stored_identity_mismatch")
        if stored_id and registry_getme and stored_id != registry_getme:
            reasons.append("registry_stored_identity_mismatch")
    return {"mode": "getme" if online else "offline",
            "stored_identity_present": bool(stored_id),
            "runtime_registry_token_match": same_token,
            "runtime_registry_getme_match": (runtime_getme == registry_getme
                                             if online and runtime_getme and registry_getme else None),
            "runtime_stored_identity_match": (runtime_getme == stored_id
                                              if online and runtime_getme and stored_id else None),
            "registry_stored_identity_match": (registry_getme == stored_id
                                               if online and registry_getme and stored_id else None),
            "reason_codes": reasons}


def _asset_contract() -> bool:
    """Check release files and installed SDK, not a browser's cached response."""
    root = Path(__file__).resolve().parents[1]
    try:
        if importlib.metadata.version("baleRobot") != "0.1.1":
            return False
        if "baleRobot==0.1.1" not in root.joinpath("requirements.txt").read_text(encoding="utf-8"):
            return False
        miniapp = root.joinpath("core", "miniapp.py").read_text(encoding="utf-8")
        if ("from baleRobot import InvalidInitData, parse_init_data, validate_init_data" not in miniapp or
                "validate_init_data(init_data, decrypt_token(source_token), max_age=" not in miniapp or
                "source_credential_tag" not in miniapp):
            return False
        for template, script in (("miniapp.html", "miniapp.js"),
                                 ("platform_miniapp.html", "platform-miniapp.js")):
            html = root.joinpath("apps", "web", "templates", template).read_text(encoding="utf-8")
            js = root.joinpath("apps", "web", "static", "js", script).read_text(encoding="utf-8")
            if ("https://tapi.bale.ai/miniapp.js" not in html or
                    f"/static/js/{script}?v=2" not in html or
                    "init_data:webApp?.initData || ''" not in js):
                return False
        return True
    except Exception:
        return False


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", type=Path, required=True)
    parser.add_argument("--source-bot-id", required=True)
    parser.add_argument("--target-bot-id", help="Expected launch target; defaults to the source bot")
    parser.add_argument("--correlation-id", help="Auth-event correlation ID to check without printing it")
    parser.add_argument("--runtime-pid", type=int,
                        help="Optional override; otherwise use the registry's runtime_pid")
    parser.add_argument("--approved-getme", action="store_true",
                        help="Only after explicit approval: call Bale getMe for both tokens")
    args = parser.parse_args(argv)
    target_bot_id = args.target_bot_id or args.source_bot_id
    try:
        registry_token, stored_id, registered_pid, binding_mismatch = _registry_credentials(
            args.env_file, args.source_bot_id)
        pid = args.runtime_pid or registered_pid
        if pid is None:
            raise ValueError("runtime_pid_unavailable")
        runtime_id, runtime_token = _runtime_credentials(pid)
        if runtime_id != args.source_bot_id:
            raise ValueError("runtime_source_id_mismatch")
        if args.approved_getme:
            runtime_me, registry_me = asyncio.run(_getme(runtime_token)), asyncio.run(_getme(registry_token))
        else:
            runtime_me = registry_me = None
        result = _result(runtime_token, registry_token, stored_id, runtime_me, registry_me,
                         online=args.approved_getme)
        if args.correlation_id:
            binding = _launch_binding(args.env_file, args.correlation_id,
                                      args.source_bot_id, target_bot_id)
        else:
            binding = {"event_found": None, "source_match": None,
                       "target_match": None, "signature_failure": None,
                       "reason_codes": ["correlation_id_required"]}
        result["launch_binding"] = {key: value for key, value in binding.items()
                                    if key != "reason_codes"}
        result["reason_codes"].extend(binding["reason_codes"])
        result["reason_codes"].append("webview_signature_unverified")
        if not args.approved_getme and stored_id:
            result["reason_codes"].append("stored_identity_unverified")
        asset_ok = _asset_contract()
        result["checks"] = {
            "runtime_source_id": "VERIFIED" if runtime_id == args.source_bot_id else "UNKNOWN",
            "credential_consistency": "VERIFIED" if result["runtime_registry_token_match"] else "MISMATCH",
            "stored_bot_identity": ("VERIFIED" if args.approved_getme and stored_id and
                                    runtime_me == registry_me == stored_id else
                                    "PRESENT_UNVERIFIED" if stored_id else "MISSING"),
            "rotation_cause": "UNKNOWN",
            "launch_binding": (
                "MISMATCH" if binding["source_match"] is False or binding["target_match"] is False
                else "VERIFIED" if binding["event_found"] and binding["source_match"] and binding["target_match"]
                else "UNKNOWN"),
            "release_asset_contract": "VERIFIED" if asset_ok else "UNSUPPORTED",
            "browser_cached_assets": "UNKNOWN",
        }
        if not result["runtime_registry_token_match"]:
            result["reason_codes"].append("stale_runtime_credential")
        if binding_mismatch:
            result["reason_codes"].append("incorrect_launch_binding_observed")
        if not asset_ok:
            result["reason_codes"].append("unsupported_sdk_or_frontend_asset")
    except ValueError as exc:
        code = str(exc)
        result = {"reason_codes": [code if code in {
            "runtime_process_unverified", "runtime_credentials_unavailable", "runtime_source_id_mismatch",
            "runtime_pid_unavailable",
            "production_database_unavailable", "source_registry_unavailable"} else "diagnostic_unavailable"]}
    except Exception:
        result = {"reason_codes": ["diagnostic_unavailable"]}
    print(json.dumps(result, sort_keys=True))
    definite_failures = {
        "runtime_registry_token_mismatch", "stale_runtime_credential",
        "runtime_source_id_mismatch", "bale_bot_identity_mismatch",
        "runtime_stored_identity_mismatch", "registry_stored_identity_mismatch",
        "launch_source_bot_mismatch", "launch_target_bot_mismatch",
        "incorrect_launch_binding_observed", "unsupported_sdk_or_frontend_asset",
    }
    return 1 if any(code in definite_failures for code in result["reason_codes"]) else 2


if __name__ == "__main__":
    sys.exit(main())

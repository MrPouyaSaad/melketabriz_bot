"""Verified advisor-owner features for the Bale bot.

Owner access is intentionally scoped to the current runtime tenant and requires
both the persisted tenant mapping and the runtime primary-admin identity.
"""
from __future__ import annotations

import json
import os
import re
from contextvars import ContextVar
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import func, select

from core.db import ensure_db_ready, session_scope
from core.models import AdminAudit, BaleOwnerIdentity, BotUser, Event, Owner, Tenant


CURRENT_USER_ID: ContextVar[str] = ContextVar("advisor24_current_bale_user", default="")


def set_current_user(user_id: object) -> None:
    CURRENT_USER_ID.set(str(user_id or "").strip())


def runtime_bot_id() -> str:
    return os.getenv("BOT_RUNTIME_ID", "tenant_001").strip()


def runtime_data_dir(base_dir: Path | None = None) -> Path:
    configured = os.getenv("BOT_DATA_DIR", "").strip()
    if configured:
        return Path(configured)
    root = base_dir or Path(__file__).resolve().parent.parent
    return root / "runtime_data" / (runtime_bot_id() or "default")


def _config(tenant: Tenant) -> dict:
    try:
        value = json.loads(tenant.config_json or "{}")
        return value if isinstance(value, dict) else {}
    except (TypeError, json.JSONDecodeError):
        return {}


def _runtime_primary() -> dict:
    try:
        from . import config_loader as cfg
        return cfg.get_primary_admin()
    except Exception:
        return {}


def _tenant_config(tenant: Tenant) -> dict:
    return _config(tenant)


def _identity_for(db, tenant: Tenant, cfg: dict) -> BaleOwnerIdentity | None:
    """Read verified mappings only. A legacy config value is not verification."""
    configured_user = str(cfg.get("bale_owner_id", "")).strip()
    if not configured_user:
        return None
    identity = db.scalar(select(BaleOwnerIdentity).where(BaleOwnerIdentity.tenant_id == tenant.id))
    if (identity is None or identity.verification_method not in {"superadmin_mapping", "admin_mapping"}
            or identity.verified_by is None):
        return None
    if identity.status != "verified" or identity.bale_user_id != configured_user:
        return None
    if tenant.owner_id is None or identity.owner_id != tenant.owner_id:
        return None
    owner = db.get(Owner, tenant.owner_id)
    if owner is None or not owner.is_active:
        return None
    return identity


def verified_owner(user_id: object | None = None) -> bool:
    candidate = str(user_id if user_id is not None else CURRENT_USER_ID.get()).strip()
    if not candidate:
        return False
    try:
        ensure_db_ready()
        with session_scope() as db:
            tenant = db.scalar(select(Tenant).where(Tenant.bot_id == runtime_bot_id()))
            if tenant is None or tenant.bot_type != "advisor":
                return False
            cfg = _tenant_config(tenant)
            identity = _identity_for(db, tenant, cfg)
            # Runtime config is a snapshot, not authority. This also revokes
            # an old owner's access immediately without restarting polling.
            return bool(identity and identity.bale_user_id == candidate)
    except Exception:
        return False


def resolve_verified_owner(user_id: object, chat_id: object | None = None) -> bool:
    """Verify the current update and remember its real user/chat distinction."""
    candidate = str(user_id or "").strip()
    if not candidate:
        return False
    try:
        ensure_db_ready()
        with session_scope() as db:
            tenant = db.scalar(select(Tenant).where(Tenant.bot_id == runtime_bot_id()))
            if tenant is None or tenant.bot_type != "advisor":
                return False
            cfg = _tenant_config(tenant)
            identity = _identity_for(db, tenant, cfg)
            if not identity or identity.bale_user_id != candidate:
                return False
            # Only a private chat is a valid future owner notification target.
            # Bale private user/chat IDs may differ; never infer one from the other.
            if chat_id is not None and str(chat_id).isdigit() and int(chat_id) > 0:
                changed = identity.bale_chat_id != str(chat_id)
                identity.bale_chat_id = str(chat_id)
                cfg["bale_owner_chat_id"] = str(chat_id)
                tenant.config_json = json.dumps(cfg, ensure_ascii=False, separators=(",", ":"))
                identity.last_seen_at = datetime.now(timezone.utc)
                if changed:
                    db.add(AdminAudit(owner_id=tenant.owner_id, action="bot.owner_identity.seen", target=tenant.bot_id, detail="verified Bale sender chat updated"))
            return True
    except Exception:
        return False


def owner_profile() -> dict:
    try:
        ensure_db_ready()
        with session_scope() as db:
            tenant = db.scalar(select(Tenant).where(Tenant.bot_id == runtime_bot_id()))
            if tenant is None:
                return {}
            cfg = _config(tenant)
            return {
                "advisor_name": str(cfg.get("advisor_name", "")).strip(),
                "advisor_phone": str(cfg.get("advisor_phone", "")).strip(),
            }
    except Exception:
        return {}


def normalize_phone(value: str) -> str | None:
    phone = (value or "").translate(str.maketrans("۰۱۲۳۴۵۶۷۸۹", "0123456789"))
    phone = phone.replace(" ", "").replace("-", "")
    if phone.startswith("+98"):
        phone = "0" + phone[3:]
    return phone if re.fullmatch(r"09\d{9}", phone) else None


def _write_runtime_profile(name: str, phone: str, user_id: str = "", chat_id: str = "") -> None:
    path_text = os.getenv("BOT_CONFIG_PATH", "").strip()
    path = Path(path_text) if path_text else Path(__file__).resolve().parent.parent / "config.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        admins = data.get("admins") if isinstance(data.get("admins"), list) else []
        primary = next((a for a in admins if isinstance(a, dict) and a.get("is_primary")), None)
        if primary is None:
            primary = {"is_primary": True}
            admins.insert(0, primary)
        primary["name"] = name
        primary["phone"] = phone
        if user_id:
            primary["user_id"] = int(user_id)
        if chat_id:
            primary["chat_id"] = int(chat_id)
        data["admins"] = admins
        tmp = path.with_suffix(path.suffix + ".owner-tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(path)
    except Exception:
        # DB is the source of truth; runtime refresh is best effort.
        pass


def save_owner_profile(name: str, phone: str) -> bool:
    name = (name or "").strip()
    normalized_phone = normalize_phone(phone) if phone else ""
    if not name and not normalized_phone:
        return False
    if len(name) > 200 or (phone and not normalized_phone):
        return False
    phone = normalized_phone
    try:
        ensure_db_ready()
        with session_scope() as db:
            tenant = db.scalar(select(Tenant).where(Tenant.bot_id == runtime_bot_id()))
            if tenant is None or tenant.bot_type != "advisor":
                return False
            cfg = _config(tenant)
            identity = _identity_for(db, tenant, cfg)
            if not identity or identity.bale_user_id != CURRENT_USER_ID.get():
                return False
            name = name or str(cfg.get("advisor_name") or "").strip()
            phone = phone or str(cfg.get("advisor_phone") or "").strip()
            cfg["advisor_name"], cfg["advisor_phone"] = name, phone
            identity.phone_snapshot = phone or identity.phone_snapshot
            cfg["contact_apply_status"] = "runtime_reloaded"
            tenant.config_json = json.dumps(cfg, ensure_ascii=False, separators=(",", ":"))
            db.add(AdminAudit(owner_id=tenant.owner_id, action="bot.owner_profile.updated", target=tenant.bot_id, detail="advisor name/phone updated by verified Bale owner"))
        _write_runtime_profile(name, phone)
        from . import config_loader as cfg
        cfg.load_config()
        return True
    except Exception:
        return False


def owner_stats(data_dir: Path) -> tuple[int | None, int | None]:
    """One received message or callback update = one recorded interaction."""
    if not verified_owner():
        return None, None
    try:
        with session_scope() as db:
            bot_id = runtime_bot_id()
            users = db.scalar(select(func.count(func.distinct(BotUser.bale_user_id))).where(BotUser.bot_id == bot_id, BotUser.bale_user_id.is_not(None), func.trim(BotUser.bale_user_id) != "")) or 0
            interactions = db.scalar(select(func.count()).select_from(Event).where(
                Event.bot_id == bot_id, Event.event_type.in_(("message.received", "callback.received")),
            )) or 0
            return users, interactions
    except Exception:
        return None, None


def owner_activity(days: int = 7) -> list[tuple[str, int]] | None:
    """Return daily counts from real timestamped events for this verified bot owner."""
    if not verified_owner():
        return None
    try:
        with session_scope() as db:
            bot_id = runtime_bot_id()
            day_column = func.date(Event.occurred_at)
            window_days = max(1, days)
            cutoff = datetime.now(timezone.utc) - timedelta(days=window_days - 1)
            rows = db.execute(
                select(day_column, func.count())
                .where(
                    Event.bot_id == bot_id,
                    Event.event_type.in_(("message.received", "callback.received")),
                    Event.occurred_at >= cutoff,
                    Event.occurred_at.is_not(None),
                )
                .group_by(day_column)
                .order_by(day_column.desc())
                .limit(window_days)
            ).all()
            return [(str(day), int(count)) for day, count in reversed(rows) if day and count]
    except Exception:
        return None


def legacy_file_stats(data_dir: Path) -> tuple[int | None, int | None]:
    """Historical file inspection only; not the owner's runtime statistics."""
    users_path = data_dir / "users.jsonl"
    messages_path = data_dir / "messages.jsonl"
    users: set[str] = set()
    interactions = 0
    users_seen = False
    messages_seen = False
    try:
        if users_path.exists():
            users_seen = True
            for line in users_path.read_text(encoding="utf-8").splitlines():
                try:
                    record = json.loads(line)
                except json.JSONDecodeError:
                    continue
                value = str(record.get("user_id", "")).strip()
                if value:
                    users.add(value)
        if messages_path.exists():
            messages_seen = True
            for line in messages_path.read_text(encoding="utf-8").splitlines():
                try:
                    record = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if record:
                    interactions += 1
    except OSError:
        return (None, None)
    return (len(users) if users_seen else None, interactions if messages_seen else None)

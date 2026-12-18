"""Phase 10: super-admin settings + module toggles (additive, panel engine only).

Single key/value table. No secrets are ever stored here: values are only
on/off flags, display names and short plain-text settings. The reporter
token/recipients stay in env (see ai_chat/core/ai_chat_crm_reporter.py); this panel
only reads/writes the reporter's own settings rows via that module.
"""
from __future__ import annotations

import json
import time

from sqlalchemy import Column, Integer, MetaData, String, Table, and_, select, update

_metadata = MetaData()
settings_table = Table(
    "ai_chat_crm_superadmin_settings", _metadata,
    Column("setting_key", String(64), primary_key=True),
    Column("setting_value", String(1000), nullable=False, default=""),
    Column("updated_at", Integer, nullable=False, default=0),
    Column("updated_by", String(255), nullable=False, default=""),
)
TABLES = (settings_table,)

MODULES = {
    "manager_panel": "پنل مدیر",
    "advisor_panel": "پنل مشاوران",
    "ai_chat_data": "دادهٔ AI Chat",
    "reporter_bot": "بات گزارشگر AI Chat CRM",
    "advisors_management": "مدیریت مشاوران",
    "campaigns": "کمپین و لینک‌ساز",
    "notifications_center": "مرکز اعلان‌ها",
}
MODULE_KEYS = tuple(MODULES)


def ensure_schema(engine) -> None:
    if engine is not None:
        _metadata.create_all(engine, tables=list(TABLES), checkfirst=True)


def get_setting(engine, key: str) -> str | None:
    ensure_schema(engine)
    with engine.begin() as conn:
        row = conn.execute(select(settings_table).where(
            settings_table.c.setting_key == key)).mappings().first()
    return row["setting_value"] if row else None


def set_setting(engine, key: str, value: str, actor: str = "", now: int | None = None) -> None:
    ensure_schema(engine)
    ts = int(time.time() if now is None else now)
    with engine.begin() as conn:
        existing = conn.execute(select(settings_table).where(
            settings_table.c.setting_key == key)).fetchone()
        if existing:
            conn.execute(update(settings_table).where(
                settings_table.c.setting_key == key).values(
                setting_value=value, updated_at=ts, updated_by=actor))
        else:
            conn.execute(settings_table.insert().values(
                setting_key=key, setting_value=value, updated_at=ts, updated_by=actor))


def module_enabled(engine, module: str) -> bool:
    return (get_setting(engine, "module:" + module) or "1") == "1"


def modules_state(engine) -> dict:
    return {m: module_enabled(engine, m) for m in MODULE_KEYS}


def set_module(engine, module: str, enabled: bool, actor: str = "", now: int | None = None) -> dict:
    if module not in MODULES:
        raise ValueError("unknown module")
    set_setting(engine, "module:" + module, "1" if enabled else "0", actor, now)
    return {"module": module, "enabled": bool(enabled)}


def crm_settings(engine) -> dict:
    raw = get_setting(engine, "crm_settings")
    try:
        data = json.loads(raw) if raw else {}
    except Exception:  # noqa: BLE001
        data = {}
    return data if isinstance(data, dict) else {}


CRM_SETTING_FIELDS = ("system_name", "support_note", "maintenance_message")


def update_crm_settings(engine, values: dict, actor: str = "", now: int | None = None) -> dict:
    data = crm_settings(engine)
    for field in CRM_SETTING_FIELDS:
        if field in values and isinstance(values[field], str):
            data[field] = values[field][:500].strip()
    set_setting(engine, "crm_settings", json.dumps(data, ensure_ascii=False), actor, now)
    return data


def config_health(env) -> dict:
    """Which required settings are present (booleans only, never values)."""
    def has(*keys: str) -> bool:
        return any(str(env.get(k) or "").strip() for k in keys)
    return {
        "token_encryption": has("AI_CHAT_CRM_TOKEN_ENCRYPTION_KEY"),
        "manager_oidc": has("AI_CHAT_CRM_MANAGER_OIDC_CLIENT_SECRET"),
        "advisor_oidc": has("AI_CHAT_CRM_ADVISOR_OIDC_CLIENT_SECRET"),
        "superadmin_oidc": has("AI_CHAT_CRM_SUPERADMIN_OIDC_CLIENT_SECRET"),
        "keycloak_admin": has("AI_CHAT_CRM_KEYCLOAK_ADMIN_PASSWORD"),
        "invite_bale": has("AI_CHAT_CRM_BALE_BOT_TOKEN", "BALE_TOKEN"),
        "reporter_token": has("AI_CHAT_CRM_REPORTER_BALE_BOT_TOKEN"),
        "reporter_manager_recipients": has("AI_CHAT_CRM_REPORTER_MANAGER_BALE_IDS"),
    }

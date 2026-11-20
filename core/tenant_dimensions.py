"""Idempotent tenant classification and legacy-record normalization."""
from __future__ import annotations

import json

from sqlalchemy import inspect, text, select

from .db import engine, session_scope
from .models import Tenant


VALID_TYPES = {"advisor", "sales"}
VALID_ENVIRONMENTS = {"production", "test"}
VALID_EXECUTION_MODES = {"central", "external"}


def ensure_tenant_columns() -> None:
    """Add dimensions to an existing SQLite/PostgreSQL database without data loss."""
    columns = {column["name"] for column in inspect(engine).get_columns("tenants")}
    additions = {
        "bot_type": "VARCHAR(20) NOT NULL DEFAULT 'advisor'",
        "environment": "VARCHAR(20) NOT NULL DEFAULT 'production'",
        "execution_mode": "VARCHAR(20) NOT NULL DEFAULT 'central'",
    }
    missing = {name: ddl for name, ddl in additions.items() if name not in columns}
    if missing:
        with engine.begin() as connection:
            for name, ddl in missing.items():
                connection.execute(text(f"ALTER TABLE tenants ADD COLUMN {name} {ddl}"))
    plan_columns = {column["name"] for column in inspect(engine).get_columns("plans")}
    if "environment" not in plan_columns:
        with engine.begin() as connection:
            connection.execute(text("ALTER TABLE plans ADD COLUMN environment VARCHAR(20) NOT NULL DEFAULT 'production'"))
    table_additions = {
        "plans": {"description": "TEXT NOT NULL DEFAULT ''", "features_json": "TEXT NOT NULL DEFAULT '[]'", "duration_unit": "VARCHAR(10) NOT NULL DEFAULT 'day'", "duration_value": "INTEGER"},
        "orders": {"discount_code": "VARCHAR(80)"},
        "subscriptions": {"plan_id": "INTEGER"},
        "discount_codes": {"kind": "VARCHAR(20) NOT NULL DEFAULT 'percent'", "starts_at": "DATETIME", "plan_ids_json": "TEXT NOT NULL DEFAULT '[]'"},
        "reporter_delivery_logs": {"payload_text": "TEXT NOT NULL DEFAULT ''", "attempts": "INTEGER NOT NULL DEFAULT 0"},
        "bale_owner_identities": {
            "reporter_chat_id": "VARCHAR(100)",
            "reporter_bot_id": "VARCHAR(100)",
            "reporter_enabled": "BOOLEAN NOT NULL DEFAULT FALSE",
        },
    }
    with engine.begin() as connection:
        for table, additions_for_table in table_additions.items():
            existing = {column["name"] for column in inspect(engine).get_columns(table)}
            for name, ddl in additions_for_table.items():
                if name not in existing:
                    connection.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}"))
        menu_columns = {column["name"] for column in inspect(engine).get_columns("sales_menu_buttons")} if "sales_menu_buttons" in inspect(engine).get_table_names() else set()
        if menu_columns and "is_published" not in menu_columns:
            connection.execute(text("ALTER TABLE sales_menu_buttons ADD COLUMN is_published BOOLEAN NOT NULL DEFAULT 1"))


def _legacy_type(tenant: Tenant, config: dict) -> str:
    value = str(config.get("bot_type", tenant.bot_type or "advisor")).lower()
    return "sales" if value == "sales" else "advisor"


def _execution_mode(tenant: Tenant, config: dict) -> str:
    """Return the persisted execution mode without overwriting an explicit choice.

    The first schema version did not have an execution-mode setting.  For that
    legacy shape ``tenant_001`` is treated as external until an explicit mode
    is written to its config.  Newer records persist the choice in both the
    column and config, so a restart/migration cannot silently move them.
    """
    configured = config.get("execution_mode")
    if configured in VALID_EXECUTION_MODES:
        return configured
    if tenant.bot_id == "tenant_001":
        return "external"
    stored = getattr(tenant, "execution_mode", None)
    return stored if stored in VALID_EXECUTION_MODES else "central"


def normalize_tenant_dimensions() -> dict[str, int]:
    """Classify existing rows and add only the missing built-in test-sales row."""
    ensure_tenant_columns()
    changed = 0
    created = 0
    with session_scope() as db:
        tenants = db.scalars(select(Tenant).order_by(Tenant.id)).all()
        for tenant in tenants:
            try:
                config = json.loads(tenant.config_json or "{}")
            except json.JSONDecodeError:
                config = {}
            bot_type = _legacy_type(tenant, config)
            if tenant.bot_id == "tenant_001":
                environment, execution_mode = "production", _execution_mode(tenant, config)
                if tenant.display_name == "ملک تبریز" and not config.get("advisor_name"):
                    config["advisor_name"] = "مهندس احمدی"
                    config["brand_name"] = "ملک تبریز"
                    tenant.display_name = "مهندس احمدی"
                    changed += 1
            elif tenant.bot_id == "sales_bot":
                environment, execution_mode = "production", "central"
            elif tenant.bot_id == "test_bot" or tenant.bot_id.startswith("consultant_"):
                environment, execution_mode = "test", "central"
            else:
                environment = config.get("environment") if config.get("environment") in VALID_ENVIRONMENTS else "production"
                execution_mode = config.get("execution_mode") if config.get("execution_mode") in VALID_EXECUTION_MODES else "central"
            if (tenant.bot_type, tenant.environment, tenant.execution_mode) != (bot_type, environment, execution_mode):
                tenant.bot_type = bot_type
                tenant.environment = environment
                tenant.execution_mode = execution_mode
                changed += 1
            config["bot_type"] = bot_type
            config["environment"] = environment
            config["execution_mode"] = execution_mode
            if execution_mode == "external":
                config.setdefault("external_health", "unknown")
            tenant.config_json = json.dumps(config, ensure_ascii=False, separators=(",", ":"))

        test_sales = db.scalar(select(Tenant).where(Tenant.bot_id == "test_sales_bot"))
        if test_sales is None:
            db.add(Tenant(
                bot_id="test_sales_bot",
                display_name="بات تست فروش مشاور ۲۴",
                bot_type="sales",
                environment="test",
                execution_mode="central",
                status="pending_token",
                config_json=json.dumps({"bot_type": "sales", "environment": "test", "execution_mode": "central"}, ensure_ascii=False),
            ))
            created += 1
        from .models import Plan
        if db.scalar(select(Plan).where(Plan.name == "آزمایشی پایه")) is None:
            db.add(Plan(name="آزمایشی پایه", environment="test", price=1000, duration_days=30, is_active=True))
            created += 1
    return {"changed": changed, "created": created}

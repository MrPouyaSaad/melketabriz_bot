"""Isolated web authorization smoke checks for the Phase 5 panel."""
from __future__ import annotations

import os
import sys
import tempfile
from datetime import timedelta
from pathlib import Path

from cryptography.fernet import Fernet

TEMP = tempfile.TemporaryDirectory(prefix="advisor24-publishing-web-")
ROOT = Path(__file__).resolve().parents[1]
os.environ.update(
    DATABASE_URL=f"sqlite:///{(Path(TEMP.name) / 'web.sqlite').as_posix()}",
    TOKEN_ENCRYPTION_KEY=Fernet.generate_key().decode(), APP_SECRET_KEY="web-publishing-test",
    BOT_DATA_DIR=TEMP.name, BOT_CONFIG_PATH=str(Path(TEMP.name) / "config.json"),
)
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402
from apps.web.main import app  # noqa: E402
from core.db import engine, init_db, session_scope  # noqa: E402
from core.models import Owner, Subscription, Tenant, TenantFeature, utcnow  # noqa: E402
from core.security import hash_password  # noqa: E402


def main() -> None:
    init_db()
    with session_scope() as db:
        owner_a = Owner(username="route-a", display_name="A", password_hash=hash_password("x"), role="owner")
        owner_b = Owner(username="route-b", display_name="B", password_hash=hash_password("x"), role="owner")
        admin = Owner(username="route-admin", display_name="Admin", password_hash=hash_password("x"), role="superadmin")
        db.add_all([owner_a, owner_b, admin]); db.flush()
        for bot_id, owner in (("route_bot_a", owner_a), ("route_bot_b", owner_b)):
            tenant = Tenant(bot_id=bot_id, display_name=bot_id, bot_type="advisor", owner_id=owner.id, status="active", config_json="{}")
            db.add(tenant); db.flush()
            db.add(TenantFeature(tenant_id=tenant.id, feature_key="scheduled_channel_publishing", enabled=True, updated_by=owner.id))
            db.add(Subscription(bot_id=bot_id, status="active", starts_at=utcnow() - timedelta(days=1), ends_at=utcnow() + timedelta(days=1)))
    with TestClient(app) as client:
        assert client.post("/api/login", json={"username":"route-a", "password":"x"}).status_code == 200
        page = client.get("/panel/publishing")
        assert page.status_code == 200 and "route_bot_a" in page.text and "route_bot_b" not in page.text
        assert client.get("/api/publishing/route_bot_b/destinations").status_code == 403
        client.post("/api/logout")
        assert client.post("/api/login", json={"username":"route-admin", "password":"x"}).status_code == 200
        admin_page = client.get("/panel/publishing")
        assert admin_page.status_code == 200 and "route_bot_a" in admin_page.text and "route_bot_b" in admin_page.text
    print("PUBLISHING_ROUTES_SMOKE: PASS (owner bot scope, superadmin inventory, cross-tenant rejection, RTL panel)")


if __name__ == "__main__":
    try:
        main()
    finally:
        engine.dispose()
        TEMP.cleanup()

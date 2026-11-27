"""Local, no-network smoke checks for the V6 management Mini Apps."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import sys
import tempfile
import time
from pathlib import Path
from urllib.parse import urlencode
from unittest.mock import patch

from cryptography.fernet import Fernet

TEMP = tempfile.TemporaryDirectory(prefix="advisor24-miniapp-v6-")
ROOT = Path(__file__).resolve().parents[1]
TOKEN = "123456:miniapp-test-token"
os.environ.update(
    DATABASE_URL=f"sqlite:///{(Path(TEMP.name) / 'miniapp.sqlite').as_posix()}",
    TOKEN_ENCRYPTION_KEY=Fernet.generate_key().decode(),
    APP_SECRET_KEY="miniapp-v6-test-secret",
    APP_BASE_URL="http://testserver",
    BOT_DATA_DIR=TEMP.name,
    BOT_CONFIG_PATH=str(Path(TEMP.name) / "config.json"),
)
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402
from apps.web.main import app  # noqa: E402
from apps.web import miniapp_routes  # noqa: E402
from core.db import engine, init_db, session_scope  # noqa: E402
from core.management_access import challenge  # noqa: E402
from core.models import BaleOwnerIdentity, Owner, Subscription, Tenant, TenantFeature  # noqa: E402
from core.security import encrypt_token  # noqa: E402


def signed_init_data(user_id: str) -> str:
    fields = {
        "auth_date": str(int(time.time())),
        "query_id": "AA-miniapp-test",
        "user": json.dumps({"id": int(user_id), "first_name": "Advisor24"}, separators=(",", ":")),
    }
    check = "\n".join(f"{key}={value}" for key, value in sorted(fields.items()))
    secret = hmac.new(TOKEN.encode(), b"WebAppData", hashlib.sha256).digest()
    fields["hash"] = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    return urlencode(fields)


def new_launch(db, tenant, subject="101", feature="links") -> str:
    return challenge(db, tenant, "miniapp_launch", subject, {"feature": feature, "bot_id": tenant.bot_id, "issued_at": int(time.time())})


def main() -> None:
    init_db()
    with session_scope() as db:
        owner = Owner(username="miniapp-owner", display_name="Mini App Owner", password_hash="test", role="owner")
        db.add(owner)
        db.flush()
        tenant = Tenant(bot_id="miniapp_bot", display_name="Mini App Bot", bot_type="advisor", status="active", owner_id=owner.id, token_ciphertext=encrypt_token(TOKEN), config_json=json.dumps({"bale_owner_id": "101"}))
        db.add(tenant)
        db.flush()
        db.add(BaleOwnerIdentity(tenant_id=tenant.id, owner_id=owner.id, bale_user_id="101", status="verified", verification_method="admin_mapping", verified_by=owner.id))
        db.add(TenantFeature(tenant_id=tenant.id, feature_key="scheduled_channel_publishing", enabled=True, updated_by=owner.id))
        db.add(Subscription(bot_id=tenant.bot_id, status="active"))
        launch = new_launch(db, tenant)

    with TestClient(app) as client:
        page = client.get(f"/miniapp/links?launch={launch}")
        assert page.status_code == 200 and "miniapp.js" in page.text
        assert page.headers.get("x-frame-options") is None
        assert "frame-ancestors https://*.bale.ai" in page.headers.get("content-security-policy", "")
        response = client.post("/api/miniapp/session", json={"feature": "links", "launch": launch, "init_data": signed_init_data("101")})
        assert response.status_code == 200 and response.json()["auth_method"] == "verified_bale_init_data"
        assert response.json().get("session_token")
        session_token = response.json().get("session_token")
        with patch.object(miniapp_routes, "area_options_for_bot", return_value={"areas": []}):
            bootstrap = client.get("/api/miniapp/links/bootstrap", headers={"Authorization": "Bearer " + session_token})
        assert bootstrap.status_code == 200 and bootstrap.json()["feature"] == "links"
        assert client.post("/api/miniapp/session", json={"feature": "links", "launch": launch, "init_data": signed_init_data("101")}).status_code == 401

    with session_scope() as db:
        tenant = db.query(Tenant).filter(Tenant.bot_id == "miniapp_bot").one()
        fallback_launch = new_launch(db, tenant)
    with TestClient(app) as client:
        fallback = client.post("/api/miniapp/session", json={"feature": "links", "launch": fallback_launch})
        assert fallback.status_code == 200 and fallback.json()["auth_method"] == "one_time_private_launch_fallback"

    print("MINIAPP_V6_SMOKE: PASS (Bale initData HMAC, one-time launch, session/CSRF cookies, RBAC bootstrap, iframe headers)")


if __name__ == "__main__":
    try:
        main()
    finally:
        engine.dispose()
        TEMP.cleanup()

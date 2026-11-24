"""Mocked panel/API checks for verified recipient management."""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

_tmp = tempfile.TemporaryDirectory(prefix="advisor24-recipient-api-")
os.environ["DATABASE_URL"] = f"sqlite:///{(Path(_tmp.name) / 'panel.sqlite').as_posix()}"
os.environ["TOKEN_ENCRYPTION_KEY"] = Fernet.generate_key().decode()
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import apps.web.main as web  # noqa: E402
from core.db import engine, init_db, session_scope  # noqa: E402
from core.models import BotUser, Owner, ReporterBot, Tenant  # noqa: E402
from core.security import encrypt_token, hash_password  # noqa: E402


class FakeMetadataClient:
    async def get_chat(self, chat_id):
        chat_id = str(chat_id)
        if chat_id == "10":
            return SimpleNamespace(type="private", first_name="Staff", last_name="User", title=None, username=None)
        if chat_id == "-20":
            return SimpleNamespace(type="group", title="Sales")
        raise RuntimeError("unknown chat")

    async def get_chat_member(self, _chat_id, _user_id):
        return SimpleNamespace(status="administrator", can_post_messages=True)

    async def aclose(self):
        return None


def main() -> None:
    init_db()
    with session_scope() as db:
        admin = Owner(username="recipient-api-admin", display_name="Admin", password_hash=hash_password("password"), role="superadmin")
        db.add(admin); db.flush()
        tenant = Tenant(bot_id="recipient_api_bot", display_name="API bot", bot_type="advisor", status="active", owner_id=admin.id, config_json="{}")
        db.add(tenant); db.flush()
        db.add(BotUser(bot_id=tenant.bot_id, bale_user_id="101", chat_id="10", first_name="Staff", last_name="User"))
        db.add(ReporterBot(singleton_key="central", bale_bot_id="999", token_ciphertext=encrypt_token("secret"), status="active", connection_status="verified"))
    web.default_client_factory = lambda _token: FakeMetadataClient()
    with TestClient(web.app) as client:
        assert client.get("/api/admin/bots/recipient_api_bot/report-recipients").status_code == 401
        assert client.post("/api/login", json={"username": "recipient-api-admin", "password": "password"}).status_code == 200
        client.get("/admin/bots/recipient_api_bot")
        csrf = client.cookies.get(web.CSRF_COOKIE)
        assert csrf
        private = client.post("/api/admin/bots/recipient_api_bot/report-recipients", json={
            "csrf_token": csrf, "destination_type": "private_user", "chat_id": "10", "bale_user_id": "101",
            "display_name": "Staff", "consultation_enabled": True, "visit_enabled": False,
        })
        assert private.status_code == 200
        group = client.post("/api/admin/bots/recipient_api_bot/report-recipients", json={
            "csrf_token": csrf, "destination_type": "group", "chat_id": "-20", "display_name": "Sales",
        })
        assert group.status_code == 200
        duplicate = client.post("/api/admin/bots/recipient_api_bot/report-recipients", json={
            "csrf_token": csrf, "destination_type": "group", "chat_id": "-20",
        })
        assert duplicate.status_code == 409
        invalid = client.post("/api/admin/bots/recipient_api_bot/report-recipients", json={
            "csrf_token": csrf, "destination_type": "channel", "chat_id": "-20",
        })
        assert invalid.status_code == 422
        rows = client.get("/api/admin/bots/recipient_api_bot/report-recipients").json()["recipients"]
        assert len(rows) == 2 and all(row["bale_chat_id"] != "10" for row in rows)
        assert client.post(f"/api/admin/bots/recipient_api_bot/report-recipients/{rows[0]['id']}/disable", json={"csrf_token": csrf}).status_code == 200
    print("REPORTER_RECIPIENT_API_SMOKE: PASS (auth, metadata verification, duplicate and type rejection, masking, disable)")


if __name__ == "__main__":
    try:
        main()
    finally:
        engine.dispose()
        _tmp.cleanup()

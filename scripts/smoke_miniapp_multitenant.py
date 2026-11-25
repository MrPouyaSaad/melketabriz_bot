"""No-network multi-tenant Mini App source-token and live revocation regressions."""
from __future__ import annotations

import hashlib
import hmac
import json
import time
from urllib.parse import parse_qs, urlencode, urlsplit
from unittest.mock import patch

from scripts import smoke_miniapp_v6 as fixture
from fastapi.testclient import TestClient
from core import miniapp, platform_admin
from core.app_logging import flush_database_logs
from core.db import engine, session_scope
from core.management_access import Actor, AccessDenied
from core.models import AdminAudit, AppLog, Owner, Tenant
from core.security import encrypt_token


def sign(token, user="909"):
    fields = {"auth_date": str(int(time.time())), "user": json.dumps({"id": int(user), "first_name": "Test"})}
    check = "\n".join(f"{k}={v}" for k, v in sorted(fields.items()))
    secret = hmac.new(token.encode(), b"WebAppData", hashlib.sha256).digest()
    fields["hash"] = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    return urlencode(fields)


def main():
    fixture.main()
    actor = Actor(bale_id="909")
    with session_scope() as db:
        source = db.query(Tenant).filter_by(bot_id="miniapp_bot").one()
        owner = db.query(Owner).filter_by(username="miniapp-owner").one()
        target = Tenant(bot_id="second_bot", display_name="Second", owner_id=owner.id,
                        status="active", token_ciphertext=encrypt_token("654321:target-only-test-token"))
        db.add(target)
        db.flush()
        # Operator-approved proof sequence is simulated; nothing is sent.
        enrollment = platform_admin.issue_enrollment(db, source_bot_id=source.bot_id,
            bale_user_id=actor.bale_id, operator="isolated-test", reason="regression")
        db.flush()
        receipt = platform_admin.prove_enrollment(db, source_bot_id=source.bot_id,
            bale_user_id=actor.bale_id, chat_id=actor.bale_id, chat_type="private", token=enrollment)
        db.flush()
        assert not platform_admin.is_platform_admin(db, actor)
        platform_admin.approve_enrollment(db, receipt=receipt, operator="isolated-test", reason="regression")
        db.flush()
        # Exercise central target != source too, so nested launches preserve
        # the messenger bot that signed initData instead of silently switching.
        central_url = miniapp.issue_launch(db, target, actor, "central", source_bot_id=source.bot_id)
        target_url = miniapp.issue_launch(db, target, actor, "links", source_bot_id=source.bot_id)
        try:
            miniapp.issue_launch(db, target, Actor(bale_id="101"), "links", source_bot_id=source.bot_id)
        except AccessDenied:
            pass
        else:
            raise AssertionError("Ordinary owner must not launch through another bot")
    token = lambda url: parse_qs(urlsplit(url).query)["launch"][0]
    with TestClient(fixture.app) as client:
        assert client.get("/miniapp/central").status_code == 200
        wrong = client.post("/api/miniapp/session", json={"feature": "links", "launch": token(target_url),
            "init_data": sign("654321:target-only-test-token")})
        assert wrong.status_code == 401, "Target token must not verify a source-bot launch"
        assert flush_database_logs(), "Mini App auth diagnostic was not persisted before inspection"
        with session_scope() as db:
            diagnostic = db.query(AppLog).filter_by(category="miniapp.auth").order_by(AppLog.id.desc()).first()
            assert diagnostic and "init_data_invalid_signature" in diagnostic.message
        correct = client.post("/api/miniapp/session", json={"feature": "links", "launch": token(target_url),
            "init_data": sign(fixture.TOKEN)})
        assert correct.status_code == 200
        with patch.object(fixture.miniapp_routes, "area_options_for_bot", return_value={"areas": []}):
            bootstrap = client.get("/api/miniapp/links/bootstrap")
        assert bootstrap.status_code == 200 and bootstrap.json()["bot_id"] == "second_bot"
        # Central session is distinct and cannot be obtained with a feature cookie.
        assert client.get("/api/miniapp/central/bots").status_code == 401
        assert client.post("/api/miniapp/session", json={"feature": "central", "launch": token(central_url),
            "init_data": sign(fixture.TOKEN)}).status_code == 200
        inventory = client.get("/api/miniapp/central/bots")
        assert inventory.status_code == 200
        assert {x["bot_id"] for x in inventory.json()["items"]} == {"miniapp_bot", "second_bot"}
        assert client.post("/api/miniapp/central/tenant/second_bot/action",
                           json={"operation": "settings.save"}).status_code == 403
        assert client.get("/api/miniapp/central/tenant/not_registered").status_code == 403
        child = client.post("/api/miniapp/central/tenant/second_bot/launch", json={
            "feature": "links", "csrf_token": client.cookies.get(miniapp.CSRF_COOKIE)})
        assert child.status_code == 200
        assert client.post("/api/miniapp/session", json={"feature": "links", "launch": token(child.json()["url"]),
            "init_data": sign(fixture.TOKEN)}).status_code == 200
        assert client.get("/api/miniapp/central/bots").status_code == 200, "Child launch must preserve central session"
        with session_scope() as db:
            platform_admin.revoke(db, bale_user_id=actor.bale_id, operator="isolated-test", reason="revocation")
        assert client.get("/api/miniapp/central/bots").status_code == 403
        with patch.object(fixture.miniapp_routes, "area_options_for_bot", return_value={"areas": []}):
            assert client.get("/api/miniapp/links/bootstrap").status_code == 403
    with session_scope() as db:
        assert db.query(AdminAudit).filter(AdminAudit.action == "management.miniapp.session_established").count() >= 2
    for url in ("http://localhost:8000", "https://127.0.0.1", "https://10.0.0.2", "https://host.local", "https://user:password@example.com"):
        assert not miniapp.is_bale_web_app_url(url)
    assert miniapp.is_bale_web_app_url("https://miniapp.example.com")
    print("MINIAPP_MULTITENANT: PASS (source HMAC, target binding, live revocation, central CSRF, no outbound)")


if __name__ == "__main__":
    try:
        main()
    finally:
        engine.dispose()
        fixture.TEMP.cleanup()

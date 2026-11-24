"""Central API security checks: isolated temporary database, no Bale/network IO."""
from __future__ import annotations

import json
import atexit
import os
from pathlib import Path
import sys
import tempfile
import time
import socket
from http.cookies import SimpleCookie
from types import SimpleNamespace
from unittest.mock import patch

TEMP = tempfile.TemporaryDirectory(prefix="central-miniapp-")
ROOT = Path(__file__).resolve().parents[1]
os.environ.update(DATABASE_URL=f"sqlite:///{Path(TEMP.name).as_posix()}/test.db",
                  APP_SECRET_KEY="central-test-only", TOKEN_ENCRYPTION_KEY="",
                  APP_BASE_URL="http://testserver", MINIAPP_BASE_URL="http://testserver",
                  BOT_DATA_DIR=TEMP.name, ADVISOR24_PUBLISHING_DRY_RUN="1")
sys.path.insert(0, str(ROOT))

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from apps.web.platform_miniapp_routes import register_platform_miniapp_routes
from apps.web import miniapp_routes
from core import miniapp, platform_admin
from core.db import Base, engine, session_scope
from core.models import AppLog, Tenant
atexit.register(engine.dispose)


def https_cookie_checks():
    """Exercise the real response adapter; mock only launch redemption here."""
    app = FastAPI()
    miniapp_routes.register_miniapp_routes(app, SimpleNamespace(
        TEMPLATES=None, MINIAPP_BASE_URL="https://testserver"))
    with TestClient(app, base_url="https://testserver") as client:
        for feature in ("central", "links", "publishing"):
            identity = miniapp.MiniAppIdentity("source", "901", feature, int(time.time()) + 300)
            with patch.object(miniapp_routes, "redeem_launch", return_value=(identity, "test_verified")):
                response = client.post("/api/miniapp/session", json={"feature":feature, "launch":"test-only"})
            assert response.status_code == 200, response.text
            cookies = SimpleCookie()
            for header in response.headers.get_list("set-cookie"):
                cookies.load(header)
            expected = miniapp.CENTRAL_SESSION_COOKIE if feature == "central" else miniapp.SESSION_COOKIE
            other = miniapp.SESSION_COOKIE if feature == "central" else miniapp.CENTRAL_SESSION_COOKIE
            assert set(cookies) == {expected, miniapp.CSRF_COOKIE}
            session = cookies[expected]
            assert session["secure"] and session["httponly"]
            assert session["samesite"].lower() == "none" and session["path"] == "/"
            csrf = cookies[miniapp.CSRF_COOKIE]
            assert csrf["secure"] and not csrf["httponly"]
            assert csrf["samesite"].lower() == "none" and csrf["path"] == "/"
            assert other not in cookies
            if feature != "central":
                # A tenant session must leave the independent central cookie intact.
                assert miniapp.CENTRAL_SESSION_COOKIE in client.cookies


def main():
    # Only a freshly allocated temporary SQLite database is initialized.
    Base.metadata.create_all(engine)
    with session_scope() as db:
        db.add_all([Tenant(bot_id="source", display_name="Source", status="active", token_ciphertext="test"),
                    Tenant(bot_id="other", display_name="Other", status="active", config_json='{"advisor_name":"Original"}'),
                    Tenant(bot_id="reporter", display_name="Reporter", bot_type="reporter", status="active")])
        db.add_all([AppLog(bot_id="other", level="ERROR", category="test", message="token=private-token phone 09123456789", technical_detail="init_data=private-init-data"),
                    AppLog(bot_id="source", level="INFO", category="test", message="source-private-entry")])
    with session_scope() as db:
        token = platform_admin.issue_enrollment(db, source_bot_id="source", bale_user_id="901", operator="test", reason="isolated test")
    with session_scope() as db:
        receipt = platform_admin.prove_enrollment(db, source_bot_id="source", bale_user_id="901", chat_id="901", chat_type="private", token=token)
    with session_scope() as db:
        platform_admin.approve_enrollment(db, receipt=receipt, operator="test", reason="isolated test")
    app = FastAPI()
    register_platform_miniapp_routes(app, None)
    client = TestClient(app)
    client.__enter__()
    def login(user="901", feature="central"):
        client.cookies.clear()
        cookie = miniapp.CENTRAL_SESSION_COOKIE if feature == "central" else miniapp.SESSION_COOKIE
        client.cookies.set(cookie, miniapp.issue_session(miniapp.MiniAppIdentity("source", user, feature, int(time.time()) + 300)))
        csrf = miniapp.csrf_token()
        client.cookies.set(miniapp.CSRF_COOKIE, csrf)
        return csrf
    original_connect = socket.socket.connect
    def local_only(sock, address):
        # Windows asyncio creates a loopback socketpair for its own event loop.
        if isinstance(address, tuple) and address[0] in {'127.0.0.1', '::1'}:
            return original_connect(sock, address)
        raise AssertionError('External IO forbidden')
    with patch("socket.socket.connect", local_only):
        https_cookie_checks()
        assert client.get('/api/miniapp/central/bots').status_code == 401
        csrf = login()
        inventory = client.get('/api/miniapp/central/bots?page_size=1').json()
        assert inventory['total'] == 2 and inventory['pages'] == 2
        assert len(inventory['items']) == 1
        assert client.get('/api/miniapp/central/bots?q=Other').json()['items'][0]['bot_id'] == 'other'
        response = client.get('/api/miniapp/central/tenant/other')
        assert response.status_code == 200, response.text
        assert response.headers['cache-control'] == 'no-store'
        assert {'admins','destinations','jobs','links','analytics','requests','settings'} <= response.json().keys()
        assert 'token_ciphertext' not in response.text
        logs = client.get('/api/miniapp/central/tenant/other/logs?q=phone&page_size=1')
        assert logs.status_code == 200 and logs.json()['total'] == 1
        assert 'private-token' not in logs.text and '09123456789' not in logs.text and 'private-init-data' not in logs.text
        assert 'source-private-entry' not in logs.text
        assert client.get('/api/miniapp/central/tenant/other/logs?page_size=51').status_code == 422
        for target in ('missing','reporter'):
            assert client.get(f'/api/miniapp/central/tenant/{target}/logs').status_code == 403
            assert client.get(f'/api/miniapp/central/tenant/{target}').status_code == 403
            assert client.post(f'/api/miniapp/central/tenant/{target}/action', json={'csrf_token':csrf,'operation':'settings.save','values':{'advisor_name':'Denied'}}).status_code == 403
            assert client.post(f'/api/miniapp/central/tenant/{target}/launch', json={'csrf_token':csrf,'feature':'links'}).status_code == 403
        payload = {'operation':'settings.save','values':{'advisor_name':'Changed'}}
        assert client.post('/api/miniapp/central/tenant/other/action', json=payload).status_code == 403
        payload.update(csrf_token=csrf, bot_id='source', tenant_id=1)
        assert client.post('/api/miniapp/central/tenant/other/action', json=payload).status_code == 200
        with session_scope() as db:
            rows = {t.bot_id:t for t in db.scalars(select(Tenant))}
            assert json.loads(rows['other'].config_json)['advisor_name'] == 'Changed'
            assert 'advisor_name' not in json.loads(rows['source'].config_json)
        with patch.object(miniapp, 'issue_launch', return_value='http://testserver/miniapp/links?launch=test') as issue:
            assert client.post('/api/miniapp/central/tenant/other/launch', json={'csrf_token':csrf,'feature':'links'}).status_code == 200
            assert issue.call_args.args[1].bot_id == 'other'
            assert issue.call_args.kwargs['source_bot_id'] == 'source'
        assert client.post('/api/miniapp/central/tenant/other/launch', json={'csrf_token':csrf,'feature':'central'}).status_code == 422
        assert client.post('/api/miniapp/central/tenant/other/action', content='[]', headers={'content-type':'application/json'}).status_code == 422
        assert client.post('/api/miniapp/central/tenant/other/action', content='x'*256001).status_code == 413
        login('902')
        assert client.get('/api/miniapp/central/tenant/other/logs').status_code == 403
        assert client.get('/api/miniapp/central/bots').status_code == 403
        assert client.get('/api/miniapp/central/tenant/other').status_code == 403
        login(feature='links')
        assert client.get('/api/miniapp/central/bots').status_code == 401
        csrf = login()
        with session_scope() as db:
            platform_admin.revoke(db, bale_user_id='901', operator='test', reason='revocation test')
        assert client.get('/api/miniapp/central/bots').status_code == 403
        assert client.get('/api/miniapp/central/tenant/other').status_code == 403
        assert client.get('/api/miniapp/central/tenant/other/logs').status_code == 403
        assert client.post('/api/miniapp/central/tenant/other/action', json={'csrf_token':csrf,**payload}).status_code == 403
        assert client.post('/api/miniapp/central/tenant/other/launch', json={'csrf_token':csrf,'feature':'links'}).status_code == 403
    print('CENTRAL_API PASS: HTTPS Secure/HttpOnly/SameSite=None session cookies, readable Secure CSRF, separate central cookie; registry/search/pagination, seven modules, explicit target, unknown/unauthorized/revoked targets, CSRF, source-bound launch, tenant-scoped/redacted logs; no external network')
    client.__exit__(None, None, None)
    client.close()
    engine.dispose()
    TEMP.cleanup()


if __name__ == '__main__':
    main()

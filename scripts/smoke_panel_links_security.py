"""Panel V2 security and link integration; temporary SQLite and no network."""
from pathlib import Path
import hashlib
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

TEMP = tempfile.TemporaryDirectory(prefix="advisor-panel-security-")
DATA = Path(TEMP.name)
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
os.environ.update(DATABASE_URL=f"sqlite:///{(DATA/'test.db').as_posix()}", APP_SECRET_KEY="panel-tests-only",
    APP_BASE_URL="http://testserver", BOT_DATA_DIR=str(DATA), BOT_CONFIG_PATH=str(DATA/'config.json'), ADMIN_LOGIN_PATH="/login")
from fastapi.testclient import TestClient
from sqlalchemy import select
from core.db import init_db, engine, session_scope
from core.models import Owner, PanelSession, Tenant, BaleBotIdentity, BotSearchLink
from core.security import hash_password, issue_session, read_session, issue_csrf
from core.settings import SESSION_COOKIE, CSRF_COOKIE, SESSION_TTL_SECONDS, REMEMBER_SESSION_TTL_SECONDS
from core import search_link_cache as cache
from apps.web import main as web


class PanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        init_db(); cache.BASE_DIR = DATA
        with session_scope() as db:
            a = Owner(username="owner_a",password_hash=hash_password("test-password"),role="owner")
            b = Owner(username="owner_b",password_hash=hash_password("test-password"),role="owner")
            admin = Owner(username="admin",password_hash=hash_password("test-password"),role="superadmin")
            db.add_all([a,b,admin]); db.flush()
            cls.a,cls.b,cls.admin = a.id,b.id,admin.id
            for name,owner in (("bot_a",a.id),("bot_b",b.id)):
                tenant=Tenant(bot_id=name,display_name="بات مجاز",owner_id=owner,bot_type="advisor",environment="test")
                db.add(tenant);db.flush()
                db.add(BaleBotIdentity(tenant_id=tenant.id,bale_bot_id=name,username=name))

    def setUp(self):
        self.guard=patch("requests.sessions.Session.request",side_effect=AssertionError("network forbidden"));self.guard.start();self.addCleanup(self.guard.stop)
        self.status=patch.object(web,"link_status",return_value={"status":"ready","missing_codes":["999"],"result_count":2});self.status.start();self.addCleanup(self.status.stop)
        self.client=TestClient(web.app);self.addCleanup(self.client.close)

    def login(self,owner="owner_a",remember=False):
        response=self.client.post("/api/login",json={"username":owner,"password":"test-password","remember_me":remember})
        self.assertEqual(response.status_code,200)
        return response,self.client.cookies.get(SESSION_COOKIE)

    def payload(self,**kwargs):
        return {"csrf_token":self.client.cookies.get(CSRF_COOKIE),"title":"منتخب","mode":"codes","codes":["۱۲۳، 456\n۱۲۳ 999"],**kwargs}

    def test_01_normal_vs_persistent_cookie_lifetimes(self):
        normal,old=self.login()
        cookie=next(x for x in normal.headers.get_list("set-cookie") if x.startswith(SESSION_COOKIE+'='))
        self.assertIn("HttpOnly",cookie);self.assertIn("SameSite=lax",cookie);self.assertNotIn("Max-Age",cookie)
        self.assertFalse(read_session(old)["persistent"])
        persistent,new=self.login(remember=True)
        self.assertIsNone(read_session(old));self.assertNotEqual(old,new)
        self.assertIn(f"Max-Age={REMEMBER_SESSION_TTL_SECONDS}",persistent.headers["set-cookie"])
        self.assertGreater(REMEMBER_SESSION_TTL_SECONDS,SESSION_TTL_SECONDS)
        self.assertTrue(read_session(new)["persistent"])
        with session_scope() as db:
            self.assertIsNotNone(db.get(PanelSession,hashlib.sha256(new.encode()).hexdigest()))
            self.assertIsNone(db.get(PanelSession,new))

    def test_02_logout_revocation_and_replay(self):
        _,token=self.login(remember=True)
        self.assertEqual(self.client.post("/api/logout").status_code,403)
        self.assertEqual(self.client.post("/api/logout",headers={"X-CSRF-Token":self.client.cookies.get(CSRF_COOKIE)}).status_code,200)
        self.assertIsNone(read_session(token))
        self.client.cookies.set(SESSION_COOKIE,token)
        self.assertEqual(self.client.get("/api/me").status_code,401)

    def test_03_password_change_and_suspend_reactivate_revoke(self):
        for field in ("password_hash","is_active"):
            token=issue_session(self.b,"owner",3600,persistent=True)
            with session_scope() as db:
                owner=db.get(Owner,self.b);old=getattr(owner,field)
                setattr(owner,field,hash_password("changed-password") if field=="password_hash" else False)
            with session_scope() as db:setattr(db.get(Owner,self.b),field,old)
            self.assertIsNone(read_session(token))

    def test_04_expired_tampered_and_legacy_sessions_rejected(self):
        token=issue_session(self.b,"owner",1)
        with session_scope() as db:
            row=db.get(PanelSession,hashlib.sha256(token.encode()).hexdigest());row.expires_at=datetime.now(timezone.utc)-timedelta(seconds=1)
        self.assertIsNone(read_session(token));self.assertIsNone(read_session(token+'x'));self.assertIsNone(read_session('legacy.signature'))

    def test_05_native_login_csrf_autocomplete_and_redirect(self):
        response=self.client.get("/login")
        self.assertIn('autocomplete="username"',response.text);self.assertIn('autocomplete="current-password"',response.text)
        self.assertIn('name="remember_me"',response.text)
        data={"username":"owner_a","password":"test-password","remember_me":"true","csrf_token":self.client.cookies.get(CSRF_COOKIE)}
        response=self.client.post("/login",data=data,follow_redirects=False)
        self.assertEqual(response.status_code,303);self.assertEqual(response.headers["location"],"/panel")
        self.assertEqual(self.client.post("/login",data={"username":"owner_a","password":"test-password"}).status_code,403)

    def test_06_cross_origin_login_logout_rejected(self):
        self.assertEqual(self.client.post("/api/login",json={"username":"owner_a","password":"test-password"},headers={"Origin":"https://evil.invalid"}).status_code,403)
        self.assertEqual(self.client.post("/api/logout",headers={"Sec-Fetch-Site":"cross-site"}).status_code,403)

    def test_07_owner_links_tenant_isolation_and_bale_destination(self):
        self.login()
        response=self.client.post("/api/panel/bots/bot_a/search-links",json=self.payload())
        self.assertEqual(response.status_code,200,response.text)
        row=response.json()["link"]
        self.assertTrue(row["url"].startswith("https://ble.ir/bot_a?start="));self.assertNotIn("advisor24.ir",row["url"])
        self.assertEqual(row["filters"]["codes"],["123","456","999"])
        self.assertEqual(row["preparation"]["missing_codes"],["999"])
        self.assertEqual(self.client.get("/api/panel/bots/bot_b/search-links").status_code,403)
        self.assertEqual(self.client.post("/api/panel/bots/bot_b/search-links",json=self.payload()).status_code,403)
        self.assertEqual(self.client.get("/panel/link-builder?bot_id=bot_b").status_code,403)
        self.assertEqual(self.client.get("/api/admin/bots/bot_a/search-links?mode=codes").status_code,403)
        self.assertEqual(self.client.put(f"/api/panel/bots/bot_b/search-links/{row['short_id']}",json=self.payload()).status_code,403)

    def test_08_validation_and_csrf_and_body_bound(self):
        self.login()
        url="/api/panel/bots/bot_a/search-links"
        for payload in (self.payload(codes=["abc"]),self.payload(codes=[]),self.payload(codes=[str(i) for i in range(5001)])):
            self.assertEqual(self.client.post(url,json=payload).status_code,422)
        self.assertEqual(self.client.post(url,json=self.payload(csrf_token="bad")).status_code,403)
        self.assertEqual(self.client.post(url,content='x'*262145).status_code,413)
        self.assertEqual(self.client.post(url,json=[]).status_code,422)

    def test_09_cache_compatibility_on_edit_and_actions(self):
        self.login()
        url="/api/panel/bots/bot_a/search-links"
        result=self.client.post(url,json=self.payload()).json()["link"]
        with patch.object(web,"mark_link_preparing") as mark:
            result2=self.client.put(url+'/'+result["short_id"],json=self.payload(title="ویرایش عنوان")).json()["link"]
        mark.assert_not_called();self.assertEqual(result["url"],result2["url"])
        self.assertEqual(self.client.post(url+'/'+result["short_id"]+'/retry',json={"csrf_token":self.client.cookies.get(CSRF_COOKIE)}).status_code,200)
        self.assertEqual(self.client.post(url+'/'+result["short_id"]+'/deactivate',json={"csrf_token":self.client.cookies.get(CSRF_COOKIE)}).status_code,200)

    def test_10_private_page_no_credentials_and_bot_choices(self):
        self.assertEqual(self.client.get('/panel/link-builder').status_code,401)
        self.login();page=self.client.get('/panel/link-builder')
        self.assertEqual(page.status_code,200);self.assertIn('bot_a',page.text);self.assertNotIn('value="bot_b"',page.text)
        self.assertIn('no-store',page.headers['cache-control'])
        self.assertNotIn('test-password',page.text);self.assertNotIn('password_hash',page.text)
        self.assertEqual(web._bale_search_link('evil.invalid/?x','abc'),'')

    def test_11_https_cookie_attributes_fixed_redirect_and_hsts(self):
        with patch.object(web,"APP_BASE_URL","https://advisor24.ir"):
            response=self.client.post('/api/login',json={"username":"owner_a","password":"test-password"},follow_redirects=False)
            self.assertEqual(response.status_code,307)
            self.assertEqual(response.headers['location'],'https://advisor24.ir/api/login')
            with TestClient(web.app,base_url='https://testserver') as secure:
                response=secure.post('/api/login',json={"username":"owner_a","password":"test-password","remember_me":True})
                self.assertEqual(response.status_code,200)
                self.assertIn('Secure',response.headers['set-cookie']);self.assertIn('HttpOnly',response.headers['set-cookie'])
                self.assertIn('strict-transport-security',response.headers)
        self.assertEqual(self.client.get('/login',headers={'Host':'evil.invalid'}).status_code,400)

    def test_12_issue_in_owner_transaction_and_additive_migration(self):
        with session_scope() as db:
            owner=Owner(username='transaction-owner',password_hash='test-only',role='owner')
            db.add(owner);db.flush()
            token=issue_session(owner.id,'superadmin',600,db=db)
        self.assertEqual(read_session(token)['role'],'owner')
        PanelSession.__table__.create(engine,checkfirst=True)
        PanelSession.__table__.create(engine,checkfirst=True)
        self.assertIsNotNone(read_session(token))

    def test_13_empty_title_expiry_and_public_error_redaction(self):
        self.login();url='/api/panel/bots/bot_a/search-links'
        self.assertEqual(self.client.post(url,json=self.payload(title=' ')).status_code,422)
        self.assertEqual(self.client.post(url,json=self.payload(expires_at='2020-01-01T00:00:00Z')).status_code,422)
        with patch.object(web,'link_status',return_value={'status':'error','error':'secret-internal-source-token'}):
            response=self.client.post(url,json=self.payload())
        self.assertEqual(response.status_code,200)
        self.assertNotIn('secret-internal-source-token',response.text)

    def test_14_login_validation_never_echoes_password(self):
        password='raw-password-must-not-echo-'*20
        response=self.client.post('/api/login',json={'username':'owner_a','password':password})
        self.assertEqual(response.status_code,422);self.assertNotIn(password,response.text)
        self.assertEqual(self.client.post('/api/login',content='x'*16385).status_code,413)

    @classmethod
    def tearDownClass(cls):engine.dispose();TEMP.cleanup()


if __name__=='__main__': unittest.main(verbosity=2)

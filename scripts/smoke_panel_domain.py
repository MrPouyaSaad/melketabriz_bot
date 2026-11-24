"""HTTPS panel-origin checks with TestClient, never contacting the real domain."""
from pathlib import Path
import os
import sys
import tempfile
from unittest.mock import patch

TEMP=tempfile.TemporaryDirectory(prefix='advisor24-domain-test-')
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
os.environ.update(APP_BASE_URL='https://advisor24.ir',DATABASE_URL=f"sqlite:///{(Path(TEMP.name)/'test.db').as_posix()}",
    APP_SECRET_KEY='domain-test-only',ADMIN_LOGIN_PATH='/login',PANEL_TRUSTED_HOSTS='advisor24.ir,www.advisor24.ir')
from fastapi.testclient import TestClient
from core.db import init_db,session_scope,engine
from core.models import Owner
from core.security import hash_password
from apps.web import main as web

def main():
    init_db()
    with session_scope() as db:db.add(Owner(username='domain-test',password_hash=hash_password('test-password'),role='superadmin'))
    with patch('requests.sessions.Session.request',side_effect=AssertionError('external network forbidden')), TestClient(web.app,base_url='https://advisor24.ir') as client:
        response=client.get('/login?next=https://evil.invalid')
        assert response.status_code==200 and 'Secure' in response.headers['set-cookie']
        assert client.get('/static/css/link-builder.css').status_code==200
        assert client.get('/login',headers={'Host':'evil.invalid'}).status_code==400
        assert client.get('/login',headers={'Host':'www.advisor24.ir'}).status_code==200
        response=client.post('/login?next=https://evil.invalid',data={'username':'domain-test','password':'test-password','csrf_token':client.cookies.get(web.CSRF_COOKIE),'remember_me':'true'},follow_redirects=False)
        assert response.status_code==303 and response.headers['location']=='/dashboard'
        assert 'HttpOnly' in response.headers['set-cookie'] and 'Secure' in response.headers['set-cookie']
        assert 'strict-transport-security' in response.headers
        assert web._bale_search_link('actual_advisor_bot','Abc-123')=='https://ble.ir/actual_advisor_bot?start=Abc-123'
    with TestClient(web.app,base_url='http://advisor24.ir') as client:
        response=client.get('/panel/link-builder?bot_id=one',follow_redirects=False)
        assert response.status_code==307 and response.headers['location']=='https://advisor24.ir/panel/link-builder?bot_id=one'
        response=client.get('/login',headers={'X-Forwarded-Proto':'https'},follow_redirects=False)
        assert response.status_code==307
    engine.dispose();TEMP.cleanup()
    print('PANEL_DOMAIN PASS secure-cookie/HSTS/trusted-host/static/fixed-redirect/no-open-redirect/Bale-separation')

if __name__=='__main__':main()

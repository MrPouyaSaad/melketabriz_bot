"""Owner picker/contact recovery acceptance; isolated DB, no real Bale sends.

Representative historical files are read into a temporary import directory;
assertions on them print counts/booleans only, never contact values.
"""
from __future__ import annotations
import asyncio
import hashlib
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

import smoke_stage5_access as fixture
from fastapi.testclient import TestClient
from sqlalchemy import delete, func, select
from core.db import engine, session_scope
from core.models import AdminAudit, BaleBotIdentity, BotUser, CentralUser, Lead, Order, Tenant
from core.security import issue_csrf
from core.user_directory import backfill_users, contact_coverage_summary, list_unmatched_contacts, list_users, normalize_mobile, owner_candidates
from bot import owner_features, user_registry
import apps.web.main as web


def client_login(client, owner=False):
    response = client.post('/api/login', json={"username": "stage5-owner" if owner else "stage5-admin",
                                              "password": "stage5-owner-password" if owner else "stage5-demo-password"})
    assert response.status_code == 200
    csrf = issue_csrf(); client.cookies.set(web.CSRF_COOKIE, csrf)
    return csrf


def start_user(uid=707, chat=9707):
    import bot.handler as handler
    msg = SimpleNamespace(text='/start', chat_id=chat, message_id=707,
                          from_user=SimpleNamespace(id=uid, first_name="مالک نمونه", last_name="", username="contact_demo"))
    with patch.object(handler.flow_start, "send_text", new_callable=AsyncMock):
        asyncio.run(handler.handle_message(msg, update_key='contact-start-' + str(uid)))


class OwnerContacts(unittest.TestCase):
    def setUp(self):
        os.environ['BOT_RUNTIME_ID'] = 'audit_a'

    def test_01_start_owner_picker_and_mapping(self):
        start_user()
        with TestClient(web.app) as client:
            csrf = client_login(client)
            data = client.get('/api/admin/bots/audit_a/owner-candidates?q=707').json()
            self.assertEqual(data['total'], 1)
            user = data['users'][0]
            self.assertEqual((user['bale_user_id'], user['chat_id']), ('707', '9707'))
            path = '/api/admin/bots/audit_a/owner-identity'
            response = client.post(path, data={"bale_user_id": '۷۰۷', "bale_chat_id": '۹۷۰۷', "csrf_token": csrf}, follow_redirects=False)
            self.assertEqual(response.status_code, 303)
            owner_features.set_current_user('707')
            self.assertEqual(len(fixture.labels()), 7)
            owner_features.set_current_user('303')
            self.assertEqual(len(fixture.labels()), 5)
            self.assertEqual(client.post(path, data={"bale_user_id": '9707', "csrf_token": csrf}, follow_redirects=False).status_code, 409)
            self.assertEqual(client.post(path, data={"bale_user_id": '202', "csrf_token": csrf}, follow_redirects=False).status_code, 409)
            self.assertEqual(client.post(path, data={"bale_user_id": '707', "csrf_token": 'bad'}, follow_redirects=False).status_code, 403)
            self.assertEqual(client.post(path, data={"bale_user_id": '101', "csrf_token": csrf}, follow_redirects=False).status_code, 303)

    def test_02_existing_phone_sources_search_and_no_overwrite(self):
        with session_scope() as db:
            member = db.scalar(select(BotUser).where(BotUser.bot_id == 'audit_a', BotUser.bale_user_id == '303'))
            original = member.phone
            db.add(Lead(bot_id='audit_a', bale_user_id='303', lead_type='visit', source_key='preserve-existing', payload_json=json.dumps({'user_id':'303', 'phone':'09120000009'})))
        with session_scope() as db:
            backfill_users(db)
        user_registry.upsert_user(bot_id='audit_a', bale_user_id='303', phone='', phone_source='unverified')
        with session_scope() as db:
            member = db.scalar(select(BotUser).where(BotUser.bot_id == 'audit_a', BotUser.bale_user_id == '303'))
            self.assertTrue(member.phone == original)
        with TestClient(web.app) as client:
            client_login(client)
            self.assertGreater(client.get('/api/admin/users?q=09120000002').json()['total'], 0)
            self.assertIn('09120000002', client.get('/admin/users?q=303').text)
            self.assertIn('09120000002', client.get('/admin/users/303').text)

    def test_03_lead_backfill_idempotence_and_tenant_matching(self):
        user_registry.upsert_user(bot_id='audit_a', bale_user_id='808', chat_id='9808')
        with session_scope() as db:
            db.add_all([
                Lead(bot_id='audit_a', bale_user_id='808', lead_type='visit', source_key='recover-808', payload_json='{"user_id":"808","phone":"۰۹۱۲۰۰۰۰۰۰۸"}'),
                Lead(bot_id='audit_b', bale_user_id='808', lead_type='visit', source_key='other-bot-808', payload_json='{"user_id":"808","phone":"09120000009"}'),
                Lead(bot_id='audit_a', bale_user_id=None, lead_type='consult', source_key='unmatched', payload_json='{"name":"مالک نمونه","phone":"09120000007"}'),
                Lead(bot_id='audit_a', bale_user_id='808', lead_type='visit', source_key='conflict', payload_json='{"user_id":"909","phone":"09120000006"}'),
            ])
        with session_scope() as db:
            backfill_users(db); backfill_users(db)
            self.assertEqual(db.scalar(select(BotUser.phone).where(BotUser.bot_id=='audit_a', BotUser.bale_user_id=='808')), '09120000008')
            self.assertEqual(db.scalar(select(CentralUser.phone).where(CentralUser.bale_user_id=='808')), '09120000008')
            self.assertEqual(db.scalar(select(func.count()).select_from(CentralUser).where(CentralUser.bale_user_id=='808')), 1)
            self.assertGreaterEqual(list_unmatched_contacts(db)['total'], 3)
            self.assertEqual(list_unmatched_contacts(db, q='09120000007')['total'], 1)
            self.assertIsNone(db.scalar(select(BotUser).where(BotUser.bot_id=='audit_b', BotUser.bale_user_id=='808')))

    def test_04_representative_existing_files_remain_unmatched(self):
        from core.migration import apply_migration
        source = fixture.ROOT
        copies = fixture.DATA / 'historical-copy'; copies.mkdir()
        hashes = {}
        for name in ('users.jsonl', 'leads.jsonl'):
            data = (source / name).read_bytes()
            hashes[name] = hashlib.sha256(data).digest()
            (copies / name).write_bytes(data)
        with session_scope() as db:
            tenant = Tenant(bot_id='tenant_001', display_name='Historical import test', config_json='{"execution_mode":"external"}')
            db.add(tenant); db.flush()
            db.add(BaleBotIdentity(tenant_id=tenant.id, bale_bot_id='fixture-legacy-identity', username='fixture_legacy'))
        first = apply_migration(copies)
        second = apply_migration(copies)
        raw_leads = [json.loads(line) for line in (copies / 'leads.jsonl').read_text(encoding='utf-8-sig').splitlines() if line.strip()]
        lacking_ids = sum(bool(row.get('phone')) and not row.get('user_id') for row in raw_leads)
        with session_scope() as db:
            contacts = list_unmatched_contacts(db, bot_id='tenant_001')
            self.assertEqual(contacts['total'], lacking_ids)
            self.assertEqual(db.scalar(select(func.count()).select_from(BotUser).where(BotUser.bot_id=='tenant_001', BotUser.phone.is_not(None))), 0)
            self.assertEqual(second['inserted'], {'users':0,'events':0,'leads':0})
        with TestClient(web.app) as client:
            client_login(client)
            response = client.get('/admin/users?view=contacts&bot_id=tenant_001')
            self.assertEqual(response.status_code, 200)
            # Values are checked in memory, never logged or captured in screenshots.
            self.assertTrue(any(str(row.get('phone')) in response.text for row in raw_leads if row.get('phone')))
        for name, digest in hashes.items():
            self.assertTrue(hashlib.sha256((source / name).read_bytes()).digest() == digest)
        print('EXISTING_RECORDS: historical contact rows preserved without guessing identity; original files unchanged')

    def test_05_api_pages_and_sensitive_access(self):
        paths = ('/admin/users', '/admin/users?view=contacts', '/api/admin/users?view=contacts',
                 '/api/admin/bots/audit_a/owner-candidates', '/admin/bots/audit_a')
        with TestClient(web.app) as client:
            for path in paths:
                self.assertEqual(client.get(path).status_code, 401)
            client_login(client, owner=True)
            for path in paths:
                self.assertEqual(client.get(path).status_code, 403)
            client_login(client)
            for path in paths:
                response = client.get(path)
                self.assertEqual(response.status_code, 200)
                self.assertIn('no-store', response.headers.get('cache-control',''))
            page = client.get('/admin/users?page_size=1&page=2')
            self.assertEqual(page.status_code, 200)
            with session_scope() as db:
                self.assertGreater(db.scalar(select(func.count()).select_from(AdminAudit).where(AdminAudit.action=='bot.owner_candidates.viewed')), 0)

    def test_06_legacy_duplicate_user_snapshot_preserves_later_phone(self):
        from core.migration import apply_migration
        path = fixture.DATA / 'duplicate-users'; path.mkdir()
        (path/'users.jsonl').write_text(json.dumps({'user_id':'818','chat_id':'9818'})+'\n'+json.dumps({'user_id':'818','chat_id':'9818','phone':'09120000018'})+'\n', encoding='utf-8')
        apply_migration(path)
        with session_scope() as db:
            self.assertEqual(db.scalar(select(BotUser.phone).where(BotUser.bot_id=='tenant_001',BotUser.bale_user_id=='818')), '09120000018')

    def test_07_new_legitimate_lead_phone_syncs_central_registry(self):
        from bot.leads import save_lead
        start_user(uid=809, chat=9809)
        save_lead({'type':'visit', 'user_id':'809', 'chat_id':'9809',
                   'phone':'09120000009', 'phone_source':'user_submitted_visit'})
        with session_scope() as db:
            self.assertEqual(db.scalar(select(BotUser.phone).where(BotUser.bot_id=='audit_a',BotUser.bale_user_id=='809')), '09120000009')
            self.assertEqual(db.scalar(select(CentralUser.phone).where(CentralUser.bale_user_id=='809')), '09120000009')

    def test_08_order_contacts_require_sales_source_and_correct_environment(self):
        with session_scope() as db:
            for bot, environment in (('audit_a','test'), ('test_sales_bot','production'), ('test_sales_bot','test')):
                db.add(Order(bot_id=bot, snapshot_json=json.dumps({'bale_user_id':'909', 'chat_id':'9909', 'phone':'09120000019', 'environment':environment})))
        with session_scope() as db:
            backfill_users(db)
            self.assertIsNone(db.scalar(select(BotUser).where(BotUser.bot_id=='audit_a',BotUser.bale_user_id=='909')))
            self.assertEqual(db.scalar(select(BotUser.phone).where(BotUser.bot_id=='test_sales_bot',BotUser.bale_user_id=='909')), '09120000019')
            self.assertEqual(owner_candidates(db, 'test_sales_bot', q='909')['total'], 0)

    def test_09_representative_existing_order_snapshots(self):
        import sqlite3
        # The inspected local source is SQLite. Explicit read-only access;
        # never open the production database for writes from this test.
        path = fixture.ROOT / 'platform.local.db'
        connection = sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)
        connection.row_factory = sqlite3.Row
        try:
            rows = connection.execute('SELECT o.snapshot_json, t.bot_id, t.bot_type, t.environment FROM orders o JOIN tenants t ON t.bot_id=o.bot_id').fetchall()
        finally:
            connection.close()
        expected = set()
        recovered_phones = set()
        with session_scope() as db:
            for row in rows:
                snapshot = json.loads(row['snapshot_json'])
                if row['bot_type'] != 'sales' or snapshot.get('environment') != row['environment']:
                    continue
                selected = {key: snapshot.get(key) for key in ('bale_user_id','chat_id','phone','name','environment')}
                if not selected['bale_user_id'] or not selected['phone'] or not selected['chat_id']:
                    continue
                tenant = db.scalar(select(Tenant).where(Tenant.bot_id==row['bot_id']))
                if tenant is None:
                    db.add(Tenant(bot_id=row['bot_id'],display_name='Historical source',bot_type='sales',environment=row['environment'],config_json=json.dumps({'bot_type':'sales','environment':row['environment']})))
                db.add(Order(bot_id=row['bot_id'], snapshot_json=json.dumps(selected)))
                expected.add((row['bot_id'],str(selected['bale_user_id'])))
            db.flush()
            backfill_users(db)
            before = db.scalar(select(func.count()).select_from(BotUser))
            backfill_users(db)
            self.assertEqual(db.scalar(select(func.count()).select_from(BotUser)), before)
            self.assertGreater(len(expected), 0)
            for bot_id, uid in expected:
                member = db.scalar(select(BotUser).where(BotUser.bot_id==bot_id,BotUser.bale_user_id==uid))
                self.assertTrue(bool(member and member.phone))
                recovered_phones.add(member.phone)
                self.assertTrue(bool(db.scalar(select(CentralUser.phone).where(CentralUser.bale_user_id==uid))))
        with TestClient(web.app) as client:
            client_login(client)
            for phone in recovered_phones:
                response = client.get('/admin/users', params={'q':phone})
                self.assertEqual(response.status_code, 200)
                self.assertTrue(phone in response.text)
                self.assertGreater(client.get('/api/admin/users', params={'q':phone}).json()['total'], 0)
        print('EXISTING_ORDERS: reliable source contacts recovered in isolated DB; no order/payment data modified')

    def test_10_contact_coverage_normalizes_without_claiming_consent(self):
        self.assertEqual(normalize_mobile('+۹۸۹۱۲۳۴۵۶۷۸۹'), '09123456789')
        self.assertEqual(normalize_mobile('989123456789'), '09123456789')
        self.assertEqual(normalize_mobile('00989123456789'), '09123456789')
        self.assertIsNone(normalize_mobile('09123'))
        self.assertEqual(user_registry._collected_phone('+989123456789', 'user_submitted_visit'), '09123456789')

        with session_scope() as db:
            before = contact_coverage_summary(db, bot_id='audit_a', environment='test')
            db.execute(delete(BotUser).where(
                BotUser.bot_id == 'audit_a',
                BotUser.bale_user_id.in_(['coverage-with-phone', 'coverage-no-phone']),
            ))
            db.execute(delete(CentralUser).where(
                CentralUser.bale_user_id.in_(['coverage-with-phone', 'coverage-no-phone']),
            ))
            db.add_all([
                CentralUser(bale_user_id='coverage-with-phone', phone='+989120009991'),
                CentralUser(bale_user_id='coverage-no-phone'),
                BotUser(bot_id='audit_a', bale_user_id='coverage-with-phone'),
                BotUser(bot_id='audit_a', bale_user_id='coverage-no-phone'),
            ])
        with session_scope() as db:
            summary = contact_coverage_summary(db, bot_id='audit_a', environment='test')
            self.assertEqual(summary['total_users'], before['total_users'] + 2)
            self.assertEqual(summary['users_with_phone'], before['users_with_phone'] + 1)
            self.assertEqual(summary['users_without_phone'], before['users_without_phone'] + 1)
            self.assertEqual(summary['distinct_mobile_numbers'], before['distinct_mobile_numbers'] + 1)
            self.assertEqual(summary['verified_phone_users'], 0)
            self.assertEqual(summary['sms_opt_in_users'], 0)
            self.assertEqual(summary['sms_opt_out_users'], 0)
            self.assertEqual(summary['sms_consent_unknown_users'], summary['users_with_phone'])
            self.assertNotIn('09120009991', str(summary))
        with TestClient(web.app) as client:
            client_login(client)
            page = client.get('/admin/users?bot_id=audit_a&environment=test')
            self.assertEqual(page.status_code, 200)
            self.assertIn('کل کاربران بله', page.text)
            self.assertIn('رضایت پیامک نامشخص', page.text)


if __name__ == '__main__':
    fixture.seed()
    if '--serve' in sys.argv:
        start_user()
        user_registry.upsert_user(bot_id='audit_a', bale_user_id='707', phone='09120000007', phone_source='user_submitted_visit')
        with session_scope() as db:
            db.add(Lead(bot_id='audit_a', lead_type='visit', source_key='browser-unmatched', payload_json='{"name":"مخاطب نمونه","phone":"09120000008"}'))
        import uvicorn
        uvicorn.run(web.app, host='127.0.0.1', port=8099, access_log=False)
    else:
        try:
            result = unittest.main(argv=[sys.argv[0]], verbosity=2, exit=False).result
        finally:
            engine.dispose(); fixture.TEMP.cleanup()
        sys.exit(0 if result.wasSuccessful() else 1)

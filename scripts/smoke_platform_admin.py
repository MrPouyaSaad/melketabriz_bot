"""Isolated registry/chat security regressions; in-memory DB, mocked Bale, no pollers."""
from __future__ import annotations

import asyncio
import hashlib
import io
import json
import os
from pathlib import Path
import socket
import sys
import tempfile
from contextlib import redirect_stdout
from datetime import timedelta
import unittest
from unittest.mock import AsyncMock, patch

from cryptography.fernet import Fernet

TEMP = tempfile.TemporaryDirectory(prefix='advisor-platform-admin-')
os.environ.update(DATABASE_URL='sqlite:///:memory:', TOKEN_ENCRYPTION_KEY=Fernet.generate_key().decode(),
    APP_SECRET_KEY='isolated-platform-registry-test', BOT_RUNTIME_ID='source_a',
    BOT_DATA_DIR=TEMP.name, BOT_CONFIG_PATH=str(Path(TEMP.name)/'config.json'),
    APP_BASE_URL='http://testserver', ADVISOR24_PUBLISHING_DRY_RUN='1')
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from baleRobot import Update
from core.db import Base, engine, session_scope
from core import management_access as A, management_service as S, platform_admin as P, publishing
from core.models import (AdminAudit, BaleBotIdentity, BaleOwnerIdentity, BotAdministrator,
    ManagementChallenge, Owner, PlatformAdministrator, PlatformAdminEnrollment,
    Subscription, Tenant, TenantFeature, utcnow)
from core.security import encrypt_token
from bot.flows import management as flow


class PlatformAdminTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.create_all(engine)

    def setUp(self):
        self.network = patch('requests.sessions.Session.request',side_effect=AssertionError('NO NETWORK'))
        self.network.start()
        self.sockets = patch.object(socket,'create_connection',side_effect=AssertionError('NO NETWORK'))
        self.sockets.start()
        self.send = patch.object(flow,'send_text',new_callable=AsyncMock)
        self.sent = self.send.start()
        self.client = patch.object(flow,'get_client',return_value=None)
        self.client.start()
        self.context = flow._selected_target.set(None)
        flow.bind_runtime_credential('fake-source_a')
        flow._inputs.clear(); flow._screen_messages.clear()
        with engine.begin() as conn:
            for table in reversed(Base.metadata.sorted_tables):
                conn.execute(table.delete())
        with session_scope() as db:
            owner=Owner(username='owner',password_hash='test',role='owner')
            other=Owner(username='other',password_hash='test',role='owner')
            panel=Owner(username='platform-panel',password_hash='test',role='superadmin')
            db.add_all([owner,other,panel]); db.flush()
            self.owner,self.other,self.panel=owner.id,other.id,panel.id
            for bot,account,bale,status in [('source_a',owner.id,'101','active'),('target_b',other.id,'202','active'),('disabled_c',other.id,'404','disabled')]:
                tenant=Tenant(bot_id=bot,display_name='Name '+bot,owner_id=account,bot_type='advisor',status=status,
                    token_ciphertext=encrypt_token('fake-'+bot),config_json=json.dumps({'bale_owner_id':bale}))
                db.add(tenant);db.flush()
                db.add(BaleBotIdentity(tenant_id=tenant.id,bale_bot_id=str(1000+tenant.id),username=bot+'_bot'))
                db.add(BaleOwnerIdentity(tenant_id=tenant.id,owner_id=account,bale_user_id=bale,status='verified',
                    verified_by=account,verification_method='admin_mapping'))
                db.add(TenantFeature(tenant_id=tenant.id,feature_key='scheduled_channel_publishing',enabled=True))
                db.add(Subscription(bot_id=bot,status='active',starts_at=utcnow()-timedelta(days=1),ends_at=utcnow()+timedelta(days=1)))
            db.add(Tenant(bot_id='reporter',display_name='Non advisor',owner_id=owner.id,bot_type='reporter',status='active'))
        self.admin=A.Actor(bale_id='909')

    def tearDown(self):
        flow._selected_target.reset(self.context)
        self.client.stop(); self.send.stop(); self.sockets.stop(); self.network.stop()

    def tenant(self,db,bot='source_a'):
        return S.tenant_for(db,bot)

    def issue(self,bale='909'):
        with session_scope() as db:
            return P.issue_enrollment(db,source_bot_id='source_a',bale_user_id=bale,operator='test-operator',reason='regression')

    def prove(self,token,bale='909',source='source_a',chat_type='private',chat=None):
        with session_scope() as db:
            return P.prove_enrollment(db,source_bot_id=source,bale_user_id=bale,chat_id=chat or bale,chat_type=chat_type,token=token)

    def approve(self,receipt):
        with session_scope() as db:
            P.approve_enrollment(db,receipt=receipt,operator='approver',reason='verified exact proof')

    def enroll(self):
        token=self.issue();receipt=self.prove(token);self.approve(receipt)
        return token,receipt

    def revoke(self):
        with session_scope() as db:
            P.revoke(db,bale_user_id='909',operator='revoker',reason='regression')

    @staticmethod
    def message(text,user=909,kind='private'):
        return Update.from_dict({'update_id':1,'message':{'message_id':1,'chat':{'id':user,'type':kind},
            'from':{'id':user,'is_bot':False},'text':text}})

    @staticmethod
    def callback(token,user=909):
        return Update.from_dict({'update_id':2,'callback_query':{'id':'2','from':{'id':user,'is_bot':False},
            'message':{'message_id':2,'chat':{'id':user,'type':'private'}},'data':token}})

    def button(self,predicate):
        for call in reversed(self.sent.call_args_list):
            markup=call.kwargs.get('reply_markup')
            if markup:
                for row in markup.inline_keyboard:
                    for button in row:
                        if predicate(button.text):return button.callback_data
        self.fail('Expected callback button missing')

    def test_issue_and_proof_do_not_grant_then_explicit_approval(self):
        token=self.issue()
        with session_scope() as db:self.assertFalse(P.is_platform_admin(db,self.admin))
        receipt=self.prove(token)
        with session_scope() as db:
            self.assertFalse(P.is_platform_admin(db,self.admin))
            self.assertIsNone(db.get(PlatformAdministrator,'909'))
        self.approve(receipt)
        with session_scope() as db:
            self.assertTrue(P.is_platform_admin(db,self.admin))
            self.assertEqual(A.permissions(db,self.tenant(db,'target_b'),self.admin),A.PERMISSIONS)
            db.flush()
            audits=list(db.scalars(select(AdminAudit)))
            self.assertTrue(any(a.action=='platform_admin.approved' for a in audits))
            self.assertTrue(any(a.action=='management.platform_access' for a in audits))
            self.assertNotIn(token,' '.join(a.detail for a in audits))

    def test_proof_wrong_sender_source_group_or_chat_and_replay(self):
        token=self.issue()
        for kwargs in ({'bale':'808'}, {'source':'target_b'}, {'chat_type':'group'}, {'chat':'808'}):
            with self.assertRaises(A.AccessDenied):self.prove(token,**kwargs)
        self.prove(token)
        with self.assertRaises(A.AccessDenied):self.prove(token)

    def test_proof_and_approval_expiry_and_approval_requires_receipt(self):
        token=self.issue();digest=hashlib.sha256(token.encode()).hexdigest()
        with self.assertRaises(A.AccessDenied):self.approve(digest)
        with session_scope() as db:db.get(ManagementChallenge,digest).expires_at=utcnow()-timedelta(seconds=1)
        with self.assertRaises(A.AccessDenied):self.prove(token)
        token=self.issue();receipt=self.prove(token)
        with session_scope() as db:db.get(ManagementChallenge,receipt).expires_at=utcnow()-timedelta(seconds=1)
        with self.assertRaises(A.AccessDenied):self.approve(receipt)

    def test_approval_is_single_use_and_revoke_cancels_pending_proof(self):
        _,receipt=self.enroll()
        with self.assertRaises(A.AccessDenied):self.approve(receipt)
        pending=self.issue();pending_receipt=self.prove(pending)
        unproved=self.issue()
        self.revoke()
        with session_scope() as db:
            self.assertFalse(P.is_platform_admin(db,self.admin))
            self.assertFalse(A.permissions(db,self.tenant(db,'target_b'),self.admin))
        with self.assertRaises(A.AccessDenied):self.approve(pending_receipt)
        with self.assertRaises(A.AccessDenied):self.prove(unproved)

    def test_panel_superadmin_has_no_implicit_bale_elevation(self):
        with session_scope() as db:
            self.assertTrue(P.is_platform_admin(db,A.Actor(account_id=self.panel)))
            self.assertFalse(P.is_platform_admin(db,A.Actor(bale_id=str(self.panel))))
            self.assertFalse(P.is_platform_admin(db,A.Actor(account_id=self.owner,bale_id='909')))
            db.get(Owner,self.panel).is_active=False
        with session_scope() as db:self.assertFalse(P.is_platform_admin(db,A.Actor(account_id=self.panel)))

    def test_unmigrated_database_preserves_owner_and_fails_closed(self):
        legacy=create_engine('sqlite:///:memory:')
        try:
            Owner.__table__.create(legacy);Tenant.__table__.create(legacy)
            with Session(legacy) as db:
                owner=Owner(username='legacy',password_hash='x',role='owner',is_active=True)
                panel=Owner(username='legacy-panel',password_hash='x',role='superadmin',is_active=True)
                db.add_all([owner,panel]);db.flush()
                tenant=Tenant(bot_id='legacy',display_name='Legacy',owner_id=owner.id,bot_type='advisor',status='active')
                db.add(tenant);db.flush()
                self.assertFalse(P.is_platform_admin(db,self.admin))
                self.assertEqual(A.permissions(db,tenant,A.Actor(account_id=owner.id)),A.PERMISSIONS)
                self.assertTrue(P.is_platform_admin(db,A.Actor(account_id=panel.id)))
                # No cache: schema becomes visible without a process restart.
                ManagementChallenge.__table__.create(db.connection())
                PlatformAdminEnrollment.__table__.create(db.connection())
                PlatformAdministrator.__table__.create(db.connection())
                self.assertFalse(P.is_platform_admin(db,self.admin))
        finally:legacy.dispose()

    def test_inventory_search_pagination_disabled_future_and_sanitization(self):
        self.enroll()
        with session_scope() as db:
            result=P.bot_inventory(db,self.admin,page_size=1)
            self.assertEqual(result['total'],3);self.assertTrue(result['has_next'])
            self.assertEqual(result['bots'][0]['bot_id'],'disabled_c')
            self.assertIn('subscription_status',result['bots'][0])
            for query in ('target_b','Name target_b','target_b_bot'):
                value=P.list_tenants(db,self.admin,search=query)
                self.assertEqual([r['bot_id'] for r in value['items']],['target_b'])
            self.assertEqual(P.list_tenants(db,self.admin,search='%')['total'],0)
            db.add(Tenant(bot_id='future',display_name='New tenant',bot_type='advisor',status='pending_token'))
        with session_scope() as db:
            result=P.bot_inventory(db,self.admin,page_size=25)
            self.assertEqual(result['total'],4)
            self.assertNotIn('token_ciphertext',json.dumps(result))
            self.assertNotIn('fake-',json.dumps(result))
            self.assertNotIn('config_json',json.dumps(result))
            self.assertTrue(A.permissions(db,self.tenant(db,'future'),self.admin))
            with self.assertRaises(A.AccessDenied):P.list_tenants(db,A.Actor(bale_id='101'))

    def test_owners_and_delegates_cannot_cross_tenants_or_select(self):
        with session_scope() as db:
            actor=A.Actor(bale_id='101')
            self.assertTrue(A.permissions(db,self.tenant(db),actor))
            self.assertFalse(A.permissions(db,self.tenant(db,'target_b'),actor))
            db.add(BotAdministrator(tenant_id=self.tenant(db).id,bale_user_id='303',permissions_json='["links.view"]',status='active',granted_by=self.owner))
        with session_scope() as db:
            delegated=A.Actor(bale_id='303')
            self.assertEqual(A.permissions(db,self.tenant(db),delegated),{'links.view'})
            self.assertFalse(A.permissions(db,self.tenant(db,'target_b'),delegated))
            with self.assertRaises(A.AccessDenied):P.select_target(db,delegated,source_bot_id='source_a',bot_id='target_b')

    def test_disabled_troubleshooting_does_not_bypass_publishing(self):
        self.enroll()
        with session_scope() as db:
            target=self.tenant(db,'disabled_c')
            self.assertEqual(A.permissions(db,target,self.admin),A.PERMISSIONS)
            self.assertIsNotNone(publishing.access_reason(db,target))
            self.assertFalse(A.permissions(db,target,A.Actor(account_id=self.other)))
        self.assertEqual(S.snapshot('disabled_c',self.admin,'settings')['bot_id'],'disabled_c')

    def test_chat_proof_requires_operator_and_ignores_group(self):
        token=self.issue()
        self.assertFalse(asyncio.run(flow.handle(self.message('/platform_enroll '+token,kind='group'))))
        self.assertTrue(asyncio.run(flow.handle(self.message('/platform_enroll '+token))))
        with session_scope() as db:
            self.assertFalse(P.is_platform_admin(db,self.admin))
            self.assertIsNotNone(db.get(PlatformAdminEnrollment,hashlib.sha256(token.encode()).hexdigest()))

    def test_chat_central_selector_search_select_and_context_reset(self):
        self.enroll()
        asyncio.run(flow.handle(self.message('/manage')))
        self.assertIn('مدیریت مرکزی مشاور ۲۴',self.sent.call_args.args[1])
        select=self.button(lambda label:'target_b' in label)
        asyncio.run(flow.handle(self.callback(select)))
        self.assertIn('مدیریت بات: Name target_b',self.sent.call_args.args[1])
        self.assertIsNone(flow._selected_target.get())
        settings=self.button(lambda label:label=='⚙️ تنظیمات بات')
        digest=hashlib.sha256(settings[3:].encode()).hexdigest()
        with session_scope() as db:
            row=db.get(ManagementChallenge,digest)
            self.assertEqual(row.tenant_id,self.tenant(db).id)
            payload=json.loads(row.payload_json)
            self.assertEqual(payload['source_bot_id'],'source_a');self.assertEqual(payload['bot_id'],'target_b')
        asyncio.run(flow.handle(self.callback(settings)))
        self.assertIn('مدیریت بات: Name target_b',self.sent.call_args.args[1])
        search=flow.callback(self.admin,'platform.search')
        asyncio.run(flow.handle(self.callback(search)))
        asyncio.run(flow.handle(self.message('target_b_bot')))
        self.assertIn('1 بات',self.sent.call_args.args[1])
        self.assertNotIn('disabled_c',self.sent.call_args.args[1])

    def test_callbacks_wrong_source_sender_replay_and_forgery(self):
        self.enroll()
        flow._select_target(self.admin,'target_b')
        token=flow.callback(self.admin,'settings')
        flow._selected_target.set(None)
        asyncio.run(flow.handle(self.callback(token,user=808)))
        self.assertIn('عملیات انجام نشد',self.sent.call_args.args[1])
        with patch.dict(os.environ,BOT_RUNTIME_ID='target_b'):
            asyncio.run(flow.handle(self.callback(token)))
            self.assertIn('عملیات انجام نشد',self.sent.call_args.args[1])
        asyncio.run(flow.handle(self.callback(token)))
        self.assertIn('مدیریت بات: Name target_b',self.sent.call_args.args[1])
        asyncio.run(flow.handle(self.callback(token)))
        self.assertIn('عملیات انجام نشد',self.sent.call_args.args[1])
        asyncio.run(flow.handle(self.callback('mg:'+'a'*32)))
        self.assertIn('عملیات انجام نشد',self.sent.call_args.args[1])
        ordinary=A.Actor(bale_id='101')
        # Simulate an old/bad issuer: server-side target binding still cannot confer authority.
        with session_scope() as db:
            forged=A.challenge(db,self.tenant(db),'callback',ordinary.key,
                {'operation':'settings','data':{},'source_bot_id':'source_a','bot_id':'target_b'})
        asyncio.run(flow.handle(self.callback('mg:'+forged,user=101)))
        self.assertIn('عملیات انجام نشد',self.sent.call_args.args[1])

    def test_revocation_blocks_old_callbacks_and_pending_text_no_mutation(self):
        self.enroll();flow._select_target(self.admin,'target_b')
        token=flow.callback(self.admin,'settings')
        flow.input_step(909,self.admin,'settings.name')
        flow._selected_target.set(None)
        self.revoke()
        asyncio.run(flow.handle(self.callback(token)))
        asyncio.run(flow.handle(self.message('Unauthorized mutation')))
        with session_scope() as db:
            self.assertNotIn('Unauthorized mutation',self.tenant(db,'target_b').config_json)
            self.assertFalse(P.is_platform_admin(db,self.admin))
        self.assertIsNone(flow._selected_target.get())

    def test_callback_consumed_even_when_target_service_fails(self):
        self.enroll();flow._select_target(self.admin,'target_b')
        token=flow.callback(self.admin,'settings');flow._selected_target.set(None)
        with patch.object(flow,'perform',new_callable=AsyncMock,side_effect=ValueError('test failure')):
            asyncio.run(flow.handle(self.callback(token)))
        with session_scope() as db:
            row=db.get(ManagementChallenge,hashlib.sha256(token[3:].encode()).hexdigest())
            self.assertIsNotNone(row.consumed_at)

    def test_cli_requires_explicit_database_and_operator(self):
        from scripts.platform_admin import main
        from scripts.migrate_platform_admin import main as migrate
        with patch.dict(os.environ,{},clear=True):
            with self.assertRaises(SystemExit):main(['list'])
            with self.assertRaises(SystemExit):migrate([])
        with self.assertRaises(ValueError),session_scope() as db:
            P.issue_enrollment(db,source_bot_id='source_a',bale_user_id='909',operator='',reason='x')
        output=io.StringIO()
        with redirect_stdout(output), patch.object(engine,'dispose'):
            self.assertEqual(main(['list']),0)
        self.assertEqual(json.loads(output.getvalue())['administrators'],[])

    def test_local_miniapp_authorizes_before_creating_fallback_and_https_binds_source(self):
        from urllib.parse import parse_qs,urlsplit
        with patch.object(flow,'is_bale_web_app_url',return_value=False):
            for feature in ('links','publishing','central'):
                with self.assertRaises(A.AccessDenied):flow.miniapp_button(A.Actor(bale_id='888'),feature)
            with session_scope() as db:
                self.assertEqual(len(list(db.scalars(select(ManagementChallenge)))),0)
        self.enroll();flow._select_target(self.admin,'target_b')
        with patch.object(flow,'is_bale_web_app_url',return_value=True):
            button=flow.miniapp_button(self.admin,'central')
        token=parse_qs(urlsplit(button['web_app']['url']).query)['launch'][0]
        with session_scope() as db:
            row=db.get(ManagementChallenge,hashlib.sha256(token.encode()).hexdigest())
            value=json.loads(row.payload_json)
            self.assertEqual(row.tenant_id,self.tenant(db,'target_b').id)
            self.assertEqual(value['source_bot_id'],'source_a')
            self.assertEqual(value['bot_id'],'target_b')
            self.assertEqual(value['feature'],'central')

    def test_text_draft_changes_only_selected_tenant(self):
        self.enroll();flow._select_target(self.admin,'target_b')
        flow.input_step(909,self.admin,'settings.name')
        flow._selected_target.set(None)
        asyncio.run(flow.handle(self.message('Changed target only')))
        with session_scope() as db:
            self.assertEqual(json.loads(self.tenant(db,'target_b').config_json)['advisor_name'],'Changed target only')
            self.assertNotIn('advisor_name',json.loads(self.tenant(db).config_json))
        self.assertIsNone(flow._selected_target.get())

    def test_additive_migration_read_only_and_idempotent_on_disposable_database(self):
        from sqlalchemy import inspect
        from core import db as core_db
        from scripts.migrate_platform_admin import main as migrate
        isolated=create_engine('sqlite:///:memory:')
        try:
            with isolated.begin() as connection:
                for model in (Owner,Tenant,ManagementChallenge,AdminAudit):model.__table__.create(connection)
                connection.execute(Owner.__table__.insert().values(username='preserve',password_hash='test',role='owner',is_active=True))
            output=io.StringIO()
            with patch.object(core_db,'engine',isolated), patch.object(isolated,'dispose'),redirect_stdout(output):
                self.assertEqual(migrate([]),1)
                self.assertFalse(inspect(isolated).has_table('platform_administrators'))
                self.assertEqual(migrate(['--apply']),0)
                self.assertEqual(migrate(['--apply']),0)
                self.assertEqual(migrate([]),0)
            with Session(isolated) as db:
                self.assertEqual(db.scalar(select(Owner.username)),'preserve')
                self.assertIsNone(db.scalar(select(PlatformAdministrator)))
                self.assertIsNone(db.scalar(select(PlatformAdminEnrollment)))
        finally:isolated.dispose()

    def test_concurrent_authenticated_updates_keep_target_context_separate(self):
        self.enroll();flow._select_target(self.admin,'target_b')
        target=flow.callback(self.admin,'settings');flow._selected_target.set(None)
        ordinary=flow.callback(A.Actor(bale_id='101'),'settings')
        seen={}
        async def perform(chat,actor,operation,data):
            before=flow.bot_id()
            await asyncio.sleep(0)
            seen[actor.bale_id]=(before,flow.bot_id())
        async def run():
            with patch.object(flow,'perform',side_effect=perform):
                await asyncio.gather(flow.handle(self.callback(target)),flow.handle(self.callback(ordinary,user=101)))
        asyncio.run(run())
        self.assertEqual(seen,{'909':('target_b','target_b'),'101':('source_a','source_a')})
        self.assertIsNone(flow._selected_target.get())


if __name__ == '__main__':
    try:
        unittest.main(verbosity=2)
    finally:
        engine.dispose()
        TEMP.cleanup()

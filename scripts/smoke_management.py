"""Isolated security/integration tests. No real APIs, messages, workers or databases."""
from __future__ import annotations
import asyncio
import json
import os
from pathlib import Path
import sys
import tempfile
from datetime import timedelta
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch, AsyncMock
from cryptography.fernet import Fernet

TEMP=tempfile.TemporaryDirectory(prefix='advisor-management-')
os.environ.update(DATABASE_URL='sqlite:///'+(Path(TEMP.name)/'test.sqlite').as_posix(),TOKEN_ENCRYPTION_KEY=Fernet.generate_key().decode(),APP_SECRET_KEY='management-test',BOT_DATA_DIR=TEMP.name,BOT_CONFIG_PATH=str(Path(TEMP.name)/'config.json'),BOT_RUNTIME_ID='managed_a',APP_BASE_URL='http://testserver')
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from core.db import engine,init_db,session_scope,Base
if engine.dialect.name != 'sqlite' or Path(engine.url.database or '').resolve() != (Path(TEMP.name)/'test.sqlite').resolve():
    raise RuntimeError('Management smoke tests require their own temporary database; run this module in a separate process')
from core.models import (Owner,Tenant,BaleOwnerIdentity,BaleBotIdentity,BotAdministrator,ManagementChallenge,
    PublishingDestination,PublishingDestinationProof,PublishingJob,PublishingDelivery,Subscription,TenantFeature,AdminAudit,BotSearchLink,utcnow)
from core import management_access as A,management as M,management_service as S,destinations as D,publishing as P
from core.security import hash_password,encrypt_token
from fastapi.testclient import TestClient
from baleRobot import Update
from apps.web import main as web
from sqlalchemy import select


class Bale:
    calls=[]; status='administrator';post=True;human='creator';bot_id=42;timeout=False;chat_type='channel';missing_user=False
    def __init__(self,_token):pass
    async def get_me(self):return NS(id=type(self).bot_id,is_bot=True)
    async def get_chat(self,value):
        type(self).calls.append(('get_chat',str(value)))
        if type(self).timeout:raise TimeoutError()
        return NS(id=-100,title='کانال آزمایشی',type=type(self).chat_type,username='managed_channel')
    async def get_chat_member(self,chat,user):
        if user==42:return NS(user=None if type(self).missing_user else NS(id=42,is_bot=True),status=type(self).status,can_post_messages=type(self).post,can_send_messages=type(self).post)
        return NS(user=NS(id=user,is_bot=False),status=type(self).human,can_change_info=True)
    async def aclose(self):pass
    async def send_message(self,chat,text):
        type(self).calls.append(('send',str(chat),text));return NS(message_id=len(type(self).calls))


class Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        init_db()

    def setUp(self):
        # One isolated temporary schema, clean rows per case. Repeated Windows
        # DDL obscures test timing and is not part of the behavior under test.
        with engine.begin() as connection:
            for table in reversed(Base.metadata.sorted_tables): connection.execute(table.delete())
        Bale.calls=[];Bale.status='administrator';Bale.post=True;Bale.human='creator';Bale.bot_id=42;Bale.timeout=False;Bale.chat_type='channel';Bale.missing_user=False
        self.guard=patch('requests.sessions.Session.request',side_effect=AssertionError('NO NETWORK'));self.guard.start()
        self.cache1=patch.object(M,'mark_link_preparing',return_value={'status':'preparing'});self.cache1.start()
        self.cache2=patch.object(M,'link_status',return_value={'status':'preparing'});self.cache2.start()
        with session_scope() as db:
            owner=Owner(username='owner',password_hash=hash_password('local-test'),role='owner');other=Owner(username='other',password_hash=hash_password('local-test'),role='owner');admin=Owner(username='delegate',password_hash=hash_password('local-test'),role='owner')
            db.add_all([owner,other,admin]);db.flush();self.owner=owner.id;self.other=other.id;self.account=admin.id
            for code,owner_id,bale_id in [('managed_a',owner.id,'101'),('managed_b',other.id,'202')]:
                t=Tenant(bot_id=code,display_name=code,bot_type='advisor',status='active',owner_id=owner_id,config_json=json.dumps({'bale_owner_id':bale_id}),token_ciphertext=encrypt_token('fake'))
                db.add(t);db.flush()
                db.add(BaleOwnerIdentity(tenant_id=t.id,owner_id=owner_id,bale_user_id=bale_id,status='verified',verification_method='admin_mapping',verified_by=owner.id))
                db.add(BaleBotIdentity(tenant_id=t.id,bale_bot_id='42' if code=='managed_a' else '43',username=code+'_bot'))
                db.add(TenantFeature(tenant_id=t.id,feature_key='scheduled_channel_publishing',enabled=True))
                db.add(Subscription(bot_id=code,status='active',starts_at=utcnow()-timedelta(days=1),ends_at=utcnow()+timedelta(days=1)))
        self.actor=A.Actor(account_id=self.owner);self.bale=A.Actor(bale_id='101')
    def tearDown(self):self.guard.stop();self.cache1.stop();self.cache2.stop()
    def tenant(self,db,code='managed_a'):return S.tenant_for(db,code)
    def bale_message(self,text,user=101,update_id=1):
        return Update.from_dict({'update_id':update_id,'message':{'message_id':update_id,
            'chat':{'id':user,'type':'private'},'from':{'id':user,'is_bot':False},'text':text}})
    def bale_callback(self,data,user=101,update_id=2):
        return Update.from_dict({'update_id':update_id,'callback_query':{'id':str(update_id),
            'from':{'id':user,'is_bot':False},'message':{'message_id':update_id,'chat':{'id':user,'type':'private'}},
            'data':data}})
    @staticmethod
    def button(send,label):
        markup=send.call_args.kwargs['reply_markup']
        return next(item.callback_data for row in markup.inline_keyboard for item in row if item.text==label)
    def invite(self,grants=('links.view',),bale='303'):
        with session_scope() as db:token=A.invite(db,self.tenant(db),self.actor,bale,grants)
        with session_scope() as db:A.accept_invitation(db,self.tenant(db),bale,token)
        return A.Actor(bale_id=bale),token
    def resolve(self):return asyncio.run(D.resolve('managed_a',self.actor,'@managed_channel',client_factory=Bale))
    def verified(self):
        value=self.resolve()
        with session_scope() as db:D.action(db,self.tenant(db),self.actor,value['id'],'confirm')
        return value['id']
    def test_01_owner_and_customer(self):
        with session_scope() as db:
            t=self.tenant(db);self.assertEqual(A.permissions(db,t,self.actor),A.PERMISSIONS);self.assertFalse(A.permissions(db,t,A.Actor(bale_id='999')))
    def test_02_invitation_bound_to_user_tenant_replay(self):
        with session_scope() as db:token=A.invite(db,self.tenant(db),self.actor,'303',['links.view'])
        for tenant,person in [('managed_b','303'),('managed_a','404')]:
            with self.assertRaises(A.AccessDenied),session_scope() as db:A.accept_invitation(db,self.tenant(db,tenant),person,token)
        with session_scope() as db:A.accept_invitation(db,self.tenant(db),'303',token)
        with self.assertRaises(A.AccessDenied),session_scope() as db:A.accept_invitation(db,self.tenant(db),'303',token)
    def test_03_expired_challenge(self):
        with session_scope() as db:
            token=A.invite(db,self.tenant(db),self.actor,'303',[]);db.flush()
            for c in db.scalars(select(ManagementChallenge)):c.expires_at=utcnow()-timedelta(seconds=1)
        with self.assertRaises(A.AccessDenied),session_scope() as db:A.accept_invitation(db,self.tenant(db),'303',token)
    def test_04_admin_no_escalation_or_owner_removal(self):
        actor,_=self.invite()
        with self.assertRaises(A.AccessDenied),session_scope() as db:A.invite(db,self.tenant(db),actor,'404',['links.manage'])
        with self.assertRaises(ValueError),session_scope() as db:A.invite(db,self.tenant(db),self.actor,'101',[])
        with self.assertRaises(ValueError),session_scope() as db:A.invite(db,self.tenant(db),self.actor,'404',['admins.manage'])
    def test_05_revoke_immediate_and_old_callback(self):
        actor,_=self.invite()
        from bot.flows import management as flow
        token=flow.callback(actor,'links')
        with session_scope() as db:
            row=A.membership(db,self.tenant(db),actor);A.change_admin(db,self.tenant(db),self.actor,row.id,disable=True,version=row.version)
        with self.assertRaises(A.AccessDenied):S.snapshot('managed_a',actor)
        with self.assertRaises(A.AccessDenied):asyncio.run(flow.perform(303,actor,'links',{}))
        self.assertTrue(token.startswith('mg:'))
    def test_06_permissions_independent(self):
        actor,_=self.invite(['publishing.view','links.create'])
        with session_scope() as db:
            t=self.tenant(db);A.require(db,t,actor,'links.create')
            for p in ['links.manage','links.view','publishing.cancel','publishing.create']:
                with self.assertRaises(A.AccessDenied):A.require(db,t,actor,p)
    def test_07_panel_binding_authenticated_bale(self):
        actor,_=self.invite(['links.view'])
        with session_scope() as db:token=A.challenge(db,self.tenant(db),'panel_bind','account',{'account_id':self.account})
        with self.assertRaises(A.AccessDenied),session_scope() as db:A.bind_panel(db,self.tenant(db),'404',token)
        with session_scope() as db:A.bind_panel(db,self.tenant(db),'303',token)
        self.assertIn('links',S.snapshot('managed_a',A.Actor(account_id=self.account)))
    def test_08_wrong_tenant(self):
        actor,_=self.invite()
        with self.assertRaises(A.AccessDenied):S.snapshot('managed_b',actor)
        with self.assertRaises(A.AccessDenied):S.snapshot('managed_b',self.actor)
    def test_09_public_identifiers(self):
        self.assertEqual(D.normalize_public('@channel_name'),'@channel_name');self.assertEqual(D.normalize_public('https://ble.ir/channel_name'),'@channel_name')
        for bad in ['-100','https://evil.invalid/x','https://ble.ir/join/secret','https://ble.ir/a?x=1','@a','file:///x']:
            with self.assertRaises(ValueError):D.normalize_public(bad)
        self.assertEqual(self.resolve()['status'],'verified');self.assertFalse(any(c[0]=='send' for c in Bale.calls))
    def test_10_missing_bot(self):
        Bale.status='left';self.assertEqual(self.resolve()['status'],'missing_bot')
    def test_11_not_admin(self):
        Bale.status='member';self.assertEqual(self.resolve()['status'],'not_admin')
    def test_12_explicit_permission_required(self):
        Bale.post=False;self.assertEqual(self.resolve()['status'],'insufficient_permissions')
        Bale.post=None;self.assertEqual(self.resolve()['status'],'unsupported')
    def test_13_wrong_bot_and_timeout(self):
        Bale.bot_id=43;self.assertEqual(self.resolve()['status'],'verification_failed')
        Bale.bot_id=42;Bale.timeout=True;self.assertEqual(self.resolve()['status'],'api_unavailable')
    def test_14_human_control_required(self):
        Bale.human='member';value=self.resolve();self.assertEqual(value['status'],'awaiting_proof')
        with self.assertRaises(A.AccessDenied),session_scope() as db:D.action(db,self.tenant(db),self.actor,value['id'],'confirm')
    def test_15_confirmation_and_soft_remove(self):
        key=self.verified()
        with session_scope() as db:
            self.assertTrue(db.get(PublishingDestination,key).enabled)
            D.action(db,self.tenant(db),self.actor,key,'remove');self.assertFalse(db.get(PublishingDestination,key).enabled)
            self.assertIsNotNone(db.get(PublishingDestinationProof,key))
    def test_16_duplicate_and_cross_tenant_claim(self):
        key=self.verified();self.assertEqual(self.resolve()['id'],key)
        Bale.bot_id=43
        # Return correct identity for second bot but same numeric destination.
        class Other(Bale):
            async def get_chat_member(self,chat,user):return NS(user=NS(id=user,is_bot=user==43),status='creator',can_post_messages=True)
        value=asyncio.run(D.resolve('managed_b',A.Actor(account_id=self.other),'@managed_channel',client_factory=Other))
        self.assertEqual(value['status'],'awaiting_proof');self.assertFalse(value['can_post'])
    def test_17_revoked_permissions_recheck(self):
        key=self.verified();Bale.post=False
        value=asyncio.run(D.recheck('managed_a',self.actor,key,client_factory=Bale));self.assertFalse(value['eligible'])
    def test_18_no_proof_blocks_existing_destinations(self):
        with session_scope() as db:
            t=self.tenant(db);r=PublishingDestination(tenant_id=t.id,bale_chat_id='-999',destination_type='channel',enabled=True,verification_status='verified',can_post=True);db.add(r);db.flush()
            self.assertIn('اثبات',P.destination_access_reason(db,r,t))
    def test_19_links_parse_reuse_destination(self):
        with session_scope() as db:
            t=self.tenant(db);a=M.create_code_link(db,t,self.actor,'۱۲۳،456\n123');b=M.create_code_link(db,t,self.actor,'123 456')
            self.assertEqual(a['url'],b['url']);self.assertEqual(a['codes'],['123','456']);self.assertTrue(a['url'].startswith('https://ble.ir/managed_a_bot?start='));self.assertNotIn('advisor24.ir',a['url'])
    def test_20_code_limits(self):
        self.assertEqual(len(M.parse_codes(' '.join(map(str,range(5000))))),5000)
        with self.assertRaises(ValueError):M.parse_codes(' '.join(map(str,range(5001))))
    def test_21_job_lifecycle_confirm_replay_and_unverified(self):
        key=self.verified();selection={'properties':[{'code':'1','title':'ملک'}],'missing_codes':[],'invalid_codes':[]}
        data={'destination_ids':[key],'schedule_type':'one_time','scheduled_at':'2027-12-01T18:30','codes':['1']}
        with patch.object(P,'select_for_publishing',return_value=selection):preview=asyncio.run(S.execute('managed_a',self.actor,'job.preview',data))
        job=asyncio.run(S.execute('managed_a',self.actor,'job.confirm',{'confirmation':preview['confirmation']}))
        self.assertEqual(job['timezone'],'Asia/Tehran')
        with self.assertRaises(A.AccessDenied):asyncio.run(S.execute('managed_a',self.actor,'job.confirm',{'confirmation':preview['confirmation']}))
        for op in ['pause','resume','cancel']:
            job=asyncio.run(S.execute('managed_a',self.actor,'job.'+op,{'id':job['id'],'version':job['version']}))
        self.assertEqual(job['status'],'cancelled')
        with session_scope() as db:
            D.action(db,self.tenant(db),self.actor,key,'disable')
            with self.assertRaises(A.AccessDenied):M.save_job(db,self.tenant(db),self.actor,data,selection)
    def test_22_first_delivery_revalidation_and_idempotency(self):
        key=self.verified();selection={'properties':[{'code':'1','title':'ملک'}]}
        with session_scope() as db:
            job=M.save_job(db,self.tenant(db),self.actor,{'destination_ids':[key],'schedule_type':'daily','local_time':'09:00'},selection);row=db.get(PublishingJob,job['id']);row.delivery_format=1;row.next_run_at=utcnow()-timedelta(seconds=1)
            for delivery in db.scalars(select(PublishingDelivery).where(PublishingDelivery.job_id==row.id)).all():delivery.next_attempt_at=utcnow()-timedelta(seconds=1)
        asyncio.run(P.process_due_jobs(client_factory=Bale));sent=[c for c in Bale.calls if c[0]=='send'];self.assertEqual(len(sent),1)
        asyncio.run(P.process_due_jobs(client_factory=Bale));self.assertEqual(len([c for c in Bale.calls if c[0]=='send']),1)
    def test_23_bot_menu_customer_and_management_state(self):
        from bot.flows import management as flow
        self.assertTrue(flow.can_manage('101'));self.assertFalse(flow.can_manage('999'))
        msg=NS(chat=NS(id=999,type='private'),from_user=NS(id=999),text='123')
        self.assertFalse(asyncio.run(flow.handle(NS(message=msg,callback_query=None))))
        msg.text='/manage'
        with patch.object(flow,'send_text',new_callable=AsyncMock) as send:
            self.assertTrue(asyncio.run(flow.handle(NS(message=msg,callback_query=None))));self.assertIn('دسترسی',send.call_args.args[1])
    def test_24_web_csrf_tenant_admin_panel(self):
        with TestClient(web.app) as client:
            self.assertEqual(client.post('/api/login',json={'username':'owner','password':'local-test'}).status_code,200)
            page=client.get('/panel/management');self.assertEqual(page.status_code,200);self.assertNotIn('value="managed_b"',page.text)
            self.assertEqual(client.get('/api/management/managed_b').status_code,403)
            self.assertEqual(client.post('/api/management/managed_a/action',json={'operation':'admin.invite'}).status_code,403)
            csrf=client.cookies.get('advisor24_csrf')
            response=client.post('/api/management/managed_a/action',json={'csrf_token':csrf,'operation':'admin.invite','bale_user_id':'303','permissions':['links.view']});self.assertEqual(response.status_code,200)
            self.assertTrue(response.json()['command'].startswith('/accept_admin '))
            self.assertEqual(client.post('/api/publishing/managed_a/destinations',json={'csrf_token':csrf,'chat_id':'-100','destination_type':'channel'}).status_code,422)
    def test_25_audit_and_owner_transfer_revokes(self):
        actor,_=self.invite()
        with session_scope() as db:
            self.assertGreater(len(db.scalars(select(AdminAudit).where(AdminAudit.action.like('management.%'))).all()),0)
            t=self.tenant(db);t.owner_id=self.other
        with self.assertRaises(A.AccessDenied):S.snapshot('managed_a',actor)
        with self.assertRaises(A.AccessDenied):S.snapshot('managed_a',self.bale)

    def test_26_group_challenge_panel_to_authenticated_update(self):
        with session_scope() as db:token=D.connection_challenge(db,self.tenant(db),self.actor)
        Bale.chat_type='group'
        value=asyncio.run(D.resolve('managed_a',self.bale,verified_chat=-100,challenge_token=token,client_factory=Bale))
        self.assertEqual(value['status'],'verified')
        with self.assertRaises(A.AccessDenied):asyncio.run(D.resolve('managed_a',self.bale,verified_chat=-100,challenge_token=token,client_factory=Bale))
    def test_27_actual_callback_one_time_and_permission_revoked(self):
        from bot.flows import management as flow
        actor,_=self.invite(['links.view']);data=flow.callback(actor,'links')
        call=NS(id='cb',data=data,from_user=NS(id=303,is_bot=False),message=NS(chat=NS(id=303,type='private')))
        with patch.object(flow,'send_text',new_callable=AsyncMock) as send:
            asyncio.run(flow.handle(NS(message=None,callback_query=call)))
            asyncio.run(flow.handle(NS(message=None,callback_query=call)))
            self.assertIn('مصرف',send.call_args.args[1])
        data=flow.callback(actor,'links');call.data=data
        with session_scope() as db:
            row=A.membership(db,self.tenant(db),actor);A.change_admin(db,self.tenant(db),self.actor,row.id,disable=True,version=row.version)
        with patch.object(flow,'send_text',new_callable=AsyncMock) as send:
            asyncio.run(flow.handle(NS(message=None,callback_query=call)))
            self.assertIn('دسترسی',send.call_args.args[1])
    def test_28_api_failure_and_absent_identity_never_allow(self):
        for code in [403,404]:
            class Failed(Bale):
                async def get_chat(self,value):raise RuntimeError(str(code))
            value=asyncio.run(D.inspect_destination('fake','@channel','42','101',client_factory=Failed));self.assertEqual(value['status'],'verification_failed')
        Bale.missing_user=True;self.assertEqual(self.resolve()['status'],'verification_failed')
    def test_29_reschedule_safely_and_stale_versions(self):
        key=self.verified();selection={'properties':[{'code':'1','title':'ملک'}]}
        with session_scope() as db:job=M.save_job(db,self.tenant(db),self.actor,{'destination_ids':[key],'schedule_type':'daily','local_time':'09:00'},selection)
        result=asyncio.run(S.execute('managed_a',self.actor,'job.reschedule',{'id':job['id'],'version':job['version'],'scheduled_at':'2027-12-01T18:30','schedule_type':'one_time'}))
        self.assertEqual(result['schedule_type'],'one_time')
        with self.assertRaises(ValueError):asyncio.run(S.execute('managed_a',self.actor,'job.pause',{'id':job['id'],'version':job['version']}))
        with session_scope() as db:
            rows=db.scalars(select(PublishingDelivery).where(PublishingDelivery.job_id==job['id'])).all()
            self.assertEqual(len(rows),2);self.assertEqual(sum(r.status=='cancelled' for r in rows),1)
    def test_30_temporary_failure_pauses_without_claim_or_send(self):
        key=self.verified();selection={'properties':[{'code':'1','title':'ملک'}]}
        with session_scope() as db:
            job=M.save_job(db,self.tenant(db),self.actor,{'destination_ids':[key],'schedule_type':'daily','local_time':'09:00'},selection);row=db.get(PublishingJob,job['id']);row.delivery_format=1;row.next_run_at=utcnow()-timedelta(seconds=1)
        Bale.timeout=True;asyncio.run(P.process_due_jobs(client_factory=Bale))
        with session_scope() as db:
            self.assertEqual(db.get(PublishingJob,job['id']).status,'paused')
            self.assertEqual(db.scalar(select(PublishingDelivery).where(PublishingDelivery.job_id==job['id'])).attempts,0)
        self.assertFalse(any(c[0]=='send' for c in Bale.calls))
    def test_31_admin_panel_binding_csrf_and_live_revocation(self):
        actor,_=self.invite(['links.view'])
        with session_scope() as db:token=A.challenge(db,self.tenant(db),'panel_bind','account',{'account_id':self.account})
        with session_scope() as db:A.bind_panel(db,self.tenant(db),'303',token)
        with TestClient(web.app) as client:
            client.post('/api/login',json={'username':'delegate','password':'local-test'})
            state=client.get('/api/management/managed_a');self.assertEqual(state.status_code,200);self.assertEqual(state.json()['permissions'],['links.view'])
            self.assertNotIn('requests',state.json());self.assertIn('no-store',state.headers['cache-control'])
            csrf=client.cookies.get('advisor24_csrf')
            self.assertEqual(client.post('/api/management/managed_a/action',json={'csrf_token':csrf,'operation':'link.create','codes':'1'}).status_code,403)
            with session_scope() as db:
                row=A.membership(db,self.tenant(db),actor);A.change_admin(db,self.tenant(db),self.actor,row.id,disable=True,version=row.version)
            self.assertEqual(client.get('/api/management/managed_a').status_code,403)
    def test_32_create_permission_cannot_replace_existing_destination(self):
        key=self.verified();actor,_=self.invite(['destinations.create'])
        with self.assertRaises(A.AccessDenied):asyncio.run(D.resolve('managed_a',actor,'@managed_channel',client_factory=Bale))
        with session_scope() as db:self.assertTrue(db.get(PublishingDestination,key).enabled)
    def test_33_stale_admin_edit_cannot_restore_removed_access(self):
        actor,_=self.invite(['links.view'])
        with session_scope() as db:row=A.membership(db,self.tenant(db),actor);key,version=row.id,row.version
        with session_scope() as db:A.change_admin(db,self.tenant(db),self.actor,key,disable=True,version=version)
        with self.assertRaises(ValueError),session_scope() as db:A.change_admin(db,self.tenant(db),self.actor,key,grants=['links.manage'],version=version)
    def test_34_actual_sdk_group_unknown_send_permission(self):
        from baleRobot.types.chat_members import ChatMember
        class Installed(Bale):
            async def get_chat_member(self,chat,user):return ChatMember.from_dict({'status':'administrator','user':{'id':user,'is_bot':user==42},'can_post_messages':True,'can_send_messages':True})
        Bale.chat_type='group'
        value=asyncio.run(D.inspect_destination('fake','@channel','42','101',client_factory=Installed))
        # Unknown fields cannot be assumed to survive SDK decoding.
        self.assertEqual(value['status'],'unsupported')
    def test_35_bot_management_does_not_reset_customer_search(self):
        from bot.flows import management as flow
        from bot.state import get_state
        customer=get_state(101);customer.step='area_pick';customer.area_ids=['test-region']
        msg=NS(chat=NS(id=101,type='private'),from_user=NS(id=101,is_bot=False),text='/manage')
        with patch.object(flow,'send_text',new_callable=AsyncMock):
            asyncio.run(flow.handle(NS(message=msg,callback_query=None)))
            asyncio.run(flow.perform(101,self.bale,'admin.start',{}))
            msg.text='303';asyncio.run(flow.handle(NS(message=msg,callback_query=None)))
            asyncio.run(flow.perform(101,self.bale,'admin.save',{'bale_user_id':'303','grants':['links.view']}))
        with session_scope() as db:self.assertEqual(db.scalar(select(BotAdministrator)).status,'invited')
        self.assertEqual(customer.step,'area_pick');self.assertEqual(customer.area_ids,['test-region'])
    def test_36_upload_timeout_never_replayed(self):
        key=self.verified();selection={'properties':[{'code':'1','title':'ملک'}]}
        with session_scope() as db:
            job=M.save_job(db,self.tenant(db),self.actor,{'destination_ids':[key],'schedule_type':'daily','local_time':'09:00'},selection);row=db.get(PublishingJob,job['id']);row.delivery_format=1;row.next_run_at=utcnow()-timedelta(seconds=1)
            for delivery in db.scalars(select(PublishingDelivery).where(PublishingDelivery.job_id==row.id)).all():delivery.next_attempt_at=utcnow()-timedelta(seconds=1)
        class Uncertain(Bale):
            async def send_message(self,chat,text):
                Bale.calls.append(('uncertain-send',str(chat)));raise TimeoutError('accepted outcome unknown')
        asyncio.run(P.process_due_jobs(client_factory=Uncertain))
        asyncio.run(P.process_due_jobs(client_factory=Uncertain))
        self.assertEqual(sum(c[0]=='uncertain-send' for c in Bale.calls),1)
        with session_scope() as db:
            self.assertEqual(db.scalar(select(PublishingDelivery).where(PublishingDelivery.job_id==job['id'])).status,'uncertain')
            saved=db.get(PublishingJob,job['id']);self.assertEqual(saved.status,'paused')
            self.assertIn('نامشخص',P.access_reason(db,self.tenant(db),job=saved))
    def test_37_real_bale_management_button_and_all_owner_modules(self):
        from bot import handler
        from bot.flows import management as flow
        with patch.object(flow,'send_text',new_callable=AsyncMock) as send, patch.object(flow,'get_client',return_value=None):
            asyncio.run(handler.handle_update(self.bale_message(flow.ENTRY)))
            self.assertIn('🛠 مدیریت و ابزارها',send.call_args.args[1])
            labels={item.text for row in send.call_args.kwargs['reply_markup'].inline_keyboard for item in row}
            for name in ['👥 ادمین‌ها','📢 کانال‌ها و گروه‌ها','📅 ارسال زمان‌دار','🔗 لینک‌ساز','📊 آمار بات','📋 درخواست‌ها','⚙️ تنظیمات بات']:
                self.assertIn(name,labels)
                token=self.button(send,name)
                asyncio.run(handler.handle_update(self.bale_callback(token,update_id=len(send.call_args_list)+100)))
                self.assertTrue(send.call_args.args[1])
                asyncio.run(handler.handle_update(self.bale_message('مديريت بات',update_id=len(send.call_args_list)+200)))
                self.assertIn('🛠 مدیریت و ابزارها',send.call_args.args[1])
    def test_38_admin_customer_and_other_bot_real_dispatch(self):
        from bot import handler
        from bot.flows import management as flow
        from bot.keyboards import main_reply
        from bot.owner_features import set_current_user
        self.invite(('links.view','links.create'),'303')
        set_current_user('303')
        self.assertIn(flow.ENTRY,[item.text for row in main_reply().keyboard for item in row])
        set_current_user('999')
        self.assertNotIn(flow.ENTRY,[item.text for row in main_reply().keyboard for item in row])
        with patch.object(flow,'send_text',new_callable=AsyncMock) as send, patch.object(flow,'get_client',return_value=None):
            asyncio.run(handler.handle_update(self.bale_message(flow.ENTRY,user=303)))
            labels={item.text for row in send.call_args.kwargs['reply_markup'].inline_keyboard for item in row}
            self.assertIn('🔗 لینک‌ساز',labels)
            self.assertNotIn('👥 ادمین‌ها',labels)
            self.assertNotIn('📅 ارسال زمان‌دار',labels)
            asyncio.run(handler.handle_update(self.bale_callback(self.button(send,'🔗 لینک‌ساز'),user=303)))
            self.assertIn('لینک‌ساز',send.call_args.args[1])
            asyncio.run(handler.handle_update(self.bale_message(flow.ENTRY,user=999)))
            self.assertIn('دسترسی',send.call_args.args[1])
            with patch.dict(os.environ,{'BOT_RUNTIME_ID':'managed_b'}):
                asyncio.run(handler.handle_update(self.bale_message(flow.ENTRY,user=101)))
                self.assertIn('دسترسی',send.call_args.args[1])
    def test_39_revoked_callback_back_cancel_and_search_state(self):
        from bot import handler
        from bot.flows import management as flow
        from bot.state import get_state
        actor,_=self.invite(('links.view',),'303')
        with patch.object(flow,'send_text',new_callable=AsyncMock) as send, patch.object(flow,'get_client',return_value=None):
            asyncio.run(handler.handle_update(self.bale_message(flow.ENTRY,user=303)))
            old=self.button(send,'🔗 لینک‌ساز')
            with session_scope() as db:
                row=db.scalar(select(BotAdministrator).where(BotAdministrator.tenant_id==self.tenant(db).id,BotAdministrator.bale_user_id=='303'))
                A.change_admin(db,self.tenant(db),self.actor,row.id,disable=True,version=row.version)
            from bot.keyboards import main_reply
            from bot.owner_features import set_current_user
            set_current_user('303')
            self.assertNotIn(flow.ENTRY,[item.text for row in main_reply().keyboard for item in row])
            asyncio.run(handler.handle_update(self.bale_callback(old,user=303)))
            self.assertIn('دسترسی',send.call_args.args[1])
            state=get_state(101);state.step='area_pick';state.area_ids=['test-region']
            asyncio.run(handler.handle_update(self.bale_message(flow.ENTRY)))
            back=self.button(send,'👥 ادمین‌ها')
            asyncio.run(handler.handle_update(self.bale_callback(back)))
            back=self.button(send,'⬅️ بازگشت')
            asyncio.run(handler.handle_update(self.bale_callback(back)))
            self.assertIn('🛠 مدیریت و ابزارها',send.call_args.args[1])
            cancel=self.button(send,'لغو عملیات و بازگشت به مشتری')
            asyncio.run(handler.handle_update(self.bale_callback(cancel)))
            self.assertIn('گفتگوی مشتری قبلی حفظ شده',send.call_args.args[1])
            self.assertEqual(state.step,'area_pick');self.assertEqual(state.area_ids,['test-region'])
    def test_40_smart_menu_and_stale_callbacks_hidden(self):
        from bot import handler, callbacks, keyboards
        from bot.flows import management as flow
        from bot.owner_features import set_current_user
        set_current_user('101')
        labels=[item.text for row in keyboards.main_reply().keyboard for item in row]
        self.assertIn(flow.ENTRY,labels)
        self.assertNotIn('🧰 ابزارهای هوشمند',labels)
        with patch.object(callbacks,'answer',new_callable=AsyncMock) as answer, \
             patch.object(callbacks,'cb_comparison',new_callable=AsyncMock) as comparison:
            for value in ['comparison_priority_price','catalog_next']:
                asyncio.run(handler.handle_update(self.bale_callback(value)))
                self.assertIn('در دسترس نیستند',answer.call_args.args[1])
            comparison.assert_not_awaited()
        with patch.object(handler,'send_text',new_callable=AsyncMock) as send, patch.object(handler,'notify_admins',new_callable=AsyncMock):
            for label in ['🧰 ابزارهای هوشمند','📄 کاتالوگ PDF','⚖️ مقایسه دو ملک']:
                asyncio.run(handler.handle_update(self.bale_message(label,user=999)))
                self.assertIn('ابزار',send.call_args.args[1])
    def test_41_missing_module_migration_returns_persian_error(self):
        from bot import handler
        from bot.flows import management as flow
        from sqlalchemy.exc import OperationalError
        with patch.object(flow,'send_text',new_callable=AsyncMock) as send, patch.object(flow,'get_client',return_value=None):
            asyncio.run(handler.handle_update(self.bale_message(flow.ENTRY)))
            token=self.button(send,'📅 ارسال زمان‌دار')
            original=S.snapshot
            def legacy_snapshot(bot_id,actor,module=None):
                if module=='publishing': raise OperationalError('SELECT interval_seconds FROM publishing_jobs',(),Exception('no such column: interval_seconds'))
                return original(bot_id,actor,module)
            with patch.object(S,'snapshot',side_effect=legacy_snapshot), patch.object(flow.logging,'getLogger'):
                asyncio.run(handler.handle_update(self.bale_callback(token)))
            self.assertIn('به‌روزرسانی پایگاه داده',send.call_args.args[1])

    def test_42_destination_without_subscription_but_job_still_denied(self):
        with session_scope() as db:
            db.scalar(select(Subscription).where(Subscription.bot_id=='managed_a')).status='inactive'
        value=self.resolve()
        self.assertEqual(value['status'],'verified')
        with session_scope() as db:
            D.action(db,self.tenant(db),self.actor,value['id'],'confirm')
            self.assertTrue(db.get(PublishingDestination,value['id']).enabled)
            self.assertIn('اشتراک',P.access_reason(db,self.tenant(db)))
            with self.assertRaises(A.AccessDenied):
                M.save_job(db,self.tenant(db),self.actor,{'destination_ids':[value['id']],'schedule_type':'daily','local_time':'09:00'},
                           {'properties':[{'code':'1','title':'ملک'}]})
        with self.assertRaises(A.AccessDenied) as caught:
            asyncio.run(S.execute('managed_a',self.actor,'job.preview',{'codes':['1']}))
        self.assertIn('اشتراک',str(caught.exception))
        self.assertEqual(asyncio.run(D.recheck('managed_a',self.actor,value['id'],client_factory=Bale))['status'],'verified')

    def test_43_destination_permissions_and_tenant_without_subscription(self):
        with session_scope() as db:
            db.scalar(select(Subscription).where(Subscription.bot_id=='managed_a')).status='inactive'
        actor,_=self.invite(['destinations.create','destinations.view'])
        value=asyncio.run(D.resolve('managed_a',actor,'https://ble.ir/managed_channel',client_factory=Bale))
        self.assertEqual(value['status'],'verified')
        self.assertEqual(Bale.calls[0],('get_chat','@managed_channel'))
        with self.assertRaises(A.AccessDenied):
            asyncio.run(D.resolve('managed_b',actor,'@managed_channel',client_factory=Bale))
        other,_=self.invite(['destinations.view'],bale='404')
        with self.assertRaises(A.AccessDenied):
            asyncio.run(D.resolve('managed_a',other,'@another_channel',client_factory=Bale))

    def test_44_panel_destination_registration_without_subscription(self):
        with session_scope() as db:
            db.scalar(select(Subscription).where(Subscription.bot_id=='managed_a')).status='inactive'
        with patch.object(D,'default_client_factory',Bale),TestClient(web.app) as client:
            self.assertEqual(client.post('/api/login',json={'username':'owner','password':'local-test'}).status_code,200)
            csrf=client.cookies.get('advisor24_csrf')
            result=client.post('/api/publishing/managed_a/destinations',json={'csrf_token':csrf,'identifier':'@managed_channel'})
            self.assertEqual(result.status_code,200,result.text)
            self.assertEqual(result.json()['status'],'verified')
            listing=client.get('/api/publishing/managed_a/destinations')
            self.assertEqual(listing.status_code,200)
            self.assertFalse(listing.json()['enabled'])
            self.assertIn('اشتراک',listing.json()['access_reason'])
            self.assertEqual(client.post('/api/publishing/managed_a/jobs',json={'csrf_token':csrf}).status_code,403)

    def test_45_channel_and_group_events_never_reach_customer_fallback(self):
        from bot import handler
        from bot.flows import management as flow
        updates=[]
        for chat_type in ('channel','group','supergroup'):
            updates.append(Update.from_dict({'update_id':300+len(updates),'message':{'message_id':300+len(updates),
                'chat':{'id':-100,'type':chat_type},'from':{'id':101,'is_bot':False},
                'new_chat_members':[{'id':42,'is_bot':True}],'text':''}}))
            updates.append(Update.from_dict({'update_id':310+len(updates),'message':{'message_id':310+len(updates),
                'chat':{'id':-100,'type':chat_type},'from':{'id':101,'is_bot':False},'text':'نامفهوم'}}))
        with patch.object(flow,'send_text',new_callable=AsyncMock) as manager_send, \
             patch.object(handler,'send_text',new_callable=AsyncMock) as customer_send, \
             patch.object(handler,'notify_admins',new_callable=AsyncMock):
            for update in updates: asyncio.run(handler.handle_update(update))
            manager_send.assert_not_awaited()
            customer_send.assert_not_awaited()

    def test_46_private_fallback_and_group_connect_still_work(self):
        from bot import handler
        from bot.flows import management as flow
        with patch.object(handler,'send_text',new_callable=AsyncMock) as customer_send, \
             patch.object(handler,'notify_admins',new_callable=AsyncMock):
            asyncio.run(handler.handle_update(self.bale_message('نامفهوم',user=999)))
            self.assertIn('متوجه نشدم',customer_send.call_args.args[1])
        with session_scope() as db:token=D.connection_challenge(db,self.tenant(db),self.actor)
        Bale.chat_type='group'
        update=Update.from_dict({'update_id':400,'message':{'message_id':400,
            'chat':{'id':-100,'type':'group'},'from':{'id':101,'is_bot':False},'text':'/connect '+token}})
        with patch.object(D,'default_client_factory',Bale),patch.object(flow,'send_text',new_callable=AsyncMock) as manager_send, \
             patch.object(handler,'send_text',new_callable=AsyncMock) as customer_send:
            asyncio.run(handler.handle_update(update))
            self.assertIn('تأییدشده',manager_send.call_args.args[1])
            customer_send.assert_not_awaited()

    def test_47_unverified_destination_never_eligible_without_subscription(self):
        with session_scope() as db:
            db.scalar(select(Subscription).where(Subscription.bot_id=='managed_a')).status='inactive'
        Bale.human='member'
        value=self.resolve()
        self.assertEqual(value['status'],'awaiting_proof')
        self.assertFalse(value['eligible'])
        with self.assertRaises(A.AccessDenied),session_scope() as db:
            D.action(db,self.tenant(db),self.actor,value['id'],'confirm')
        Bale.human='creator';Bale.post=False
        checked=asyncio.run(D.recheck('managed_a',self.actor,value['id'],client_factory=Bale))
        self.assertEqual(checked['status'],'insufficient_permissions')
        self.assertFalse(checked['eligible'])

    def test_48_real_bot_destination_flow_without_subscription(self):
        from bot import handler
        from bot.flows import management as flow
        with session_scope() as db:
            db.scalar(select(Subscription).where(Subscription.bot_id=='managed_a')).status='inactive'
        flow._inputs.clear()
        with patch.object(D,'default_client_factory',Bale), \
             patch.object(flow,'send_text',new_callable=AsyncMock) as send, \
             patch.object(flow,'get_client',return_value=None):
            asyncio.run(handler.handle_update(self.bale_message(flow.ENTRY,update_id=501)))
            asyncio.run(handler.handle_update(self.bale_callback(self.button(send,'📢 کانال‌ها و گروه‌ها'),update_id=502)))
            asyncio.run(handler.handle_update(self.bale_callback(self.button(send,'➕ افزودن مقصد'),update_id=503)))
            self.assertIn('https://ble.ir/example',send.call_args.args[1])
            asyncio.run(handler.handle_update(self.bale_message('@managed_channel',update_id=504)))
            self.assertIn('تأییدشده',send.call_args.args[1])
            self.assertNotIn('اشتراک فعال',send.call_args.args[1])
        with session_scope() as db:
            row=db.scalar(select(PublishingDestination).where(PublishingDestination.tenant_id==self.tenant(db).id))
            self.assertIsNotNone(row)
            self.assertFalse(row.enabled)

    def test_49_publishing_miniapp_entry_menu(self):
        from bot import handler
        from bot.flows import management as flow
        with patch.object(flow,'send_text',new_callable=AsyncMock) as send,patch.object(flow,'get_client',return_value=None):
            asyncio.run(handler.handle_update(self.bale_message(flow.ENTRY,update_id=601)))
            asyncio.run(handler.handle_update(self.bale_callback(self.button(send,'📅 ارسال زمان‌دار'),update_id=602)))
            labels={item.text for row in send.call_args.kwargs['reply_markup'].inline_keyboard for item in row}
            self.assertTrue({'تست محلی ارسال زمان‌دار','📋 برنامه‌های من','⬅️ بازگشت'} <= labels)
            self.assertFalse({'🔢 ارسال با کد','🎛 ارسال با فیلتر','🔗 ارسال با لینک'} & labels)
            local_callback=self.button(send,'تست محلی ارسال زمان‌دار')
            self.assertTrue(local_callback.startswith('mg:'))

    def test_50_filter_selection_pagination_dedup_and_exact_limit(self):
        def property_item(code):
            return P.property_selection.SelectedProperty(code=str(code),title=str(code),city='',area_name='',price=None,
                price_per_square_meter=None,area=None,rooms=None,building_age=None,construction_year=None,
                floor=None,amenities=None,description=None,primary_image=None,advertisement_url='')
        def page(number):
            codes=range(1,25) if number==1 else range(24,49)
            return NS(properties=[property_item(code) for code in codes],
                      errors=[],has_more=number==1,requested_codes=[],missing_codes=[],invalid_codes=[],
                      freshness='mock',source={'path':'mock'})
        with patch.object(P.property_selection,'select_filters',side_effect=lambda bot,filters,**kw: page(kw['page'])) as select:
            result=P.select_for_publishing('managed_a',{'mode':'filters','filters':{'elevator':True,'parking':True,'deed_types':['sixdong']},'limit':25})
        self.assertEqual(result['ordered_property_codes'],[str(i) for i in range(1,26)])
        self.assertTrue(result['more_matches'])
        self.assertEqual(select.call_count,2)
        with self.assertRaises(P.PublishingError):
            P.select_for_publishing('managed_a',{'mode':'filters','filters':{'elevator':False},'limit':25})
        self.assertEqual(P.property_selection.link_cache._build_filters({'trade':'خرید','elevator':True,'parking':True,'deed_types':['sixdong']})['inputs[sanad]'],'sixdong')

    def test_51_bale_link_authorization_expiry_and_saved_filter(self):
        with session_scope() as db:
            db.add(BotSearchLink(bot_id='managed_a',short_id='good123',title='فیلتر',filters_json='{"mode":"filters","elevator":true}',is_active=True))
            db.add(BotSearchLink(bot_id='managed_a',short_id='off123',title='خاموش',filters_json='{}',is_active=False))
            db.add(BotSearchLink(bot_id='managed_a',short_id='old123',title='منقضی',filters_json='{}',is_active=True,expires_at=utcnow()-timedelta(minutes=1)))
        self.assertEqual(P._publishing_link_id('managed_a','https://ble.ir/managed_a_bot?start=good123'),'good123')
        for value in ['https://ble.ir/managed_b_bot?start=good123','https://evil.invalid/managed_a_bot?start=good123',
                      'https://ble.ir/managed_a_bot?start=off123','https://ble.ir/managed_a_bot?start=old123',
                      'https://ble.ir/managed_a_bot?start=good123&other=x']:
            with self.assertRaises(P.PublishingError): P._publishing_link_id('managed_a',value)
        property_item=P.property_selection.SelectedProperty(code='11',title='ملک ۱۱',city='',area_name='',price=None,
            price_per_square_meter=None,area=None,rooms=None,building_age=None,construction_year=None,
            floor=None,amenities=None,description=None,primary_image=None,advertisement_url='')
        page=NS(properties=[property_item],errors=[],has_more=False,
                requested_codes=[],missing_codes=[],invalid_codes=[],freshness='mock',source={'path':'mock'})
        with patch.object(P.property_selection,'select_saved_link',return_value=page) as selected:
            result=P.select_for_publishing('managed_a',{'mode':'saved','saved_link':'https://ble.ir/managed_a_bot?start=good123','limit':10})
        self.assertEqual(result['ordered_property_codes'],['11'])
        self.assertEqual(selected.call_args.args[:2],('managed_a','good123'))

    def test_52_code_semicolon_dedup_and_limit(self):
        self.assertEqual(M.parse_codes('۱۲۳; ۴۵۶؛ 123'),['123','456'])
        self.assertEqual(P.property_selection.link_cache._normalized_codes('۱۲۳; ۴۵۶؛ 123'),['123','456'])
        with self.assertRaises(P.PublishingError):
            P.select_for_publishing('managed_a',{'mode':'codes','codes':' '.join(str(i) for i in range(101))})

    def test_53_panel_confirmed_selection_snapshot_replay_and_tenant(self):
        key=self.verified()
        selection={'mode':'filters','ordered_property_codes':['11'],'selected_count':1,
                   'properties':[{'code':'11','title':'ملک ۱۱'}],'missing_codes':[],'invalid_codes':[],
                   'request':{'mode':'filters','filters':{'elevator':True}}}
        with patch.object(P,'select_for_publishing',return_value=selection) as select,TestClient(web.app) as client:
            self.assertEqual(client.post('/api/login',json={'username':'owner','password':'local-test'}).status_code,200)
            csrf=client.cookies.get('advisor24_csrf')
            self.assertEqual(client.post('/api/publishing/managed_a/select',json={'csrf_token':csrf,'selection':{'mode':'codes','codes':'1'*150_001}}).status_code,413)
            preview=client.post('/api/publishing/managed_a/select',json={'csrf_token':csrf,'selection':{'mode':'filters','filters':{'elevator':True}}})
            self.assertEqual(preview.status_code,200,preview.text)
            token=preview.json()['confirmation']
            body={'csrf_token':csrf,'selection_confirmation':token,'selection':{'mode':'codes','codes':['999']},
                  'destination_ids':[key],'schedule_type':'one_time','scheduled_at':'2027-12-01T18:30'}
            self.assertEqual(client.post('/api/publishing/managed_b/jobs',json=body).status_code,403)
            self.assertEqual(client.post('/api/publishing/managed_a/jobs',json={**body,'intro_text':'changed after preview'}).status_code,409)
            result=client.post('/api/publishing/managed_a/jobs',json=body)
            self.assertEqual(result.status_code,200,result.text)
            self.assertEqual(select.call_count,1)
            with session_scope() as db:
                saved=db.get(PublishingJob,result.json()['job']['id'])
                self.assertEqual(json.loads(saved.selection_json)['ordered_property_codes'],['11'])
            self.assertEqual(client.post('/api/publishing/managed_a/jobs',json=body).status_code,403)
            body['selection_confirmation']=''
            self.assertEqual(client.post('/api/publishing/managed_a/jobs',json=body).status_code,403)

    def test_54_delegated_panel_publishing_is_tenant_scoped_and_revocable(self):
        key=self.verified()
        delegated,_=self.invite(['publishing.view','publishing.create','destinations.view'])
        with session_scope() as db:
            member=A.membership(db,self.tenant(db),delegated)
            member.panel_owner_id=self.account
        selection={'mode':'codes','ordered_property_codes':['11'],'selected_count':1,
                   'properties':[{'code':'11','title':'property'}],'missing_codes':[],
                   'invalid_codes':[],'request':{'mode':'codes','codes':['11']}}
        with patch.object(P,'select_for_publishing',return_value=selection),TestClient(web.app) as client:
            self.assertEqual(client.post('/api/login',json={'username':'delegate','password':'local-test'}).status_code,200)
            csrf=client.cookies.get('advisor24_csrf')
            page=client.get('/panel/publishing')
            self.assertEqual(page.status_code,200)
            self.assertIn('managed_a',page.text)
            self.assertNotIn('managed_b',page.text)
            self.assertEqual(client.get('/api/publishing/managed_a/destinations').status_code,200)
            self.assertEqual(client.get('/api/publishing/managed_b/jobs').status_code,403)
            self.assertEqual(client.post('/api/publishing/managed_a/destinations',json={'csrf_token':csrf,'identifier':'@x'}).status_code,403)
            preview=client.post('/api/publishing/managed_a/select',json={'csrf_token':csrf,'selection':{'mode':'codes','codes':['11']}})
            self.assertEqual(preview.status_code,200,preview.text)
            created=client.post('/api/publishing/managed_a/jobs',json={'csrf_token':csrf,
                'selection_confirmation':preview.json()['confirmation'],'destination_ids':[key],
                'schedule_type':'one_time','scheduled_at':'2027-12-01T18:30'})
            self.assertEqual(created.status_code,200,created.text)
            job_id=created.json()['job']['id']
            with session_scope() as db:
                saved=db.get(PublishingJob,job_id)
                # PublishingJob.created_by is durable tenant ownership; the
                # delegated operator is retained separately in Bale identity.
                self.assertEqual(saved.created_by,self.owner)
                self.assertEqual(saved.created_by_bale_id,'303')
                member=A.membership(db,self.tenant(db),A.Actor(account_id=self.account))
                A.change_admin(db,self.tenant(db),self.actor,member.id,disable=True,version=member.version)
            self.assertEqual(client.get('/api/publishing/managed_a/jobs').status_code,403)
            self.assertEqual(client.post('/api/publishing/managed_a/select',json={'csrf_token':csrf,'selection':{'mode':'codes','codes':['11']}}).status_code,403)
            self.assertEqual(client.get(f'/api/publishing/jobs/{job_id}').status_code,403)

    def test_55_reply_keyboard_entry_sends_fresh_message_inline_edits_active(self):
        from bot import handler
        from bot.flows import management as flow
        edits=[]
        async def edit_message_text(**kwargs):
            edits.append(kwargs)
        client=NS(edit_message_text=edit_message_text)
        key=('managed_a','101','101')
        flow._inputs.clear(); flow._screen_messages.clear(); flow._screen_messages[key]=999
        with patch.object(flow,'send_text',new_callable=AsyncMock,return_value=NS(message_id=1000)) as send, patch.object(flow,'get_client',return_value=client), patch.object(flow,'_lifecycle_log'):
            asyncio.run(handler.handle_update(self.bale_message(flow.ENTRY)))
            self.assertFalse(edits, 'main ReplyKeyboard entry must not edit the stale management message')
            self.assertEqual(flow._screen_messages.get(key),1000)
            asyncio.run(flow.screen(101,self.bale,'صفحهٔ داخلی',[]))
        self.assertEqual(len(edits),1, 'inline navigation should edit the active management message')


if __name__=='__main__':
    try:unittest.main(verbosity=2)
    finally:engine.dispose();TEMP.cleanup()

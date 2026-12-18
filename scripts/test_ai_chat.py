"""Isolated deterministic tests: no platform database or live AI calls."""
import asyncio
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import httpx
from fastapi.testclient import TestClient
from ai_chat.web.ai_chat_app import app
from ai_chat.web import ai_chat_routes as routes
from ai_chat.core import ai_chat_provider as provider
from ai_chat.core.ai_chat_store import ChatStore, ChatConflict, ChatLimit
from core.ai_provider import AIError


async def fake_answer(history):
    yield {"mode": "stream"}
    yield {"text": "سلام "}
    yield {"text": "تبریز"}


class RouteTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = ChatStore(Path(self.temp.name) / "chat.sqlite3")
        from ai_chat.core.ai_chat_schema import migrate
        from ai_chat.core.ai_chat_crm import ChatCRM
        migrate(self.store.path)
        service = ChatCRM(self.store).configure_service(11, 'fixture', '1100', 1, 'fixture', enabled=True, link_enabled=True)
        self.workspace = service['id']
        self.base = '/ai-chat/s/' + service['public_key']
        self.cookie = 'advisor24_ai_scoped_session'
        self.owner_patch = patch.object(app.state, 'ai_chat_public_owner', lambda row: row['id'] == self.workspace, create=True)
        self.owner_patch.start()
        self.store_patch = patch.object(routes, "store", return_value=self.store)
        self.store_patch.start()
        self.provider_patch = patch.object(routes, "stream_answer", fake_answer)
        self.provider_patch.start()
        self.client = TestClient(app, headers={"X-AI-Chat": "1"})
        self.client.get(self.base + "/session")

    def tearDown(self):
        self.client.close()
        self.provider_patch.stop()
        self.store_patch.stop()
        self.owner_patch.stop()
        self.temp.cleanup()

    def send(self, text="سلام"):
        return self.client.post(self.base + "/messages", json={"message": text})

    def state(self):
        return self.client.get(self.base + "/session").json()

    def test_public_page_and_csp(self):
        result = self.client.get(self.base)
        self.assertEqual(result.status_code, 200)
        self.assertIn('lang="fa" dir="rtl"', result.text)
        self.assertIn("script-src 'self'", result.headers['content-security-policy'])

    def test_cookie_is_http_only_scoped(self):
        with TestClient(app, headers={"X-AI-Chat": "1"}) as client:
            result = client.get(self.base + '/session')
            self.assertIn('HttpOnly', result.headers['set-cookie'])
            self.assertIn('Path=' + self.base, result.headers['set-cookie'])
            self.assertIn('SameSite=strict', result.headers['set-cookie'])
            self.assertNotIn('token', result.json())

    def test_https_cookie_secure(self):
        with TestClient(app, base_url='https://testserver', headers={"X-AI-Chat": "1"}) as client:
            self.assertIn('Secure', client.get(self.base + '/session').headers['set-cookie'])

    def test_stream_and_refresh_persistence(self):
        result = self.send()
        self.assertEqual(result.status_code, 200)
        self.assertIn('text/event-stream', result.headers['content-type'])
        self.assertEqual(result.text.count('event: delta'), 2)
        self.assertIn('event: done', result.text)
        self.assertEqual(self.state()['messages'][-1]['content'], 'سلام تبریز')
        self.assertFalse(self.state()['active'])

    def test_context_sent_on_followup(self):
        captured = []
        async def capture(history):
            captured.extend(history)
            yield {"text": "پاسخ"}
        self.send('بودجه من ۱۰ میلیارد است')
        with patch.object(routes, 'stream_answer', capture):
            self.send('چه محله‌ای؟')
        self.assertEqual([m['role'] for m in captured], ['user', 'assistant', 'user'])
        self.assertIn('۱۰ میلیارد', captured[0]['content'])

    def test_session_isolation_and_forgery(self):
        self.send('پیام خصوصی')
        with TestClient(app, headers={"X-AI-Chat": "1"}) as other:
            self.assertEqual(other.get(self.base + '/session').json()['messages'], [])
            other.cookies.set(self.cookie, 'a' * 43)
            self.assertEqual(other.post(self.base + '/messages', json={'message':'سلام'}).status_code, 401)

    def test_reset_removes_context(self):
        self.send()
        old = self.client.cookies.get(self.cookie)
        self.assertEqual(self.client.delete(self.base + '/session').status_code, 200)
        self.assertEqual(self.state()['messages'], [])
        self.assertIsNone(self.store.read(old))

    def test_cross_origin_rejected(self):
        self.assertEqual(self.client.post(self.base + '/messages', json={'message':'hi'}, headers={'Origin':'https://evil.example'}).status_code, 403)
        self.assertEqual(self.client.get(self.base + '/session', headers={'Sec-Fetch-Site':'cross-site'}).status_code, 403)

    def test_custom_header_required(self):
        with TestClient(app) as client:
            self.assertEqual(client.get(self.base + '/session').status_code, 403)

    def test_invalid_bodies(self):
        for body in ({}, [], {'message':' '}, {'message':3}, {'message':'x' * 4001}, {'message':'hi','role':'system'}, {'message':'hi','retry':'x'}):
            with self.subTest(body_type=type(body)):
                self.assertEqual(self.client.post(self.base + '/messages', json=body).status_code, 422)

    def test_body_limit_and_content_type(self):
        self.assertEqual(self.client.post(self.base + '/messages', content=b'x' * 20001, headers={'Content-Type':'application/json'}).status_code, 413)
        self.assertEqual(self.client.post(self.base + '/messages', content='hi').status_code, 415)

    def test_rate_limit_survives_cookie_reset(self):
        for _ in range(6):
            self.assertEqual(self.send().status_code, 200)
        self.client.delete(self.base + '/session')
        self.state()
        self.assertEqual(self.send().status_code, 429)

    def test_retry_truncates_followups(self):
        self.send('اول')
        identifier = self.state()['messages'][1]['id']
        self.send('دوم')
        result = self.client.post(self.base + '/messages', json={'retry':identifier})
        self.assertEqual(result.status_code, 200)
        self.assertEqual(len(self.state()['messages']), 2)

    def test_provider_error_preserves_partial_and_hides_details(self):
        async def failure(history):
            yield {'text':'پاسخ جزئی'}
            raise AIError('secret-test-provider-detail')
        with patch.object(routes, 'stream_answer', failure):
            result = self.send()
        self.assertIn('event: error', result.text)
        self.assertNotIn('secret-test-provider-detail', result.text)
        self.assertEqual(self.state()['messages'][-1]['content'], 'پاسخ جزئی')
        self.assertEqual(self.state()['messages'][-1]['status'], 'error')

    def test_concurrent_session_request_rejected(self):
        token = self.client.cookies.get(self.cookie)
        self.store.begin(token, 'در حال اجرا', '', self.workspace)
        self.assertEqual(self.send().status_code, 409)

    def test_expired_session_rotates(self):
        token = self.client.cookies.get(self.cookie)
        with self.store.connect() as db:
            db.execute('UPDATE sessions SET expires=0')
        self.assertEqual(self.state()['messages'], [])
        self.assertNotEqual(self.client.cookies.get(self.cookie), token)

    def test_store_reopen_and_context_bound(self):
        token = self.client.cookies.get(self.cookie)
        for _ in range(25):
            messages, history, answer = self.store.begin(token, 'س' * 4000, '', self.workspace)
            answer['content'] = 'ج' * 4000
            answer['status'] = 'complete'
            self.store.save(token, messages, answer, True)
        reopened = ChatStore(self.store.path)
        self.assertEqual(len(reopened.read(token, self.workspace)['messages']), 40)
        self.assertLessEqual(sum(len(m['content']) for m in history), 24000)
        self.assertEqual(history[0]['role'], 'user')


class ProviderTests(unittest.IsolatedAsyncioTestCase):
    async def collect(self, response):
        real_client = httpx.AsyncClient
        transport = httpx.MockTransport(lambda request: response)
        with patch.dict(os.environ, {'FREE_AI_API_KEY':'test-only'}), patch.object(provider.httpx, 'AsyncClient', side_effect=lambda **kwargs: real_client(transport=transport, **kwargs)):
            return [part async for part in provider.stream_answer([{'role':'user','content':'سلام'}])]

    async def test_real_sse_protocol(self):
        body = ': ping\n\ndata: ' + json.dumps({'choices':[{'delta':{'content':'سلام'}}]}) + '\n\ndata: [DONE]\n\n'
        result = await self.collect(httpx.Response(200, text=body, headers={'content-type':'text/event-stream'}))
        self.assertEqual(result, [{'mode':'stream'}, {'text':'سلام'}])

    async def test_json_fallback_is_explicit(self):
        result = await self.collect(httpx.Response(200, json={'choices':[{'message':{'content':'پاسخ'}}]}))
        self.assertEqual(result, [{'mode':'complete','text':'پاسخ'}])

    async def test_truncated_stream_is_error(self):
        body = 'data: ' + json.dumps({'choices':[{'delta':{'content':'partial'}}]}) + '\n\n'
        with self.assertRaises(AIError):
            await self.collect(httpx.Response(200, text=body, headers={'content-type':'text/event-stream'}))

    async def test_invalid_payload_is_error(self):
        with self.assertRaises(AIError):
            await self.collect(httpx.Response(200, json={'choices':[]}))

    async def test_upstream_rate_limit(self):
        with self.assertRaisesRegex(AIError, 'rate_limited'):
            await self.collect(httpx.Response(429))

    async def test_empty_done_is_error(self):
        with self.assertRaises(AIError):
            await self.collect(httpx.Response(200, text='data: [DONE]\n\n', headers={'content-type':'text/event-stream'}))


if __name__ == '__main__':
    unittest.main()

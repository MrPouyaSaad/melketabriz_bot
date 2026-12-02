"""Controlled integration test: real test_bot transport and Chabokan, fixture inputs.

Never polls or changes bot configuration. Sends only to the existing verified
owner of test_bot. Run locally: python -B -m scripts.verify_content_creator_live
"""
from __future__ import annotations

import asyncio
import json
import os
import time
from pathlib import Path

# Set process-local isolation before importing project settings.
os.environ.update(BOT_ENVIRONMENT="test", BOT_RUNTIME_ID="test_bot",
    BOT_RUNTIME_ALLOWED_IDS="test_bot", BOT_RUNTIME_DISABLED_IDS="tenant_001,sales_bot",
    ADVISOR24_PUBLISHING_DRY_RUN="true", ADVISOR24_AUTO_SCHEMA="0")

from baleRobot import AsyncBaleClient, Update
from sqlalchemy import select
from core.db import session_scope
from core.models import Tenant, BaleBotIdentity
from core.management_access import owner_identity, Actor
from core.security import decrypt_token
from core import content_creator as creator
from bot import send
from bot.flows import management as m, content as flow
from scripts.verify_local_test_bot import main as preflight

_live_generate = creator.generate
_live_completion = creator.ai_provider.chat_completion
results = []
OUTPUT = Path(os.getenv('CONTENT_LIVE_OUTPUT','artifacts/content-creator-verification'))
candidate_count = 0


async def measured_completion(messages, **kwargs):
    assert creator.load_training() in messages[0]['content'], 'training missing from actual request'
    validate = kwargs['validate']
    def inspect_candidate(text):
        global candidate_count
        candidate_count += 1
        OUTPUT.mkdir(parents=True, exist_ok=True)
        # These are controlled synthetic property fixtures, never real user data.
        (OUTPUT / f'mistral-attempt-{candidate_count}.txt').write_text(text, encoding='utf-8')
        validate(text)
    kwargs['validate'] = inspect_candidate
    return await _live_completion(messages, **kwargs)


async def measured_generate(*args, **kwargs):
    result = await _live_generate(*args, **kwargs)
    results.append(result)
    print(json.dumps({"ai_ok": result.get("ok"), "code": result.get("error_code"),
                      "latency_ms": result.get("latency_ms")}), flush=True)
    return result


class ObservedClient:
    def __init__(self, client, chat):
        self.client, self.chat = client, chat
        self.messages = []
        self.markup = None
        self.message_id = None
        self.keyboard_edits = 0
        self.text_edits = 0
        self.current = {}
        self.frozen = {}

    async def send_message(self, chat_id, text, **kwargs):
        assert str(chat_id) == str(self.chat), "unexpected chat"
        result = await self.client.send_message(chat_id, text, **kwargs)
        self.messages.append((result.message_id, text))
        self.current[result.message_id] = text
        self.markup = kwargs.get("reply_markup")
        self.message_id = result.message_id
        return result

    async def edit_message_text(self, **kwargs):
        assert str(kwargs['chat_id']) == str(self.chat)
        assert kwargs['message_id'] == self.message_id, 'editing earlier assistant response'
        assert kwargs['message_id'] not in self.frozen, 'editing a completed turn'
        result = await self.client.edit_message_text(**kwargs)
        self.current[kwargs['message_id']] = kwargs['text']
        self.markup = kwargs.get('reply_markup')
        self.text_edits += 1
        return result

    async def edit_message_reply_markup(self, **kwargs):
        assert str(kwargs["chat_id"]) == str(self.chat)
        assert kwargs['message_id'] == self.message_id
        assert kwargs['message_id'] not in self.frozen
        result = await self.client.edit_message_reply_markup(**kwargs)
        self.markup = kwargs["reply_markup"]
        self.keyboard_edits += 1
        return result

    async def answer_callback_query(self, _callback_id):
        # Inbound fixtures are synthetic: no real callback id exists to answer.
        # Real outbound sendMessage/editMessageReplyMarkup remain unmocked.
        return True


async def run():
    if preflight() != 0:
        raise RuntimeError("preflight")
    with session_scope() as db:
        tenant = db.scalar(select(Tenant).where(Tenant.bot_id == "test_bot"))
        assert tenant.environment == "test"
        identity = owner_identity(db, tenant)
        if not identity:
            raise RuntimeError("verified test owner unavailable")
        chat = int(identity.bale_user_id)
        token = decrypt_token(tenant.token_ciphertext)
        expected = db.scalar(select(BaleBotIdentity).where(BaleBotIdentity.tenant_id == tenant.id)).bale_bot_id
    client = AsyncBaleClient(token, timeout=20, connect_timeout=8, auto_retry=False, max_retries=0)
    try:
        actual = await client.get_me()
        assert str(actual.id) == str(expected), "test bot identity mismatch"
        observed = ObservedClient(client, chat)
        send.set_client(observed)
        actor = Actor(bale_id=str(chat))
        assert m.can_manage(actor.bale_id)
        creator.generate = measured_generate
        creator.ai_provider.chat_completion = measured_completion
        counter = int(time.time())

        async def click(label):
            nonlocal counter
            counter += 1
            button = next(b for row in observed.markup.inline_keyboard for b in row if label in b.text)
            await m.handle(Update.from_dict({"update_id": counter, "callback_query": {
                "id": str(counter), "from": {"id": chat, "is_bot": False},
                "message": {"message_id": observed.message_id, "chat": {"id": chat, "type": "private"}},
                "data": button.callback_data}}))

        async def text(value):
            nonlocal counter
            counter += 1
            before = len(observed.messages)
            observed.frozen.update(observed.current)
            await m.handle(Update.from_dict({"update_id": counter, "message": {
                "message_id": counter, "chat": {"id": chat, "type": "private"},
                "from": {"id": chat, "is_bot": False}, "text": value}}))
            assert len(observed.messages) == before + 1, 'new text must start exactly one assistant message'
            assert all(observed.current[mid] == body for mid, body in observed.frozen.items())

        await m.perform(chat, actor, "content", {})
        assert observed.messages[-1][1] == flow.WELCOME
        await m.perform(chat, actor, "content", {})
        assert len(observed.messages) == 1, 'duplicate welcome'
        await click("توضیح یکجا")
        assert len(observed.messages) == 1
        await text("ملک آزمایشی: آپارتمان ۱۲۰ متری در ولیعصر تبریز، دو اتاق، سن بنا ۵ سال، طبقه ۳، قیمت ۸ میلیارد تومان.")
        assert flow.session(chat, actor)["step"] == "advantages"
        await click("پذیرایی بزرگ و یکدست")
        await click("تراس بزرگ")
        assert len(observed.messages) == 2, 'selection created messages'
        assert len(flow.session(chat, actor)["selected"]) == 2
        await click("تأیید و تولید")
        sess = flow.session(chat, actor)
        original_facts = flow.property_text(sess)
        selected = dict(sess['selected'])
        retry = 'not_needed'
        if sess['step'] == 'error':
            await click('تلاش مجدد')
            assert flow.property_text(sess) == original_facts
            assert sess['selected'] == selected
            assert len(observed.messages) == 2, 'retry duplicated messages'
            retry = 'PASS'
        generated = sess['step'] == 'result'
        correction = 'not_run_initial_generation_failed'
        if generated:
            await click("اصلاح متن")
            await text("متن را کوتاه‌تر کن. مشخصات، اعداد و قیمت را تغییر نده.")
            correction = 'PASS' if sess['step'] == 'result' else 'QUALITY_REJECTED'
            if sess['step'] == 'result':
                await click("تولید مجدد")
                if sess['step'] != 'result':
                    correction = 'regeneration_quality_rejected'
        await click("تغییر مزیت" if sess['step'] == 'result' else "بازگشت")
        assert len(sess["selected"]) == 2
        await click("پاک‌کردن")
        assert not sess["selected"]
        await click("خروج از محتواساز")
        ids = [message_id for message_id, _ in observed.messages]
        assert len(ids) == len(set(ids)), "message ids must all be new"
        passed = generated and correction == 'PASS'
        rejected = not passed and results[-1].get('http_status') == 200
        report = {"live_content_test": "PASS" if passed else "QUALITY_REJECTED" if rejected else "BLOCKED_BY_PROVIDER",
            "inbound": "synthetic_authenticated_fixtures",
            "outbound": "real_bale_test_bot",
            "model": creator.ai_provider.MODEL, "ai": "real_chabokan", "messages": len(ids),
            "training_loaded": bool(creator.load_training()),
            "keyboard_only_edits": observed.keyboard_edits, "text_edits": observed.text_edits,
            "retry": retry, "correction": correction, "history": "PASS",
            "requests": [{k: v for k, v in result.items() if k != 'text'} for result in results]}
        print(json.dumps(report, ensure_ascii=True))
        output = OUTPUT
        output.mkdir(parents=True, exist_ok=True)
        (output / 'live-result.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
        if generated:
            (output / 'sample-advertisement.txt').write_text(results[0]['text'], encoding='utf-8')
        return passed
    finally:
        creator.generate = _live_generate
        creator.ai_provider.chat_completion = _live_completion
        send.set_client(None)
        await client.aclose()


if __name__ == "__main__":
    try:
        passed = asyncio.run(run())
        raise SystemExit(0 if passed else 2)
    except Exception as exc:
        # Keep credentials and sensitive transport error strings out of stdout.
        print("LIVE_CONTENT_TEST: FAIL type=" + type(exc).__name__)
        raise SystemExit(1)

"""Focused regression checks for advisor property messages and navigation."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _reply_texts(markup) -> list[list[str]]:
    return [
        [str(getattr(button, "text", button)) for button in row]
        for row in getattr(markup, "keyboard", [])
    ]


def test_budget_search_skips_purchase_keyboard() -> None:
    from unittest.mock import AsyncMock, patch
    from bot.flows import search
    from bot.state import UserState

    state = UserState()
    with patch.object(search, "send_text", new_callable=AsyncMock) as sent:
        asyncio.run(search.start_budget_search(42, state))
    assert state.trade == "خرید"
    assert state.step == "ptype"
    assert sent.await_count == 1
    assert "search_intro" not in str(sent.await_args)


def _complete_property():
    from bot.api_client import parse_property

    return parse_property({
        "code": "58629",
        "title": "آپارتمان کامل",
        "city": {"name": "تبریز"},
        "area": {"name": "ولیعصر"},
        "space": 125,
        "totalPrice": 8_000_000_000,
        "propertyType": "آپارتمان",
        "relatedRealtor": "مشاور منبع",
        "inputs": {
            "rooms": 3,
            "floor": 4,
            "totalFloors": 8,
            "unitsPerFloor": 2,
            "year": 1402,
            "direction": "شمالی",
            "buildType": "اسکلت فلزی",
            "docType": "شش دانگ",
            "landArea": 250,
            "plotWidth": 10,
            "passage": 12,
            "basementArea": 30,
            "height": 3,
            "frontLength": 11,
            "amenities": ["آسانسور", "پارکینگ", "انباری"],
        },
    })


def test_property_formatting_and_keyboards() -> None:
    from bot import formatting
    from bot import texts as texts_module
    from bot.keyboards import summary_reply, trade_reply
    from bot.texts import TEXTS

    old_name, old_phone = texts_module.ADMIN_NAME, texts_module.ADMIN_PHONE
    try:
        assert TEXTS["prop_warning"] == (
            "🌐 برای مشاهده تصاویر و جزئیات کامل ملک در سایت ملک تبریز، لطفاً قبل از باز کردن لینک، فیلترشکن خود را خاموش کنید."
        )
        prop = _complete_property()
        texts_module.ADMIN_NAME = "مالک اول"
        texts_module.ADMIN_PHONE = "09141234567"
        message = formatting.format_property_local(prop)
        for expected in (
            "آپارتمان کامل", "ولیعصر", "نوع ملک", "تعداد اتاق",
            "شش دانگ", "آسانسور", "مالک اول", "۰۹۱۴۱۲۳۴۵۶۷",
            "🌐 برای مشاهده تصاویر و جزئیات کامل",
            "خاموش کنید.",
        ):
            assert expected in message, expected
        assert "مشاور منبع" not in message

        texts_module.ADMIN_NAME = "مالک دوم"
        texts_module.ADMIN_PHONE = "09351234567"
        second_message = formatting.format_property_local(prop)
        assert "مالک دوم" in second_message
        assert "۰۹۳۵۱۲۳۴۵۶۷" in second_message
        assert "۰۹۱۴۱۲۳۴۵۶۷" not in second_message

        minimal = formatting.format_property_local({"code": "123", "title": "ملک ساده"})
        assert "None" not in minimal
        assert "نوع سند" not in minimal
        assert "متراژ زمین" not in minimal
        assert "با توجه به نوسانات بازار" not in minimal
        share_message = formatting.format_share_template(
            "💥 ملک آزمایشی\n🌟\n🔸 متراژ: ۸۰\n⚠️ هشدار قدیمی",
            "123",
            {"full_link": "https://example.test/property/123"},
        )
        assert "🌐 برای مشاهده تصاویر و جزئیات کامل" in share_message
        assert "⚠️ هشدار قدیمی" not in share_message
        assert "https://example.test/property/123" in share_message

        for markup in (trade_reply(), summary_reply()):
            assert any(TEXTS["btn_menu"] in row for row in _reply_texts(markup))
    finally:
        texts_module.ADMIN_NAME, texts_module.ADMIN_PHONE = old_name, old_phone


async def test_code_lookup_retry() -> None:
    from bot.flows import code as code_flow
    from bot.state import UserState
    from bot.texts import TEXTS

    sent: list[tuple[str, object]] = []
    delivered = []

    async def fake_send_text(_chat_id, text, reply_markup=None, **_kwargs):
        sent.append((text, reply_markup))

    async def fake_typing(_chat_id, _delay=0):
        return None

    async def fake_send_property(prop, _chat_id, **_kwargs):
        delivered.append(prop)

    original = (
        code_flow.send_text,
        code_flow.typing,
        code_flow.send_property,
        code_flow.fetch_property_by_code,
    )
    try:
        code_flow.send_text = fake_send_text
        code_flow.typing = fake_typing
        code_flow.send_property = fake_send_property
        state = UserState(code_step="waiting")

        await code_flow.handle(1, state, "کد نامعتبر")
        assert state.code_step == "waiting"
        assert any(TEXTS["btn_menu"] in row for row in _reply_texts(sent[-1][1]))

        code_flow.fetch_property_by_code = lambda _code: None
        await code_flow.handle(1, state, "99999")
        assert state.code_step == "waiting"

        code_flow.fetch_property_by_code = lambda _code: {"source_unavailable": True}
        await code_flow.handle(1, state, "58629")
        assert state.code_step == "waiting"
        assert any(TEXTS["btn_menu"] in row for row in _reply_texts(sent[-1][1]))

        prop = _complete_property()
        code_flow.fetch_property_by_code = lambda _code: prop
        await code_flow.handle(1, state, "58629")
        assert state.code_step == "found"
        assert delivered == [prop]
        assert state.code_prop["code"] == "58629"
    finally:
        (
            code_flow.send_text,
            code_flow.typing,
            code_flow.send_property,
            code_flow.fetch_property_by_code,
        ) = original


async def test_search_result_send_path() -> None:
    from bot import send as send_module
    from bot import texts as texts_module

    class FakeClient:
        def __init__(self):
            self.messages = []

        async def send_message(self, chat_id, text, **_kwargs):
            self.messages.append((chat_id, text))

    client = FakeClient()
    old_client = send_module.get_client()
    old_fetch = send_module.fetch_share_template
    old_name, old_phone = texts_module.ADMIN_NAME, texts_module.ADMIN_PHONE
    try:
        send_module.set_client(client)
        send_module.fetch_share_template = lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("search result must not require the share endpoint")
        )
        texts_module.ADMIN_NAME = "مالک جست‌وجو"
        texts_module.ADMIN_PHONE = "09147778899"
        prop = _complete_property()
        prop["__source_operation"] = "search"
        prop["template_only"] = True
        await send_module.send_property(prop, 42)
        assert len(client.messages) == 1
        sent_text = client.messages[0][1]
        assert "شش دانگ" in sent_text
        assert "آسانسور" in sent_text
        assert "۰۹۱۴۷۷۷۸۸۹۹" in sent_text
    finally:
        send_module.set_client(old_client)
        send_module.fetch_share_template = old_fetch
        texts_module.ADMIN_NAME, texts_module.ADMIN_PHONE = old_name, old_phone


async def test_main_menu_resets_nested_state() -> None:
    from bot import handler
    from bot.state import get_state, user_state
    from bot.texts import TEXTS

    user_id = 980024
    state = get_state(user_id)
    state.step = "summary"
    state.code_step = "waiting"
    state.visit_step = "phone"
    state.handoff_step = "waiting_phone"
    state.lead_reply_step = "waiting_text"
    state.lead_reply_to = 123
    state.send_active = True
    state.send_buffer = [{"code": "1"}]
    sent = []

    async def fake_send_text(_chat_id, text, reply_markup=None, **_kwargs):
        sent.append((text, reply_markup))

    old_send_text = handler.send_text
    old_save_user = handler._save_user
    old_save_message = handler._save_message
    try:
        handler.send_text = fake_send_text
        handler._save_user = lambda **_kwargs: None
        handler._save_message = lambda *_args, **_kwargs: None
        message = SimpleNamespace(
            text=TEXTS["btn_menu"],
            chat_id=55,
            message_id=77,
            from_user=SimpleNamespace(
                id=user_id,
                first_name="کاربر",
                last_name="",
                username="",
            ),
        )
        await handler.handle_message(message, update_key=88)
        assert state.step == "idle"
        assert state.code_step == "idle"
        assert state.visit_step == "idle"
        assert state.handoff_step == "idle"
        assert state.lead_reply_step == "idle"
        assert not state.send_active
        assert state.send_buffer is None
        assert sent
    finally:
        handler.send_text = old_send_text
        handler._save_user = old_save_user
        handler._save_message = old_save_message
        user_state.pop(user_id, None)


async def test_inline_main_menu_resets_send_state() -> None:
    from bot import callbacks
    from bot.state import get_state, user_state

    user_id = 980025
    state = get_state(user_id)
    state.step = "price_min"
    state.send_active = True
    state.send_buffer = [{"code": "2"}]

    async def noop(*_args, **_kwargs):
        return None

    original = callbacks.answer, callbacks.set_markup, callbacks.send_text
    try:
        callbacks.answer = noop
        callbacks.set_markup = noop
        callbacks.send_text = noop
        call = SimpleNamespace(
            from_user=SimpleNamespace(id=user_id),
            message=SimpleNamespace(chat=SimpleNamespace(id=56)),
        )
        await callbacks.cb_back_menu(call)
        assert state.step == "idle"
        assert not state.send_active
        assert state.send_buffer is None
    finally:
        callbacks.answer, callbacks.set_markup, callbacks.send_text = original
        user_state.pop(user_id, None)


async def async_main() -> None:
    await test_code_lookup_retry()
    await test_search_result_send_path()
    await test_main_menu_resets_nested_state()
    await test_inline_main_menu_resets_send_state()


def main() -> None:
    test_budget_search_skips_purchase_keyboard()
    test_property_formatting_and_keyboards()
    asyncio.run(async_main())
    print(
        "ADVISOR_BOT_REGRESSIONS_SMOKE: PASS "
        "details optional_fields owner_phone menu nested_reset inline_reset search_send code_retry"
    )


if __name__ == "__main__":
    main()

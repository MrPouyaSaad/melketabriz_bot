"""Targeted regression checks for the real property-message pipeline."""

from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def raw_property() -> dict:
    return {
        "code": "58629",
        "title": "فروش آپارتمان مسکونی در باغمیشه",
        "city": {"name": "تبریز"},
        "area": {"name": "باغمیشه"},
        "space": 83,
        "totalPrice": 11_000_000_000,
        "pricePerMeter": 132_530_000,
        "tradeType": {"name": "فروش"},
        "propertyType": {"name": "آپارتمان مسکونی"},
        "isRental": False,
        "images": [],
        "relatedRealtor": "مشاور دیگری از منبع",
        "inputs": {
            "floor": 5,
            "rooms": 1,
            "totalFloors": 6,
            "unitsPerFloor": 2,
            "year": 1388,
            "direction": "جنوبی",
            "buildType": "شخصی ساز",
            "docType": "شش دانگ",
            "amenities": ["آسانسور", "پارکینگ", "نصبیات", "بازسازی شده"],
        },
        "isPublished": True,
    }


SHARE_TEMPLATE = """💥 فروش آپارتمان مسکونی در باغمیشه
🌟 مشخصات ملک:
🔸 متراژ: ۸۳ مترمربع | طبقه: ۵ | تعداد اتاق: ۱
🔸 کل طبقات: ۶ طبقه | تعداد واحد در طبقه: ۲ واحد | سال ساخت: ۱۳۸۸
🔸 موقعیت: جنوبی | نوع ساخت: شخصی ساز | نوع سند: شش دانگ
🔸 آسانسور | پارکینگ | نصبیات | بازسازی شده
—————————————————
⚠️ هشدار منبع
"""


def test_parser_and_formatter() -> None:
    from bot import formatting, texts
    from bot.api_client import parse_property

    prop = parse_property(raw_property())
    assert prop["ptype"] == "آپارتمان مسکونی"
    assert prop["trade_type"] == "فروش"
    assert prop["price_per_meter"] == 132_530_000
    texts.ADMIN_NAME, texts.ADMIN_PHONE = "مهندس احمدی", "09143148717"
    message = formatting.format_share_template(SHARE_TEMPLATE, "58629", prop)
    for expected in ("کل طبقات", "شش دانگ", "آسانسور", "مهندس احمدی", "۰۹۱۴۳۱۴۸۷۱۷"):
        assert expected in message, expected
    assert "مشاور دیگری از منبع" not in message
    assert "۱۱ میلیارد" in formatting.format_property_local(prop)


async def test_sender_uses_share_for_search_and_code() -> None:
    from bot import send, texts
    from bot.api_client import parse_property

    class FakeClient:
        def __init__(self):
            self.messages = []

        async def send_message(self, chat_id, text, **_kwargs):
            self.messages.append(text)

    client = FakeClient()
    old_client = send.get_client()
    old_share = send.fetch_share_template
    old_name, old_phone = texts.ADMIN_NAME, texts.ADMIN_PHONE
    try:
        texts.ADMIN_NAME, texts.ADMIN_PHONE = "مالک واقعی بات", "09140001122"
        send.set_client(client)
        send.fetch_share_template = lambda *_args, **_kwargs: SHARE_TEMPLATE
        for operation in ("search", "code"):
            prop = parse_property(raw_property())
            prop.update({"__source_operation": operation, "template_only": True, "images": []})
            await send.send_property(prop, 42)
        assert len(client.messages) == 2
        for message in client.messages:
            assert "کل طبقات" in message
            assert "آسانسور" in message
            assert "مالک واقعی بات" in message
            assert "۰۹۱۴۰۰۰۱۱۲۲" in message
            assert "مشاور دیگری از منبع" not in message
    finally:
        send.set_client(old_client)
        send.fetch_share_template = old_share
        texts.ADMIN_NAME, texts.ADMIN_PHONE = old_name, old_phone


async def test_final_bale_delivery_normalizes_fresh_and_cached_48003() -> None:
    from unittest.mock import patch
    from bot import send, share_api
    from bot.formatting import PROPERTY_FOOTER

    assert "\n" not in PROPERTY_FOOTER

    old_footer = (
        "⚠️ با توجه به نوسانات بازار، لطفاً قیمت\n"
        "و وضعیت ملک را پیش از بازدید از مشاور\n"
        "مربوطه استعلام فرمایید."
    )
    share_response = (
        "💥 فروش آپارتمان در ولیعصر\n"
        "🌟 مشخصات ملک:\n"
        "🔸 متراژ: ۱۵۶ متر | طبقه: ۲ | تعداد اتاق: ۳\n"
        "💰 قیمت: ۲۸٬۰۰۰٬۰۰۰٬۰۰۰ تومان\n"
        f"{old_footer}"
    )

    class FakeClient:
        def __init__(self):
            self.messages = []

        async def send_message(self, chat_id, text, **_kwargs):
            self.messages.append((chat_id, text))

    class FakeResponse:
        status_code = 200

        def json(self):
            return {"status": "success", "data": {"template": share_response}}

    client = FakeClient()
    old_client, old_share = send.get_client(), send.fetch_share_template
    old_cache = share_api._cache
    previous_cache_file = os.environ.get("BOT_SHARE_CACHE_FILE")
    try:
        with tempfile.TemporaryDirectory(prefix="advisor24-share-48003-") as cache_dir:
            os.environ["BOT_SHARE_CACHE_FILE"] = str(Path(cache_dir) / "share.json")
            share_api._cache = {}
            send.set_client(client)
            send.fetch_share_template = share_api.fetch_share_template
            source = {
                "source_id": "mock-share",
                "source_version": "1",
                "share_api": "https://share.invalid",
            }

            prop = {
                "code": "48003",
                "title": "فروش آپارتمان در ولیعصر",
                "price": 28_000_000_000,
                "price_per_meter": 180_000_000,
                "space": 156,
                "full_link": "https://www.melketabriz.com/p/48003",
                "template_only": True,
                "images": [],
                "__source_config": source,
            }
            with patch.object(share_api.requests, "get", return_value=FakeResponse()) as request:
                await send.send_property(prop, 7001)
                # Simulate an existing v2 disk-cache entry from before the
                # footer change; it must still be usable without another API
                # request and must pass the final Bale boundary.
                share_api._cache = {"v2:mock-share:1:48003": share_response}
                await send.send_property(prop, 7001)
                assert request.call_count == 1
        assert len(client.messages) == 2
        for _chat_id, message in client.messages:
            assert "با توجه به نوسانات بازار" not in message
            assert message.count(PROPERTY_FOOTER) == 1
            assert message.endswith("\n\n" + PROPERTY_FOOTER)
            assert "فروش آپارتمان در ولیعصر" in message
            assert "۲۸ میلیارد تومان" in message
            assert "\n\n💰 قیمت:" not in message
            assert "💰 قیمت: *۲۸ میلیارد تومان*\n📊 هر متر" in message
            assert "📊 هر متر: *۱۸۰ میلیون تومان*\n\n🌟" in message
            assert "🔖 کد آگهی: ۴۸۰۰۳" in message
            assert "https://www.melketabriz.com/p/48003" in message
    finally:
        send.set_client(old_client)
        send.fetch_share_template = old_share
        share_api._cache = old_cache
        if previous_cache_file is None:
            os.environ.pop("BOT_SHARE_CACHE_FILE", None)
        else:
            os.environ["BOT_SHARE_CACHE_FILE"] = previous_cache_file


def test_missing_identity_is_explicit() -> None:
    from bot import formatting, texts

    old_name, old_phone = texts.ADMIN_NAME, texts.ADMIN_PHONE
    try:
        texts.ADMIN_NAME = ""
        texts.ADMIN_PHONE = ""
        message = formatting.format_property_local({"code": "1", "title": "بات تست"})
        assert "مشاور: بات تست" not in message
        assert "اطلاعات تماس مشاور برای این بات ثبت نشده" in message
    finally:
        texts.ADMIN_NAME, texts.ADMIN_PHONE = old_name, old_phone


def test_runtime_owner_profile_isolated() -> None:
    from core.models import Tenant
    from core.runtime import RuntimeSupervisor

    with tempfile.TemporaryDirectory(prefix="advisor24-message-") as directory:
        base = Path(directory)
        supervisor = RuntimeSupervisor(base_dir=base)
        supervisor.runtime_dir = base / "runtime_data"
        owner = Tenant(
            bot_id="owner_a",
            display_name="عنوان بات که نباید نمایش داده شود",
            bot_type="advisor",
            environment="test",
            execution_mode="central",
            config_json=json.dumps({"advisor_name": "مالک الف", "advisor_phone": "09141112233"}, ensure_ascii=False),
        )
        # This test validates only isolated env/config synthesis. The fixture
        # IDs are deliberately not runtime-allowlisted; no child is launched.
        with patch("core.runtime.check_bot_policy"):
            env = supervisor._prepare_env(owner, "test-token")
        runtime_config = json.loads((base / "runtime_data" / "owner_a" / "config.json").read_text(encoding="utf-8"))
        assert runtime_config["admins"][0]["name"] == "مالک الف"
        assert runtime_config["admins"][0]["phone"] == "09141112233"
        assert env["BOT_RUNTIME_ID"] == "owner_a"

        missing = Tenant(
            bot_id="owner_b",
            display_name="بات تست",
            bot_type="advisor",
            environment="test",
            execution_mode="central",
            config_json="{}",
        )
        with patch("core.runtime.check_bot_policy"):
            supervisor._prepare_env(missing, "test-token")
        missing_config = json.loads((base / "runtime_data" / "owner_b" / "config.json").read_text(encoding="utf-8"))
        assert not missing_config.get("admins")


def test_legacy_share_footer_is_normalized_and_price_precedes_details() -> None:
    from bot import formatting

    old_footer = (
        "⚠️ با توجه به نوسانات بازار، لطفاً قیمت\n"
        "و وضعیت ملک را پیش از بازدید از مشاور\n"
        "مربوطه استعلام فرمایید."
    )
    message = formatting.format_share_template(
        "💥 *فروش آپارتمان*\n🌟 مشخصات ملک:\n🔸 متراژ: ۱۵۶ متر\n" + old_footer,
        "58629",
        {"price": 28_000_000_000, "space": 156, "price_per_meter": 180_000_000},
    )
    assert "با توجه به نوسانات بازار" not in message
    assert "🌐 برای مشاهده تصاویر و جزئیات کامل" in message
    assert message.index("قیمت") < message.index("مشخصات ملک")
    assert message.count("قیمت") == 1


def main() -> None:
    test_parser_and_formatter()
    test_legacy_share_footer_is_normalized_and_price_precedes_details()
    asyncio.run(test_sender_uses_share_for_search_and_code())
    asyncio.run(test_final_bale_delivery_normalizes_fresh_and_cached_48003())
    test_missing_identity_is_explicit()
    test_runtime_owner_profile_isolated()
    print("PROPERTY_MESSAGE_REGRESSIONS: PASS parser share_search code_owner_isolation missing_identity")


if __name__ == "__main__":
    main()

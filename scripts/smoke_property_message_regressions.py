"""Targeted regression checks for the real property-message pipeline."""

from __future__ import annotations

import asyncio
import json
import sys
import tempfile
from pathlib import Path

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
        supervisor._prepare_env(missing, "test-token")
        missing_config = json.loads((base / "runtime_data" / "owner_b" / "config.json").read_text(encoding="utf-8"))
        assert not missing_config.get("admins")


def main() -> None:
    test_parser_and_formatter()
    asyncio.run(test_sender_uses_share_for_search_and_code())
    test_missing_identity_is_explicit()
    test_runtime_owner_profile_isolated()
    print("PROPERTY_MESSAGE_REGRESSIONS: PASS parser share_search code_owner_isolation missing_identity")


if __name__ == "__main__":
    main()

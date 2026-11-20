"""Regression smoke test for per-bot advisor identity in property messages."""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def main() -> None:
    from bot import formatting
    from bot import texts as texts_module
    from core.models import Tenant
    from core.runtime import RuntimeSupervisor

    previous_name = texts_module.ADMIN_NAME
    previous_phone = texts_module.ADMIN_PHONE
    try:
        texts_module.ADMIN_NAME = "صاحب بات آزمایشی"
        texts_module.ADMIN_PHONE = "09141234567"
        prop = {"code": "58629", "title": "آگهی آزمایشی", "realtor": "مشاورِ منبعِ اشتباه"}
        local_text = formatting.format_property_local(prop)
        assert "صاحب بات آزمایشی" in local_text
        assert "۰۹۱۴۱۲۳۴۵۶۷" in local_text
        assert "مشاورِ منبعِ اشتباه" not in local_text

        template = "💥 آگهی آزمایشی\n🌟\n📐 متراژ: ۱۰۰\n💰 قیمت: ۱۰۰۰"
        share_text = formatting.format_share_template(template, "58629", prop)
        assert "صاحب بات آزمایشی" in share_text
        assert "۰۹۱۴۱۲۳۴۵۶۷" in share_text
        assert "مشاورِ منبعِ اشتباه" not in share_text
    finally:
        texts_module.ADMIN_NAME = previous_name
        texts_module.ADMIN_PHONE = previous_phone

    with tempfile.TemporaryDirectory(prefix="advisor24-contact-") as temp:
        base = Path(temp)
        (base / "config.json").write_text(
            json.dumps({"admins": [{"name": "مشاورِ باتِ دیگر", "chat_id": 999}]}, ensure_ascii=False),
            encoding="utf-8",
        )
        supervisor = RuntimeSupervisor(base_dir=base)
        supervisor.runtime_dir = base / "runtime_data"
        tenant = Tenant(
            bot_id="contact_test_bot",
            display_name="مالک بات تست",
            bot_type="advisor",
            environment="test",
            execution_mode="central",
            config_json=json.dumps({
                "bot_type": "advisor",
                "environment": "test",
                "advisor_name": "مالک بات تست",
                "advisor_phone": "09351234567",
            }, ensure_ascii=False),
        )
        supervisor._prepare_env(tenant, "test-token")
        runtime_config = json.loads((base / "runtime_data" / tenant.bot_id / "config.json").read_text(encoding="utf-8"))
        primary = runtime_config["admins"][0]
        assert primary["name"] == "مالک بات تست"
        assert primary["name"] != "مشاورِ باتِ دیگر"
        assert primary["phone"] == "09351234567"
        assert "chat_id" not in primary

    print("ADVISOR_CONTACT_SMOKE: PASS source_realtor_never_used runtime_identity_isolated")


if __name__ == "__main__":
    main()

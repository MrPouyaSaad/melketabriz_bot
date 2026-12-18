"""Synthetic regression for explicit citywide purchase preferences."""
import json
import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from apps.web import central_conversation as conversation
from ai_chat.core.ai_chat_crm import merge_requirements


class FakeCRM:
    def __init__(self):
        self.needs = {}
        self.priorities = []

    def customer_case(self, _token):
        return {"requirements": dict(self.needs), "preferences": {"priorities": self.priorities},
                "needs_updated_at": 1, "suggested_codes": []}

    def merge_conversation_needs(self, _token, changes, priorities, _version):
        self.needs = merge_requirements(self.needs, changes)
        if priorities is not None:
            self.priorities = priorities
        return dict(self.needs)

    def suggest_for_customer(self, *_args):
        return None


class CitywideConversationTests(unittest.IsolatedAsyncioTestCase):
    async def test_area_resolution_reply_uses_current_advisor_prompt(self):
        crm = FakeCRM()
        captured = []

        async def fake_reply(messages, *, system_prompt):
            captured.append((messages, system_prompt))
            yield {"text": "نام ولیعصر با فهرست فعال تطبیق نشد؛ نام دقیق‌تر مدنظرتونه؟"}

        async def fake_extract(*_args):
            return conversation.Extracted(area_names=["ولیعصر"])

        async def fake_resolve(*_args):
            return None, {"reason": "unknown", "unknown": ["ولیعصر"], "ambiguous": []}

        with patch.dict(os.environ, {"ADVISOR24_CENTRAL_AI_ENABLED": "1"}), \
             patch.object(conversation, "CentralCRM", return_value=crm), \
             patch.object(conversation, "extract_latest", fake_extract), \
             patch.object(conversation, "_resolve_area_ids", fake_resolve), \
             patch.object(conversation, "stream_answer", fake_reply):
            parts = [part async for part in conversation.central_answer(
                [{"role": "user", "content": "یه واحد میخوام در ولیعصر"}],
                "synthetic-token",
                SimpleNamespace(record_property_cards=lambda *_args: None),
            )]

        self.assertIn("تطبیق نشد", parts[0]["text"])
        self.assertEqual(captured[0][1], conversation.SYSTEM_PROMPT)

    async def test_sequence_keeps_purchase_and_searches_whole_city(self):
        crm = FakeCRM()
        calls = []

        def fake_search(needs):
            calls.append(dict(needs))
            return []

        with patch.dict(os.environ, {"ADVISOR24_CENTRAL_AI_ENABLED": "0"}), \
             patch.object(conversation, "CentralCRM", return_value=crm), \
             patch("apps.web.central_customer_routes.candidate_properties", side_effect=fake_search):
            replies = []
            for message in ("حدود 40 میلیارد پول دارم چیکار کنم باهاش؟",
                            "خرید ولی ارزشمند باشه و زیر قیمت",
                            "بالا شهر میخوام فرق نمیکنه فقط زیر قیمت باشه",
                            "هر محله ای"):
                parts = [part async for part in conversation.central_answer(
                    [{"role": "user", "content": message}], "synthetic-token",
                    SimpleNamespace(record_property_cards=lambda *_args: None))]
                replies.append("".join(part.get("text", "") for part in parts))

        self.assertEqual(crm.needs["transaction"], "buy")
        self.assertEqual(crm.needs["budget_max"], 40_000_000_000)
        self.assertTrue(crm.needs["whole_city"])
        self.assertEqual(crm.needs["soft_preferences"], ["upper_city"])
        self.assertEqual(crm.priorities, ["price"])
        self.assertEqual(len(calls), 2)
        self.assertIn("بودجه‌ای", replies[0])
        self.assertIn("واقعاً ارزشمند", replies[1])
        self.assertNotIn("کدوم محله", replies[-1])
        self.assertNotIn("خرید می‌خواید یا", replies[-1])
        self.assertIn("زیرِ قیمت بودن", replies[-1])

    async def test_empty_model_extraction_preserves_explicit_citywide_choice(self):
        async def empty_answer(*_args, **_kwargs):
            yield {"text": "{}"}

        with patch.dict(os.environ, {"ADVISOR24_CENTRAL_AI_ENABLED": "1"}), \
             patch.object(conversation, "stream_answer", empty_answer), \
             patch.object(conversation, "area_options_for_bot", return_value={
                 "areas": [{"id": "synthetic-valiasr", "name": "ولیعصر"}]}):
            extracted = await conversation.extract_latest("هر محله ای", {"transaction": "buy"})
        self.assertTrue(extracted.whole_city)

        with patch.dict(os.environ, {"ADVISOR24_CENTRAL_AI_ENABLED": "1"}), \
             patch.object(conversation, "stream_answer", empty_answer), \
             patch.object(conversation, "area_options_for_bot", return_value={
                 "areas": [{"id": "synthetic-valiasr", "name": "ولیعصر"}]}):
            budget = await conversation.extract_latest("حدود 40 میلیارد پول دارم", {})
        self.assertEqual(budget.budget_max, 40_000_000_000)

    async def test_extraction_receives_names_but_not_area_ids(self):
        captured = []

        async def canonical_answer(messages, *, system_prompt):
            captured.append((json.loads(messages[0]["content"]), system_prompt))
            # Simulate the model choosing a more-specific, but unmentioned,
            # official neighbor instead of the exact area the customer typed.
            yield {"text": json.dumps({"area_names": ["ولیعصر جنوبی"]}, ensure_ascii=False)}

        with patch.dict(os.environ, {"ADVISOR24_CENTRAL_AI_ENABLED": "1"}), \
             patch.object(conversation, "stream_answer", canonical_answer), \
             patch.object(conversation, "area_options_for_bot", return_value={
                 "areas": [
                     {"id": "private-source-id", "name": "ولیعصر"},
                     {"id": "private-source-id-2", "name": "ولیعصر جنوبی"},
                     {"id": "private-source-id-3", "name": "ولیعصر 2"},
                 ]}) as area_source:
            extracted = await conversation.extract_latest("یه واحد در ولیعصر", {})

        area_source.assert_called_once_with("tenant_001", cached_only=True)
        self.assertEqual(extracted.area_names, ["ولیعصر"])
        self.assertEqual(
            captured[0][0]["available_areas"],
            ["ولیعصر", "ولیعصر جنوبی", "ولیعصر 2"],
        )
        self.assertNotIn("private-source-id", json.dumps(captured[0][0], ensure_ascii=False))

    def test_explicit_area_matching_prefers_full_official_name(self):
        official = ["ولیعصر", "ولیعصر جنوبی", "ولیعصر 2"]
        self.assertEqual(
            conversation._explicit_area_mentions("واحد در ولیعصر جنوبی", official),
            ["ولیعصر جنوبی"],
        )
        self.assertEqual(
            conversation._explicit_area_mentions("واحد در ولیعصر شمالی", official),
            [],
        )

    def test_property_card_uses_share_format_and_hides_internal_fields(self):
        candidate = {
            "code": "123456",
            "area_name": "توانیر",
            "price": 15_000_000_000,
            "area": 100,
            "floor": 4,
            "rooms": 2,
        }
        template = """💥 **فروش آپارتمان مسکونی در توانیر**
────────────
💰 قیمت: ۱۵,۰۰۰,۰۰۰,۰۰۰
🌟 مشخصات ملک
🔸 متراژ: ۱۰۰
🔸 طبقه: ۴
🔸 تعداد اتاق: ۲
🔸 فروشنده تمایلی به معاوضه ندارد.
🔸 مشاور: نام خصوصی
🔖 کد آگهی: ۱۲۳۴۵۶
🔗 مشاهده کامل: https://example.com/123456
🌐 فیلترشکن را خاموش کنید"""

        display_text = conversation._format_chat_property_text(
            "123456",
            candidate,
            {"description": "فروشنده تمایلی به معاوضه ندارد."},
            template,
        )
        card = conversation._build_ui_card(
            {},
            candidate,
            display_text=display_text,
            images=["https://cdn.obizim.ir/property/1.webp"],
        )

        self.assertIn("فروش آپارتمان مسکونی در توانیر", card["display_text"])
        self.assertIn("هر متر", card["display_text"])
        self.assertIn("فروشنده تمایلی به معاوضه ندارد", card["display_text"])
        self.assertNotIn("کد آگهی", card["display_text"])
        self.assertNotIn("۱۲۳۴۵۶", card["display_text"])
        self.assertNotIn("نام خصوصی", card["display_text"])
        self.assertNotIn("example.com", card["display_text"])
        self.assertNotIn("فیلترشکن", card["display_text"])
        self.assertEqual(card["images"], ["https://cdn.obizim.ir/property/1.webp"])

    def test_chat_card_assets_use_share_api_and_published_gallery(self):
        source = {"source_id": "tenant-source", "source_version": "1"}
        template = "💥 فروش آپارتمان در توانیر"
        gallery = [{"image": "https://cdn.obizim.ir/property/2.webp"}]

        with patch("core.property_selection.delivery_source", return_value=source), \
             patch("bot.share_api.fetch_share_template_result", return_value={
                 "status": "available", "code": "654321", "template": template,
             }) as share_fetch, \
             patch("bot.api_client.fetch_images_by_code", return_value=(gallery, "ok")) as image_fetch:
            fetched_template, images = conversation._load_chat_share_assets("654321")

        self.assertEqual(fetched_template, template)
        self.assertEqual(images, ["https://cdn.obizim.ir/property/2.webp"])
        share_fetch.assert_called_once_with("654321", use_cache=True, source=source)
        image_fetch.assert_called_once_with("654321", source=source, return_status=True)

    def test_citywide_search_uses_existing_all_areas_filter(self):
        from apps.web.central_customer_routes import candidate_properties

        seen = []

        def selection(_bot_id, filters, **_kwargs):
            seen.append(filters)
            return SimpleNamespace(properties=[], freshness="fresh")

        with patch("core.property_selection.select_filters", side_effect=selection), \
             patch("apps.web.central_customer_routes.staging_phone.enabled", return_value=False):
            result = candidate_properties({"transaction": "buy", "budget_max": 40_000_000_000,
                                           "whole_city": True})
        self.assertEqual(result, [])
        self.assertTrue(seen[0]["area_all_selected"])
        self.assertNotIn("area_ids", seen[0])
        self.assertNotIn("whole_city", conversation._local_extract_fallback("پارکینگ فرقی نداره"))


if __name__ == "__main__":
    unittest.main()

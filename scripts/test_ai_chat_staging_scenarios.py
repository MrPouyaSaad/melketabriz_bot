"""Twenty synthetic MT-REAL-CUSTOMER-01 checks; never calls a paid provider."""
import asyncio
import os
import unittest
from unittest.mock import patch

from ai_chat.core import ai_chat_provider as provider
from ai_chat.core.ai_chat_prompt import SYSTEM_PROMPT, VERSION


SCENARIOS = [
    "بودجه و محله مشخص است.", "بودجه نامشخص است.", "محله نامشخص است.",
    "آپارتمان سه خوابه می‌خواهم.", "فایل مناسب پیدا نشد.", "فایل 59181 را می‌پسندم.",
    "فایل اول را می‌پسندم.", "دو فایل را می‌پسندم.", "سه فایل را می‌پسندم.",
    "چهار فایل را می‌پسندم.", "برای فایل 59181 بازدید می‌خواهم.",
    "فقط درباره قیمت سؤال دارم.", "قیمت زیاد است.", "امکانات پارکینگ مهم است.",
    "شماره‌ام را با رضایت می‌دهم.", "شماره نمی‌دهم.", "بازدید را لغو می‌کنم.",
    "همان درخواست را دوباره می‌فرستم.", "پاسخ کوتاه می‌خواهم.", "لطفاً جمع‌بندی و قدم بعد را بگو.",
]


class SyntheticScenarioTests(unittest.TestCase):
    def test_versioned_role_and_workflow_prompt(self):
        self.assertEqual(VERSION, "melketabriz-ai-chat-v5")
        self.assertIn("مشاور حرفه‌ای املاک تبریز", SYSTEM_PROMPT)
        self.assertIn("core.property_selection.select_filters", SYSTEM_PROMPT)
        self.assertIn("core.area_source.area_options_for_bot", SYSTEM_PROMPT)
        self.assertIn("حداکثر سه کارت", SYSTEM_PROMPT)
        self.assertIn("فقط پس از تأیید سرور", SYSTEM_PROMPT)
        self.assertFalse(provider.MODEL.startswith("openai/"))

    def test_twenty_mock_scenarios_without_external_call(self):
        async def collect(text):
            return [part async for part in provider.stream_answer([{"role": "user", "content": text}])]

        with patch.dict(os.environ, {"ADVISOR24_AI_CHAT_MOCK": "1"}, clear=False):
            for scenario in SCENARIOS:
                with self.subTest(scenario=scenario):
                    result = asyncio.run(collect(scenario))
                    output = "".join(part.get("text", "") for part in result)
                    self.assertTrue(output)
                    self.assertNotIn("http", output.lower())
                    self.assertNotIn("$", output)

    def test_mock_does_not_require_api_key(self):
        async def collect():
            return [part async for part in provider.stream_answer([])]

        with patch.dict(os.environ, {"ADVISOR24_AI_CHAT_MOCK": "1", "FREE_AI_API_KEY": ""}, clear=False):
            self.assertTrue(asyncio.run(collect()))


if __name__ == "__main__":
    unittest.main()

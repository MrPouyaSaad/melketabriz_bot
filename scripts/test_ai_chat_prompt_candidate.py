"""Five synthetic checks for the inactive AI Chat prompt candidate.

No model provider, live area service, or public endpoint is contacted here.
The model responses and area directory are fixtures by design.
"""

import asyncio
import json
import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import HTTPException

from apps.web import central_conversation as conversation
from core import area_source
from ai_chat.core.ai_chat_prompt import SYSTEM_PROMPT as CURRENT_PROMPT
from ai_chat.core.ai_chat_prompt_candidate import (
    EXTRACTION_AREA_RULE,
    SYSTEM_PROMPT as CANDIDATE_PROMPT,
    VERSION as CANDIDATE_VERSION,
    canonicalize_candidate_area_names,
)


SYNTHETIC_AREAS = [
    {"id": "synthetic-valiasr", "name": "ولیعصر"},
    {"id": "synthetic-ellgoli", "name": "ائل گلی"},
]


class _ConversationCRM:
    def customer_case(self, _token):
        return {
            "requirements": {
                "transaction": "buy",
                "area_ids": ["synthetic-valiasr"],
                "budget_max": 40_000_000_000,
            },
            "preferences": {"priorities": []},
            "needs_updated_at": 7,
            "suggested_codes": [],
        }

    def suggest_for_customer(self, *_args):
        return None

    def merge_conversation_needs(self, _token, changes, _priorities, _version):
        return {**self.customer_case("synthetic-token")["requirements"], **changes}


class CandidatePromptScenarioTests(unittest.IsolatedAsyncioTestCase):
    async def test_01_typo_and_two_neighborhoods(self):
        async def canonical_mock(messages, *, system_prompt):
            del messages
            self.assertIs(system_prompt, conversation.PROMPT)
            yield {"text": json.dumps(
                {"area_names": ["ولیعصر", "ائل گلی"]}, ensure_ascii=False)}

        with patch.dict(os.environ, {"ADVISOR24_CENTRAL_AI_ENABLED": "1"}), \
                patch.object(conversation, "stream_answer", canonical_mock), \
                patch.object(conversation, "area_options_for_bot", return_value={
                    "areas": SYNTHETIC_AREAS}):
            current = await conversation.extract_latest(
                "یک واحد در والبهعصر یا ایل‌گلی می‌خواهم", {})

        candidate_names, unresolved = canonicalize_candidate_area_names(
            ["ولیعصر", "ائل گلی"], SYNTHETIC_AREAS)
        current_resolution = area_source.resolve_area_names(SYNTHETIC_AREAS, current.area_names)
        candidate_resolution = area_source.resolve_area_names(SYNTHETIC_AREAS, candidate_names)

        self.assertEqual(current.area_names, ["ائل گلی"])
        self.assertEqual(current_resolution["area_ids"], ["synthetic-ellgoli"])
        self.assertEqual(candidate_names, ["ولیعصر", "ائل گلی"])
        self.assertEqual(unresolved, [])
        self.assertEqual(candidate_resolution["area_ids"], [
            "synthetic-valiasr", "synthetic-ellgoli"])
        self.assertIn("والبهعصر یا ایل‌گلی", EXTRACTION_AREA_RULE)
        self.assertIn("نام‌های متمایز را یکی نکن", EXTRACTION_AREA_RULE)

    async def test_02_do_not_repeat_answered_question(self):
        known = {
            "transaction": "buy",
            "area_ids": ["synthetic-valiasr"],
            "budget_max": 40_000_000_000,
        }
        current_output = conversation._advisor_question(known)

        self.assertEqual(
            current_output,
            "شرایطی که گفتید رو در نظر دارم و گزینه‌های موجود رو بررسی می‌کنم.")
        self.assertNotIn("؟", current_output)
        self.assertIn("دوباره نپرس", CANDIDATE_PROMPT)
        self.assertIn("در هر نوبت فقط یک سؤال ضروری", CANDIDATE_PROMPT)

    async def test_03_empty_results_are_not_search_errors(self):
        async def extract_without_changes(*_args):
            return conversation.Extracted()

        async def run_with_search(search):
            with patch.dict(os.environ, {"ADVISOR24_CENTRAL_AI_ENABLED": "0"}), \
                    patch.object(conversation, "CentralCRM", return_value=_ConversationCRM()), \
                    patch.object(conversation, "extract_latest", extract_without_changes), \
                    patch("apps.web.central_customer_routes.candidate_properties", side_effect=search):
                parts = [part async for part in conversation.central_answer(
                    [{"role": "user", "content": "جست‌وجو را انجام بده"}],
                    "synthetic-token",
                    SimpleNamespace(record_property_cards=lambda *_args: None),
                )]
            return "".join(part.get("text", "") for part in parts)

        no_matches = await run_with_search(lambda _needs: [])

        def search_error(_needs):
            raise HTTPException(503, "synthetic search failure")

        failed_search = await run_with_search(search_error)

        self.assertIn("فایل منطبقی پیدا نشد", no_matches)
        self.assertIn("اگر شرط مهم دیگری دارید", no_matches)
        self.assertNotIn("پیدا نشد", failed_search)
        self.assertIn("نمی‌تونم فایل منطبق رو تأیید کنم", failed_search)
        self.assertIn("یک تغییر مشخص", CANDIDATE_PROMPT)


if __name__ == "__main__":
    unittest.main()

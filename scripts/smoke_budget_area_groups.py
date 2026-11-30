"""Focused checks for the budget-search area classes."""

from __future__ import annotations

import asyncio
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bot.areas import AREA_GROUP_LABELS, AREAS_GROUPS, area_ids_for_groups, build_groups_menu_text
from bot.keyboards import groups_reply_keyboard
from bot.state import UserState
from bot.flows import search


EXPECTED_COUNTS = {1: 6, 2: 12, 3: 10, 4: 4}


def source_catalog_ids() -> set[str]:
    snapshots = sorted((ROOT / "runtime_data" / "test_bot" / "areas").glob("snapshot-*.json"))
    if not snapshots:
        raise AssertionError("test bot area catalog snapshot is missing")
    payload = json.loads(snapshots[-1].read_text(encoding="utf-8"))
    return {str(item["id"]) for item in payload["areas"]}


class BudgetAreaGroupsTest(unittest.TestCase):
    def test_counts_are_unique_and_present_in_catalog(self):
        ids = []
        catalog_ids = source_catalog_ids()
        for group_id, expected_count in EXPECTED_COUNTS.items():
            group_ids = area_ids_for_groups([group_id])
            self.assertEqual(len(group_ids), expected_count)
            self.assertEqual(len(group_ids), len(set(group_ids)))
            self.assertTrue(set(group_ids) <= catalog_ids)
            ids.extend(group_ids)

        self.assertEqual(len(ids), 32)
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(set(ids), set().union(*(set(area_ids_for_groups([gid])) for gid in EXPECTED_COUNTS)))

    def test_message_and_reply_keyboard_are_the_new_four_class_ui(self):
        message = build_groups_menu_text(UserState())
        for label in (
            "✨ *ممتاز و فوق‌لوکس (A+)*",
            "💎 *لوکس و اعیان‌نشین (A)*",
            "🌟 *مرغوب و متوسط رو به بالا (B+)*",
            "🏡 *متوسط و خوش‌نشین (B)*",
        ):
            self.assertIn(label, message)

        keyboard = groups_reply_keyboard()
        rows = [[button.text for button in row] for row in keyboard.keyboard]
        self.assertEqual(rows[:2], [
            [AREA_GROUP_LABELS[1], AREA_GROUP_LABELS[2]],
            [AREA_GROUP_LABELS[3], AREA_GROUP_LABELS[4]],
        ])
        self.assertEqual(rows[2], ["برگشت به مرحله قبل", "🏠 منوی اصلی"])

    def test_each_button_populates_ids_and_goes_to_summary(self):
        async def run():
            for group_id, label in AREA_GROUP_LABELS.items():
                state = UserState(step="area_pick")
                summary_calls = []

                async def fake_summary(chat_id, current_state):
                    summary_calls.append((chat_id, current_state))
                    current_state.step = "summary"

                with patch.object(search, "ask_summary", new=fake_summary):
                    await search.handle_area_pick(99, state, label)

                self.assertEqual(state.area_ids, area_ids_for_groups([group_id]))
                self.assertEqual(state.area_groups_selected, [group_id])
                self.assertEqual(state.step, "summary")
                self.assertEqual(len(summary_calls), 1)

        asyncio.run(run())

    def test_existing_filter_contract_is_unchanged(self):
        state = UserState(
            trade="خرید",
            ptype="آپارتمان",
            space_min=80,
            space_max=150,
            price_min=1_000_000_000,
            price_max=5_000_000_000,
            area_ids=area_ids_for_groups([2]),
        )
        params = search.build_api_params(state)
        self.assertEqual(params["area"], ",".join(state.area_ids))
        self.assertEqual(params["inputs[space][gte]"], 80)
        self.assertEqual(params["inputs[space][lte]"], 150)
        self.assertEqual(params["inputs[totalPrice][gte]"], 1_000_000_000)
        self.assertEqual(params["inputs[totalPrice][lte]"], 5_000_000_000)


if __name__ == "__main__":
    unittest.main(verbosity=2)

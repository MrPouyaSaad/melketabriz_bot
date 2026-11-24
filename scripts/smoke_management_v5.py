"""Focused regression checks for the V5 Bale management navigation."""
from __future__ import annotations

import asyncio
import unittest
from unittest.mock import AsyncMock, patch

from scripts.smoke_management import Tests as BaseTests, M, S, session_scope
from bot.owner_features import set_current_user


class ManagementV5Tests(unittest.TestCase):
    # Reuse only the fixture lifecycle/helpers; do not inherit the legacy
    # test methods whose assertions intentionally describe the V4 keyboard.
    setUpClass = BaseTests.setUpClass
    setUp = BaseTests.setUp
    tearDown = BaseTests.tearDown
    tenant = BaseTests.tenant
    invite = BaseTests.invite
    verified = BaseTests.verified
    resolve = BaseTests.resolve
    @staticmethod
    def labels(mock_send):
        markup = mock_send.call_args.kwargs["reply_markup"]
        return [button.text for row in markup.inline_keyboard for button in row]

    def test_owner_main_menu_has_one_management_entry(self):
        from bot.keyboards import main_reply
        set_current_user("101")
        labels = [button.text for row in main_reply().keyboard for button in row]
        self.assertIn("🛠 مدیریت بات", labels)
        self.assertNotIn("📊 آمار بات", labels)
        self.assertNotIn("⚙️ تنظیمات من", labels)

    def test_delegated_visibility_comes_from_effective_permissions(self):
        from bot.flows import management as flow

        actor, _ = self.invite(("analytics.view", "links.create"), "303")
        with patch.object(flow, "send_text", new_callable=AsyncMock) as send, \
             patch.object(flow, "get_client", return_value=None):
            asyncio.run(flow.show(303, actor))
            labels = self.labels(send)
        self.assertIn("📊 آمار بات", labels)
        self.assertIn("🔗 لینک‌ساز", labels)
        self.assertNotIn("👥 ادمین‌ها", labels)
        self.assertNotIn("📅 ارسال زمان‌دار", labels)

    def test_publishing_jobs_snapshot_is_real_and_entity_first(self):
        key = self.verified()
        selection = {"properties": [{"code": "1", "title": "ملک"}], "missing_codes": [], "invalid_codes": []}
        with session_scope() as db:
            job = M.save_job(db, self.tenant(db), self.actor,
                             {"destination_ids": [key], "schedule_type": "daily", "local_time": "09:00"},
                             selection)
        state = S.snapshot("managed_a", self.actor, "publishing_jobs")
        self.assertTrue(any(row["id"] == job["id"] for row in state["jobs"]))

    def test_publishing_list_has_entities_before_actions(self):
        key = self.verified()
        selection = {"properties": [{"code": "1", "title": "ملک"}], "missing_codes": [], "invalid_codes": []}
        with session_scope() as db:
            M.save_job(db, self.tenant(db), self.actor,
                       {"destination_ids": [key], "schedule_type": "daily", "local_time": "09:00"}, selection)
        from bot.flows import management as flow
        with patch.object(flow, "send_text", new_callable=AsyncMock) as send, \
             patch.object(flow, "get_client", return_value=None):
            asyncio.run(flow.show(101, self.actor, "publishing_jobs"))
            labels = self.labels(send)
        self.assertTrue(any(label.startswith("برنامه 1") for label in labels))
        self.assertNotIn("⏸ توقف", labels)
        self.assertNotIn("🗑 لغو برنامه", labels)


del BaseTests


if __name__ == "__main__":
    unittest.main(verbosity=2)

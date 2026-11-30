"""Targeted tests for the «مدیریت و ابزارها» title and the «محتواساز» tool."""
from __future__ import annotations

import asyncio
import os
import sys
import time
import urllib.error
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch
from types import SimpleNamespace as NS

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import ai_provider, content_creator
from core import management_access as access
from bot.flows import management as flow


class _Actor:
    def __init__(self, bale_id="1"):
        self.bale_id = bale_id
        self.key = bale_id


class TitleAndMenuTest(unittest.TestCase):
    def test_title_and_backward_compatible_entry(self):
        self.assertEqual(flow.MENU_TITLE, "🛠 مدیریت و ابزارها")
        self.assertEqual(flow.ENTRY, "🛠 مدیریت و ابزارها")
        for value in ("🛠 مدیریت و ابزارها", "مدیریت و ابزارها", "🛠 مدیریت بات", "مدیریت بات"):
            self.assertTrue(flow.is_management_entry(value), value)
        self.assertFalse(flow.is_management_entry("سلام"))

    def test_menu_shows_content_only_for_admin(self):
        async def run(allowed):
            with patch.object(flow, "can_manage", return_value=allowed), \
                 patch.object(flow.service, "snapshot", return_value={"permissions": []}), \
                 patch.object(flow, "screen", new_callable=AsyncMock) as screen:
                await flow.show(1, _Actor(), "menu")
                title = screen.call_args.args[2]
                raw_buttons = screen.call_args.args[3]
                labels = set()
                op = set()
                for item in raw_buttons:
                    if isinstance(item, dict):
                        labels.add(item.get("text"))
                        op.add(item.get("callback_data"))
                    else:
                        labels.add(item[0])
                        op.add(item[1])
                self.assertIn(flow.MENU_TITLE, title)
                return labels, op

        labels_admin, op_admin = asyncio.run(run(True))
        self.assertIn("✍️ محتواساز", labels_admin)
        self.assertIn("content", op_admin)
        labels_user, op_user = asyncio.run(run(False))
        self.assertNotIn("✍️ محتواساز", labels_user)
        self.assertNotIn("content", op_user)

    def test_content_backend_denies_normal_user(self):
        with patch.object(flow, "can_manage", return_value=False):
            with self.assertRaises(access.AccessDenied):
                asyncio.run(flow.perform(1, _Actor(), "content", {}))


class ProviderTest(unittest.TestCase):
    def test_http_status_mapping(self):
        self.assertEqual(ai_provider._map_http_status(401), "unauthorized")
        self.assertEqual(ai_provider._map_http_status(402), "payment_required")
        self.assertEqual(ai_provider._map_http_status(429), "rate_limited")
        self.assertEqual(ai_provider._map_http_status(500), "server_error")
        self.assertEqual(ai_provider._map_http_status(418), "http_error")

    def test_missing_key(self):
        with patch.dict(os.environ, {"FREE_AI_API_KEY": ""}):
            result = asyncio.run(content_creator.generate("متن"))
        self.assertFalse(result["ok"])
        self.assertEqual(result["error_code"], "missing_key")

    def test_generate_success_mocked(self):
        with patch.object(ai_provider, "chat_completion", return_value="محتوای تبلیغاتی"):
            result = asyncio.run(content_creator.generate("متن"))
        self.assertTrue(result["ok"])
        self.assertEqual(result["text"], "محتوای تبلیغاتی")

    def test_generate_error_mocked(self):
        def boom(*_a, **_k):
            raise ai_provider.AIError("rate_limited", 429)

        with patch.object(ai_provider, "chat_completion", side_effect=boom):
            result = asyncio.run(content_creator.generate("متن"))
        self.assertFalse(result["ok"])
        self.assertEqual(result["error_code"], "rate_limited")

    def test_prompt_has_four_groups(self):
        messages = content_creator.build_messages("متن خام")
        system = messages[0]["content"]
        for title, _items in content_creator.ARCHITECTURE_GROUPS:
            self.assertIn(title, system)
        self.assertEqual(messages[1]["content"], "متن خام")
        self.assertEqual(len(content_creator.ARCHITECTURE_GROUPS), 4)

    def test_split_long_message(self):
        text = "سطر تبلیغاتی\n" * 2000
        chunks = content_creator.split_message(text, limit=3500)
        self.assertGreater(len(chunks), 1)
        for chunk in chunks:
            self.assertLessEqual(len(chunk), 3500)
        self.assertEqual("".join(chunks), text)

    def test_real_api_when_key_present(self):
        if os.getenv("RUN_REAL_AI_TEST") != "1":
            self.skipTest("real API test is opt-in; set RUN_REAL_AI_TEST=1")
        if not (os.getenv("FREE_AI_API_KEY") or "").strip():
            self.skipTest("FREE_AI_API_KEY not set; real API test skipped")
        result = asyncio.run(content_creator.generate(
            "آپارتمان ۱۲۰ متری در تبریز، پذیرایی بزرگ یکدست، آشپزخانه رو به تراس، دو اتاق‌خواب بزرگ", timeout=30))
        if not result["ok"]:
            self.fail("real chabok/free call failed: " + str(result.get("error_code")))
        self.assertTrue(result["text"].strip())
        print(f"real_api_latency_ms={result.get('latency_ms', 'unknown')}")


class ContentFlowTest(unittest.TestCase):
    def setUp(self):
        flow._content_sessions.clear()
        flow._inputs.clear()

    @staticmethod
    def _labels(screen_mock):
        raw = screen_mock.call_args.args[3]
        labels = set()
        for item in raw:
            if isinstance(item, dict):
                labels.add(item.get("text"))
            else:
                labels.add(item[0])
        return labels

    def test_menu_is_two_column(self):
        async def run():
            with patch.object(flow, "can_manage", return_value=True), \
                 patch.object(flow.service, "snapshot", return_value={"permissions": []}), \
                 patch.object(flow, "screen", new_callable=AsyncMock) as screen:
                await flow.show(1, _Actor(), "menu")
                return screen.call_args.kwargs.get("pair")

        self.assertTrue(asyncio.run(run()))

    def test_group_options_toggle_and_persist(self):
        async def run():
            with patch.object(flow, "can_manage", return_value=True), \
                 patch.object(flow, "screen", new_callable=AsyncMock) as screen:
                actor = _Actor("1")
                await flow._content_dispatch(1, actor, "content.group", {"gid": 1})
                first = ContentFlowTest._labels(screen)
                self.assertTrue(any("◻️" in label for label in first))
                await flow._content_dispatch(1, actor, "content.opt", {"gid": 1, "idx": 0})
                selected = ContentFlowTest._labels(screen)
                self.assertTrue(any(label.startswith("☑️") for label in selected))
                await flow._content_dispatch(1, actor, "content.group", {"gid": 2})
                await flow._content_dispatch(1, actor, "content.group", {"gid": 1})
                persisted = ContentFlowTest._labels(screen)
                self.assertTrue(any(label.startswith("☑️") for label in persisted))
                self.assertFalse(any("لغو عملیات و بازگشت به مشتری" in label for label in persisted))

        asyncio.run(run())

    def test_session_isolation_between_admins(self):
        flow._content_sessions[flow._content_key(1, _Actor("1"))] = flow._content_new_session()
        flow._content_sessions[flow._content_key(1, _Actor("1"))]["selected"] = {1: {0}}
        other = flow._content_sessions.setdefault(flow._content_key(1, _Actor("2")), flow._content_new_session())
        self.assertEqual(other["selected"], {})
        self.assertEqual(flow._content_sessions[flow._content_key(1, _Actor("1"))]["selected"], {1: {0}})

    def test_generate_uses_raw_and_advantages_without_cancel(self):
        async def run():
            captured = {}

            async def fake_generate(raw, *, advantages=None, timeout=30):
                captured["raw"] = raw
                captured["advantages"] = advantages
                return {"ok": True, "text": "تحلیل\nمتن تبلیغاتی"}

            with patch.object(flow, "can_manage", return_value=True), \
                 patch.object(flow, "send_text", new_callable=AsyncMock), \
                 patch.object(flow, "screen", new_callable=AsyncMock) as screen, \
                 patch.object(content_creator, "generate", side_effect=fake_generate):
                actor = _Actor("1")
                sess = flow._content_sessions.setdefault(flow._content_key(1, actor), flow._content_new_session())
                sess["raw"] = "آپارتمان ۱۲۰ متری با پذیرایی بزرگ"
                sess["selected"] = {1: {0}}
                await flow._content_generate(1, actor, sess)
                labels = ContentFlowTest._labels(screen)
                self.assertIn("🔄 ساخت نسخه دیگر", labels)
                self.assertIn("✏️ ویرایش اطلاعات", labels)
                self.assertIn("✅ تأیید و پایان", labels)
                self.assertFalse(any("لغو عملیات و بازگشت به مشتری" in label for label in labels))
                return captured

        captured = asyncio.run(run())
        self.assertEqual(captured["raw"], "آپارتمان ۱۲۰ متری با پذیرایی بزرگ")
        self.assertIn("پذیرایی بزرگ، یکدست و قابل چیدمان", captured["advantages"])

    def test_flat_advantages_have_no_group_navigation(self):
        async def run():
            with patch.object(flow, "screen", new_callable=AsyncMock) as screen:
                sess = flow._content_new_session()
                await flow._render_advantages(1, _Actor("1"), sess)
                buttons = screen.call_args.args[3]
                labels = [item[0] for item in buttons]
                self.assertEqual(len(content_creator.ADVANTAGES), 12)
                self.assertEqual(len(labels), 14)  # 12 options + confirm + back
                self.assertTrue(all("گروه" not in label for label in labels))
                self.assertEqual(screen.call_args.kwargs["pair"], True)
                self.assertEqual(buttons[-2][1], "content.confirm")
                self.assertTrue(buttons[-2][3])
                self.assertEqual(buttons[-1][1], "content.back.raw")
        asyncio.run(run())

    def test_flat_advantage_ids_toggle_and_persist_after_back(self):
        async def run():
            with patch.object(flow, "can_manage", return_value=True), \
                 patch.object(flow, "screen", new_callable=AsyncMock) as screen:
                actor = _Actor("1")
                await flow._content_dispatch(1, actor, "content.advantage",
                                             {"id": "terrace_large_arrangeable"})
                sess = flow._content_sessions[flow._content_key(1, actor)]
                self.assertEqual(sess["selected"], {"terrace_large_arrangeable": True})
                await flow._content_dispatch(1, actor, "content.back.advantages", {})
                labels = ContentFlowTest._labels(screen)
                self.assertTrue(any(label.startswith("☑️") and "تراس" in label for label in labels))
        asyncio.run(run())

    def test_optional_advantage_has_write_and_skip(self):
        async def run():
            with patch.object(flow, "can_manage", return_value=True), \
                 patch.object(flow, "screen", new_callable=AsyncMock) as screen:
                await flow._content_dispatch(1, _Actor("1"), "content.confirm", {})
                labels = ContentFlowTest._labels(screen)
                self.assertIn("✍️ ثبت مزیت اختصاصی", labels)
                self.assertIn("↩️ رد کردن", labels)
        asyncio.run(run())

    def test_loading_is_edited_in_place_and_no_duplicate_message_is_sent(self):
        async def run():
            actor = _Actor("1")
            key = flow._content_key(1, actor)
            flow._screen_messages.clear()
            flow._content_sessions[key] = flow._content_new_session()
            flow._content_sessions[key]["raw"] = "ملک آزمایشی"
            with patch.object(flow, "can_manage", return_value=True), \
                 patch.object(flow, "get_client", return_value=NS(edit_message_text=AsyncMock())), \
                 patch.object(flow, "send_text", new_callable=AsyncMock, return_value=NS(message_id=81)) as send, \
                 patch.object(flow, "callback", side_effect=lambda *_args: "mg:test"), \
                 patch.object(flow, "screen", wraps=flow.screen) as screen, \
                 patch.object(content_creator, "generate", new_callable=AsyncMock,
                              return_value={"ok": True, "text": "نسخه نهایی"}):
                await flow._content_generate(1, actor, flow._content_sessions[key])
                self.assertGreaterEqual(screen.call_count, 2)
                self.assertEqual(send.call_count, 1)  # initial screen fallback only
                self.assertFalse(flow._content_sessions[key]["busy"])
                self.assertEqual(flow._content_sessions[key]["active_message_id"], 81)
        asyncio.run(run())

    def test_duplicate_generation_does_not_send_another_message(self):
        async def run():
            actor = _Actor("1")
            sess = flow._content_new_session()
            sess["busy"] = True
            with patch.object(flow, "can_manage", return_value=True), \
                 patch.object(flow, "send_text", new_callable=AsyncMock) as send:
                await flow._content_generate(1, actor, sess)
                send.assert_not_awaited()
        asyncio.run(run())


class ProviderFailureMatrixTest(unittest.TestCase):
    @staticmethod
    def _generate_with_error(code, status=None):
        with patch.object(ai_provider, "chat_completion",
                          side_effect=ai_provider.AIError(code, status)):
            return asyncio.run(content_creator.generate("متن", timeout=1))

    def test_success_response_and_latency(self):
        with patch.object(ai_provider, "chat_completion", return_value=" خروجی معتبر "):
            result = asyncio.run(content_creator.generate("متن", timeout=1))
        self.assertTrue(result["ok"])
        self.assertEqual(result["text"], "خروجی معتبر")
        self.assertIsInstance(result["latency_ms"], int)

    def test_empty_response_is_not_success(self):
        with patch.object(ai_provider, "chat_completion", return_value=" "):
            result = asyncio.run(content_creator.generate("متن", timeout=1))
        self.assertFalse(result["ok"])
        self.assertEqual(result["error_code"], "invalid_response")

    def test_timeout_does_not_block_event_loop(self):
        def slow(*_args, **_kwargs):
            time.sleep(0.05)
            raise ai_provider.AIError("timeout")
        async def run():
            marker = asyncio.Event()

            async def mark_loop_alive():
                await asyncio.sleep(0.01)
                marker.set()

            with patch.object(ai_provider, "chat_completion", side_effect=slow):
                generation = asyncio.create_task(content_creator.generate("متن", timeout=0.03))
                marker_task = asyncio.create_task(mark_loop_alive())
                await asyncio.wait_for(marker.wait(), timeout=0.15)
                result = await generation
                await marker_task
                return result, marker.is_set()

        result, loop_alive = asyncio.run(run())
        self.assertFalse(result["ok"])
        self.assertEqual(result["error_code"], "timeout")
        self.assertTrue(loop_alive)

    def test_http_auth_rate_limit_and_server_errors(self):
        self.assertEqual(self._generate_with_error("unauthorized", 401)["error_code"], "unauthorized")
        self.assertEqual(self._generate_with_error("rate_limited", 429)["error_code"], "rate_limited")
        self.assertEqual(self._generate_with_error("server_error", 500)["error_code"], "server_error")

    def test_invalid_json_and_network_failure(self):
        class Response:
            def __enter__(self): return self
            def __exit__(self, *_args): return False
            def read(self): return b"not-json"
        with patch.dict(os.environ, {"FREE_AI_API_KEY": "test-only"}), \
             patch.object(ai_provider.urllib.request, "urlopen", return_value=Response()):
            invalid = asyncio.run(content_creator.generate("متن", timeout=1))
        self.assertEqual(invalid["error_code"], "invalid_response")
        with patch.dict(os.environ, {"FREE_AI_API_KEY": "test-only"}), \
             patch.object(ai_provider.urllib.request, "urlopen",
                          side_effect=urllib.error.URLError("offline")):
            network = asyncio.run(content_creator.generate("متن", timeout=1))
        self.assertEqual(network["error_code"], "network_error")

    def test_openai_compatible_content_parts_are_extracted(self):
        class Response:
            def __enter__(self): return self
            def __exit__(self, *_args): return False
            def read(self):
                return ('{"choices":[{"message":{"content":[{"type":"text",'
                        '"text":"بخش اول"},{"type":"text","text":" بخش دوم"}]}}]}').encode()
        with patch.dict(os.environ, {"FREE_AI_API_KEY": "test-only"}), \
             patch.object(ai_provider.urllib.request, "urlopen", return_value=Response()):
            result = asyncio.run(content_creator.generate("متن", timeout=1))
        self.assertTrue(result["ok"])
        self.assertEqual(result["text"], "بخش اول بخش دوم")

    def test_retry_after_failure_and_success_after_previous_error(self):
        async def run():
            actor = _Actor("1")
            sess = flow._content_new_session()
            sess["raw"] = "ملک آزمایشی"
            with patch.object(flow, "can_manage", return_value=True), \
                 patch.object(flow, "screen", new_callable=AsyncMock) as screen, \
                 patch.object(content_creator, "generate", new_callable=AsyncMock,
                              side_effect=[{"ok": False, "error_code": "timeout"},
                                           {"ok": True, "text": "موفق شد"}]) as generate:
                await flow._content_generate(1, actor, sess)
                self.assertFalse(sess["busy"])
                await flow._content_generate(1, actor, sess)
                self.assertFalse(sess["busy"])
                self.assertEqual(sess["result"], "موفق شد")
                self.assertEqual(generate.await_count, 2)
                self.assertIn("موفق شد", screen.call_args.args[2])
        asyncio.run(run())

    def test_two_sessions_keep_independent_content(self):
        first = flow._content_new_session()
        second = flow._content_new_session()
        first["selected"]["terrace_large_arrangeable"] = True
        first["raw"] = "اول"
        self.assertEqual(second["selected"], {})
        self.assertEqual(second["raw"], "")


if __name__ == "__main__":
    unittest.main(verbosity=2)

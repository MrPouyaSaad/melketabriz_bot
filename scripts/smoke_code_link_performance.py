"""Code-link regression suite. Temporary DB/files; fake source/Bale transport."""
from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
import importlib
import json
from pathlib import Path
import sys
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

import benchmark_code_links as fixture
from fastapi.testclient import TestClient
from sqlalchemy import select
from core.db import engine, session_scope
from core.models import BotSearchLink
from core.security import issue_csrf
from bot import api_client, images, share_links
import core.search_link_cache as cache
import apps.web.main as web


class CodeLinks(unittest.TestCase):
    def setUp(self):
        network_guard = patch("requests.sessions.Session.request", side_effect=AssertionError("network forbidden in code-link tests"))
        network_guard.start()
        self.addCleanup(network_guard.stop)
        self.source = {**fixture.SOURCE}
        self.patch_source = patch.object(cache, "_source", side_effect=lambda bot: self.source)
        self.patch_source.start()
        self.addCleanup(self.patch_source.stop)
        self.calls = []
        self.warms = []
        self.failed = set()
        self.missing = set()
        self.image_failed = False

        def lookup(code, source=None):
            self.calls.append((source["__cache_bot_id"], str(code)))
            if code in self.failed:
                return {"source_unavailable": True}
            if code in self.missing:
                return None
            return {"code": str(code), "title": "آگهی آزمایشی", "floor": "5", "rooms": "2",
                    "images": [{"image": "https://example.invalid/" + str(code)}]}

        def warm(prop, **kwargs):
            self.warms.append(str(prop["code"]))
            if self.image_failed:
                return [], ""
            path = fixture.DATA / (str(prop["code"]) + ".jpg")
            path.write_bytes(b"x" * 1024)
            return [str(path)], ""

        self.lookup = lookup
        for target, name, effect in ((api_client, "fetch_property_by_code", lookup),
                                     # V2 resolves the complete gallery even when
                                     # a cached summary contains a primary image.
                                     (api_client, "fetch_images_by_code", lambda code, *args, **kwargs:
                                      [{"image": "https://example.invalid/" + str(code)}]),
                                     (images, "download_property_images_sync", warm)):
            p = patch.object(target, name, side_effect=effect); p.start(); self.addCleanup(p.stop)

    def prepare(self, tag, codes, bot="bench_a", environment="test"):
        return cache.prepare_link_cache(bot, tag, {"mode": "codes", "codes": codes}, environment)

    def rows(self, tag, codes, bot="bench_a", environment="test"):
        return cache.prepared_results(bot, tag, {"mode": "codes", "codes": codes}, environment)

    def test_01_normalization_and_invalid_codes(self):
        payload = web.SearchLinkRequest(csrf_token="x", title="کدها", mode="codes", codes=["۱۲۳، 456\n۱۲۳ ۷۸۹"])
        self.assertEqual(web._search_link_filters(payload, "bench_a")["codes"], ["123", "456", "789"])
        for values in ([], ["abc"], ["-99"]):
            with self.assertRaises(Exception):
                web._search_link_filters(web.SearchLinkRequest(csrf_token="x", title="خطا", mode="codes", codes=values), "bench_a")

    def test_02_http_save_does_not_call_source_and_mode_skips_areas(self):
        with patch.object(web, "area_options_for_bot", return_value={"areas": []}) as areas, TestClient(web.app) as client:
            client.post("/api/login", json={"username": "benchmark", "password": "benchmark-only"})
            csrf = issue_csrf(); client.cookies.set(web.CSRF_COOKIE, csrf)
            values = {"csrf_token": csrf, "title": "صد کد", "mode": "codes", "codes": [str(20000 + i) for i in range(100)]}
            response = client.post("/api/admin/bots/bench_a/search-links", json=values)
            self.assertEqual(response.status_code, 200)
            link = response.json()["link"]
            self.assertTrue(link["url"].startswith("https://ble.ir/bench_a?start="))
            self.assertEqual(self.calls, [])
            self.assertEqual(client.get("/api/admin/bots/bench_a/search-links?mode=codes").status_code, 200)
            areas.assert_not_called()
            client.get("/api/admin/bots/bench_a/search-links")
            areas.assert_called_once()
            self.prepare(link["short_id"], values["codes"])
            calls = len(self.calls)
            values["title"] = "فقط عنوان عوض شد"
            edited = client.put("/api/admin/bots/bench_a/search-links/" + link["short_id"], json=values)
            self.assertEqual(edited.json()["link"]["preparation"]["status"], "ready")
            self.assertEqual(calls, len(self.calls))

    def test_03_order_dedup_images_cache_hit(self):
        codes = ["301", "302", "301", "303"]
        self.assertEqual(self.prepare("ordered", codes)["status"], "ready")
        state, rows, _ = self.rows("ordered", codes)
        self.assertEqual([p["code"] for p in rows], ["301", "302", "303"])
        self.assertTrue(all(p["images"] and p["floor"] == "5" for p in rows))
        self.assertEqual(self.warms, ["301"])
        calls = len(self.calls)
        self.prepare("ordered", codes)
        self.assertEqual(len(self.calls), calls)
        self.prepare("ordered-same-codes", codes)
        self.assertEqual(len(self.calls), calls)

    def test_04_partial_failure_retry_only_failed_and_known_missing(self):
        self.failed = {"402"}; self.missing = {"403"}
        codes = ["401", "402", "403", "404"]
        result = self.prepare("partial", codes)
        self.assertEqual(result["temporary_failed_codes"], ["402"])
        self.assertEqual(result["missing_codes"], ["403"])
        self.assertEqual(result["result_count"], 2)
        before = len(self.calls); self.failed.clear()
        cache.mark_link_preparing("bench_a", "partial", {"mode": "codes", "codes": codes}, "test")
        result = self.prepare("partial", codes)
        self.assertEqual(result["result_count"], 3)
        self.assertEqual(self.calls[before:], [("bench_a", "402")])

    def test_05_timeout_is_not_empty_or_permanently_cached(self):
        self.failed = {"501"}
        self.assertEqual(self.prepare("timeout", ["501"])["status"], "error")
        self.assertEqual(self.rows("timeout", ["501"])[1], [])
        self.failed.clear()
        self.assertEqual(self.prepare("timeout", ["501"])["status"], "ready")

    def test_06_failed_image_does_not_remove_property_or_gallery(self):
        self.image_failed = True
        self.assertEqual(self.prepare("image-failed", ["601"])["status"], "ready")
        self.assertTrue(self.rows("image-failed", ["601"])[1][0]["images"])

    def test_07_restart_resumes_checkpoint_and_durable_worker_scan(self):
        codes = [str(700 + i) for i in range(20)]
        self.prepare("restart", codes)
        before = len(self.calls)
        cache.mark_link_preparing("bench_a", "restart", {"mode": "codes", "codes": codes}, "test")
        importlib.reload(cache); cache.BASE_DIR = fixture.DATA
        # Reload restores functions/locks; restore the trusted source provider.
        with patch.object(cache, "_source", return_value=self.source):
            self.prepare("restart", codes)
            self.assertEqual(len(self.calls), before)
            with session_scope() as db:
                db.add(BotSearchLink(bot_id="bench_a", short_id="no-marker", title="Crash before marker", filters_json='{"mode":"codes","codes":["799"]}'))
            for _ in range(4):
                cache.refresh_pending_search_links(max_links=100)
            self.assertEqual(self.rows("no-marker", ["799"])[0], "ready")

    def test_08_bot_environment_and_source_version_isolation(self):
        for bot, env in (("bench_a", "test"), ("bench_b", "test"), ("bench_a", "production")):
            self.prepare("scoped", ["801"], bot, env)
        self.assertEqual(len(self.calls), 3)
        self.source["source_version"] = "2"
        self.assertEqual(self.rows("scoped", ["801"])[0], "not_prepared")
        self.prepare("scoped", ["801"])
        self.assertEqual(len(self.calls), 4)
        a = api_client._cache_context("code", "801", {**self.source, "__cache_bot_id": "bench_a", "__cache_environment": "test"})
        b = api_client._cache_context("code", "801", {**self.source, "__cache_bot_id": "bench_b", "__cache_environment": "test"})
        self.assertNotEqual(a, b)

    def test_09_concurrent_refresh_single_lookup_set(self):
        codes = [str(900 + i) for i in range(15)]
        with ThreadPoolExecutor(max_workers=3) as pool:
            list(pool.map(lambda tag: self.prepare(tag, codes), ("concurrent-a", "concurrent-b", "concurrent-c")))
        self.assertEqual(len(self.calls), 15)

    def test_10_filter_edit_wins_over_inflight_old_collection(self):
        entered, release = threading.Event(), threading.Event()
        def slow(*args, **kwargs):
            entered.set(); release.wait(timeout=5)
            return self.lookup(*args, **kwargs)
        with patch.object(api_client, "fetch_property_by_code", side_effect=slow), ThreadPoolExecutor(max_workers=1) as pool:
            old = pool.submit(self.prepare, "edited", ["1001"])
            self.assertTrue(entered.wait(timeout=5))
            cache.mark_link_preparing("bench_a", "edited", {"mode": "codes", "codes": ["1002"]}, "test")
            release.set(); old.result()
        self.assertEqual(self.rows("edited", ["1001"])[0], "not_prepared")
        self.assertEqual(self.rows("edited", ["1002"])[0], "preparing")
        self.prepare("edited", ["1002"])
        self.assertEqual([p["code"] for p in self.rows("edited", ["1002"])[1]], ["1002"])

    def test_11_stale_failure_never_sends_old_inventory(self):
        from datetime import timedelta
        self.prepare("stale", ["1101"])
        future = cache._now() + timedelta(seconds=130)
        self.failed = {"1101"}
        with patch.object(cache, "_now", return_value=future):
            self.assertEqual(self.rows("stale", ["1101"])[0], "stale")
            self.assertEqual(self.prepare("stale", ["1101"])["status"], "error")
            self.assertEqual(self.rows("stale", ["1101"])[1], [])

    def test_12_actual_start_pagination_and_real_formatter_sender(self):
        import bot.handler as handler
        import bot.send as send
        from bot import texts
        from bot.flows import search
        from bot.state import get_state
        codes = [str(1200 + i) for i in range(13)]
        self.prepare("start-codes", codes)
        with session_scope() as db:
            db.add(BotSearchLink(bot_id="bench_a", short_id="start-codes", title="Start test", filters_json=json.dumps({"mode": "codes", "codes": codes})))
        msg = SimpleNamespace(text="/start start-codes", chat_id=99881, message_id=1, from_user=SimpleNamespace(id=99881))
        state = get_state(99881)
        async def deliver(user_id, chat_id):
            # Exercise the actual pagination/batch path without SEND_DELAY.
            while state.send_buffer:
                await search._send_batch(state, chat_id)
        fake = SimpleNamespace(send_photo=AsyncMock(return_value=SimpleNamespace(photo=[])), send_message=AsyncMock())
        before = len(self.calls)
        async def run():
            with patch.object(search, "run_send_session", side_effect=deliver), patch.object(search._const, "SEND_DELAY", 0), patch.object(send, "_client", fake), patch.object(send, "fetch_share_template", return_value=None), patch.object(texts, "ADMIN_NAME", "مشاور آزمایشی"), patch.object(texts, "ADMIN_PHONE", "09120000001"), patch.object(handler, "send_text", new_callable=AsyncMock):
                await handler._handle_saved_search_link(msg, "start-codes", "start-update", state)
                await asyncio.sleep(0.1)
                pending = [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]
                if pending:
                    await asyncio.gather(*pending)
                self.assertEqual(fake.send_photo.await_count, 13)
                captions = [call.kwargs["caption"] for call in fake.send_photo.await_args_list]
                for code, caption in zip(codes, captions):
                    self.assertIn(code.translate(str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")), caption)
                    self.assertIn("مشاور آزمایشی", caption)
                    self.assertIn("۰۹۱۲۰۰۰۰۰۰۱", caption)
                self.assertEqual(len(self.calls), before)
        asyncio.run(run())

    def test_13_interruption_mid_collection_reuses_completed_batches(self):
        codes = [str(1300 + i) for i in range(20)]
        original_write = cache._write_json
        checkpoints = 0
        def interrupted(path, value):
            nonlocal checkpoints
            if "_code_collections" in path.parts:
                checkpoints += 1
                if checkpoints == 2:
                    raise KeyboardInterrupt("synthetic worker interruption")
            return original_write(path, value)
        with patch.object(cache, "_write_json", side_effect=interrupted):
            with self.assertRaises(KeyboardInterrupt):
                self.prepare("mid-batch-crash", codes)
        before = len(self.calls)
        self.assertEqual(before, 16)
        self.assertEqual(self.prepare("mid-batch-crash", codes)["result_count"], 20)
        resumed = [code for _, code in self.calls[before:]]
        self.assertEqual(len(resumed), 12)
        self.assertFalse(set(codes[:8]) & set(resumed))


if __name__ == "__main__":
    fixture.seed()
    try:
        result = unittest.main(argv=[sys.argv[0]], verbosity=2, exit=False).result
    finally:
        engine.dispose(); fixture.TEMP.cleanup()
    sys.exit(0 if result.wasSuccessful() else 1)

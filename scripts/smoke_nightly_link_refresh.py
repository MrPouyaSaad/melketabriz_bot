"""Focused saved-link refresh tests with a temporary DB and mocked source."""
from __future__ import annotations

import json
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

TEMP = tempfile.TemporaryDirectory()
DATA = Path(TEMP.name)
os.environ.update({
    "DATABASE_URL": "sqlite:///" + str(DATA / "refresh.db").replace("\\", "/"),
    "BOT_MOCK_DATA": "0",
    "SEARCH_LINK_REFRESH_MAX_PAGES": "4",
})
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sqlalchemy import select, update
from core.db import Base, engine, init_db, session_scope
from core.models import BotSearchLink, LinkCacheRefreshState, Owner, Tenant
from core import search_link_cache as cache
from core import search_link_refresh as refresh
from bot import api_client, images


SOURCE = {
    "source_id": "mock", "source_version": "1", "link_search_ttl_seconds": 86400,
    "empty_ttl_seconds": 10, "link_code_concurrency": 2, "link_code_batch_size": 2,
}


def raw(code: str, title: str, price: int) -> dict:
    return {"code": code, "title": title, "totalPrice": price, "isRental": False,
            "isPublished": True, "images": [], "inputs": {"rooms": "2"}}


class NightlyLinkRefresh(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        init_db()
        cache.BASE_DIR = DATA
        with session_scope() as db:
            admin = Owner(username="refresh-admin", password_hash="unused", role="superadmin")
            db.add(admin); db.flush()
            db.add_all([
                Tenant(bot_id="tenant_a", display_name="A", bot_type="advisor", environment="test", owner_id=admin.id),
                Tenant(bot_id="tenant_b", display_name="B", bot_type="advisor", environment="test", owner_id=admin.id),
            ])
        refresh.ensure_refresh_state()

    def setUp(self):
        for path in (DATA / "runtime_data").glob("*/search_links") if (DATA / "runtime_data").exists() else []:
            import shutil
            shutil.rmtree(path, ignore_errors=True)
        with session_scope() as db:
            db.query(BotSearchLink).delete()
            state = db.get(LinkCacheRefreshState, 1)
            state.enabled = True; state.schedule_time = "03:30"; state.timezone_name = "Asia/Tehran"
            state.status = "idle"; state.lease_token = None; state.lease_expires_at = None
            state.last_scheduled_date = None; state.refreshed_count = 0; state.failed_count = 0
        self.filter_rows = [raw("100", "old", 10)]
        self.fail_page: int | None = None
        self.missing_codes: set[str] = set()
        self.code_prices = {"700": 70, "701": 71}

        def fetch_properties(_filters, page=1, limit=24, source=None):
            if page == self.fail_page:
                return {"status": False, "list": [], "source_unavailable": True}
            start = (page - 1) * limit
            return {"status": True, "list": self.filter_rows[start:start + limit]}

        def fetch_code(code, source=None):
            if str(code) in self.missing_codes:
                return None
            if str(code) not in self.code_prices:
                return {"source_unavailable": True, "code": str(code)}
            return api_client.parse_property(raw(str(code), "code-" + str(code), self.code_prices[str(code)]))

        for target, name, value in (
            (cache, "_source", lambda _bot: dict(SOURCE)),
            (api_client, "fetch_properties", fetch_properties),
            (api_client, "fetch_property_by_code", fetch_code),
            (api_client, "fetch_images_by_code", lambda *a, **k: ([], "empty")),
            (images, "download_property_images_sync", lambda *a, **k: ([], "")),
        ):
            mocked = patch.object(target, name, side_effect=value)
            mocked.start(); self.addCleanup(mocked.stop)

    def add_link(self, short_id="stable", filters=None, *, bot="tenant_a", active=True, expires=None):
        filters = filters or {"mode": "filters", "trade": "buy"}
        with session_scope() as db:
            db.add(BotSearchLink(bot_id=bot, short_id=short_id, title=short_id,
                                 filters_json=json.dumps(filters), is_active=active, expires_at=expires))
        return filters

    def rows(self, short_id, filters, bot="tenant_a"):
        return cache.prepared_results(bot, short_id, filters, "test")[1]

    def test_01_schedule_uses_tehran_and_default_time(self):
        status = refresh.refresh_status()
        self.assertEqual((status["schedule_time"], status["timezone"]), ("03:30", "Asia/Tehran"))
        before = datetime(2026, 11, 19, 23, 59, tzinfo=timezone.utc)  # 03:29 Tehran
        self.assertIsNone(refresh.run_scheduled_if_due(before))
        with patch.object(refresh, "run_refresh", return_value=refresh.RefreshResult(True)) as run:
            due = datetime(2026, 11, 20, 0, 0, tzinfo=timezone.utc)  # 03:30 Tehran
            self.assertTrue(refresh.run_scheduled_if_due(due).acquired)
            run.assert_called_once_with(scheduled_date="2026-11-20")

    def test_02_url_config_price_info_and_filter_membership_refresh(self):
        filters = self.add_link()
        cache.prepare_link_cache("tenant_a", "stable", filters, "test")
        self.filter_rows = [raw("100", "updated", 99), raw("101", "new", 101)]
        result = refresh.run_refresh(bot_id="tenant_a")
        self.assertEqual((result.refreshed_count, result.failed_count), (1, 0))
        rows = self.rows("stable", filters)
        self.assertEqual([(x["code"], x["title"], x["price"]) for x in rows],
                         [("100", "updated", 99), ("101", "new", 101)])
        with session_scope() as db:
            saved = db.scalar(select(BotSearchLink).where(BotSearchLink.short_id == "stable"))
            self.assertEqual(saved.short_id, "stable")
            self.assertEqual(json.loads(saved.filters_json), filters)

    def test_03_removed_filter_result_disappears(self):
        filters = self.add_link()
        self.filter_rows = [raw("100", "one", 1), raw("101", "two", 2)]
        self.assertEqual(refresh.run_refresh(bot_id="tenant_a").failed_count, 0)
        self.filter_rows = [raw("101", "two", 2)]
        refresh.run_refresh(bot_id="tenant_a")
        self.assertEqual([x["code"] for x in self.rows("stable", filters)], ["101"])

    def test_04_code_list_preserved_and_unavailable_code_not_silently_deleted(self):
        filters = self.add_link(filters={"mode": "codes", "codes": ["700", "701"]})
        self.missing_codes = {"701"}
        result = refresh.run_refresh(bot_id="tenant_a")
        self.assertEqual(result.failed_count, 0)
        self.assertEqual([x["code"] for x in self.rows("stable", filters)], ["700"])
        with session_scope() as db:
            saved = db.scalar(select(BotSearchLink).where(BotSearchLink.short_id == "stable"))
            self.assertEqual(json.loads(saved.filters_json)["codes"], ["700", "701"])

    def test_05_outage_and_partial_pagination_preserve_old_snapshot(self):
        filters = self.add_link()
        cache.prepare_link_cache("tenant_a", "stable", filters, "test")
        old = cache._meta_path("tenant_a", "stable").read_bytes()
        self.fail_page = 1
        self.assertEqual(refresh.run_refresh(bot_id="tenant_a").failed_count, 1)
        self.assertEqual(cache._meta_path("tenant_a", "stable").read_bytes(), old)
        self.fail_page = 2
        self.filter_rows = [raw(str(i), "full", i) for i in range(24)]
        self.assertEqual(refresh.run_refresh(bot_id="tenant_a").failed_count, 1)
        self.assertEqual(cache._meta_path("tenant_a", "stable").read_bytes(), old)

    def test_06_concurrent_manual_or_scheduled_jobs_share_one_lease(self):
        self.add_link()
        entered, release = threading.Event(), threading.Event()
        original = refresh._stage_pages
        def blocked(*args, **kwargs):
            entered.set(); release.wait(5)
            return original(*args, **kwargs)
        with patch.object(refresh, "_stage_pages", side_effect=blocked), ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(refresh.run_refresh, bot_id="tenant_a")
            self.assertTrue(entered.wait(5))
            second = pool.submit(refresh.run_refresh, bot_id="tenant_a").result(5)
            self.assertFalse(second.acquired)
            release.set()
            self.assertTrue(first.result(5).acquired)

    def test_07_expired_lease_recovers_and_disabled_or_expired_links_are_skipped(self):
        active = self.add_link("active")
        self.add_link("disabled", active=False)
        self.add_link("expired", expires=datetime.now(timezone.utc) - timedelta(minutes=1))
        with session_scope() as db:
            db.execute(update(LinkCacheRefreshState).where(LinkCacheRefreshState.id == 1).values(
                lease_token="crashed", lease_expires_at=datetime.now(timezone.utc) - timedelta(seconds=1), status="running"))
        result = refresh.run_refresh(bot_id="tenant_a")
        self.assertEqual((result.refreshed_count, result.failed_count), (1, 0))
        self.assertEqual([x["code"] for x in self.rows("active", active)], ["100"])
        self.assertFalse(cache._meta_path("tenant_a", "disabled").exists())
        self.assertFalse(cache._meta_path("tenant_a", "expired").exists())

    def test_08_tenant_isolation_and_repeated_refresh_idempotence(self):
        filters_a = self.add_link("same", bot="tenant_a")
        filters_b = self.add_link("same", bot="tenant_b")
        self.assertEqual(refresh.run_refresh().refreshed_count, 2)
        first_a = self.rows("same", filters_a, "tenant_a")
        first_b = self.rows("same", filters_b, "tenant_b")
        self.assertEqual(refresh.run_refresh().refreshed_count, 2)
        self.assertEqual(self.rows("same", filters_a, "tenant_a"), first_a)
        self.assertEqual(self.rows("same", filters_b, "tenant_b"), first_b)
        self.assertNotEqual(cache._meta_path("tenant_a", "same"), cache._meta_path("tenant_b", "same"))

    def test_09_generation_is_not_visible_until_manifest_publish(self):
        filters = self.add_link()
        cache.prepare_all_link_pages("tenant_a", "stable", filters, "test")
        old_rows = self.rows("stable", filters)
        self.filter_rows = [raw("200", "replacement", 200)]
        staged = refresh._stage_pages("tenant_a", filters, "test", "_staging_atomic")
        original_write = cache._write_json
        def fail_manifest(path, value):
            if path.name == "current.json":
                raise OSError("synthetic manifest failure")
            return original_write(path, value)
        with patch.object(cache, "_write_json", side_effect=fail_manifest):
            with self.assertRaises(OSError):
                refresh._publish_pages("tenant_a", "stable", filters, "test", staged)
        self.assertEqual(self.rows("stable", filters), old_rows)


if __name__ == "__main__":
    try:
        unittest.main(verbosity=2)
    finally:
        engine.dispose()
        TEMP.cleanup()

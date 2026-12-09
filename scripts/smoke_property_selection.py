"""Isolated property-selection tests with mocked MelkeTabriz responses."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
TEMP = tempfile.TemporaryDirectory(prefix="advisor24-selection-")
DATA = Path(TEMP.name)
os.environ.update(DATABASE_URL=f"sqlite:///{(DATA / 'selection.db').as_posix()}",
                  BOT_DATA_DIR=str(DATA), BOT_RUNTIME_ID="select_a",
                  APP_SECRET_KEY="selection-test-only")

from core.db import Base, engine, init_db, session_scope  # noqa: E402
from core.models import BotSearchLink, Tenant  # noqa: E402
from core import search_link_cache as link_cache  # noqa: E402
from core import property_selection as selection  # noqa: E402
from bot import api_client  # noqa: E402


def raw(code: str, price: int = 1000) -> dict:
    return {"code": code, "title": f"آگهی {code}", "city": {"name": "تبریز"},
            "area": {"name": "ولیعصر"}, "space": 100, "totalPrice": price,
            "pricePerMeter": None, "isRental": False, "isPublished": True,
            "images": [{"image": f"https://images.example.invalid/{code}.jpg"}],
            "description": "توضیح واقعی", "inputs": {"rooms": 2, "floor": 3,
                                                     "year": 1400, "amenities": ["پارکینگ"]}}


class PropertySelection(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        init_db()
        cls.tables = set(Base.metadata.tables)
        with session_scope() as db:
            db.add_all([Tenant(bot_id="select_a", display_name="A", bot_type="advisor", environment="test"),
                        Tenant(bot_id="select_b", display_name="B", bot_type="advisor", environment="test")])

    def setUp(self):
        self.sources = {
            "select_a": {"source_id": "fixture", "source_version": "1", "site_base": "https://a.example.invalid",
                         "code_ttl_seconds": 60, "search_ttl_seconds": 60},
            "select_b": {"source_id": "fixture", "source_version": "1", "site_base": "https://b.example.invalid",
                         "code_ttl_seconds": 60, "search_ttl_seconds": 60},
        }
        self.source_patch = patch.object(link_cache, "_source", side_effect=self.sources.__getitem__)
        self.path_patch = patch.object(link_cache, "BASE_DIR", DATA)
        self.source_patch.start(); self.path_patch.start()
        self.addCleanup(self.source_patch.stop); self.addCleanup(self.path_patch.stop)

    def link(self, tag: str, filters: dict, *, active=True, expired=False):
        with session_scope() as db:
            db.add(BotSearchLink(bot_id="select_a", short_id=tag, title=tag,
                                 filters_json=json.dumps(filters, ensure_ascii=False), is_active=active,
                                 expires_at=datetime.now(timezone.utc) - timedelta(seconds=1) if expired else None))

    def snapshot(self, tag: str, filters: dict, rows: list[dict], *, expired=False, missing=()):
        payload = link_cache._state_payload("select_a", tag, filters, "test", 1, 24)
        now = datetime.now(timezone.utc)
        payload.update(status="ready" if rows else "ready_empty", rows=rows,
                       result_count=len(rows), prepared_at=now.isoformat(),
                       expires_at=(now + timedelta(seconds=-1 if expired else 120)).isoformat(),
                       missing_codes=list(missing), pagination_complete=True,
                       total_count=len(rows), total_pages=1, has_more=False)
        link_cache._write_json(link_cache._legacy_meta_path("select_a", tag), payload)
        return payload

    def test_codes_order_duplicates_invalid_missing_and_failure(self):
        calls = []

        def lookup(code, source):
            calls.append((code, source["__cache_bot_id"]))
            if code == "2":
                return None
            if code == "4":
                return {"source_unavailable": True}
            return raw(code)

        with patch.object(api_client, "fetch_property_by_code", side_effect=lookup):
            result = selection.select_codes("select_a", ["۳, 1", "3", "bad", "2", "4"], page_size=10)
        self.assertEqual(result.requested_codes, ("3", "1", "bad", "2", "4"))
        self.assertEqual([item.code for item in result.properties], ["3", "1"])
        self.assertEqual(result.invalid_codes, ("bad",))
        self.assertEqual(result.missing_codes, ("2",))
        self.assertEqual([(issue.code, issue.reason) for issue in result.errors],
                         [("bad", "invalid_code"), ("4", "source_unavailable")])
        self.assertEqual(len(calls), 4)
        self.assertCountEqual([code for code, _ in calls], ["3", "1", "2", "4"])
        item = result.properties[0]
        self.assertEqual(item.price_per_square_meter, 10)
        self.assertEqual(item.description, "توضیح واقعی")
        self.assertEqual(item.construction_year, "1400")
        self.assertEqual(item.advertisement_url, "https://a.example.invalid/p/3")

    def test_large_selection_is_paged_and_bounded(self):
        seen = []
        with patch.object(api_client, "fetch_property_by_code",
                          side_effect=lambda code, source: (seen.append(code), raw(code))[1]):
            result = selection.select_codes("select_a", [str(i) for i in range(1, 121)],
                                            page=3, page_size=20, batch_size=7, concurrency=3)
        self.assertEqual(len(seen), 20)
        self.assertEqual([x.code for x in result.properties], [str(i) for i in range(41, 61)])
        self.assertTrue(result.has_more)
        self.assertEqual(len(result.requested_codes), 120)

    def test_filter_mapper_page_and_real_fields(self):
        filters = {"trade": "خرید", "ptype": "آپارتمان", "area_ids": ["5"],
                   "price_min": 100, "rooms_min": 2, "parking": True}
        calls = []

        def fetch(params, *, page, limit, source):
            calls.append((params, page, limit, source["__cache_bot_id"]))
            return {"status": True, "list": [raw("91"), raw("92")]}

        with patch.object(api_client, "fetch_properties", side_effect=fetch):
            result = selection.select_filters("select_a", filters, page=2, page_size=2)
        params, page, limit, bot_id = calls[0]
        self.assertEqual((page, limit, bot_id), (2, 2, "select_a"))
        self.assertEqual(params["tradeTypeName"], "فروش")
        self.assertEqual(params["inputs[room_whole][gte]"], 2)
        self.assertEqual(params["area"], "5")
        self.assertEqual([item.code for item in result.properties], ["91", "92"])
        self.assertTrue(result.has_more)

    def test_filter_outage_and_invalid_page_are_not_empty_success(self):
        with patch.object(api_client, "fetch_properties", return_value={"status": False, "list": []}):
            result = selection.select_filters("select_a", {})
        self.assertFalse(result.complete)
        self.assertEqual(result.errors[0].reason, "source_unavailable")
        with patch.object(api_client, "fetch_properties", return_value={"status": True, "list": [raw("1"), None]}):
            partial = selection.select_filters("select_a", {}, page_size=2)
        self.assertFalse(partial.complete)
        self.assertEqual([item.code for item in partial.properties], ["1"])
        self.assertEqual(partial.errors[0].reason, "invalid_source_row")

    def test_filter_pagination_has_no_fixed_page_ceiling(self):
        with patch.object(api_client, "fetch_properties", return_value={
            "status": True, "list": [raw("301")], "pagination": {"has_more": True},
        }) as fetch:
            result = selection.select_filters("select_a", {"trade": "خرید"},
                                              page=31, page_size=1)
        fetch.assert_called_once()
        self.assertEqual(result.page, 31)
        self.assertEqual([item.code for item in result.properties], ["301"])
        self.assertTrue(result.has_more)

    def test_fresh_code_link_snapshot_reused_without_api(self):
        definition = {"mode": "codes", "codes": ["101", "102", "103"]}
        self.link("cached-codes", definition)
        self.snapshot("cached-codes", definition, [raw("101"), raw("103")], missing=["102"])
        with patch.object(api_client, "fetch_property_by_code", side_effect=AssertionError("unexpected source call")):
            result = selection.select_saved_link("select_a", "cached-codes")
        self.assertEqual([x.code for x in result.properties], ["101", "103"])
        self.assertEqual(result.missing_codes, ("102",))
        self.assertEqual(result.freshness, "fresh_link_snapshot")
        with self.assertRaises(ValueError):
            selection.select_saved_link("select_b", "cached-codes")

    def test_fresh_filter_link_snapshot_reused_without_api(self):
        definition = {"mode": "filters", "trade": "خرید", "area_ids": ["5"]}
        self.link("cached-filters", definition)
        self.snapshot("cached-filters", definition, [raw("201")])
        with patch.object(api_client, "fetch_properties", side_effect=AssertionError("unexpected source call")):
            result = selection.select_saved_link("select_a", "cached-filters")
        self.assertEqual([x.code for x in result.properties], ["201"])
        self.assertEqual(result.freshness, "fresh_link_snapshot")

    def test_stale_snapshot_fallback_preserves_file_on_failure(self):
        definition = {"mode": "filters", "trade": "خرید"}
        self.link("stale-filters", definition)
        self.snapshot("stale-filters", definition, [raw("301")], expired=True)
        path = link_cache._legacy_meta_path("select_a", "stale-filters")
        original = path.read_bytes()
        with patch.object(api_client, "fetch_properties", return_value={"status": False, "list": []}):
            result = selection.select_saved_link("select_a", "stale-filters")
        self.assertFalse(result.complete)
        self.assertEqual(path.read_bytes(), original)

    def test_disabled_expired_or_mismatched_link_rejected(self):
        self.link("disabled", {"mode": "codes", "codes": ["1"]}, active=False)
        self.link("expired", {"mode": "codes", "codes": ["1"]}, expired=True)
        for tag in ("disabled", "expired"):
            with self.assertRaises(ValueError):
                selection.select_saved_link("select_a", tag)
        with self.assertRaises(ValueError):
            selection.select_codes("select_a", ["2"], link_short_id="disabled")

    def test_adapter_cache_reused_and_tenant_scoped(self):
        calls = []

        def upstream(params, source):
            calls.append(source["__cache_bot_id"])
            return {"status": True, "data": {"list": [raw(str(params["code"]))]}}

        with patch.object(api_client, "_property_api_get", side_effect=upstream):
            first = selection.select_codes("select_a", ["90701"])
            again = selection.select_codes("select_a", ["90701"])
            other = selection.select_codes("select_b", ["90701"])
        self.assertEqual(calls, ["select_a", "select_b"])
        self.assertEqual(first.properties[0].code, again.properties[0].code)
        self.assertEqual(other.properties[0].advertisement_url, "https://b.example.invalid/p/90701")

    def test_concurrency_bound_and_validation(self):
        active = peak = 0
        lock = threading.Lock()

        def lookup(code, source):
            nonlocal active, peak
            with lock:
                active += 1
                peak = max(peak, active)
            time.sleep(0.01)
            with lock:
                active -= 1
            return raw(code)

        with patch.object(api_client, "fetch_property_by_code", side_effect=lookup):
            result = selection.select_codes("select_a", [str(i) for i in range(10, 26)],
                                            batch_size=5, concurrency=3)
        self.assertEqual(len(result.properties), 16)
        self.assertLessEqual(peak, 3)
        self.assertGreater(peak, 1)
        with self.assertRaises(ValueError):
            selection.select_codes("select_a", ["1"], concurrency=99)
        with self.assertRaises(ValueError):
            selection.select_filters("select_a", {"unknown": True})
        with self.assertRaises(ValueError):
            selection.select_filters("select_a", {"area_group_ids": [1]})
        self.assertEqual(set(Base.metadata.tables), self.tables)


if __name__ == "__main__":
    result = unittest.main(verbosity=2, exit=False).result
    engine.dispose()
    TEMP.cleanup()
    sys.exit(0 if result.wasSuccessful() else 1)

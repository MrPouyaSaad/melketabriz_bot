"""Unified Property Engine consumer instrumentation (Phase 14/17/18/19).

Verifies, with fakes only (no network), that each consumer keeps its own
contract when routed through the engine, and that the feature flag
``ADVISOR24_UNIFIED_PROPERTY_ENGINE=0`` restores the legacy paths:
- Bale: ``bot.api_client._try_info_property`` legacy shape + additive fields.
- MCP published catalog: engine-routed ``search`` (applied_filters/next_page
  preserved) and engine-failure fallback to the established direct path.
- AI Chat: ``core.filing_review.lookup_filing_property`` info-first specs
  (dynamic details, thumbnails, redaction) with no Share call on Info hit.
- AI Chat candidates: Land is registry-gated; Office stays manual review.
- Share-400 isolation: a 400 from Info is never blindly retried and never
  triggers a Share call when a later fallback succeeds.
"""
import os
import unittest
from types import SimpleNamespace
from unittest import mock

import core.property_engine as engine_module
from core.property_engine import (
    AccessContext, MelkTabrizProvider, TradeType, UnifiedPropertyEngine,
    engine_enabled,
)
from scripts.test_unified_property_engine import (
    FakeResponse, apartment_61934, land_62191, shop_19771,
)


def _list_payload(rows, has_more=False):
    return {"status": True, "list": rows,
            "pagination": {"has_more": has_more, "total_pages": 1, "total_count": None}}


def _engine(*, info_payloads=None, list_rows=None, info_status=200,
            share_counter=None, enabled=True):
    def list_fetcher(params, source=None):
        return _list_payload(list_rows or [])

    def http_get(url, **kw):
        code = url.rsplit("/", 1)[-1]
        payload = (info_payloads or {}).get(code)
        if payload is None:
            return FakeResponse(info_status, {})
        return FakeResponse(200, {"status": True, "data": payload})

    def share_fetcher(code, source=None):
        if share_counter is not None:
            share_counter["n"] += 1
        return None

    provider = MelkTabrizProvider(
        http_get=http_get, list_fetcher=list_fetcher,
        share_fetcher=share_fetcher, max_attempts=2, retry_delay=0)
    return UnifiedPropertyEngine(provider, enabled=enabled)


def _patch_engine(engine):
    return mock.patch.object(engine_module, "get_default_engine", lambda: engine)


class TestBaleConsumer(unittest.TestCase):
    def test_try_info_property_legacy_shape_with_additive_fields(self):
        from bot.api_client import _try_info_property
        engine = _engine(info_payloads={"61934": apartment_61934()})
        seen = {}
        original = engine.get_details

        def spy(code, ctx=None, source=None):
            seen["consumer"] = ctx.consumer if ctx else None
            return original(code, ctx, source=source)

        engine.get_details = spy
        with _patch_engine(engine):
            legacy = _try_info_property("61934", {})
        self.assertIsNotNone(legacy)
        self.assertEqual(seen["consumer"], "bale_bot")
        for key in ("code", "title", "space", "price", "ptype", "images",
                    "is_published", "raw", "link", "full_link"):
            self.assertIn(key, legacy)
        self.assertEqual(legacy["code"], "61934")
        self.assertEqual(legacy["category_id"], "apartment")
        self.assertEqual(legacy["building_type"], "مسکونی")
        self.assertEqual(legacy["images"][0]["thumbnail"],
                         "https://cdn.obizim.ir/thumbnail/61934/a.webp")

    def test_try_info_property_disabled_returns_none(self):
        from bot.api_client import _try_info_property
        engine = _engine(info_payloads={"61934": apartment_61934()}, enabled=False)
        with _patch_engine(engine):
            self.assertIsNone(_try_info_property("61934", {}))


class TestMcpConsumer(unittest.TestCase):
    def test_published_search_engine_path_preserves_contract(self):
        import property_mcp_impl.published_catalog as catalog
        engine = _engine(list_rows=[apartment_61934()])
        description = {"description": "d", "description_status": "available",
                       "description_status_label": "موجود"}
        with _patch_engine(engine), \
                mock.patch.object(catalog, "fetch_descriptions", return_value={"61934": description}):
            result = catalog.search(catalog.Query(trade="فروش", ptype="آپارتمان"), page=1, limit=20)
        self.assertEqual(result["scope"], "published_only")
        self.assertEqual(result["applied_filters"]["trade"], "فروش")
        self.assertEqual(result["applied_filters"]["ptype"], "آپارتمان")
        self.assertIsNone(result["next_page"])
        self.assertEqual(result["items"][0]["code"], "61934")
        self.assertEqual(result["items"][0]["description"], "d")

    def test_published_search_disabled_falls_back_to_legacy_path(self):
        import property_mcp_impl.published_catalog as catalog
        engine = _engine(list_rows=[apartment_61934()], enabled=False)
        legacy_data = {"list": [apartment_61934()], "totalPages": 1}
        with _patch_engine(engine), \
                mock.patch.object(catalog, "get_source", return_value=legacy_data) as get_source, \
                mock.patch.object(catalog, "fetch_descriptions", return_value={}):
            result = catalog.search(catalog.Query(ptype="آپارتمان"), page=1, limit=20)
        self.assertTrue(get_source.called)
        self.assertEqual(result["items"][0]["code"], "61934")

    def test_share_details_info_hit_never_calls_share(self):
        import property_mcp_impl.published_catalog as catalog
        share_counter = {"n": 0}
        engine = _engine(info_payloads={"19771": shop_19771()}, share_counter=share_counter)
        with _patch_engine(engine):
            result = catalog.share_details("19771")
        self.assertEqual(result["details"]["front_length"], 12)
        self.assertEqual(result["details"]["category_id"], "shop")
        self.assertEqual(share_counter["n"], 0)


class TestAiChatConsumer(unittest.TestCase):
    def test_lookup_filing_property_info_first_specs(self):
        from core.filing_review import lookup_filing_property
        share_counter = {"n": 0}
        engine = _engine(info_payloads={"61934": apartment_61934()}, share_counter=share_counter)

        def no_delivery_source(bot_id):
            raise ValueError("no tenant in test")

        with _patch_engine(engine), \
                mock.patch("core.property_selection.delivery_source", no_delivery_source):
            result = lookup_filing_property("61934", include_images=True)
        self.assertEqual(result["status"], "found")
        specs = result["specifications"]
        self.assertEqual(specs["category_id"], "apartment")
        self.assertEqual(specs["space"], 60)
        self.assertTrue(specs["is_published"])
        self.assertEqual(specs["images"][0]["thumbnail"],
                         "https://cdn.obizim.ir/thumbnail/61934/a.webp")
        detail_names = {item["name"] for item in specs["details"]}
        self.assertIn("unit", detail_names)
        self.assertEqual(share_counter["n"], 0)

    def test_candidate_properties_land_registry_driven_and_office_manual(self):
        from fastapi import HTTPException
        from apps.web import central_customer_routes as routes
        area_id = "a1" * 12
        directory = {area_id: {"name": "رشدیه", "source_id": area_id}}
        captured = {}

        def fake_select_filters(bot_id, filters, page=1, page_size=24):
            captured.update(filters)
            return SimpleNamespace(properties=[], freshness="fresh")

        needs = {"transaction": "buy", "property_type": "land",
                 "area_ids": [area_id], "budget_max": 50000000000,
                 "area_min": 100, "area_max": 1000}
        with mock.patch.object(routes, "_area_directory", return_value=directory), \
                mock.patch("core.property_selection.select_filters", fake_select_filters):
            self.assertEqual(routes.candidate_properties(needs), [])
        self.assertEqual(captured["ptype"], "زمین یا ملک کلنگی")

        office_needs = {**needs, "property_type": "office"}
        with mock.patch.object(routes, "_area_directory", return_value=directory), \
                mock.patch("core.property_selection.select_filters", fake_select_filters):
            with self.assertRaises(HTTPException) as caught:
                routes.candidate_properties(office_needs)
        self.assertEqual(caught.exception.status_code, 422)


class TestFeatureFlagRollback(unittest.TestCase):
    def test_flag_off_disables_engine_and_preserves_singleton_restore(self):
        import core.property_engine.engine as engine_impl
        original = engine_impl._default_engine
        try:
            with mock.patch.dict(os.environ, {"ADVISOR24_UNIFIED_PROPERTY_ENGINE": "0"}):
                self.assertFalse(engine_enabled())
                engine_impl._default_engine = None
                self.assertFalse(engine_module.get_default_engine().enabled)
            with mock.patch.dict(os.environ, {"ADVISOR24_UNIFIED_PROPERTY_ENGINE": "1"}):
                self.assertTrue(engine_enabled())
        finally:
            engine_impl._default_engine = original

    def test_flag_off_bale_params_match_legacy_mapping(self):
        from bot.flows.search import build_api_params
        state = SimpleNamespace(
            trade="خرید", ptype="آپارتمان", space_min=90, space_max=160,
            price_min=10000000000, price_max=50000000000,
            floor_min=None, floor_max=None, rooms_min=2, rooms_max=None,
            total_floors_min=None, total_floors_max=None,
            units_min=None, units_max=None, construct_types=[], deed_types=[],
            elevator=True, parking=None, warehouse=None, installation=None,
            luxury=None, ocasion=None, urgent=None, area_ids=["a1"])
        with mock.patch.dict(os.environ, {"ADVISOR24_UNIFIED_PROPERTY_ENGINE": "0"}):
            params = build_api_params(state)
        self.assertEqual(params["propertyTypeName"], "آپارتمان")
        self.assertEqual(params["buildingTypeName"], "مسکونی")
        self.assertEqual(params["tradeTypeName"], "فروش")
        self.assertEqual(params["inputs[space][gte]"], 90)


class TestShare400Isolation(unittest.TestCase):
    def test_info_400_then_list_hit_no_share_no_retry(self):
        share_counter = {"n": 0}
        calls = {"info": 0}

        def http_get_400(url, **kw):
            calls["info"] += 1
            return FakeResponse(400, {"detail": "bad request"})

        provider = MelkTabrizProvider(
            http_get=http_get_400,
            list_fetcher=lambda params, source=None: _list_payload([apartment_61934()]),
            share_fetcher=lambda code, source=None: share_counter.__setitem__("n", share_counter["n"] + 1),
            max_attempts=2, retry_delay=0)
        engine = UnifiedPropertyEngine(provider)
        result = engine.get_details("61934", AccessContext(consumer="mcp"))
        self.assertEqual(result.status, "found")
        self.assertEqual(result.property.source_kind, "list")
        self.assertEqual(calls["info"], 1)       # 400 is not retryable
        self.assertEqual(share_counter["n"], 0)  # Share only after list miss

    def test_land_details_via_engine_search_hard_filter(self):
        engine = _engine(list_rows=[land_62191()])
        result = engine.search(engine_module.PropertyQuery(
            trade_type=TradeType.SALE, property_types=["land_residential"],
            price_max=50000000000, space_min=100))
        self.assertEqual([p.code for p in result.items], ["62191"])
        self.assertEqual(result.items[0].attribute_value("x_unit"), 25)
        self.assertEqual(result.items[0].attribute_value("build_percent"), 60)
        self.assertEqual(result.items[0].attribute_value("sanad"), "شش‌دانگ")


if __name__ == "__main__":
    unittest.main()

"""Backend tests for the price-distribution analysis (bands, service, API)."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
_TMP = tempfile.mkdtemp(prefix="pa-test-")
os.environ.setdefault("DATABASE_URL", f"sqlite:///{Path(_TMP, 'test.db').as_posix()}")
os.environ.setdefault("APP_SECRET_KEY", "price-analysis-test-key")
os.environ.setdefault("BOT_MOCK_DATA", "1")

from core import price_analysis as pa  # noqa: E402
from core import price_analysis_service as service  # noqa: E402


def row(code, price=None, *, hide=False, published=True, day="2026-12-01",
        property_type="آپارتمان", trade="فروش", space=100):
    return {
        "code": code, "title": f"فایل {code}", "propertyType": property_type,
        "buildingType": "مسکونی", "tradeType": trade,
        "totalPrice": price, "hidePrice": hide, "space": space,
        "isPublished": published, "updatedAt": day,
        "inputs": {"space": space}, "details": [],
    }


class FixtureProvider:
    is_fixture = True

    def __init__(self, pages):
        self.pages = {int(page): rows for page, rows in pages.items()}
        self.calls = 0
        self.total = sum(len(rows) for rows in self.pages.values())

    def search_list_page(self, params, source=None):
        self.calls += 1
        page = int(params.get("page") or 1)
        rows = self.pages.get(page, [])
        return {
            "status": True,
            "list": list(rows),
            "pagination": {
                "has_more": page < max(self.pages or {1: []}),
                "total_pages": len(self.pages),
                "total_count": self.total,
            },
        }


class BandTests(unittest.TestCase):
    def setUp(self):
        self.bands = pa.default_bands()

    def test_default_bands_and_required_35_40(self):
        keys = [band.key for band in self.bands]
        self.assertEqual(len(keys), 13)
        self.assertIn("35-40", keys)
        self.assertEqual(keys[0], "lt10")
        self.assertEqual(keys[-1], "gte110")

    def test_boundaries_are_half_open_without_overlap(self):
        price = lambda billion: int(billion * pa.BILLION)  # noqa: E731
        cases = {
            0.5: "lt10", 9.999: "lt10", 10: "10-15", 14.999: "10-15",
            15: "15-20", 19.999: "15-20", 20: "20-25", 35: "35-40",
            39.999: "35-40", 40: "40-50", 109.999: "90-110", 110: "gte110",
            900: "gte110",
        }
        for billion, expected in cases.items():
            self.assertEqual(pa.classify_price(price(billion), self.bands).key, expected,
                             f"{billion} billion")

    def test_invalid_prices_never_enter_under_ten(self):
        for value in (None, 0, 0.0, -5, 100, pa.MIN_VALID_TOMAN - 1,
                      pa.MAX_VALID_TOMAN + 1, float("nan"), float("inf")):
            self.assertIsNone(pa.classify_price(value, self.bands), repr(value))

    def test_validate_rejects_gap_overlap_and_bad_edges(self):
        base = pa.DEFAULT_BAND_SPEC
        with self.assertRaises(pa.BandConfigError):
            pa.validate_bands(base[:-1] + ({"key": "x", "label": "x", "min_billion": 110,
                                            "max_billion": 120},))
        overlap = [dict(item) for item in base]
        overlap[1]["min_billion"] = 9
        with self.assertRaises(pa.BandConfigError):
            pa.validate_bands(overlap)
        gap = [dict(item) for item in base]
        gap[4]["min_billion"] = 26
        with self.assertRaises(pa.BandConfigError):
            pa.validate_bands(gap)
        with self.assertRaises(pa.BandConfigError):
            pa.validate_bands([{"key": "a", "label": "a", "min_billion": 5, "max_billion": None}])
        with self.assertRaises(pa.BandConfigError):
            pa.validate_bands([])

    def test_override_file_is_used_and_invalid_file_falls_back(self):
        path = Path(_TMP, "bands.json")
        path.write_text(json.dumps({"bands": [
            {"key": "low", "label": "کم", "min_billion": 0, "max_billion": 50},
            {"key": "high", "label": "زیاد", "min_billion": 50, "max_billion": None},
        ]}), encoding="utf-8")
        os.environ["ADVISOR24_PRICE_ANALYSIS_BANDS"] = str(path)
        try:
            bands, meta = pa.load_bands()
            self.assertEqual([band.key for band in bands], ["low", "high"])
            self.assertEqual(meta["source"], "custom")
            path.write_text(json.dumps({"bands": [
                {"key": "a", "label": "a", "min_billion": 0, "max_billion": 5},
            ]}), encoding="utf-8")
            bands, meta = pa.load_bands()
            self.assertEqual([band.key for band in bands][0], "lt10")
            self.assertEqual(meta["source"], "default")
            self.assertTrue(meta["override_error"])
        finally:
            os.environ.pop("ADVISOR24_PRICE_ANALYSIS_BANDS", None)


class ServiceTests(unittest.TestCase):
    def setUp(self):
        service.clear_cache()
        self.rows = [
            row("1001", 12_000_000_000),
            row("1002", 15_000_000_000),
            row("1003", 35_500_000_000),
            row("1004", 500_000_000, hide=True),
            row("1005", None),
            row("1006", 20_000_000_000, published=False),
            row("1007", 0),
            row("1008", 46_000_000_000),
        ]

    def report(self, pages=None, **kwargs):
        pages = pages or {1: self.rows}
        return service.report("ui_advisor", kwargs.pop("filters", {}),
                              provider=FixtureProvider(pages), **kwargs)

    def test_distribution_dedupe_and_invalid_prices(self):
        data = self.report()
        summary = data["summary"]
        self.assertEqual(summary["scanned"], 8)
        self.assertEqual(summary["filtered"], 1)       # unpublished
        self.assertEqual(summary["unpriced"], 2)       # hidden + missing
        self.assertEqual(summary["invalid_price"], 1)  # zero
        self.assertEqual(summary["valid_priced"], 4)
        counts = {band["key"]: band["count"] for band in data["bands"]}
        self.assertEqual(counts["lt10"], 0)
        self.assertEqual(counts["10-15"], 1)
        self.assertEqual(counts["15-20"], 1)
        self.assertEqual(counts["35-40"], 1)
        self.assertEqual(counts["40-50"], 1)
        self.assertEqual(counts["gte110"], 0)
        self.assertEqual(data["data_mode"], "preview")
        self.assertEqual(data["summary"]["most_band"]["key"], "10-15")

    def test_duplicate_ids_count_once(self):
        pages = {1: [row("1", 12_000_000_000), row("1", 12_000_000_000), row("2", 12_000_000_000)]}
        data = self.report(pages=pages)
        self.assertEqual(data["summary"]["scanned"], 2)
        self.assertEqual(data["summary"]["duplicates"], 1)
        self.assertEqual(data["summary"]["valid_priced"], 2)

    def test_percentages_use_valid_price_denominator(self):
        data = self.report()
        total = sum(band["percent"] for band in data["bands"])
        self.assertAlmostEqual(total, 100.0, places=1)
        self.assertEqual(data["summary"]["unpriced"] + data["summary"]["invalid_price"], 3)
        self.assertIn("مخرج", " ".join(data["report"]["paragraphs"]))
        self.assertTrue(any("قیمت معتبر ندارد" in item for item in data["report"]["warnings"]))

    def test_truncated_coverage_is_reported_never_final(self):
        pages = {1: [row("1", 12_000_000_000)], 2: [row("2", 22_000_000_000)]}
        data = service.report("ui_advisor", {}, provider=FixtureProvider(pages), max_pages=1)
        self.assertTrue(data["coverage"]["truncated"])
        self.assertTrue(data["coverage"]["partial"])
        self.assertIn("پوشش کامل نیست", data["coverage"]["note"])

    def test_date_filter_uses_existing_field_and_warns(self):
        pages = {1: [
            row("1", 12_000_000_000, day="2026-01-01"),
            row("2", 22_000_000_000, day="2026-12-01"),
            row("3", 32_000_000_000, day=None),
        ]}
        pages[1][2]["updatedAt"] = None
        data = self.report(pages=pages, filters={"date_from": "2026-06-01"})
        self.assertEqual(data["summary"]["valid_priced"], 1)
        self.assertEqual(data["summary"]["missing_date"], 1)
        self.assertTrue(any("تاریخ" in item for item in data["report"]["warnings"]))

    def test_rent_uses_deposit_and_sale_filter(self):
        pages = {1: [
            row("1", None, trade="رهن و اجاره"),
            row("2", 40_000_000_000),
        ]}
        pages[1][0]["deposite_price"] = 25_000_000_000
        data = self.report(pages=pages, filters={"trade_type": "rent"})
        self.assertEqual(data["summary"]["valid_priced"], 1)
        self.assertEqual(data["bands"][4]["key"], "25-30")
        self.assertEqual(data["bands"][4]["count"], 1)

    def test_invalid_filters_are_rejected(self):
        for filters in ({"trade_type": "buy"}, {"price_min": "10", "price_max": "5"},
                        {"property_types": ["unknown"]}, {"date_from": "not-a-date"}):
            with self.assertRaises(service.PriceAnalysisError):
                service.normalize_filters(filters)

    def test_cache_hit_then_forced_refresh(self):
        provider = FixtureProvider({1: self.rows})
        first = service.report("ui_advisor", {}, provider=provider)
        self.assertFalse(first["from_cache"])
        calls = provider.calls
        second = service.report("ui_advisor", {}, provider=provider)
        self.assertTrue(second["from_cache"])
        self.assertEqual(provider.calls, calls)
        third = service.report("ui_advisor", {}, provider=provider, force=True)
        self.assertFalse(third["from_cache"])
        self.assertGreaterEqual(provider.calls, calls)

    def test_report_is_single_dataset_for_chart_table_text(self):
        data = self.report()
        counts = sum(band["count"] for band in data["bands"])
        self.assertEqual(counts, data["summary"]["valid_priced"])
        self.assertEqual(len(data["report"]["paragraphs"]), len(set(data["report"]["paragraphs"])))
        text = " ".join(data["report"]["paragraphs"])
        self.assertNotIn("مالیات بر ارزش افزوده", text)
        self.assertIn("ارزش معامله", text)


class RouteAuthTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from fastapi.testclient import TestClient
        from apps.web import main
        cls.main = main
        cls.client = TestClient(main.app)

    def test_page_requires_login(self):
        with self.client as client:
            response = client.get("/panel/price-analysis", follow_redirects=False)
        self.assertIn(response.status_code, (401, 303, 307))

    def test_report_api_requires_login(self):
        with self.client as client:
            response = client.get("/api/tenants/ui_advisor/price-analysis")
        self.assertEqual(response.status_code, 401)

    def test_refresh_requires_login(self):
        with self.client as client:
            response = client.post("/api/tenants/ui_advisor/price-analysis/refresh", json={})
        self.assertEqual(response.status_code, 401)


if __name__ == "__main__":
    unittest.main(verbosity=2)

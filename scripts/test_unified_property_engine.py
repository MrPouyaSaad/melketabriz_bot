"""Unified Property Engine tests (Advisor24 Master Prompt Phase 18).

Fixtures for 61934/43016/19771/62191 are built from the field values stated
in the verified spec (space/floor/rooms/year/options etc.); the raw provider
payloads are not stored in this repository, so these fixtures reproduce the
stated attributes only and never invent additional provider fields.
Extensibility fixtures are explicitly TEST-ONLY synthetic payloads.
"""
import unittest
from types import SimpleNamespace

from core.property_engine import (
    AccessContext, MelkTabrizProvider, NormalizedProperty, PropertyEngineError,
    PropertyQuery, TradeType, UnifiedPropertyEngine, build_provider_params,
    get_default_engine, is_provider_supported, normalize_property,
    normalize_query, parse_money_toman, resolve_category_id, to_legacy_dict,
    to_public_dict,
)
from core.property_engine.provider import classify_http_status


def _detail(name, label, value, unit=None, special=False):
    return {"name": name, "label": label, "value": value, "unit": unit or "", "isSpecial": special}


def apartment_61934():
    return {
        "_id": "665000000000000000061934", "code": "61934",
        "title": "آپارتمان ۶۰ متری",
        "tradeType": "فروش", "buildingType": "مسکونی", "propertyType": "آپارتمان",
        "city": "تبریز", "area": "ولیعصر", "line": "ولیعصر جنوبی", "state": "آذربایجان شرقی",
        "totalPrice": 6000000000, "hidePrice": False, "isPublished": True,
        "lastStatus": "منتشر شده", "updatedAt": "2026-12-01T10:00:00Z",
        "inputs": {"space": 60, "floor": 1, "room_whole": 1, "floor_whole": 6,
                   "unit": 2, "year": 1388},
        "details": [
            _detail("space", "متراژ", 60, "متر"),
            _detail("floor", "طبقه", 1),
            _detail("room_whole", "تعداد اتاق", 1),
            _detail("floor_whole", "کل طبقات", 6),
            _detail("unit", "تعداد واحد در طبقه", 2),
            _detail("year", "سال ساخت", 1388),
            _detail("direction", "موقعیت", "شمالی"),
        ],
        "options": [{"name": "آسانسور", "value": True}, {"name": "پارکینگ", "value": True},
                    {"name": "انباری", "value": True}],
        "customerDescriptionList": ["واحد تک واحدی، رو به آفتاب"],
        "images": [{"image": "images/61934/a.webp", "thumbnail": "thumbnail/61934/a.webp"}],
    }


def house_43016():
    return {
        "_id": "665000000000000000043016", "code": "43016",
        "title": "خانه حیاط‌دار",
        "tradeType": "فروش", "buildingType": "مسکونی با تجاری", "propertyType": "خانه،حیاط",
        "city": "تبریز", "area": "رشدیه", "totalPrice": 25000000000,
        "hidePrice": False, "isPublished": True, "lastStatus": "منتشر شده",
        "inputs": {"space": 250, "land_area": 378, "commercial_area": 150,
                   "x_unit": 28, "floor_whole": 2, "room_whole": 4, "year": 1369},
        "details": [
            _detail("space", "متراژ", 250, "متر"),
            _detail("land_area", "متراژ زمین", 378, "متر"),
            _detail("commercial_area", "متراژ تجاری", 150, "متر"),
            _detail("x_unit", "عرض قطعه", 28, "متر"),
            _detail("floor_whole", "کل طبقات", 2),
            _detail("room_whole", "تعداد اتاق", 4),
            _detail("construct_type", "نوع سازه", "آجری"),
            _detail("exchangeable", "قابلیت معاوضه", "دارد"),
            _detail("year", "سال ساخت", 1369),
        ],
        "options": [],
        "customerDescriptionList": ["خانه دوطبقه ساخته سال ساخت 1347 با قابلیت معاوضه"],
        "images": [{"image": "images/43016/a.webp", "thumbnail": "thumbnail/43016/a.webp"}],
    }


def shop_19771():
    return {
        "_id": "665000000000000000019771", "code": "19771",
        "title": "مغازه ۷۰۰ متری",
        "tradeType": "فروش", "buildingType": "تجاری-خدماتی", "propertyType": "مغازه",
        "city": "تبریز", "area": "مرکز شهر", "totalPrice": 90000000000,
        "hidePrice": False, "isPublished": True, "lastStatus": "منتشر شده",
        "inputs": {"space": 700},
        "details": [
            _detail("space", "متراژ", 700, "متر"),
            _detail("floor_area", "متراژ کف", 700, "متر"),
            _detail("balcony_area", "متراژ بالکن", 50, "متر"),
            _detail("basement_area", "متراژ زیرزمین", 120, "متر"),
            _detail("shop_height", "ارتفاع مغازه", 4, "متر"),
            _detail("front_length", "طول دهنه", 12, "متر"),
            _detail("passage_area", "متراژ گذر", 8, "متر"),
        ],
        "options": [],
        "customerDescriptionList": ["متراژ کف 600 متر با بالکن 104 متری"],
        "images": [{"image": "images/19771/a.webp", "thumbnail": "thumbnail/19771/a.webp"}],
    }


def land_62191():
    return {
        "_id": "665000000000000000062191", "code": "62191",
        "title": "زمین ۶۷۲ متری",
        "tradeType": "فروش", "buildingType": "مسکونی", "propertyType": "زمین یا ملک کلنگی",
        "city": "تبریز", "area": "باغمیشه", "totalPrice": 20000000000,
        "hidePrice": False, "isPublished": True, "lastStatus": "منتشر شده",
        "inputs": {"space": 672},
        "details": [
            _detail("space", "متراژ", 672, "متر"),
            _detail("direction", "موقعیت", "شمال‌شرقی"),
            _detail("x_unit", "عرض قطعه", 25, "متر"),
            _detail("passage_area", "متراژ گذر", 10, "متر"),
            _detail("build_percent", "درصد ساخت", 60, "%"),
            _detail("sanad", "نوع سند", "شش‌دانگ"),
        ],
        "options": [],
        "customerDescriptionList": ["زمین با سند شش‌دانگ"],
        "images": [],
    }


class FakeResponse:
    def __init__(self, status_code=200, payload=None):
        self.status_code = status_code
        self._payload = payload

    def json(self):
        return self._payload


class TestFourRealProperties(unittest.TestCase):
    def test_apartment_61934_dimensions_kept_separate(self):
        prop = normalize_property(apartment_61934(), source_kind="info")
        self.assertEqual(prop.code, "61934")
        self.assertIs(prop.trade_type, TradeType.SALE)
        self.assertEqual(prop.building_type, "مسکونی")
        self.assertEqual(prop.property_type, "آپارتمان")
        self.assertEqual(prop.category_id, "apartment")
        self.assertEqual(prop.space, 60)
        self.assertEqual(prop.attribute_value("floor"), 1)
        self.assertEqual(prop.attribute_value("room_whole"), 1)
        self.assertEqual(prop.attribute_value("unit"), 2)
        self.assertEqual(prop.attribute_value("year"), 1388)
        self.assertIn("آسانسور", prop.amenities)
        self.assertIn("پارکینگ", prop.amenities)
        self.assertIn("انباری", prop.amenities)
        self.assertTrue(prop.is_published)
        self.assertEqual(prop.pricing.total_price, 6000000000)
        self.assertEqual(prop.pricing.price_per_meter, 100000000)
        self.assertEqual(prop.media[0].thumbnail, "https://cdn.obizim.ir/thumbnail/61934/a.webp")
        self.assertEqual(prop.media[0].image, "https://cdn.obizim.ir/images/61934/a.webp")

    def test_house_43016_building_type_not_type(self):
        prop = normalize_property(house_43016(), source_kind="info")
        self.assertEqual(prop.category_id, "house_courtyard")
        self.assertEqual(prop.building_type, "مسکونی با تجاری")  # کاربری، مستقل
        self.assertEqual(prop.property_type, "خانه،حیاط")
        self.assertEqual(prop.attribute_value("land_area"), 378)
        self.assertEqual(prop.attribute_value("commercial_area"), 150)
        self.assertEqual(prop.attribute_value("x_unit"), 28)
        self.assertEqual(prop.attribute_value("room_whole"), 4)

    def test_shop_19771_dynamic_attributes(self):
        prop = normalize_property(shop_19771(), source_kind="info")
        self.assertEqual(prop.category_id, "shop")
        self.assertEqual(prop.space, 700)
        self.assertEqual(prop.attribute_value("front_length"), 12)
        self.assertEqual(prop.attribute_value("shop_height"), 4)
        self.assertEqual(prop.attribute_value("passage_area"), 8)

    def test_land_62191(self):
        prop = normalize_property(land_62191(), source_kind="info")
        self.assertEqual(prop.space, 672)
        self.assertEqual(prop.attribute_value("x_unit"), 25)
        self.assertEqual(prop.attribute_value("build_percent"), 60)
        self.assertEqual(prop.attribute_value("sanad"), "شش‌دانگ")
        self.assertEqual(prop.category_id, "land_residential")

    def test_contradictions_recorded_never_auto_fixed(self):
        apt = normalize_property(apartment_61934(), source_kind="info")
        kinds = {(i.field, i.kind) for i in apt.quality_issues}
        self.assertIn(("unit", "contradiction"), kinds)
        self.assertEqual(apt.attribute_value("unit"), 2)  # structured wins
        self.assertIn("تک واحدی", apt.description)        # text preserved

        house = normalize_property(house_43016(), source_kind="info")
        self.assertIn(("year", "contradiction"),
                      {(i.field, i.kind) for i in house.quality_issues})
        self.assertEqual(house.attribute_value("year"), 1369)

        shop = normalize_property(shop_19771(), source_kind="info")
        fields = {i.field for i in shop.quality_issues if i.kind == "contradiction"}
        self.assertEqual(fields, {"floor_area", "balcony_area"})
        self.assertEqual(shop.attribute_value("floor_area"), 700)
        self.assertEqual(shop.attribute_value("balcony_area"), 50)

    def test_unpublished_and_hide_price(self):
        raw = apartment_61934()
        raw["isPublished"] = False
        prop = normalize_property(raw)
        self.assertFalse(prop.is_published)
        raw2 = apartment_61934()
        raw2["hidePrice"] = True
        prop2 = normalize_property(raw2)
        self.assertTrue(prop2.pricing.hide_price)
        self.assertIsNone(prop2.pricing.total_price)

    def test_inputs_only_fields_preserved(self):
        raw = apartment_61934()
        raw["inputs"]["elevator"] = True
        raw["inputs"]["future_unknown_field"] = "x"
        prop = normalize_property(raw)
        self.assertIn("future_unknown_field", prop.extra_inputs)
        labels = [a["label"] for a in __import__(
            "core.property_engine.normalizer", fromlist=["dynamic_display"]
        ).dynamic_display(prop)]
        self.assertIn("آسانسور", labels)


class TestExtensibility(unittest.TestCase):
    def test_synthetic_rent_apartment(self):
        raw = {
            "code": "800001", "title": "TEST-ONLY rent fixture",
            "tradeType": "رهن و اجاره", "buildingType": "مسکونی",
            "propertyType": "آپارتمان", "city": "تبریز", "area": "رشدیه",
            "deposite_price": 2000000000, "rent_price": 30000000,
            "isRental": True, "isPublished": True, "lastStatus": "منتشر شده",
            "inputs": {"space": 110, "room_whole": 2},
            "details": [_detail("space", "متراژ", 110, "متر"),
                        _detail("x_test_only_new", "ویژگی آزمایشی", "مقدار")],
            "options": [], "customerDescriptionList": [], "images": [],
        }
        prop = normalize_property(raw)
        self.assertIn(prop.trade_type, {TradeType.RENT, TradeType.RENT_AND_MORTGAGE})
        self.assertEqual(prop.pricing.deposit, 2000000000)
        self.assertEqual(prop.pricing.rent_monthly, 30000000)
        self.assertEqual(prop.attribute_value("x_test_only_new"), "مقدار")

    def test_synthetic_villa_shed_and_industrial_land(self):
        villa = normalize_property({
            "code": "800002", "tradeType": "فروش", "propertyType": "ویلای مسکونی",
            "totalPrice": 30000000000, "isPublished": True,
            "details": [_detail("land_area", "متراژ زمین", 500, "متر")], "images": [],
        })
        self.assertEqual(villa.category_id, "villa_residential")
        self.assertFalse(is_provider_supported("villa_residential"))

        shed = normalize_property({
            "code": "800003", "tradeType": "فروش", "propertyType": "سوله",
            "totalPrice": 40000000000, "isPublished": True,
            "details": [_detail("height", "ارتفاع سوله", 8, "متر")], "images": [],
        })
        self.assertEqual(shed.category_id, "shed_industrial")
        self.assertEqual(shed.attribute_value("height"), 8)

        ind = resolve_category_id("زمین صنعتی")
        self.assertEqual(ind, "land_industrial")
        self.assertFalse(is_provider_supported(ind))
        params, _ = build_provider_params(PropertyQuery(property_types=[ind]))
        self.assertNotIn("propertyTypeName", params)  # unsupported never sent

    def test_unknown_attribute_never_crashes(self):
        raw = apartment_61934()
        raw["details"].append(_detail("brand_new_attribute", "جدید", 42))
        raw["unknown_top_level"] = {"nested": [1, 2, 3]}
        prop = normalize_property(raw)
        self.assertEqual(prop.attribute_value("brand_new_attribute"), 42)


class TestQueryAndParams(unittest.TestCase):
    def test_money_and_range_validation(self):
        self.assertEqual(parse_money_toman("۴۰ میلیارد"), 40000000000)
        self.assertEqual(parse_money_toman("800 میلیون"), 800000000)
        self.assertEqual(parse_money_toman(1500000000), 1500000000)
        query = normalize_query({"budget_min": "۱۰ میلیارد", "budget_max": "۵۰ میلیارد",
                                 "area_min": "۹۰ متر", "property_type": "آپارتمان"})
        self.assertEqual(query.price_min, 10000000000)
        self.assertEqual(query.space_min, 90)
        self.assertEqual(query.property_types, ["apartment"])
        with self.assertRaises(PropertyEngineError):
            normalize_query({"budget_min": 50000000000, "budget_max": 10000000000})

    def test_legacy_param_equivalence(self):
        cases = [
            (PropertyQuery(trade_type=TradeType.SALE, property_types=["apartment"],
                           space_min=90, space_max=160, price_min=10000000000,
                           price_max=50000000000, rooms_min=2, elevator=True,
                           area_ids=["a1", "a2"]),
             {"tradeTypeName": "فروش", "buildingTypeName": "مسکونی",
              "propertyTypeName": "آپارتمان", "inputs[space][gte]": 90,
              "inputs[space][lte]": 160, "inputs[totalPrice][gte]": 10000000000,
              "inputs[totalPrice][lte]": 50000000000, "inputs[room_whole][gte]": 2,
              "inputs[elevator]": "true", "area": "a1,a2", "sort": "-totalPrice"}),
            (PropertyQuery(trade_type=TradeType.SALE, property_types=["house_courtyard"]),
             {"tradeTypeName": "فروش", "buildingTypeName": "مسکونی",
              "propertyTypeName": "خانه،حیاط،ویلایی", "sort": "-totalPrice"}),
            (PropertyQuery(trade_type=TradeType.SALE, property_types=["shop"]),
             {"tradeTypeName": "فروش", "buildingTypeName": "تجاری-خدماتی",
              "propertyTypeName": "مغازه", "sort": "-totalPrice"}),
            (PropertyQuery(trade_type=TradeType.SALE, property_types=["land_residential"]),
             {"tradeTypeName": "فروش", "buildingTypeName": "مسکونی",
              "propertyTypeName": "زمین یا ملک کلنگی", "sort": "-totalPrice"}),
            (PropertyQuery(trade_type=TradeType.RENT_AND_MORTGAGE,
                           deposit_min=1000000000, deposit_max=3000000000),
             {"tradeTypeName": "رهن و اجاره", "inputs[deposite_price][gte]": 1000000000,
              "inputs[deposite_price][lte]": 3000000000, "sort": "-deposite_price"}),
        ]
        for query, expected in cases:
            params, unsupported = build_provider_params(query)
            self.assertEqual(params, expected, query)
            self.assertEqual(unsupported, [])

    def test_bale_build_api_params_delegates(self):
        from bot.flows.search import build_api_params
        state = SimpleNamespace(
            trade="خرید", ptype="آپارتمان", space_min=90, space_max=160,
            price_min=10000000000, price_max=50000000000,
            floor_min=None, floor_max=None, rooms_min=2, rooms_max=None,
            total_floors_min=None, total_floors_max=None,
            units_min=None, units_max=None, construct_types=[], deed_types=[],
            elevator=True, parking=None, warehouse=None, installation=None,
            luxury=None, ocasion=None, urgent=None, area_ids=["a1"])
        params = build_api_params(state)
        self.assertEqual(params["propertyTypeName"], "آپارتمان")
        self.assertEqual(params["buildingTypeName"], "مسکونی")
        self.assertEqual(params["tradeTypeName"], "فروش")
        self.assertEqual(params["inputs[space][gte]"], 90)
        self.assertEqual(params["area"], "a1")

    def test_bale_build_api_params_land_delegates(self):
        from bot.flows.search import build_api_params
        state = SimpleNamespace(
            trade="خرید", ptype="زمین یا ملک کلنگی", space_min=500, space_max=None,
            price_min=None, price_max=50000000000,
            floor_min=None, floor_max=None, rooms_min=None, rooms_max=None,
            total_floors_min=None, total_floors_max=None,
            units_min=None, units_max=None, construct_types=[], deed_types=[],
            elevator=None, parking=None, warehouse=None, installation=None,
            luxury=None, ocasion=None, urgent=None, area_ids=[])
        params = build_api_params(state)
        self.assertEqual(params["propertyTypeName"], "زمین یا ملک کلنگی")
        self.assertEqual(params["buildingTypeName"], "مسکونی")
        self.assertEqual(params["tradeTypeName"], "فروش")
        self.assertEqual(params["inputs[space][gte]"], 500)

    def test_land_residential_is_provider_supported_but_not_commercial_or_office(self):
        self.assertTrue(is_provider_supported("land_residential"))
        self.assertFalse(is_provider_supported("land_commercial"))
        self.assertFalse(is_provider_supported("land_industrial"))
        self.assertFalse(is_provider_supported("office"))


class TestProviderErrors(unittest.TestCase):
    def test_status_classification_and_retry_policy(self):
        self.assertEqual(classify_http_status(400).kind, "invalid_request")
        self.assertFalse(classify_http_status(400).retryable)
        self.assertFalse(classify_http_status(401).retryable)
        self.assertEqual(classify_http_status(404).kind, "not_found")
        self.assertTrue(classify_http_status(429).retryable)
        self.assertTrue(classify_http_status(503).retryable)

        calls = {"n": 0}

        def http_400(url, **kw):
            calls["n"] += 1
            return FakeResponse(400, {})

        provider = MelkTabrizProvider(http_get=http_400, max_attempts=2, retry_delay=0)
        with self.assertRaises(PropertyEngineError) as caught:
            provider.get_info_by_code("61934")
        self.assertEqual(caught.exception.info.kind, "invalid_request")
        self.assertEqual(calls["n"], 1)  # no blind retry

        def http_503(url, **kw):
            calls["n"] += 1
            return FakeResponse(503, {})

        provider = MelkTabrizProvider(http_get=http_503, max_attempts=2, retry_delay=0)
        with self.assertRaises(PropertyEngineError):
            provider.get_info_by_code("61934")
        self.assertEqual(calls["n"], 3)  # 1 + 2 attempts

        def http_timeout(url, **kw):
            raise TimeoutError("slow")

        provider = MelkTabrizProvider(http_get=http_timeout, max_attempts=1, retry_delay=0)
        with self.assertRaises(PropertyEngineError) as caught:
            provider.get_info_by_code("61934")
        self.assertEqual(caught.exception.info.kind, "timeout")

    def test_info_url_is_public_apu_never_arm(self):
        provider = MelkTabrizProvider()
        url = provider.info_url({"api_base_url": "https://arus-api.melketabriz.ir/api/apu"}, "61934")
        self.assertEqual(
            url, "https://arus-api.melketabriz.ir/api/apu/properties/info/by-code/61934")
        self.assertNotIn("/apm/", url)


class TestEngineSearchDetails(unittest.TestCase):
    def _engine(self, list_pages, info_payloads=None, share=None):
        calls = {"list": 0, "info": 0}

        def list_fetcher(params, source=None):
            calls["list"] += 1
            page = int(params.get("page") or 1)
            rows, has_more = list_pages.get(page, ([], False))
            return {"status": True, "list": rows,
                    "pagination": {"has_more": has_more,
                                   "total_pages": max(list_pages) if list_pages else 0,
                                   "total_count": None}}

        def http_get(url, **kw):
            calls["info"] += 1
            code = url.rsplit("/", 1)[-1]
            payload = (info_payloads or {}).get(code)
            if payload is None:
                return FakeResponse(404, {})
            return FakeResponse(200, {"status": True, "data": payload})

        provider = MelkTabrizProvider(
            http_get=http_get, list_fetcher=list_fetcher,
            share_fetcher=(lambda code, source=None: share),
            max_attempts=1, retry_delay=0)
        return UnifiedPropertyEngine(provider), calls

    def test_search_hard_filter_dedupe_and_ranking(self):
        good = apartment_61934(); good["code"] = "100001"; good["totalPrice"] = 12000000000
        mid = apartment_61934(); mid["code"] = "100002"; mid["totalPrice"] = 45000000000
        over = apartment_61934(); over["code"] = "100003"; over["totalPrice"] = 90000000000
        unpub = apartment_61934(); unpub["code"] = "100004"; unpub["isPublished"] = False
        engine, _ = self._engine({1: ([good, mid, over, unpub, good], False)})
        result = engine.search(PropertyQuery(
            trade_type=TradeType.SALE, property_types=["apartment"],
            price_min=10000000000, price_max=50000000000, page=1, limit=24))
        codes = [p.code for p in result.items]
        # budget_fit is centre-preferring (same _range_fit shape as
        # core.recommendation): 45B sits nearer the 10-50B centre than 12B.
        self.assertEqual(codes, ["100002", "100001"])  # deduped + hard-filtered
        self.assertIn("100001", result.scores)
        self.assertGreater(result.scores["100001"]["budget_fit"], 0)

    def test_post_filter_refill_pagination(self):
        page1_row = land_62191(); page1_row["code"] = "200001"
        page1_row["details"] = [d for d in page1_row["details"] if d["name"] != "x_unit"]
        page2_row = land_62191(); page2_row["code"] = "200002"
        engine, calls = self._engine({1: ([page1_row], True), 2: ([page2_row], False)})
        result = engine.search(PropertyQuery(
            trade_type=TradeType.SALE, limit=1, page=1,
            dynamic_filters={"x_unit": {"min": 20}}))
        self.assertTrue(result.post_filtered)
        self.assertIn("dynamic_filters(post-filter)", result.unsupported_filters)
        self.assertEqual([p.code for p in result.items], ["200002"])
        self.assertGreaterEqual(calls["list"], 2)

    def test_details_info_cache_and_unpublished(self):
        engine, calls = self._engine({}, info_payloads={"61934": apartment_61934()})
        first = engine.get_details("61934", AccessContext(consumer="ai_chat"))
        self.assertEqual(first.status, "found")
        self.assertEqual(first.property.source_kind, "info")
        self.assertEqual(first.property.attribute_value("unit"), 2)
        second = engine.get_details("61934", AccessContext(consumer="ai_chat"))
        self.assertTrue(second.from_cache)
        self.assertEqual(calls["info"], 1)

        unpub = apartment_61934(); unpub["isPublished"] = False
        engine2, _ = self._engine({}, info_payloads={"61934": unpub})
        denied = engine2.get_details("61934", AccessContext(consumer="mcp"))
        self.assertEqual(denied.status, "unpublished")

    def test_details_fallback_chain_to_list(self):
        row = apartment_61934()
        engine, _ = self._engine({1: ([row], False)}, info_payloads={})
        result = engine.get_details("61934", AccessContext(consumer="internal"))
        self.assertEqual(result.status, "found")
        self.assertEqual(result.property.source_kind, "list")

    def test_empty_and_unavailable_are_distinct(self):
        engine, _ = self._engine({1: ([], False)})
        result = engine.search(PropertyQuery(trade_type=TradeType.SALE))
        self.assertEqual(result.items, [])

        def failing(params, source=None):
            raise PropertyEngineError(
                __import__("core.property_engine.models", fromlist=["ProviderErrorInfo"])
                .ProviderErrorInfo("source_unavailable", True))

        provider = MelkTabrizProvider(list_fetcher=failing)
        engine2 = UnifiedPropertyEngine(provider)
        with self.assertRaises(PropertyEngineError):
            engine2.search(PropertyQuery(trade_type=TradeType.SALE))


class TestAccessAndLegacyShape(unittest.TestCase):
    def test_public_dto_strips_internal_data(self):
        prop = normalize_property(apartment_61934(), source_kind="info")
        dto = to_public_dict(prop, AccessContext(consumer="ai_chat"))
        self.assertNotIn("raw", dto)
        self.assertNotIn("_id", dto)
        self.assertNotIn("realtor", dto)
        self.assertEqual(dto["category_id"], "apartment")
        self.assertEqual(dto["thumbnails"], ["https://cdn.obizim.ir/thumbnail/61934/a.webp"])
        with_ids = to_public_dict(prop, AccessContext(consumer="internal", include_internal_ids=True))
        self.assertEqual(with_ids["_id"], prop.internal_id)

    def test_legacy_dict_superset_and_parse_property(self):
        prop = normalize_property(house_43016(), source_kind="info")
        legacy = to_legacy_dict(prop)
        for key in ("code", "title", "city", "area", "space", "is_rental", "images",
                    "publication_status", "is_published", "ptype", "trade_type",
                    "price_per_meter", "price", "deposit", "rent", "floor", "rooms",
                    "total_floors", "units_per_floor", "year", "direction",
                    "build_type", "doc_type", "land_area", "plot_width", "passage",
                    "basement_area", "height", "front_length", "amenities"):
            self.assertIn(key, legacy)
        self.assertEqual(legacy["building_type"], "مسکونی با تجاری")
        self.assertEqual(legacy["category_id"], "house_courtyard")

        from bot.api_client import parse_property
        parsed = parse_property(apartment_61934())
        self.assertEqual(parsed["code"], "61934")
        self.assertEqual(parsed["ptype"], "آپارتمان")
        self.assertEqual(parsed["images"][0]["thumbnail"], "thumbnail/61934/a.webp")

    def test_normalize_images_preserves_thumbnail_and_public_images(self):
        from bot.api_client import _normalize_property_images
        from apps.web.property_api_routes import _public_images
        items = _normalize_property_images(
            [{"image": "images/1/a.webp", "thumbnail": "thumbnail/1/a.webp"},
             {"image": "https://cdn.obizim.ir/images/1/b.webp"}])
        self.assertEqual(items[0]["thumbnail"], "thumbnail/1/a.webp")
        public = _public_images(items + [{"image": "images/1/c.webp",
                                          "thumbnail": "thumbnail/1/c.webp"}])
        self.assertEqual(public[0]["thumbnail"], "https://cdn.obizim.ir/thumbnail/1/a.webp")
        self.assertEqual(public[-1]["thumbnail"], "https://cdn.obizim.ir/thumbnail/1/c.webp")

    def test_mcp_share_details_info_first(self):
        import core.property_engine as engine_module
        original = engine_module.get_default_engine

        def fake_engine():
            provider = MelkTabrizProvider(
                http_get=lambda url, **kw: FakeResponse(
                    200, {"status": True, "data": shop_19771()}),
                max_attempts=1, retry_delay=0)
            return UnifiedPropertyEngine(provider)

        engine_module.get_default_engine = fake_engine
        try:
            from property_mcp_impl.published_catalog import share_details
            result = share_details("19771")
        finally:
            engine_module.get_default_engine = original
        self.assertEqual(result["details"]["front_length"], 12)
        self.assertEqual(result["details"]["category_id"], "shop")
        self.assertIn("info/by-code", result["source"])

    def test_default_engine_stats_shape(self):
        engine = UnifiedPropertyEngine(MelkTabrizProvider(
            list_fetcher=lambda params, source=None: {
                "status": True, "list": [], "pagination": {"has_more": False}}))
        engine.search(PropertyQuery(trade_type=TradeType.SALE))
        self.assertGreaterEqual(engine.stats["searches"], 1)
        self.assertEqual(engine.stats["empty_results"], 1)


if __name__ == "__main__":
    unittest.main()

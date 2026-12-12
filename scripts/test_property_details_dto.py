"""Property-details DTO completeness (details dialog data path).

Pins the fix for «only a few specs reach the dialog»: the single DTO builder
in ``core.filing_review`` must surface every displayable field the provider
sent — ``details[]`` plus inputs-only fields, ``options`` as amenities, and
the full ``customerDescriptionList`` paragraphs — for info-source AND
list-source rows, while dropping null/empty/duplicate/sensitive entries.
"""
import copy
import unittest
from unittest import mock

from core.filing_review import _specs_from_normalized, clean_display_items
from core.property_engine.normalizer import normalize_property
from scripts.test_unified_property_engine import (
    apartment_61934, house_43016, land_62191, shop_19771,
)


def _specs(payload):
    prop = normalize_property(copy.deepcopy(payload), source_kind="info")
    return _specs_from_normalized(prop, include_images=True)


class TestDtoCompleteness(unittest.TestCase):
    def test_apartment_details_inputs_options_descriptions(self):
        payload = apartment_61934()
        # inputs-only fields (absent from details[]) must merge into the list.
        payload["inputs"] = {**payload["inputs"], "construct_type": "بتنی", "sanad": "شش‌دانگ"}
        specs = _specs(payload)
        names = [item["name"] for item in specs["details"]]
        # details[] entries from the payload
        for expected in ("space", "floor", "room_whole", "floor_whole", "unit", "year"):
            self.assertIn(expected, names)
        # inputs-only fields merged in (not present in details[])
        self.assertIn("direction", names)
        self.assertIn("construct_type", names)
        self.assertIn("sanad", names)
        # options -> structured amenities
        self.assertIn("آسانسور", specs["amenity_items"])
        self.assertIn("پارکینگ", specs["amenity_items"])
        # full seller description paragraphs, in order
        self.assertEqual(specs["descriptions"], ["واحد تک واحدی، رو به آفتاب"])
        self.assertEqual(specs["category_id"], "apartment")
        self.assertTrue(specs["images"])

    def test_land_details_complete(self):
        specs = _specs(land_62191())
        by_name = {item["name"]: item["value"] for item in specs["details"]}
        self.assertEqual(str(by_name["x_unit"]), "25")
        self.assertEqual(by_name["direction"], "شمال‌شرقی")
        self.assertEqual(str(by_name["build_percent"]), "60")
        self.assertEqual(by_name["sanad"], "شش‌دانگ")
        self.assertEqual(specs["category_id"], "land_residential")

    def test_house_and_shop_details(self):
        house = _specs(house_43016())
        house_names = {item["name"] for item in house["details"]}
        self.assertTrue({"space", "floor_whole", "land_area"} <= house_names)
        shop = _specs(shop_19771())
        shop_names = {item["name"] for item in shop["details"]}
        self.assertTrue({"space", "front_length", "shop_height", "passage_area"} <= shop_names)

    def test_null_empty_duplicate_and_sensitive_filtered(self):
        payload = apartment_61934()
        payload["details"] = list(payload["details"]) + [
            {"name": "custom_null", "label": "خالی", "value": None},
            {"name": "custom_empty", "label": "رشته خالی", "value": "  "},
            {"name": "space", "label": "متراژ تکراری", "value": 999},
            {"name": "owner_phone", "label": "تلفن مالک", "value": "09120000000"},
            {"name": "nested", "label": "توکار", "value": {"value": "دارد"}},
            {"name": "flag", "label": "پرچم", "value": False},
            {"name": "flag_on", "label": "پرچم روشن", "value": True},
        ]
        specs = _specs(payload)
        names = [item["name"] for item in specs["details"]]
        self.assertNotIn("custom_null", names)
        self.assertNotIn("custom_empty", names)
        self.assertNotIn("owner_phone", names)
        self.assertNotIn("flag", names)
        self.assertEqual(names.count("space"), 1)
        by_name = {item["name"]: item["value"] for item in specs["details"]}
        self.assertEqual(by_name["nested"], "دارد")
        self.assertEqual(by_name["flag_on"], "دارد")

    def test_descriptions_multiple_paragraphs_preserved_in_order(self):
        payload = apartment_61934()
        payload["customerDescriptionList"] = ["پاراگراف اول.", "پاراگراف دوم.", "  "]
        specs = _specs(payload)
        self.assertEqual(specs["descriptions"], ["پاراگراف اول.", "پاراگراف دوم."])
        self.assertEqual(specs["description"], "پاراگراف اول.\n\nپاراگراف دوم.")

    def test_clean_display_items_units_preserved(self):
        items = clean_display_items([
            {"name": "space", "label": "متراژ", "value": 123, "unit": "متر مربع"},
            {"name": "x", "label": "ایکس", "value": [1, 2]},
        ])
        self.assertEqual(items[0]["unit"], "متر مربع")
        self.assertEqual(items[1]["value"], "1، 2")


class TestPersianAmenityMapping(unittest.TestCase):
    def test_combined_string_split_translated_deduped(self):
        payload = apartment_61934()
        payload["options"] = [
            "elevator: parking: warehouse: security: lobby",
            "balcony", "تراس",
            {"name": "terrace", "value": True},
            {"name": "parking", "value": False},  # false option: never invented
        ]
        payload["inputs"] = {**payload["inputs"], "elevator": True, "lobby": True}
        specs = _specs(payload)
        amenities = specs["amenity_items"]
        for expected in ("آسانسور", "پارکینگ", "انباری", "سیستم امنیتی", "لابی", "بالکن", "تراس"):
            self.assertIn(expected, amenities)
        self.assertEqual(len(amenities), len(set(amenities)))
        joined = " ".join(amenities)
        self.assertNotIn("elevator", joined)
        self.assertNotIn("parking", joined)
        # terrace appears once despite 'تراس' string + terrace option tokens
        self.assertEqual(amenities.count("تراس"), 1)

    def test_unknown_token_preserved_and_input_labels_persianized(self):
        payload = apartment_61934()
        payload["options"] = [{"name": "mystery_feature", "value": True}]
        payload["inputs"] = {**payload["inputs"], "security": True, "balcony": True}
        payload["details"] = list(payload["details"]) + [
            {"name": "elevator", "value": True},
        ]
        specs = _specs(payload)
        self.assertIn("mystery_feature", specs["amenity_items"])
        self.assertIn("سیستم امنیتی", specs["amenity_items"])
        self.assertIn("بالکن", specs["amenity_items"])
        by_name = {item["name"]: item["label"] for item in specs["details"]}
        self.assertEqual(by_name["elevator"], "آسانسور")

    def test_clean_display_items_persianizes_known_tokens_only(self):
        items = clean_display_items([
            {"name": "parking", "label": "parking", "value": "elevator"},
            {"name": "custom", "label": "ویژگی سفارشی", "value": "متن آزاد فروشنده"},
        ])
        self.assertEqual(items[0]["label"], "پارکینگ")
        self.assertEqual(items[0]["value"], "آسانسور")
        self.assertEqual(items[1]["value"], "متن آزاد فروشنده")


class TestLookupAcceptsListSource(unittest.TestCase):
    def test_engine_list_source_feeds_same_dto(self):
        import core.property_engine as engine_module
        from core.filing_review import lookup_filing_property
        from core.property_engine import UnifiedPropertyEngine
        from scripts.test_unified_property_engine import FakeResponse

        payload = apartment_61934()

        def http_get(url, **kw):
            return FakeResponse(404, {})

        def list_fetcher(params, source=None):
            return {"status": True, "list": [copy.deepcopy(payload)],
                    "pagination": {"has_more": False, "total_pages": 1, "total_count": None}}

        from core.property_engine import MelkTabrizProvider
        provider = MelkTabrizProvider(http_get=http_get, list_fetcher=list_fetcher,
                                      share_fetcher=lambda c, source=None: None,
                                      max_attempts=1, retry_delay=0)
        engine = UnifiedPropertyEngine(provider)

        def no_delivery_source(bot_id):
            raise ValueError("no tenant in test")

        with mock.patch.object(engine_module, "get_default_engine", lambda: engine), \
                mock.patch("core.property_selection.delivery_source", no_delivery_source):
            result = lookup_filing_property("61934", include_images=True)
        self.assertEqual(result["status"], "found")
        specs = result["specifications"]
        self.assertTrue(specs["details"])
        self.assertIn("direction", {item["name"] for item in specs["details"]})
        self.assertTrue(specs["descriptions"])


class TestPublicCardsGate(unittest.TestCase):
    def test_public_cards_preserve_display_dto_and_sanitize(self):
        from apps.web.ai_chat_routes import public_cards
        card = {
            "code": "61934", "title": "آپارتمان", "secret_internal": "نباید منتشر شود",
            "details": [
                {"name": "space", "label": "متراژ", "value": 123, "unit": "متر"},
                {"name": "owner_phone", "label": "تلفن مالک", "value": "0912"},
                {"name": "empty", "label": "خالی", "value": None},
            ],
            "thumbnails": ["https://cdn.obizim.ir/t.webp"],
            "category_id": "apartment", "building_type": "مسکونی",
            "amenity_items": ["پارکینگ"], "descriptions": ["متن کامل فروشنده."],
        }
        (clean,) = public_cards([card])
        self.assertNotIn("secret_internal", clean)
        self.assertEqual([item["name"] for item in clean["details"]], ["space"])
        self.assertEqual(clean["thumbnails"], ["https://cdn.obizim.ir/t.webp"])
        self.assertEqual(clean["category_id"], "apartment")
        self.assertEqual(clean["amenity_items"], ["پارکینگ"])
        self.assertEqual(clean["descriptions"], ["متن کامل فروشنده."])


if __name__ == "__main__":
    unittest.main()

import unittest

from pydantic import ValidationError

from core.dot_staging import FilingStagingSearch, PROPERTIES, StagingSearch, filing_fixture, search


class FilingCatalogTests(unittest.TestCase):
    def test_complete_pagination(self):
        codes = []
        cursor = None
        while True:
            page = search(FilingStagingSearch(limit=7, cursor=cursor))
            codes.extend(item["id"] for item in page["properties"])
            cursor = page["next_cursor"]
            if cursor is None:
                break
        self.assertEqual(codes, sorted(PROPERTIES))
        self.assertEqual(len(set(codes)), 36)

    def test_supported_filters_apply_before_pagination(self):
        page = search(FilingStagingSearch(min_rooms=3, appraisal_status="unknown", limit=1))
        expected = [item for item in PROPERTIES.values()
                    if item["rooms"] >= 3 and item["appraisal_status"] is None]
        self.assertEqual(page["total"], len(expected))
        self.assertEqual(page["properties"], [filing_fixture(item) for item in expected[:1]])
        self.assertEqual(page["properties"][0]["currency"], "IRT")
        with self.assertRaises(ValidationError):
            FilingStagingSearch.model_validate({"viewing_availability": False})

    def test_publication_is_not_availability_and_rental_prices_are_separate(self):
        expired = search(FilingStagingSearch(listing_status="expired"))["properties"]
        self.assertEqual(len(expired), 2)
        self.assertTrue(all(item["availability"] is None for item in expired))
        rentals = search(FilingStagingSearch(trade_type="rent", max_monthly_rent=6_200_000))["properties"]
        self.assertEqual(len(rentals), 2)
        for item in rentals:
            self.assertIsNone(item["total_price"])
            self.assertGreater(item["rent_deposit"], 0)
            self.assertEqual(item["currency_unit"], "toman")
        self.assertNotIn("trade_type", search(StagingSearch())["properties"][0])

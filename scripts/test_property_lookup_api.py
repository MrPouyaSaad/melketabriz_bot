"""Focused mocked API tests. These tests never contact Melketabriz."""
from __future__ import annotations

import os
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from apps.web.main import app


API_KEY = "unit-test-property-key"
HEADERS = {"Authorization": f"Bearer {API_KEY}"}


def published_property(code: str = "61357") -> dict:
    return {
        "code": code,
        "title": "آپارتمان نمونه",
        "city": "تبریز",
        "area": "ولیعصر",
        "space": 120,
        "is_rental": False,
        "images": [
            {"image": "https://cdn.melketabriz.com/property/61357.jpg", "isPrimary": True},
            {"image": "http://insecure.example/image.jpg"},
            {"image": "https://user:password@private.example/image.jpg"},
        ],
        "publication_status": "published",
        "is_published": True,
        "realtor": {"name": "اطلاعات مالک", "phone": "09120000000"},
        "price": 8500000000,
        "deposit": None,
        "rent": None,
        "full_link": "https://www.melketabriz.com/p/61357",
        "raw": {
            "code": code,
            "title": "آپارتمان نمونه",
            "owner": {"name": "اطلاعات مالک", "phone": "09120000000"},
            "ownerPhone": "09120000000",
            "apiToken": "must-not-leak",
            "__source_config": {"api_base_url": "https://internal.example"},
        },
        "__source_config": {"api_base_url": "https://internal.example"},
    }


class PropertyLookupApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.client = TestClient(app, raise_server_exceptions=False)
        self.key_patch = patch.dict(os.environ, {"PROPERTY_LOOKUP_API_KEY": API_KEY})
        self.key_patch.start()
        self.addCleanup(self.key_patch.stop)

    def test_routes_are_registered_on_production_app(self) -> None:
        paths = {route.path for route in app.routes}
        self.assertIn("/api/v1/properties/{code}", paths)
        self.assertIn("/api/v1/properties/batch", paths)

    def test_get_published_property_uses_public_allowlist_and_https_images(self) -> None:
        with patch("bot.api_client.fetch_property_by_code", return_value=published_property()):
            response = self.client.get("/api/v1/properties/61357", headers=HEADERS)

        self.assertEqual(response.status_code, 200)
        data = response.json()["data"]
        self.assertEqual(data["code"], "61357")
        self.assertEqual(data["price"], 8500000000)
        self.assertEqual(data["images"], [{"image": "https://cdn.melketabriz.com/property/61357.jpg"}])
        self.assertNotIn("source_data", data)
        self.assertNotIn("raw", data)
        self.assertNotIn("realtor", data)
        self.assertNotIn("owner", response.text)
        self.assertNotIn("09120000000", response.text)
        self.assertNotIn("must-not-leak", response.text)
        self.assertNotIn("internal.example", response.text)

    def test_persian_digits_are_normalized(self) -> None:
        with patch("bot.api_client.fetch_property_by_code", return_value=published_property()):
            response = self.client.get("/api/v1/properties/۶۱۳۵۷", headers=HEADERS)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["data"]["code"], "61357")

    def test_missing_and_wrong_bearer_keys_are_rejected(self) -> None:
        with patch("bot.api_client.fetch_property_by_code") as lookup:
            self.assertEqual(self.client.get("/api/v1/properties/61357").status_code, 401)
            self.assertEqual(self.client.get(
                "/api/v1/properties/61357", headers={"Authorization": "Bearer wrong"}
            ).status_code, 401)
        lookup.assert_not_called()

    def test_empty_configured_key_disables_api(self) -> None:
        with patch.dict(os.environ, {"PROPERTY_LOOKUP_API_KEY": ""}):
            response = self.client.get("/api/v1/properties/61357", headers=HEADERS)
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["detail"]["code"], "api_not_configured")

    def test_unpublished_property_is_not_returned(self) -> None:
        item = published_property()
        item["is_published"] = False
        with patch("bot.api_client.fetch_property_by_code", return_value=item):
            response = self.client.get("/api/v1/properties/61357", headers=HEADERS)
        self.assertEqual(response.status_code, 404)

    def test_missing_property_is_404(self) -> None:
        with patch("bot.api_client.fetch_property_by_code", return_value=None):
            response = self.client.get("/api/v1/properties/99999", headers=HEADERS)
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json()["error"]["code"], "not_found")

    def test_source_timeout_is_controlled_502(self) -> None:
        with patch("bot.api_client.fetch_property_by_code", side_effect=TimeoutError):
            response = self.client.get("/api/v1/properties/61357", headers=HEADERS)
        self.assertEqual(response.status_code, 502)
        self.assertEqual(response.json()["error"]["code"], "source_unavailable")

    def test_batch_is_ordered_deduplicated_and_bounded(self) -> None:
        def lookup(code: str):
            return published_property(code) if code != "99999" else None

        with patch("bot.api_client.fetch_property_by_code", side_effect=lookup) as fetch:
            response = self.client.post(
                "/api/v1/properties/batch",
                headers=HEADERS,
                json={"codes": ["61357", "99999", "۶۱۳۵۷"]},
            )
            too_many = self.client.post(
                "/api/v1/properties/batch", headers=HEADERS,
                json={"codes": [str(10000 + i) for i in range(6)]},
            )

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual([row["code"] for row in payload["results"]], ["61357", "99999"])
        self.assertEqual([row["status"] for row in payload["results"]], ["found", "not_found"])
        self.assertEqual(fetch.call_count, 2)
        self.assertEqual(too_many.status_code, 422)


if __name__ == "__main__":
    unittest.main()

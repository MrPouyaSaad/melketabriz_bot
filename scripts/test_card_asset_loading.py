"""Card building must make ZERO upstream detail requests.

List rendering uses only the search/verification row already fetched by
``candidate_properties`` (stage-2 detailed rows carry title/media/short
specs). Full Info-by-code details load lazily in the dialog via
``GET .../cards/{code}/details`` — never for card rendering.
"""
import asyncio
import time
import unittest
from unittest.mock import patch

import apps.web.central_conversation as cc

CANDIDATE = {
    "code": "46914", "title": "آپارتمان ولیعصر", "area_name": "ولیعصر",
    "price": 5_000_000_000, "area": 100, "rooms": 2, "floor": 3,
    "images": ["images/46914/a.webp", {"image": "https://cdn.obizim.ir/images/46914/b.webp",
                                       "thumbnail": "thumbnail/46914/b.webp"}],
    "thumbnails": ["thumbnail/46914/a.webp"],
}


def _forbidden(name):
    def _raise(*args, **kwargs):
        raise AssertionError(f"{name} must not run during card rendering")
    return _raise


class CardAssetLoadingTests(unittest.TestCase):
    def build(self, candidate=None):
        with patch.object(cc, "lookup_filing_property", _forbidden("lookup")), \
                patch("bot.share_api.fetch_share_template_result", _forbidden("share")), \
                patch("bot.api_client.fetch_images_by_code", _forbidden("gallery")):
            return asyncio.run(cc._build_card_assets("46914", dict(candidate or CANDIDATE)))

    def test_zero_upstream_calls_and_candidate_media_absolutized(self):
        started = time.monotonic()
        card = self.build()
        self.assertLess(time.monotonic() - started, 1.0)
        self.assertEqual(card["title"], "آپارتمان ولیعصر")
        self.assertEqual(card["images"], [
            "https://cdn.obizim.ir/images/46914/a.webp",
            "https://cdn.obizim.ir/images/46914/b.webp",
        ])
        self.assertEqual(card["thumbnails"][0], "https://cdn.obizim.ir/thumbnail/46914/a.webp")
        self.assertEqual(card["thumbnails"][1], "https://cdn.obizim.ir/thumbnail/46914/b.webp")

    def test_relative_originals_not_dropped_and_thumbnail_derived(self):
        candidate = {"code": "46914", "title": "ملک", "area_name": "ولیعصر",
                     "price": 5_000_000_000, "area": 100,
                     "images": ["images/46914/only.webp"]}
        card = self.build(candidate)
        self.assertEqual(card["images"], ["https://cdn.obizim.ir/images/46914/only.webp"])
        self.assertEqual(card["thumbnails"], ["https://cdn.obizim.ir/thumbnail/46914/only.webp"])

    def test_missing_media_keeps_metadata_and_placeholder_path(self):
        candidate = {"code": "46914", "title": "ملک بدون عکس", "area_name": "ولیعصر",
                     "price": 5_000_000_000, "area": 100}
        card = self.build(candidate)
        self.assertEqual(card["title"], "ملک بدون عکس")
        self.assertNotIn("images", card)

    def test_share_assets_wrapper_keeps_legacy_contract(self):
        calls = {"gallery": 0}

        def fake_gallery(code, allow_api=True, source=None, return_status=False, force_refresh=False):
            calls["gallery"] += 1
            return (["https://cdn.obizim.ir/gallery/x.jpg"], "ok") if return_status else \
                ["https://cdn.obizim.ir/gallery/x.jpg"]

        def share_ok(code, use_cache=True, source=None, cache_result=True):
            return {"status": "available", "template": "توضیحات کامل ملک", "code": code}

        with patch("bot.share_api.fetch_share_template_result", share_ok), \
                patch("bot.api_client.fetch_images_by_code", fake_gallery):
            template, images = cc._load_chat_share_assets("46914")
        self.assertEqual(template, "توضیحات کامل ملک")
        self.assertEqual(images, ["https://cdn.obizim.ir/gallery/x.jpg"])
        self.assertEqual(calls["gallery"], 1)

    def test_build_concurrency_is_bounded_and_tunable(self):
        with patch.dict("os.environ", {"AI_CHAT_BUILD_CONCURRENCY": "5"}):
            self.assertEqual(cc._build_concurrency(), 5)
        with patch.dict("os.environ", {"AI_CHAT_BUILD_CONCURRENCY": "999"}):
            self.assertEqual(cc._build_concurrency(), 24)
        with patch.dict("os.environ", {"AI_CHAT_BUILD_CONCURRENCY": "نامعتبر"}):
            self.assertEqual(cc._build_concurrency(), 16)


if __name__ == "__main__":
    unittest.main()

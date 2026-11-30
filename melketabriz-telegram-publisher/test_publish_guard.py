"""Safety checks that never contact Telegram or property services."""
import json
import os
import tempfile
import unittest
import json as json_module
from pathlib import Path
from unittest.mock import patch

_publisher_temp = tempfile.TemporaryDirectory(prefix="publisher-guard-env-")
os.environ["PUBLISHER_CACHE_DIR"] = str(Path(_publisher_temp.name) / "cache")
os.environ["PUBLISHER_STATE_FILE"] = str(Path(_publisher_temp.name) / "state.json")
import publisher


class PublishGuardTests(unittest.TestCase):
    def test_published_code_is_rejected_before_network_calls(self):
        with tempfile.TemporaryDirectory(prefix="publisher-guard-") as temp:
            old_state_file = publisher.STATE_FILE
            publisher.STATE_FILE = Path(temp) / "state.json"
            publisher.STATE_FILE.write_text(json.dumps({
                "published": ["61357"], "in_progress": [],
                "daily_count": 1, "daily_date": publisher.time.strftime("%Y-%m-%d"),
            }))
            try:
                with patch.object(publisher, "fetch_payload") as fetch_payload:
                    with self.assertRaisesRegex(RuntimeError, "already published"):
                        publisher.publish("61357")
                    fetch_payload.assert_not_called()
            finally:
                publisher.STATE_FILE = old_state_file

    def test_dry_run_uses_provider_payload(self):
        with tempfile.TemporaryDirectory(prefix="publisher-guard-") as temp:
            old_state_file = publisher.STATE_FILE
            publisher.STATE_FILE = Path(temp) / "state.json"
            publisher.STATE_FILE.write_text(json.dumps({
                "published": [], "in_progress": [],
                "daily_count": 0, "daily_date": publisher.time.strftime("%Y-%m-%d"),
            }))
            old_dry = publisher.DRY_RUN
            old_enabled = publisher.PUBLISH_ENABLED
            publisher.DRY_RUN = True
            publisher.PUBLISH_ENABLED = True
            try:
                fake = {
                    "code": "55230",
                    "property": {"code": "55230", "title": "t", "area": "a", "full_link": "https://x/p/55230"},
                    "share_template": "🔸 متراژ: 100 مترمربع",
                    "images": ["https://advisor24.ir/property-media/55230/01.webp"],
                }
                with patch.object(publisher, "fetch_payload", return_value=fake) as fp:
                    with patch.object(publisher, "download_images", return_value=[]) as dl:
                        res = publisher.publish("55230")
                        fp.assert_called_once_with("55230")
                        self.assertTrue(res.get("dry_run"))
            finally:
                publisher.DRY_RUN = old_dry
                publisher.PUBLISH_ENABLED = old_enabled
                publisher.STATE_FILE = old_state_file

    def test_explicit_preview_returns_caption_and_price_status_without_telegram(self):
        fake = {
            "code": "58501",
            "property": {"code": "58501", "title": "فروش آپارتمان", "area": "ولیعصر جنوبی",
                         "trade_type": "فروش", "ptype": "آپارتمان", "price": 24500000000,
                         "price_per_meter": 173758865},
            "share_template": "",
            "images": ["https://advisor24.ir/property-media/58501/01.webp"] * 3,
        }
        with patch.object(publisher, "fetch_payload", return_value=fake), \
             patch.object(publisher, "_telegram") as telegram:
            result = publisher.preview("58501")
        self.assertTrue(result["dry_run"])
        self.assertEqual(result["image_count"], 3)
        self.assertIn("💰 قیمت: ۲۴٬۵۰۰٬۰۰۰٬۰۰۰ تومان", result["caption"])
        self.assertEqual(result["price_status"], {
            "type": "sale", "price": True, "price_per_meter": True,
        })
        telegram.assert_not_called()

    def test_explicit_publish_endpoint_dry_run_overrides_disabled_publishing(self):
        with tempfile.TemporaryDirectory(prefix="publisher-explicit-dry-run-") as temp:
            old_state_file = publisher.STATE_FILE
            old_dry = publisher.DRY_RUN
            old_enabled = publisher.PUBLISH_ENABLED
            publisher.STATE_FILE = Path(temp) / "state.json"
            publisher.STATE_FILE.write_text(json.dumps({
                "published": [], "in_progress": [], "daily_count": 0,
                "daily_date": publisher.time.strftime("%Y-%m-%d"),
            }))
            publisher.DRY_RUN = False
            publisher.PUBLISH_ENABLED = False
            fake = {
                "code": "58501",
                "property": {"code": "58501", "title": "فروش آپارتمان", "area": "ولیعصر جنوبی",
                             "trade_type": "فروش", "ptype": "آپارتمان", "price": 24500000000,
                             "price_per_meter": 173758865},
                "share_template": "",
                "images": ["https://advisor24.ir/property-media/58501/01.webp"],
            }
            try:
                with patch.object(publisher, "fetch_payload", return_value=fake), \
                     patch.object(publisher, "download_images", return_value=[]), \
                     patch.object(publisher, "_telegram") as telegram:
                    result = publisher.publish("58501", dry_run=True)
                self.assertTrue(result["dry_run"])
                self.assertIn("💰 قیمت: ۲۴٬۵۰۰٬۰۰۰٬۰۰۰ تومان", result["caption"])
                telegram.assert_not_called()
            finally:
                publisher.DRY_RUN = old_dry
                publisher.PUBLISH_ENABLED = old_enabled
                publisher.STATE_FILE = old_state_file

    def test_multiphoto_album_keeps_caption_on_first_photo_without_parse_mode(self):
        with tempfile.TemporaryDirectory(prefix="publisher-album-") as temp:
            old_state_file = publisher.STATE_FILE
            old_dry = publisher.DRY_RUN
            old_enabled = publisher.PUBLISH_ENABLED
            publisher.STATE_FILE = Path(temp) / "state.json"
            publisher.STATE_FILE.write_text(json.dumps({
                "published": [], "in_progress": [], "daily_count": 0,
                "daily_date": publisher.time.strftime("%Y-%m-%d"),
            }))
            publisher.DRY_RUN = False
            publisher.PUBLISH_ENABLED = True
            prop = {"code": "58501", "title": "فروش آپارتمان", "area": "ولیعصر جنوبی",
                    "trade_type": "فروش", "ptype": "آپارتمان", "price": 24500000000,
                    "price_per_meter": 173758865}
            images = [(Path(temp) / f"{i}.jpg", b"image" + bytes([i]), "JPEG") for i in range(3)]
            try:
                with patch.object(publisher, "fetch_payload", return_value={
                        "property": prop, "share_template": "", "images": ["url1", "url2", "url3"]}), \
                     patch.object(publisher, "download_images", return_value=images), \
                     patch.object(publisher, "_telegram", return_value={"result": [
                         {"message_id": 11}, {"message_id": 12}, {"message_id": 13},
                     ]}) as telegram:
                    result = publisher.publish("58501")
                self.assertEqual(result["image_count"], 3)
                telegram.assert_called_once()
                method, payload = telegram.call_args.args[:2]
                self.assertEqual(method, "sendMediaGroup")
                media = json_module.loads(payload["media"])
                self.assertIn("💰 قیمت: ۲۴٬۵۰۰٬۰۰۰٬۰۰۰ تومان", media[0]["caption"])
                self.assertNotIn("parse_mode", media[0])
                self.assertTrue(all("caption" not in item for item in media[1:]))
            finally:
                publisher.DRY_RUN = old_dry
                publisher.PUBLISH_ENABLED = old_enabled
                publisher.STATE_FILE = old_state_file


if __name__ == "__main__":
    unittest.main()

"""Safety checks that never contact Telegram or property services."""
import json
import os
import tempfile
import unittest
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


if __name__ == "__main__":
    unittest.main()

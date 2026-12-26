"""Isolated verification of share_cache.json path resolution and one-time warning."""
from __future__ import annotations

import importlib
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


class ShareCachePathTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)

    def tearDown(self):
        import bot.share_api as share_api
        share_api._cache_disabled = False
        share_api._cache = {}
        importlib.reload(share_api)
        self.temp.cleanup()

    def _fresh_module(self):
        import bot.share_api as share_api
        return importlib.reload(share_api)

    def test_explicit_env_variable_is_respected(self):
        target = self.root / "explicit" / "share_cache.json"
        with patch.dict("os.environ", {"BOT_SHARE_CACHE_FILE": str(target)}):
            share_api = self._fresh_module()
            self.assertEqual(share_api._cache_path(), target)
            share_api._cache = {"k": "v"}
            share_api._save_cache()
        self.assertTrue(target.is_file())
        self.assertEqual(share_api._cache, {"k": "v"})

    def test_runtime_data_root_fallback_writes_successfully(self):
        runtime = self.root / "runtime_data"
        env = {
            "BOT_SHARE_CACHE_FILE": "",
            "BOT_DATA_DIR": "",
            "RUNTIME_DATA_ROOT": str(runtime),
            "RECEIPT_STORAGE_ROOT": "",
        }
        with patch.dict("os.environ", env):
            share_api = self._fresh_module()
            self.assertEqual(share_api._cache_path(), runtime / "share_cache.json")
            share_api._cache = {"v3:default:1:A1": "shared text"}
            share_api._save_cache()
            self.assertTrue((runtime / "share_cache.json").is_file())
            self.assertFalse(share_api._cache_disabled)

    def test_unwritable_path_warns_once_and_disables_cache(self):
        # A path whose parent is a regular file cannot be created as a directory.
        blocker = self.root / "not_a_dir"
        blocker.write_text("x", encoding="utf-8")
        env = {
            "BOT_SHARE_CACHE_FILE": str(blocker / "share_cache.json"),
            "BOT_DATA_DIR": "",
            "RUNTIME_DATA_ROOT": "",
            "RECEIPT_STORAGE_ROOT": "",
        }
        with patch.dict("os.environ", env):
            share_api = self._fresh_module()
            warnings = []
            with patch.object(share_api, "record_log", side_effect=lambda **kw: warnings.append(kw)):
                share_api._cache = {"a": "b"}
                for _ in range(5):
                    share_api._save_cache()
            self.assertTrue(share_api._cache_disabled)
            self.assertEqual(len(warnings), 1)
            self.assertEqual(warnings[0]["level"], "WARNING")
            self.assertIn("cache disabled", warnings[0]["message"])

    def test_load_reads_first_existing_candidate(self):
        runtime = self.root / "runtime_data"
        runtime.mkdir()
        (runtime / "share_cache.json").write_text('{"v3:default:1:B2": "hello"}', encoding="utf-8")
        env = {
            "BOT_SHARE_CACHE_FILE": "",
            "BOT_DATA_DIR": "",
            "RUNTIME_DATA_ROOT": str(runtime),
            "RECEIPT_STORAGE_ROOT": "",
        }
        with patch.dict("os.environ", env):
            share_api = self._fresh_module()
            self.assertEqual(share_api._cache.get("v3:default:1:B2"), "hello")


if __name__ == "__main__":
    unittest.main()

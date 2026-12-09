"""Regression tests for the chat's no-upstream-request area cache mode."""
import unittest
from unittest.mock import patch

from core import area_source


class CachedAreaDirectoryTests(unittest.TestCase):
    def test_cached_only_uses_persisted_snapshot_without_upstream_request(self):
        snapshot_areas = [{"id": "area-1", "name": "ولیعصر"}]
        source = {
            "source_id": "source-1",
            "source_version": "v1",
            "api_base_url": "https://areas.invalid",
        }

        with patch.object(area_source, "LOCAL_MINIAPP_MOCKS", False), \
             patch.object(area_source, "_CACHE", {}), \
             patch.object(area_source, "source_config_path", return_value="source.json"), \
             patch.object(area_source, "read_source_config", return_value=source), \
             patch.object(
                 area_source,
                 "_read_snapshot",
                 return_value=(snapshot_areas, "2020-01-01T00:00:00+00:00"),
             ), \
             patch.object(area_source, "_page_rows", side_effect=AssertionError("upstream called")):
            result = area_source.load_source_regions("tenant_001", cached_only=True)

        self.assertEqual(result["areas"], snapshot_areas)
        self.assertTrue(result["cached"])
        self.assertTrue(result["stale"])


if __name__ == "__main__":
    unittest.main()

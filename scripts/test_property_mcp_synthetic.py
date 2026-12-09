import asyncio
import json
import os
from pathlib import Path
import runpy
import sys
from types import ModuleType
import unittest
from unittest.mock import patch


class PropertySyntheticMCPTests(unittest.TestCase):
    def load_server(self, environment, flag):
        impl = Path(__file__).resolve().parents[1] / "property_mcp_impl"
        with patch.dict(os.environ, {"BOT_ENVIRONMENT": environment,
                                    "ADVISOR24_PROPERTY_SYNTHETIC_SEARCH": flag}), \
                patch.object(sys, "path", [str(impl), *sys.path]), \
                patch.dict(sys.modules, {"property_images": ModuleType("property_images")}):
            return runpy.run_path(str(impl / "main.py"))["mcp"]

    def test_registration_is_additive_and_staging_only(self):
        def names(environment, flag):
            return {tool.name for tool in asyncio.run(self.load_server(environment, flag).list_tools())}

        baseline = names("staging", "0")
        self.assertEqual(names("production", "1"), baseline)
        self.assertIn("get_property", baseline)
        self.assertEqual(names("staging", "1") - baseline, {"search_properties"})
        self.assertEqual(baseline - names("staging", "1"), set())

    def test_search_uses_no_http_and_paginates(self):
        server = self.load_server("staging", "1")
        with patch.dict(os.environ, {"BOT_ENVIRONMENT": "staging",
                                     "ADVISOR24_PROPERTY_SYNTHETIC_SEARCH": "1"}), \
                patch("urllib.request.urlopen", side_effect=AssertionError("No network expected")):
            async def pages():
                items, cursor = [], None
                while True:
                    response = await server.call_tool("search_properties", {"query": {"limit": 7, "cursor": cursor}})
                    result = response[1] if isinstance(response, tuple) else json.loads(response[0].text)
                    self.assertTrue(result["synthetic"])
                    items.extend(item["id"] for item in result["items"])
                    cursor = result["next_cursor"]
                    if not cursor:
                        return items
            ids = asyncio.run(pages())
        self.assertEqual(ids, [f"STG-P{i:03}" for i in range(1, 37)])

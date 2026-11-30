"""Safety regression for the Advisor24 MCP dry-run bridge."""
import importlib.util
import json
import os
import sys
import types
import unittest
from pathlib import Path
from subprocess import CompletedProcess
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
MCP_DIR = ROOT / "property_mcp_impl"
sys.path.insert(0, str(MCP_DIR))

# property_images reads this setting at import time; it is a dummy test value
# and no property API call is made by these tests.
os.environ["PROPERTY_LOOKUP_API_KEY"] = "test-placeholder-not-a-credential"

if "mcp.server.fastmcp" not in sys.modules:
    mcp_package = types.ModuleType("mcp")
    mcp_server = types.ModuleType("mcp.server")
    fastmcp_module = types.ModuleType("mcp.server.fastmcp")

    class _FastMCP:
        def __init__(self, name):
            self.name = name
            self.settings = types.SimpleNamespace()

        def tool(self):
            return lambda function: function

    fastmcp_module.FastMCP = _FastMCP
    sys.modules.update({
        "mcp": mcp_package,
        "mcp.server": mcp_server,
        "mcp.server.fastmcp": fastmcp_module,
    })

spec = importlib.util.spec_from_file_location("advisor24_mcp_price_preview", MCP_DIR / "main.py")
advisor24_mcp = importlib.util.module_from_spec(spec)
spec.loader.exec_module(advisor24_mcp)


class MCPPreviewTests(unittest.TestCase):
    def test_bridge_calls_read_only_preview_endpoint(self):
        preview = {
            "dry_run": True, "code": "58501", "image_count": 3,
            "caption": "🏡 فروش آپارتمان\n💰 قیمت: ۲۴٬۵۰۰٬۰۰۰٬۰۰۰ تومان",
            "price_status": {"type": "sale", "price": True, "price_per_meter": True},
        }
        with patch.object(advisor24_mcp.subprocess, "run", return_value=CompletedProcess(
                args=[], returncode=0, stdout=json.dumps(preview, ensure_ascii=False), stderr="")) as run:
            result = advisor24_mcp._publisher_preview("58501")
        self.assertEqual(result, preview)
        remote_command = run.call_args.args[0][-1]
        self.assertIn("/preview/58501", remote_command)
        self.assertNotIn("/publish", remote_command)

    def test_dry_run_returns_caption_preview_and_never_calls_publish(self):
        preview = {
            "dry_run": True, "code": "42952", "image_count": 7,
            "caption": "🏡 فروش آپارتمان\n💰 قیمت: ۲۲٬۰۰۰٬۰۰۰٬۰۰۰ تومان",
            "price_status": {"type": "sale", "price": True, "price_per_meter": True},
        }
        with patch.object(advisor24_mcp, "_load_links", return_value={}), \
             patch.object(advisor24_mcp, "_publisher_preview", return_value=preview), \
             patch.object(advisor24_mcp.subprocess, "run") as run:
            result = advisor24_mcp.publish_property_to_telegram("42952", dry_run=True)
        self.assertEqual(result["caption"], preview["caption"])
        self.assertEqual(result["price_status"], preview["price_status"])
        self.assertEqual(result["image_count"], 7)
        self.assertTrue(result["dry_run"])
        self.assertEqual(result["status"], "not_published")
        run.assert_not_called()


if __name__ == "__main__":
    unittest.main()

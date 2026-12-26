"""Tests for 3-digit grouping of budget inputs in the campaign builder."""
from __future__ import annotations

import json
import unittest
from pathlib import Path
from unittest.mock import patch

from ai_chat.core import ai_chat_crm_campaigns as mod


class BudgetBackendTests(unittest.TestCase):
    def test_validate_filters_accepts_grouped_persian_budget(self):
        with patch.object(mod, "_area_directory", return_value=({}, {"error": None, "stale": False})):
            filters, labels = mod.validate_filters(None, {
                "price_min": "۵٬۰۰۰٬۰۰۰٬۰۰۰",
                "price_max": "۱۲٬۵۰۰٬۰۰۰٬۰۰۰",
            })
        self.assertEqual(filters["price_min"], 5_000_000_000)
        self.assertEqual(filters["price_max"], 12_500_000_000)
        self.assertTrue(any("بودجه" in label and "۵٬۰۰۰٬۰۰۰٬۰۰۰" in label for label in labels), labels)

    def test_validate_filters_accepts_grouped_latin_budget(self):
        with patch.object(mod, "_area_directory", return_value=({}, {"error": None, "stale": False})):
            filters, _ = mod.validate_filters(None, {"price_min": "3,000,000,000", "price_max": "8,500,000,000"})
        self.assertEqual(filters["price_min"], 3_000_000_000)
        self.assertEqual(filters["price_max"], 8_500_000_000)


class BudgetFrontendTests(unittest.TestCase):
    def test_budget_inputs_group_digits_by_three(self):
        try:
            from playwright.sync_api import sync_playwright
        except Exception:
            self.skipTest("playwright is not installed")

        root = Path(__file__).resolve().parents[1]
        js_path = root / "ai_chat" / "panels" / "campaigns" / "campaigns.js"
        css_path = root / "ai_chat" / "panels" / "campaigns" / "campaigns.css"
        options = {
            "ok": True, "categories": [], "areas": [], "region_groups": [], "region_categories": [],
            "submenus": [], "trades": [], "property_types": [], "deed_types": [], "construct_types": [], "features": [],
        }
        existing = {
            "id": 7, "title": "کمپین قدیمی", "category": "golden", "status": "active", "is_active": True,
            "filter_labels": [],
            "filters": {"mode": "filters", "price_min": 3000000000, "price_max": 8500000000, "area_ids": []},
        }

        def make_page(browser, items):
            page = browser.new_page()
            html = f"""<!doctype html><html dir="rtl"><head><meta charset="utf-8">
<style>{css_path.read_text(encoding="utf-8")}</style></head>
<body><div id="app"></div><script>{js_path.read_text(encoding="utf-8")}</script>
<script>
window.__options = {json.dumps(options, ensure_ascii=False)};
window.__items = {json.dumps(items, ensure_ascii=False)};
window.__requests = [];
window.__req = function(url, opts) {{
  opts = opts || {{}};
  window.__requests.push({{url: url, method: opts.method || 'GET', body: opts.body || null}});
  var d = {{ok: true}};
  if (url.indexOf('/options') !== -1) d = window.__options;
  else if (url.indexOf('/preview') !== -1) d = {{ok: true, count: 1, exact: true, filter_labels: []}};
  else if (url === '') d = {{ok: true, id: 99}};
  else d = {{ok: true, items: window.__items, summary: {{}}, creators: []}};
  return Promise.resolve({{r: {{ok: true, status: 200}}, d: d}});
}};
window.AIChatCampaigns.mount(document.getElementById('app'), {{
  apiPrefix: '/api/test', request: window.__req, toast: function(msg) {{ window.__toast = msg; }}
}});
</script></body></html>"""
            page.set_content(html)
            page.wait_for_selector('[data-act="new"]')
            return page

        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            errors = []
            page = make_page(browser, [])
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.click('[data-act="new"]')
            page.fill('input[data-f="title"]', 'کمپین تست بودجه')
            page.click('[data-step="4"]')

            price_min = page.locator('input[data-f="price_min"]')
            price_max = page.locator('input[data-f="price_max"]')
            space_min = page.locator('input[data-f="space_min"]')
            assert price_min.get_attribute("data-budget") == "1"
            assert price_max.get_attribute("data-budget") == "1"
            assert price_min.get_attribute("dir") == "ltr"
            assert space_min.get_attribute("data-budget") is None

            # Latin digits typed one by one are grouped by 3 and shown as Persian digits.
            price_min.click()
            page.keyboard.type("5000000000", delay=10)
            assert price_min.input_value() == "۵٬۰۰۰٬۰۰۰٬۰۰۰", price_min.input_value()

            price_max.click()
            page.keyboard.type("1250000", delay=10)
            assert price_max.input_value() == "۱٬۲۵۰٬۰۰۰", price_max.input_value()

            # Persian/Arabic digits and already-grouped input are normalized too.
            price_max.fill("")
            price_max.click()
            page.keyboard.type("۱۲۳٬۴۵۶٬۷", delay=10)
            assert price_max.input_value() == "۱٬۲۳۴٬۵۶۷", price_max.input_value()

            # Editing in the middle keeps the caret after the same digit, not at the end.
            price_min.fill("")
            price_min.click()
            page.keyboard.type("1234567", delay=10)
            assert price_min.input_value() == "۱٬۲۳۴٬۵۶۷", price_min.input_value()
            page.evaluate("document.querySelector('input[data-f=\"price_min\"]').setSelectionRange(4, 4)")
            page.keyboard.type("9")
            assert price_min.input_value() == "۱۲٬۳۹۴٬۵۶۷", price_min.input_value()

            # Preview submits the grouped value and the backend parses it fine.
            page.click('[data-step="6"]')
            page.wait_for_selector("#cmpCountBox .cmp-count-val:not(.muted)")
            preview = [r for r in page.evaluate("window.__requests") if "/preview" in r["url"]][-1]
            payload = json.loads(preview["body"])
            assert payload["filters"]["price_min"] == "۱۲٬۳۹۴٬۵۶۷", payload
            assert payload["filters"]["price_max"] == "۱٬۲۳۴٬۵۶۷", payload
            assert errors == [], errors
            page.close()

            # Editing an existing campaign pre-fills grouped budget values.
            page2 = make_page(browser, [existing])
            page2.click('[data-act="edit"]')
            page2.click('[data-step="4"]')
            assert page2.locator('input[data-f="price_min"]').input_value() == "۳٬۰۰۰٬۰۰۰٬۰۰۰"
            assert page2.locator('input[data-f="price_max"]').input_value() == "۸٬۵۰۰٬۰۰۰٬۰۰۰"
            page2.close()
            browser.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)

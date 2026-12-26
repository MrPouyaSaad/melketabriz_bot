"""Tests for AI Chat region categories inside the campaign builder's Regions step."""
from __future__ import annotations

import json
import unittest
from pathlib import Path
from unittest.mock import patch

from ai_chat.core import ai_chat_crm_campaigns as mod
from ai_chat.core.ai_chat_flow import REGION_CATEGORIES


class RegionCategoryBackendTests(unittest.TestCase):
    def test_filter_options_exposes_ai_chat_categories_with_aliases(self):
        # Deterministic in-memory directory: only needs the names, not network.
        directory_ids = {}
        seq = 1
        from ai_chat.core.ai_chat_flow import canonical_region_names
        for names in REGION_CATEGORIES.values():
            for label in names:
                for canonical in canonical_region_names([label]):
                    if canonical not in directory_ids:
                        directory_ids[canonical] = f"src-{seq}"
                        seq += 1
        area_map = {aid: name for name, aid in directory_ids.items()}

        with patch.object(mod, "_area_directory", return_value=(area_map, {"error": None, "stale": False})):
            options = mod.filter_options(None)

        cats = options["region_categories"]
        self.assertEqual([c["name"] for c in cats], list(REGION_CATEGORIES.keys()))

        # «منجم قره‌آقاج» is one display label in AI Chat that maps to two source areas.
        economic = next(c for c in cats if c["name"] == "مناطق اقتصادی")
        majma = next(i for i in economic["items"] if i["label"] == "منجم قره‌آقاج")
        self.assertEqual(len(majma["area_ids"]), 2)
        self.assertEqual(set(majma["area_ids"]), {directory_ids["منجم"], directory_ids["قره آقاج"]})
        # Category total counts every resolved source ID once (18 IDs for 15 labels).
        self.assertEqual(len(economic["area_ids"]), 18)

    def test_unresolved_label_keeps_empty_area_ids(self):
        area_map = {"a1": "ولیعصر"}
        with patch.object(mod, "_area_directory", return_value=(area_map, {"error": None, "stale": False})):
            options = mod.filter_options(None)
        premium = options["region_categories"][0]
        valiasr = next(i for i in premium["items"] if i["label"] == "ولیعصر")
        others = [i for i in premium["items"] if i["label"] != "ولیعصر"]
        self.assertEqual(valiasr["area_ids"], ["a1"])
        self.assertTrue(all(i["area_ids"] == [] for i in others))
        self.assertEqual(premium["area_ids"], ["a1"])

    def test_validate_filters_area_all_selected_clears_specific_ids(self):
        area_map = {"a1": "ولیعصر", "a2": "رشدیه"}
        with patch.object(mod, "_area_directory", return_value=(area_map, {"error": None, "stale": False})):
            filters, labels = mod.validate_filters(None, {
                "area_ids": ["a1"], "area_group_ids": [3], "area_all_selected": True,
            })
        self.assertTrue(filters["area_all_selected"])
        self.assertEqual(filters["area_ids"], [])
        self.assertEqual(filters["area_group_ids"], [])
        self.assertTrue(any("سراسر تبریز" in label for label in labels))


class RegionCategoryFrontendTests(unittest.TestCase):
    def test_campaign_builder_categories_and_all_areas_tabs(self):
        try:
            from playwright.sync_api import sync_playwright
        except Exception:
            self.skipTest("playwright is not installed")

        root = Path(__file__).resolve().parents[1]
        js_path = root / "ai_chat" / "panels" / "campaigns" / "campaigns.js"
        css_path = root / "ai_chat" / "panels" / "campaigns" / "campaigns.css"
        with patch.object(mod, "_area_directory", side_effect=lambda engine=None: (
            {"a-valiasr": "ولیعصر", "a-roshdieh": "رشدیه", "a-minjan": "منجم", "a-gharaaghaj": "قره آقاج", "a-other": "مرزداران"},
            {"error": None, "stale": False},
        )):
            options = mod.filter_options(None)
        options["submenus"] = []
        options["region_groups"] = [{"id": 1, "name": "گروه نمونه", "region_ids": ["a-valiasr"], "region_count": 1}]

        html = f"""<!doctype html><html dir="rtl"><head><meta charset="utf-8">
<style>{css_path.read_text(encoding="utf-8")}</style></head>
<body><div id="app"></div><script>{js_path.read_text(encoding="utf-8")}</script>
<script>
window.__options = {json.dumps(options, ensure_ascii=False)};
window.__requests = [];
window.__req = function(url, opts) {{
  opts = opts || {{}};
  window.__requests.push({{url: url, method: opts.method || 'GET', body: opts.body || null}});
  var d = {{ok: true}};
  if (url.indexOf('/options') !== -1) d = window.__options;
  else if (url.indexOf('/preview') !== -1) d = {{ok: true, count: 3, exact: true, filter_labels: []}};
  else if (url === '') d = {{ok: true, id: 99}};
  else if (url.indexOf('?') === 0 || url.indexOf('/api/test') === 0) d = {{ok: true, items: [], summary: {{}}}};
  return Promise.resolve({{r: {{ok: true, status: 200}}, d: d}});
}};
window.AIChatCampaigns.mount(document.getElementById('app'), {{
  apiPrefix: '/api/test', request: window.__req, toast: function(msg) {{ window.__toast = msg; }}
}});
</script></body></html>"""

        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page()
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.set_content(html)
            page.wait_for_selector('[data-act="new"]')
            page.click('[data-act="new"]')
            page.fill('input[data-f="title"]', 'کمپین تست مناطق')
            page.click('[data-step="3"]')

            # Both tabs exist; AI Chat's 5 categories are rendered by default.
            assert page.locator('[data-area-tab="categories"]').is_visible()
            assert page.locator('[data-area-tab="all"]').is_visible()
            assert page.locator('.cmp-region-cat-card').count() == len(REGION_CATEGORIES)

            # Toggle whole category «مناطق ممتاز» (ولیعصر + رشدیه -> 2 IDs in fixture).
            page.click('[data-cat-toggle="مناطق ممتاز"]')
            selected_text = page.locator("#cmpAreaSelected").inner_text()
            assert "۲ منطقه انتخاب شده" in selected_text, selected_text

            # Open «مناطق اقتصادی» and check alias label -> resolves 2 source IDs.
            page.click('[data-cat-open="مناطق اقتصادی"]')
            label = page.locator('label[data-area-name="منجم قره‌آقاج"] input')
            label.check()
            assert page.locator('label[data-area-name="منجم قره‌آقاج"] input').is_checked()
            selected_text = page.locator("#cmpAreaSelected").inner_text()
            assert "۴ منطقه انتخاب شده" in selected_text, selected_text

            # Switch to «کل مناطق»: flat checkboxes reflect the same selection.
            page.click('[data-area-tab="all"]')
            assert page.locator('input[data-area][value="a-valiasr"]').is_checked()
            assert page.locator('input[data-area][value="a-minjan"]').is_checked()
            assert page.locator('input[data-area][value="a-gharaaghaj"]').is_checked()
            assert page.locator('input[data-area][value="a-roshdieh"]').is_checked()
            assert not page.locator('input[data-area][value="a-other"]').is_checked()

            # Select all source areas button selects all 5 IDs explicitly.
            page.click('[data-act="select-all-areas"]')
            assert page.locator('input[data-area]:checked').count() == 5

            # Whole-city option clears explicit IDs and sends area_all_selected.
            page.check('input[data-f="area_all_selected"]')
            assert page.locator('input[data-area]:checked').count() == 0
            page.click('[data-step="6"]')
            page.wait_for_selector("#cmpCountBox .cmp-count-val:not(.muted)")
            preview = [r for r in page.evaluate("window.__requests") if "/preview" in r["url"]][-1]
            payload = json.loads(preview["body"])
            assert payload["filters"]["area_all_selected"] is True
            assert payload["filters"]["area_ids"] == []
            assert errors == [], errors
            browser.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)

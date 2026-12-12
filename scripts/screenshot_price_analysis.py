"""Take a real browser screenshot of the local price-analysis preview."""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ACCESS = json.loads((ROOT / ".ui-work" / "price-analysis-access.json").read_text(encoding="utf-8"))
OUT = ROOT / ".ui-work" / "price-analysis.png"

from playwright.sync_api import sync_playwright  # noqa: E402

with sync_playwright() as playwright:
    browser = playwright.chromium.launch()
    page = browser.new_page(viewport={"width": 1440, "height": 1200})
    console_errors: list[str] = []
    page.on("console", lambda message: console_errors.append(message.text) if message.type == "error" else None)
    page.on("pageerror", lambda error: console_errors.append(str(error)))
    page.goto(f"{ACCESS['url'].split('/panel')[0]}/login", wait_until="domcontentloaded")
    page.fill('input[name="username"]', ACCESS["username"])
    page.fill('input[name="password"]', ACCESS["password"])
    page.click('button:has-text("ورود امن")')
    page.wait_for_load_state("networkidle")
    page.goto(ACCESS["url"], wait_until="domcontentloaded")
    page.wait_for_selector("#pa-results:not([hidden])", timeout=60000)
    page.wait_for_timeout(1200)
    # The local checkout lacks the shared layout/icon tokens, so every panel page
    # shows an overlapping sidebar. Hide only the chrome for this content shot.
    page.add_style_tag(content=".sidebar,.bottom-nav{display:none!important}.main-content{margin-right:0!important}")
    bars = page.locator(".pa-bar").count()
    status = page.locator("#pa-status").inner_text()
    metric = page.locator(".pa-metric strong").first.inner_text()
    page.locator("#price-analysis").screenshot(path=str(OUT))
    mobile = browser.new_page(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
    mobile.goto(f"{ACCESS['url'].split('/panel')[0]}/login")
    mobile.fill('input[name="username"]', ACCESS["username"])
    mobile.fill('input[name="password"]', ACCESS["password"])
    mobile.click('button:has-text("ورود امن")')
    mobile.wait_for_load_state("networkidle")
    mobile.goto(ACCESS["url"], wait_until="domcontentloaded")
    mobile.wait_for_selector("#pa-results:not([hidden])", timeout=60000)
    mobile.wait_for_timeout(900)
    mobile.add_style_tag(content=".sidebar,.bottom-nav{display:none!important}.main-content{margin-right:0!important}")
    mobile.locator("#pa-metrics").screenshot(path=str(ROOT / ".ui-work" / "price-analysis-mobile.png"))
    print(f"bars={bars}")
    print(f"status={status}")
    print(f"first_metric={metric}")
    print(f"console_errors={console_errors}")
    browser.close()

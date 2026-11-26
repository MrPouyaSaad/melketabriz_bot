"""No-network browser smoke test for Bale Mini App SDK context handling."""
from __future__ import annotations

import json
from pathlib import Path
from urllib.parse import urlsplit

from jinja2 import Environment, FileSystemLoader, select_autoescape
from playwright.sync_api import sync_playwright, expect


ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "apps" / "web"
SDK_WITHOUT_HOST = """
window.Bale = {WebApp: {
  initData: '',
  isMiniAppSupported: false,
  ready() { throw new Error('BaleWebApp is not defined'); },
  expand() { throw new Error('BaleWebApp is not defined'); }
}};
"""


def main() -> None:
    template = Environment(
        loader=FileSystemLoader(WEB / "templates"),
        autoescape=select_autoescape(),
    ).get_template("miniapp.html")
    html = template.render(feature="links", launch="local-test-launch", local_browser_mode=False)
    errors: list[str] = []
    session_payloads: list[dict] = []

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        context = browser.new_context(viewport={"width": 390, "height": 844}, service_workers="block")
        page = context.new_page()
        page.on("pageerror", lambda error: errors.append(str(error)))

        def route(request_route):
            request = request_route.request
            parsed = urlsplit(request.url)
            if parsed.hostname == "tapi.bale.ai":
                request_route.fulfill(status=200, content_type="text/javascript", body=SDK_WITHOUT_HOST)
                return
            if parsed.hostname != "miniapp.test":
                raise AssertionError(f"unexpected external request: {request.url}")
            if parsed.path == "/miniapp/links":
                request_route.fulfill(status=200, content_type="text/html", body=html)
            elif parsed.path.startswith("/static/"):
                asset = WEB / parsed.path.lstrip("/")
                request_route.fulfill(status=200, content_type="text/javascript", body=asset.read_bytes())
            elif parsed.path == "/api/miniapp/session":
                payload = request.post_data_json
                session_payloads.append(payload)
                request_route.fulfill(status=200, content_type="application/json", body=json.dumps({"ok": True}))
            elif parsed.path == "/api/miniapp/links/bootstrap":
                request_route.fulfill(status=200, content_type="application/json", body=json.dumps({
                    "feature": "links", "links": [], "options": {}, "platform_admin": False,
                }))
            else:
                raise AssertionError(f"unexpected request: {request.url}")

        page.route("**/*", route)
        page.goto("http://miniapp.test/miniapp/links?launch=local-test-launch")
        expect(page.locator("[data-bale-runtime-diagnostic]")).to_have_count(1)
        expect(page.locator("[data-bale-runtime-diagnostic]")).to_contain_text("محیط WebView رسمی بله شناسایی نشد")
        assert session_payloads and session_payloads[0]["init_data"] == ""
        assert "launch=" not in page.url
        assert not errors, errors
        context.close()
        browser.close()

    print("MINIAPP_UI_SMOKE: PASS (outside-Bale SDK guard, no ReferenceError, empty initData preserved, diagnostic shown)")


if __name__ == "__main__":
    main()

"""Focused mocked Bale WebView lifecycle checks; no network or real bot runtime."""
from __future__ import annotations

import json
from pathlib import Path
from urllib.parse import urlsplit

from jinja2 import Environment, FileSystemLoader, select_autoescape
from playwright.sync_api import sync_playwright, expect


ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "apps" / "web"


def rendered_html(launch: str) -> str:
    return Environment(loader=FileSystemLoader(WEB / "templates"), autoescape=select_autoescape()).get_template("miniapp.html").render(
        feature="links", launch=launch, local_browser_mode=True
    )


def run_case(bootstrap_status: int) -> None:
    errors = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        context = browser.new_context(viewport={"width": 390, "height": 844}, service_workers="block")
        page = context.new_page()
        page.on("pageerror", lambda error: errors.append(str(error)))

        def route(request_route):
            request = request_route.request
            parsed = urlsplit(request.url)
            assert parsed.hostname == "miniapp.test", request.url
            if parsed.path == "/miniapp/links":
                request_route.fulfill(status=200, content_type="text/html", body=rendered_html("fresh-launch"))
            elif parsed.path.startswith("/static/"):
                asset = WEB / parsed.path.lstrip("/")
                request_route.fulfill(status=200, content_type="text/javascript", body=asset.read_bytes())
            elif parsed.path == "/api/miniapp/session":
                assert request.post_data_json["init_data"] == ""
                request_route.fulfill(status=200, content_type="application/json", body=json.dumps({"ok": True}))
            elif parsed.path == "/api/miniapp/links/bootstrap":
                request_route.fulfill(status=bootstrap_status, content_type="application/json", body=json.dumps({"detail": "backend unavailable"}))
            else:
                raise AssertionError(f"Unexpected request {request.url}")

        page.route("**/*", route)
        page.goto("http://miniapp.test/miniapp/links?launch=fresh-launch")
        expect(page.locator("#miniapp .notice.error")).to_contain_text("سرویس موقتاً در دسترس نیست")
        expect(page.locator(".loading")).to_have_count(0)
        assert "launch=" not in page.url
        assert not errors, errors
        context.close()
        browser.close()


def main() -> None:
    run_case(503)
    print("MINIAPP_LIFECYCLE_UI: PASS (finite failure state, actionable 5xx message, one-time launch removed, no page errors; all HTTP mocked)")


if __name__ == "__main__":
    main()

"""One local Chrome navigation; observe normal browser traffic without replaying endpoints."""
import asyncio
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import platform
import sys
import time
from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode

from lxml import html
from playwright.async_api import async_playwright

OUT = Path(__file__).resolve().parent
ROOT = OUT.parents[1]
sys.path.insert(0, str(ROOT))
from divar_collector import policy, result_parser

URL = "https://divar.ir/s/tabriz/buy-apartment"
assert os.name == "nt" and platform.system() == "Windows"
assert not (OUT / "report.json").exists(), "A second browser run is forbidden"
sys.stdout.reconfigure(encoding="utf-8")
SECRET_KEYS = {"authorization", "cookie", "set-cookie", "access_token", "refresh_token",
               "csrf_token", "csrf", "session_id", "device_id", "user_id", "password",
               "email", "phone", "phone_number", "mobile"}


def clean(value):
    if isinstance(value, dict):
        return {k: "[REDACTED]" if k.lower().replace("-", "_") in SECRET_KEYS else clean(v)
                for k, v in value.items()}
    if isinstance(value, list):
        return [clean(v) for v in value]
    return value


def safe_url(url):
    parts = urlsplit(url)
    query = [(k, "[REDACTED]" if k.lower() in SECRET_KEYS else v)
             for k, v in parse_qsl(parts.query, keep_blank_values=True)]
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), ""))


def shape(value, depth=0):
    if depth >= 6:
        return type(value).__name__
    if isinstance(value, dict):
        return {k: shape(v, depth + 1) for k, v in list(value.items())[:45]}
    if isinstance(value, list):
        return {"type": "array", "length": len(value),
                "first_item": shape(value[0], depth + 1) if value else None}
    return type(value).__name__


def listing_candidates(value, path="$", found=None):
    if found is None:
        found = []
    if len(found) >= 5:
        return found
    if isinstance(value, dict):
        title = value.get("title") or value.get("title_text")
        post_id = value.get("token") or value.get("post_token") or value.get("post_id")
        if title and post_id and isinstance(title, str) and isinstance(post_id, str):
            found.append({"path": path, "source_post_id": post_id, "title": title})
        for key, item in value.items():
            listing_candidates(item, path + "." + key, found)
            if len(found) >= 5:
                break
    elif isinstance(value, list):
        for i, item in enumerate(value):
            listing_candidates(item, f"{path}[{i}]", found)
            if len(found) >= 5:
                break
    return found


def sanitized_dom(body):
    tree = html.fromstring(body or "<html></html>")
    for node in tree.xpath("//script | //comment()"):
        if node.getparent() is not None:
            node.getparent().remove(node)
    for node in tree.iter():
        for attr in list(node.attrib):
            if attr.startswith("on") or attr in {"value", "nonce"}:
                del node.attrib[attr]
    return html.tostring(tree, encoding="unicode")


async def main():
    started = time.perf_counter()
    report = {"platform": platform.platform(), "browser": "installed Google Chrome, headed",
              "url": URL, "explicit_navigations": 0, "scrolls": 0, "endpoint_replays": 0,
              "proxy": None, "cards": [], "security_stop": None,
              "related_responses": [], "console_errors": [], "page_errors": []}
    entries, records, tasks = [], {}, set()
    stop = asyncio.Event()
    initial_body = ""
    page = None

    async with async_playwright() as p:
        browser = await p.chromium.launch(channel="chrome", headless=False,
                                         args=["--no-proxy-server"])
        report["browser_version"] = browser.version
        context = await browser.new_context(viewport={"width": 1365, "height": 900})
        page = await context.new_page()

        async def route_request(route):
            if stop.is_set():
                await route.abort()
            else:
                await route.continue_()
        await context.route("**/*", route_request)

        def on_request(request):
            payload = request.post_data
            if payload:
                try:
                    payload = clean(json.loads(payload))
                except (ValueError, TypeError):
                    payload = {"non_json_payload_bytes": len(payload.encode())}
            entry = {"index": len(entries), "timestamp": datetime.now(timezone.utc).isoformat(),
                     "url": safe_url(request.url), "method": request.method,
                     "resource_type": request.resource_type, "request_payload": payload,
                     "status": None, "content_type": None}
            records[request] = entry
            entries.append(entry)

        async def inspect_response(response):
            nonlocal initial_body
            request = response.request
            entry = records.get(request)
            if entry is None:
                return
            entry.update(status=response.status, content_type=response.headers.get("content-type", ""))
            host = (urlsplit(response.url).hostname or "").lower()
            first_party = host == "divar.ir" or host.endswith(".divar.ir")
            if first_party and response.status in {401, 403, 429} and request.resource_type in {"document", "xhr", "fetch"}:
                report["security_stop"] = {"url": entry["url"], "http_status": response.status}
                stop.set()
            if request.resource_type not in {"document", "xhr", "fetch"}:
                return
            try:
                body = await response.body()
                entry["response_bytes"] = len(body)
                text = body.decode("utf-8", errors="replace")
                if request.resource_type == "document" and request.is_navigation_request() and request.frame == page.main_frame:
                    initial_body = text
                    cards, skipped = result_parser.parse_cards(text)
                    marker = policy.challenge_marker(text)
                    report["initial_html"] = {"status": response.status,
                        "content_type": entry["content_type"], "bytes": len(body),
                        "sha256": hashlib.sha256(body).hexdigest(), "parsed_cards": len(cards),
                        "captcha_site_key_present": "CAPTCHA_SITE_KEY" in text,
                        "captcha_domain_present": "CAPTCHA_DOMAIN" in text,
                        "challenge_marker": marker}
                    (OUT / "initial-sanitized.html").write_text(sanitized_dom(text), encoding="utf-8")
                    if marker:
                        report["security_stop"] = {"url": entry["url"], "challenge_marker": marker}
                        stop.set()
                if "json" in entry["content_type"] and len(body) <= 4 * 1024 * 1024:
                    payload = json.loads(text)
                    entry["response_structure"] = shape(payload)
                    entry["listing_examples"] = listing_candidates(payload)
                    entry["response_body_file"] = f"response-{entry['index']:03d}.json"
                    (OUT / entry["response_body_file"]).write_text(
                        json.dumps(clean(payload), ensure_ascii=False, indent=2), encoding="utf-8")
                    if first_party:
                        report["related_responses"].append(entry)
                elif request.resource_type in {"xhr", "fetch"}:
                    entry["response_kind"] = "non-JSON; not decoded as listing data"
            except Exception as exc:
                entry["capture_error"] = type(exc).__name__ + ": " + str(exc)[:250]

        def on_response(response):
            task = asyncio.create_task(inspect_response(response))
            tasks.add(task)
            task.add_done_callback(tasks.discard)

        context.on("request", on_request)
        context.on("response", on_response)
        context.on("requestfailed", lambda request: records.get(request, {}).update(failure=request.failure))
        page.on("pageerror", lambda error: report["page_errors"].append(str(error)[:500]))
        page.on("console", lambda msg: report["console_errors"].append(msg.text[:500]) if msg.type == "error" else None)
        try:
            report["explicit_navigations"] += 1
            print("OPENING_ONCE " + URL, flush=True)
            try:
                await page.goto(URL, wait_until="domcontentloaded", timeout=30000)
            except Exception as exc:
                report["navigation_error"] = type(exc).__name__ + ": " + str(exc)[:500]
            deadline = time.perf_counter() + 30
            while not stop.is_set() and time.perf_counter() < deadline:
                content = await page.content()
                marker = policy.challenge_marker(content)
                if marker:
                    report["security_stop"] = {"stage": "rendered DOM", "challenge_marker": marker}
                    stop.set()
                    break
                if await page.locator("a.kt-post-card__action").count():
                    await page.wait_for_timeout(1500)
                    break
                await page.wait_for_timeout(500)
            # Stop further network activity once the observed first result page settles.
            stop.set()
            report["final_url"] = safe_url(page.url)
            report["page_title"] = await page.title()
            report["final_selector_count"] = await page.locator("a.kt-post-card__action").count()
            if not report["security_stop"]:
                for anchor in (await page.locator("a.kt-post-card__action").all())[:5]:
                    href = await anchor.get_attribute("href")
                    title = anchor.locator(".kt-post-card__title")
                    report["cards"].append({"source_post_id": result_parser._post_id_from_href(href),
                                            "title": await title.first.inner_text() if await title.count() else None,
                                            "url": result_parser._absolute(href)})
            final_html = await page.content()
            report["final_progressbar_count"] = await page.locator('[role="progressbar"]').count()
            (OUT / "final-sanitized.html").write_text(sanitized_dom(final_html), encoding="utf-8")
            await page.screenshot(path=str(OUT / "final-page.png"), full_page=False)
            await page.evaluate("window.stop()")
        except Exception as exc:
            report["observation_error"] = type(exc).__name__ + ": " + str(exc)[:500]
        finally:
            if tasks:
                await asyncio.wait(list(tasks), timeout=5)
            await context.close()
            await browser.close()
            report["browser_closed"] = True
            report["elapsed_seconds"] = round(time.perf_counter() - started, 3)
            report["network_requests"] = len(entries)
            report["network_responses"] = sum(e["status"] is not None for e in entries)
            (OUT / "network.json").write_text(json.dumps(entries, ensure_ascii=False, indent=2), encoding="utf-8")
            (OUT / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
            print(json.dumps(report, ensure_ascii=False, indent=2), flush=True)


asyncio.run(main())

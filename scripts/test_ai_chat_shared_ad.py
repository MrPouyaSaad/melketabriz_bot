# -*- coding: utf-8 -*-
"""Shared listing link: card + details open from /ai-chat/a/<code>.

The shared endpoint is public and read-only. It must serve a published
listing without any session/conversation, must hide unpublished listings,
and the page must render that one card with a working details dialog.
"""
import os
import socket
import sys
import tempfile
import threading
import time
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ["ADVISOR24_CENTRAL_CHAT_ENABLED"] = "1"
os.environ["AI_CHAT_SCRIPTED_FLOW_ENABLED"] = "1"
os.environ.setdefault("AI_CHAT_CONTACT_ENCRYPTION_KEY", "")
os.environ.setdefault("AI_CHAT_CONTACT_INDEX_KEY", "test-index-key-0123456789abcdef0123456789ab")

from cryptography.fernet import Fernet
if not os.environ.get("AI_CHAT_CONTACT_ENCRYPTION_KEY"):
    os.environ["AI_CHAT_CONTACT_ENCRYPTION_KEY"] = Fernet.generate_key().decode()

import uvicorn
from playwright.sync_api import sync_playwright, expect

from apps.web.ai_chat_app import app
from apps.web import ai_chat_routes as routes
from core.ai_chat_store import ChatStore, CENTRAL_WORKSPACE
from core.ai_chat_schema import MIGRATIONS, migrate

PROBLEMS = []
CODE = "777101"
UNPUB_CODE = "777102"


def check(label, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + label + (f" — {detail}" if detail else ""))
    if not ok:
        PROBLEMS.append(f"{label}: {detail}")


def _png(hexrgb):
    import base64, struct, zlib
    def chunk(tag, data):
        c = tag + data
        return struct.pack('>I', len(data)) + c + struct.pack('>I', zlib.crc32(c) & 0xffffffff)
    raw = b''.join(b'\x00' + bytes.fromhex(hexrgb) * 8 for _ in range(8))
    ihdr = struct.pack('>IIBBBBB', 8, 8, 8, 2, 0, 0, 0)
    blob = b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', ihdr) + chunk(b'IDAT', zlib.compress(raw)) + chunk(b'IEND', b'')
    return 'data:image/png;base64,' + base64.b64encode(blob).decode()


IMG = _png('336699')
SPECS = {
    CODE: {
        "is_published": True,
        "title": "آپارتمان اشتراکی رشدیه",
        "area": "رشدیه",
        "price": 12500000000,
        "space": 120,
        "rooms": 3,
        "floor": 3,
        "images": [{"image": IMG, "thumbnail": IMG}],
        "details": [{"name": "area", "label": "متراژ", "value": 120, "unit": "متر"}],
        "amenity_items": ["پارکینگ", "آسانسور"],
        "description": "توضیحات کامل آگهی اشتراکی برای تست.",
        "advantages": "نورگیر",
    },
    UNPUB_CODE: {
        "is_published": False,
        "publication_status": "unpublished",
        "title": "آگهی منتشرنشده",
        "area": "رشدیه",
        "price": 1,
        "space": 10,
        "images": [],
        "details": [],
        "amenity_items": [],
        "description": "",
        "advantages": "",
    },
}


def fake_load(code):
    specs = SPECS.get(str(code))
    if specs is None:
        return None
    return routes._public_property_details(str(code), dict(specs))


def main():
    tmp = tempfile.TemporaryDirectory()
    store = ChatStore(Path(tmp.name) / "chat.sqlite3")
    migrate(store.path, target=len(MIGRATIONS))
    probe = socket.socket()
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()
    base = f"http://127.0.0.1:{port}"

    patches = [
        patch.object(routes, "store", return_value=store),
        patch.object(routes, "_load_property_details_sync", side_effect=fake_load),
    ]
    for p in patches:
        p.start()
    srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port,
                                        log_level="error", access_log=False))
    threading.Thread(target=srv.run, daemon=True).start()
    for _ in range(120):
        if srv.started:
            break
        time.sleep(0.05)
    check("server started", srv.started)

    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)
            ctx = browser.new_context(viewport={"width": 1280, "height": 900})
            page = ctx.new_page()
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))

            # 1) Open the shared link with NO prior session/contact: the
            # card must appear on its own (contact dialog may show behind
            # it, but the card itself is rendered from the public payload).
            page.goto(f"{base}/ai-chat/a/{CODE}")
            page.wait_for_timeout(2500)
            card = page.locator(".property-card[data-card-code='777101']")
            expect(card).to_be_visible(timeout=10000)
            check("shared card shown without login", card.is_visible())
            check("shared card title", "رشدیه" in card.inner_text(), card.inner_text()[:120])
            check("share button on shared card", card.locator(".share-card-btn").count() == 1)

            # 2) Details open from the shared card.
            card.locator(".listing-open").first.click()
            page.wait_for_function("() => document.querySelector('#property-lightbox')?.open", timeout=8000)
            page.wait_for_timeout(700)
            check("details dialog title", bool(page.locator("#gallery-title").inner_text().strip()),
                  page.locator("#gallery-title").inner_text()[:80])
            check("share button in details panel", page.locator("#gallery-share").count() == 1)
            page.keyboard.press("Escape")
            page.wait_for_timeout(400)

            # 3) ?ad= form renders the same card.
            page.goto(f"{base}/ai-chat?ad={CODE}")
            page.wait_for_timeout(2500)
            card2 = page.locator(".property-card[data-card-code='777101']")
            expect(card2).to_be_visible(timeout=10000)
            check("?ad= link shows card", card2.is_visible())

            # 4) Unpublished listing is never served.
            page.goto(f"{base}/ai-chat/a/{UNPUB_CODE}")
            page.wait_for_timeout(2500)
            leaked = page.locator(f".property-card[data-card-code='{UNPUB_CODE}']").count()
            check("unpublished ad not shown", leaked == 0, f"count={leaked}")

            check("no page errors", errors == [], "; ".join(errors[:3]))
            browser.close()
    finally:
        for p in reversed(patches):
            p.stop()
        srv.should_exit = True
        time.sleep(.3)
        routes._property_details_cache.clear()
        routes._property_details_inflight.clear()
        tmp.cleanup()

    print(f"\nTOTAL problems={len(PROBLEMS)}")
    for p in PROBLEMS:
        print(" -", p)
    return 1 if PROBLEMS else 0


if __name__ == "__main__":
    sys.exit(main())

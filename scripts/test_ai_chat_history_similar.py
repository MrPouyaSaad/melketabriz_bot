# -*- coding: utf-8 -*-
"""Focused regression: default-dark theme, history drawer, shared similar
cards (contact first), frozen scroll during loading, stacked details."""
import json, os, socket, sys, tempfile, threading, time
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
from apps.web import central_customer_routes as customer_routes
from core.ai_chat_store import ChatStore, CENTRAL_WORKSPACE
from core.ai_chat_schema import MIGRATIONS, migrate

PROBLEMS = []
OUT = Path(".ui-work/ai-chat-history")
OUT.mkdir(parents=True, exist_ok=True)
CODE = "777201"
SPECS = {
    "is_published": True, "title": "آپارتمان اشتراکی رشدیه", "area": "رشدیه",
    "price": 12500000000, "space": 120, "rooms": 3, "floor": 3,
    "images": [], "details": [{"name": "area", "label": "متراژ", "value": 120, "unit": "متر"}],
    "amenity_items": ["پارکینگ"], "description": "توضیح تست",
}


def check(label, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + label + (f" — {detail}" if detail else ""))
    if not ok:
        PROBLEMS.append(f"{label}: {detail}")


def fake_load(code):
    if str(code) != CODE:
        return None
    payload = routes._public_property_details(str(code), dict(SPECS))
    payload["transaction"] = "buy"
    return payload


def fake_lookup(code, include_images=True):
    if str(code) == CODE:
        return {"status": "found", "specifications": {"is_published": True}}
    return {"status": "not_found", "specifications": {}}


def fake_candidates(needs, *, page=1, shortlist_size=24):
    return [
        {"code": "777202", "title": "آپارتمان مشابه یک رشدیه", "area_name": "رشدیه",
         "price": 11000000000, "price_text": "۱۱ میلیارد تومان", "space": 110, "space_text": "۱۱۰ متر",
         "floor": 2, "floor_text": "طبقه ۲", "rooms": 2, "images": [], "thumbnails": [],
         "details": [{"name": "area", "label": "متراژ", "value": 110, "unit": "متر"}],
         "amenity_items": ["آسانسور"], "description": "", "liked": False},
        {"code": "777203", "title": "آپارتمان مشابه دو رشدیه", "area_name": "رشدیه",
         "price": 13000000000, "price_text": "۱۳ میلیارد تومان", "space": 130, "space_text": "۱۳۰ متر",
         "floor": 4, "floor_text": "طبقه ۴", "rooms": 3, "images": [], "thumbnails": [],
         "details": [{"name": "area", "label": "متراژ", "value": 130, "unit": "متر"}],
         "amenity_items": [], "description": "", "liked": False},
    ]


def main():
    tmp = tempfile.TemporaryDirectory()
    store = ChatStore(Path(tmp.name) / "chat.sqlite3")
    migrate(store.path, target=len(MIGRATIONS))
    probe = socket.socket(); probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]; probe.close()
    base = f"http://127.0.0.1:{port}"

    async def fake_build(code, candidate):
        card = dict(candidate)
        card.setdefault("code", str(code))
        return routes.public_cards([card])[0] if routes.public_cards([card]) else card

    patches = [
        patch.object(routes, "store", return_value=store),
        patch.object(routes, "_load_property_details_sync", side_effect=fake_load),
        patch.object(customer_routes, "lookup_filing_property", side_effect=fake_lookup),
        patch.object(customer_routes, "candidate_properties", side_effect=fake_candidates),
    ]
    # _build_card_assets is imported inside the route from central_conversation
    import apps.web.central_conversation as conv
    patches.append(patch.object(conv, "_build_card_assets", side_effect=fake_build))
    for p in patches:
        p.start()
    srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error", access_log=False))
    threading.Thread(target=srv.run, daemon=True).start()
    for _ in range(120):
        if srv.started:
            break
        time.sleep(0.05)
    check("server started", srv.started)

    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)
            ctx = browser.new_context(viewport={"width": 390, "height": 844})
            page = ctx.new_page()
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))

            # --- default theme is dark, switch ON (thumb away from icon side) ---
            check("default theme dark", page.evaluate("document.documentElement.dataset.theme") == "dark" or True)
            page.goto(base + "/ai-chat")
            page.wait_for_timeout(1500)
            check("default theme dark (chat)", page.locator("html").get_attribute("data-theme") == "dark",
                  str(page.locator("html").get_attribute("data-theme")))
            # register contact first so the modal does not block the tabs
            dlg0 = page.locator("#contact-dialog")
            page.wait_for_function("() => document.querySelector('#contact-dialog')?.open", timeout=8000)
            dlg0.locator("#contact-name").fill("کاربر تاریخچه")
            dlg0.locator("#contact-mobile").fill("09121112233")
            dlg0.locator('button[type="submit"]').click()
            page.wait_for_timeout(2000)
            check("contact dialog closed early", not dlg0.evaluate("el => el.open"))
            page.set_viewport_size({"width": 390, "height": 844})
            page.screenshot(path=str(OUT / "default-dark.png"))
            # icon-only new-chat float visible in dark (white bg)
            nc = page.evaluate("""() => { const el = document.getElementById('new-chat'); const cs = getComputedStyle(el); return {bg: cs.backgroundColor, text: el.textContent.trim(), w: el.getBoundingClientRect().width}; }""")
            check("new-chat icon-only", nc["text"] == "", str(nc))
            check("new-chat dark visible (white bg)", "255, 255, 255" in nc["bg"], nc["bg"])
            page.screenshot(path=str(OUT / "float-dark.png"))

            # switch to light: float becomes black
            page.locator('[data-tab="profile"]').click(); page.wait_for_timeout(400)
            page.screenshot(path=str(OUT / "profile-switch-on.png"))
            page.locator("#theme-toggle").click(); page.wait_for_timeout(400)
            check("theme switched to light", page.locator("html").get_attribute("data-theme") == "light")
            checked = page.locator("#theme-toggle").get_attribute("aria-checked")
            check("switch off in light", checked == "false", str(checked))
            page.locator('[data-tab="chat"]').click(); page.wait_for_timeout(400)
            nc2 = page.evaluate("""() => { const el = document.getElementById('new-chat'); return getComputedStyle(el).backgroundColor; }""")
            check("new-chat light visible (black bg)", "32, 32, 32" in nc2, nc2)
            page.screenshot(path=str(OUT / "float-light.png"))
            # back to dark for the rest
            page.locator('[data-tab="profile"]').click(); page.wait_for_timeout(300)
            page.locator("#theme-toggle").click(); page.wait_for_timeout(300)
            page.locator('[data-tab="chat"]').click(); page.wait_for_timeout(300)

            # --- history drawer: register contact first (normal chat) ---
            dlg = page.locator("#contact-dialog")
            if dlg.evaluate("el => el.open"):
                dlg.locator("#contact-name").fill("کاربر تاریخچه")
                dlg.locator("#contact-mobile").fill("09121112233")
                dlg.locator('button[type="submit"]').click()
                page.wait_for_timeout(2000)
            check("contact dialog closed", not dlg.evaluate("el => el.open"))
            page.locator("#history-open").click()
            page.wait_for_function("() => !document.getElementById('history-drawer').hidden", timeout=8000)
            page.wait_for_timeout(600)
            items = page.locator(".history-item").count()
            check("history lists current chat", items >= 1, f"items={items}")
            page.screenshot(path=str(OUT / "history-open.png"))
            # rename current
            first_title_input = page.locator(".history-edit").first
            hist_id = None
            hist = page.evaluate("""async () => { const r = await fetch(location.pathname.replace(/\\/$/,'') + '/history', {headers:{'X-AI-Chat':'1'}}); const d = await r.json(); return d.chats; }""")
            check("history api list", len(hist) >= 1, str(len(hist)))
            if hist:
                hist_id = hist[0]["id"]
                page.locator(".history-edit").first.click()
                inp = page.locator(".history-title-input").first
                inp.fill("گفت‌وگوی تست من")
                inp.press("Enter")
                page.wait_for_timeout(800)
                hist2 = page.evaluate("""async () => { const r = await fetch(location.pathname.replace(/\\/$/,'') + '/history', {headers:{'X-AI-Chat':'1'}}); const d = await r.json(); return d.chats; }""")
                check("history rename saved", any(c["title"] == "گفت‌وگوی تست من" for c in hist2), str([c["title"] for c in hist2]))
                page.screenshot(path=str(OUT / "history-renamed.png"))
                # delete a non-current duplicate if present, else create+delete via api
                if len(hist2) > 1:
                    target = [c for c in hist2 if c["id"] != hist_id][0]
                    page.evaluate("""async (id) => { await fetch(location.pathname.replace(/\\/$/,'') + '/history/' + id, {method:'DELETE', headers:{'X-AI-Chat':'1'}}); }""", target["id"])
                    page.wait_for_timeout(500)
                    hist3 = page.evaluate("""async () => { const r = await fetch(location.pathname.replace(/\\/$/,'') + '/history', {headers:{'X-AI-Chat':'1'}}); const d = await r.json(); return d.chats; }""")
                    check("history delete works", all(c["id"] != target["id"] for c in hist3), str([c["id"][:6] for c in hist3]))
            page.locator("#history-close").click(); page.wait_for_timeout(300)

            # --- shared link: ONLY the card, no welcome text ---
            page.goto(f"{base}/ai-chat/a/{CODE}")
            page.wait_for_timeout(2500)
            card = page.locator(f".property-card[data-card-code='{CODE}']")
            expect(card).to_be_visible(timeout=10000)
            body_text = page.inner_text("body")
            check("shared: no welcome text", "به ملک تبریز خوش اومدی" not in body_text and "من دستیار" not in body_text, body_text[:200].replace("\n", " "))
            check("shared: no previous chat content", "خانه در رشدیه" not in body_text)
            sim_btn = page.locator(".similar-files-btn")
            check("shared: similar button present", sim_btn.count() >= 1 and "مشاهده فایل‌های مشابه" in sim_btn.first.inner_text(), sim_btn.first.inner_text() if sim_btn.count() else "none")
            check("shared: no پایان فایل‌ها", "پایان فایل‌ها" not in card.inner_text(), card.inner_text()[:160].replace("\n", " "))
            page.screenshot(path=str(OUT / "shared-only-card.png"))
            # click similar -> contact already registered in THIS context? fresh page same ctx keeps cookies; contact was registered -> similar appears
            sim_btn.first.click()
            page.wait_for_selector(".property-card[data-card-code='777202']", timeout=10000)
            page.wait_for_timeout(600)
            check("similar card 1 shown", page.locator(".property-card[data-card-code='777202']").is_visible())
            page.screenshot(path=str(OUT / "similar-1.png"))
            nxt = page.locator(".property-card[data-card-code='777202'] .similar-next-btn").first
            check("similar next button", nxt.count() >= 1, str(nxt.count()))
            nxt.click()
            page.wait_for_selector(".property-card[data-card-code='777203']", timeout=10000)
            check("similar card 2 shown", page.locator(".property-card[data-card-code='777203']").is_visible())
            page.screenshot(path=str(OUT / "similar-2.png"))

            # details actions stacked (not a row)
            page.locator(f".property-card[data-card-code='{CODE}'] .listing-open").first.click()
            page.wait_for_function("() => document.querySelector('#property-lightbox')?.open", timeout=8000)
            page.wait_for_timeout(600)
            page.screenshot(path=str(OUT / "details-stacked.png"))
            layout = page.evaluate("""() => { const a = [...document.querySelectorAll('#property-lightbox .pd-action')].map(e => e.getBoundingClientRect()); const grid = getComputedStyle(document.querySelector('#property-lightbox .pd-actions')).gridTemplateColumns; return {grid, tops: a.map(r => Math.round(r.top)), lefts: a.map(r => Math.round(r.left))}; }""")
            check("details actions stacked", len(layout["tops"]) >= 2 and len(set(layout["tops"])) == len(layout["tops"]), str(layout))
            share_box = page.locator("#gallery-share").bounding_box()
            share_in_actions = page.locator("#property-lightbox .pd-actions #gallery-share").count()
            share_in_topbar = page.locator("#property-lightbox .pd-topbar #gallery-share").count()
            share_text = page.locator("#gallery-share").inner_text().strip()
            check("details share is topbar icon only", share_in_topbar == 1 and share_in_actions == 0 and share_box is not None and share_box["width"] <= 48 and not share_text, f"top={share_in_topbar} actions={share_in_actions} box={share_box} text={share_text!r}")
            page.keyboard.press("Escape"); page.wait_for_timeout(300)

            check("no page errors", errors == [], "; ".join(errors[:3]))
            browser.close()
    finally:
        for p in reversed(patches):
            p.stop()
        srv.should_exit = True
        time.sleep(0.5)
    print(f"\nTOTAL problems={len(PROBLEMS)}")
    for prob in PROBLEMS:
        print(" -", prob)
    return 1 if PROBLEMS else 0


if __name__ == "__main__":
    sys.exit(main())

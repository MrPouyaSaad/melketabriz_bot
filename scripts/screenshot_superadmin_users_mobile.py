# -*- coding: utf-8 -*-
"""Mobile audit harness for the superadmin "کاربران AI Chat" page.

Seeds a superadmin account, verified/asserted/phone-less users, legacy
duplicate phone-less rows and same-name different-phone users, then walks the
users page and profile at phone widths with Playwright: screenshots, overflow,
Persian status labels, dedupe, filters, tel links, back navigation and JS errors.
"""
import os
import secrets
import sqlite3
import sys
import tempfile
import threading
import time
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("ADVISOR24_CENTRAL_CHAT_ENABLED", "1")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import uvicorn
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from playwright.sync_api import sync_playwright
from sqlalchemy import create_engine

from ai_chat.core.ai_chat_crm_accounts import AccountRepository
from ai_chat.core.ai_chat_crm_auth import AuthRepository, ROLE_SUPER_ADMIN
from ai_chat.core.ai_chat_crm_data import CRMData
from ai_chat.core.ai_chat_schema import MIGRATIONS, migrate
from ai_chat.core.ai_chat_store import ChatStore
from ai_chat.web import ai_chat_routes as chat_routes
from ai_chat.web.ai_chat_app import app as chat_app
from ai_chat.web.ai_chat_crm_auth_app import create_app

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / ".ui-work" / "superadmin-users-mobile"
OUT.mkdir(parents=True, exist_ok=True)
PORT = 18101
BASE = f"http://127.0.0.1:{PORT}"
PROBLEMS = []
WS = "org:melketabriz"


def check(label, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + label + (f" — {detail}" if detail else ""), flush=True)
    if not ok:
        PROBLEMS.append(f"{label}: {detail}")


OVERFLOW_JS = """() => {
  const w = document.documentElement.clientWidth;
  const out = [];
  for (const el of document.querySelectorAll('body *')) {
    const cs = getComputedStyle(el);
    if (cs.display === 'none' || cs.visibility === 'hidden' || cs.position === 'fixed') continue;
    const r = el.getBoundingClientRect();
    if (r.width === 0 || r.height === 0) continue;
    if (r.right > w + 1 || r.left < -1) {
      out.push({tag: el.tagName, cls: el.className && String(el.className).slice(0, 60),
                text: (el.textContent || '').trim().slice(0, 60),
                right: Math.round(r.right), left: Math.round(r.left)});
    }
  }
  return {docOverflow: document.documentElement.scrollWidth - w, offenders: out.slice(0, 8)};
}"""


def seed(tmp):
    auth_path = Path(tmp) / "auth.sqlite3"
    engine = create_engine("sqlite:///" + str(auth_path))
    auth = AuthRepository(engine)
    accounts = AccountRepository(engine, auth)
    accounts.create_with_password(
        username="super1", password="SuperPass123!", role=ROLE_SUPER_ADMIN,
        now=1700000000, must_change_password=False)

    chat_path = Path(tmp) / "chat.sqlite3"
    store = ChatStore(chat_path)
    migrate(store.path, target=len(MIGRATIONS))
    contact_key = Fernet.generate_key().decode()
    patches = [
        patch.object(chat_routes, "store", return_value=store),
        patch.object(chat_routes, "AI_CHAT_CONTACT_ENCRYPTION_KEY", contact_key),
        patch.object(chat_routes, "AI_CHAT_CONTACT_INDEX_KEY", secrets.token_urlsafe(32)),
        patch.object(chat_app.state, "ai_chat_public_owner", lambda row: True, create=True),
        patch.dict(os.environ, {"ADVISOR24_CENTRAL_CHAT_ENABLED": "1",
                                "AI_CHAT_SCRIPTED_FLOW_ENABLED": "0"}),
    ]
    for item in patches:
        item.start()

    def contact(name, mobile, *, consent=False):
        client = TestClient(chat_app, headers={"X-AI-Chat": "1"})
        client.get("/ai-chat/session")
        r = client.post("/ai-chat/contact", json={"name": name, "mobile": mobile})
        assert r.status_code == 200, r.json()
        if consent:
            for purpose in ("advisor_share", "phone_contact", "viewing"):
                assert client.post("/ai-chat/organization/consent", json={
                    "purpose": purpose, "version": "melketabriz-visit-v1", "grant": True}).status_code == 200
        client.close()

    contact("حسین احمدی", "09143148717", consent=True)
    contact("پویا صادقزاده", "09143660476")
    contact("محمدی", "09033857827")
    contact("محمدی", "09373516372")

    db = sqlite3.connect(chat_path)
    now = time.time()
    canonical = db.execute(
        "SELECT customer_id FROM chat_customer_intake ORDER BY recorded_at LIMIT 1").fetchone()[0]
    # Mark the canonical customer's mobile as trusted/verified.
    db.execute("UPDATE chat_identities SET verified_at=? WHERE customer_id=? AND identity_kind='mobile'",
               (now, canonical))
    # Two legacy phone-less duplicate rows with the same name as the canonical.
    from cryptography.fernet import Fernet as _F
    f = _F(contact_key.encode())
    for _ in range(2):
        dupe = "d" + secrets.token_hex(15)
        conv = "c" + secrets.token_hex(15)
        db.execute("INSERT INTO chat_customers VALUES (?,?,?)", (dupe, WS, now + 10))
        db.execute("INSERT INTO chat_customer_intake VALUES (?,?,?,?,?,?)",
                   (WS, dupe, conv, f.encrypt("حسین احمدی".encode()).decode(), "AI Chat", now + 10))
    # One genuinely phone-less user with a distinct name.
    orphan = "o" + secrets.token_hex(15)
    conv = "c" + secrets.token_hex(15)
    db.execute("INSERT INTO chat_customers VALUES (?,?,?)", (orphan, WS, now + 10))
    db.execute("INSERT INTO chat_customer_intake VALUES (?,?,?,?,?,?)",
               (WS, orphan, conv, f.encrypt("س گلچین".encode()).decode(), "AI Chat", now + 10))
    db.commit()
    db.close()

    env = {
        "BOT_ENVIRONMENT": "test",
        "AI_CHAT_CONTACT_ENCRYPTION_KEY": contact_key,
        "AI_CHAT_CRM_TOKEN_ENCRYPTION_KEY": Fernet.generate_key().decode(),
        "AI_CHAT_DB_PATH": str(chat_path),
        "AI_CHAT_CRM_SUPERADMIN_ALLOWED_ORIGINS": BASE,
    }
    app = create_app("superadmin", repository=auth, accounts=accounts, env=env)
    web = TestClient(app, base_url=BASE)
    login = web.post("/api/auth/login", json={"username": "super1", "password": "SuperPass123!"})
    assert login.status_code == 200, login.text
    cookies = [{"name": name, "value": value, "domain": "127.0.0.1", "path": "/"}
               for name, value in web.cookies.items()]
    assert any("session" in c["name"] for c in cookies), web.cookies
    for item in reversed(patches):
        item.stop()
    meta = {"canonical": canonical, "orphan": orphan}
    return app, cookies, meta


def main():
    tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
    app, cookies, meta = seed(tmp.name)
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=PORT,
                                           log_level="error", access_log=False))
    threading.Thread(target=server.run, daemon=True).start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(.05)
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            try:
                for width, height in ((390, 844), (360, 740)):
                    ctx = browser.new_context(viewport={"width": width, "height": height},
                                              device_scale_factor=1, is_mobile=True, has_touch=True)
                    ctx.add_cookies(cookies)
                    page = ctx.new_page()
                    errors = []
                    page.on("pageerror", lambda exc: errors.append(str(exc)))
                    page.goto(BASE + "/panel#users", wait_until="networkidle")
                    page.wait_for_selector("#usersBody .user-card", timeout=15000)
                    page.wait_for_timeout(400)
                    page.screenshot(path=str(OUT / f"{width}-users.png"), full_page=False)
                    label = f"{width}px users"

                    ov = page.evaluate(OVERFLOW_JS)
                    check(f"{label} no page overflow", ov["docOverflow"] <= 0, str(ov["offenders"][:3]))
                    check(f"{label} no clipped elements", not ov["offenders"], str(ov["offenders"][:3]))

                    cards = page.evaluate("""() => [...document.querySelectorAll('#usersBody .user-card')]
                        .map(c => ({name: c.querySelector('.uc-name')?.textContent || '',
                                    extra: c.scrollWidth - c.clientWidth}))""")
                    check(f"{label} deduped card count", len(cards) == 5, str(cards))
                    check(f"{label} cards scroll-free", not any(c["extra"] > 1 for c in cards), str(cards))
                    check(f"{label} no raw customer ids in text",
                          meta["canonical"] not in page.evaluate("() => document.querySelector('#page-users').textContent")
                          and meta["orphan"] not in page.evaluate("() => document.querySelector('#page-users').textContent"))

                    text = page.evaluate("() => document.querySelector('#page-users').textContent")
                    for word in ("تأیید‌شده", "اظهارشده", "بدون شماره", "مشتری CRM", "ثبت‌نام‌شده"):
                        check(f"{label} shows {word}", word in text)
                    for stale in ("تأیید نشده", "شماره ثبت نشده", "تأییدشده"):
                        check(f"{label} no stale '{stale}'", stale not in text)
                    tel = page.evaluate("() => document.querySelectorAll('#usersBody a.uc-phone[href^=tel]').length")
                    check(f"{label} tel links present", tel >= 3, str(tel))

                    # Filters
                    page.select_option("#usersFilter", "crm")
                    page.wait_for_timeout(200)
                    check(f"{label} crm filter", page.evaluate("() => document.querySelectorAll('#usersBody .user-card').length") == 1)
                    page.select_option("#usersFilter", "nophone")
                    page.wait_for_timeout(200)
                    check(f"{label} no-phone filter", page.evaluate("() => document.querySelectorAll('#usersBody .user-card').length") == 1)
                    page.select_option("#usersFilter", "all")
                    page.fill("#usersQ", "پویا")
                    page.wait_for_timeout(400)
                    check(f"{label} search", page.evaluate("() => document.querySelectorAll('#usersBody .user-card').length") == 1)
                    page.click("#usersReset")
                    page.wait_for_timeout(200)
                    check(f"{label} reset", page.evaluate("() => document.querySelectorAll('#usersBody .user-card').length") == 5)

                    if width == 390:
                        page.evaluate("id => window.openUser(id)", meta["canonical"])
                        page.wait_for_selector("#cdBody .profile-head", timeout=10000)
                        page.wait_for_timeout(350)
                        page.screenshot(path=str(OUT / f"{width}-profile.png"), full_page=False)
                        check(f"{label} profile back label",
                              page.evaluate("() => document.getElementById('cdBackLabel').textContent") == "بازگشت به کاربران")
                        ptext = page.evaluate("() => document.getElementById('cdBody').textContent")
                        check(f"{label} profile consistent status", "مشتری CRM" in ptext and "تأیید‌شده" in ptext and "بدون شماره" not in ptext)
                        pov = page.evaluate(OVERFLOW_JS)
                        check(f"{label} profile no overflow", pov["docOverflow"] <= 0, str(pov["offenders"][:3]))
                        page.click("#cdBack")
                        page.wait_for_timeout(300)
                        check(f"{label} back to users", page.evaluate("() => state.page") == "users")
                    check(f"{label} no JS errors", not errors, str(errors[:3]))
            finally:
                browser.close()
    finally:
        server.should_exit = True
        tmp.cleanup()
    print("PROBLEMS:", "none" if not PROBLEMS else PROBLEMS, flush=True)
    return 1 if PROBLEMS else 0


if __name__ == "__main__":
    raise SystemExit(main())

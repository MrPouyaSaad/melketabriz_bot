# -*- coding: utf-8 -*-
"""Mobile audit harness for the advisor CRM panel.

Seeds one assigned customer (sale + visit + needs), logs in through the real
auth endpoint, then walks every advisor page at phone widths with Playwright,
screenshots each page and reports horizontal overflow / clipped controls.
"""
import os
import secrets
import sys
import threading
import time
from pathlib import Path

os.environ.setdefault("ADVISOR24_CENTRAL_CHAT_ENABLED", "1")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import sqlite3
import tempfile
import uvicorn
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from playwright.sync_api import sync_playwright
from sqlalchemy import create_engine

from ai_chat.core.ai_chat_crm_accounts import AccountRepository, subject_for
from ai_chat.core.ai_chat_crm_auth import AuthRepository
from ai_chat.web.ai_chat_crm_auth_app import create_app
from ai_chat.core.ai_chat_crm_advisors import AdvisorRepository
from ai_chat.core.ai_chat_crm_data import CRMData
from ai_chat.core.ai_chat_schema import MIGRATIONS, migrate
from ai_chat.core.ai_chat_store import ChatStore
from ai_chat.web import ai_chat_routes as chat_routes
from ai_chat.web.ai_chat_app import app as chat_app
from core.central_customer import CentralCRM

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / ".ui-work" / "advisor-panel-mobile"
OUT.mkdir(parents=True, exist_ok=True)
PORT = 18099
BASE = f"http://127.0.0.1:{PORT}"
PROBLEMS = []
PAGES = ["dashboard", "notifications", "customers", "conversations", "demands",
         "sales", "visits", "tasks", "ads", "report", "profile"]


def check(label, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + label + (f" — {detail}" if detail else ""), flush=True)
    if not ok:
        PROBLEMS.append(f"{label}: {detail}")


def seed(tmp):
    engine = create_engine("sqlite:///" + str(Path(tmp) / "auth.sqlite3"))
    auth = AuthRepository(engine)
    accounts = AccountRepository(engine, auth)
    account, plain = accounts.create_with_password(
        username="advisor1", password="AdvisorPass123!", role="AI_CHAT_CRM_ADVISOR", now=1700000000)
    subject = subject_for(int(account["id"]))
    AdvisorRepository(engine).create({
        "first_name": "-imported", "last_name": "", "mobile": "09120000000",
        "username": "advisor1", "keycloak_subject": subject, "status": "active",
        "created_by_subject": subject, "created_at": 1700000000, "updated_at": 1700000000,
    })

    chat_path = Path(tmp) / "chat.sqlite3"
    store = ChatStore(chat_path)
    migrate(store.path, target=len(MIGRATIONS))
    patches = [
        __import__("unittest.mock", fromlist=["patch"]).patch.object(
            chat_routes, "store", return_value=store),
        __import__("unittest.mock", fromlist=["patch"]).patch.object(
            chat_routes, "AI_CHAT_CONTACT_ENCRYPTION_KEY", Fernet.generate_key().decode()),
        __import__("unittest.mock", fromlist=["patch"]).patch.object(
            chat_routes, "AI_CHAT_CONTACT_INDEX_KEY", secrets.token_urlsafe(32)),
        __import__("unittest.mock", fromlist=["patch"]).patch.object(
            chat_app.state, "ai_chat_public_owner", lambda row: True, create=True),
        __import__("unittest.mock", fromlist=["patch"]).patch.dict(os.environ, {
            "ADVISOR24_CENTRAL_CHAT_ENABLED": "1", "AI_CHAT_SCRIPTED_FLOW_ENABLED": "0"}),
    ]
    for item in patches:
        item.start()
    client = TestClient(chat_app, headers={"X-AI-Chat": "1"})
    client.get("/ai-chat/session")
    token = client.cookies.get("advisor24_org_chat_session")
    assert client.post("/ai-chat/contact", json={"name": "مشتری نمونه", "mobile": "09121234567"}).status_code == 200
    for purpose in ("advisor_share", "phone_contact", "viewing"):
        assert client.post("/ai-chat/organization/consent", json={
            "purpose": purpose, "version": "melketabriz-visit-v1", "grant": True}).status_code == 200
    crm = CentralCRM(store)
    crm.save_needs(token, {"transaction": "buy", "budget_max": 5_000_000_000,
                           "property_type": "apartment"},
                   {"flow_answers": {"motivation": "خرید مسکن"}, "contact_method": "chat"})
    sale = crm.save_sale_request(token, {
        "sell_property_type": "apartment", "sell_property_label": "آپارتمان مسکونی",
        "sell_area_names": ["رشدیه"], "sell_price_min": 4_500_000_000,
        "sell_price_max": 4_500_000_000, "sell_specs": "۱۲۵ متر، دو خواب، ساخت ۱۳۹۸، پارکینگ",
        "sell_timing": "هرچه زودتر", "source_path": "sell"})
    crm.assign_sale(sale["id"], 7, 11)

    # One assigned visit with purchase timing in its outbox requirements.
    db = sqlite3.connect(chat_path)
    row = db.execute("SELECT id, customer_id FROM chat_conversations WHERE workspace='org:melketabriz'").fetchone()
    conversation_id, customer_id = row
    visit_id = "v" + secrets.token_hex(15)
    db.execute("INSERT INTO chat_central_visits(id,workspace,conversation_id,customer_id,property_code,status,advisor_tenant_id,created_at) VALUES(?,?,?,?,?,?,?,?)",
               (visit_id, "org:melketabriz", conversation_id, customer_id, "123456789", "assigned", 11, time.time()))
    db.execute("INSERT INTO chat_central_visit_outbox(visit_id,requirements,status,attempts,next_attempt_at,updated_at,reporter_route) VALUES(?,?,?,?,?,?,?)",
               (visit_id, '{"purchase_timing":"تا یک ماه آینده","visit_note":"مشتری علاقه دارد"}', "sent", 1, 0, time.time(), "central"))
    db.execute("INSERT INTO chat_central_assignments(visit_id,owner_id,advisor_tenant_id,created_at) VALUES(?,?,?,?)",
               (visit_id, 7, 11, time.time()))
    db.commit()
    db.close()

    env = {
        "BOT_ENVIRONMENT": "test",
        "AI_CHAT_CRM_TOKEN_ENCRYPTION_KEY": Fernet.generate_key().decode(),
        "AI_CHAT_DB_PATH": str(chat_path),
        "AI_CHAT_CRM_ADVISOR_OIDC_ISSUER": "https://idp.example/realms/advisor24-ai-chat-crm",
        "AI_CHAT_CRM_ADVISOR_OIDC_CLIENT_ID": "advisor24-ai-chat-crm-advisor",
        "AI_CHAT_CRM_ADVISOR_OIDC_CLIENT_SECRET": "dummy",
        "AI_CHAT_CRM_ADVISOR_OIDC_REDIRECT_URI": "https://orbit-c9.advisor24.ir/auth/callback",
    }
    engine2 = create_engine("sqlite:///" + str(Path(tmp) / "auth.sqlite3"))
    data = CRMData(engine2, env=env)
    data.link_owner("advisor", subject, 7, 1700000000, arm_tenant_id=11)
    data.assign_customer(customer_id, subject, "advisor1", "manager", 1700000005)
    from ai_chat.core.ai_chat_crm_reporter import notify_sale_assigned, notify_visit_assigned
    notify_sale_assigned(engine2, subject, sale_id=sale["id"], now=1700000006)
    notify_visit_assigned(engine2, subject, visit_id=visit_id, now=1700000007)
    app = create_app("advisor", repository=AuthRepository(engine2), accounts=accounts, env=env)
    web = TestClient(app, base_url="http://orbit-c9.advisor24.ir")
    login = web.post("/api/auth/login", json={"username": "advisor1", "password": "AdvisorPass123!"})
    assert login.status_code == 200, login.text
    cookies = [{"name": name, "value": web.cookies.get(name), "domain": "127.0.0.1", "path": "/"}
               for name in ("aiccrm_advisor_session", "aiccrm_advisor_csrf")]
    assert all(c["value"] for c in cookies), web.cookies
    client.close()
    for item in reversed(patches):
        item.stop()
    return app, cookies, (engine, engine2)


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


def main():
    tmp = tempfile.TemporaryDirectory()
    app, cookies, engines = seed(tmp.name)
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
                    page.goto(BASE + "/panel", wait_until="networkidle")
                    page.wait_for_selector("#bottomNav button")
                    for key in PAGES:
                        page.evaluate("k => window.go(k)", key)
                        page.wait_for_timeout(400)
                        page.wait_for_function("""k => {
                          const p = document.getElementById('page-' + k);
                          if (!p) return true;
                          const s = p.querySelector(':scope > .request-state:not([hidden])');
                          return !s || s.getAttribute('role') === 'alert';
                        }""", arg=key, timeout=15000)
                        page.wait_for_timeout(250)
                        page.screenshot(path=str(OUT / f"{width}-{key}.png"), full_page=False)
                        result = page.evaluate(OVERFLOW_JS)
                        nav = page.evaluate("""() => [...document.querySelectorAll('.bottom-nav button')]
                            .map(b => ({h: Math.round(b.getBoundingClientRect().height),
                                        w: Math.round(b.getBoundingClientRect().width)}))""")
                        label = f"{width}px {key}"
                        check(f"{label} no page overflow", result["docOverflow"] <= 0,
                              f"overflow={result['docOverflow']} offenders={result['offenders'][:3]}")
                        cards = page.evaluate("""() => [...document.querySelectorAll('.page.active .card')]
                            .map(c => ({title: (c.querySelector('h2')?.textContent || '').trim().slice(0, 30),
                                        extra: c.scrollWidth - c.clientWidth}))
                            .filter(x => x.extra > 1)""")
                        check(f"{label} cards scroll-free", not cards, str(cards[:3]))
                        if width == 390:
                            check(f"{label} no clipped elements", not result["offenders"],
                                  str(result["offenders"][:3]))
                    check(f"{width}px bottom-nav tap targets", bool(nav) and all(n["h"] >= 44 for n in nav),
                          str(nav))
                    nav_labels = page.evaluate("""() => [...document.querySelectorAll('.bottom-nav button')]
                        .map(b => ({label: b.textContent.trim(), wrapped: b.scrollWidth > b.clientWidth + 1}))""")
                    check(f"{width}px bottom-nav labels fit one line",
                          bool(nav_labels) and not any(item["wrapped"] for item in nav_labels), str(nav_labels))
                    top = page.evaluate("""() => {
                      const bar = document.querySelector('.topbar').getBoundingClientRect();
                      return [...document.querySelectorAll('.topbar > *')].map(el => {
                        const r = el.getBoundingClientRect();
                        return {part: el.className || el.id, right: Math.round(r.right),
                                left: Math.round(r.left), visible: r.right <= bar.right + 1 && r.left >= bar.left - 1};
                      });
                    }""")
                    check(f"{width}px topbar children visible", all(item["visible"] for item in top), str(top))
                    sale_notice = page.evaluate("""() => document.querySelector('#page-notifications')
                        ?.textContent.includes('تخصیص فایل فروش') || false""")
                    check(f"{width}px sale notification label", sale_notice)
                    check(f"{width}px no JS errors", not errors, str(errors[:2]))
                    ctx.close()
            finally:
                browser.close()
    finally:
        server.should_exit = True
        time.sleep(.3)
        for engine in engines:
            engine.dispose()
        try:
            tmp.cleanup()
        except PermissionError:
            pass
    print("PROBLEMS:", PROBLEMS if PROBLEMS else "none")
    return 1 if PROBLEMS else 0


if __name__ == "__main__":
    sys.exit(main())

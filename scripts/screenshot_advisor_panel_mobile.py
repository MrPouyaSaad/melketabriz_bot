# -*- coding: utf-8 -*-
"""Mobile audit harness for the advisor CRM panel.

Seeds one assigned customer (sale + visit + needs), logs in through the real
auth endpoint, then walks every advisor page at phone widths with Playwright,
screenshots each page and reports horizontal overflow / clipped controls.
"""
import os
import re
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
        "first_name": "رضا", "last_name": "محمدی", "mobile": "09120000000",
        "username": "advisor1", "keycloak_subject": subject, "status": "active",
        "created_by_subject": subject, "created_at": 1700000000, "updated_at": 1700000000,
    })

    chat_path = Path(tmp) / "chat.sqlite3"
    store = ChatStore(chat_path)
    migrate(store.path, target=len(MIGRATIONS))
    contact_key = Fernet.generate_key().decode()
    patches = [
        __import__("unittest.mock", fromlist=["patch"]).patch.object(
            chat_routes, "store", return_value=store),
        __import__("unittest.mock", fromlist=["patch"]).patch.object(
            chat_routes, "AI_CHAT_CONTACT_ENCRYPTION_KEY", contact_key),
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
    _db0 = sqlite3.connect(chat_path)
    conversation_id, customer_id = _db0.execute(
        "SELECT c.id, c.customer_id FROM chat_conversations c "
        "JOIN chat_central_sale_requests s ON s.conversation_id=c.id WHERE s.id=?",
        (sale["id"],)).fetchone()
    _db0.close()

    # A second advisor in the SAME ARM tenant (owner 8) with their own sale:
    # advisor1 must never see this sale or this customer.
    client2 = TestClient(chat_app, headers={"X-AI-Chat": "1"})
    client2.get("/ai-chat/session")
    token2 = client2.cookies.get("advisor24_org_chat_session")
    assert client2.post("/ai-chat/contact", json={"name": "مشتری دوم", "mobile": "09121112233"}).status_code == 200
    for purpose in ("advisor_share", "phone_contact", "viewing"):
        assert client2.post("/ai-chat/organization/consent", json={
            "purpose": purpose, "version": "melketabriz-visit-v1", "grant": True}).status_code == 200
    crm.save_needs(token2, {"transaction": "buy", "budget_max": 12_000_000_000,
                            "property_type": "house"},
                   {"flow_answers": {"motivation": "خرید ویلا"}, "contact_method": "chat"})
    sale2 = crm.save_sale_request(token2, {
        "sell_property_type": "villa", "sell_property_label": "ویلای دوبلکس ائل‌گلی",
        "sell_area_names": ["ائل گلی"], "sell_price_min": 9_000_000_000,
        "sell_price_max": 9_000_000_000, "sell_specs": "۲۶۰ متر، چهار خواب، استخر",
        "sell_timing": "تا سه ماه آینده", "source_path": "sell"})
    crm.assign_sale(sale2["id"], 8, 11)
    client2.close()

    # One assigned visit with purchase timing in its outbox requirements.
    db = sqlite3.connect(chat_path)
    visit_id = "v" + secrets.token_hex(15)
    db.execute("INSERT INTO chat_property_cards(workspace,conversation_id,property_code,card_json,sent_at) VALUES(?,?,?,?,?)",
               ("org:melketabriz", conversation_id, "123456789",
                '{"code":"123456789","title":"آپارتمان ۱۲۵ متری رشدیه","area_name":"رشدیه","price":4500000000,"images":[],"rooms":2,"space":125}',
                time.time()))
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
        "AI_CHAT_CONTACT_ENCRYPTION_KEY": contact_key,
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
    from ai_chat.core.ai_chat_crm_advisor_work import AdvisorWorkRepository
    AdvisorWorkRepository(engine2).create_note(subject, {
        "kind": "call_result", "customer_ref": customer_id,
        "body": "تماس گرفته شد؛ مشتری برای بازدید آخر هفته هماهنگ است.",
        "next_followup_at": int(time.time()) + 86400}, int(time.time()))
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
    meta = {"customer_id": customer_id, "sale_id": sale["id"], "other_sale_id": sale2["id"],
            "property_code": "123456789", "other_customer_name": "مشتری دوم", "other_property": "ویلای دوبلکس ائل‌گلی"}
    return app, cookies, (engine, engine2), meta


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
    app, cookies, engines, meta = seed(tmp.name)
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
                    # Advisor sees only their own assigned sale (same-tenant isolation).
                    sales = page.evaluate("""async () => {
                      const r = await fetch('/api/advisor/sections/sales', {cache:'no-store'});
                      return await r.json();
                    }""")
                    check(f"{width}px sales scoped to advisor",
                          sales.get('ok') and len(sales.get('items', [])) == 1
                          and sales['items'][0].get('sale_id') == meta['sale_id'],
                          str([i.get('sale_id') for i in sales.get('items', [])]))
                    visible = page.evaluate("""() => [...document.querySelectorAll('.page')]
                        .map(p => p.textContent).join(' ')""")
                    raw_leaks = [label for label, value in (
                        ('customer_id', meta['customer_id']), ('sale_id', meta['sale_id']),
                        ('other_sale_id', meta['other_sale_id']), ('SELL-', 'SELL-'),
                        ('property_code', meta['property_code']),
                        ('other_customer', meta['other_customer_name']),
                        ('other_property', meta['other_property']))
                        if value and value in visible]
                    check(f"{width}px no raw ids or foreign sales in advisor pages",
                          not raw_leaks, str(raw_leaks))
                    check(f"{width}px customer name is readable", 'مشتری نمونه' in visible)
                    if width == 390:
                        # Customer profile view
                        page.evaluate("window.go('customers')")
                        page.wait_for_selector('#list-customers .customer-card')
                        page.click('#list-customers .customer-card')
                        page.wait_for_selector('#list-customers .profile-hero')
                        page.wait_for_timeout(300)
                        page.screenshot(path=str(OUT / f"{width}-customer-profile.png"), full_page=False)
                        prof = page.evaluate(OVERFLOW_JS)
                        check(f"{width}px customer profile no overflow", prof["docOverflow"] <= 0, str(prof["offenders"][:3]))
                        prof_text = page.evaluate("() => document.querySelector('#list-customers').textContent")
                        check(f"{width}px customer profile readable",
                              'مشتری نمونه' in prof_text and 'آپارتمان ۱۲۵ متری رشدیه' in prof_text
                              and meta['customer_id'] not in prof_text and '123456789' not in prof_text)
                        # Visit result modal
                        page.evaluate("window.go('dashboard')")
                        page.wait_for_selector('#dashPriority .btn.primary')
                        page.click('#dashPriority .btn.primary')
                        page.wait_for_selector('#modal:not([hidden]) #visitResultForm')
                        page.wait_for_timeout(250)
                        page.screenshot(path=str(OUT / f"{width}-visit-result-modal.png"), full_page=False)
                        box = page.evaluate("""() => { const r = document.querySelector('#modal .sheet').getBoundingClientRect();
                            return {left: Math.round(r.left), right: Math.round(r.right), top: Math.round(r.top),
                                    bottom: Math.round(r.bottom), w: innerWidth, h: innerHeight}; }""")
                        check(f"{width}px visit result modal fits viewport",
                              box["left"] >= -1 and box["right"] <= box["w"] + 1 and box["bottom"] <= box["h"] + 1, str(box))
                        page.keyboard.press('Escape')
                        page.wait_for_selector('#modal[hidden]', state='attached')
                        # New note modal
                        page.evaluate("window.go('tasks')")
                        page.wait_for_selector('#newNoteBtn')
                        page.wait_for_timeout(200)
                        page.click('#newNoteBtn')
                        page.wait_for_selector('#modal:not([hidden]) #noteForm')
                        page.wait_for_timeout(200)
                        page.screenshot(path=str(OUT / f"{width}-note-modal.png"), full_page=False)
                        note_options = page.evaluate("() => [...document.querySelectorAll('#noteCustomer option')].map(o => o.textContent)")
                        check(f"{width}px note modal lists readable customers",
                              'مشتری نمونه' in note_options and not any(meta['customer_id'] in o for o in note_options),
                              str(note_options))
                        page.keyboard.press('Escape')
                        page.wait_for_selector('#modal[hidden]', state='attached')
                        # Menu sheet with all sections
                        page.click('#menuBtn')
                        page.wait_for_selector('#menuSheet:not([hidden])')
                        page.wait_for_timeout(200)
                        page.screenshot(path=str(OUT / f"{width}-menu-sheet.png"), full_page=False)
                        menu_items = page.evaluate("() => document.querySelectorAll('#menuSheet .menu-item').length")
                        check(f"{width}px menu sheet lists all sections", menu_items == len(PAGES), str(menu_items))
                        page.keyboard.press('Escape')
                        page.wait_for_timeout(150)
                        # Jalali date-time picker inside the visit-result modal
                        page.evaluate("window.go('dashboard')")
                        page.wait_for_selector('#dashPriority .btn.primary')
                        page.click('#dashPriority .btn.primary')
                        page.wait_for_selector('#modal:not([hidden]) #visitResultForm')
                        native_dates = page.evaluate("() => document.querySelectorAll('#modal input[type=datetime-local], #modal input[type=date]').length")
                        check(f"{width}px no native Gregorian date inputs in modal", native_dates == 0, str(native_dates))
                        page.click('#visitResultForm [data-jp-toggle]')
                        page.wait_for_selector('#visitResultForm [data-jp-panel]:not([hidden])')
                        page.wait_for_timeout(200)
                        jp = page.evaluate("""() => {
                          const p = document.querySelector('#visitResultForm [data-jp-panel]');
                          return {title: p.querySelector('.jp-title')?.textContent || '',
                                  text: p.textContent || '',
                                  days: p.querySelectorAll('[data-jp-day]').length,
                                  weekdays: [...p.querySelectorAll('.jp-week span')].map(x => x.textContent),
                                  hours: p.querySelectorAll('[data-jp-hour] option').length,
                                  mins: p.querySelectorAll('[data-jp-min] option').length,
                                  overflow: p.scrollWidth - p.clientWidth};
                        }""")
                        check(f"{width}px jalali picker shows Persian month and year",
                              any(m in jp['title'] for m in ('فروردین', 'اردیبهشت', 'خرداد', 'تیر', 'مرداد', 'شهریور', 'مهر', 'آبان', 'آذر', 'دی', 'بهمن', 'اسفند'))
                              and '۱۴۰' in jp['title'], jp['title'])
                        check(f"{width}px jalali picker uses Persian digits only",
                              not re.search(r'[0-9]', jp['text']), jp['text'][:80])
                        check(f"{width}px jalali picker grid valid",
                              29 <= jp['days'] <= 31 and jp['weekdays'] == ['ش', 'ی', 'د', 'س', 'چ', 'پ', 'ج']
                              and jp['hours'] == 24 and jp['mins'] == 12 and jp['overflow'] <= 1,
                              str({k: jp[k] for k in ('days', 'weekdays', 'hours', 'mins', 'overflow')}))
                        page.screenshot(path=str(OUT / f"{width}-jalali-picker.png"), full_page=False)
                        page.click('#visitResultForm [data-jp-day="15"]')
                        page.select_option('#visitResultForm [data-jp-hour]', '10')
                        page.select_option('#visitResultForm [data-jp-min]', '30')
                        page.click('#visitResultForm [data-jp-ok]')
                        picked = page.evaluate("""() => ({
                          value: Number(document.getElementById('vrNext').value || 0),
                          text: document.querySelector('#visitResultForm [data-jp-text]')?.textContent || '',
                          panelHidden: document.querySelector('#visitResultForm [data-jp-panel]').hidden,
                          hasValue: document.querySelector('#visitResultForm [data-jp]').classList.contains('has-value')})""")
                        check(f"{width}px jalali picker commits a timestamp",
                              picked['value'] > 1_700_000_000 and picked['panelHidden'] and picked['hasValue']
                              and '۱۵' in picked['text'] and '۱۰:۳۰' in picked['text'] and not re.search(r'[0-9]', picked['text']),
                              str(picked))
                        page.keyboard.press('Escape')
                        page.wait_for_selector('#modal[hidden]', state='attached')
                        today_label = page.evaluate("() => document.getElementById('todayLabel')?.textContent || ''")
                        check(f"{width}px header date is Jalali",
                              '۱۴۰' in today_label and not re.search(r'[0-9]', today_label), today_label)
                    check(f"{width}px no JS errors", not errors, str(errors[:2]))
                    # Light theme
                    page.evaluate("window.go('dashboard')")
                    page.wait_for_timeout(300)
                    page.click('#themeBtn')
                    page.wait_for_timeout(250)
                    light = page.evaluate("""() => {
                      const cs = getComputedStyle(document.body);
                      const hero = document.querySelector('.hero-hi');
                      return {theme: document.documentElement.dataset.theme,
                              bg: cs.backgroundColor,
                              fg: hero ? getComputedStyle(hero).color : cs.color,
                              meta: document.querySelector('meta[name=theme-color]')?.content || '',
                              scheme: document.documentElement.style.colorScheme};
                    }""")
                    def _rgb(v):
                        nums = [int(x) for x in re.findall(r'\d+', v)[:3]]
                        return nums or [0, 0, 0]
                    bg, fg = _rgb(light['bg']), _rgb(light['fg'])
                    check(f"{width}px light theme applied",
                          light['theme'] == 'light' and min(bg) >= 200 and sum(fg) <= 260
                          and light['meta'] == '#F2F4F8' and light['scheme'] == 'light', str(light))
                    page.screenshot(path=str(OUT / f"{width}-light-dashboard.png"), full_page=False)
                    for key in ["sales", "visits", "customers", "tasks", "report", "profile"]:
                        page.evaluate("k => window.go(k)", key)
                        page.wait_for_timeout(450)
                        if width == 390:
                            page.screenshot(path=str(OUT / f"{width}-light-{key}.png"), full_page=False)
                        res = page.evaluate(OVERFLOW_JS)
                        check(f"{width}px light {key} no page overflow", res["docOverflow"] <= 0,
                              f"overflow={res['docOverflow']} offenders={res['offenders'][:3]}")
                    profile_switch = page.evaluate("""() => {
                      const t = document.getElementById('themeToggle');
                      return t ? {checked: t.getAttribute('aria-checked'), label: document.getElementById('themeToggleLabel')?.textContent || ''} : null;
                    }""")
                    check(f"{width}px profile theme switch reflects light theme",
                          bool(profile_switch) and profile_switch['checked'] == 'true' and profile_switch['label'] == 'تم روشن',
                          str(profile_switch))
                    page.reload(wait_until="networkidle")
                    page.wait_for_selector("#bottomNav button")
                    persisted = page.evaluate("() => document.documentElement.dataset.theme")
                    check(f"{width}px light theme persists after reload", persisted == 'light', persisted)
                    page.click('#themeBtn')
                    page.wait_for_timeout(200)
                    back = page.evaluate("() => document.documentElement.dataset.theme")
                    check(f"{width}px theme toggles back to dark", back == 'dark', back)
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

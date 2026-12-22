# -*- coding: utf-8 -*-
"""Mobile audit harness for the manager CRM panel.

Seeds a manager, two advisors sharing one ARM office id, assigned and
unassigned sales/visits/customers, then walks every manager page at phone
widths with Playwright: screenshots, horizontal overflow, clipped controls,
raw-id leaks, Jalali date filter, assignment flow, sale stage save, light
theme and JS errors.
"""
import os
import re
import secrets
import sqlite3
import sys
import tempfile
import threading
import time
from pathlib import Path

os.environ.setdefault("ADVISOR24_CENTRAL_CHAT_ENABLED", "1")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import uvicorn
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from playwright.sync_api import sync_playwright
from sqlalchemy import create_engine

from ai_chat.core.ai_chat_crm_accounts import AccountRepository, subject_for
from ai_chat.core.ai_chat_crm_advisors import AdvisorRepository
from ai_chat.core.ai_chat_crm_auth import AuthRepository
from ai_chat.core.ai_chat_crm_data import CRMData
from ai_chat.core.ai_chat_schema import MIGRATIONS, migrate
from ai_chat.core.ai_chat_store import ChatStore
from ai_chat.web import ai_chat_routes as chat_routes
from ai_chat.web.ai_chat_app import app as chat_app
from ai_chat.web.ai_chat_crm_auth_app import create_app
from core.central_customer import CentralCRM

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / ".ui-work" / "manager-panel-mobile"
OUT.mkdir(parents=True, exist_ok=True)
PORT = 18098
BASE = f"http://127.0.0.1:{PORT}"
PROBLEMS = []
PAGES = ["overview", "notifications", "customers", "conversations", "demands", "sales",
         "visits", "advisors", "tasks", "ads", "campaigns", "reports", "settings"]


def check(label, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + label + (f" — {detail}" if detail else ""), flush=True)
    if not ok:
        PROBLEMS.append(f"{label}: {detail}")


def _contact(client, name, mobile, store, crm, needs):
    client.get("/ai-chat/session")
    token = client.cookies.get("advisor24_org_chat_session")
    assert client.post("/ai-chat/contact", json={"name": name, "mobile": mobile}).status_code == 200
    for purpose in ("advisor_share", "phone_contact", "viewing"):
        assert client.post("/ai-chat/organization/consent", json={
            "purpose": purpose, "version": "melketabriz-visit-v1", "grant": True}).status_code == 200
    crm.save_needs(token, needs, {"flow_answers": {"motivation": "خرید مسکن"}, "contact_method": "chat"})
    return token


def seed(tmp):
    engine = create_engine("sqlite:///" + str(Path(tmp) / "auth.sqlite3"))
    auth = AuthRepository(engine)
    accounts = AccountRepository(engine, auth)
    mgr_acct, _ = accounts.create_with_password(
        username="manager1", password="ManagerPass123!", role="AI_CHAT_CRM_MANAGER", now=1700000000)
    mgr_subject = subject_for(int(mgr_acct["id"]))
    arepo = AdvisorRepository(engine)
    adv1 = arepo.create({
        "first_name": "رضا", "last_name": "محمدی", "mobile": "09120000001",
        "username": "09120000001", "keycloak_subject": "crm:3", "status": "active",
        "created_by_subject": mgr_subject, "created_at": 1700000000, "updated_at": 1700000000,
    })
    arepo.create({
        "first_name": "فاطمه", "last_name": "سیفی زاده", "mobile": "09120000002",
        "username": "09120000002", "keycloak_subject": "crm:4", "status": "active",
        "created_by_subject": mgr_subject, "created_at": 1700000000, "updated_at": 1700000000,
    })

    chat_path = Path(tmp) / "chat.sqlite3"
    store = ChatStore(chat_path)
    migrate(store.path, target=len(MIGRATIONS))
    contact_key = Fernet.generate_key().decode()
    from unittest.mock import patch
    patches = [
        patch.object(chat_routes, "store", return_value=store),
        patch.object(chat_routes, "AI_CHAT_CONTACT_ENCRYPTION_KEY", contact_key),
        patch.object(chat_routes, "AI_CHAT_CONTACT_INDEX_KEY", secrets.token_urlsafe(32)),
        patch.object(chat_app.state, "ai_chat_public_owner", lambda row: True, create=True),
        patch.dict(os.environ, {"ADVISOR24_CENTRAL_CHAT_ENABLED": "1", "AI_CHAT_SCRIPTED_FLOW_ENABLED": "0"}),
    ]
    for item in patches:
        item.start()
    crm = CentralCRM(store)
    client1 = TestClient(chat_app, headers={"X-AI-Chat": "1"})
    token1 = _contact(client1, "مشتری نمونه", "09121234567", store, crm,
                      {"transaction": "buy", "budget_max": 5_000_000_000, "property_type": "apartment"})
    sale1 = crm.save_sale_request(token1, {
        "sell_property_type": "apartment", "sell_property_label": "آپارتمان مسکونی",
        "sell_area_names": ["رشدیه"], "sell_price_min": 4_500_000_000,
        "sell_price_max": 4_500_000_000, "sell_specs": "۱۲۵ متر، دو خواب، ساخت ۱۳۹۸، پارکینگ",
        "sell_timing": "هرچه زودتر", "source_path": "sell"})
    crm.assign_sale(sale1["id"], 2, 2)
    db = sqlite3.connect(chat_path)
    conversation1, customer1 = db.execute(
        "SELECT c.id, c.customer_id FROM chat_conversations c "
        "JOIN chat_central_sale_requests s ON s.conversation_id=c.id WHERE s.id=?",
        (sale1["id"],)).fetchone()
    db.close()

    client2 = TestClient(chat_app, headers={"X-AI-Chat": "1"})
    token2 = _contact(client2, "مشتری دوم", "09121112233", store, crm,
                      {"transaction": "buy", "budget_max": 12_000_000_000, "property_type": "house"})
    sale2 = crm.save_sale_request(token2, {
        "sell_property_type": "villa", "sell_property_label": "ویلای دوبلکس ائل‌گلی",
        "sell_area_names": ["ائل گلی"], "sell_price_min": 9_000_000_000,
        "sell_price_max": 9_000_000_000, "sell_specs": "۲۶۰ متر، چهار خواب، استخر",
        "sell_timing": "تا سه ماه آینده", "source_path": "sell"})
    db = sqlite3.connect(chat_path)
    conversation2, customer2 = db.execute(
        "SELECT c.id, c.customer_id FROM chat_conversations c "
        "JOIN chat_central_sale_requests s ON s.conversation_id=c.id WHERE s.id=?",
        (sale2["id"],)).fetchone()
    db.close()

    db = sqlite3.connect(chat_path)
    now = time.time()
    visit1 = "v" + secrets.token_hex(15)
    db.execute("INSERT INTO chat_property_cards(workspace,conversation_id,property_code,card_json,sent_at) VALUES(?,?,?,?,?)",
               ("org:melketabriz", conversation1, "123456789",
                '{"code":"123456789","title":"آپارتمان ۱۲۵ متری رشدیه","area_name":"رشدیه","price":4500000000,"images":[],"rooms":2,"space":125}', now))
    db.execute("INSERT INTO chat_central_visits(id,workspace,conversation_id,customer_id,property_code,status,advisor_tenant_id,created_at) VALUES(?,?,?,?,?,?,?,?)",
               (visit1, "org:melketabriz", conversation1, customer1, "123456789", "assigned", 2, now))
    db.execute("INSERT INTO chat_central_visit_outbox(visit_id,requirements,status,attempts,next_attempt_at,updated_at,reporter_route) VALUES(?,?,?,?,?,?,?)",
               (visit1, '{"purchase_timing":"تا یک ماه آینده","visit_note":"مشتری علاقه دارد"}', "sent", 1, 0, now, "central"))
    db.execute("INSERT INTO chat_central_assignments(visit_id,owner_id,advisor_tenant_id,created_at) VALUES(?,?,?,?)",
               (visit1, 2, 2, now))
    visit2 = "v" + secrets.token_hex(15)
    db.execute("INSERT INTO chat_property_cards(workspace,conversation_id,property_code,card_json,sent_at) VALUES(?,?,?,?,?)",
               ("org:melketabriz", conversation2, "987654321",
                '{"code":"987654321","title":"ویلای ائل‌گلی","area_name":"ائل گلی","price":9000000000,"images":[],"rooms":4,"space":260}', now))
    db.execute("INSERT INTO chat_central_visits(id,workspace,conversation_id,customer_id,property_code,status,advisor_tenant_id,created_at) VALUES(?,?,?,?,?,?,?,?)",
               (visit2, "org:melketabriz", conversation2, customer2, "987654321", "pending_assignment", None, now))
    db.commit()
    db.close()
    client1.close()
    client2.close()

    env = {
        "BOT_ENVIRONMENT": "test",
        "AI_CHAT_CONTACT_ENCRYPTION_KEY": contact_key,
        "AI_CHAT_CRM_TOKEN_ENCRYPTION_KEY": Fernet.generate_key().decode(),
        "AI_CHAT_DB_PATH": str(chat_path),
        "AI_CHAT_CRM_MANAGER_OIDC_ISSUER": "https://idp.example/realms/advisor24-ai-chat-crm",
        "AI_CHAT_CRM_MANAGER_OIDC_CLIENT_ID": "advisor24-ai-chat-crm-manager",
        "AI_CHAT_CRM_MANAGER_OIDC_CLIENT_SECRET": "dummy",
        "AI_CHAT_CRM_MANAGER_OIDC_REDIRECT_URI": "https://axis-m4.advisor24.ir/auth/callback",
    }
    engine2 = create_engine("sqlite:///" + str(Path(tmp) / "auth.sqlite3"))
    data = CRMData(engine2, env=env)
    # Both advisors share one ARM office id (like production).
    data.link_owner("advisor", "crm:3", 2, 1700000000, arm_tenant_id=2)
    data.link_owner("advisor", "crm:4", 2, 1700000000, arm_tenant_id=2)
    data.assign_customer(customer1, "crm:3", "09120000001", "manager1", 1700000005)
    data.record_assignment("sale", sale1["id"], "crm:3", "09120000001", "manager1", "assign", 1700000005)
    data.record_assignment("visit", visit1, "crm:3", "09120000001", "manager1", "assign", 1700000005)
    from ai_chat.core.ai_chat_crm_advisor_work import AdvisorWorkRepository
    work = AdvisorWorkRepository(engine2)
    result_note = work.create_note("crm:3", {
        "kind": "visit_result", "customer_ref": customer1,
        "body": "[visit] [id:%s] مشتری ملک را پسندید — قرار شد هفته آینده دوباره بازدید شود." % visit1,
        "next_followup_at": int(time.time()) + 86400}, int(time.time()))
    work.create_note("crm:3", {
        "kind": "followup", "customer_ref": customer1,
        "body": "[call] پیگیری تلفنی انجام شد.", "next_followup_at": int(time.time()) + 2 * 86400}, int(time.time()))
    from ai_chat.core.ai_chat_crm_reporter import notify_visit_result
    notify_visit_result(engine2, now=int(time.time()), note_id=result_note["id"])
    app = create_app("manager", repository=AuthRepository(engine2), accounts=accounts, env=env)
    web = TestClient(app, base_url="http://axis-m4.advisor24.ir")
    login = web.post("/api/auth/login", json={"username": "manager1", "password": "ManagerPass123!"})
    assert login.status_code == 200, login.text
    cookies = [{"name": name, "value": value, "domain": "127.0.0.1", "path": "/"}
               for name, value in web.cookies.items()]
    assert any("session" in c["name"] for c in cookies), web.cookies
    for item in reversed(patches):
        item.stop()
    meta = {"customer_id": customer1, "customer2_id": customer2, "sale_id": sale1["id"],
            "sale2_id": sale2["id"], "conversation_id": conversation1, "visit_id": visit1,
            "visit2_id": visit2, "property_code": "123456789", "other_code": "987654321",
            "advisor_name": "رضا محمدی", "advisor2_name": "فاطمه سیفی زاده"}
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
                        page.wait_for_timeout(300)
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
                    check(f"{width}px bottom-nav tap targets", bool(nav) and all(n["h"] >= 44 for n in nav), str(nav))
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

                    # Manager sees all sales with friendly names (no SELL- code).
                    sales = page.evaluate("""async () => {
                      const r = await fetch('/api/manager/sections/sales', {cache:'no-store'});
                      return await r.json();
                    }""")
                    ids = {i.get("sale_id") for i in sales.get("items", [])}
                    check(f"{width}px manager sees all sales with advisor names",
                          sales.get("ok") and {meta["sale_id"], meta["sale2_id"]} <= ids
                          and all(i.get("property_label") and i.get("stage_fa") for i in sales.get("items", [])),
                          str([(i.get("sale_id"), (i.get("advisor") or {}).get("name")) for i in sales.get("items", [])]))

                    visible = page.evaluate("""() => [...document.querySelectorAll('.page')]
                        .map(p => p.textContent).join(' ')""")
                    raw_leaks = [label for label, value in (
                        ('customer_id', meta['customer_id']), ('sale_id', meta['sale_id']),
                        ('sale2_id', meta['sale2_id']), ('conversation_id', meta['conversation_id']),
                        ('visit_id', meta['visit_id']), ('SELL-', 'SELL-'),
                        ('property_code', meta['property_code']), ('other_code', meta['other_code']))
                        if value and value in visible]
                    check(f"{width}px no raw ids or codes in manager pages", not raw_leaks, str(raw_leaks))
                    check(f"{width}px readable data present",
                          'مشتری نمونه' in visible and 'آپارتمان ۱۲۵ متری رشدیه' in visible
                          and meta['advisor_name'] in visible and 'آپارتمان مسکونی' in visible)

                    if width == 390:
                        # Customer profile view
                        page.evaluate("window.go('customers')")
                        page.wait_for_selector('#list-customers .customer-card')
                        page.click('#list-customers .customer-card')
                        page.wait_for_selector('#list-customers .profile-hero')
                        page.wait_for_timeout(350)
                        page.screenshot(path=str(OUT / f"{width}-customer-profile.png"), full_page=False)
                        prof = page.evaluate(OVERFLOW_JS)
                        check(f"{width}px customer profile no overflow", prof["docOverflow"] <= 0, str(prof["offenders"][:3]))
                        prof_text = page.evaluate("() => document.querySelector('#list-customers').textContent")
                        check(f"{width}px customer profile readable",
                              'مشتری نمونه' in prof_text and 'آپارتمان ۱۲۵ متری رشدیه' in prof_text
                              and meta['customer_id'] not in prof_text and '123456789' not in prof_text)
                        # Back to list
                        page.evaluate("window.go('customers')")
                        page.wait_for_selector('#list-customers .customer-card')
                        page.wait_for_timeout(250)

                        # Visit card + Jalali date filter on visits page
                        page.evaluate("window.go('visits')")
                        page.wait_for_selector('#list-visits .item-card')
                        page.wait_for_timeout(300)
                        native_dates = page.evaluate("() => document.querySelectorAll('input[type=date], input[type=datetime-local]').length")
                        check(f"{width}px no native Gregorian date inputs", native_dates == 0, str(native_dates))
                        page.click('#visitDateWrap [data-jp-toggle]')
                        page.wait_for_selector('#visitDateWrap [data-jp-panel]:not([hidden])')
                        page.wait_for_timeout(200)
                        jp = page.evaluate("""() => {
                          const p = document.querySelector('#visitDateWrap [data-jp-panel]');
                          return {title: p.querySelector('.jp-title')?.textContent || '',
                                  text: p.textContent || '',
                                  days: p.querySelectorAll('[data-jp-day]').length,
                                  weekdays: [...p.querySelectorAll('.jp-week span')].map(x => x.textContent),
                                  hours: p.querySelectorAll('[data-jp-hour] option').length,
                                  mins: p.querySelectorAll('[data-jp-min] option').length,
                                  overflow: p.scrollWidth - p.clientWidth};
                        }""")
                        check(f"{width}px jalali filter shows Persian month and year",
                              any(m in jp['title'] for m in ('فروردین', 'اردیبهشت', 'خرداد', 'تیر', 'مرداد', 'شهریور', 'مهر', 'آبان', 'آذر', 'دی', 'بهمن', 'اسفند'))
                              and '۱۴۰' in jp['title'], jp['title'])
                        check(f"{width}px jalali filter uses Persian digits only",
                              not re.search(r'[0-9]', jp['text']), jp['text'][:80])
                        check(f"{width}px jalali filter grid valid",
                              29 <= jp['days'] <= 31 and jp['weekdays'] == ['ش', 'ی', 'د', 'س', 'چ', 'پ', 'ج']
                              and jp['hours'] == 24 and jp['mins'] == 12 and jp['overflow'] <= 1,
                              str({k: jp[k] for k in ('days', 'weekdays', 'hours', 'mins', 'overflow')}))
                        page.screenshot(path=str(OUT / f"{width}-jalali-filter.png"), full_page=False)
                        page.click('#visitDateWrap [data-jp-ok]')
                        page.wait_for_timeout(300)
                        picked = page.evaluate("""() => ({
                          value: Number(document.getElementById('visitDate').value || 0),
                          text: document.querySelector('#visitDateWrap [data-jp-text]')?.textContent || '',
                          panelHidden: document.querySelector('#visitDateWrap [data-jp-panel]').hidden,
                          hasValue: document.querySelector('#visitDateWrap [data-jp]').classList.contains('has-value'),
                          cards: document.querySelectorAll('#list-visits .item-card').length})""")
                        check(f"{width}px jalali filter commits and filters",
                              picked['value'] > 1_700_000_000 and picked['panelHidden'] and picked['hasValue']
                              and '۱۴۰' in picked['text'] and picked['cards'] >= 1, str(picked))
                        page.click('#visitDateWrap [data-jp-clear]')
                        page.wait_for_timeout(250)

                        # Assignment flow: assign the pending sale from overview
                        page.evaluate("window.go('overview')")
                        page.wait_for_selector('#dashPriority .item-card')
                        page.wait_for_timeout(300)
                        page.screenshot(path=str(OUT / f"{width}-overview-priority.png"), full_page=False)
                        pending = page.evaluate("""() => ({
                          badge: document.getElementById('dashHeroBadge')?.textContent || '',
                          text: document.getElementById('dashPriority')?.textContent || ''})""")
                        check(f"{width}px overview prioritises pending assignments",
                              'در انتظار تخصیص' in pending['badge'] and 'ویلای دوبلکس ائل‌گلی' in pending['text'],
                              pending['badge'])
                        page.click('#dashPriority .item-card button.btn.primary')
                        page.wait_for_selector('#modal:not([hidden]) #advPickList .pick-item')
                        page.wait_for_timeout(250)
                        page.screenshot(path=str(OUT / f"{width}-assign-modal.png"), full_page=False)
                        box = page.evaluate("""() => { const r = document.querySelector('#modal .sheet').getBoundingClientRect();
                            return {left: Math.round(r.left), right: Math.round(r.right), top: Math.round(r.top),
                                    bottom: Math.round(r.bottom), w: innerWidth, h: innerHeight}; }""")
                        check(f"{width}px assign modal fits viewport",
                              box["left"] >= -1 and box["right"] <= box["w"] + 1 and box["bottom"] <= box["h"] + 1, str(box))
                        pick_text = page.evaluate("() => document.getElementById('advPickList').textContent")
                        check(f"{width}px advisor picker lists readable names",
                              meta['advisor_name'] in pick_text and meta['advisor2_name'] in pick_text, pick_text[:80])
                        page.click('#advPickList .pick-item[data-username="09120000002"]')
                        page.click('#pickConfirm')
                        page.wait_for_selector('#modal[hidden]', state='attached')
                        page.wait_for_timeout(700)
                        after = page.evaluate("""async () => {
                          const r = await fetch('/api/manager/sections/sales', {cache:'no-store'});
                          const d = await r.json();
                          const row = (d.items || []).find(i => i.sale_id === %s);
                          return row ? {advisor: (row.advisor || {}).name || '', assigned: !!row.assigned} : null;
                        }""" % repr(meta["sale2_id"]).replace("'", '"'))
                        check(f"{width}px assigning pending sale moves it to the chosen advisor",
                              bool(after) and after['assigned'] and after['advisor'] == meta['advisor2_name'], str(after))

                        # Sale stage save on sales page
                        page.evaluate("window.go('sales')")
                        page.wait_for_selector('#list-sales .item-card')
                        page.wait_for_timeout(300)
                        selectors = page.evaluate("() => document.querySelectorAll('#list-sales select[data-sale-stage]').length")
                        check(f"{width}px sales page renders stage selectors", selectors >= 2, str(selectors))
                        page.select_option('#list-sales select[data-sale-stage="%s"]' % meta["sale_id"], "contacted")
                        page.click('#list-sales select[data-sale-stage="%s"] + button' % meta["sale_id"])
                        page.wait_for_timeout(700)
                        stage = page.evaluate("""async () => {
                          const r = await fetch('/api/manager/sections/sales', {cache:'no-store'});
                          const d = await r.json();
                          const row = (d.items || []).find(i => i.sale_id === %s);
                          return row ? row.stage_fa : null;
                        }""" % repr(meta["sale_id"]).replace("'", '"'))
                        check(f"{width}px sale stage save persists", stage == 'تماس گرفته شد', str(stage))

                        # Advisors page: create modal opens with clean fields
                        page.evaluate("window.go('advisors')")
                        page.wait_for_selector('#advBody .item-card')
                        page.wait_for_timeout(300)
                        adv_text = page.evaluate("() => document.getElementById('advBody').textContent")
                        check(f"{width}px advisor cards readable",
                              meta['advisor_name'] in adv_text and meta['advisor2_name'] in adv_text
                              and '09120000001' in adv_text, adv_text[:80])
                        page.click('#newAdvisorBtn')
                        page.wait_for_selector('#modal:not([hidden]) #advisorCreateForm')
                        page.wait_for_timeout(200)
                        page.screenshot(path=str(OUT / f"{width}-advisor-modal.png"), full_page=False)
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

                        # Notification seeded for manager
                        page.evaluate("window.go('notifications')")
                        page.wait_for_timeout(500)
                        notif = page.evaluate("() => document.getElementById('list-notifications').textContent")
                        check(f"{width}px manager notification renders", 'نتیجه بازدید' in notif, notif[:60])

                        today_label = page.evaluate("() => document.getElementById('todayLabel')?.textContent || ''")
                        check(f"{width}px header date is Jalali",
                              '۱۴۰' in today_label and not re.search(r'[0-9]', today_label), today_label)

                    check(f"{width}px no JS errors", not errors, str(errors[:2]))

                    # Light theme
                    page.evaluate("window.go('overview')")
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
                    page.screenshot(path=str(OUT / f"{width}-light-overview.png"), full_page=False)
                    for key in ["sales", "visits", "customers", "advisors", "reports", "settings"]:
                        page.evaluate("k => window.go(k)", key)
                        page.wait_for_timeout(500)
                        if width == 390:
                            page.screenshot(path=str(OUT / f"{width}-light-{key}.png"), full_page=False)
                        res = page.evaluate(OVERFLOW_JS)
                        check(f"{width}px light {key} no page overflow", res["docOverflow"] <= 0,
                              f"overflow={res['docOverflow']} offenders={res['offenders'][:3]}")
                    switch = page.evaluate("""() => {
                      const t = document.getElementById('themeToggle');
                      return t ? {checked: t.getAttribute('aria-checked'), label: document.getElementById('themeToggleLabel')?.textContent || ''} : null;
                    }""")
                    check(f"{width}px settings theme switch reflects light theme",
                          bool(switch) and switch['checked'] == 'true' and switch['label'] == 'تم روشن', str(switch))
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

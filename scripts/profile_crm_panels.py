# -*- coding: utf-8 -*-
"""Profile manager / advisor / superadmin CRM panel load and navigation cost.

Runs the three real panel apps against isolated seeded databases, logs in via
the real auth endpoint, and reports network, paint and navigation timings.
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
from unittest.mock import patch

from ai_chat.core.ai_chat_crm_accounts import AccountRepository, subject_for
from ai_chat.core.ai_chat_crm_auth import (
    AuthRepository, ROLE_ADVISOR, ROLE_MANAGER, ROLE_SUPER_ADMIN)
from ai_chat.core.ai_chat_crm_advisors import AdvisorRepository
from ai_chat.core.ai_chat_crm_data import CRMData
from ai_chat.core.ai_chat_crm_reporter import notify_sale_assigned, notify_visit_assigned
from ai_chat.core.ai_chat_schema import MIGRATIONS, migrate
from ai_chat.core.ai_chat_store import ChatStore
from ai_chat.web import ai_chat_routes as chat_routes
from ai_chat.web.ai_chat_app import app as chat_app
from ai_chat.web.ai_chat_crm_auth_app import create_app
from core.central_customer import CentralCRM

PANELS = [
    ("manager", 18101, "axis-m4.advisor24.ir", "manager1", "ManagerPass123!", "aiccrm_manager_session"),
    ("advisor", 18102, "orbit-c9.advisor24.ir", "advisor1", "AdvisorPass123!", "aiccrm_advisor_session"),
    ("superadmin", 18103, "nexus-k7.advisor24.ir", "super1", "SuperPass123!", "aiccrm_superadmin_session"),
]
OBSERVER = """() => {
  window.__long = [];
  new PerformanceObserver(list => {
    for (const e of list.getEntries()) window.__long.push(Math.round(e.duration));
  }).observe({type: 'longtask', buffered: true});
}"""


def seed(tmp):
    engine = create_engine("sqlite:///" + str(Path(tmp) / "auth.sqlite3"))
    auth = AuthRepository(engine)
    accounts = AccountRepository(engine, auth)
    roles = {"manager": ROLE_MANAGER, "advisor": ROLE_ADVISOR, "superadmin": ROLE_SUPER_ADMIN}
    ids = {}
    for name, _port, _host, username, password, _cookie in PANELS:
        account, _ = accounts.create_with_password(
            username=username, password=password, role=roles[name], now=1700000000)
        ids[name] = int(account["id"])
    advisor_subject = subject_for(ids["advisor"])
    AdvisorRepository(engine).create({
        "first_name": "مشاور", "last_name": "نمونه", "mobile": "09120000000",
        "username": "advisor1", "keycloak_subject": advisor_subject, "status": "active",
        "created_by_subject": subject_for(ids["manager"]),
        "created_at": 1700000000, "updated_at": 1700000000,
    })

    chat_path = Path(tmp) / "chat.sqlite3"
    store = ChatStore(chat_path)
    migrate(store.path, target=len(MIGRATIONS))
    patches = [
        patch.object(chat_routes, "store", return_value=store),
        patch.object(chat_routes, "AI_CHAT_CONTACT_ENCRYPTION_KEY", Fernet.generate_key().decode()),
        patch.object(chat_routes, "AI_CHAT_CONTACT_INDEX_KEY", secrets.token_urlsafe(32)),
        patch.object(chat_app.state, "ai_chat_public_owner", lambda row: True, create=True),
        patch.dict(os.environ, {"ADVISOR24_CENTRAL_CHAT_ENABLED": "1", "AI_CHAT_SCRIPTED_FLOW_ENABLED": "0"}),
    ]
    for item in patches:
        item.start()
    client = TestClient(chat_app, headers={"X-AI-Chat": "1"})
    client.get("/ai-chat/session")
    token = client.cookies.get("advisor24_org_chat_session")
    client.post("/ai-chat/contact", json={"name": "مشتری نمونه", "mobile": "09121234567"})
    for purpose in ("advisor_share", "phone_contact", "viewing"):
        client.post("/ai-chat/organization/consent", json={
            "purpose": purpose, "version": "melketabriz-visit-v1", "grant": True})
    crm = CentralCRM(store)
    crm.save_needs(token, {"transaction": "buy", "budget_max": 5_000_000_000},
                   {"flow_answers": {"motivation": "خرید مسکن"}, "contact_method": "chat"})
    sale = crm.save_sale_request(token, {
        "sell_property_type": "apartment", "sell_property_label": "آپارتمان مسکونی",
        "sell_area_names": ["رشدیه"], "sell_price_text": "۴.۵ میلیارد تومان",
        "sell_specs": "۱۲۵ متر، دو خواب، ساخت ۱۳۹۸، پارکینگ", "sell_timing": "هرچه زودتر",
        "source_path": "sell"})
    crm.assign_sale(sale["id"], 7, 11)
    db = sqlite3.connect(chat_path)
    conversation_id, customer_id = db.execute(
        "SELECT id, customer_id FROM chat_conversations WHERE workspace='org:melketabriz'").fetchone()
    visit_id = "v" + secrets.token_hex(15)
    db.execute("INSERT INTO chat_central_visits(id,workspace,conversation_id,customer_id,property_code,status,advisor_tenant_id,created_at) VALUES(?,?,?,?,?,?,?,?)",
               (visit_id, "org:melketabriz", conversation_id, customer_id, "123456789", "assigned", 11, time.time()))
    db.execute("INSERT INTO chat_central_visit_outbox(visit_id,requirements,status,attempts,next_attempt_at,updated_at,reporter_route) VALUES(?,?,?,?,?,?,?)",
               (visit_id, '{"purchase_timing":"تا یک ماه آینده"}', "sent", 1, 0, time.time(), "central"))
    db.execute("INSERT INTO chat_central_assignments(visit_id,owner_id,advisor_tenant_id,created_at) VALUES(?,?,?,?)",
               (visit_id, 7, 11, time.time()))
    db.commit()
    db.close()
    client.close()

    env = {"BOT_ENVIRONMENT": "test", "AI_CHAT_DB_PATH": str(chat_path),
           "AI_CHAT_CRM_TOKEN_ENCRYPTION_KEY": Fernet.generate_key().decode()}
    for name, _port, host, _u, _p, _c in PANELS:
        prefix = "AI_CHAT_CRM_" + name.upper() + "_OIDC_"
        env[prefix + "ISSUER"] = "https://idp.example/realms/advisor24-ai-chat-crm"
        env[prefix + "CLIENT_ID"] = {
            "manager": "advisor24-ai-chat-crm-manager", "advisor": "advisor24-ai-chat-crm-advisor",
            "superadmin": "advisor24-ai-chat-crm-superadmin"}[name]
        env[prefix + "CLIENT_SECRET"] = "dummy"
        env[prefix + "REDIRECT_URI"] = f"https://{host}/auth/callback"
    engine2 = create_engine("sqlite:///" + str(Path(tmp) / "auth.sqlite3"))
    data = CRMData(engine2, env=env)
    data.link_owner("advisor", advisor_subject, 7, 1700000000, arm_tenant_id=11)
    data.assign_customer(customer_id, advisor_subject, "advisor1", "manager", 1700000005)
    notify_sale_assigned(engine2, advisor_subject, sale_id=sale["id"], now=1700000006)
    notify_visit_assigned(engine2, advisor_subject, visit_id=visit_id, now=1700000007)

    apps = {}
    for name, _port, _host, username, password, cookie_name in PANELS:
        repo = AuthRepository(engine2)
        app = create_app(name, repository=repo, accounts=accounts, env=env)
        web = TestClient(app, base_url=f"http://{_host}")
        login = web.post("/api/auth/login", json={"username": username, "password": password})
        assert login.status_code == 200, (name, login.text)
        apps[name] = (app, {c: web.cookies.get(c) for c in
                            (cookie_name, cookie_name.replace("_session", "_csrf"))})
        web.close()
    for item in reversed(patches):
        item.stop()
    return apps, (engine, engine2)


def sample(page, label, start):
    data = page.evaluate("""() => ({
      nav: (performance.getEntriesByType('navigation')[0] || {}),
      paint: performance.getEntriesByType('paint').map(p => ({name:p.name, t:Math.round(p.startTime)})),
      resources: performance.getEntriesByType('resource').map(r => ({
        name: r.name, duration: Math.round(r.duration), size: r.transferSize || 0,
        start: Math.round(r.startTime)})),
      long: window.__long || [],
      icons: document.querySelectorAll('iconify-icon').length,
      renderedIcons: document.querySelectorAll('iconify-icon svg').length
    })""")
    resources = data["resources"]
    external = [r for r in resources if "iconify" in r["name"]]
    print(f"--- {label}")
    print(f"    wall={int((time.monotonic()-start)*1000)}ms "
          f"domContentLoaded={round(data['nav'].get('domContentLoadedEventEnd', 0))}ms "
          f"load={round(data['nav'].get('loadEventEnd', 0))}ms "
          f"paint={data['paint']}")
    print(f"    requests={len(resources)} bytes={sum(r['size'] for r in resources)} "
          f"longtasks={len(data['long'])} maxlong={max(data['long'] or [0])}ms")
    slow = sorted(resources, key=lambda r: r["duration"], reverse=True)[:4]
    for r in slow:
        print(f"    slow {r['duration']:>5}ms {r['size']:>7}B {r['name'].split('/')[-1][:70]}")
    print(f"    iconify_requests={len(external)} iconify_ms={sum(r['duration'] for r in external)} "
          f"icons={data['icons']} rendered_icons={data['renderedIcons']}")


def main():
    tmp = tempfile.TemporaryDirectory()
    apps, engines = seed(tmp.name)
    servers = []
    for name, port, _host, _u, _p, _c in PANELS:
        app, _ = apps[name]
        server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port,
                                               log_level="error", access_log=False))
        threading.Thread(target=server.run, daemon=True).start()
        servers.append(server)
    for _ in range(100):
        if all(server.started for server in servers):
            break
        time.sleep(.05)
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            try:
                for name, port, _host, _u, _p, cookie_name in PANELS:
                    ctx = browser.new_context(viewport={"width": 1280, "height": 900})
                    ctx.add_cookies([{"name": key, "value": value, "domain": "127.0.0.1", "path": "/"}
                                     for key, value in apps[name][1].items()])
                    page = ctx.new_page()
                    page.add_init_script(OBSERVER)
                    start = time.monotonic()
                    page.goto(f"http://127.0.0.1:{port}/panel", wait_until="domcontentloaded")
                    page.wait_for_timeout(2500)
                    sample(page, f"{name} first load", start)
                    start = time.monotonic()
                    page.reload(wait_until="domcontentloaded")
                    page.wait_for_timeout(2000)
                    sample(page, f"{name} reload", start)
                    ctx.close()
            finally:
                browser.close()
    finally:
        for server in servers:
            server.should_exit = True
        time.sleep(.3)
        for engine in engines:
            engine.dispose()
        try:
            tmp.cleanup()
        except PermissionError:
            pass


if __name__ == "__main__":
    main()

# -*- coding: utf-8 -*-
"""Screenshot the AI Chat sell flow end-to-end (menu -> type grid -> region ->
price/specs inputs -> submitted confirmation) in light and dark themes.

Isolated temp store, scripted flow enabled, contact pre-registered through the
real HTTP route. Verifies the sale request + outbox rows land in the database.
"""
import os
import re
import sys
import tempfile
import threading
import time
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault('ADVISOR24_CENTRAL_CHAT_ENABLED', '1')
os.environ['AI_CHAT_SCRIPTED_FLOW_ENABLED'] = '1'

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import secrets
import uvicorn
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from playwright.sync_api import sync_playwright

from ai_chat.web.ai_chat_app import app
from ai_chat.web import ai_chat_routes as routes
from ai_chat.core.ai_chat_store import ChatStore
from ai_chat.core.ai_chat_schema import MIGRATIONS, migrate

OUT = Path('.ui-work/ai-chat-sale')
OUT.mkdir(parents=True, exist_ok=True)
PROBLEMS = []


def check(label, ok, detail=''):
    print(('PASS ' if ok else 'FAIL ') + label + (f' — {detail}' if detail else ''))
    if not ok:
        PROBLEMS.append(f'{label}: {detail}')


CLICK_JS = """(label) => {
  const norm = (s) => (s || '').replace(/[✓+×]/g, '').replace(/\\s+/g, ' ').trim();
  const buttons = [...document.querySelectorAll('button')];
  const btn = buttons.find(b => {
    const lbl = b.querySelector('.flow-choice-label');
    if (lbl) return norm(lbl.textContent) === label;
    const cat = b.querySelector('.region-cat-name');
    if (cat) return norm(cat.firstChild ? cat.firstChild.nodeValue : '') === label;
    return norm(b.textContent) === label;
  });
  if (!btn || btn.disabled) return false;
  btn.click();
  return true;
}"""


def click_choice(page, label, timeout=15000):
    deadline = time.time() + timeout / 1000
    while time.time() < deadline:
        if page.evaluate(CLICK_JS, label):
            return True
        page.wait_for_timeout(200)
    raise AssertionError(f'button not found: {label}')


def wait_text(page, text, timeout=20000):
    page.wait_for_function('(t) => document.body.innerText.includes(t)', arg=text, timeout=timeout)


def wait_idle(page, timeout=20000):
    page.wait_for_function("() => !document.querySelector('.typing')", timeout=timeout)
    page.wait_for_timeout(250)


def main():
    tmp = tempfile.TemporaryDirectory()
    store = ChatStore(Path(tmp.name) / 'chat.sqlite3')
    migrate(store.path, target=len(MIGRATIONS))
    patches = [
        patch.object(routes, 'store', return_value=store),
        patch.object(routes, 'AI_CHAT_CONTACT_ENCRYPTION_KEY', Fernet.generate_key().decode()),
        patch.object(routes, 'AI_CHAT_CONTACT_INDEX_KEY', secrets.token_urlsafe(32)),
        patch.object(app.state, 'ai_chat_public_owner', lambda row: True, create=True),
    ]
    for item in patches:
        item.start()
    # Pre-register the contact through the real route so the chat can start.
    with TestClient(app, headers={'X-AI-Chat': '1'}) as client:
        client.get('/ai-chat/session')
        token = client.cookies.get('advisor24_org_chat_session')
        resp = client.post('/ai-chat/contact', json={'name': 'فروشنده نمونه', 'mobile': '09121230000'})
        assert resp.status_code == 200, resp.text
    server = uvicorn.Server(uvicorn.Config(app, host='127.0.0.1', port=18097,
                                           log_level='error', access_log=False))
    threading.Thread(target=server.run, daemon=True).start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(.05)
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            try:
                ctx = browser.new_context(viewport={'width': 390, 'height': 844})
                ctx.add_cookies([{'name': 'advisor24_org_chat_session', 'value': token,
                                  'domain': '127.0.0.1', 'path': '/'}])
                page = ctx.new_page()
                page.goto('http://127.0.0.1:18097/ai-chat')
                page.wait_for_selector('#theme-toggle', state='attached')
                page.evaluate("() => { const d = document.querySelector('#contact-dialog'); if (d && d.open) d.close(); }")
                wait_text(page, 'می‌خوام فروش انجام بدم')
                page.wait_for_timeout(600)
                page.screenshot(path=str(OUT / '01-menu-light.png'))

                click_choice(page, 'می‌خوام فروش انجام بدم')
                wait_text(page, 'چه ملکی رو برای فروش در نظر داری؟')
                page.wait_for_timeout(600)
                page.screenshot(path=str(OUT / '02-type-grid-light.png'))
                grid = page.evaluate("() => [...document.querySelectorAll('.flow-choice')].map(b => b.textContent.trim())")
                check('12 seller categories rendered', len([g for g in grid if g and g != 'بازگشت']) >= 12, str(grid))

                cols = page.evaluate("() => { const c = [...document.querySelectorAll('.flow-choices')].pop(); return c ? getComputedStyle(c).gridTemplateColumns.split(' ').length : 0; }")
                check('type grid is two columns', cols == 2, str(cols))

                click_choice(page, 'آپارتمان مسکونی')
                wait_text(page, 'چه زمانی برای فروش در نظر داری؟')
                page.wait_for_timeout(500)
                page.screenshot(path=str(OUT / '03-timing-light.png'))
                click_choice(page, 'هرچه زودتر')

                wait_text(page, 'آدرس ملک رو خودت بنویس')
                wait_idle(page)
                page.wait_for_timeout(300)
                page.screenshot(path=str(OUT / '04-address-light.png'))
                page.locator('.code-lookup-input').last.fill('رشدیه، خیابان لاله، کوچه ۵')
                page.locator('.code-lookup-submit').last.click()

                wait_text(page, 'مشخصات ملک رو در یک متن بنویس')
                wait_idle(page)
                page.locator('.code-lookup-input').last.fill('۱۲۵ متر، دو خواب، ساخت ۱۳۹۸، پارکینگ')
                page.wait_for_timeout(300)
                page.screenshot(path=str(OUT / '05-specs-light.png'))
                page.locator('.code-lookup-submit').last.click()

                wait_text(page, 'حدود قیمت مدنظرت چقدر است؟')
                wait_idle(page)
                page.locator('.code-lookup-input').last.fill('4.5 میلیارد')
                page.wait_for_timeout(300)
                page.screenshot(path=str(OUT / '06-price-input-light.png'))
                page.locator('.code-lookup-submit').last.click()

                wait_text(page, 'اطلاعات فایل فروشت ثبت شد')
                page.wait_for_timeout(900)
                page.screenshot(path=str(OUT / '07-submitted-light.png'))
                advisor_btn = page.evaluate("() => [...document.querySelectorAll('.flow-choice')].some(b => b.textContent.includes('درخواست'))")
                check('no advisor request button at the end', not advisor_btn)
                check('sale confirmation shown', True)

                # Dark theme capture of the final state.
                page.evaluate("() => localStorage.setItem('advisor24-ai-chat-theme-v1', 'dark')")
                page.reload()
                page.wait_for_selector('#theme-toggle', state='attached')
                page.wait_for_timeout(900)
                theme = page.locator('html').get_attribute('data-theme')
                check('dark theme applied', theme == 'dark', str(theme))
                wait_text(page, 'اطلاعات فایل فروشت ثبت شد')
                page.screenshot(path=str(OUT / '08-submitted-dark.png'))

                # No horizontal overflow on mobile.
                overflow = page.evaluate("() => document.documentElement.scrollWidth - document.documentElement.clientWidth")
                check('no horizontal overflow', overflow <= 0, f'overflow={overflow}px')
            finally:
                browser.close()
    finally:
        server.should_exit = True
        time.sleep(.3)
        for item in reversed(patches):
            item.stop()
        with store.connect() as db:
            sales = db.execute('SELECT COUNT(*) FROM chat_central_sale_requests').fetchone()[0]
            outbox = db.execute('SELECT status, attempts, reporter_route FROM chat_central_sale_outbox').fetchall()
        check('sale request persisted', sales == 1, f'count={sales}')
        check('outbox queued for ai_chat reporter',
              len(outbox) == 1 and outbox[0][0] == 'pending' and outbox[0][1] == 0 and outbox[0][2] == 'ai_chat',
              str(outbox))
        try:
            tmp.cleanup()
        except PermissionError:
            pass
    print('PROBLEMS:', PROBLEMS if PROBLEMS else 'none')
    return 1 if PROBLEMS else 0


if __name__ == '__main__':
    sys.exit(main())

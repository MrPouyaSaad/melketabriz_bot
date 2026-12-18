# -*- coding: utf-8 -*-
"""Screenshot AI Chat in light/dark at six widths + theme behavior checks.

Reuses the test_ai_chat_ui fixture pattern (FastAPI app on port 8093,
temp store, stub stream). Checks: default light for a new user even
with OS dark, toggle without reload, persistence after reload, and
no horizontal overflow at 320/375/430/tablet/1366/1920.
"""
import asyncio
import os
import sys
import tempfile
import threading
import time
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault('ADVISOR24_CENTRAL_CHAT_ENABLED', '1')

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import uvicorn
from playwright.sync_api import sync_playwright

from ai_chat.web.ai_chat_app import app
from ai_chat.web import ai_chat_routes as routes
from ai_chat.core.ai_chat_store import ChatStore

OUT = Path('.ui-work/ai-chat-theme')
OUT.mkdir(parents=True, exist_ok=True)

SIZES = [(320, 640), (375, 700), (430, 800), (768, 1024), (1366, 768), (1920, 1000)]
KEY = 'advisor24-ai-chat-theme-v1'
PROBLEMS = []


async def fixture(history):
    await asyncio.sleep(.05)
    yield {'mode': 'stream'}
    yield {'text': 'پاسخ آزمایشی دستیار هوشمند ملک تبریز.'}


def dismiss_contact(pg):
    pg.evaluate("() => { const d = document.querySelector('#contact-dialog'); if (d && d.open) d.close(); }")
    pg.evaluate("() => document.querySelector('#contact-dialog')?.style.setProperty('display','none','important')")


def check(label, ok, detail=''):
    print(('PASS ' if ok else 'FAIL ') + label + (f' — {detail}' if detail else ''))
    if not ok:
        PROBLEMS.append(f'{label}: {detail}')


def main():
    tmp = tempfile.TemporaryDirectory()
    store = ChatStore(Path(tmp.name) / 'chat.sqlite3')
    from ai_chat.core.ai_chat_schema import MIGRATIONS, migrate
    migrate(store.path, target=len(MIGRATIONS))
    store_patch = patch.object(routes, 'store', return_value=store)
    provider_patch = patch.object(routes, 'stream_answer', fixture)
    store_patch.start()
    provider_patch.start()
    server = uvicorn.Server(uvicorn.Config(
        app, host='127.0.0.1', port=8093, log_level='error', access_log=False))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(.05)

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            try:
                # --- new user, OS dark => must be light ---
                ctx = browser.new_context(viewport={'width': 375, 'height': 700},
                                          color_scheme='dark')
                page = ctx.new_page()
                page.goto('http://127.0.0.1:8093/ai-chat')
                page.wait_for_selector('#theme-toggle')
                theme = page.locator('html').get_attribute('data-theme')
                check('new user + OS dark => light', theme == 'light', f'data-theme={theme}')
                meta = page.locator('meta[name="theme-color"]').get_attribute('content')
                check('light meta theme-color', meta == '#f2f5f9', meta or '')
                page.wait_for_timeout(1000)
                page.screenshot(path=str(OUT / 'light-mobile.png'))

                # toggle to dark without reload
                dismiss_contact(page)
                page.click('#theme-toggle')
                page.wait_for_timeout(450)
                theme = page.locator('html').get_attribute('data-theme')
                saved = page.evaluate(f"localStorage.getItem('{KEY}')")
                check('toggle => dark + saved', theme == 'dark' and saved == 'dark',
                      f'theme={theme} saved={saved}')
                page.screenshot(path=str(OUT / 'dark-mobile.png'))

                # reload keeps dark
                page.reload()
                page.wait_for_selector('#theme-toggle')
                theme = page.locator('html').get_attribute('data-theme')
                check('after reload stays dark', theme == 'dark', f'data-theme={theme}')

                # toggle back to light
                dismiss_contact(page)
                page.click('#theme-toggle')
                page.wait_for_timeout(450)
                theme = page.locator('html').get_attribute('data-theme')
                check('toggle back => light', theme == 'light', f'data-theme={theme}')
                ctx.close()

                # --- sizes x themes (welcome screen) ---
                for w, h in SIZES:
                    for th in ('light', 'dark'):
                        c = browser.new_context(viewport={'width': w, 'height': h})
                        pg = c.new_page()
                        pg.add_init_script(f"localStorage.setItem('{KEY}', '{th}')")
                        pg.goto('http://127.0.0.1:8093/ai-chat')
                        pg.wait_for_selector('#theme-toggle')
                        dismiss_contact(pg)
                        pg.wait_for_timeout(800)
                        o = pg.evaluate(
                            "() => ({sw: document.documentElement.scrollWidth,"
                            " cw: document.documentElement.clientWidth})")
                        ok = o['sw'] <= o['cw'] + 1
                        check(f'no overflow {w}px {th}', ok,
                              f"sw={o['sw']} cw={o['cw']}")
                        pg.screenshot(path=str(OUT / f'{th}-{w}.png'))
                        c.close()
            finally:
                browser.close()
    finally:
        server.should_exit = True
        thread.join(timeout=10)
        provider_patch.stop()
        store_patch.stop()
        tmp.cleanup()
    print(f'TOTAL=17 PROBLEMS={len(PROBLEMS)}')
    for pr in PROBLEMS:
        print(' -', pr)


if __name__ == '__main__':
    main()

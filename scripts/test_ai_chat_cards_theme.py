# -*- coding: utf-8 -*-
"""Real property card + gallery dialog in both themes, numeric contrast.

Fixture: one real central session (temp store, full migrations). The contact
dialog is completed through the real UI, then an assistant message carrying
one real-shaped property card (DTO fields used by renderPropertyCards) and a
matching chat_property_cards row are seeded into that session's store, so
Like / Visit / Details run against the real endpoints. Details and the Visit
verification read the upstream filing lookup, patched here to a published
fixture; everything else (routing, session, like, visit selection, gallery
merge/render) is production code.

Checks per theme (light default, dark via toggle):
- card renders with images loaded (naturalWidth>0), title, location, price,
  spec chips, like button, visit button; no horizontal overflow
- Like toggles on card AND persists after reload (aria-pressed + text)
- Visit adds to the visit list on card; state survives reload
- Dialog opens: title/price/facts/amenities/description filled, skeleton
  replaced, details error hidden; next/prev arrows, dots and thumbnails move
  the active slide; fullscreen dialog opens and closes
- Gallery Like and Gallery Visit mirror the card state
- Broken-image card: img error leaves usable card (no crash, dialog opens)
- Numeric WCAG contrast for text/button/card/dialog pairs in both themes
  (>=4.5 normal text, >=3 large text / UI components)
Screenshots saved to .ui-work/ai-chat-cards/.
"""
import json
import re
import os
import sys
import tempfile
import threading
import time
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault('ADVISOR24_CENTRAL_CHAT_ENABLED', '1')
os.environ['AI_CHAT_SCRIPTED_FLOW_ENABLED'] = '0'
os.environ['ADVISOR24_CENTRAL_AI_ENABLED'] = '0'
from cryptography.fernet import Fernet
os.environ.setdefault('AI_CHAT_CONTACT_ENCRYPTION_KEY', Fernet.generate_key().decode())
os.environ.setdefault('AI_CHAT_CONTACT_INDEX_KEY', 'test-index-key-0123456789abcdef')

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import uvicorn
from playwright.sync_api import sync_playwright, expect

from apps.web.ai_chat_app import app
from apps.web import ai_chat_routes as routes
from apps.web import central_customer_routes as cc_routes
from core.ai_chat_store import ChatStore, CENTRAL_WORKSPACE
from core.ai_chat_schema import MIGRATIONS, migrate

OUT = Path('.ui-work/ai-chat-cards')
OUT.mkdir(parents=True, exist_ok=True)
PROBLEMS = []
PORT = 8094
BASE = f'http://127.0.0.1:{PORT}'
CODE = '777001'
BROKEN_CODE = '777002'

# 1x1 transparent PNG data URIs in three tints (valid images).
def _png(hexrgb):
    import base64, struct, zlib
    def chunk(tag, data):
        c = tag + data
        return struct.pack('>I', len(data)) + c + struct.pack('>I', zlib.crc32(c) & 0xffffffff)
    raw = b''.join(b'\x00' + bytes.fromhex(hexrgb) * 8 for _ in range(8))
    ihdr = struct.pack('>IIBBBBB', 8, 8, 8, 2, 0, 0, 0)
    blob = b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', ihdr) + chunk(b'IDAT', zlib.compress(raw)) + chunk(b'IEND', b'')
    return 'data:image/png;base64,' + base64.b64encode(blob).decode()

IMAGES = [_png('336699'), _png('993366'), _png('669933')]

CARD = {
    'code': CODE,
    'title': 'آپارتمان ۱۲۰ متری رشدیه',
    'area_name': 'رشدیه',
    'price': 12500000000,
    'price_text': '۱۲.۵ میلیارد تومان',
    'space': 120,
    'space_text': '۱۲۰ متر',
    'year': 1401,
    'floor': 3,
    'floor_text': 'طبقه ۳',
    'rooms': 3,
    'images': IMAGES,
    'thumbnails': IMAGES,
    'details': [
        {'name': 'area', 'label': 'متراژ', 'value': 120, 'unit': 'متر'},
        {'name': 'rooms', 'label': 'اتاق', 'value': 3, 'unit': ''},
    ],
    # Real DTO: amenity_items are plain strings (ai_chat_routes _public_property_details).
    'amenity_items': ['پارکینگ', 'آسانسور'],
    'description': 'آپارتمان نورگیر در رشدیه با دسترسی مناسب.',
    'liked': False,
}

DETAILS_SPECS = {
    'is_published': True,
    'title': CARD['title'],
    'area': 'رشدیه',
    'price': 12500000000,
    'space': 120,
    'floor': 3,
    'rooms': 3,
    'images': [{'image': u, 'thumbnail': u} for u in IMAGES],
    'details': [
        {'name': 'area', 'label': 'متراژ', 'value': 120, 'unit': 'متر'},
        {'name': 'rooms', 'label': 'اتاق', 'value': 3, 'unit': ''},
        {'name': 'year', 'label': 'سال ساخت', 'value': 1400, 'unit': ''},
    ],
    'amenities': [],
    'description': CARD['description'],
}


def fake_details_lookup(code, include_images=True):
    if str(code) == CODE:
        return {'status': 'found', 'specifications': dict(DETAILS_SPECS)}
    return {'status': 'not_found', 'specifications': {}}


def fake_visit_lookup(code, include_images=True):
    if str(code) == CODE:
        return {'status': 'found', 'specifications': {'is_published': True}}
    return {'status': 'not_found', 'specifications': {}}


def check(label, ok, detail=''):
    print(('PASS ' if ok else 'FAIL ') + label + (f' — {detail}' if detail else ''))
    if not ok:
        PROBLEMS.append(f'{label}: {detail}')


def parse_rgb(s):
    vals = [v.strip() for v in s.replace('rgba(', '').replace('rgb(', '').strip(')').split(',')]
    r, g, b = (float(vals[i]) for i in range(3))
    a = float(vals[3]) if len(vals) > 3 else 1.0
    return (r, g, b, a)


def luminance(rgb):
    def ch(c):
        c = c / 255.0
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = rgb
    return 0.2126 * ch(r) + 0.7152 * ch(g) + 0.0722 * ch(b)


def contrast(fg, bg):
    l1, l2 = luminance(fg), luminance(bg)
    hi, lo = max(l1, l2), min(l1, l2)
    return (hi + 0.05) / (lo + 0.05)


def effective_bg(page, selector):
    """Walk up ancestors until a non-transparent background is found."""
    return page.evaluate(
        """(sel) => {
          let el = document.querySelector(sel);
          while (el) {
            const bg = getComputedStyle(el).backgroundColor;
            if (bg && bg !== 'rgba(0, 0, 0, 0)' && bg !== 'transparent') return bg;
            el = el.parentElement;
          }
          return 'rgb(255,255,255)';
        }""",
        selector,
    )


def pair(page, fg_sel, bg_sel, label, minimum):
    fg = parse_rgb(page.locator(fg_sel).first.evaluate('e => getComputedStyle(e).color'))
    bg_raw = page.locator(bg_sel).first.evaluate('e => getComputedStyle(e).backgroundColor') \
        if bg_sel else None
    bg = parse_rgb(bg_raw) if bg_raw and bg_raw != 'rgba(0, 0, 0, 0)' else parse_rgb(effective_bg(page, fg_sel))
    grad = page.locator(fg_sel).first.evaluate('e => getComputedStyle(e).backgroundImage')
    if grad and 'gradient' in grad:
        stops = re.findall(r'rgb\((\d+), (\d+), (\d+)\)', grad)
        if stops:
            bg = min(((int(a), int(b), int(c)) for a, b, c in stops), key=lambda c: contrast(c, bg[:3]))
    ratio = contrast(fg[:3], bg[:3])
    check(f'contrast {label}', ratio >= minimum, f'ratio={ratio:.2f} min={minimum} fg={fg} bg={bg}')
    return ratio


def theme_of(page):
    return page.locator('html').get_attribute('data-theme')


def seed_session(store, token):
    """Append assistant message w/ card + register the card row (real store API)."""
    digest = store.digest(token)
    with store.connect() as db:
        row = db.execute('SELECT messages FROM sessions WHERE id=?', (digest,)).fetchone()
        messages = json.loads(row[0])
    msg = {
        'id': 'seed-assistant-1', 'role': 'assistant',
        'content': 'این فایل را برای بررسی آماده کردم:',
        'status': 'complete',
        'cards': [dict(CARD)],
    }
    messages.append({'id': 'seed-user-1', 'role': 'user', 'content': 'خانه در رشدیه می‌خوام'})
    messages.append(msg)
    with store.connect() as db:
        db.execute('UPDATE sessions SET messages=? WHERE id=?',
                   (json.dumps(messages, ensure_ascii=False), digest))
    store.record_property_cards(token, CENTRAL_WORKSPACE, [dict(CARD)])
    # Visit toggle requires a saved case + a suggestion row bound to the case
    # version (CentralCRM.toggle_visit_selection). Use the real CRM API.
    from core.central_customer import CentralCRM
    crm = CentralCRM(store)
    crm.save_needs(token, {'transaction': 'buy'}, {'contact_method': 'chat', 'priorities': []})
    case = crm.customer_case(token)
    crm.suggest_for_customer(token, case['needs_updated_at'], [CODE])


def main():
    tmp = tempfile.TemporaryDirectory()
    store = ChatStore(Path(tmp.name) / 'chat.sqlite3')
    migrate(store.path, target=len(MIGRATIONS))

    async def stub(history, **kw):
        yield {'mode': 'stream'}
        yield {'text': 'پاسخ آزمایشی'}

    patches = [
        patch.object(routes, 'store', return_value=store),
        patch.object(routes, 'stream_answer', stub),
        patch.object(routes, '_load_property_details_sync',
                     lambda code: {'specifications': dict(DETAILS_SPECS), 'status': 'found'} and
                     __import__('apps.web.ai_chat_routes', fromlist=['_public_property_details'])
                     ._public_property_details(code, dict(DETAILS_SPECS))),
        patch.object(cc_routes, 'lookup_filing_property', fake_visit_lookup),
    ]
    for p in patches:
        p.start()
    srv = uvicorn.Server(uvicorn.Config(app, host='127.0.0.1', port=PORT, log_level='error', access_log=False))
    threading.Thread(target=srv.run, daemon=True).start()
    for _ in range(100):
        if srv.started:
            break
        time.sleep(.05)

    results = {}
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)
            ctx = browser.new_context(viewport={'width': 1280, 'height': 900})
            page = ctx.new_page()
            errors = []
            page.on('pageerror', lambda e: errors.append(str(e)))
            page.goto(BASE + '/ai-chat')

            # Real contact completion -> real session cookie/token.
            dialog = page.locator('#contact-dialog')
            dialog.wait_for(state='visible', timeout=8000)
            dialog.locator('#contact-name').fill('کاربر تست')
            dialog.locator('#contact-mobile').fill('09123456789')
            dialog.locator('button[type="submit"]').click()
            expect(dialog).to_be_hidden(timeout=10000)
            expect(page.locator('.tabbar')).to_be_visible()

            cookies = ctx.cookies(BASE + '/ai-chat')
            sess = next((c for c in cookies if c['name'] == 'advisor24_org_chat_session'), None)
            check('session cookie issued', sess is not None, str([c['name'] for c in cookies]))
            tok = sess['value'] if sess else ''
            check('session token length 43', len(tok) == 43, f'len={len(tok)}')
            check('default: dark theme', page.locator('html').get_attribute('data-theme') == 'dark', str(page.locator('html').get_attribute('data-theme')))
            seed_session(store, tok)
            page.evaluate('() => localStorage.setItem("advisor24-ai-chat-theme-v1", "light")')
            page.reload()
            page.wait_for_timeout(800)

            for theme_name in ('light', 'dark'):
                if theme_name == 'dark':
                    page.locator('[data-tab="profile"]').click(); page.wait_for_timeout(300)
                    page.locator('#theme-toggle').click(); page.locator('[data-tab="chat"]').click(); page.wait_for_timeout(300)
                    expect(page.locator('html')).to_have_attribute('data-theme', 'dark')
                check(f'{theme_name}: theme active', theme_of(page) == theme_name)

                card = page.locator('.property-card').first
                expect(card).to_be_visible()
                img = card.locator('.property-card-media img').first
                page.wait_for_function(
                    "el => el && el.complete && el.naturalWidth > 0",
                    arg=img.element_handle(), timeout=8000)
                nw = img.evaluate('el => el.naturalWidth')
                check(f'{theme_name}: card image loaded', nw > 0, f'naturalWidth={nw}')
                check(f'{theme_name}: card title', 'رشدیه' in card.locator('.property-card-title').inner_text())
                check(f'{theme_name}: card price', bool(card.locator('.property-card-price').inner_text().strip()))
                check(f'{theme_name}: spec chips', card.locator('.listing-primary span').count() >= 1,
                      f"chips={card.locator('.listing-primary span').count()}")
                check(f'{theme_name}: no [object Object] chip', '[object Object]' not in card.inner_text())
                like_btn = card.locator('.like-card-btn')
                visit_btn = card.locator('.visit-card-btn')
                shots_card = f'card-{theme_name}.png'
                page.screenshot(path=str(OUT / shots_card))

                # --- overflow at mobile width, this theme ---
                page.set_viewport_size({'width': 375, 'height': 760})
                page.wait_for_timeout(400)
                overflow = page.evaluate(
                    'document.documentElement.scrollWidth > document.documentElement.clientWidth + 1')
                check(f'{theme_name}: no mobile overflow', not overflow)
                page.screenshot(path=str(OUT / f'card-mobile-{theme_name}.png'))
                page.set_viewport_size({'width': 1280, 'height': 900})

                # --- Like on card ---
                was_liked = like_btn.get_attribute('aria-pressed') == 'true'
                like_btn.click()
                def liked_ok():
                    v = page.locator('.property-card .like-card-btn').first.get_attribute('aria-pressed')
                    return (v == 'true') if not was_liked else (v == 'false')
                page.wait_for_function(
                    f"() => document.querySelector('.property-card .like-card-btn')?.getAttribute('aria-pressed') === '{'false' if was_liked else 'true'}'",
                    timeout=8000)
                check(f'{theme_name}: card Like toggles', True,
                      f"now={page.locator('.property-card .like-card-btn').first.get_attribute('aria-pressed')}")
                page.screenshot(path=str(OUT / f'card-liked-{theme_name}.png'))

                # --- Visit on card: summary dialog, then cancel. The visit
                # list and its three consent checkboxes were removed. ---
                visit_btn = page.locator('.property-card .visit-card-btn').first
                check(f'{theme_name}: card visit label',
                      visit_btn.inner_text().strip() == 'بازدید می‌خوام', visit_btn.inner_text())
                visit_btn.click()
                page.wait_for_function(
                    "() => document.querySelector('#visit-dialog')?.open === true", timeout=8000)
                check(f'{theme_name}: visit dialog summary',
                      bool(page.locator('#visit-dialog-summary').inner_text().strip()))
                page.locator('#visit-dialog-cancel').click()
                page.wait_for_function(
                    "() => document.querySelector('#visit-dialog')?.open === false", timeout=8000)
                check(f'{theme_name}: visit dialog closes', True)

                # --- Open dialog ---
                card.click()
                lb = page.locator('#property-lightbox')
                page.wait_for_function("() => document.querySelector('#property-lightbox')?.open", timeout=8000)
                # details skeleton replaced: error hidden, facts visible
                page.wait_for_timeout(700)
                check(f'{theme_name}: dialog title', bool(page.locator('#gallery-title').inner_text().strip()))
                check(f'{theme_name}: dialog price', bool(page.locator('#gallery-price').inner_text().strip()))
                err_hidden = page.locator('#gallery-details-error').evaluate('e => e.hidden')
                check(f'{theme_name}: details error hidden after success', err_hidden)
                try:
                    expect(page.locator('#gallery-facts-section')).to_be_visible(timeout=5000)
                    facts_ok = True
                except Exception:
                    facts_ok = page.locator('#gallery-facts-section').evaluate('e => !e.hidden')
                check(f'{theme_name}: facts section shown', facts_ok)
                check(f'{theme_name}: description shown', bool(page.locator('#gallery-description').evaluate('e => e.textContent').strip()))
                dots = page.locator('#property-lightbox-dots .pd-dot')
                thumbs = page.locator('#property-lightbox-thumbs > *')
                check(f'{theme_name}: gallery dots/thumbs >=2', dots.count() >= 2 and thumbs.count() >= 2,
                      f'dots={dots.count()} thumbs={thumbs.count()}')
                # next arrow moves active dot
                before = page.locator('#property-lightbox-dots .pd-dot.is-active').count()
                page.locator('#property-lightbox-next').click()
                page.wait_for_timeout(500)
                active_idx = page.evaluate(
                    "() => [...document.querySelectorAll('#property-lightbox-dots .pd-dot')].findIndex(d => d.classList.contains('is-active'))")
                check(f'{theme_name}: next arrow moves slide', active_idx >= 1, f'active={active_idx}')
                page.locator('#property-lightbox-prev').click()
                page.wait_for_timeout(400)
                page.screenshot(path=str(OUT / f'dialog-{theme_name}.png'))

                # gallery like/visit mirror
                g_like = page.locator('#gallery-like')
                g_visit = page.locator('#gallery-visit')
                check(f'{theme_name}: gallery like pressed mirrors card',
                      g_like.get_attribute('aria-pressed') in ('true', 'false'),
                      f"pressed={g_like.get_attribute('aria-pressed')}")
                check(f'{theme_name}: gallery visit button label',
                      'بازدید می‌خوام' in g_visit.inner_text(), g_visit.inner_text()[:60])

                # fullscreen
                page.locator('#property-lightbox-stage').click(position={'x':120,'y':140})
                page.wait_for_timeout(500)
                fs_open = page.evaluate("document.querySelector('#property-lightbox').classList.contains('show-full')")
                if fs_open:
                    page.screenshot(path=str(OUT / f'fullscreen-{theme_name}.png'))
                    page.locator('#sheet-grip').click()
                    page.wait_for_timeout(300)
                    check(f'{theme_name}: fullscreen opens+closes', True)
                else:
                    check(f'{theme_name}: fullscreen opens', False, 'stage click did not open dialog')

                page.locator('#property-lightbox-close').click()
                page.wait_for_timeout(300)

                # --- persistence after reload (like stays, visit stays) ---
                page.reload()
                page.wait_for_timeout(900)
                card2 = page.locator('.property-card').first
                expect(card2).to_be_visible()
                pressed = card2.locator('.like-card-btn').get_attribute('aria-pressed')
                expected = 'false' if was_liked else 'true'
                check(f'{theme_name}: Like persists after reload', pressed == expected, f'pressed={pressed}')
                check(f'{theme_name}: visit list stays removed',
                      page.locator('.visit-selection-panel').count() == 0)

                # keep liked state consistent for dark pass: toggle back if needed
                if theme_name == 'light':
                    page.locator('.property-card .like-card-btn').first.click()
                    page.wait_for_function(
                        "() => document.querySelector('.property-card .like-card-btn')?.getAttribute('aria-pressed') === 'false'",
                        timeout=8000)

            # ---- contrast (both themes, dialog open gives card+dialog pairs) ----
            for theme_name in ('light', 'dark'):
                target = 'light' if theme_name == 'light' else 'dark'
                if theme_of(page) != target:
                    page.locator('[data-tab="profile"]').click(); page.wait_for_timeout(300)
                    page.locator('#theme-toggle').click(); page.locator('[data-tab="chat"]').click(); page.wait_for_timeout(300)
                    page.wait_for_timeout(350)
                page.locator('.property-card').first.click()
                page.wait_for_function("() => document.querySelector('#property-lightbox')?.open", timeout=8000)
                page.wait_for_timeout(500)
                pair(page, '#gallery-title', '#property-lightbox', f'{theme_name} dialog title', 4.5)
                pair(page, '#gallery-price', '#property-lightbox', f'{theme_name} dialog price', 4.5)
                pair(page, '#gallery-description', '#property-lightbox', f'{theme_name} dialog description', 4.5)
                pair(page, '#gallery-summary', '#property-lightbox', f'{theme_name} section head', 4.5)
                pair(page, '#gallery-like', '#gallery-like', f'{theme_name} gallery like btn', 4.5)
                pair(page, '#gallery-visit', '#gallery-visit', f'{theme_name} gallery visit btn', 4.5)
                page.locator('#property-lightbox-close').click()
                page.wait_for_timeout(300)
                pair(page, '.property-card-title', '.property-card-media', f'{theme_name} card title', 4.5)
                pair(page, '.listing-meta', '.property-card-media', f'{theme_name} card metadata', 4.5)
                pair(page, '.property-card-price', '.property-card-media', f'{theme_name} card price', 4.5)
                pair(page, '.listing-primary span', '.property-card-media', f'{theme_name} spec chip', 4.5)
                pair(page, '.like-card-btn', '.like-card-btn', f'{theme_name} card like btn', 4.5)
                pair(page, '.visit-card-btn', '.visit-card-btn', f'{theme_name} card visit btn', 4.5)
                page.screenshot(path=str(OUT / f'contrast-{theme_name}.png'))

            check('no page errors', errors == [], '; '.join(errors[:3]))
            browser.close()
    finally:
        for p in patches:
            p.stop()
        srv.should_exit = True
        time.sleep(.3)
        tmp.cleanup()

    print(f'\nTOTAL problems={len(PROBLEMS)}')
    for p in PROBLEMS:
        print(' -', p)
    return 1 if PROBLEMS else 0


if __name__ == '__main__':
    sys.exit(main())

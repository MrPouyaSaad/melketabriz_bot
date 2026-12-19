# -*- coding: utf-8 -*-
"""End-to-end demo + screenshots for AI Chat story creation and smart links.

Runs the real FastAPI app on 127.0.0.1:8093 with a temporary ChatStore and a
temporary SQLite story engine. Only external dependencies are stubbed:
  - Bale OTP delivery (captured so the real OTP dialog can be completed)
  - property details loader (deterministic demo cards)
Everything else (contact registration, story allowlist, OTP, story session
cookie, story-link creation, story-link page, expired link handling) is real.

Output: .ui-work/ai-chat-story/*.png and a PASS/FAIL check list.
"""
import asyncio
import base64
import io
import os
import re
import sys
import tempfile
import threading
import time
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault('ADVISOR24_CENTRAL_CHAT_ENABLED', '1')
os.environ['AI_CHAT_SCRIPTED_FLOW_ENABLED'] = '0'
os.environ['ADVISOR24_CENTRAL_AI_ENABLED'] = '0'
os.environ.setdefault('AI_CHAT_CRM_REPORTER_BALE_BOT_TOKEN', 'test-token')
from cryptography.fernet import Fernet as _Fernet
os.environ.setdefault('AI_CHAT_CONTACT_ENCRYPTION_KEY', _Fernet.generate_key().decode())
os.environ.setdefault('AI_CHAT_CONTACT_INDEX_KEY', 'test-index-key-0123456789abcdef')

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import uvicorn
from sqlalchemy import create_engine
from playwright.sync_api import sync_playwright

from ai_chat.web.ai_chat_app import app
from ai_chat.web import ai_chat_routes as routes
from ai_chat.core.ai_chat_store import ChatStore
from ai_chat.core import ai_chat_story_access as story
from ai_chat.core import ai_chat_story_links as story_links

OUT = ROOT / '.ui-work' / 'ai-chat-story'
OUT.mkdir(parents=True, exist_ok=True)
BASE = 'http://127.0.0.1:8093'
PHONE = '09121110000'
NORMAL_DESC = 'توضیحات لینک معمولی: نور عالی و دسترسی نزدیک به مترو.'
SINGLE_DESC = 'تک استوری: فقط همین آپارتمان.'
PROBLEMS = []


def check(label, ok, detail=''):
    print(('PASS ' if ok else 'FAIL ') + label + (f' — {detail}' if detail else ''))
    if not ok:
        PROBLEMS.append(f'{label}: {detail}')


def demo_image_data_url():
    """Simple deterministic 'property photo' so screenshots need no network."""
    from PIL import Image, ImageDraw
    w, h = 1080, 720
    img = Image.new('RGB', (w, h), (24, 48, 78))
    draw = ImageDraw.Draw(img)
    for y in range(h):
        t = y / h
        draw.line([(0, y), (w, y)], fill=(int(22 + 90 * t), int(44 + 100 * t), int(78 + 90 * t)))
    # moon
    draw.ellipse((820, 60, 920, 160), fill=(250, 240, 205))
    # skyline
    buildings = [
        (40, 380, 250, 720, (34, 52, 74)),
        (270, 300, 470, 720, (44, 62, 84)),
        (490, 420, 660, 720, (38, 56, 78)),
        (680, 340, 900, 720, (48, 66, 88)),
        (920, 450, 1060, 720, (40, 58, 80)),
    ]
    for x1, y1, x2, y2, color in buildings:
        draw.rectangle((x1, y1, x2, y2), fill=color)
        for wy in range(y1 + 28, y2 - 40, 58):
            for wx in range(x1 + 22, x2 - 34, 46):
                lit = ((wx + wy) // 7) % 3 != 0
                draw.rectangle((wx, wy, wx + 24, wy + 30),
                               fill=(255, 214, 130) if lit else (24, 36, 52))
    # ground
    draw.rectangle((0, 640, w, h), fill=(16, 26, 38))
    buf = io.BytesIO()
    img.save(buf, 'JPEG', quality=76)
    return 'data:image/jpeg;base64,' + base64.b64encode(buf.getvalue()).decode()


IMAGE = demo_image_data_url()


def make_card(code, title, area, price_text, price, space, rooms):
    return {
        'code': code,
        'title': title,
        'area_name': area,
        'price': price,
        'price_text': price_text,
        'space': space,
        'space_text': f'{space} متر',
        'rooms': rooms,
        'floor': 3,
        'floor_text': 'طبقه ۳',
        'total_floors': 5,
        'units_per_floor': 2,
        'direction': 'شمالی',
        'year': 1400,
        'build_type': 'اسکلت بتنی',
        'doc_type': 'سند تک‌برگ',
        'category_id': 'apartment',
        'building_type': 'residential',
        'trade_type_code': 'sale',
        'transaction': 'buy',
        'images': [IMAGE],
        'thumbnails': [IMAGE],
        'details': [
            {'name': 'rooms', 'value': rooms},
            {'name': 'floor', 'value': 3},
            {'name': 'direction', 'value': 'شمالی'},
            {'name': 'year', 'value': 1400},
        ],
        'amenity_items': ['آسانسور', 'پارکینگ', 'انبار', 'بالکن', 'لابی', 'نگهبانی', 'سالن ورزش', 'استخر', 'گرمایش از کف', 'روف گاردن', 'آیفون تصویری'],
        'descriptions': ['آپارتمان خوش‌نقشه با نور عالی در دسترس‌ترین نقطهٔ محله.'],
        'description': 'آپارتمان خوش‌نقشه با نور عالی.',
        'advantages': 'دسترسی عالی به مترو و مراکز خرید',
        'publication_state': 'published',
        'is_published': True,
    }


CARDS = {
    '1001': make_card('1001', 'آپارتمان ۱۴۵ متری رشدیه', 'رشدیه', '۸ میلیارد و ۲۰۰ میلیون تومان', 8200000000, 145, 3),
    '1002': make_card('1002', 'آپارتمان ۱۳۰ متری ولیعصر', 'ولیعصر', '۷ میلیارد و ۴۰۰ میلیون تومان', 7400000000, 130, 3),
    '1003': make_card('1003', 'آپارتمان ۱۵۸ متری ائل‌گلی', 'ائل‌گلی', '۹ میلیارد و ۱۰۰ میلیون تومان', 9100000000, 158, 3),
    '1004': make_card('1004', 'آپارتمان ۱۲۰ متری ابوریحان', 'ابوریحان', '۶ میلیارد و ۳۰۰ میلیون تومان', 6300000000, 120, 2),
}


class FakeBaleClient:
    def __init__(self, sink):
        self.sink = sink

    async def send_message(self, chat_id, text):
        match = re.search(r'[0-9]{4}', text)
        self.sink['code'] = match.group(0) if match else ''
        self.sink['chat_id'] = chat_id
        self.sink['text'] = text

    async def aclose(self):
        return None


def wait_until(predicate, timeout=10.0, step=0.1):
    end = time.time() + timeout
    while time.time() < end:
        if predicate():
            return True
        time.sleep(step)
    return False



def wait_count(page, selector, minimum, timeout=15.0):
    end = time.time() + timeout
    while time.time() < end:
        if page.locator(selector).count() >= minimum:
            return True
        page.wait_for_timeout(120)
    return False


def wait_fonts(page):
    page.evaluate("() => document.fonts.ready.then(() => true)")


def main():
    tmp = tempfile.TemporaryDirectory()
    store = ChatStore(Path(tmp.name) / 'chat.sqlite3')
    from ai_chat.core.ai_chat_schema import MIGRATIONS, migrate
    migrate(store.path, target=len(MIGRATIONS))
    story_engine = create_engine('sqlite:///' + str(Path(tmp.name) / 'story.sqlite3'))
    now = int(time.time())
    story.ensure_schema(story_engine)
    story.allowlist_add(story_engine, PHONE, 'admin', now, full_name='کاربر دمو', notes='')
    story.allowlist_set_bale(story_engine, PHONE, 'bale-user-1', 'bale-chat-1', now)
    story_links.ensure_schema(story_engine)

    sink = {}
    routes._property_details_cache.clear()
    routes._property_details_inflight.clear()

    def fake_loader(code):
        return CARDS.get(str(code))

    patches = [
        patch.object(routes, 'store', return_value=store),
        patch.object(routes, '_story_engine', return_value=story_engine),
        patch.object(routes, '_load_property_details_sync', side_effect=fake_loader),
        patch('core.bale.default_client_factory', side_effect=lambda _token: FakeBaleClient(sink)),
        patch('core.db.session_scope', side_effect=RuntimeError('offline test')),
    ]
    for p in patches:
        p.start()

    server = uvicorn.Server(uvicorn.Config(app, host='127.0.0.1', port=8093, log_level='error', access_log=False))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(.05)

    pw = sync_playwright().start()
    browser = pw.chromium.launch(headless=True)
    try:
        # ---------- mobile dark context ----------
        ctx = browser.new_context(viewport={'width': 390, 'height': 844}, device_scale_factor=2)
        ctx.add_init_script("if(!localStorage.getItem('advisor24-ai-chat-theme-v1'))localStorage.setItem('advisor24-ai-chat-theme-v1','dark')")
        page = ctx.new_page()
        page.goto(BASE + '/ai-chat')
        page.wait_for_selector('#contact-dialog[open]', timeout=15000)
        page.fill('#contact-name', 'کاربر دمو استوری')
        page.fill('#contact-mobile', PHONE)
        page.click('#contact-form button[type="submit"]')
        page.wait_for_selector('#contact-dialog', state='hidden', timeout=15000)
        page.wait_for_timeout(700)
        auto_opened = page.locator('#story-auth-dialog[open]').count() > 0
        check('allowlisted phone gets OTP prompt after registration', auto_opened)
        if auto_opened:
            page.click('#story-auth-close')
            page.wait_for_selector('#story-auth-dialog', state='hidden', timeout=10000)

        cookies = {c['name']: c['value'] for c in ctx.cookies()}
        token = cookies.get('advisor24_org_chat_session')
        check('session cookie created', bool(token), str(token)[:6] + '…')

        store.append_central_message(token, {
            'id': 'demo-card-1',
            'role': 'assistant',
            'content': 'این فایل رو برات انتخاب کردم؛ نظرت چیه؟',
            'cards': [CARDS['1001']],
            'status': 'complete',
        })
        page.reload()
        page.wait_for_selector('.property-card', timeout=15000)
        wait_fonts(page)
        page.wait_for_timeout(800)
        if page.locator('#story-auth-dialog[open]').count():
            page.click('#story-auth-close')
            page.wait_for_selector('#story-auth-dialog', state='hidden', timeout=10000)
            page.wait_for_timeout(300)
        check('card rendered before story activation',
              page.locator('.property-card .card-menu-btn').count() == 0,
              'menu button hidden until story access is verified')

        # profile: activation button
        page.click('#tab-profile')
        page.wait_for_selector('#panel-profile:not([hidden])')
        page.wait_for_timeout(450)
        check('profile activation button visible', page.locator('#profile-story').is_visible())
        page.screenshot(path=str(OUT / '02-profile-activation.png'))

        # open auth dialog (auto-requests OTP via fake Bale)
        page.click('#profile-story')
        page.wait_for_selector('#story-auth-dialog[open]', timeout=10000)
        page.wait_for_selector('#story-otp-row:not([hidden])', timeout=10000)
        ok_code = wait_until(lambda: bool(sink.get('code')), timeout=8)
        check('OTP delivered via Bale stub', ok_code, f"code={sink.get('code')} chat={sink.get('chat_id')}")
        page.wait_for_timeout(300)
        page.screenshot(path=str(OUT / '03-story-auth-dialog.png'))
        page.fill('#story-code', sink.get('code', ''))
        page.click('#story-verify-otp')
        page.wait_for_selector('#story-auth-dialog', state='hidden', timeout=10000)
        page.wait_for_timeout(500)

        # back to chat: menu appears on card
        page.click('#tab-chat')
        page.wait_for_selector('.property-card .card-menu-btn', timeout=10000)
        page.wait_for_timeout(500)
        page.locator('.property-card').first.scroll_into_view_if_needed()
        page.wait_for_timeout(300)
        page.screenshot(path=str(OUT / '04-card-with-menu-button.png'))

        page.locator('.property-card .card-menu-btn').first.click()
        page.wait_for_selector('.card-action-menu:not([hidden])')
        page.wait_for_timeout(250)
        page.screenshot(path=str(OUT / '05-card-action-menu.png'))
        menu_style = page.evaluate("""() => {
            const m = document.querySelector('.card-action-menu');
            const cs = getComputedStyle(m);
            return {bg: cs.backgroundColor, color: cs.color};
        }""")
        check('card menu uses theme colors (dark)', menu_style['bg'] != 'rgb(31, 31, 35)', str(menu_style))

        page.locator('.card-action-menu-item', has_text='ساخت استوری').click()
        page.wait_for_selector('.story-preview-overlay', timeout=20000)
        page.wait_for_timeout(500)
        page.screenshot(path=str(OUT / '06-story-preview-dark.png'))
        preview_style = page.evaluate("""() => {
            const c = document.querySelector('.story-preview-card');
            const cs = getComputedStyle(c);
            const img = document.querySelector('.story-preview-image');
            return {bg: cs.backgroundColor, color: cs.color, imgW: img ? img.naturalWidth : 0, imgH: img ? img.naturalHeight : 0};
        }""")
        check('story preview uses dark theme surface', preview_style['bg'] == 'rgb(19, 19, 20)', str(preview_style))
        check('story image generated (2160x3840)', preview_style['imgW'] == 2160 and preview_style['imgH'] == 3840, str(preview_style))
        photo_pixel = page.evaluate("""() => {
            const img = document.querySelector('.story-preview-image');
            const c = document.createElement('canvas'); c.width = 1080; c.height = 1920;
            const ctx = c.getContext('2d'); ctx.drawImage(img, 0, 0, 1080, 1920);
            const p = ctx.getImageData(540, 450, 1, 1).data;
            return [p[0], p[1], p[2]];
        }""")
        check('story image includes the listing photo', photo_pixel[2] > photo_pixel[0] + 40, str(photo_pixel))

        with page.expect_download() as download:
            page.locator('.story-preview-download').click()
        saved = OUT / download.value.suggested_filename
        download.value.save_as(str(saved))
        check('download matches preview', saved.read_bytes() == base64.b64decode(
            page.locator('.story-preview-image').get_attribute('src').split(',')[1]))

        # normal smart link (with an optional description)
        page.fill('#story-description', NORMAL_DESC)
        page.locator('.story-preview-btn', has_text='ساخت لینک معمولی').click()
        page.wait_for_selector('.story-preview-view:not([hidden]) .story-preview-result.is-success .story-link-output', timeout=10000)
        page.wait_for_timeout(350)
        page.screenshot(path=str(OUT / '07-story-normal-link.png'))
        normal_url = page.locator('.story-preview-view:not([hidden]) .story-link-output').input_value()
        check('normal smart link created', '/ai-chat?story=' in normal_url, normal_url)

        # similar link builder
        page.locator('.story-preview-btn', has_text='ساخت لینک همراه فایل‌های مشابه').click()
        page.wait_for_selector('.story-preview-similar:not([hidden])')
        for code in ('1002', '1003'):
            page.fill('.story-similar-input', code)
            page.click('.story-similar-add-btn')
            added = wait_count(page, '.story-similar-row', 1 if code == '1002' else 2)
            check(f'similar code {code} added in builder', added)
            page.wait_for_timeout(250)
        page.screenshot(path=str(OUT / '08-story-similar-builder.png'))
        page.locator('.story-preview-similar .story-preview-btn', has_text='ساخت لینک').click()
        page.wait_for_selector('.story-preview-similar .story-preview-result.is-success .story-link-output', timeout=10000)
        page.wait_for_timeout(350)
        page.screenshot(path=str(OUT / '09-story-similar-link.png'))
        similar_url = page.locator('.story-preview-similar .story-link-output').input_value()
        check('similar smart link created', '/ai-chat?story=' in similar_url, similar_url)

        # third story type: single file only, with its own description
        page.locator('.story-preview-similar .story-preview-btn', has_text='بازگشت').click()
        page.fill('#story-description', SINGLE_DESC)
        page.locator('.story-preview-btn', has_text='ساخت لینک فقط همین فایل').click()
        page.wait_for_selector('.story-preview-view:not([hidden]) .story-preview-result.is-success .story-link-output', timeout=10000)
        page.wait_for_timeout(250)
        page.screenshot(path=str(OUT / '09b-story-single-link.png'))
        single_url = page.locator('.story-preview-view:not([hidden]) .story-link-output').input_value()
        check('single-file smart link created', '/ai-chat?story=' in single_url, single_url)
        page.locator('.story-preview-close').click()
        page.wait_for_selector('.story-preview-overlay', state='detached')

        # ---------- smart link page: loader stays until content renders ----------
        normal_id = normal_url.split('story=')[-1]
        link_page = ctx.new_page()
        delayed = {'done': False}

        def slow_route(route):
            time.sleep(1.1)
            delayed['done'] = True
            route.continue_()

        link_page.route('**/ai-chat/story-links/**', slow_route)
        link_page.goto(BASE + '/ai-chat?story=' + normal_id, wait_until='domcontentloaded')
        link_page.wait_for_timeout(450)
        loader_visible = link_page.locator('#page-loader').is_visible()
        cards_before = link_page.locator('.property-card').count()
        link_page.screenshot(path=str(OUT / '10-smart-link-loading.png'))
        check('loader stays visible while smart-link data is pending', loader_visible and cards_before == 0,
              f'loader={loader_visible} cards={cards_before}')
        link_page.wait_for_selector('.property-card', timeout=15000)
        link_page.unroute('**/ai-chat/story-links/**', slow_route)
        link_page.wait_for_selector('#page-loader', state='detached', timeout=10000)
        wait_fonts(link_page)
        link_page.wait_for_timeout(800)
        link_page.screenshot(path=str(OUT / '11-smart-link-normal.png'))
        actions = link_page.evaluate("""() => {
            const wrap = document.querySelector('.story-actions');
            const btns = [...document.querySelectorAll('.story-action-btn')];
            return {wrap: !!wrap, count: btns.length,
                    labels: btns.map(b => b.textContent),
                    inlineStyles: btns.filter(b => b.getAttribute('style')).length};
        }""")
        check('smart-link actions are class-styled (no inline styles)',
              actions['wrap'] and actions['count'] >= 2 and actions['inlineStyles'] == 0, str(actions))
        normal_desc = link_page.locator('.message[data-id^="story-link-"] .content').first.inner_text()
        check('story description appears on normal smart link', NORMAL_DESC in normal_desc, normal_desc)
        stray_actions = link_page.evaluate("""() => [...document.querySelectorAll('.message[data-id^="story-link-"] .actions, .message[data-id^="story-follow-"] .actions')].filter(n => getComputedStyle(n).display !== 'none').length""")
        check('smart-link messages hide generic answer actions', stray_actions == 0, str(stray_actions))

        # ---------- short smart-link URL /ai-chat/s/<id> ----------
        short_page = ctx.new_page()
        short_page.goto(BASE + '/ai-chat/s/' + normal_id)
        short_page.wait_for_selector('.property-card', timeout=15000)
        short_page.wait_for_selector('.story-action-btn', timeout=10000)
        short_page.wait_for_timeout(600)
        short_ok = short_page.locator('.message[data-id^="story-link-"]').count() == 1 and short_page.locator('.story-action-btn').count() >= 2
        check('short smart link /ai-chat/s/<id> renders the story card', short_ok)
        short_page.close()

        # ---------- single-file story: one card, no menu, no similar prompts ----------
        single_id = single_url.split('story=')[-1]
        single_page = ctx.new_page()
        single_page.goto(BASE + '/ai-chat?story=' + single_id)
        single_page.wait_for_selector('.property-card', timeout=15000)
        single_page.wait_for_selector('#page-loader', state='detached', timeout=10000)
        single_page.wait_for_timeout(600)
        single_page.screenshot(path=str(OUT / '11b-smart-link-single.png'))
        single_state = single_page.evaluate("""() => {
            const cm = document.querySelector('.card-menu-btn');
            const content = document.querySelector('.message[data-id^="story-link-"] .content');
            const endBtn = document.querySelector('.message[data-id^="story-link-"] .listing-jump');
            return {
                cards: document.querySelectorAll('.message[data-id^="story-link-"] .property-card').length,
                follow: document.querySelectorAll('.message[data-id^="story-follow-"]').length,
                next: document.querySelectorAll('[data-story-next]').length,
                tabbar: getComputedStyle(document.querySelector('.tabbar')).display,
                history: getComputedStyle(document.querySelector('.header-actions')).display,
                cardMenu: cm ? getComputedStyle(cm).display : 'none',
                endButton: endBtn ? getComputedStyle(endBtn).display : 'none',
                desc: content ? content.textContent : ''
            };
        }""")
        check('single story shows only the chosen property', single_state['cards'] == 1, str(single_state))
        check('single story has no follow-up or similar prompts',
              single_state['follow'] == 0 and single_state['next'] == 0, str(single_state))
        check('single story hides app navigation, card menu and gallery nav',
              single_state['tabbar'] == 'none' and single_state['history'] == 'none'
              and single_state['cardMenu'] == 'none' and single_state['endButton'] == 'none',
              str(single_state))
        check('single story description is shown', SINGLE_DESC in single_state['desc'], single_state['desc'])
        single_page.close()

        # ---------- similar smart link page ----------
        similar_id = similar_url.split('story=')[-1]
        sim_page = ctx.new_page()
        sim_page.goto(BASE + '/ai-chat?story=' + similar_id)
        sim_page.wait_for_selector('.property-card', timeout=15000)
        sim_page.wait_for_selector('.story-action-btn', timeout=10000)
        sim_page.wait_for_timeout(900)
        sim_page.screenshot(path=str(OUT / '12-smart-link-similar.png'))
        sim_page.locator('.story-action-btn', has_text='بله، فایل‌های مشابه رو ببینم').click()
        check('similar cards appended from smart link', wait_count(sim_page, '.message[data-id^="story-similar-"]', 2))
        sim_page.wait_for_timeout(900)
        sim_page.screenshot(path=str(OUT / '13-smart-link-similar-cards.png'))

        # ---------- empty description renders nothing ----------
        page.locator('.property-card .card-menu-btn').first.click()
        page.wait_for_selector('.card-action-menu:not([hidden])')
        page.locator('.card-action-menu-item', has_text='ساخت استوری').click()
        page.wait_for_selector('.story-preview-overlay', timeout=20000)
        page.fill('#story-description', '')
        page.locator('.story-preview-btn', has_text='ساخت لینک فقط همین فایل').click()
        page.wait_for_selector('.story-preview-view:not([hidden]) .story-preview-result.is-success .story-link-output', timeout=10000)
        empty_url = page.locator('.story-preview-view:not([hidden]) .story-link-output').input_value()
        page.locator('.story-preview-close').click()
        page.wait_for_selector('.story-preview-overlay', state='detached')
        empty_id = empty_url.split('story=')[-1]
        empty_page = ctx.new_page()
        empty_page.goto(BASE + '/ai-chat?story=' + empty_id)
        empty_page.wait_for_selector('.property-card', timeout=15000)
        empty_page.wait_for_selector('#page-loader', state='detached', timeout=10000)
        empty_page.wait_for_timeout(400)
        empty_desc = empty_page.locator('.message[data-id^="story-link-"] .content').first.inner_text().strip()
        check('empty story description displays nothing', empty_desc == '', empty_desc)
        empty_page.close()

        # ---------- expired smart link ----------
        expired_id = story_links.create_link(story_engine, 'bale-user-1', '1005', 'similar', ['1002', '1003'])
        exp_page = ctx.new_page()
        exp_page.goto(BASE + '/ai-chat?story=' + expired_id)
        exp_page.wait_for_selector('.message[data-id^="story-expired-"]', timeout=15000)
        exp_page.wait_for_selector('#page-loader', state='detached', timeout=10000)
        exp_page.wait_for_timeout(500)
        exp_page.screenshot(path=str(OUT / '14-smart-link-expired.png'))
        exp_actions = exp_page.evaluate("""() => {
            const btns = [...document.querySelectorAll('.story-action-btn')];
            return {count: btns.length, inlineStyles: btns.filter(b => b.getAttribute('style')).length};
        }""")
        check('expired link shows class-styled recovery actions', exp_actions['count'] >= 2 and exp_actions['inlineStyles'] == 0, str(exp_actions))

        # ---------- light theme check ----------
        page.evaluate("localStorage.setItem('advisor24-ai-chat-theme-v1','light')")
        page.reload()
        page.wait_for_selector('.property-card .card-menu-btn', timeout=15000)
        wait_fonts(page)
        page.wait_for_timeout(700)
        page.locator('.property-card').first.scroll_into_view_if_needed()
        page.locator('.property-card .card-menu-btn').first.click()
        page.wait_for_selector('.card-action-menu:not([hidden])')
        page.wait_for_timeout(250)
        page.screenshot(path=str(OUT / '15-card-action-menu-light.png'))
        light_menu = page.evaluate("() => { const cs = getComputedStyle(document.querySelector('.card-action-menu')); return {bg: cs.backgroundColor, color: cs.color}; }")
        check('card menu uses theme colors (light)', light_menu['bg'] == 'rgb(252, 252, 251)', str(light_menu))
        page.locator('.card-action-menu-item', has_text='ساخت استوری').click()
        page.wait_for_selector('.story-preview-overlay', timeout=20000)
        page.wait_for_timeout(500)
        page.screenshot(path=str(OUT / '16-story-preview-light.png'))
        light_preview = page.evaluate("() => { const cs = getComputedStyle(document.querySelector('.story-preview-card')); return {bg: cs.backgroundColor, color: cs.color}; }")
        check('story preview uses light theme surface', light_preview['bg'] == 'rgb(252, 252, 251)', str(light_preview))
        page.locator('.story-preview-btn', has_text='ساخت لینک معمولی').click()
        page.wait_for_selector('.story-preview-view:not([hidden]) .story-preview-result.is-success .story-link-output', timeout=10000)
        page.wait_for_timeout(300)
        page.screenshot(path=str(OUT / '17-story-preview-light-link.png'))
        page.locator('.story-preview-close').click()
        page.wait_for_selector('.story-preview-overlay', state='detached')

        light_link = ctx.new_page()
        light_link.goto(BASE + '/ai-chat?story=' + normal_id)
        light_link.wait_for_selector('.story-action-btn', timeout=15000)
        light_link.wait_for_timeout(900)
        light_link.screenshot(path=str(OUT / '18-smart-link-light.png'))

        # Start with a new anonymous session, then continue with the same registered visitor.
        with patch.dict(os.environ, {'AI_CHAT_SCRIPTED_FLOW_ENABLED':'1'}):
            visitor = browser.new_page(viewport={'width':390, 'height':844})
            visitor.set_default_timeout(12000)
            visitor.goto(BASE + '/ai-chat/s/' + normal_id)
            visitor.get_by_text('دوست دارم خونه‌های دیگه‌ای هم ببینم', exact=True).click()
            visitor.fill('#contact-name', 'کاربر خرید')
            visitor.fill('#contact-mobile', '09121230013')
            visitor.click('#contact-form button[type="submit"]')
            visitor.get_by_text('سرمایه‌گذاری', exact=True).last.wait_for()
            check('normal story opens purchase after contact', visitor.url.endswith('/ai-chat'))
            visitor.goto(BASE + '/ai-chat?story=' + similar_id)
            visitor.locator('[data-story-next]').first.click()
            visitor.locator('[data-story-next]').nth(2).wait_for()
            visitor.locator('[data-story-next]').nth(1).click()
            visitor.locator('[data-story-next]').last.click()
            visitor.get_by_text('سرمایه‌گذاری', exact=True).last.wait_for()
            check('last similar listing opens purchase', visitor.url.endswith('/ai-chat'))
            visitor.close()
            guest = browser.new_page(viewport={'width':390, 'height':844})
            guest.set_default_timeout(12000)
            guest.goto(BASE + '/ai-chat?story=' + similar_id)
            guest.locator('[data-story-next]').first.click()
            guest.fill('#contact-name', 'کاربر لینک')
            guest.fill('#contact-mobile', '09121230014')
            guest.click('#contact-form button[type="submit"]')
            guest.locator('[data-story-next]').nth(2).wait_for()
            check('smart link resumes selected listings after registration',
                  guest.locator('[data-story-next]').all_text_contents() ==
                  ['فایل بعدی','فایل بعدی','شروع جست‌وجوی خرید'])
            guest.goto(BASE + '/ai-chat?story=' + normal_id)
            guest.locator('[data-story-next]').first.click()
            guest.get_by_text('سرمایه‌گذاری', exact=True).last.wait_for()
            check('normal listing end starts purchase', guest.url.endswith('/ai-chat'))
            guest.close()

        # ---------- scroll: no layout shift when to-bottom appears ----------
        scroll_ctx = browser.new_context(viewport={'width': 390, 'height': 640})
        scroll_ctx.add_init_script("if(!localStorage.getItem('advisor24-ai-chat-theme-v1'))localStorage.setItem('advisor24-ai-chat-theme-v1','dark')")
        sp = scroll_ctx.new_page()
        sp.goto(BASE + '/ai-chat')
        sp.wait_for_selector('#contact-dialog[open]', timeout=15000)
        sp.fill('#contact-name', 'کاربر اسکرول')
        sp.fill('#contact-mobile', '09121234567')
        sp.click('#contact-form button[type="submit"]')
        sp.wait_for_selector('#contact-dialog', state='hidden', timeout=15000)
        stoken = {c['name']: c['value'] for c in scroll_ctx.cookies()}.get('advisor24_org_chat_session')
        for i in range(8):
            store.append_central_message(stoken, {
                'id': f'scroll-msg-{i}', 'role': 'assistant',
                'content': ('متن آزمایشی برای بررسی اسکرول و ظاهر شدن دکمهٔ رفتن به آخرین پیام. ' * 6).strip(),
                'status': 'complete',
            })
        sp.reload()
        sp.wait_for_selector('.message[data-id="scroll-msg-7"]', timeout=15000)
        sp.wait_for_timeout(700)
        sp.evaluate("document.querySelector('#scroll-area').scrollTop = 0")
        sp.wait_for_timeout(350)
        to_bottom_visible = sp.locator('#to-bottom').is_visible()
        heights = sp.evaluate("""() => {
            const a = document.querySelector('#scroll-area');
            const c = document.querySelector('.composer-area');
            const cs = getComputedStyle(c);
            return {client: a.clientHeight, scroll: a.scrollHeight, composerPos: cs.position, composerH: c.getBoundingClientRect().height};
        }""")
        sp.screenshot(path=str(OUT / '19-scroll-to-bottom-button.png'))
        check('to-bottom appears after scrolling up', to_bottom_visible)
        check('to-bottom does not shrink scroll area', heights['composerPos'] == 'absolute' and heights['composerH'] == 0, str(heights))
        sp.locator('#to-bottom').click()
        sp.wait_for_timeout(400)
        at_bottom = sp.evaluate("() => { const a = document.querySelector('#scroll-area'); return a.scrollHeight - a.scrollTop - a.clientHeight < 100; }")
        check('to-bottom jumps to latest message', at_bottom)
        scroll_ctx.close()

        # ---------- loader error state ----------
        err_ctx = browser.new_context(viewport={'width': 390, 'height': 700})
        err_ctx.add_init_script("if(!localStorage.getItem('advisor24-ai-chat-theme-v1'))localStorage.setItem('advisor24-ai-chat-theme-v1','dark')")
        ep = err_ctx.new_page()
        ep.route('**/ai-chat/session', lambda route: route.abort())
        ep.goto(BASE + '/ai-chat')
        ep.wait_for_selector('.page-loader-retry', timeout=15000)
        ep.wait_for_timeout(300)
        ep.screenshot(path=str(OUT / '20-loader-error-retry.png'))
        err_text = ep.locator('#page-loader p').inner_text()
        check('loader shows Persian network error + retry button', 'ارتباط برقرار نشد' in err_text, err_text)
        ep.unroute('**/ai-chat/session')
        ep.locator('.page-loader-retry').click()
        ep.wait_for_selector('#page-loader', state='detached', timeout=15000)
        check('loader retry recovers', True)
        err_ctx.close()

        ctx.close()
    finally:
        browser.close()
        pw.stop()
        server.should_exit = True
        thread.join(timeout=10)
        for p in reversed(patches):
            p.stop()
        story_engine.dispose()
        tmp.cleanup()

    print(f'TOTAL_PROBLEMS={len(PROBLEMS)}')
    for problem in PROBLEMS:
        print(' -', problem)
    return 1 if PROBLEMS else 0


if __name__ == '__main__':
    sys.exit(main())

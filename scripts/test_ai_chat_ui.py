"""Real Chromium + local ASGI server; deterministic streaming provider fixture."""
import asyncio
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import uvicorn
from playwright.sync_api import sync_playwright, expect
from apps.web.ai_chat_app import app
from apps.web import ai_chat_routes as routes
from core.ai_chat_store import ChatStore
from core.ai_provider import AIError

MARKDOWN = '''## راهنمای خرید
**بودجه** و *محله* مهم است.
- سند
- بازدید
1. بررسی
2. انتخاب
[پیوند امن](https://example.com)
[خطر](javascript:alert(1))
<img src=x onerror=alert(1)>
`price`
```js
const price = 10;
```
| محله | ویژگی |
| --- | --- |
| رشدیه | بررسی حضوری |
- 
'''
CANCELLED = threading.Event()


async def fixture(history):
    prompt = history[-1]['content']
    try:
        await asyncio.sleep(.35)
        yield {'mode':'stream'}
        content = MARKDOWN if 'markdown' in prompt else ('متن پاسخ تبریز. ' * (200 if 'long' in prompt else 10))
        for i in range(0, len(content), 18):
            yield {'text':content[i:i + 18]}
            await asyncio.sleep(.04)
            if 'error' in prompt and i > 36:
                raise AIError('provider_error')
    except asyncio.CancelledError:
        CANCELLED.set()
        raise


class BrowserTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.store = ChatStore(Path(cls.temp.name) / 'chat.sqlite3')
        cls.store_patch = patch.object(routes, 'store', return_value=cls.store)
        cls.provider_patch = patch.object(routes, 'stream_answer', fixture)
        cls.store_patch.start(); cls.provider_patch.start()
        cls.server = uvicorn.Server(uvicorn.Config(app, host='127.0.0.1', port=8093, log_level='error', access_log=False))
        cls.thread = threading.Thread(target=cls.server.run, daemon=True)
        cls.thread.start()
        for _ in range(100):
            if cls.server.started: break
            time.sleep(.05)
        cls.playwright = sync_playwright().start()
        cls.browser = cls.playwright.chromium.launch()

    @classmethod
    def tearDownClass(cls):
        cls.browser.close(); cls.playwright.stop()
        cls.server.should_exit = True; cls.thread.join(timeout=10)
        cls.provider_patch.stop(); cls.store_patch.stop(); cls.temp.cleanup()

    def setUp(self):
        with self.store.connect() as db:
            db.execute('DELETE FROM quotas')
        CANCELLED.clear()
        self.context = self.browser.new_context(viewport={'width':1280, 'height':900})
        self.page = self.context.new_page()
        self.errors = []
        self.page.on('pageerror', lambda error: self.errors.append(str(error)))
        self.page.goto('http://127.0.0.1:8093/ai-chat')
        expect(self.page.locator('#prompt')).to_be_enabled()

    def tearDown(self):
        self.context.close()
        self.assertEqual(self.errors, [])

    def send(self, text='سلام'):
        self.page.locator('#prompt').fill(text)
        self.page.locator('#send').click()

    def complete(self):
        expect(self.page.locator('#stop')).to_be_hidden(timeout=15000)

    def test_owned_public_link_streams_through_its_own_api(self):
        from core.ai_chat_crm import ChatCRM
        from core.ai_chat_schema import migrate

        with tempfile.TemporaryDirectory() as directory:
            scoped = ChatStore(Path(directory) / "owned.sqlite3")
            migrate(scoped.path)
            service = ChatCRM(scoped).configure_service(
                11, "fixture", "1100", 1, "fixture", enabled=True, link_enabled=True,
            )
            with patch.object(routes, "store", return_value=scoped):
                app.state.ai_chat_public_owner = lambda row: row["id"] == service["id"]
                try:
                    self.page.goto("http://127.0.0.1:8093/ai-chat/s/" + service["public_key"])
                    expect(self.page.locator("#prompt")).to_be_enabled()
                    self.send("owned browser fixture")
                    expect(self.page.locator(".message.assistant .content")).not_to_be_empty()
                    self.complete()
                    self.page.reload()
                    expect(self.page.locator(".message.user")).to_contain_text("owned browser fixture")
                finally:
                    del app.state.ai_chat_public_owner

    def test_desktop_and_mobile_layouts(self):
        for width in [320, 375, 390, 768, 1280]:
            self.page.set_viewport_size({'width':width, 'height':844})
            for _ in range(20):
                if abs(self.page.locator('.app').bounding_box()['height'] - 844) < 1: break
                self.page.wait_for_timeout(50)
            self.assertEqual(self.page.locator('html').get_attribute('dir'), 'rtl')
            self.assertTrue(self.page.evaluate('document.documentElement.scrollWidth <= innerWidth'))
            box = self.page.locator('#composer').bounding_box()
            self.assertLessEqual(box['y'] + box['height'], 844)
        output = Path('.ui-work/ai-chat'); output.mkdir(parents=True, exist_ok=True)
        self.page.screenshot(path=str(output / 'desktop.png'))
        self.page.set_viewport_size({'width':390,'height':844})
        self.page.screenshot(path=str(output / 'mobile.png'))

    def test_suggestion_populates(self):
        self.page.locator('[data-prompt]').first.click()
        expect(self.page.locator('#prompt')).to_have_value('با بودجه ۱۰ میلیارد در تبریز کجا می‌توانم خانه بخرم؟')
        expect(self.page.locator('#send')).to_be_enabled()

    def test_immediate_message_typing_and_incremental_stream(self):
        self.send('long')
        expect(self.page.locator('.user')).to_have_count(1)
        expect(self.page.locator('.typing')).to_be_visible()
        expect(self.page.locator('.assistant .content')).to_contain_text('تبریز')
        initial = self.page.locator('.assistant .content').inner_text()
        self.page.wait_for_timeout(250)
        self.assertGreater(len(self.page.locator('.assistant .content').inner_text()), len(initial))
        expect(self.page.locator('.typing')).to_have_count(0)
        self.complete()
        expect(self.page.locator('.assistant')).to_have_count(1)

    def test_stop_cancels_upstream_and_preserves_partial(self):
        self.send('long')
        expect(self.page.locator('.assistant .content')).to_contain_text('تبریز')
        self.page.locator('#stop').click()
        self.assertTrue(CANCELLED.wait(5))
        self.complete()
        content = self.page.locator('.assistant .content').inner_text()
        self.assertGreater(len(content), 0)
        self.page.reload()
        expect(self.page.locator('.assistant .content')).to_contain_text('تبریز')
        expect(self.page.locator('.message-status')).to_have_text('پاسخ ناتمام')

    def test_refresh_and_followup(self):
        self.send(); self.complete(); self.page.reload()
        expect(self.page.locator('.assistant')).to_have_count(1)
        self.send('سؤال بعدی'); self.complete()
        expect(self.page.locator('.user')).to_have_count(2)
        expect(self.page.locator('.assistant')).to_have_count(2)

    def test_new_chat(self):
        self.send(); self.complete()
        self.page.locator('#new-chat').click(); self.page.locator('#confirm-reset').click()
        expect(self.page.locator('#welcome')).to_be_visible()
        expect(self.page.locator('.message')).to_have_count(0)

    def test_retry_does_not_duplicate(self):
        self.send(); self.complete()
        self.page.locator('[data-retry]').click(); self.complete()
        expect(self.page.locator('.user')).to_have_count(1)
        expect(self.page.locator('.assistant')).to_have_count(1)

    def test_markdown_is_safe_and_formatted(self):
        self.send('markdown'); self.complete()
        content = self.page.locator('.assistant .content')
        for selector in ['h2','strong','em','ul','ol','pre','code','table','a']:
            self.assertGreater(content.locator(selector).count(), 0)
        expect(content.locator('img,script,iframe')).to_have_count(0)
        expect(content.locator('a[href^="javascript:"]')).to_have_count(0)
        expect(content).to_contain_text('<img src=x onerror=alert(1)>')

    def test_error_partial_and_retry(self):
        self.send('error'); self.complete()
        expect(self.page.locator('#notice')).to_contain_text('دریافت پاسخ کامل نشد')
        expect(self.page.locator('.assistant .content')).to_contain_text('تبریز')
        expect(self.page.locator('[data-retry]')).to_be_enabled()

    def test_enter_and_shift_enter(self):
        self.page.locator('#prompt').fill('خط اول')
        self.page.locator('#prompt').press('Shift+Enter')
        self.page.locator('#prompt').press('x')
        expect(self.page.locator('#prompt')).to_have_value('خط اول\nx')
        self.page.locator('#prompt').press('Enter'); self.complete()
        expect(self.page.locator('.user')).to_have_count(1)

    def test_manual_scroll_is_respected(self):
        self.page.set_viewport_size({'width':390,'height':600})
        self.send('long')
        for _ in range(100):
            if self.page.locator('#scroll-area').evaluate('(node) => node.scrollHeight - node.clientHeight > 300'): break
            self.page.wait_for_timeout(50)
        self.page.locator('#scroll-area').evaluate('(node) => {node.scrollTop = 0; node.dispatchEvent(new Event("scroll"));}')
        self.page.wait_for_timeout(300)
        self.assertEqual(self.page.locator('#scroll-area').evaluate('(node) => node.scrollTop'), 0)
        expect(self.page.locator('#to-bottom')).to_be_visible()
        self.page.locator('#to-bottom').click()
        self.assertGreater(self.page.locator('#scroll-area').evaluate('(node) => node.scrollTop'), 0)
        self.page.locator('#stop').click(); self.complete()

    def test_other_browser_has_no_messages(self):
        self.send(); self.complete()
        other = self.browser.new_context()
        page = other.new_page(); page.goto('http://127.0.0.1:8093/ai-chat')
        expect(page.locator('#prompt')).to_be_enabled()
        expect(page.locator('.message')).to_have_count(0)
        other.close()

    def test_stop_before_first_token(self):
        self.send('long')
        expect(self.page.locator('.typing')).to_be_visible()
        self.page.locator('#stop').click()
        self.complete()
        self.page.reload()
        expect(self.page.locator('#prompt')).to_be_enabled()
        expect(self.page.locator('#stop')).to_be_hidden()

    def test_copy_response(self):
        self.context.grant_permissions(['clipboard-read', 'clipboard-write'])
        self.send(); self.complete()
        self.page.get_by_role('button', name='کپی پاسخ', exact=True).click()
        copied = self.page.evaluate('navigator.clipboard.readText()')
        self.assertIn('متن پاسخ تبریز', copied)

    def test_mobile_keyboard_resize_keeps_composer_visible(self):
        self.page.set_viewport_size({'width':390,'height':844})
        self.page.locator('#prompt').focus()
        self.page.set_viewport_size({'width':390,'height':420})
        for _ in range(20):
            if self.page.locator('#composer').bounding_box()['y'] < 420: break
            self.page.wait_for_timeout(50)
        box = self.page.locator('#composer').bounding_box()
        self.assertLessEqual(box['y'] + box['height'], 420)


if __name__ == '__main__':
    unittest.main()

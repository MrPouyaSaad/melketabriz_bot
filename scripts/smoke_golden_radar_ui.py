"""Real Chromium tests with a disposable database and mocked property API.

Requires optional test packages: playwright and uvicorn; browser binaries must
already be installed. No existing server, database or credentials are used.
"""
from __future__ import annotations

from pathlib import Path
import socket
import sys
import threading
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import smoke_golden_radar as fixture
from playwright.sync_api import sync_playwright, expect
import uvicorn


class RadarUI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixture.ServiceTests.setUpClass()
        cls.actor = fixture.ServiceTests.admin
        cls.mock = patch.object(fixture.radar.selection, "select_codes", side_effect=fixture.selected)
        cls.mock.start()
        cls.items = fixture.radar.analyze("radar_a", cls.actor, ["48003", "58629", "77788"])["items"]
        for row in cls.items[:2]:
            fixture.radar.revise("radar_a",cls.actor,row["id"],1,action="draft",assessment=fixture.complete())
        cls.socket = socket.socket()
        cls.socket.bind(("127.0.0.1",0))
        cls.port = cls.socket.getsockname()[1]
        cls.base = f"http://127.0.0.1:{cls.port}"
        cls.server = uvicorn.Server(uvicorn.Config(fixture.web.app,host="127.0.0.1",port=cls.port,log_level="error"))
        cls.thread = threading.Thread(target=cls.server.run,kwargs={"sockets":[cls.socket]},daemon=True)
        cls.thread.start()
        deadline = time.monotonic()+15
        while not cls.server.started and time.monotonic()<deadline: time.sleep(.05)
        if not cls.server.started: raise RuntimeError("Isolated preview did not start")
        cls.playwright = sync_playwright().start()
        cls.browser = cls.playwright.chromium.launch(headless=True)

    @classmethod
    def tearDownClass(cls):
        cls.browser.close(); cls.playwright.stop()
        cls.server.should_exit = True; cls.thread.join(timeout=10); cls.socket.close()
        cls.mock.stop(); fixture.engine.dispose(); fixture.TEMP.cleanup()

    def setUp(self):
        self.context = self.browser.new_context(viewport={"width":1440,"height":1000})
        # Deny ALL non-fixture requests, including accidental third-party assets.
        self.context.route("**/*",lambda route: route.continue_() if route.request.url.startswith(self.base+"/") else route.abort())
        self.context.add_cookies([{"name":fixture.SESSION_COOKIE,"value":fixture.issue_session(self.actor["owner_id"],"superadmin",600),"url":self.base}])
        self.page = self.context.new_page()
        self.errors = []
        self.page.on("pageerror",lambda error:self.errors.append(str(error)))
        self.open(self.page)

    def tearDown(self):
        self.context.close()
        self.assertEqual(self.errors,[])

    def open(self,page):
        page.goto(self.base+"/panel/golden-radar?environment=test&bot_id=radar_a")
        expect(page.locator('.radar-card').first).to_be_visible()

    def review(self,page,item):
        page.locator(f'[data-open="{item["id"]}"].primary').click()
        expect(page.locator('#radar-detail')).to_be_visible()
        expect(page.locator('.radar-factor-tabs button')).to_have_count(7)

    def test_01_responsive_grid_and_factor_navigation(self):
        self.review(self.page,self.items[0])
        for width in (320,390,768,1440,1920):
            self.page.set_viewport_size({"width":width,"height":900})
            facts = self.page.evaluate("""() => ({overflow:document.documentElement.scrollWidth>innerWidth,
                visible:[...document.querySelectorAll('[data-factor]')].filter(e=>!e.hidden).length,
                direction:getComputedStyle(document.documentElement).direction,
                columns:getComputedStyle(document.querySelector('.radar-cards')).gridTemplateColumns.split(' ').length})""")
            self.assertFalse(facts['overflow'],f"overflow at {width}")
            self.assertEqual(facts['visible'],1); self.assertEqual(facts['direction'],'rtl')
            self.assertEqual(facts['columns'],1 if width<1101 else 3 if width>=1600 else 2)
        self.page.locator('.radar-factor-tabs button').nth(6).click()
        expect(self.page.locator('[data-factor="visit"]')).to_be_visible()
        expect(self.page.locator('[data-factor="legal"]')).to_be_hidden()

    def test_02_unknown_cannot_be_confirmed_golden(self):
        self.review(self.page,self.items[2])
        expect(self.page.locator('#radar-detail')).to_contain_text('امتیاز کل محاسبه نشده')
        self.page.locator('#radar-human-class').select_option('confirmed_golden')
        self.page.locator('#radar-reason').fill('آزمون منع تأیید با اطلاعات نامشخص')
        self.page.locator('button[value="confirm"]').click()
        expect(self.page.locator('#radar-status')).to_contain_text('طلایی نهایی نیازمند')
        self.assertEqual(fixture.radar.detail('radar_a',self.actor,self.items[2]['id'])['version'],1)

    def test_03_confirmation_note_and_history(self):
        self.review(self.page,self.items[0])
        self.page.locator('#radar-human-class').select_option('confirmed_golden')
        self.page.locator('#radar-reason').fill('تأیید انسانی در مرورگر ایزوله')
        self.page.locator('button[value="confirm"]').click()
        expect(self.page.locator('#radar-status')).to_contain_text('نسخه جدید')
        result = fixture.radar.detail('radar_a',self.actor,self.items[0]['id'])
        self.assertEqual(result['human_classification'],'confirmed_golden')
        self.page.locator('#radar-reason').fill('هماهنگی بازدید؛ صرفاً یادداشت بدون ارسال')
        self.page.locator('button[value="note"]').click()
        expect(self.page.locator('#radar-status')).to_contain_text('هیچ پیام یا زمان‌بندی')
        self.assertEqual(fixture.radar.detail('radar_a',self.actor,self.items[0]['id'])['human_classification'],'confirmed_golden')
        self.page.locator('#radar-detail > details > summary').click()
        expect(self.page.locator('#radar-detail')).to_contain_text('تأیید انسانی در مرورگر ایزوله')

    def test_04_concurrent_browser_edits(self):
        other = self.context.new_page(); self.open(other)
        self.review(self.page,self.items[1]); self.review(other,self.items[1])
        self.page.locator('#radar-reason').fill('یادداشت پنجره اول')
        self.page.locator('button[value="note"]').click()
        expect(self.page.locator('#radar-status')).to_contain_text('ثبت شد')
        other.locator('#radar-reason').fill('ویرایش هم‌زمان پنجره دوم')
        other.locator('button[value="note"]').click()
        expect(other.locator('#radar-status')).to_contain_text('نسخه تغییر کرده')
        other.close()

    def test_05_rules_version_save(self):
        self.page.locator('#radar-rules').click()
        expect(self.page.locator('#radar-rule-panel')).to_be_visible()
        self.page.locator('[data-weight="price"]').fill('40')
        self.page.locator('[data-weight="advantage"]').fill('30')
        self.page.locator('#radar-rules-reason').fill('تنظیم قواعد آزمایشی توسط مدیر')
        self.page.locator('#radar-rules-form button[type="submit"]').click()
        expect(self.page.locator('#radar-status')).to_contain_text('قواعد ثبت شد')
        self.assertEqual(fixture.radar.get_rules('radar_a',self.actor)['version'],1)

    def test_06_batch_analysis_and_bot_isolation(self):
        self.page.locator('#radar-codes').fill('88001، 88002، 999')
        self.page.locator('#radar-analyze').click()
        expect(self.page.locator('#radar-status')).to_contain_text('999')
        expect(self.page.locator('.radar-card')).to_have_count(5)
        self.page.locator('#radar-bot').select_option('radar_b')
        expect(self.page.locator('.radar-card')).to_have_count(0)
        expect(self.page.locator('#radar-cards')).to_contain_text('فرصتی برای این فیلتر')
        self.page.locator('#radar-bot').select_option('radar_off')
        expect(self.page.locator('#radar-status')).to_contain_text('غیرفعال')
        expect(self.page.locator('#radar-detail')).to_be_hidden()


if __name__ == '__main__':
    unittest.main(verbosity=2)

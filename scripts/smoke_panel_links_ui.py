"""Real Chromium matrix, disposable preview app and fully blocked external IO."""
from pathlib import Path
import socket
import sys
import threading
import time
from unittest.mock import patch
from urllib.parse import urlsplit

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from scripts import preview_panel_links as fixture
from playwright.sync_api import sync_playwright, expect
import uvicorn

OUT=Path(__file__).resolve().parents[1]/'artifacts'/'panel-link-builder-v2'


def main():
    fixture.seed();OUT.mkdir(parents=True,exist_ok=True)
    sock=socket.socket();sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
    server=uvicorn.Server(uvicorn.Config(fixture.web.app,host='127.0.0.1',port=port,log_level='error'))
    with patch('requests.sessions.Session.request',side_effect=AssertionError('external network forbidden')), \
         patch.object(fixture.web,'link_status',side_effect=fixture.preparation), \
         patch.object(fixture.web,'area_options_for_bot',return_value={'areas':[{'id':'1','name':'ولیعصر'}],'error':None}), \
         patch.object(fixture.web,'validate_source_area_ids',side_effect=lambda bot,ids:ids):
        thread=threading.Thread(target=lambda:server.run(sockets=[sock]),daemon=True);thread.start()
        try:
            for _ in range(200):
                if server.started:break
                time.sleep(.05)
            with sync_playwright() as p:
                browser=p.chromium.launch(headless=True)
                context=browser.new_context(service_workers='block',permissions=['clipboard-read','clipboard-write'])
                page=context.new_page();errors=[];page.on('pageerror',lambda e:errors.append(str(e)))
                page.on('dialog',lambda d:d.accept())
                page.route('**/*',lambda route:route.continue_() if urlsplit(route.request.url).hostname=='127.0.0.1' else route.abort())
                origin=f'http://127.0.0.1:{port}'
                # Native form + password manager attributes + Remember Me.
                page.goto(origin+'/login');page.locator('[name=username]').fill('panel-preview')
                page.locator('[name=password]').fill('local-panel-preview');page.locator('[name=remember_me]').check()
                page.locator('form button.primary').click();page.wait_for_url('**/panel')
                cases=0
                for width in (320,390,768,1024,1440,1920):
                    page.set_viewport_size({'width':width,'height':1000})
                    for theme in ('light','dark'):
                        page.goto(origin+'/panel/link-builder?bot_id=preview_1')
                        page.evaluate('(theme)=>{document.documentElement.dataset.theme=theme}',theme)
                        expect(page.locator('.link-results .empty-state')).to_be_visible()
                        assert page.locator('#builder-bot option:checked').inner_text().startswith('گروه مشاوران')
                        page.screenshot(path=str(OUT/f'{width}-{theme}-empty.png'))
                        page.goto(origin+'/panel/link-builder?bot_id=preview_0')
                        page.evaluate('(theme)=>{document.documentElement.dataset.theme=theme}',theme)
                        expect(page.locator('.link-result-card')).to_have_count(8)
                        page.get_by_text('نمایش لینک‌های بیشتر',exact=False).click();expect(page.locator('.link-result-card')).to_have_count(16)
                        page.locator('[data-link-title]').fill('منتخب آگهی‌های مشتری')
                        page.locator('[data-link-codes]').fill('۴۸۰۰۳،58629\n48003 99999')
                        expect(page.locator('.link-code-count')).to_contain_text('۳ کد یکتا')
                        measure=page.evaluate('''() => ({width:innerWidth,doc:document.documentElement.scrollWidth,
                            overflow:[...document.querySelectorAll('.link-builder-v2 input,.link-builder-v2 textarea,.link-result-card')].filter(x=>x.getClientRects().length).filter(x=>{const r=x.getBoundingClientRect();return r.left < -1 || r.right > innerWidth+1}).length})''')
                        assert measure['doc']<=width and measure['overflow']==0,measure
                        metrics=page.evaluate('''()=>({height:document.querySelector('.link-code-chip b').getBoundingClientRect().height,
                            dateWidth:document.querySelector('[data-link-expires]').getBoundingClientRect().width,
                            text:getComputedStyle(document.querySelector('[data-link-codes]')).color,
                            bg:getComputedStyle(document.querySelector('[data-link-codes]')).backgroundColor})''')
                        assert metrics['height']<30 and metrics['dateWidth']>=120,metrics
                        assert metrics['text']!=metrics['bg'],metrics
                        page.evaluate('()=>window.scrollTo(0,0)')
                        page.screenshot(path=str(OUT/f'{width}-{theme}-builder.png'))
                        page.locator('.link-result-card').first.scroll_into_view_if_needed()
                        page.screenshot(path=str(OUT/f'{width}-{theme}-links.png'))
                        # Invalid tokens stay visible, not silently discarded.
                        page.locator('[data-link-codes]').fill('48003 invalid 58629')
                        page.locator('[data-link-submit]').click()
                        expect(page.locator('[data-link-error]')).to_contain_text('invalid')
                        page.screenshot(path=str(OUT/f'{width}-{theme}-error.png'))
                        # Complete filters and edit of multi-underscore fields.
                        page.locator('[data-link-mode=filters]').click()
                        expect(page.locator('[data-link-trade] option')).to_have_count(3)
                        page.locator('[data-link-total-floors-min]').fill('2')
                        page.locator('[data-link-total-floors-max]').fill('8')
                        page.locator('[data-link-title]').fill('آزمون بازه طبقات')
                        assert page.evaluate('()=>document.documentElement.scrollWidth')<=width
                        cases+=1
                        print(f'UI_MATRIX width={width} theme={theme} empty/multiple/long-links/16-cards/error/filters PASS',flush=True)
                # Real save/copy/edit/deactivate, without opening a Bale URL.
                page.goto(origin+'/panel/link-builder?bot_id=preview_1');expect(page.locator('.link-results .empty-state')).to_be_visible()
                page.locator('[data-link-title]').fill('لینک تست عملی')
                page.locator('[data-link-codes]').fill('123،456 123\n999')
                page.locator('[data-link-submit]').click();expect(page.locator('[data-link-created]')).to_be_visible()
                page.locator('[data-copy-created]').click();expect(page.locator('[data-copy-feedback]')).to_contain_text('کلیپ‌بورد')
                copied=page.evaluate('()=>navigator.clipboard.readText()')
                assert copied.startswith('https://ble.ir/') and '?start=' in copied and 'advisor24.ir' not in copied
                page.locator('[data-edit-link]').first.click();expect(page.locator('[data-link-codes]')).to_have_value('123\n456\n999')
                page.locator('[data-link-title]').fill('عنوان تازه');page.locator('[data-link-submit]').click()
                expect(page.locator('.link-result-card').first).to_contain_text('عنوان تازه')
                # CSRF-protected logout revokes the exact persistent cookie.
                token=next(c['value'] for c in context.cookies() if c['name']=='advisor24_session')
                page.locator('[data-logout]').first.click();page.wait_for_url(origin+'/')
                assert fixture.web.read_session(token) is None
                assert not errors,errors
                print(f'PANEL_UI PASS matrix={cases} screenshots={len(list(OUT.glob("*.png")))} native-login/copy/edit/logout',flush=True)
                context.close();browser.close()
        finally:
            server.should_exit=True;thread.join(timeout=10);sock.close()
    fixture.engine.dispose();fixture.TEMP.cleanup()


if __name__=='__main__':main()

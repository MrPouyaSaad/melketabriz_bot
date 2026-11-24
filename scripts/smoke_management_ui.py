"""Real local Chromium, temporary DB, mocked Bale. Never starts a bot worker."""
from pathlib import Path
import socket
import threading
import time
from urllib.parse import urlsplit
from unittest.mock import patch
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from scripts import smoke_management as fixture
from playwright.sync_api import sync_playwright,expect
import uvicorn

OUT=Path(__file__).resolve().parents[1]/'artifacts'/'management-v2'


def main():
    fixture.Tests.setUpClass();case=fixture.Tests();case.setUp();OUT.mkdir(parents=True,exist_ok=True)
    sock=socket.socket();sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
    server=uvicorn.Server(uvicorn.Config(fixture.web.app,host='127.0.0.1',port=port,log_level='error'))
    thread=threading.Thread(target=lambda:server.run(sockets=[sock]),daemon=True)
    try:
        with patch.object(fixture.D,'default_client_factory',fixture.Bale):
            thread.start()
            for _ in range(200):
                if server.started:break
                time.sleep(.05)
            with sync_playwright() as p:
                browser=p.chromium.launch(headless=True);context=browser.new_context(service_workers='block',permissions=['clipboard-read','clipboard-write'])
                page=context.new_page();page.emulate_media(reduced_motion='reduce');errors=[];page.on('pageerror',lambda e:errors.append(str(e)));page.on('dialog',lambda d:d.accept())
                page.route('**/*',lambda r:r.continue_() if urlsplit(r.request.url).hostname=='127.0.0.1' else r.abort())
                origin=f'http://127.0.0.1:{port}'
                page.goto(origin+'/login');page.locator('[name=username]').fill('owner');page.locator('[name=password]').fill('local-test');page.locator('form button.primary').click();page.wait_for_url('**/panel')
                page.goto(origin+'/panel/management');expect(page.locator('#management-grants input')).to_have_count(len(fixture.A.PERMISSIONS)-1)
                form=page.locator('[data-operation="admin.invite"]');form.locator('[name=bale_user_id]').fill('303');form.locator('[value="links.view"]').check();form.locator('button').click()
                expect(page.locator('#management-status')).to_contain_text('/accept_admin ')
                expect(page.locator('#management-admins')).to_contain_text('303')
                form=page.locator('[data-operation="destination.resolve"]');form.locator('[name=identifier]').fill('https://ble.ir/managed_channel');form.locator('button').click()
                expect(page.locator('#management-destinations')).to_contain_text('کانال آزمایشی')
                expect(page.locator('#management-targets input')).to_have_count(0)
                page.locator('#management-destinations').get_by_role('button',name='تأیید و ذخیره',exact=True).click();expect(page.locator('#management-targets input')).to_have_count(1)
                form=page.locator('[data-operation="link.create"]');form.locator('[name=codes]').fill('123،456 123');form.locator('button').click();expect(page.locator('#management-status')).to_contain_text('https://ble.ir/managed_a_bot?start=')
                for width in (320,390,768,1024,1440,1920):
                    for theme in ('light','dark'):
                        page.set_viewport_size({'width':width,'height':1000});page.evaluate('(t)=>{document.documentElement.dataset.theme=t;scrollTo(0,0)}',theme)
                        assert page.evaluate('()=>document.documentElement.scrollWidth')<=width,(width,theme)
                        assert page.locator('#management-app').evaluate('(r)=>{const b=r.getBoundingClientRect();return b.left>=0&&b.right<=innerWidth+1}')
                        await_paint='()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)))'
                        page.evaluate(await_paint);page.wait_for_timeout(200)
                        if width<768: assert page.locator('.sidebar').evaluate('(r)=>r.getBoundingClientRect().left>=innerWidth')
                        page.screenshot(path=str(OUT/f'{width}-{theme}.png'),animations='disabled')
                        print(f'MANAGEMENT_UI {width} {theme} PASS',flush=True)
                assert not errors,errors
                context.close();browser.close()
        print('MANAGEMENT_UI PASS invitation/resolve/explicit-confirm/link/12-viewports; external IO blocked',flush=True)
    finally:
        server.should_exit=True;thread.join(timeout=10);sock.close();case.tearDown();fixture.engine.dispose();fixture.TEMP.cleanup()


if __name__=='__main__':main()

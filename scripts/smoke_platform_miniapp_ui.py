"""Headless central frontend checks; every HTTP request is fulfilled locally."""
from pathlib import Path
import json
from urllib.parse import urlsplit, parse_qs

from jinja2 import Environment, FileSystemLoader, select_autoescape
from playwright.sync_api import sync_playwright, expect

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / 'apps' / 'web'


def main():
    html = Environment(loader=FileSystemLoader(WEB / 'templates'), autoescape=select_autoescape()).get_template('platform_miniapp.html').render(launch='one-time-test', local_browser_mode=True)
    permissions = 'admins.view admins.manage destinations.view destinations.create destinations.verify destinations.manage links.view links.create links.manage publishing.view publishing.create publishing.edit publishing.cancel analytics.view requests.view requests.manage settings.view settings.edit'.split()
    def snapshot(bot):
        return {'bot_id':bot, 'tenant':{'bot_id':bot,'display_name':f'Bot {bot}','tenant_id':bot,'status':'active'},
                'permissions':permissions,'permission_choices':['links.view'],'guide':'Guide', 'admins':[], 'destinations':[],
                'jobs':[], 'links':[], 'analytics':{'users':1,'events':2}, 'requests':[], 'settings':{}}
    items = [{'bot_id':bot, 'name':f'Bot {bot}', 'username':f'{bot}_bot','status':'active', 'subscription':'active','features':{'scheduled_channel_publishing':True}} for bot in ('a','b')]
    calls, errors, held = [], [], []
    delay_snapshot = False
    revoked = False
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(viewport={'width':390,'height':844}, service_workers='block')
        context.add_cookies([{'name':'advisor24_miniapp_csrf','value':'test-csrf','url':'http://central.test'}])
        page = context.new_page()
        page.on('pageerror', lambda error: errors.append(str(error)))
        def route(request_route):
            request = request_route.request
            parsed = urlsplit(request.url)
            assert parsed.hostname == 'central.test', f'External IO forbidden: {parsed.hostname}'
            path = parsed.path
            calls.append((path, request.post_data_json if request.method == 'POST' else None))
            def respond(data):
                request_route.fulfill(status=200, content_type='application/json', body=json.dumps(data))
            if path == '/miniapp/central':
                request_route.fulfill(status=200, content_type='text/html', body=html if parsed.query else html.replace('data-launch="one-time-test"', 'data-launch=""'))
            elif path.startswith('/static/'):
                file = WEB / path.lstrip('/')
                request_route.fulfill(status=200, content_type='text/javascript' if file.suffix == '.js' else 'text/css', body=file.read_bytes() if file.exists() else b'')
            elif path == '/api/miniapp/session':
                assert request.post_data_json['feature'] == 'central'
                assert request.post_data_json['launch'] == 'one-time-test'
                respond({'ok':True})
            elif path == '/api/miniapp/central/bots':
                if revoked:
                    request_route.fulfill(status=403, content_type='application/json', body=json.dumps({'detail':'Access revoked'}))
                    return
                params = parse_qs(parsed.query)
                found = items if not params.get('q') else [items[1]]
                respond({'items':found,'page':1,'pages':1,'total':len(found),'search':params.get('q',[''])[0]})
            elif path.endswith('/logs'):
                assert path == '/api/miniapp/central/tenant/a/logs'
                respond({'items':[{'timestamp':'2026-11-23','level':'ERROR','category':'test','message':'<img src=x onerror=alert(1)> [REDACTED]','technical_detail':'safe detail'}], 'total':1,'page':1,'pages':1})
            elif path.endswith('/action'):
                assert request.post_data_json['csrf_token'] == 'test-csrf'
                if request.post_data_json['operation'] == 'job.preview':
                    respond({'confirmation':'tenant-bound-confirm','sequence':[{'text':'Preview A'}],'selection':{'missing_codes':[]}})
                else:
                    respond({'ok':True})
            elif path.startswith('/api/miniapp/central/tenant/'):
                bot = path.rsplit('/',1)[1]
                if delay_snapshot and bot == 'a':
                    held.append(request_route)
                else:
                    respond(snapshot(bot))
            else:
                raise AssertionError(f'Unexpected request {path}')
        page.route('**/*', route)
        page.goto('http://central.test/miniapp/central?launch=one-time-test')
        expect(page.locator('[data-bale-runtime-diagnostic]')).to_have_count(1)
        expect(page.locator('.central-bot')).to_have_count(2)
        assert 'launch=' not in page.url
        expect(page.locator('#central-next')).to_be_disabled()
        expect(page.locator('#central-bots')).to_contain_text('a_bot')
        page.locator('.central-bot').first.get_by_role('button').click()
        expect(page.locator('#central-tenant-name')).to_have_text('مدیریت بات: Bot a')
        expect(page.locator('#management-app .management-grid > section')).to_have_count(7)
        page.locator('#central-logs-search button').click()
        expect(page.locator('#central-logs')).to_contain_text('[REDACTED]')
        expect(page.locator('#central-logs img')).to_have_count(0)
        for width in (320,375,390,430,768,1100):
            page.set_viewport_size({'width':width,'height':844})
            assert page.evaluate('document.documentElement.scrollWidth <= innerWidth'), width
        # A preview is not a saved program. Switching tenants must erase it and
        # its confirmation token, along with any entered settings or codes.
        form = page.locator('form[data-operation="job.preview"]')
        form.locator('[name=codes]').fill('123')
        form.locator('button').click()
        expect(page.locator('#management-preview')).to_contain_text('Preview A')
        page.locator('[name=advisor_name]').fill('Old tenant text')
        page.locator('#central-switch').click()
        expect(page.locator('.central-bot')).to_have_count(2)
        page.locator('.central-bot').nth(1).get_by_role('button').click()
        expect(page.locator('#central-tenant-name')).to_contain_text('Bot b')
        expect(page.locator('#management-preview')).to_be_empty()
        expect(page.locator('#central-logs')).to_be_empty()
        expect(page.locator('[name=advisor_name]')).to_have_value('')
        expect(form.locator('[name=codes]')).to_have_value('')
        settings = page.locator('form[data-operation="settings.save"]')
        settings.locator('[name=advisor_name]').fill('New B')
        settings.locator('[name=advisor_phone]').fill('09123456789')
        settings.locator('button').click()
        expect(page.locator('#management-status')).to_contain_text('عملیات ثبت شد')
        action_calls = [(path,body) for path,body in calls if path.endswith('/action')]
        assert action_calls[-1][0].endswith('/tenant/b/action')
        assert action_calls[-1][1]['values']['advisor_name'] == 'New B'
        # Hold A's snapshot, select B, then deliver A out of order.
        page.locator('#central-switch').click()
        expect(page.locator('.central-bot')).to_have_count(2)
        delay_snapshot = True
        page.locator('.central-bot').first.get_by_role('button').click()
        page.wait_for_timeout(100)
        assert held
        page.locator('.central-bot').nth(1).get_by_role('button').click()
        expect(page.locator('#central-tenant-name')).to_contain_text('Bot b')
        held.pop().fulfill(status=200, content_type='application/json', body=json.dumps(snapshot('a')))
        page.wait_for_timeout(100)
        expect(page.locator('#central-tenant-name')).to_contain_text('Bot b')
        page.locator('#central-switch').click()
        expect(page.locator('.central-bot')).to_have_count(2)
        page.locator('#central-query').fill('Other')
        page.locator('#central-search button').click()
        expect(page.locator('.central-bot')).to_have_count(1)
        # Return from a tenant app: central cookie authorizes inventory without
        # attempting to redeem an absent/previously consumed launch challenge.
        session_calls = sum(path == '/api/miniapp/session' for path,body in calls)
        page.goto('http://central.test/miniapp/central')
        expect(page.locator('.central-bot')).to_have_count(2)
        assert sum(path == '/api/miniapp/session' for path,body in calls) == session_calls
        revoked = True
        page.locator('#central-search button').click()
        expect(page.locator('#central-status')).to_have_text('دسترسی مدیریت مرکزی برای این حساب تأیید نشد.')
        assert 'Access revoked' not in page.locator('#central-status').text_content()
        expect(page.locator('#central-selector')).to_be_hidden()
        expect(page.locator('#central-tenant')).to_be_hidden()
        assert any(path == '/api/miniapp/central/bots' for path,body in calls)
        assert not errors, errors
        context.close()
        browser.close()
    print('CENTRAL_UI PASS: auth/central return cookie, inventory/search, seven reused forms, 320/375/390/430/768/1100 widths, form/preview/log reset, explicit action target, stale snapshot rejection, inert log HTML, revocation; all HTTP mocked')


if __name__ == '__main__':
    main()

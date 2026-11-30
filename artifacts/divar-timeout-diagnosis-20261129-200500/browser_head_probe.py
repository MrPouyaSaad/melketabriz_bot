"""One bounded Chromium HEAD diagnostic; zero search-page navigations or JavaScript from Divar."""
import json
from pathlib import Path
from playwright.sync_api import sync_playwright

OUT = Path(__file__).resolve().parent
assert not (OUT / "head-probe.json").exists(), "No automatic repeat"
URL = "https://divar.ir/s/tabriz/buy-apartment"
result = {"method":"HEAD", "url":URL, "search_navigations":0, "requests":[], "responses":[]}
netlog = OUT / "head-probe-netlog.json"
with sync_playwright() as p:
    browser = p.chromium.launch(headless=True,args=["--no-proxy-server","--log-net-log="+str(netlog)])
    try:
        page=browser.new_page()
        page.on('request',lambda r:result['requests'].append({'method':r.method,'url':r.url}))
        page.on('response',lambda r:result['responses'].append({'status':r.status,'url':r.url}))
        result['fetch_result']=page.evaluate('''async url => {
          const controller = new AbortController();
          const timer = setTimeout(() => controller.abort(), 10000);
          try { const r = await fetch(url,{method:'HEAD',mode:'no-cors',signal:controller.signal});
            return {completed:true,opaque_status:r.status};
          } catch(e) { return {completed:false,name:e.name,message:e.message}; }
          finally { clearTimeout(timer); }
        }''',URL)
    finally:
        browser.close()
data=json.loads(netlog.read_text(encoding='utf-8'))
names={v:k for k,v in data['constants']['logEventTypes'].items()}
events=[{'type':names.get(e['type']), 'source':e['source'],'phase':e['phase'],'params':e.get('params',{})} for e in data['events']]
result['events']=[e for e in events if any(k in (e['type'] or '') for k in ('HOST_RESOLVER','DNS_TRANSACTION','TCP_CONNECT','SSL_CONNECT','PROXY_RESOLUTION','HTTP_STREAM','URL_REQUEST'))]
(OUT/'head-probe.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
print(json.dumps(result,indent=2))

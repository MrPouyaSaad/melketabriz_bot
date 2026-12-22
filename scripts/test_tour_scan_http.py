"""Opt-in synthetic end-to-end run. Use an isolated staging test invitation only."""
import os
import tempfile
import base64
from pathlib import Path
from playwright.sync_api import sync_playwright
from scripts.test_tour_stitch import fixture

MOCK = """
window.tracks=[];
DeviceOrientationEvent.requestPermission=async()=> 'granted';
navigator.mediaDevices.getUserMedia=async()=>{
 const c=document.createElement('canvas');
 c.width=480;c.height=720;
 window.ctx=c.getContext('2d');
 window.stream=c.captureStream(12);
 tracks.push(stream.getVideoTracks()[0]);
 ctx.fillRect(0,0,480,720);
 return stream;
};
window.point=async({url,yaw,pitch})=>{
 clearInterval(window.loop);
 const img=new Image();
 img.src=url;
 await img.decode();
 ctx.drawImage(img,0,0);
 const send=()=>{ctx.drawImage(img,0,0);dispatchEvent(new DeviceOrientationEvent('deviceorientation',
   {alpha:(360-yaw)%360,beta:90+pitch,gamma:0}));};
 send();
 window.loop=setInterval(send,40);
};
"""


def run(url):
    with tempfile.TemporaryDirectory() as tmp, sync_playwright() as pw:
        paths,meta,_=fixture(Path(tmp),True)
        browser=pw.chromium.launch(args=['--enable-unsafe-swiftshader',*os.getenv('TOUR_BROWSER_FLAGS','').split()])
        p=browser.new_page(viewport={'width':390,'height':844})
        p.set_default_timeout(25000)
        p.on('pageerror',lambda e: print('error',str(e)[:120]))
        p.on('response',lambda r: print('HTTP',r.status,r.request.resource_type) if r.status>=400 else None)
        p.add_init_script(MOCK)
        p.goto(url)
        p.click('#enter')
        p.wait_for_function("typeof window.capStart?.onclick==='function' && !capStart.disabled")
        p.click('#capStart')
        p.wait_for_function('!capStop.hidden')
        print('plan',p.locator('#capPoints i').count())
        for i,(path,m) in enumerate(zip(paths,meta)):
            p.evaluate('point',dict(url='data:image/jpeg;base64,'+base64.b64encode(path.read_bytes()).decode(),
                                    yaw=m['yaw'],pitch=m['pitch']))
            try:
                p.wait_for_function('n=>capPoints.childElementCount===n',arg=len(paths)-i-1,timeout=6500)
            except Exception:
                print(i,p.evaluate('[capHint.textContent,capReadout.textContent,capPoints.childElementCount,capPoints.firstChild?.style.transform]'))
                raise
            if i==0:
                p.click('#capStop')
                assert p.evaluate("tracks.every(t=>t.readyState==='ended')")
                p.reload()
                p.wait_for_function("capPoints.childElementCount===52")
                p.click('#capStart')
                p.wait_for_function('!capStop.hidden')
            if i%10==0: print('frames',i+1)
        p.evaluate('clearInterval(loop)')
        last=''
        for _ in range(600):
            msg=p.locator('#capStep').text_content()
            if msg!=last and 'ارسال تصویر' not in msg: print(msg)
            last=msg
            if p.is_visible('#capRetry'): raise AssertionError(msg)
            if p.is_visible('#capSave'): break
            p.wait_for_timeout(2000)
        assert p.is_visible('#capSave')
        assert p.locator('#capViewer canvas').count()>0
        p.screenshot(path=str(Path(os.environ['TEMP'])/'a24-preview-bc.png'))
        p.click('#capSave')
        p.wait_for_selector('#capNew')
        p.click('#capBack')
        p.click('#capResults')
        p.wait_for_selector('#capNew')
        print('PASS scan, resume, upload, processing, viewer and confirmation')
        browser.close()


if __name__=='__main__':
    run(os.environ['TOUR_TEST_INVITE'])

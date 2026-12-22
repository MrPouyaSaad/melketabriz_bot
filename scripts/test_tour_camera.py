"""Local Chromium camera and sensor simulation. Run directly with Playwright installed."""
from pathlib import Path
from playwright.sync_api import sync_playwright

PAGE = Path(__file__).resolve().parents[1] / "ai_chat/panels/superadmin/tour-demo/capture.html"
MOCK = """
window.tracks = [];
window.revoked = 0;
const revoke = URL.revokeObjectURL.bind(URL);
URL.revokeObjectURL = url => { revoked++; revoke(url); };
window.permission = 'granted';
window.requests = 0;
DeviceOrientationEvent.requestPermission = async () => {requests++; return permission};
navigator.mediaDevices.getUserMedia = async constraints => {
  if (window.deny) throw new DOMException('Denied','NotAllowedError');
  window.constraints = constraints;
  const c = document.createElement('canvas');
  c.width=360; c.height=640;
  window.source = c;
  const stream=c.captureStream(10);
  tracks.push(stream.getVideoTracks()[0]);
  const ctx=c.getContext('2d');
  for(let i=0;i<360;i+=8){
    ctx.fillStyle=i%16?'#444':'#ccc';
    ctx.fillRect(i,0,8,640);
  }
  return stream;
};
window.send = (alpha,beta=90,gamma=0) =>
  dispatchEvent(new DeviceOrientationEvent('deviceorientation',{alpha,beta,gamma}));
window.feed = (...args) => {
  clearInterval(window.loop);
  send(...args);
  window.loop = setInterval(()=>send(...args),50);
};
"""

def run(browser):
    page = browser.new_page(viewport={"width": 375, "height": 812})
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.set_default_timeout(4500)
    page.add_init_script(MOCK)
    page.goto(PAGE.as_uri()+"?room=Hall")
    js = page.evaluate
    wait = page.wait_for_function
    click = lambda name: page.locator("#cap"+name).click()
    assert js("capRoom.textContent==='Hall' && document.body.scrollHeight<=innerHeight")
    js("window.deny=true")
    click("Start")
    wait("capHint.textContent.includes('رد شد')")
    js("deny=false")
    click("Start")
    wait("!capStop.hidden")
    assert js("requests===2 && constraints.video.facingMode.ideal==='environment'")
    js("feed(359)")
    wait("parseFloat(capRing.style.strokeDashoffset)<90")
    assert js("capProgress.value===0 && capPoints.childElementCount>0")
    js("feed(1)")
    page.wait_for_timeout(110)
    assert js("Math.abs(capPoints.firstChild.getBoundingClientRect().x-innerWidth/2)<35")
    js("clearInterval(loop); send(3); send(1)")
    assert js("capShoot.disabled && capRing.style.strokeDashoffset==='100'")
    js("feed(17)")
    wait("capShoot.disabled && capPoints.firstChild.getBoundingClientRect().x>innerWidth*.7")
    js("feed(110)")
    wait("!capArrow.hidden && capPoints.firstChild.hidden")
    js("feed(359)")
    wait("parseFloat(capRing.style.strokeDashoffset)<90")
    wait("capProgress.value>0")
    click("Again")
    assert js("capProgress.value===0 && capMap.hidden")
    page.set_viewport_size({"width":812,"height":375})
    js("""Object.defineProperty(screen.orientation,'angle',{value:90,configurable:true});
        screen.orientation.dispatchEvent(new Event('change'));feed(89,0,-90)""")
    wait("parseFloat(capRing.style.strokeDashoffset)<90")
    click("Stop")
    assert js("tracks[0].readyState==='ended' && !capVideo.srcObject")
    js("clearInterval(loop); permission='denied'")
    click("Start")
    wait("capShoot.textContent.includes('دستی')")
    js("send(90)")
    assert js("capPoints.hidden && !capShoot.classList.contains('ready')")
    click("Shoot")
    wait("capProgress.value>0")
    click("Stop")
    assert js("capDone.textContent==='۱' && !capStart.hidden")
    click("Exit")
    assert js("capProgress.value>0")
    click("Start")
    wait("!capStop.hidden")
    js("tracks.at(-1).dispatchEvent(new Event('ended'))")
    wait("capHint.textContent.includes('قطع')")
    click("Start")
    wait("!capStop.hidden")
    click("Exit")
    assert js("tracks.length===4 && tracks.every(t=>t.readyState==='ended') && !capVideo.srcObject")
    assert not errors, errors
    print("PASS Chromium simulated permissions, projection, wrap, hold, capture, rotation, manual, disconnect, cleanup")

if __name__ == "__main__":
    with sync_playwright() as pw:
        run(pw.chromium.launch())

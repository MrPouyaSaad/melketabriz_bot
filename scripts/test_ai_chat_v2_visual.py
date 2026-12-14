"""Visual QA for the actual ASGI page. Pass a directory of licensed test JPEGs."""
from pathlib import Path
import sys
import tempfile
import threading
import time
from unittest.mock import patch

import uvicorn
from playwright.sync_api import expect, sync_playwright
from test_ai_chat_sequential_ui import app, routes, ChatStore, MIGRATIONS, migrate, _card, NEXT_LABEL

OUT = Path(".ui-work/v2")
WIDTHS = (390, 506, 320, 360, 430, 1366)


def verify(page, url, images):
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.set_default_timeout(6500)
    page.goto(url)
    page.locator("#contact-dialog").wait_for()

    def capture(stage, widths=WIDTHS):
        page.evaluate("""async () => {
          await document.fonts.ready;
          await Promise.allSettled([...document.images].filter(i => i.complete).map(i => i.decode()));
        }""")
        page.wait_for_timeout(650)
        for width in widths:
            page.set_viewport_size(dict(width=width, height=820 if width == 506 else 844))
            page.wait_for_timeout(70)
            for theme in ("dark", "light"):
                page.evaluate("theme=>document.documentElement.dataset.theme=theme", theme)
                page.wait_for_timeout(50)
                name = OUT / f"{width}-{stage}-{theme}"
                page.screenshot(path=f"{name}.png")
                assert page.evaluate("""() => ['html','#scroll-area','#messages','dialog[open]'].every(s=>{
                  const e=document.querySelector(s);return !e||e.scrollWidth<=e.clientWidth+1
                })"""), name
                if stage == "card":
                    card.screenshot(path=f"{name}-only.png")
                if stage == "start" and width in (390,506):
                    page.locator("main").evaluate("e=>e.style.height=e.scrollHeight+'px'")
                    page.set_viewport_size(dict(width=width,height=page.locator("main").evaluate("e=>e.scrollHeight")))
                    page.screenshot(path=f"{name}-long.png")
                    page.locator("main").evaluate("e=>e.style.height=''")
                    page.set_viewport_size(dict(width=width,height=820 if width==506 else 844))
            if stage == "card":
                coords = card.evaluate("""e=>{
                  const box=s=>e.querySelector(s).getBoundingClientRect();
                  const p=box('.property-card-media'), v=box('.property-card-price');
                  return [p.width/p.height,v.x+v.width/2-p.x-p.width/2,
                    ...['.property-card-price','.listing-primary','.listing-meta'].map(s=>{
                      const r=box(s);return (r.y+r.height/2-p.y)/p.height})]
                }""")
                print(width, coords,flush=True)
                assert abs(coords[0]-.75)<.005 and abs(coords[1])<2
                assert all(abs(a-b)<.02 for a,b in zip(coords[2:],(.73,.84,.94)))
        page.set_viewport_size(dict(width=390,height=844))
        print(stage, errors, flush=True)

    page.wait_for_function("() => document.querySelector('video').currentTime>0")
    page.click("#intro-pause")
    capture("login")
    page.fill("#contact-name","کاربر تست")
    page.fill("#contact-mobile","1234")
    page.click("#contact-form button")
    expect(page.locator("#contact-error")).to_be_visible()
    page.fill("#contact-mobile","09123456789")
    page.click("#contact-form button")
    page.locator(".portrait").wait_for()
    capture("start")
    assert page.evaluate("""()=>document.fonts.check('180 15px Vazirmatn') &&
      getComputedStyle(document.querySelector('.flow-choice-label')).fontWeight==='180'""")
    page.locator(".flow-choice").first.click()
    page.wait_for_timeout(1700)
    capture("conversation")
    photos = [url.split("/ai-chat")[0] + "/static/qa/" + str(i) for i in range(len(images))]
    page.route("**/static/qa/*",lambda r:r.fulfill(path=images[int(r.request.url.split("/")[-1])],content_type="image/jpeg"))
    sample = dict(_card(1), title="آپارتمان ۱۳۸ متری ولیعصر", space=138, space_text="۱۳۸ متر",
                  floor=4, year=1404, units_per_floor=1, total_floors=6, direction="جنوبی",
                  doc_type="تک‌برگ", build_type="شخصی‌ساز",price=50_000_000_000, price_text="۵۰ میلیارد تومان",
                  images=photos, thumbnails=photos)
    msg = dict(id="qa", role="assistant", status="complete", content=" ", cards=[sample], buttons=[NEXT_LABEL])
    state = dict(messages=[msg], flow_enabled=True, input_mode="action_only")
    page.route("**/ai-chat/session",lambda r:r.fulfill(json=state))
    page.route("**/cards/*/details",lambda r:r.fulfill(json=msg["cards"][0]))
    page.reload(wait_until="domcontentloaded",timeout=15000)
    card = page.locator(".property-card").first
    card.wait_for()
    card.evaluate("e=>e.scrollIntoView({block:'center'})")
    capture("card")
    page.evaluate("document.documentElement.style.fontSize='200%'")
    page.set_viewport_size(dict(width=320, height=844))
    page.screenshot(path=str(OUT / "zoom-200.png"))
    assert card.evaluate("e=>e.scrollWidth<=e.clientWidth+1")
    page.evaluate("document.documentElement.style.fontSize=''")
    page.set_viewport_size(dict(width=390, height=844))
    client = page.context.new_cdp_session(page)
    client.send("DOM.enable")
    client.send("CSS.enable")
    node = client.send("DOM.getDocument")["root"]["nodeId"]
    title = client.send("DOM.querySelector", dict(nodeId=node,selector=".property-card-title"))
    fonts = client.send("CSS.getPlatformFontsForNode",title)["fonts"]
    print("font",fonts,flush=True)
    assert any(f["isCustomFont"] and "Vazirmatn" in f["familyName"] for f in fonts)
    page.click(".listing-open")
    capture("gallery")
    page.click("#property-lightbox-next")
    expect(page.locator(".thumb-btn").nth(1)).to_have_attribute("aria-current","true")
    page.click("#tour")
    capture("cinema")
    page.click("#film-play")
    page.click("#tour")
    page.click("#sheet-grip")
    capture("full")
    page.keyboard.press("Escape")
    expect(page.locator("#gallery-title")).to_be_visible()
    page.go_back()
    expect(page.locator("#property-lightbox")).to_be_hidden()
    expect(page.locator(".listing-open")).to_be_focused()
    for photoset in ([],photos[:1],["/static/missing.jpg"]+photos*2):
        print("edge",len(photoset),flush=True)
        msg["cards"] = [dict(sample, images=photoset, thumbnails=photoset, title=sample["title"]*5)]
        msg["buttons"] = []
        page.reload(wait_until="domcontentloaded",timeout=15000)
        expect(page.locator(".listing-jump")).to_be_disabled()
        page.click(".property-card-media")
        if len(photoset)<2:
            expect(page.locator("#tour")).to_be_hidden()
        else:
            expect(page.locator(".pd-slide-retry").first).to_be_visible()
            page.click("#property-lightbox-next")
            expect(page.locator(".pd-slide.is-loaded").first).to_be_visible()
        page.click("#property-lightbox-close")
        page.wait_for_timeout(250)
    page.emulate_media(reduced_motion="reduce")
    msg["cards"] = [sample, dict(sample,code="810002")]
    page.reload(wait_until="domcontentloaded")
    page.locator(".listing-jump").first.click()
    expect(page.locator(".property-card").last).to_be_focused()
    card.locator(".listing-open").click()
    page.click("#tour")
    expect(page.locator("#film-play")).to_be_hidden()
    page.keyboard.press("Escape")
    page.keyboard.press("Escape")
    expect(page.locator("#property-lightbox")).to_be_hidden()
    assert not errors, errors
    print("PASS",flush=True)


def main():
    OUT.mkdir(parents=True,exist_ok=True)
    images = sorted(Path(sys.argv[1]).rglob("*.jpg"))
    assert len(images)>=2
    with tempfile.TemporaryDirectory() as tmp:
        store = ChatStore(Path(tmp)/"chat.sqlite3")
        migrate(store.path,target=len(MIGRATIONS))
        with patch.object(routes,"store",return_value=store), sync_playwright() as pw:
            server = uvicorn.Server(uvicorn.Config(app,host="127.0.0.1",port=0,log_level="error",access_log=False))
            thread = threading.Thread(target=server.run,daemon=True)
            thread.start()
            try:
                for _ in range(150):
                    if server.started:
                        break
                    time.sleep(.05)
                port = server.servers[0].sockets[0].getsockname()[1]
                browser = pw.chromium.launch()
                page = browser.new_page(viewport=dict(width=390,height=844))
                verify(page,f"http://127.0.0.1:{port}/ai-chat",images)
                browser.close()
            finally:
                server.should_exit=True
                thread.join(3)


if __name__ == "__main__":
    main()

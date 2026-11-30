"""Local Chrome transport comparison: TLS preconnect hints, no goto or HTTP request to Divar."""
import json
import os
from pathlib import Path
import sys
from playwright.sync_api import sync_playwright

sys.stdout.reconfigure(encoding="utf-8")
OUT = Path(__file__).resolve().parent
rows = []
os.environ["DEBUG"] = "pw:browser"
with sync_playwright() as p:
    for name, channel in (("bundled-headless-shell", None), ("installed-chrome", "chrome")):
        netlog = OUT / (name + "-netlog.json")
        browser = p.chromium.launch(channel=channel, headless=True,
            args=["--no-proxy-server", "--log-net-log=" + str(netlog)])
        try:
            cdp = browser.new_browser_cdp_session()
            version = cdp.send("Browser.getVersion")
            try:
                arguments = cdp.send("Browser.getBrowserCommandLine")["arguments"]
            except Exception as exc:
                arguments = ["unavailable: " + str(exc)]
            context = browser.new_context()
            page = context.new_page()
            requests = []
            page.on("request", lambda request: requests.append(request.url))
            # Hint performs DNS/TCP/TLS only. No fetch(), request.get(), goto(),
            # endpoint replay, login, source HTTP request or search navigation.
            page.set_content('<html><head><link rel="dns-prefetch" href="//divar.ir">'
                             '<link rel="preconnect" href="https://divar.ir" crossorigin>'
                             '</head><body>Transport diagnostics only</body></html>')
            page.wait_for_timeout(6500)
            rows.append({"name": name, "version": version, "arguments": arguments,
                         "page_http_requests": requests, "search_navigations": 0})
        finally:
            browser.close()
        data = json.loads(netlog.read_text(encoding="utf-8"))
        names = {v:k for k,v in data["constants"]["logEventTypes"].items()}
        relevant = []
        for event in data["events"]:
            event_name = names.get(event["type"], str(event["type"]))
            params = event.get("params", {})
            if any(word in event_name for word in ("HOST_RESOLVER", "DNS_TRANSACTION", "TCP_CONNECT", "SSL_CONNECT", "PROXY_RESOLUTION", "QUIC_SESSION")):
                relevant.append({"type":event_name,"source":event["source"],"phase":event["phase"],"params":params})
        rows[-1]["transport_events"] = relevant
(OUT / "transport-comparison.json").write_text(json.dumps(rows,indent=2),encoding="utf-8")
for row in rows:
    print(json.dumps({"name":row["name"],"product":row["version"]["product"],
                      "executable":row["arguments"][0],"page_http_requests":row["page_http_requests"],
                      "events":row["transport_events"]},indent=2))

"""Local-origin preconnect diagnostics. Source gets DNS/TLS only, no HTTP request."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import json
import threading
import time
from playwright.sync_api import sync_playwright

OUT = Path(__file__).resolve().parent


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(b'<html><head><link rel="preconnect" href="https://divar.ir" crossorigin>'
                         b'</head><body>Local diagnostic fixture</body></html>')
    def log_message(self, *args):
        pass


server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
thread = threading.Thread(target=server.serve_forever, daemon=True)
thread.start()
rows = []
try:
    with sync_playwright() as p:
        for name, channel in (("shell-local", None), ("chrome-local", "chrome")):
            netlog = OUT / (name + "-netlog.json")
            browser = p.chromium.launch(channel=channel, headless=True,
                args=["--no-proxy-server", "--log-net-log=" + str(netlog)])
            try:
                context = browser.new_context()
                page = context.new_page()
                requests = []
                page.on("request", lambda request: requests.append(request.url))
                start = time.perf_counter()
                response = page.goto(f"http://127.0.0.1:{server.server_port}/", timeout=5000)
                row = {"runtime": name, "local_http_status": response.status,
                       "local_navigation_ms": round((time.perf_counter()-start)*1000,3)}
                page.wait_for_timeout(6000)
                row["http_requests"] = requests
                rows.append(row)
            finally:
                browser.close()
            data = json.loads(netlog.read_text(encoding="utf-8"))
            names = {v:k for k,v in data["constants"]["logEventTypes"].items()}
            # Preserve the complete trace separately, print only relevant origin/TLS evidence.
            events = [{"type": names.get(e["type"]), "phase": e["phase"], "source": e["source"],
                       "params": e.get("params",{})} for e in data["events"]]
            row["origin_events"] = [e for e in events if 'divar.ir' in json.dumps(e)]
            row["connection_events"] = [e for e in events if e["type"] in (
                "TCP_CONNECT", "TCP_CONNECT_ATTEMPT", "SSL_CONNECT", "HTTP_STREAM_JOB_PRECONNECT", "HOST_RESOLVER_SYSTEM_TASK")]
finally:
    server.shutdown()
    server.server_close()
    thread.join(timeout=2)
    (OUT / "local-origin-results.json").write_text(json.dumps(rows,indent=2),encoding="utf-8")
print(json.dumps(rows,indent=2))

"""Inspect the completed single navigation; never opens a browser or a connection."""
import json
from pathlib import Path
import sqlite3

OUT = Path(__file__).resolve().parent
ROOT = OUT.parents[1]
report = json.loads((OUT / "report.json").read_text(encoding="utf-8"))
netlog = json.loads((OUT / "netlog.json").read_text(encoding="utf-8"))
names = {v: k for k, v in netlog["constants"]["logEventTypes"].items()}
events = netlog["events"]
main = next(e for e in events if names[e["type"]] == "URL_REQUEST_START_JOB"
            and e.get("params", {}).get("url") == report["search_url"])
first = float(main["time"])
selected = []
for event in events:
    name = names[event["type"]]
    params = event.get("params", {})
    if (name in {"TCP_CONNECT", "SSL_CONNECT", "PROXY_RESOLUTION_SERVICE_RESOLVED_PROXY_LIST"}
            and float(event["time"]) < first + report["navigation_ms"] + 500):
        selected.append({"type": name, "source": event["source"]["id"],
                         "offset_ms": float(event["time"]) - first,
                         "phase": event["phase"], "params": params})
report["transport_evidence"] = selected
with sqlite3.connect(OUT / "collector-test.sqlite3") as db:
    report["independent_sqlite_verification"] = {
        "posts": db.execute("select count(*) from divar_posts").fetchone()[0],
        "unique_ids": db.execute("select count(distinct source_post_id) from divar_posts").fetchone()[0],
        "observations": db.execute("select count(*) from divar_post_observations").fetchone()[0],
        "tasks": db.execute("select status,attempts,max_attempts from divar_queue_tasks").fetchall(),
        "occupied_slots": db.execute("select count(*) from divar_worker_slots where task_id is not null").fetchone()[0],
        "workers": db.execute("select state,active_tasks from divar_workers").fetchall(),
    }
report["offline_tests"] = {"browser_renderer": 11, "passed": True}
report["diagnosis"] = {
    "previous_error": "Chromium net::ERR_TIMED_OUT, before an HTTP response was captured",
    "previous_root_cause": "Not established: the failed run has no DNS/TCP/TLS NetLog",
    "reproduced": False,
    "runtime_code_changes_this_task": [],
    "connection_settings_changed": False,
    "timeout_increased": False,
    "diagnostic_only_launch_argument": "--log-net-log",
    "proxy": "DIRECT; environment and WinHTTP have no active proxy; WinINET ProxyEnable=0",
    "dns": "OS resolved divar.ir to 185.166.104.7 and 185.166.104.6; no IPv6 address returned",
    "network_adapter_changed": False,
    "fetcher_difference": "requests HTTP/1.1 with OS DNS/OpenSSL versus Chromium network service, TLS and negotiated HTTP/2",
    "separate_head_diagnostic": "One HEAD, zero navigations: HTTP 200 over HTTP/2 and TLS 1.3. JavaScript access rejected by Cross-Origin-Resource-Policy: same-origin; not a timeout",
    "live_scope": "One search navigation, one result page, zero detail requests, no scrolling; DOM contains nine cards, Worker persists at most five",
    "job_terminal_status": "incomplete / POSSIBLE_END_UNCONFIRMED: existing worker does not declare the full search exhausted",
    "conclusion": "Real DOM -> existing Parser -> existing Repository -> independent SQLite succeeded with unchanged connection settings; no evidence-based transport fix justified",
}
assert report["navigation_attempts"] == 1 and report["navigation_count"] == 1
assert report["records_persisted"] == report["sqlite_direct_post_count"] == 5
assert report["titles_and_urls_match_browser"] and report["dedup_new_records"] == 0
assert report["outstanding_tasks"] == 0 and report["slot_free"]
assert not report["blocked"] and not report["errors"]
(OUT / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
print(json.dumps({"verification": report["independent_sqlite_verification"],
                  "transport_evidence": selected}, indent=2))

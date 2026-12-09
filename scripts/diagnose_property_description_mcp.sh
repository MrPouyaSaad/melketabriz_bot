#!/usr/bin/env bash
set -Eeuo pipefail

BASE=/opt/advisor24/property-mcp
CANDIDATE="$BASE/published-catalog-01/desc-candidate"
ROOT="$(readlink -f /opt/advisor24-staging/current)"
PORT=18084
URL="http://127.0.0.1:${PORT}/mcp/"
PYTHON="$BASE/.venv/bin/python"
PID="$(systemctl show -p MainPID --value advisor24-property-mcp)"
PYTHONPATH_VALUE="$CANDIDATE:$BASE:$BASE/.venv/lib/python3.12/site-packages:$ROOT:$ROOT/.venv/lib/python3.12/site-packages"

cleanup() {
    if [[ -n "${CANDIDATE_PID:-}" ]]; then
        kill "$CANDIDATE_PID" 2>/dev/null || true
        wait "$CANDIDATE_PID" 2>/dev/null || true
    fi
}
trap cleanup EXIT

if ss -Hltn "sport = :${PORT}" | grep -q "127.0.0.1:${PORT}"; then
    echo "diagnostic port ${PORT} is already occupied" >&2
    exit 1
fi

ADVISOR24_PROPERTY_PUBLISHED_CATALOG=1 \
PYTHONDONTWRITEBYTECODE=1 \
PYTHONPATH="$PYTHONPATH_VALUE" \
"$PYTHON" - "$PID" "$CANDIDATE" "$PORT" > /tmp/property-description-mcp.log 2>&1 <<'PY' &
import os
import runpy
import sys

service_pid, candidate, port = sys.argv[1:]
service_env = dict(
    entry.split(b"=", 1)
    for entry in open(f"/proc/{service_pid}/environ", "rb").read().split(b"\0")
    if entry and b"=" in entry
)
service_env = {
    key.decode(): value.decode(errors="replace")
    for key, value in service_env.items()
}
service_env.update(
    ADVISOR24_PROPERTY_PUBLISHED_CATALOG="1",
    PYTHONDONTWRITEBYTECODE="1",
)
os.environ.update(service_env)
os.environ["PYTHONPATH"] = os.environ.get("PYTHONPATH", "")
os.chdir(candidate)
sys.path.insert(0, candidate)
module = runpy.run_path(f"{candidate}/property_mcp_impl/main.py")
server = module["mcp"]
server.settings.host = "127.0.0.1"
server.settings.port = int(port)
server.run(transport="streamable-http")
PY
CANDIDATE_PID=$!

for _ in $(seq 1 60); do
    if ss -Hltn "sport = :${PORT}" | grep -q "127.0.0.1:${PORT}"; then
        echo "candidate_ready=1"
        break
    fi
    if ! kill -0 "$CANDIDATE_PID" 2>/dev/null; then
        echo "candidate_ready=0"
        sed -n '1,80p' /tmp/property-description-mcp.log
        exit 1
    fi
    sleep 1
done
ss -Hltn "sport = :${PORT}" | grep -q "127.0.0.1:${PORT}"

"$PYTHON" - "$URL" <<'PY'
import json
import sys
import traceback
import hashlib
from urllib.request import Request, urlopen

import httpx

url = sys.argv[1]
area_id = "614f7fbfa50555f0a54c3abe"
query = {"area_ids": [area_id], "ptype": "آپارتمان", "trade": "فروش"}

with httpx.Client(
    timeout=35,
    headers={"Accept": "application/json, text/event-stream"},
    trust_env=False,
) as client:
    def request(method, params=None):
        body = {"jsonrpc": "2.0", "method": method, "params": params or {}}
        if not method.startswith("notifications/"):
            body["id"] = 1
        response = client.post(url, json=body)
        response.raise_for_status()
        if "mcp-session-id" in response.headers:
            client.headers["Mcp-Session-Id"] = response.headers["mcp-session-id"]
        if "id" not in body:
            return None
        if "text/event-stream" in response.headers.get("content-type", ""):
            payload = next(
                json.loads(line[6:])
                for line in response.text.splitlines()
                if line.startswith("data: ")
            )
        else:
            payload = response.json()
        return payload

    initialize = request(
        "initialize",
        {
            "protocolVersion": "2025-03-26",
            "capabilities": {},
            "clientInfo": {"name": "description-diagnostic", "version": "1"},
        },
    )
    print("initialize_result=" + ("ok" if "result" in initialize else "error"))
    request("notifications/initialized")

    call = request(
        "tools/call",
        {
            "name": "search_properties",
            "arguments": {"query": query, "limit": 10},
        },
    )
    print("mcp_search_result=" + ("ok" if "result" in call else "isError"))
    if "result" not in call:
        print("mcp_error=" + json.dumps(call.get("error", {}), ensure_ascii=False))
    else:
        first = call["result"].get("structuredContent")
        if first is None:
            first = json.loads(call["result"]["content"][0]["text"])
        second_call = request(
            "tools/call",
            {"name": "search_properties", "arguments": first["next_request"]},
        )
        second = second_call["result"].get("structuredContent")
        if second is None:
            second = json.loads(second_call["result"]["content"][0]["text"])
        codes = {str(item["code"]) for item in first["items"]}
        codes2 = {str(item["code"]) for item in second["items"]}
        print(f"mcp_pages={len(first['items'])},{len(second['items'])}")
        print(f"mcp_page_filters_equal={first['applied_filters'] == second['applied_filters']}")
        print(f"mcp_duplicate_codes={bool(codes & codes2)}")
        status_counts = {}
        for item in first["items"] + second["items"]:
            status = item.get("description_status")
            status_counts[status] = status_counts.get(status, 0) + 1
        print("mcp_description_statuses=" + json.dumps(status_counts, ensure_ascii=False))
        selected = next(
            item for item in first["items"] + second["items"]
            if str(item.get("description_status", "")).startswith("available") and item.get("description")
        )
        selected_code = str(selected["code"])
        one = request("tools/call", {"name": "get_property", "arguments": {"code": selected_code}})
        batch = request("tools/call", {"name": "get_properties_batch", "arguments": {"codes": [selected_code]}})
        one_data = one["result"].get("structuredContent") or json.loads(one["result"]["content"][0]["text"])
        batch_data = batch["result"].get("structuredContent") or json.loads(batch["result"]["content"][0]["text"])
        description = selected["description"]
        source_template = one_data["data"].get("template")
        print("get_property_data_keys=" + ",".join(sorted(one_data["data"].keys())))
        print(f"matched_code={selected_code}")
        print(f"description_row_get_property_match={one_data['data'].get('description') == description}")
        print(f"description_row_batch_match={batch_data['results'][0]['data'].get('description') == description}")
        print(f"description_source_match={isinstance(source_template, str) and (description in source_template or description == source_template)}")
        source_response = json.load(urlopen(Request(
            f"https://arus-api.melketabriz.ir/api/apu/properties/share/by-code/{selected_code}",
            headers={"Accept": "application/json"},
        ), timeout=20))
        source_template = ((source_response.get("data") or {}).get("template"))
        print(f"caption_source_status={source_response.get('status')}")
        sys.path.insert(0, "/opt/advisor24/property-mcp/published-catalog-01/desc-candidate")
        sys.path.append("/opt/advisor24-staging/current")
        sys.path.append("/opt/advisor24-staging/current/.venv/lib/python3.12/site-packages")
        from property_mcp_impl.descriptions import _public_description
        normalized_source, redacted = _public_description(source_template) if isinstance(source_template, str) else (None, False)
        print(f"caption_source_match={normalized_source == description}")
        print(f"caption_contact_redaction={redacted}")
        if isinstance(source_template, str):
            print("caption_lengths=" + str(len(description)) + "," + str(len(source_template)))
            print("caption_hashes=" + hashlib.sha256(description.encode()).hexdigest() + "," + hashlib.sha256(source_template.encode()).hexdigest())

try:
    sys.path.insert(0, "/opt/advisor24/property-mcp/published-catalog-01/desc-candidate")
    sys.path.append("/opt/advisor24-staging/current")
    sys.path.append("/opt/advisor24-staging/current/.venv/lib/python3.12/site-packages")
    from property_mcp_impl.published_catalog import Query, search
    from bot.share_api import fetch_share_template_result

    result = search(Query(**query), page=1, limit=10)
    print(f"direct_search=ok items={len(result['items'])}")
    selected = next(item for item in result["items"] if item.get("description"))
    source = fetch_share_template_result(str(selected["code"]), cache_result=False)
    from property_mcp_impl.descriptions import _public_description
    normalized_source, _ = _public_description(source.get("template"))
    print(f"direct_description_source_match={normalized_source == selected['description']}")
except Exception as error:
    print(f"direct_search=error type={type(error).__name__} message={error}")
    traceback.print_exc(limit=8)
PY

echo "server_log="
sed -n '1,120p' /tmp/property-description-mcp.log

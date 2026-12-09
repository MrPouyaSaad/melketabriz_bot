import json
import os
import sys
from pathlib import Path

import httpx

PUBLIC_URL = "https://advisor24.ir/advisor24-mcp/"
QUERY = {"area_ids": ["614f7fbfa50555f0a54c3abe"], "ptype": "آپارتمان", "trade": "فروش"}


def mcp_call(client, method, params=None):
    body = {"jsonrpc": "2.0", "method": method, "params": params or {}}
    if not method.startswith("notifications/"):
        body["id"] = 1
    response = client.post(PUBLIC_URL, json=body)
    response.raise_for_status()
    if "mcp-session-id" in response.headers:
        client.headers["Mcp-Session-Id"] = response.headers["mcp-session-id"]
    if "id" not in body:
        return None
    if "text/event-stream" in response.headers.get("content-type", ""):
        return next(json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: "))
    return response.json()


with httpx.Client(timeout=40, trust_env=False, headers={"Accept": "application/json, text/event-stream"}) as client:
    initialize = mcp_call(client, "initialize", {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "live-diagnostic", "version": "1"}})
    print("live_initialize=" + ("ok" if "result" in initialize else "error"))
    mcp_call(client, "notifications/initialized")
    tools = mcp_call(client, "tools/list")
    names = [item["name"] for item in tools["result"]["tools"]]
    print("live_tools=" + ",".join(names))
    raw = mcp_call(client, "tools/call", {"name": "search_properties", "arguments": {"query": QUERY, "limit": 10}})
    print("raw_search_result=" + ("ok" if "result" in raw else "error"))
    if "result" not in raw:
        print("raw_error=" + json.dumps(raw.get("error", {}), ensure_ascii=False))
        raise SystemExit(1)
    first = raw["result"].get("structuredContent") or json.loads(raw["result"]["content"][0]["text"])
    second_raw = mcp_call(client, "tools/call", {"name": "search_properties", "arguments": first["next_request"]})
    second = second_raw["result"].get("structuredContent") or json.loads(second_raw["result"]["content"][0]["text"])
    items = first["items"] + second["items"]
    print(f"live_pages={len(first['items'])},{len(second['items'])}")
    print("live_fields=" + json.dumps(sorted(set().union(*(item.keys() for item in items))), ensure_ascii=False))
    print("live_missing_description=" + str(sum("description" not in item for item in items)))
    print("live_missing_status=" + str(sum("description_status" not in item for item in items)))
    selected = next(item for item in items if str(item["code"]) == "59181" and item.get("description"))
    code = str(selected["code"])
    one = mcp_call(client, "tools/call", {"name": "get_property", "arguments": {"code": code}})
    batch = mcp_call(client, "tools/call", {"name": "get_properties_batch", "arguments": {"codes": [code]}})
    one_data = one["result"].get("structuredContent") or json.loads(one["result"]["content"][0]["text"])
    batch_data = batch["result"].get("structuredContent") or json.loads(batch["result"]["content"][0]["text"])
    print("matched_code=" + code)
    print("single_match=" + str(one_data["data"].get("description") == selected["description"]))
    print("batch_match=" + str(batch_data["results"][0]["data"].get("description") == selected["description"]))

sys.path.insert(0, "/opt/advisor24/property-mcp/published-catalog-01/desc-candidate")
sys.path.insert(0, "/opt/advisor24-staging/current")
sys.path.append("/opt/advisor24-staging/current/.venv/lib/python3.12/site-packages")
from property_mcp_impl.published_catalog import Query, search

direct = search(Query(**QUERY), 1, 10)
print("direct_fields=" + json.dumps(sorted(set().union(*(item.keys() for item in direct["items"]))), ensure_ascii=False))
print("direct_missing_description=" + str(sum("description" not in item for item in direct["items"])))
print("direct_missing_status=" + str(sum("description_status" not in item for item in direct["items"])))

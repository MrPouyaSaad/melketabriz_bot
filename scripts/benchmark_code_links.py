"""Isolated real HTTP/cache benchmark; deterministic upstream, no Bale messages.

Run before/after a change with the SAME delays. No operational DB/files used.
"""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
TEMP = tempfile.TemporaryDirectory(prefix="advisor24-code-bench-")
DATA = Path(TEMP.name)
os.environ.update(DATABASE_URL=f"sqlite:///{(DATA / 'test.db').as_posix()}",
                  APP_SECRET_KEY="isolated-code-benchmark-session", BOT_RUNTIME_ID="bench_a",
                  BOT_CONFIG_PATH=str(DATA / "config.json"), BOT_DATA_DIR=str(DATA),
                  BOT_SHARE_CACHE_FILE=str(DATA / "share.json"), ADMIN_LOGIN_PATH="/login")
from fastapi.testclient import TestClient
from sqlalchemy import event
from core.db import engine, init_db, session_scope
from core.models import Owner, Tenant, BaleBotIdentity
from core.security import hash_password, issue_csrf
import apps.web.main as web
import core.search_link_cache as cache
from bot import api_client, images, share_links

COUNTS = {"source": 0, "images": 0, "areas": 0, "queries": 0}
GUARD = threading.Lock()
SOURCE = {"source_id": "benchmark", "source_version": "1", "link_search_ttl_seconds": 120}


def lookup(code, source=None):
    with GUARD:
        COUNTS["source"] += 1
    time.sleep(0.03)
    return {"code": str(code), "title": "Synthetic property", "space": 83,
            "rooms": 2, "images": [{"image": "https://example.invalid/" + str(code)}]}


def image(prop, **kwargs):
    with GUARD:
        COUNTS["images"] += 1
    time.sleep(0.08)
    path = DATA / (str(prop["code"]) + ".jpg")
    path.write_bytes(b"x" * 1024)
    return [str(path)], ""


def areas(bot_id):
    COUNTS["areas"] += 1
    time.sleep(0.2)
    return {"areas": [], "error": None}


def elapsed(call):
    start = time.perf_counter()
    result = call()
    return result, round((time.perf_counter() - start) * 1000, 2)


def seed():
    cache.BASE_DIR = DATA
    init_db()
    with session_scope() as db:
        admin = Owner(username="benchmark", password_hash=hash_password("benchmark-only"), role="superadmin")
        db.add(admin); db.flush()
        for index, bot_id in enumerate(("bench_a", "bench_b")):
            tenant = Tenant(bot_id=bot_id, display_name="Synthetic bot", bot_type="advisor", environment="test", owner_id=admin.id,
                            config_json='{"bot_type":"advisor","environment":"test","execution_mode":"central"}')
            db.add(tenant); db.flush()
            db.add(BaleBotIdentity(tenant_id=tenant.id, bale_bot_id=str(800 + index), username=bot_id))


def main():
    seed()
    @event.listens_for(engine, "before_cursor_execute")
    def count_query(*args):
        COUNTS["queries"] += 1
    results = []
    with patch.object(cache, "_source", return_value=SOURCE), patch.object(api_client, "fetch_property_by_code", side_effect=lookup), patch.object(images, "download_property_images_sync", side_effect=image), patch.object(web, "area_options_for_bot", side_effect=areas), TestClient(web.app) as client:
        assert client.post("/api/login", json={"username": "benchmark", "password": "benchmark-only"}).status_code == 200
        csrf = issue_csrf()
        client.cookies.set(web.CSRF_COOKIE, csrf)
        for number in (1, 10, 30, 100):
            codes = [str(number * 10000 + i) for i in range(number)]
            payload = {"csrf_token": csrf, "title": f"Benchmark {number}", "mode": "codes", "codes": codes}
            COUNTS.update(source=0, images=0, areas=0, queries=0)
            _, validation_ms = elapsed(lambda: web._search_link_filters(web.SearchLinkRequest(**payload), "bench_a"))
            response, save_ms = elapsed(lambda: client.post("/api/admin/bots/bench_a/search-links", json=payload))
            assert response.status_code == 200, response.status_code
            link = response.json()["link"]
            save_calls, save_queries = COUNTS["source"], COUNTS["queries"]
            _, list_ms = elapsed(lambda: client.get("/api/admin/bots/bench_a/search-links?mode=codes"))
            COUNTS.update(source=0, images=0)
            meta, prepare_ms = elapsed(lambda: cache.prepare_link_cache("bench_a", link["short_id"], link["filters"], "test"))
            assert meta["status"] == "ready", meta
            source_calls, downloads = COUNTS["source"], COUNTS["images"]
            # Fresh /start's actual cache accessor, without a real customer.
            data = {**link, "bot_id": "bench_a", "environment": "test"}
            opened, open_ms = elapsed(lambda: share_links.get_prepared_link_results(data))
            assert [p["code"] for p in opened[1]] == codes
            _, hit_ms = elapsed(lambda: cache.prepare_link_cache("bench_a", link["short_id"], link["filters"], "test"))
            assert COUNTS["source"] == source_calls
            calls_before_reuse = COUNTS["source"]
            _, reuse_ms = elapsed(lambda: cache.prepare_link_cache("bench_a", "reuse-" + str(number), link["filters"], "test"))
            reuse_calls = COUNTS["source"] - calls_before_reuse
            results.append(dict(codes=number, validation_ms=validation_ms, save_ms=save_ms,
                                save_source_calls=save_calls, save_queries=save_queries,
                                list_ms=list_ms, area_calls=COUNTS["areas"], prepare_ms=prepare_ms,
                                source_calls=source_calls, downloads=downloads,
                                open_ms=open_ms, hit_ms=hit_ms, reuse_ms=reuse_ms, reuse_calls=reuse_calls))
    print(json.dumps({"transport": "simulated 30ms lookup, 80ms image, 200ms areas", "results": results}, indent=2))


def check_real_source():
    """One read-only list-contract probe; no property/user payload is printed."""
    source = cache._source("test_bot")
    count = 0
    original_get = api_client.requests.get
    def get(*args, **kwargs):
        nonlocal count
        count += 1
        return original_get(*args, **kwargs)
    with patch.object(api_client.requests, "get", side_effect=get):
        response, milliseconds = elapsed(lambda: api_client._property_api_get({"code": "58629", "limit": 100}, source=source))
    rows = api_client._normalize_prop_list(response)
    matching = [row for row in rows if str(row.get("code")) == "58629"]
    print(json.dumps({"real_source": True, "bale_sent": False, "elapsed_ms": milliseconds,
                      "request_count": count, "response_success": bool(response.get("status")),
                      "matching_count": len(matching),
                      "published_count": sum(api_client._is_published_property(row) for row in matching)}, indent=2))


if __name__ == "__main__":
    try:
        if "--check-source" in sys.argv:
            check_real_source()
        elif "--serve" in sys.argv:
            seed()
            import uvicorn
            with patch.object(cache, "_source", return_value=SOURCE), patch.object(api_client, "fetch_property_by_code", side_effect=lookup), patch.object(images, "download_property_images_sync", side_effect=image), patch.object(web, "area_options_for_bot", side_effect=areas):
                # Exercise the same durable worker scan, not a web task.
                stop = threading.Event()
                def worker():
                    while not stop.wait(0.5):
                        cache.refresh_pending_search_links()
                thread = threading.Thread(target=worker, daemon=True); thread.start()
                try:
                    uvicorn.run(web.app, host="127.0.0.1", port=8098, access_log=False)
                finally:
                    stop.set(); thread.join(timeout=20)
        else:
            main()
    finally:
        engine.dispose()
        TEMP.cleanup()

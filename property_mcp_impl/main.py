import os, json, subprocess, urllib.request
from pathlib import Path
from datetime import datetime, timezone
from mcp.server.fastmcp import FastMCP
import property_images

PROPERTY_API = "https://advisor24.ir/property-test/api/v1/properties"
PROPERTY_KEY = os.environ.get("PROPERTY_LOOKUP_API_KEY", "")
PUBLISH_KEY = os.environ.get("PUBLISH_KEY", "")
SSH_KEY = "/root/.ssh/advisor24_publisher"
FOREIGN_HOST = "91.107.245.198"
LINK_STATE = Path("/opt/advisor24/property-mcp/telegram_links.json")

mcp = FastMCP("advisor24-property")


def _synthetic_search_enabled():
    return (os.getenv("BOT_ENVIRONMENT") == "staging"
            and os.getenv("ADVISOR24_PROPERTY_SYNTHETIC_SEARCH") == "1")


if os.getenv("ADVISOR24_PROPERTY_PUBLISHED_CATALOG") == "1" and _synthetic_search_enabled():
    raise RuntimeError("Choose either the published or synthetic search source")

if os.getenv("ADVISOR24_PROPERTY_PUBLISHED_CATALOG") == "1":
    from typing import Annotated
    from pydantic import Field
    from mcp.types import ToolAnnotations
    import published_catalog

    readonly = ToolAnnotations(readOnlyHint=True, openWorldHint=False)

    @mcp.tool(annotations=readonly)
    def get_property_filter_options(page: Annotated[int, Field(ge=1)] = 1) -> dict:
        """Read source area options and their nested subareas, one page at a time."""
        return published_catalog.area_options(page)

    @mcp.tool(annotations=readonly)
    def search_properties(query: published_catalog.Query | None = None,
                          page: Annotated[int, Field(ge=1)] = 1,
                          limit: Annotated[int, Field(ge=1, le=50)] = 20) -> dict:
        """Search published listings. Pass the identical query and limit with next_page."""
        return published_catalog.search(query or published_catalog.Query(), page, limit)

    @mcp.tool(annotations=readonly)
    def get_property_share_details(code: str) -> dict:
        """Read structured facts available in the existing Share representation."""
        return published_catalog.share_details(code)

from property_mcp_impl.descriptions import add_description_fields, fetch_descriptions, normalize_code


if _synthetic_search_enabled():
    from mcp.types import ToolAnnotations
    from core.dot_staging import FilingStagingSearch, search
    from core.ai_chat_crm import CRMError

    @mcp.tool(annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False))
    def search_properties(query: FilingStagingSearch | None = None) -> dict:
        """Search only the in-memory synthetic Staging catalog. No listing code required."""
        if not _synthetic_search_enabled():
            raise ValueError("Synthetic search is disabled")
        query = query or FilingStagingSearch()
        if query.dot_mission_id is not None:
            raise ValueError("This synthetic catalog tool does not accept a mission ID")
        try:
            page = search(query)
        except CRMError:
            raise ValueError("Invalid cursor for this synthetic catalog and query") from None
        return {"source": page["source"], "synthetic": True, "items": page["properties"],
                "total": page["total"], "next_cursor": page["next_cursor"],
                "has_more": page["next_cursor"] is not None,
                "applied_filters": query.model_dump(exclude_none=True,
                    exclude={"limit", "cursor", "dot_mission_id"})}

def _load_links():
    if LINK_STATE.exists():
        try:
            return json.loads(LINK_STATE.read_text())
        except Exception:
            return {}
    return {}

def _save_links(d):
    LINK_STATE.write_text(json.dumps(d, indent=2))

def _publisher_preview(code):
    # This endpoint only fetches source data and formats a caption; it has no
    # Telegram write path. If the deployed Publisher lacks it, fail closed.
    cmd = f"curl -fsS --max-time 45 'http://127.0.0.1:8090/preview/{code}'"
    out = subprocess.run(
        ["ssh", "-i", SSH_KEY, "-o", "StrictHostKeyChecking=no", "-o", "ConnectTimeout=10",
         f"root@{FOREIGN_HOST}", cmd],
        capture_output=True, text=True, timeout=60
    )
    if out.returncode != 0:
        return {"ok": False, "error": out.stderr.strip() or "publisher preview unavailable"}
    try:
        result = json.loads(out.stdout)
    except Exception:
        return {"ok": False, "error": "publisher preview returned invalid JSON"}
    if result.get("dry_run") is not True or str(result.get("code")) != code:
        return {"ok": False, "error": "publisher preview validation failed"}
    return result

def _call(path, method="GET", data=None):
    url = f"{PROPERTY_API}{path}"
    req = urllib.request.Request(url, method=method)
    req.add_header("Authorization", f"Bearer {PROPERTY_KEY}")
    if data is not None:
        req.add_header("Content-Type", "application/json")
        req.data = json.dumps(data).encode()
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read())

@mcp.tool()
def get_property(code: str) -> dict:
    result = _call(f"/{code}")
    property_data = result.get("data")
    if not isinstance(property_data, dict):
        return result
    requested_code = normalize_code(code)
    returned_code = normalize_code(property_data.get("code") or code)
    descriptions = fetch_descriptions([returned_code]) if returned_code == requested_code else {}
    description = descriptions.get(returned_code, {
        "description": None,
        "description_status": "fetch_error",
        "description_status_label": "خطا در دریافت",
    })
    return {**result, "data": add_description_fields(property_data, description)}

@mcp.tool()
def get_properties_batch(codes: list[str]) -> dict:
    if len(codes) > 5:
        raise ValueError("max 5 codes")
    result = _call("/batch", method="POST", data={"codes": codes})
    items = result.get("results")
    if not isinstance(items, list):
        return result
    returned_codes = [
        normalize_code(item.get("code"))
        for item in items
        if isinstance(item, dict)
        and isinstance(item.get("data"), dict)
        and normalize_code(item["data"].get("code") or item.get("code"))
        == normalize_code(item.get("code"))
    ]
    descriptions = fetch_descriptions(returned_codes)
    enriched = []
    for item in items:
        if not isinstance(item, dict) or not isinstance(item.get("data"), dict):
            enriched.append(item)
            continue
        code = normalize_code(item.get("code"))
        data_code = normalize_code(item["data"].get("code") or item.get("code"))
        description_code = code if data_code == code else ""
        description = descriptions.get(code, {
            "description": None,
            "description_status": "fetch_error",
            "description_status_label": "خطا در دریافت",
        }) if description_code else {
            "description": None,
            "description_status": "fetch_error",
            "description_status_label": "خطا در دریافت",
        }
        enriched.append({**item, "data": add_description_fields(item["data"], description)})
    return {**result, "results": enriched}

@mcp.tool()
def download_property_images(code: str, force_refresh: bool = False) -> dict:
    m = property_images.download_property_images(code, force_refresh=force_refresh)
    return {
        "ok": True,
        "code": m["code"],
        "source_image_count": m.get("source_image_count", 0),
        "downloaded_count": m.get("downloaded_count", 0),
        "cached_count": len(m.get("images", [])),
        "failed_count": m.get("failed_count", 0),
        "failed": m.get("failed", []),
        "images": [{"index": i["index"], "url": i["public_url"], "mime_type": i["mime_type"], "width": i["width"], "height": i["height"]} for i in m.get("images", [])],
    }

@mcp.tool()
def get_property_image(code: str, index: int = 1) -> dict:
    res = property_images.get_image_bytes(code, index)
    if not res:
        return {"ok": False, "error": "image not found"}
    data, mime, img = res
    b64 = __import__("base64").b64encode(data).decode()
    return {"type": "image", "data": b64, "mimeType": mime}

@mcp.tool()
def get_property_gallery(code: str) -> dict:
    m = property_images.get_cached_manifest(code)
    if not m:
        m = property_images.download_property_images(code)
    prop = _call(f"/{code}")
    pdata = prop.get("data", prop)
    return {
        "ok": True,
        "code": code,
        "summary": {k: pdata.get(k) for k in ("title", "price", "area", "rooms") if k in pdata},
        "image_count": m.get("image_count", 0),
        "images": [{"index": i["index"], "url": i["public_url"], "mime_type": i["mime_type"]} for i in m.get("images", [])],
        "cached_at": m.get("cached_at"),
    }

@mcp.tool()
def publish_property_to_telegram(code: str, dry_run: bool = False) -> dict:
    if not code.isdigit() or not (3 <= len(code) <= 32):
        return {"ok": False, "error": "invalid code"}
    links = _load_links()
    if code in links and links[code].get("telegram_post_url"):
        if dry_run:
            return {"dry_run": True, "code": code, "status": "already_published", "telegram_post_url": links[code]["telegram_post_url"], "message_ids": links[code].get("message_ids", [])}
        return {"ok": False, "error": "already published", "telegram_post_url": links[code]["telegram_post_url"], "message_ids": links[code].get("message_ids", [])}
    if dry_run:
        result = _publisher_preview(code)
        if result.get("dry_run"):
            result["status"] = "not_published"
        return result
    cmd = f"curl -s -X POST http://127.0.0.1:8090/publish -H 'Content-Type: application/json' -d '{{\"code\":\"{code}\"}}'"
    try:
        out = subprocess.run(
            ["ssh", "-i", SSH_KEY, "-o", "StrictHostKeyChecking=no", "-o", "ConnectTimeout=10",
             f"root@{FOREIGN_HOST}", cmd],
            capture_output=True, text=True, timeout=120
        )
        if out.returncode != 0:
            return {"ok": False, "error": out.stderr.strip() or "ssh failed"}
        try:
            res = json.loads(out.stdout)
        except Exception:
            return {"ok": True, "raw": out.stdout.strip()}
        msg_ids = res.get("message_ids", [])
        link = res.get("link")
        if not link and msg_ids:
            link = f"https://t.me/ahmadi_melketabriz/{msg_ids[0]}"
        if link:
            links[code] = {
                "code": code,
                "status": "published",
                "channel": "@ahmadi_melketabriz",
                "message_ids": msg_ids,
                "telegram_post_url": link,
                "published_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            }
            _save_links(links)
        return res
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": "timeout"}

@mcp.tool()
def get_telegram_post_link(code: str) -> dict:
    if not code.isdigit() or not (3 <= len(code) <= 32):
        return {"ok": False, "error": "invalid code"}
    links = _load_links()
    if code in links:
        rec = links[code]
        if rec.get("telegram_post_url"):
            return {"ok": True, "code": code, "status": "published", "telegram_post_url": rec["telegram_post_url"], "message_ids": rec.get("message_ids", []), "published_at": rec.get("published_at")}
        return {"ok": True, "code": code, "status": rec.get("status", "published_link_unknown"), "message_ids": rec.get("message_ids", [])}
    return {"ok": True, "code": code, "status": "not_published"}

if __name__ == "__main__":
    mcp.settings.host = "127.0.0.1"
    mcp.settings.port = 18082
    mcp.run(transport="streamable-http")

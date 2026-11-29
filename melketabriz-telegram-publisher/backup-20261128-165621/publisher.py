import os, json, time, io, re, threading, httpx
from pathlib import Path
from typing import List, Dict, Optional
from PIL import Image

MCP_URL = "https://advisor24.ir/advisor24-mcp/mcp"
CHANNEL = os.getenv("TELEGRAM_CHANNEL", "@ahmadi_melketabriz")
BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
PUBLISH_ENABLED = os.getenv("PUBLISH_ENABLED", "0") == "1"
DAILY_LIMIT = int(os.getenv("DAILY_PUBLISH_LIMIT", "20"))
DRY_RUN = os.getenv("PUBLISH_DRY_RUN", "1") == "1"
CACHE_DIR = Path("/opt/melketabriz-telegram-publisher/cache")
STATE_FILE = Path("/opt/melketabriz-telegram-publisher/state.json")
CACHE_DIR.mkdir(parents=True, exist_ok=True)
_state_lock = threading.Lock()
ALLOWED_HOSTS = {"advisor24.ir"}
MAX_IMAGE_BYTES = 10 * 1024 * 1024

def _load_state():
    if STATE_FILE.exists():
        return json.loads(STATE_FILE.read_text())
    return {"published": [], "daily_count": 0, "daily_date": time.strftime("%Y-%m-%d")}

def _save_state_atomic(s):
    tmp = STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(s))
    os.replace(tmp, STATE_FILE)

def _mcp_call(tool, args):
    # initialize
    r = httpx.post(MCP_URL, json={"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2024-11-05","capabilities":{},"clientInfo":{"name":"publisher","version":"1.0"}}}, headers={"Content-Type":"application/json","Accept":"application/json, text/event-stream"}, timeout=20)
    r.raise_for_status()
    sid = r.headers.get("mcp-session-id")
    # initialized notification
    httpx.post(MCP_URL, json={"jsonrpc":"2.0","method":"notifications/initialized"}, headers={"Content-Type":"application/json","Accept":"application/json, text/event-stream","Mcp-Session-Id":sid}, timeout=20)
    # tool call
    r2 = httpx.post(MCP_URL, json={"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":tool,"arguments":args}}, headers={"Content-Type":"application/json","Accept":"application/json, text/event-stream","Mcp-Session-Id":sid}, timeout=60)
    r2.raise_for_status()
    # parse SSE
    text = r2.text
    for line in text.splitlines():
        if line.startswith("data:"):
            d = json.loads(line[5:])
            content = d.get("result",{}).get("content",[])
            if content:
                t = content[0].get("text","")
                return json.loads(t)
    raise RuntimeError("no result")

def _telegram(method, payload=None, files=None):
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/{method}"
    if files:
        r = httpx.post(url, data=payload, files=files, timeout=60)
    else:
        r = httpx.post(url, json=payload, timeout=60)
    r.raise_for_status()
    return r.json()

def get_bot_info():
    return _telegram("getMe")

def check_channel_access():
    bot_id = get_bot_info()["result"]["id"]
    r = _telegram("getChatMember", {"chat_id": CHANNEL, "user_id": bot_id})
    m = r["result"]
    return m.get("status") in ("administrator", "creator") and m.get("can_post_messages", False)

def _validate_code(code):
    if not re.fullmatch(r"\d{3,32}", str(code).strip()):
        raise ValueError("invalid code")
    return str(code).strip()

def _validate_caption(caption):
    if not isinstance(caption, str) or not caption.strip():
        raise ValueError("caption required")
    if len(caption) > 1024:
        raise ValueError("caption too long")
    return caption.strip()

def download_images(code, urls):
    d = CACHE_DIR / code
    d.mkdir(parents=True, exist_ok=True)
    paths = []
    for i, u in enumerate(urls, 1):
        r = httpx.get(u, timeout=30, follow_redirects=True)
        r.raise_for_status()
        data = r.content
        if len(data) > MAX_IMAGE_BYTES:
            raise ValueError("image too large")
        img = Image.open(io.BytesIO(data))
        img.verify()
        img2 = Image.open(io.BytesIO(data))
        fmt = img2.format
        ext = "webp" if fmt == "WEBP" else "jpg"
        p = d / f"{i:02d}.{ext}"
        p.write_bytes(data)
        paths.append((p, data, fmt))
    return paths

def _to_jpeg_bytes(data):
    img = Image.open(io.BytesIO(data))
    if img.mode in ("RGBA", "P"):
        img = img.convert("RGB")
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=90)
    return buf.getvalue()

def publish(code, caption):
    code = _validate_code(code)
    caption = _validate_caption(caption)

    with _state_lock:
        state = _load_state()
        today = time.strftime("%Y-%m-%d")
        if state.get("daily_date") != today:
            state["daily_count"] = 0
            state["daily_date"] = today
        if state["daily_count"] >= DAILY_LIMIT:
            raise RuntimeError("daily limit reached")
        if code in state.get("published", []):
            raise RuntimeError("already published")

    if not PUBLISH_ENABLED:
        raise RuntimeError("publishing disabled")

    # fetch property via MCP
    prop_resp = _mcp_call("get_property", {"code": code})
    prop = prop_resp.get("data", prop_resp)
    # ensure published
    if not prop.get("is_published", True):
        raise RuntimeError("not published")

    # download cached images via MCP
    dl_resp = _mcp_call("download_property_images", {"code": code})
    imgs = dl_resp.get("images", [])
    urls = [i.get("url") for i in imgs if i.get("url")]
    # only property-media urls
    urls = [u for u in urls if "advisor24.ir/property-media" in u]

    if DRY_RUN:
        files = download_images(code, urls)
        return {"dry_run": True, "code": code, "image_count": len(files), "caption_len": len(caption)}

    files = download_images(code, urls)

    media = []
    for _, data, fmt in files:
        if fmt == "WEBP":
            jpeg = _to_jpeg_bytes(data)
            media.append(("photo", jpeg, "image/jpeg"))
        else:
            media.append(("photo", data, "image/jpeg" if fmt == "JPEG" else "image/png"))

    msg_ids = []
    for chunk_start in range(0, len(media), 10):
        chunk = media[chunk_start:chunk_start+10]
        if len(chunk) == 1 and len(media) == 1:
            _, data, mime = chunk[0]
            r = _telegram("sendPhoto", {"chat_id": CHANNEL, "caption": caption}, files={"photo": ("img.jpg", data, mime)})
            msg_ids.append(r["result"]["message_id"])
        else:
            files_payload = {}
            media_list = []
            for idx, (_, data, mime) in enumerate(chunk):
                key = f"photo{idx}"
                files_payload[key] = (f"img{idx}.jpg", data, mime)
                item = {"type": "photo", "media": f"attach://{key}"}
                if idx == 0 and chunk_start == 0:
                    item["caption"] = caption
                media_list.append(item)
            r = _telegram("sendMediaGroup", {"chat_id": CHANNEL, "media": json.dumps(media_list)}, files=files_payload)
            msg_ids.append(r["result"][0]["message_id"])

    link = f"https://t.me/{CHANNEL.lstrip('@')}/{msg_ids[0]}"
    with _state_lock:
        state = _load_state()
        today = time.strftime("%Y-%m-%d")
        if state.get("daily_date") != today:
            state["daily_count"] = 0
            state["daily_date"] = today
        state["published"].append(code)
        state["daily_count"] += 1
        _save_state_atomic(state)
    return {"message_ids": msg_ids, "image_count": len(media), "link": link}

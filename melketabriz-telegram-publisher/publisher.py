import os, json, time, io, re, threading, httpx
from pathlib import Path
from caption import format_property_caption, property_price_status
from typing import List, Dict, Optional
from PIL import Image

PROVIDER_URL = os.getenv("PROVIDER_URL", "https://advisor24.ir/property-publish/payload")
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

def fetch_payload(code):
    r = httpx.get(f"{PROVIDER_URL}/{code}", timeout=30)
    r.raise_for_status()
    return r.json()


def preview(code):
    """Build the same validated caption used for publishing without Telegram I/O."""
    code = _validate_code(code)
    payload = fetch_payload(code)
    prop = payload.get("property", {})
    share = payload.get("share_template")
    caption = _validate_caption(format_property_caption(
        prop, share_template=share, contact_name="مهندس احمدی", contact_phone="09143148717"))
    return {
        "dry_run": True,
        "code": code,
        "image_count": len(payload.get("images", [])),
        "caption_len": len(caption),
        "caption": caption,
        "price_status": property_price_status(prop),
    }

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

def publish(code, caption_override=None, dry_run=None):
    code = _validate_code(code)
    effective_dry_run = DRY_RUN or bool(dry_run)

    with _state_lock:
        state = _load_state()
        today = time.strftime("%Y-%m-%d")
        if state.get("daily_date") != today:
            state["daily_count"] = 0
            state["daily_date"] = today
        if state["daily_count"] >= DAILY_LIMIT and not effective_dry_run:
            raise RuntimeError("daily limit reached")
        if code in state.get("published", []):
            raise RuntimeError("already published")

    if not PUBLISH_ENABLED and not effective_dry_run:
        raise RuntimeError("publishing disabled")

    payload = fetch_payload(code)
    urls = payload.get("images", [])
    prop = payload.get("property", {})
    share = payload.get("share_template")

    if caption_override:
        caption = _validate_caption(caption_override)
    else:
        caption = format_property_caption(prop, share_template=share, contact_name="مهندس احمدی", contact_phone="09143148717")
        caption = _validate_caption(caption)

    if effective_dry_run:
        files = download_images(code, urls)
        return {"dry_run": True, "code": code, "image_count": len(files), "caption_len": len(caption), "caption": caption, "price_status": property_price_status(prop), "share_template": share}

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
    return {"message_ids": msg_ids, "image_count": len(media), "link": link, "share_template": payload.get("share_template")}

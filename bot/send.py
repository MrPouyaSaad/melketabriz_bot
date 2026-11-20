# bot/send.py
"""
ارسال متن و آگهی به بله.
"""

import asyncio
import hashlib
import json
import os
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

from baleRobot import InputMediaPhoto

from .formatting import format_property_local, format_share_template, normalize_property_message
from .images import download_property_images_sync, cleanup_dir
from .share_api import fetch_share_template

_client = None
_MEDIA_FILE_CACHE = {}
_MEDIA_FILE_CACHE_LOADED = False
_MEDIA_FILE_CACHE_LOCK = threading.RLock()


def set_client(client):
    global _client
    _client = client


def get_client():
    return _client


def _log(msg: str):
    import time
    ts = time.strftime("%H:%M:%S")
    print(f"[{ts}] [SEND] {msg}")


def _media_file_cache_path() -> Path:
    configured = os.getenv("BOT_SHARE_CACHE_FILE", "")
    if configured:
        return Path(configured).with_name("media_file_ids.json")
    bot_id = os.getenv("BOT_RUNTIME_ID", "default") or "default"
    return Path("runtime_data") / bot_id / "media_file_ids.json"


def _load_media_file_cache() -> None:
    global _MEDIA_FILE_CACHE_LOADED, _MEDIA_FILE_CACHE
    if _MEDIA_FILE_CACHE_LOADED:
        return
    with _MEDIA_FILE_CACHE_LOCK:
        if _MEDIA_FILE_CACHE_LOADED:
            return
        try:
            value = json.loads(_media_file_cache_path().read_text(encoding="utf-8"))
            if isinstance(value, dict):
                _MEDIA_FILE_CACHE = value
        except (OSError, ValueError, TypeError):
            _MEDIA_FILE_CACHE = {}
        _MEDIA_FILE_CACHE_LOADED = True


def _media_key(prop: dict, image: object) -> str:
    source = prop.get("__source_config") if isinstance(prop.get("__source_config"), dict) else {}
    source_id = str(prop.get("__source_id") or source.get("source_id") or "default")
    source_version = str(prop.get("__source_version") or source.get("source_version") or "1")
    if isinstance(image, dict):
        url = str(image.get("image") or image.get("url") or "")
        version = str(image.get("version") or image.get("updatedAt") or image.get("etag") or "")
    else:
        url, version = str(image), ""
    # Only a digest is persisted; source URLs, credentials and bot tokens are
    # never put into the media-cache key or its logs.
    raw = f"{source_id}:{source_version}:{prop.get('code', '')}:{version}:{url}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _get_media_file_id(prop: dict, image: object) -> str:
    _load_media_file_cache()
    key = _media_key(prop, image)
    with _MEDIA_FILE_CACHE_LOCK:
        value = _MEDIA_FILE_CACHE.get(key)
        if not isinstance(value, dict):
            return ""
        try:
            expires_at = datetime.fromisoformat(str(value.get("expires_at")).replace("Z", "+00:00"))
            if expires_at.tzinfo is None:
                expires_at = expires_at.replace(tzinfo=timezone.utc)
            if expires_at <= datetime.now(timezone.utc):
                _MEDIA_FILE_CACHE.pop(key, None)
                return ""
        except (TypeError, ValueError):
            return ""
        return str(value.get("file_id") or "")


def _store_media_file_id(prop: dict, image: object, file_id: str) -> None:
    if not file_id:
        return
    _load_media_file_cache()
    source = prop.get("__source_config") if isinstance(prop.get("__source_config"), dict) else {}
    ttl = max(60, int(source.get("image_ttl_seconds") or 300))
    key = _media_key(prop, image)
    with _MEDIA_FILE_CACHE_LOCK:
        _MEDIA_FILE_CACHE[key] = {
            "file_id": str(file_id),
            "expires_at": (datetime.now(timezone.utc) + timedelta(seconds=ttl)).isoformat(),
        }
        try:
            path = _media_file_cache_path()
            path.parent.mkdir(parents=True, exist_ok=True)
            temporary = path.with_suffix(path.suffix + f".{os.getpid()}.part")
            temporary.write_text(json.dumps(_MEDIA_FILE_CACHE, ensure_ascii=False), encoding="utf-8")
            os.replace(temporary, path)
        except OSError:
            pass


def _drop_media_file_ids(prop: dict, images: list) -> None:
    _load_media_file_cache()
    with _MEDIA_FILE_CACHE_LOCK:
        for image in images:
            _MEDIA_FILE_CACHE.pop(_media_key(prop, image), None)


def _message_file_id(message) -> str:
    photos = getattr(message, "photo", None) or []
    if not photos:
        return ""
    return str(getattr(photos[-1], "file_id", "") or "")


async def send_text(chat_id, text, **kwargs):
    if _client is None:
        return None
    try:
        return await _client.send_message(chat_id, text, **kwargs)
    except Exception as e:
        _log(f"send_text failed (chat={chat_id}): {e}")
        return None


async def typing(chat_id, delay=1.0):
    if _client is None:
        await asyncio.sleep(delay)
        return
    try:
        await _client.send_chat_action(chat_id, "typing")
    except Exception:
        pass
    await asyncio.sleep(delay)


async def send_property(prop, chat_id, header=None):
    """Send property with API template (formatted) or fallback."""
    if _client is None:
        return
    loop = asyncio.get_event_loop()
    code = str(prop.get("code", "?"))

    template = None
    # The list endpoint is only a summary.  The Share API is the authoritative
    # property-detail representation for search, code lookup, pagination and
    # cached rows alike.  Its per-bot disk cache prevents repeat requests;
    # failure still falls back to the normalized summary below.
    try:
        template = await loop.run_in_executor(
            None, fetch_share_template, code, True, prop.get("__source_config"))
    except Exception as e:
        _log(f"code {code}: share fetch failed ({type(e).__name__})")

    if template:
        text = format_share_template(template, code, prop)
    else:
        text = format_property_local(prop)

    if header:
        text = f"{header}\n{text}"
    # This is the last shared presentation boundary for code lookup, search,
    # saved-link and cached Share responses.  It protects against an old
    # worker/configuration or a fully formatted upstream payload bypassing the
    # normal formatter.
    text = normalize_property_message(text)

    # Search results and code lookups may contain only a property summary.
    # Resolve the gallery for this property now, using the same source
    # snapshot that produced the property. Later properties are prefetched by
    # search with a small bounded look-ahead.
    if not prop.get("template_only") and not prop.get("images"):
        try:
            from .api_client import fetch_images_by_code
            gallery_result = await loop.run_in_executor(
                None,
                fetch_images_by_code,
                code,
                True,
                prop.get("__source_config"),
                True,
            )
            gallery, gallery_status = gallery_result if isinstance(gallery_result, tuple) else (gallery_result, "ok")
            if gallery:
                prop["images"] = gallery
            elif gallery_status == "error":
                prop["gallery_source_unavailable"] = True
        except Exception as e:
            _log(f"code {code}: gallery fetch failed ({type(e).__name__})")

    # Template-only or a genuinely empty gallery: send the property text.
    if prop.get("template_only") or not prop.get("images"):
        if prop.get("gallery_source_unavailable"):
            await send_text(
                chat_id,
                text + "\n\n⚠️ عکس‌های این آگهی موقتاً در دسترس نیست؛ چند لحظه بعد دوباره تلاش کن.",
            )
        else:
            await send_text(chat_id, text)
        return

    images, save_dir = [], ""
    sent_media = False
    try:
        prepared_paths = prop.get("__prepared_image_paths")
        if isinstance(prepared_paths, list):
            images = [
                str(path) for path in prepared_paths
                if path and os.path.isfile(str(path)) and os.path.getsize(str(path)) > 500
            ]
        if not images:
            images, save_dir = await loop.run_in_executor(
                None, download_property_images_sync, prop)
        if images:
            if len(images) > 1:
                try:
                    gallery = prop.get("images", [])[:len(images)]
                    cached_ids = [_get_media_file_id(prop, item) for item in gallery]
                    media_source = cached_ids if len(cached_ids) == len(images) and all(cached_ids) else [Path(p) for p in images]
                    media = [InputMediaPhoto(item, caption=text if i == 0 else None)
                             for i, item in enumerate(media_source)]
                    sent_messages = await _client.send_media_group(chat_id, media)
                    if not all(cached_ids):
                        for item, message in zip(gallery, sent_messages or []):
                            _store_media_file_id(prop, item, _message_file_id(message))
                    sent_media = True
                except Exception as e:
                    _drop_media_file_ids(prop, prop.get("images", [])[:len(images)])
                    _log(f"code {code}: album failed ({type(e).__name__})")
            if not sent_media:
                for i, path in enumerate(images):
                    try:
                        gallery = prop.get("images", [])
                        cached_id = _get_media_file_id(prop, gallery[i]) if i < len(gallery) else ""
                        if cached_id:
                            try:
                                sent_message = await _client.send_photo(
                                    chat_id, cached_id, caption=text if i == 0 else None)
                            except Exception:
                                _drop_media_file_ids(prop, [gallery[i]])
                                cached_id = ""
                        if not cached_id:
                            with open(path, "rb") as f:
                                sent_message = await _client.send_photo(
                                    chat_id, f, caption=text if i == 0 else None)
                            if i < len(gallery):
                                _store_media_file_id(prop, gallery[i], _message_file_id(sent_message))
                        sent_media = True
                        break
                    except Exception as e:
                        _log(f"code {code}: single photo {i+1} failed ({type(e).__name__})")
        if not sent_media:
            await send_text(chat_id, text)
    except Exception as e:
        _log(f"code {code}: property send failed ({type(e).__name__})")
        await send_text(chat_id, text)
    finally:
        cleanup_dir(save_dir)

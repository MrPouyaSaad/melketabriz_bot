# bot/images.py
"""
دانلود و مدیریت عکس‌های آگهی.
"""

import os
import hashlib
import shutil
import time
import json
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Optional

import requests

from .constants import MAX_PHOTOS

try:
    from config import IMAGE_PROXY, CDN_BASE, IMAGES_DIR
except Exception:
    IMAGE_PROXY = "https://www.melketabriz.com/api/image-proxy"
    CDN_BASE = "https://cdn.obizim.ir"
    IMAGES_DIR = "downloaded_images"

os.makedirs(IMAGES_DIR, exist_ok=True)

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                  "AppleWebKit/537.36 (KHTML, like Gecko) "
                  "Chrome/120.0.0.0 Safari/537.36",
    "Referer": "https://www.melketabriz.com/",
}
NO_PROXY = {"http": None, "https": None}

_executor = ThreadPoolExecutor(max_workers=6, thread_name_prefix="img-io")


def _log(msg: str):
    ts = time.strftime("%H:%M:%S")
    print(f"[{ts}] [IMG] {msg}")


def _build_url(path: str) -> str:
    """If path is a full URL, use directly. Otherwise use the image proxy."""
    p = str(path).strip()
    if p.startswith("http://") or p.startswith("https://"):
        return p
    return f"{IMAGE_PROXY}?url={CDN_BASE}/{p}&w=750&q=70"


def _runtime_source_identity() -> str:
    try:
        from core.property_sources import read_source_config
        source = read_source_config(os.getenv("BOT_SOURCE_CONFIG_FILE", ""))
        return f"{source.get('source_id', 'default')}:{source.get('source_version', '1')}"
    except Exception:
        return "default:1"


def _image_cache_root(prop: dict | None = None) -> Path:
    """Return the private image root for the current bot runtime."""
    configured = ""
    if isinstance(prop, dict):
        configured = str(prop.get("__image_cache_dir") or "").strip()
    root = configured or os.getenv("IMAGES_DIR", "") or IMAGES_DIR
    return Path(root)


def _image_cache_path(url: str, source_identity: str = "", root: Path | None = None) -> str:
    cache_dir = (root or Path(IMAGES_DIR)) / ".cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256(f"{source_identity or _runtime_source_identity()}\n{url}".encode("utf-8")).hexdigest()
    return str(cache_dir / f"{digest}.jpg")


def _download_one(url: str, filepath: str, max_retries=2) -> Optional[str]:
    for attempt in range(1, max_retries + 1):
        try:
            r = requests.get(url, timeout=(10, 30), headers=HEADERS, proxies=NO_PROXY)
            if r.status_code == 200 and len(r.content) > 500:
                temporary = f"{filepath}.{os.getpid()}.{threading.get_ident()}.part"
                with open(temporary, "wb") as f:
                    f.write(r.content)
                    f.flush()
                    os.fsync(f.fileno())
                os.replace(temporary, filepath)
                return filepath
        except Exception as e:
            _log(f"download attempt {attempt} failed: {e}")
        if attempt < max_retries:
            time.sleep(1)
    return None


def _image_cache_fresh(path: str, ttl_seconds: int, property_expiry: str | None = None) -> bool:
    try:
        if not os.path.isfile(path) or os.path.getsize(path) <= 500:
            return False
        if time.time() - os.path.getmtime(path) > ttl_seconds:
            return False
        if property_expiry:
            from datetime import datetime, timezone
            expires = datetime.fromisoformat(str(property_expiry).replace("Z", "+00:00"))
            if expires.tzinfo is None:
                expires = expires.replace(tzinfo=timezone.utc)
            if expires.timestamp() <= time.time():
                return False
        return True
    except (OSError, TypeError, ValueError):
        return False


def _cleanup_image_cache(max_bytes: int, root: Path | None = None) -> None:
    cache_dir = (root or Path(IMAGES_DIR)) / ".cache"
    try:
        files = [path for path in cache_dir.glob("*.jpg") if path.is_file()]
        total = sum(path.stat().st_size for path in files)
        if total <= max_bytes:
            return
        for path in sorted(files, key=lambda item: item.stat().st_mtime):
            if time.time() - path.stat().st_mtime < 5:
                continue
            try:
                total -= path.stat().st_size
                path.unlink()
            except OSError:
                pass
            if total <= max_bytes:
                break
    except OSError:
        return


def download_property_images_sync(prop: dict, max_photos=MAX_PHOTOS):
    code = prop.get("code", "unknown")
    images = prop.get("images", [])[:max_photos]
    if not images:
        return [], ""
    source = prop.get("__source_config") if isinstance(prop.get("__source_config"), dict) else None
    if not source:
        try:
            from core.property_sources import read_source_config
            source = read_source_config(os.getenv("BOT_SOURCE_CONFIG_FILE", ""))
        except Exception:
            source = {"image_ttl_seconds": 300, "image_max_bytes": 268435456}
    source_identity = f"{prop.get('__source_id') or source.get('source_id', 'default')}:{prop.get('__source_version') or source.get('source_version', '1')}"
    image_root = _image_cache_root(prop)
    ttl_seconds = int(source.get("image_ttl_seconds") or 300)
    property_expiry = next((prop.get(key) or (prop.get("raw") or {}).get(key) for key in ("expiresAt", "expirationDate", "expiredAt", "validUntil")), None)
    futures = []
    ready_paths = []
    for img in images:
        path_src = img.get("image") if isinstance(img, dict) else str(img)
        url = _build_url(path_src)
        path = _image_cache_path(url, source_identity, image_root)
        if _image_cache_fresh(path, ttl_seconds, property_expiry):
            ready_paths.append(path)
        else:
            futures.append(_executor.submit(_download_one, url, path))
    downloaded = [path for path in (ready_paths + [f.result() for f in futures]) if path and os.path.isfile(path) and os.path.getsize(path) > 500]
    _log(f"code {code}: ready {len(downloaded)}/{len(images)} images ({len(futures)} downloads)")
    if futures:
        try:
            from core.cache import record_cache_metric
            record_cache_metric(os.getenv("BOT_RUNTIME_ID", ""), operation="image", image_bytes=sum(os.path.getsize(path) for path in downloaded if path not in ready_paths))
        except Exception:
            pass
    _executor.submit(_cleanup_image_cache, int(source.get("image_max_bytes") or 268435456), image_root)
    # Cache files are intentionally kept for repeated sends. They are scoped to
    # the bot's IMAGES_DIR and are never returned as a temporary cleanup dir.
    return downloaded, ""


def cleanup_dir(save_dir):
    if save_dir and os.path.isdir(save_dir):
        try:
            shutil.rmtree(save_dir)
        except Exception:
            pass


def get_executor():
    return _executor


def shutdown():
    _executor.shutdown(wait=False)

# bot/images.py
"""
دانلود و مدیریت عکس‌های آگهی.
"""

import os
import hashlib
import shutil
import time
import threading
import io
import ipaddress
import socket
import warnings
from urllib.parse import urlsplit, urlunsplit, urljoin, parse_qs
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Optional

import urllib3
from PIL import Image, ImageOps

from .constants import MAX_PROPERTY_PHOTOS

try:
    from config import IMAGE_PROXY, CDN_BASE, IMAGES_DIR
except Exception:
    IMAGE_PROXY = "https://www.melketabriz.com/api/image-proxy"
    CDN_BASE = "https://cdn.obizim.ir"
    IMAGES_DIR = "downloaded_images"

try:
    os.makedirs(IMAGES_DIR, exist_ok=True)
except OSError:
    # Web-only consumers may import the existing search parameter mapper on a
    # read-only release filesystem. Keep the bot's image pipeline intact while
    # using a private writable runtime cache in that environment.
    IMAGES_DIR = os.getenv("ADVISOR24_RUNTIME_IMAGE_DIR", "/tmp/advisor24-property-images")
    os.makedirs(IMAGES_DIR, exist_ok=True)

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                  "AppleWebKit/537.36 (KHTML, like Gecko) "
                  "Chrome/120.0.0.0 Safari/537.36",
    "Referer": "https://www.melketabriz.com/",
}
NO_PROXY = {"http": None, "https": None}

_executor = ThreadPoolExecutor(max_workers=6, thread_name_prefix="img-io")
# Separate from gallery/API work: no nested submissions or unbounded decoders.
_prepare_executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="property-media")
_dns_executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix="media-dns")
_dns_slots = threading.BoundedSemaphore(4)
_dns_cache: dict = {}
_dns_cache_lock = threading.Lock()
_DNS_TTL = 120.0
_decode_slots = threading.BoundedSemaphore(2)
MAX_DOWNLOAD_BYTES = max(1024, min(16 * 1024 * 1024, int(os.getenv("PROPERTY_MEDIA_MAX_BYTES", "8388608"))))
MAX_PROPERTY_BYTES = 24 * 1024 * 1024
MAX_IMAGE_PIXELS = 16_000_000
MAX_LONG_EDGE = 1920
PREPARATION_SECONDS = 20.0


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
    # Kept as a compatibility helper. No retry/redirect is trusted implicitly.
    try:
        content = prepare_image_bytes(fetch_image_bytes(url, time.monotonic() + PREPARATION_SECONDS))
        _write_image(filepath, content)
        return filepath
    except Exception:
        return None


def select_property_images(prop: dict, limit: int = MAX_PROPERTY_PHOTOS) -> list[dict]:
    """Stable identity/URL dedup *before* capping, scoped to this advertisement."""
    from .api_client import _normalize_property_images
    items = _normalize_property_images((prop.get("images") or [])[:100])
    primary = prop.get("primary_image") or prop.get("primaryImage")
    if primary:
        primary = primary.get("image") or primary.get("url") if isinstance(primary, dict) else primary
        items = [{"image": str(primary), "isPrimary": True}] + items
    items.sort(key=lambda item: not (item.get("isPrimary") is True or item.get("isMain") is True))
    seen_ids, seen_urls, result = set(), set(), []
    for item in items:
        owner = item.get("propertyCode") or item.get("advertisementCode") or item.get("code")
        if owner is not None and str(owner) != str(prop.get("code")):
            continue
        raw = str(item.get("image") or "").strip()
        parsed = urlsplit(raw)
        if parsed.scheme and parsed.scheme != "https" or raw.startswith("//") or not raw:
            continue
        canonical = urlunsplit((parsed.scheme.lower(), parsed.netloc.lower(), parsed.path, parsed.query, ""))
        identity = str(item.get("id") or item.get("imageId") or item.get("file_id") or "")
        if canonical in seen_urls or identity and identity in seen_ids:
            continue
        seen_urls.add(canonical)
        if identity:
            seen_ids.add(identity)
        result.append(item)
        if len(result) >= min(100, max(0, limit)):
            break
    return result if limit > 0 else []


def media_url(raw: str) -> str:
    """Original CDN image, without the legacy 750px/q70 proxy degradation."""
    parsed = urlsplit(raw)
    if parsed.scheme:
        return raw
    if raw.startswith("//") or ".." in parsed.path.split("/") or "\\" in raw:
        raise ValueError("unsafe media reference")
    return f"{CDN_BASE.rstrip('/')}/{raw.lstrip('/')}"


def public_media_target(url: str) -> tuple[object, str]:
    parsed = urlsplit(url)
    allowed = {urlsplit(CDN_BASE).hostname, urlsplit(IMAGE_PROXY).hostname,
               "www.melketabriz.com", "melketabriz.com", "arus-api.melketabriz.ir"}
    allowed.update(host.strip().lower() for host in os.getenv("PROPERTY_MEDIA_HOSTS", "").split(",") if host.strip())
    if (parsed.scheme != "https" or parsed.hostname not in allowed or parsed.port not in (None, 443)
            or parsed.username or parsed.password or parsed.fragment):
        raise ValueError("unapproved media origin")
    if "image-proxy" in parsed.path:
        target = urlsplit(parse_qs(parsed.query).get("url", [""])[0])
        # Only the known CDN may be fetched through the existing proxy.
        if (target.scheme != "https" or target.hostname != urlsplit(CDN_BASE).hostname
                or target.username or target.password or target.port not in (None, 443)):
            raise ValueError("unapproved nested media origin")
    return parsed, _resolve_public_address(parsed.hostname)


def _resolve_public_address(hostname: str) -> str:
    cached = _dns_cache.get(hostname)
    if cached and cached[1] > time.monotonic():
        return cached[0]
    # Bounded wait instead of a hard fail: when the DNS worker is busy the
    # caller gets a real lookup a moment later, not an instant error that
    # breaks an otherwise healthy photo. The single executor serializes
    # lookups, so wait for the queue instead of dropping the slot.
    if not _dns_slots.acquire(timeout=2):
        raise TimeoutError("media DNS busy")
    try:
        lookup = _dns_executor.submit(socket.getaddrinfo, hostname, 443, type=socket.SOCK_STREAM)
        try:
            addresses = lookup.result(timeout=5)
        except Exception:
            lookup.cancel()
            raise
    finally:
        _dns_slots.release()
    if not addresses or any(not ipaddress.ip_address(row[4][0]).is_global for row in addresses):
        raise ValueError("non-public media address")
    chosen = addresses[0][4][0]
    with _dns_cache_lock:
        _dns_cache[hostname] = (chosen, time.monotonic() + _DNS_TTL)
    return chosen


_pool_by_host: dict = {}
_pool_lock = threading.Lock()


def _https_pool(address, hostname):
    key = (hostname, address)
    with _pool_lock:
        pool = _pool_by_host.get(key)
        if pool is None:
            pool = urllib3.HTTPSConnectionPool(address, port=443, server_hostname=hostname,
                assert_hostname=hostname, cert_reqs="CERT_REQUIRED",
                maxsize=8, retries=False, timeout=urllib3.Timeout(connect=4, read=6))
            _pool_by_host[key] = pool
    return pool


def fetch_image_bytes(url: str, deadline: float) -> bytes:
    """DNS pinned TLS request: validated address is the one actually connected.

    No proxy, credentials, cookies or automatic redirects. Every redirect is
    revalidated. Bounds here are operational budgets, NOT claimed Bale limits.
    """
    for hop in range(3):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("media preparation deadline")
        parsed, address = public_media_target(url)
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("media preparation deadline")
        pool = _https_pool(address, parsed.hostname)
        if True:
            response = pool.urlopen("GET", urlunsplit(("", "", parsed.path or "/", parsed.query, "")),
                                    headers={**HEADERS, "Host": parsed.hostname}, redirect=False, preload_content=False)
            try:
                if response.status in (301, 302, 303, 307, 308):
                    if hop == 2:
                        raise ValueError("redirect budget")
                    url = urljoin(url, response.headers.get("Location", ""))
                    continue
                if response.status != 200 or int(response.headers.get("Content-Length", "0")) > MAX_DOWNLOAD_BYTES:
                    raise ValueError("media response rejected")
                chunks, size = [], 0
                while True:
                    if time.monotonic() >= deadline:
                        raise TimeoutError("media preparation deadline")
                    chunk = response.read(64 * 1024, decode_content=False)
                    if not chunk:
                        return b"".join(chunks)
                    size += len(chunk)
                    if size > MAX_DOWNLOAD_BYTES:
                        raise ValueError("media byte budget")
                    chunks.append(chunk)
            finally:
                response.close()
    raise ValueError("redirect budget")


def prepare_image_bytes(content: bytes) -> bytes:
    # Cache warmers outside the bot sender share the same decoder budget.
    # Wait for a decoder instead of failing instantly: under burst load the
    # third photo used to error out even though it was perfectly valid.
    if not _decode_slots.acquire(timeout=6):
        raise TimeoutError("media decoder busy")
    try:
        return _prepare_image_bytes(content)
    finally:
        _decode_slots.release()


def _prepare_image_bytes(content: bytes) -> bytes:
    """Verify real raster; preserve compatible originals, orientation and ICC."""
    if len(content) > MAX_DOWNLOAD_BYTES:
        raise ValueError("media byte budget")
    with warnings.catch_warnings():
        warnings.simplefilter("error", Image.DecompressionBombWarning)
        with Image.open(io.BytesIO(content)) as check:
            if check.format not in {"JPEG", "PNG", "WEBP"} or check.width * check.height > MAX_IMAGE_PIXELS:
                raise ValueError("media format/pixel budget")
            check.verify()
        with Image.open(io.BytesIO(content)) as image:
            image.load()
            if image.format in {"JPEG", "PNG"} and max(image.size) <= MAX_LONG_EDGE and image.getexif().get(274, 1) == 1:
                return content
            icc = image.info.get("icc_profile")
            image = ImageOps.exif_transpose(image)
            image.thumbnail((MAX_LONG_EDGE, MAX_LONG_EDGE), Image.Resampling.LANCZOS)
            if image.mode in {"RGBA", "LA", "P"}:
                rgba = image.convert("RGBA")
                image = Image.new("RGB", rgba.size, "white")
                image.paste(rgba, mask=rgba.getchannel("A"))
            else:
                image = image.convert("RGB")
            output = io.BytesIO()
            image.save(output, "JPEG", quality=85, **({"icc_profile": icc} if icc else {}))
            result = output.getvalue()
            if len(result) > MAX_DOWNLOAD_BYTES:
                raise ValueError("prepared media byte budget")
            return result


def _write_image(path: str, content: bytes) -> None:
    temporary = f"{path}.{os.getpid()}.{threading.get_ident()}.part"
    try:
        with open(temporary, "wb") as handle:
            handle.write(content)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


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


def download_property_images_sync(prop: dict, max_photos=MAX_PROPERTY_PHOTOS):
    code = prop.get("code", "unknown")
    images = select_property_images(prop, 100)
    if not images:
        return [], ""
    source = prop.get("__source_config") if isinstance(prop.get("__source_config"), dict) else None
    if not source:
        try:
            from core.property_sources import read_source_config
            source = read_source_config(os.getenv("BOT_SOURCE_CONFIG_FILE", ""))
        except Exception:
            source = {"image_ttl_seconds": 300, "image_max_bytes": 268435456}
    bot_scope = source.get('__cache_bot_id') or os.getenv('BOT_RUNTIME_ID', 'default')
    environment = source.get('__cache_environment') or os.getenv('BOT_ENVIRONMENT', 'production')
    source_identity = f"delivery-v2:{bot_scope}:{environment}:{prop.get('__source_id') or source.get('source_id', 'default')}:{prop.get('__source_version') or source.get('source_version', '1')}:{source.get('cache_generation', '0')}:{code}"
    image_root = _image_cache_root(prop)
    ttl_seconds = int(source.get("image_ttl_seconds") or 300)
    property_expiry = next((prop.get(key) or (prop.get("raw") or {}).get(key) for key in ("expiresAt", "expirationDate", "expiredAt", "validUntil")), None)
    downloaded, origins, hashes = [], [], set()
    deadline, total_bytes = time.monotonic() + PREPARATION_SECONDS, 0
    for img in images:
        try:
            if time.monotonic() >= deadline or len(downloaded) >= min(MAX_PROPERTY_PHOTOS, max_photos):
                break
            url = media_url(img["image"])
            # Cache hits are origin-checked too; no arbitrary local prepared paths.
            public_media_target(url)
            path = _image_cache_path(url, source_identity, image_root)
            if _image_cache_fresh(path, ttl_seconds, property_expiry) and os.path.getsize(path) <= MAX_DOWNLOAD_BYTES:
                content = prepare_image_bytes(Path(path).read_bytes())
            else:
                content = prepare_image_bytes(fetch_image_bytes(url, deadline))
                _write_image(path, content)
            digest = hashlib.sha256(content).digest()
            if digest in hashes or total_bytes + len(content) > MAX_PROPERTY_BYTES:
                continue
            hashes.add(digest)
            total_bytes += len(content)
            downloaded.append(path)
            origins.append(img)
        except Exception:
            continue  # One broken photo never suppresses the other real photos.
    # Exact mapping after invalid/duplicate photos are removed (file-id safety).
    prop["__prepared_image_origins"] = origins
    _cleanup_image_cache(int(source.get("image_max_bytes") or 268435456), image_root)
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


def get_preparation_executor():
    return _prepare_executor


def shutdown():
    _executor.shutdown(wait=False)
    _prepare_executor.shutdown(wait=False, cancel_futures=True)
    _dns_executor.shutdown(wait=False, cancel_futures=True)

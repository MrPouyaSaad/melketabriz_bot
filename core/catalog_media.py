"""Bounded raster ingestion; no user-provided URLs or filesystem paths.

Only the existing source's public HTTPS image origins are allowed. Reuses
the existing image-cache key/TTL, but does not use its unbounded downloader.
"""
from __future__ import annotations

import io
import ipaddress
import os
import socket
import time
import warnings
from pathlib import Path
from urllib.parse import urlsplit

import requests
from PIL import Image, ImageOps

MAX_IMAGE_BYTES = 5 * 1024 * 1024
MAX_PIXELS = 16_000_000


def raster_bytes(content: bytes, *, logo: bool = False) -> bytes:
    if len(content) > MAX_IMAGE_BYTES:
        raise ValueError("حجم تصویر بیش از حد مجاز است")
    with warnings.catch_warnings():
        warnings.simplefilter("error", Image.DecompressionBombWarning)
        with Image.open(io.BytesIO(content)) as image:
            if image.format not in {"JPEG", "PNG", "WEBP"} or image.width * image.height > MAX_PIXELS:
                raise ValueError("نوع یا ابعاد تصویر مجاز نیست")
            image = ImageOps.exif_transpose(image).convert("RGBA" if logo else "RGB")
            image.thumbnail((500, 500) if logo else (1200, 900))
            output = io.BytesIO()
            image.save(output, format="PNG" if logo else "JPEG", **({} if logo else {"quality": 85}))
            return output.getvalue()


def approved_image_url(raw: str, source: dict) -> str:
    from bot.images import _build_url, CDN_BASE, IMAGE_PROXY
    original = urlsplit(raw)
    if (original.scheme and original.scheme != "https") or raw.startswith("//") or ".." in original.path.split("/"):
        raise ValueError("image scheme/path not approved")
    allowed = {urlsplit(str(value)).hostname for value in
               (source.get("site_base"), source.get("api_base_url"), CDN_BASE, IMAGE_PROXY)}
    # An operator may configure extra trusted CDN origins; customers cannot.
    allowed.update(host.strip().lower() for host in os.getenv("CATALOG_IMAGE_HOSTS", "").split(",") if host.strip())
    url = _build_url(raw)
    parsed = urlsplit(url)
    if (parsed.scheme != "https" or parsed.hostname not in allowed or parsed.port not in (None, 443)
            or parsed.username or parsed.password):
        raise ValueError("image origin not approved")
    addresses = socket.getaddrinfo(parsed.hostname, 443, type=socket.SOCK_STREAM)
    if not addresses or any(not ipaddress.ip_address(item[4][0]).is_global for item in addresses):
        raise ValueError("non-public image destination")
    return url


def primary_image(raw: str | None, source: dict, cache_root: Path, deadline: float) -> bytes | None:
    if not raw or time.monotonic() >= deadline:
        return None
    try:
        from bot.images import _image_cache_path, _image_cache_fresh
        url = approved_image_url(raw, source)
        identity = f"{source.get('source_id', 'default')}:{source.get('source_version', '1')}"
        cached = Path(_image_cache_path(url, identity, cache_root))
        if _image_cache_fresh(str(cached), int(source.get("image_ttl_seconds") or 300)) and cached.stat().st_size <= MAX_IMAGE_BYTES:
            return raster_bytes(cached.read_bytes())
        # No redirects, cookies or environment proxy credentials. Stream cap
        # applies even when Content-Length is absent or false.
        with requests.Session() as session:
            session.trust_env = False
            with session.get(url, stream=True, allow_redirects=False, timeout=(2, 3)) as response:
                if response.status_code != 200:
                    return None
                chunks, size = [], 0
                for chunk in response.iter_content(65536):
                    size += len(chunk)
                    if size > MAX_IMAGE_BYTES or time.monotonic() >= deadline:
                        return None
                    chunks.append(chunk)
                result = raster_bytes(b"".join(chunks))
        # Cache normalized raster atomically using the existing key format.
        temporary = cached.with_suffix(f".{os.getpid()}.part")
        try:
            temporary.write_bytes(result)
            os.replace(temporary, cached)
        finally:
            temporary.unlink(missing_ok=True)
        return result
    except Exception:
        return None

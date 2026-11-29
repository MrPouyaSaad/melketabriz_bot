import os, json, hashlib, time, threading, urllib.request, urllib.parse
from pathlib import Path
from typing import Dict, List, Optional
import mimetypes

MEDIA_ROOT = Path("/opt/advisor24/property-media")
PROPERTY_API = "https://advisor24.ir/property-test/api/v1/properties"
PROPERTY_KEY = os.environ["PROPERTY_LOOKUP_API_KEY"]
PUBLIC_BASE = "https://advisor24.ir/property-media"
ALLOWED_HOSTS = {"cdn.obizim.ir", "www.melketabriz.com", "melketabriz.com"}
MAX_IMAGE_BYTES = 10 * 1024 * 1024
MAX_IMAGES = 20
CACHE_TTL = 86400 * 7
_locks: Dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()

def _lock_for(code):
    with _locks_guard:
        if code not in _locks:
            _locks[code] = threading.Lock()
        return _locks[code]

def _ensure_dir(p):
    p.mkdir(parents=True, exist_ok=True)

def _fetch_property(code):
    req = urllib.request.Request(f"{PROPERTY_API}/{code}")
    req.add_header("Authorization", f"Bearer {PROPERTY_KEY}")
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read())

def _validate_image(data):
    # magic bytes
    if data[:2] == b"\xff\xd8":
        mime = "image/jpeg"
        ext = "jpg"
    elif data[:8] == b"\x89PNG\r\n\x1a\n":
        mime = "image/png"
        ext = "png"
    elif data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        mime = "image/webp"
        ext = "webp"
    else:
        return None
    # dimension parse via pillow if available
    width = height = 0
    try:
        from PIL import Image
        import io
        im = Image.open(io.BytesIO(data))
        width, height = im.size
    except Exception:
        pass
    return mime, ext, width, height

def _download_one(url, dest):
    parsed = urllib.parse.urlsplit(url)
    if parsed.hostname not in ALLOWED_HOSTS:
        raise ValueError("host not allowed")
    # quote path for spaces/unicode
    quoted_path = urllib.parse.quote(parsed.path, safe="/")
    url = urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, quoted_path, parsed.query, parsed.fragment))
    # block private IPs
    import socket
    try:
        ip = socket.gethostbyname(parsed.hostname)
    except Exception:
        raise ValueError("dns fail")
    if ip.startswith("127.") or ip.startswith("10.") or ip.startswith("192.168.") or ip.startswith("169.254.") or ip == "0.0.0.0":
        raise ValueError("private ip")
    req = urllib.request.Request(url, headers={"User-Agent": "advisor24-mcp/1.0"})
    with urllib.request.urlopen(req, timeout=30) as r:
        data = r.read(MAX_IMAGE_BYTES + 1)
    if len(data) > MAX_IMAGE_BYTES:
        raise ValueError("too large")
    v = _validate_image(data)
    if not v:
        raise ValueError("invalid image")
    mime, ext, w, h = v
    tmp = dest.with_suffix(".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, dest)
    return mime, ext, w, h, len(data), hashlib.sha256(data).hexdigest()

def download_property_images(code, force_refresh=False):
    code = str(code)
    lock = _lock_for(code)
    with lock:
        dirp = MEDIA_ROOT / code
        _ensure_dir(dirp)
        manifest_path = dirp / "manifest.json"
        # check cache
        if not force_refresh and manifest_path.exists():
            try:
                m = json.loads(manifest_path.read_text())
                age = time.time() - m.get("cached_at_ts", 0)
                if age < CACHE_TTL:
                    # verify files exist
                    ok = all((dirp / img["filename"]).exists() for img in m.get("images", []))
                    if ok:
                        return m
            except Exception:
                pass
        # fetch property
        prop = _fetch_property(code)
        data = prop.get("data", prop)
        raw_imgs = data.get("images", [])
        # normalize to urls
        urls = []
        for item in raw_imgs:
            raw_url = item.get("image") if isinstance(item, dict) else item
            if not isinstance(raw_url, str):
                continue
            raw_url = raw_url.strip()
            if raw_url.startswith("/"):
                raw_url = "https://cdn.obizim.ir" + raw_url
            elif not raw_url.startswith("http"):
                raw_url = "https://cdn.obizim.ir/" + raw_url.lstrip("/")
            urls.append(raw_url)
        urls = urls[:MAX_IMAGES]
        # dedupe
        seen = set()
        uniq = []
        for u in urls:
            if u in seen:
                continue
            seen.add(u)
            uniq.append(u)
        urls = uniq
        # clean old files
        for f in dirp.iterdir():
            if f.name != "manifest.json":
                try:
                    f.unlink()
                except Exception:
                    pass
        images = []
        failed = []
        for idx, url in enumerate(urls, 1):
            # determine ext from url
            ext_guess = os.path.splitext(urllib.parse.urlsplit(url).path)[1].lstrip(".").lower()
            if ext_guess not in ("jpg", "jpeg", "png", "webp"):
                ext_guess = "webp"
            if ext_guess == "jpeg":
                ext_guess = "jpg"
            fname = f"{idx:02d}.{ext_guess}"
            dest = dirp / fname
            try:
                mime, ext, w, h, size, sha = _download_one(url, dest)
                # rename if ext differs
                if ext != ext_guess:
                    newname = f"{idx:02d}.{ext}"
                    newdest = dirp / newname
                    os.replace(dest, newdest)
                    dest = newdest
                    fname = newname
                images.append({
                    "index": idx,
                    "filename": fname,
                    "source_url": url,
                    "public_url": f"{PUBLIC_BASE}/{code}/{fname}",
                    "mime_type": mime,
                    "width": w,
                    "height": h,
                    "sha256": sha,
                    "bytes": size,
                })
            except Exception as e:
                failed.append({"index": idx, "url": url, "error": str(e)})
                # remove partial
                try:
                    dest.unlink(missing_ok=True)
                except Exception:
                    pass
        manifest = {
            "code": code,
            "image_count": len(images),
            "source_image_count": len(urls),
            "downloaded_count": len(images),
            "failed_count": len(failed),
            "failed": failed,
            "images": images,
            "cached_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "cached_at_ts": time.time(),
        }
        # atomic write manifest
        tmpm = dirp / "manifest.tmp"
        tmpm.write_text(json.dumps(manifest, ensure_ascii=False, indent=2))
        os.replace(tmpm, manifest_path)
        return manifest

def get_cached_manifest(code):
    dirp = MEDIA_ROOT / str(code)
    mp = dirp / "manifest.json"
    if not mp.exists():
        return None
    try:
        return json.loads(mp.read_text())
    except Exception:
        return None

def get_image_bytes(code, index):
    m = get_cached_manifest(code)
    if not m:
        m = download_property_images(code)
    imgs = m.get("images", [])
    for img in imgs:
        if img["index"] == index:
            fpath = MEDIA_ROOT / str(code) / img["filename"]
            if fpath.exists():
                return fpath.read_bytes(), img["mime_type"], img
    return None

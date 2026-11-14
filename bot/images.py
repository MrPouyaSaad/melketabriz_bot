# bot/images.py
"""
دانلود و مدیریت عکس‌های آگهی.
"""

import os
import shutil
import time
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


def _download_one(url: str, filepath: str, max_retries=2) -> Optional[str]:
    for attempt in range(1, max_retries + 1):
        try:
            r = requests.get(url, timeout=(10, 30), headers=HEADERS, proxies=NO_PROXY)
            if r.status_code == 200 and len(r.content) > 500:
                with open(filepath, "wb") as f:
                    f.write(r.content)
                return filepath
        except Exception as e:
            _log(f"download attempt {attempt} failed: {e}")
        if attempt < max_retries:
            time.sleep(1)
    return None


def download_property_images_sync(prop: dict, max_photos=MAX_PHOTOS):
    code = prop.get("code", "unknown")
    save_dir = os.path.join(IMAGES_DIR, str(code))
    os.makedirs(save_dir, exist_ok=True)
    images = prop.get("images", [])[:max_photos]
    if not images:
        return [], save_dir
    futures = []
    for idx, img in enumerate(images, start=1):
        path_src = img.get("image") if isinstance(img, dict) else str(img)
        url = _build_url(path_src)
        path = os.path.join(save_dir, f"{code}_{idx}.jpg")
        futures.append(_executor.submit(_download_one, url, path))
    results = [f.result() for f in futures]
    downloaded = [r for r in results if r]
    _log(f"code {code}: downloaded {len(downloaded)}/{len(images)} images")
    return downloaded, save_dir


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
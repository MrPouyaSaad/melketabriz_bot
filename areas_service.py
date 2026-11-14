# areas_service.py
"""
سرویس لیست مناطق (areas) از API ملک تبریز
=========================================
- دریافت صفحه‌به‌صفحه با limit=50 (چون limit=200 timeout می‌دهد)
- کش در حافظه (با TTL)
- کش در فایل برای fallback
"""

import json
import os
import time
from typing import Optional

import requests

from config import API_BASE_URL

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                  "AppleWebKit/537.36 (KHTML, like Gecko) "
                  "Chrome/120.0.0.0 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
    "Referer": "https://www.melketabriz.com/",
}
NO_PROXY = {"http": None, "https": None}

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
AREAS_CACHE_FILE = os.path.join(BASE_DIR, "areas_cache.json")
CACHE_TTL_SECONDS = 6 * 3600   # ۶ ساعت

_mem_cache = {"data": None, "ts": 0}


def _areas_endpoint() -> str:
    """آدرس لیست مناطق را از API_BASE_URL استخراج می‌کند."""
    # اگر API_BASE_URL مسیر properties است، ریشه را بگیر
    base = API_BASE_URL.rstrip("/")
    # اگر آخرش properties/list یا مشابه بود، parent بگیر
    marker = "/properties/"
    if marker in base:
        base = base.split(marker)[0]
    return base + "/areas/list/with-search"


def _fetch_page(page: int, limit: int = 50, timeout=(10, 30)) -> list:
    url = _areas_endpoint()
    try:
        r = requests.get(url, params={"page": page, "limit": limit},
                         headers=HEADERS, timeout=timeout, proxies=NO_PROXY)
        r.raise_for_status()
        data = r.json()
        if not data.get("status"):
            return []
        return data.get("data", {}).get("list", []) or []
    except Exception as e:
        print(f"[AREAS] page {page} failed: {e}")
        return []


def _load_from_file() -> Optional[list]:
    if not os.path.exists(AREAS_CACHE_FILE):
        return None
    try:
        with open(AREAS_CACHE_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict) and "data" in data:
            return data["data"]
        if isinstance(data, list):
            return data
    except Exception as e:
        print(f"[AREAS] cache read failed: {e}")
    return None


def _save_to_file(areas: list):
    try:
        with open(AREAS_CACHE_FILE, "w", encoding="utf-8") as f:
            json.dump({"ts": time.time(), "data": areas}, f, ensure_ascii=False)
    except Exception as e:
        print(f"[AREAS] cache write failed: {e}")


def _download_all_areas() -> list:
    """همه مناطق را با صفحه‌بندی limit=50 می‌گیرد."""
    all_areas = []
    for page in range(1, 20):  # حداکثر ۲۰ صفحه
        batch = _fetch_page(page, limit=50)
        if not batch:
            break
        all_areas.extend(batch)
        if len(batch) < 50:
            break
    # de-dup بر اساس _id
    seen, uniq = set(), []
    for a in all_areas:
        _id = a.get("_id")
        if _id and _id not in seen:
            seen.add(_id)
            uniq.append(a)
    # مرتب‌سازی بر اساس نام
    uniq.sort(key=lambda x: x.get("name", ""))
    return uniq


def get_areas(force_refresh: bool = False) -> list:
    """
    لیست مناطق را برمی‌گرداند.
    اولویت: کش حافظه → کش فایل → دانلود از API
    """
    now = time.time()

    if not force_refresh and _mem_cache["data"] and (now - _mem_cache["ts"] < CACHE_TTL_SECONDS):
        return _mem_cache["data"]

    areas = _download_all_areas()
    if areas:
        _mem_cache["data"] = areas
        _mem_cache["ts"] = now
        _save_to_file(areas)
        print(f"[AREAS] loaded {len(areas)} areas from API")
        return areas

    # fallback: فایل
    cached = _load_from_file()
    if cached:
        print(f"[AREAS] using cached {len(cached)} areas")
        _mem_cache["data"] = cached
        _mem_cache["ts"] = now
        return cached

    print("[AREAS] no areas available")
    return []


def find_area_by_name(name: str) -> Optional[dict]:
    """جستجوی منطقه بر اساس بخشی از نام."""
    if not name:
        return None
    n = name.strip()
    areas = get_areas()
    # اول exact
    for a in areas:
        if a.get("name", "").strip() == n:
            return a
    # بعد contains
    for a in areas:
        if n in a.get("name", ""):
            return a
    return None


def refresh_areas_async():
    """برای رفرش دستی از ترد جداگانه."""
    import threading
    t = threading.Thread(target=get_areas, kwargs={"force_refresh": True}, daemon=True)
    t.start()
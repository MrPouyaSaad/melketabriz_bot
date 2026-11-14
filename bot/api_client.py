# bot/api_client.py
"""
کلاینت API ملک تبریز — لیست آگهی‌ها، شمارش، دریافت با کد.
"""

import time
from typing import Optional

import requests

from .constants import SITE_BASE, SHARE_API

try:
    from config import API_BASE_URL
except Exception:
    API_BASE_URL = "https://arus-api.melketabriz.ir/api/apu"

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                  "AppleWebKit/537.36 (KHTML, like Gecko) "
                  "Chrome/120.0.0.0 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "fa-IR,fa;q=0.9,en;q=0.8",
    "Referer": "https://www.melketabriz.com/",
}
NO_PROXY = {"http": None, "https": None}


def log(tag, msg):
    ts = time.strftime("%H:%M:%S")
    print(f"[{ts}] [{tag}] {msg}")


def _api_get(endpoint: str, params: dict, timeout=(10, 45)) -> dict:
    url = API_BASE_URL.rstrip("/") + "/" + endpoint.lstrip("/")
    for attempt in range(1, 4):
        try:
            r = requests.get(url, params=params, headers=HEADERS,
                             timeout=timeout, proxies=NO_PROXY)
            r.raise_for_status()
            return r.json()
        except Exception as e:
            log("API", f"attempt {attempt}: {e}")
            if attempt < 3:
                time.sleep(2 * attempt)
    return {"status": False}


def _normalize_prop_list(data: dict) -> list:
    if not data:
        return []
    d = data.get("data", {})
    if isinstance(d, list):
        return d
    if isinstance(d, dict):
        return d.get("list", []) or []
    return []


def fetch_properties(filters: dict, page=1, limit=24) -> dict:
    params = {"page": page, "limit": limit}
    params.update(filters)
    data = _api_get("/properties/list", params)
    if not data.get("status"):
        return {"status": False, "list": []}
    return {"status": True, "list": _normalize_prop_list(data)}


def count_properties(filters: dict) -> int:
    total = 0
    for page in range(1, 31):
        r = fetch_properties(filters, page=page, limit=24)
        if not r.get("status"):
            break
        props = r.get("list", [])
        if not props:
            break
        total += len(props)
        if len(props) < 24:
            break
    return total


def _fa_to_en_digits(s: str) -> str:
    return str(s).translate(str.maketrans(
        "۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩٬,،",
        "01234567890123456789,,,",
    ))


# ============================================================
#  جستجوی عکس با کد از طریق لیست عمومی
# ============================================================

def fetch_images_by_code(code: str) -> list:
    """
    تلاش برای دریافت عکس‌های آگهی با کد.
    چند استراتژی را امتحان می‌کند:
      ۱. فیلتر مستقیم code در /properties/list
      ۲. جستجو در صفحات لیست (اگر code در نتایج فیلترشده نیامد)
    خروجی: لیست dictهای {"image": "..."} یا [].
    """
    code_str = str(code).strip()

    # --- استراتژی ۱: فیلتر مستقیم code ---
    for limit in (100, 50, 24):
        data = _api_get("/properties/list", {"code": code_str, "limit": limit})
        if data.get("status"):
            lst = _normalize_prop_list(data)
            for raw in lst:
                if str(raw.get("code", "")).strip() == code_str:
                    imgs = raw.get("images") or []
                    if imgs:
                        log("IMG", f"code {code_str}: found via filter (limit={limit}, {len(imgs)} imgs)")
                        return imgs

    # --- استراتژی ۲: جستجو در صفحات لیست ---
    # با sort=جدیدترین و بدون فیلتر، چند صفحه را می‌گردیم
    log("IMG", f"code {code_str}: filter failed, scanning pages...")
    for page in range(1, 11):
        data = _api_get("/properties/list", {
            "page": page,
            "limit": 24,
            "sort": "-createdAt",
        })
        if not data.get("status"):
            break
        lst = _normalize_prop_list(data)
        if not lst:
            break
        for raw in lst:
            if str(raw.get("code", "")).strip() == code_str:
                imgs = raw.get("images") or []
                if imgs:
                    log("IMG", f"code {code_str}: found via scan (page={page}, {len(imgs)} imgs)")
                    return imgs
        time.sleep(0.3)

    log("IMG", f"code {code_str}: no images found")
    return []


# ============================================================
#  دریافت از share API (fallback)
# ============================================================

def fetch_property_from_share(code: str) -> Optional[dict]:
    """
    دریافت آگهی از share/by-code + استخراج prop حداقلی از template.
    سپس تلاش می‌کند عکس‌ها را هم بگیرد.
    """
    import re as _re

    code_str = str(code).strip()
    url = f"{SHARE_API}/{code_str}"
    try:
        r = requests.get(url, timeout=20, headers=HEADERS, proxies=NO_PROXY)
        if r.status_code != 200:
            return None
        data = r.json()
        if data.get("status") != "success":
            return None
        template = (data.get("data") or {}).get("template")
        if not template:
            return None
    except Exception as e:
        log("SHARE", f"code {code_str}: {e}")
        return None

    prop = {
        "code": code_str,
        "title": "",
        "city": "",
        "area": "",
        "space": None,
        "is_rental": False,
        "images": [],
        "realtor": "",
        "link": f"/p/{code_str}",
        "full_link": f"{SITE_BASE}/p/{code_str}",
        "price": None,
        "deposit": None,
        "rent": None,
        "template_only": True,
    }

    # عنوان
    m = _re.search(r"💥\s*([^\n]+)", template)
    if m:
        prop["title"] = m.group(1).strip()

    # منطقه
    m = _re.search(r"در\s+([^\n🌸]+)", template)
    if m:
        prop["area"] = m.group(1).strip()

    # متراژ
    m = _re.search(r"متراژ:\s*([\d۰-۹]+)", template)
    if m:
        prop["space"] = _fa_to_en_digits(m.group(1))

    # قیمت
    if "ودیعه" in template or "اجاره" in template:
        prop["is_rental"] = True
        m = _re.search(r"ودیعه:\s*([\d۰-۹٬,]+)", template)
        if m:
            cleaned = _fa_to_en_digits(m.group(1)).replace(",", "")
            try:
                prop["deposit"] = int(cleaned)
            except ValueError:
                prop["deposit"] = 0
        m = _re.search(r"اجاره[^\:]*:\s*([\d۰-۹٬,]+)", template)
        if m:
            cleaned = _fa_to_en_digits(m.group(1)).replace(",", "")
            try:
                prop["rent"] = int(cleaned)
            except ValueError:
                prop["rent"] = 0
    else:
        m = _re.search(r"قیمت:\s*([\d۰-۹٬,]+)", template)
        if m:
            cleaned = _fa_to_en_digits(m.group(1)).replace(",", "")
            try:
                prop["price"] = int(cleaned)
            except ValueError:
                prop["price"] = 0

    # ✅ تلاش برای دریافت عکس‌ها
    try:
        images = fetch_images_by_code(code_str)
        if images:
            prop["images"] = images
            prop["template_only"] = False  # چون عکس داریم
    except Exception as e:
        log("IMG", f"code {code_str}: image fetch failed {e}")

    return prop


def fetch_property_by_code(code: str) -> Optional[dict]:
    """
    دریافت آگهی با کد.
    اول از /properties/list (کامل + عکس‌ها).
    اگر پیدا نشد → از share/by-code + تلاش برای عکس‌ها.
    """
    # تلاش ۱: از لیست
    data = _api_get("/properties/list", {"code": code, "limit": 100})
    if data.get("status"):
        lst = _normalize_prop_list(data)
        if lst:
            target = str(code).strip()
            for raw in lst:
                if str(raw.get("code", "")).strip() == target:
                    return parse_property(raw)

    # تلاش ۲: از share + عکس
    share = fetch_property_from_share(code)
    if share:
        return share

    return None


def parse_property(raw: dict) -> dict:
    if not raw:
        return {}
    rental = raw.get("isRental", False)
    p = {
        "code": raw.get("code"),
        "title": raw.get("title", ""),
        "city": (raw.get("city") or {}).get("name", ""),
        "area": (raw.get("area") or {}).get("name", ""),
        "space": raw.get("space"),
        "is_rental": rental,
        "images": raw.get("images", []) or [],
        "realtor": raw.get("relatedRealtor", ""),
        "link": raw.get("link", ""),
        "full_link": f"{SITE_BASE}/p/{raw.get('code', '')}",
    }
    if rental:
        p["deposit"] = raw.get("deposite_price", 0)
        p["rent"] = raw.get("rent_price", 0)
        p["price"] = None
    else:
        p["price"] = raw.get("totalPrice", 0)
        p["deposit"] = None
        p["rent"] = None
    return p
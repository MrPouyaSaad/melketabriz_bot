# api_client.py
"""
کلاینت API سایت ملک تبریز
=========================
توابع کمکی برای دریافت، شمارش و فرمت کردن آگهی‌ها.
این فایل عمدتاً برای استفاده‌ی مستقل یا تست است؛
نسخه‌ی درون‌ربات همان توابع داخل main_bale_v5.py هستند.
"""

import time
import requests

from config import API_BASE_URL, IMAGE_PROXY, CDN_BASE

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "fa-IR,fa;q=0.9,en;q=0.8",
    "Referer": "https://www.melketabriz.com/",
    "Origin": "https://www.melketabriz.com",
}

NO_PROXY = {"http": None, "https": None}


def fetch_properties(filters: dict, page=1, limit=24, max_retries=3) -> dict:
    """دریافت لیست آگهی‌ها با فیلترهای داده‌شده."""
    params = {"page": page, "limit": limit}
    params.update(filters)

    for attempt in range(1, max_retries + 1):
        try:
            r = requests.get(API_BASE_URL, params=params, headers=HEADERS,
                             timeout=(10, 45), proxies=NO_PROXY)
            r.raise_for_status()
            return r.json()
        except requests.exceptions.Timeout as e:
            print(f"[API] TIMEOUT attempt {attempt}: {e}")
        except requests.exceptions.ConnectionError as e:
            print(f"[API] CONN ERROR attempt {attempt}: {e}")
        except Exception as e:
            print(f"[API] ERROR attempt {attempt}: {type(e).__name__}: {e}")
        if attempt < max_retries:
            time.sleep(3 * attempt)
    return {"status": False, "error": "All retries failed"}


def fetch_property_by_code(code: str) -> dict:
    """
    دریافت یک آگهی با کد آن.
    خروجی: dict خام آگهی یا {} در صورت نبود.
    """
    result = fetch_properties({"code": str(code)}, page=1, limit=24)
    if not result.get("status"):
        return {}
    lst = result.get("data", {}).get("list", [])
    if not lst:
        return {}
    target = str(code)
    for raw in lst:
        if str(raw.get("code")) == target:
            return raw
    return {}


def count_properties(filters: dict) -> int:
    """شمارش آگهی‌ها (اول با totalCount، بعد با صفحه‌بندی)."""
    result = fetch_properties(filters, page=1, limit=1)
    if result.get("status"):
        data = result.get("data", {})
        for key in ("totalCount", "total", "count", "totalItems", "total_count"):
            if key in data and isinstance(data[key], int):
                print(f"[API] count from field '{key}': {data[key]}")
                return data[key]
        if data.get("list"):
            return -1

    print("[API] counting by pagination...")
    total = 0
    for page in range(1, 31):
        r = fetch_properties(filters, page=page, limit=24)
        if not r.get("status"):
            break
        props = r.get("data", {}).get("list", [])
        if not props:
            break
        total += len(props)
        if len(props) < 24:
            break
        time.sleep(0.5)
    print(f"[API] counted {total} properties")
    return total


def iter_properties_pages(filters: dict, limit=24, max_pages=20,
                          cancel_check=None):
    """ژنراتور صفحه‌به‌صفحه."""
    for page in range(1, max_pages + 1):
        if cancel_check and cancel_check():
            return

        result = fetch_properties(filters, page=page, limit=limit)
        if not result.get("status"):
            return

        props = result.get("data", {}).get("list", [])
        if not props:
            return

        is_last = len(props) < limit or page == max_pages
        print(f"[API] page {page}: {len(props)} props")
        yield page, props, is_last

        if is_last:
            return
        time.sleep(0.8)


def build_image_url(image_path: str, width=750, quality=70) -> str:
    """ساخت URL عکس از مسیر خام."""
    return f"{IMAGE_PROXY}?url={CDN_BASE}/{image_path}&w={width}&q={quality}"


def format_property_message(prop: dict) -> str:
    """فرمت HTML ساده برای استفاده‌ی مستقل."""
    title = prop.get("title", "بدون عنوان")
    code = prop.get("code", "-")
    area = (prop.get("area") or {}).get("name", "-")
    city = (prop.get("city") or {}).get("name", "-")
    space = prop.get("space", "-")
    realtor = prop.get("relatedRealtor", "-")
    link = prop.get("link", "")
    full_link = f"https://www.melketabriz.com{link}" if link else ""

    is_rental = prop.get("isRental", False)
    trade_name = (prop.get("tradeType") or {}).get("name", "")

    text = (
        f"🏠 <b>{title}</b>\n"
        f"🔖 کد: <code>{code}</code>\n"
        f"📍 {city} - {area}\n"
        f"📐 متراژ: {space} متر\n"
    )

    if is_rental or trade_name == "رهن و اجاره":
        deposite = prop.get("deposite_price", 0)
        rent = prop.get("rent_price", 0)
        dep_str = f"{deposite:,}" if isinstance(deposite, int) else str(deposite)
        rent_str = f"{rent:,}" if isinstance(rent, int) else str(rent)
        text += f"💰 ودیعه: <b>{dep_str}</b> تومان\n"
        text += f"📅 اجاره ماهانه: <b>{rent_str}</b> تومان\n"
    else:
        price = prop.get("totalPrice", 0)
        price_str = f"{price:,}" if isinstance(price, int) else str(price)
        text += f"💰 قیمت: <b>{price_str}</b> تومان\n"

    text += f"👤 مشاور: {realtor}\n"
    if full_link:
        text += f"🔗 <a href='{full_link}'>مشاهده در سایت</a>"
    return text
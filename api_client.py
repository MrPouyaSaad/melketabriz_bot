# api_client.py
import time
import requests
from config_tel import API_BASE_URL, IMAGE_PROXY, CDN_BASE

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


def count_properties(filters: dict) -> int:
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
    return f"{IMAGE_PROXY}?url={CDN_BASE}/{image_path}&w={width}&q={quality}"


def format_property_message(prop: dict) -> str:
    title = prop.get("title", "بدون عنوان")
    code = prop.get("code", "-")
    area = prop.get("area", {}).get("name", "-")
    city = prop.get("city", {}).get("name", "-")
    space = prop.get("space", "-")
    realtor = prop.get("relatedRealtor", "-")
    link = prop.get("link", "")
    full_link = f"https://www.melketabriz.com{link}" if link else ""

    is_rental = prop.get("isRental", False)
    trade_name = prop.get("tradeType", {}).get("name", "")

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
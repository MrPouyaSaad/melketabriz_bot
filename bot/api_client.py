"""

کلاینت API ملک تبریز — لیست آگهی‌ها، شمارش، دریافت با کد، enrich با share/by-code.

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

            log("API", f"attempt {attempt} failed: {e}")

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

#  Image search by code

# ============================================================



def fetch_images_by_code(code: str) -> list:

    code_str = str(code).strip()

    for limit in (100, 50, 24):

        data = _api_get("/properties/list", {"code": code_str, "limit": limit})

        if data.get("status"):

            lst = _normalize_prop_list(data)

            for raw in lst:

                if str(raw.get("code", "")).strip() == code_str:

                    imgs = raw.get("images") or []

                    if imgs:

                        log("IMG", f"code {code_str}: found ({len(imgs)} images)")

                        return imgs



    log("IMG", f"code {code_str}: filter failed, scanning pages...")

    for page in range(1, 11):

        data = _api_get("/properties/list", {"page": page, "limit": 24})

        if not data.get("status"):

            break

        lst = _normalize_prop_list(data)

        if not lst:

            break

        for raw in lst:

            if str(raw.get("code", "")).strip() == code_str:

                imgs = raw.get("images") or []

                if imgs:

                    return imgs

        time.sleep(0.3)

    return []





def fetch_images_from_html(code: str) -> list:
    """استخراج آدرس عکس‌ها از صفحه عمومی آگهی."""
    import re as _re
    from urllib.parse import urljoin

    code_str = str(code).strip()
    url = f"{SITE_BASE}/p/{code_str}"

    try:
        response = requests.get(
            url, timeout=25, headers=HEADERS, proxies=NO_PROXY
        )
        if response.status_code != 200:
            return []
        html = response.text
    except Exception as exc:
        log("IMG", f"html fetch failed for {code_str}: {exc}")
        return []

    patterns = [
        r"https?://[^\"'\s]+?/uploads/properties/[^\"'\s]+?\.(?:jpg|jpeg|png|webp)",
        r"https?://cdn\.obizim\.ir/[^\"'\s]+?\.(?:jpg|jpeg|png|webp)",
        r"\"(?:image|imageUrl|src|url)\"\s*:\s*\"([^\"]+?\.(?:jpg|jpeg|png|webp))\"",
        r"<img[^>]+(?:src|data-src)=\"([^\"]+)\"",
    ]

    images = []
    seen = set()
    for pattern in patterns:
        for match in _re.finditer(pattern, html, _re.IGNORECASE):
            image_url = match.group(1) if match.lastindex else match.group(0)
            image_url = image_url.strip().strip('"').strip("'")
            if not image_url:
                continue
            if image_url.startswith("//"):
                image_url = "https:" + image_url
            elif not image_url.startswith(("http://", "https://")):
                image_url = urljoin(SITE_BASE, image_url)
            if any(word in image_url.lower() for word in ("logo", "icon", "avatar", "favicon")):
                continue
            if image_url not in seen:
                seen.add(image_url)
                images.append({"image": image_url})

    return images[:10]



# ============================================================

#  Fetch from share API (fallback)

# ============================================================



def fetch_property_from_share(code: str) -> Optional[dict]:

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

    except Exception:

        return None

    prop = {

        "code": code_str, "title": "", "city": "", "area": "", "space": None,

        "is_rental": False, "images": [], "realtor": "",

        "link": f"/p/{code_str}", "full_link": f"{SITE_BASE}/p/{code_str}",

        "price": None, "deposit": None, "rent": None, "template_only": True,

    }

    m = _re.search(r"💥\s\*([^\n]+)", template)

    if m:

        prop["title"] = m.group(1).strip()

    m = _re.search(r"در\s+([^\n🌸]+)", template)

    if m:

        prop["area"] = m.group(1).strip()

    m = _re.search(r"متراژ:\s\*([\d۰-۹]+)", template)

    if m:

        prop["space"] = _fa_to_en_digits(m.group(1))

    if "ودیعه" in template or "اجاره" in template:

        prop["is_rental"] = True

        m = _re.search(r"ودیعه:\s\*([\d۰-۹٬,]+)", template)

        if m:

            try:

                prop["deposit"] = int(_fa_to_en_digits(m.group(1)).replace(",", ""))

            except ValueError:

                prop["deposit"] = 0

    else:

        m = _re.search(r"قیمت:\s\*([\d۰-۹٬,]+)", template)

        if m:

            try:

                prop["price"] = int(_fa_to_en_digits(m.group(1)).replace(",", ""))

            except ValueError:

                prop["price"] = 0

    try:

        images = fetch_images_by_code(code_str)

        if images:

            prop["images"] = images

            prop["template_only"] = False

            return prop

    except Exception:

        pass

    return prop





def fetch_property_by_code(code: str) -> Optional[dict]:

    data = _api_get("/properties/list", {"code": code, "limit": 100})

    if data.get("status"):

        lst = _normalize_prop_list(data)

        if lst:

            target = str(code).strip()

            for raw in lst:

                if str(raw.get("code", "")).strip() == target:

                    return parse_property(raw)

    share = fetch_property_from_share(code)

    if share:

        return share

    return None





# ============================================================

#  Parse

# ============================================================



def parse_property(raw: dict) -> dict:

    if not raw:

        return {}

    rental = raw.get("isRental", False)



    # ptype

    ptype = ""

    if raw.get("propertyType"):

        ptype = raw["propertyType"] if isinstance(raw["propertyType"], str) else ""

    elif raw.get("inputs", {}).get("propertyTypeName"):

        ptype = raw["inputs"]["propertyTypeName"]



    # inputs

    inputs = raw.get("inputs") or {}



    def _get(key, default=""):

        if key in inputs:

            v = inputs[key]

            if isinstance(v, list):

                return "، ".join(str(x) for x in v)

            return str(v) if v is not None else default

        if key in raw:

            v = raw[key]

            if isinstance(v, list):

                return "، ".join(str(x) for x in v)

            return str(v) if v is not None else default

        return default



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

        "ptype": ptype,

        "raw": raw,

        "floor": _get("floor"),

        "rooms": _get("rooms"),

        "total_floors": _get("totalFloors"),

        "units_per_floor": _get("unitsPerFloor"),

        "year": _get("year"),

        "direction": _get("direction"),

        "build_type": _get("buildType"),

        "doc_type": _get("docType"),

        "land_area": _get("landArea"),

        "plot_width": _get("plotWidth"),

        "passage": _get("passage"),

        "basement_area": _get("basementArea"),

        "height": _get("height"),

        "front_length": _get("frontLength"),

        "amenities": _get("amenities"),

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





# ============================================================

#  ✅ Enrich — از share/by-code template

# ============================================================



def _extract_from_template(template: str) -> dict:

    """استخراج جزئیات از template متنی share/by-code."""

    import re as _re



    result = {}



    def _search(pattern, default=""):

        m = _re.search(pattern, template)

        return m.group(1).strip() if m else default



    # متراژ

    space = _search(r"متراژ:\s\*([\d۰-۹]+)")

    if space:

        result["space"] = _fa_to_en_digits(space)



    # متراژ کف

    v = _search(r"متراژ کف:\s\*([\d۰-۹]+)")

    if v:

        result["floor_area"] = _fa_to_en_digits(v)



    # متراژ بالکن

    v = _search(r"متراژ بالکن:\s\*([\d۰-۹]+)")

    if v:

        result["balcony_area"] = _fa_to_en_digits(v)



    # متراژ زیرزمین

    v = _search(r"متراژ زیر ?زمین:\s\*([\d۰-۹]+)")

    if v:

        result["basement_area"] = _fa_to_en_digits(v)



    # ارتفاع مغازه

    v = _search(r"ارتفاع مغازه:\s\*([\d۰-۹]+)")

    if v:

        result["height"] = _fa_to_en_digits(v)



    # طول دهنه

    v = _search(r"طول دهنه:\s\*([\d۰-۹]+)")

    if v:

        result["front_length"] = _fa_to_en_digits(v)



    # متراژ گذر

    v = _search(r"متراژ گذر:\s\*([\d۰-۹]+)")

    if v:

        result["passage"] = _fa_to_en_digits(v)



    # سال ساخت

    v = _search(r"سال ساخت:\s\*([\d۰-۹]+)")

    if v:

        result["year"] = _fa_to_en_digits(v)



    # نوع سند

    v = _search(r"نوع سند:\s\*([^\n|🔸]+)")

    if v:

        result["doc_type"] = v.strip()



    # طبقه

    v = _search(r"طبقه:\s\*([^\n|🔸]+)")

    if v:

        result["floor"] = v.strip()



    # تعداد اتاق

    v = _search(r"تعداد اتاق:\s\*([^\n|🔸]+)")

    if v:

        result["rooms"] = v.strip()



    # کل طبقات

    v = _search(r"کل طبقات:\s\*([^\n|🔸]+)")

    if v:

        result["total_floors"] = v.strip()



    # واحد در طبقه

    v = _search(r"تعداد واحد در طبقه:\s\*([^\n|🔸]+)")

    if v:

        result["units_per_floor"] = v.strip()



    # موقعیت

    v = _search(r"موقعیت:\s\*([^\n|🔸]+)")

    if v:

        result["direction"] = v.strip()



    # نوع ساخت

    v = _search(r"نوع ساخت:\s\*([^\n|🔸]+)")

    if v:

        result["build_type"] = v.strip()



    # متراژ زمین

    v = _search(r"متراژ زمین:\s\*([\d۰-۹]+)")

    if v:

        result["land_area"] = _fa_to_en_digits(v)



    # عرض قطعه

    v = _search(r"عرض قطعه:\s\*([\d۰-۹]+)")

    if v:

        result["plot_width"] = _fa_to_en_digits(v)



    # امکانات (هر چیزی که «دارد»)

    amenities = _re.findall(r"🔸\s\*([^:\n]+):\s\*دارد", template)

    if amenities:

        result["amenities"] = "، ".join(a.strip() for a in amenities)



    return result





def enrich_property(prop: dict) -> dict:

    """افزودن جزئیات کامل به prop با share/by-code."""

    code = prop.get("code")

    if not code:

        return prop



    # اگر قبلاً enrich شده، دوباره نکن

    if prop.get("_enriched"):

        return prop



    try:

        from .share_api import fetch_share_template

        template = fetch_share_template(str(code))

    except Exception as e:

        log("ENRICH", f"share fetch failed for {code}: {e}")

        return prop



    if not template:

        log("ENRICH", f"no template for {code}")

        return prop



    # استخراج

    try:

        details = _extract_from_template(template)

        for k, v in details.items():

            if v:

                prop[k] = v

        prop["_enriched"] = True

        log("ENRICH", f"code {code}: {len(details)} fields extracted")

    except Exception as e:

        log("ENRICH", f"extract failed for {code}: {e}")



    return prop





# ============================================================

#  Fallback (اگر جایی صدا زده شد)

# ============================================================



def fetch_property_detail(property_id: str) -> dict:

    """(deprecated) — از share/by-code استفاده کن."""

    return {}

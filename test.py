# test_api.py
"""
تست API ملک تبریز — همه‌ی انواع ملک.
اجرا: python test_api.py
"""

import requests
import time
from urllib.parse import quote

BASE = "https://arus-api.melketabriz.ir/api/apu/properties/list"

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                  "AppleWebKit/537.36 (KHTML, like Gecko) "
                  "Chrome/120.0.0.0 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "fa-IR,fa;q=0.9,en;q=0.8",
    "Referer": "https://www.melketabriz.com/",
}
NO_PROXY = {"http": None, "https": None}


def test_property_type(name, property_type_name, building_type_name="مسکونی"):
    """تست یک نوع ملک."""
    params = {
        "page": 1,
        "limit": 5,
        "tradeTypeName": "فروش",
        "buildingTypeName": building_type_name,
        "propertyTypeName": property_type_name,
    }
    try:
        r = requests.get(BASE, params=params, headers=HEADERS,
                         timeout=15, proxies=NO_PROXY)
        if r.status_code != 200:
            print(f"❌ {name}: HTTP {r.status_code}")
            return False
        data = r.json()
        if not data.get("status"):
            print(f"❌ {name}: status=false")
            return False
        lst = data.get("data", {}).get("list", [])
        count = len(lst)
        if count == 0:
            print(f"⚠️  {name}: 0 آگهی (پارامتر درست است، ولی آگهی ندارد)")
            return True
        print(f"✅ {name}: {count} آگهی")
        # نمایش اولین آگهی
        first = lst[0]
        title = (first.get("title") or "")[:50]
        area = (first.get("area") or {}).get("name", "")
        space = first.get("space", "")
        print(f"   └─ {title} | {area} | {space} متر")
        return True
    except Exception as e:
        print(f"❌ {name}: {e}")
        return False


def main():
    print("\n" + "=" * 70)
    print("  تست API ملک تبریز — انواع ملک")
    print("=" * 70 + "\n")

    # انواع ملک (با پارامترهای دقیق از مرورگر)
    tests = [
        # (نام, propertyTypeName, buildingTypeName)
        ("آپارتمان", "آپارتمان", "مسکونی"),
        ("خانه ویلایی", "خانه،حیاط،ویلایی", "مسکونی"),
        ("مغازه", "مغازه", "تجاری-خدماتی"),
        ("زمین", "زمین", "مسکونی"),
        ("ویلا", "ویلا", "مسکونی"),
    ]

    results = {}
    for name, ptype, btype in tests:
        ok = test_property_type(name, ptype, btype)
        results[name] = ok
        time.sleep(0.5)

    # خلاصه
    print("\n" + "=" * 70)
    print("  خلاصه")
    print("=" * 70)
    for name, ok in results.items():
        status = "✅" if ok else "❌"
        print(f"  {status} {name}")
    print("=" * 70 + "\n")


if __name__ == "__main__":
    main()
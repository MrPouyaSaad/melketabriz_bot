"""Owner-runnable smoke test: live info/by-code + land list search.

Run: python scripts/smoke_unified_engine_live.py
Prints only aggregate fields (no personal data).
"""
import json
import sys

import requests

BASE = "https://arus-api.melketabriz.ir/api/apu"
HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                   "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"),
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "fa-IR,fa;q=0.9,en;q=0.8",
    "Referer": "https://www.melketabriz.com/",
}
CODES = ["61934", "43016", "19771", "62191"]


def probe_info(code):
    url = f"{BASE}/properties/info/by-code/{code}"
    r = requests.get(url, headers=HEADERS, timeout=(5, 15), proxies={"http": None, "https": None})
    out = {"code": code, "http": r.status_code}
    if r.status_code == 200:
        payload = r.json()
        data = payload.get("data") or {}
        images = data.get("images") or []
        out.update({
            "status_field": payload.get("status"),
            "propertyType": data.get("propertyType"),
            "buildingType": data.get("buildingType"),
            "tradeType": data.get("tradeType"),
            "isPublished": data.get("isPublished"),
            "hidePrice": data.get("hidePrice"),
            "images": len(images),
            "with_thumbnail": sum(1 for i in images if isinstance(i, dict) and i.get("thumbnail")),
            "details_count": len(data.get("details") or []),
            "inputs_keys": len(data.get("inputs") or {}),
            "options_count": len(data.get("options") or []),
            "desc_items": len(data.get("customerDescriptionList") or []) if isinstance(data.get("customerDescriptionList"), list) else (1 if data.get("customerDescriptionList") else 0),
        })
    else:
        out["body_head"] = (r.text or "")[:160]
    return out


def probe_land_list():
    results = {}
    for label, params in {
        "land_exact": {"propertyTypeName": "زمین یا ملک کلنگی", "buildingTypeName": "مسکونی", "page": 1, "limit": 3},
        "land_short": {"propertyTypeName": "زمین", "buildingTypeName": "مسکونی", "page": 1, "limit": 3},
        "land_none": {"page": 1, "limit": 3},
    }.items():
        r = requests.get(f"{BASE}/properties/list", params=params, headers=HEADERS,
                         timeout=(5, 15), proxies={"http": None, "https": None})
        entry = {"http": r.status_code}
        if r.status_code == 200:
            payload = r.json()
            data = payload.get("data") or {}
            rows = data.get("list") if isinstance(data, dict) else data
            rows = rows or []
            entry["rows"] = len(rows)
            entry["sample_types"] = sorted({str(row.get("propertyType"))[:40] for row in rows if isinstance(row, dict)})
        results[label] = entry
    return results


if __name__ == "__main__":
    for code in CODES:
        try:
            print(json.dumps(probe_info(code), ensure_ascii=False))
        except Exception as exc:
            print(json.dumps({"code": code, "error": type(exc).__name__}, ensure_ascii=False))
    try:
        print("LAND_LIST", json.dumps(probe_land_list(), ensure_ascii=False))
    except Exception as exc:
        print("LAND_LIST_ERROR", type(exc).__name__)
    sys.exit(0)

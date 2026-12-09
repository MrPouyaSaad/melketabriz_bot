"""Read-only adapter for the existing published property source."""
import json
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from pydantic import BaseModel, ConfigDict, Field

from property_mcp_impl.descriptions import fetch_descriptions

BASE = "https://arus-api.melketabriz.ir/api/apu"


class Query(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    area_ids: list[str] = Field(default_factory=list, max_length=40)
    trade: str | None = Field(default=None, max_length=60)
    ptype: str | None = Field(default=None, max_length=60)
    price_min: int | None = Field(default=None, ge=0)
    price_max: int | None = Field(default=None, ge=0)
    rooms_min: int | None = Field(default=None, ge=0)
    space_min: int | None = Field(default=None, ge=0)
    space_max: int | None = Field(default=None, ge=0)
    elevator: bool | None = None
    parking: bool | None = None
    warehouse: bool | None = None


def get_source(path, params=None):
    url = BASE + path + ("?" + urlencode(params) if params else "")
    with urlopen(Request(url, headers={"Accept": "application/json"}), timeout=12) as response:
        payload = json.load(response)
    if payload.get("status") not in (True, "success") or not isinstance(payload.get("data"), dict):
        raise ValueError("Advisor24 source unavailable")
    return payload["data"]


def area_options(page=1):
    data = get_source("/areas/list/with-search", {"page": page, "limit": 50})
    def area(row):
        return {"id": row.get("_id") or row.get("id"), "name": row.get("name")}
    return {"items": [{**area(row), "subareas": [area(child) for child in (row.get("lines") or [])
                                                 if isinstance(child, dict)]} for row in data["list"]],
            "next_page": page + 1 if page < data["totalPages"] else None,
            "unsupported": ["independent_city_options", "building_age", "monthly_rent"]}


def search(query, page=1, limit=20):
    from bot.api_client import _is_published_property, parse_property
    from core.search_link_cache import _build_filters
    import re

    filters = query.model_dump(exclude_none=True)
    if any(not re.fullmatch(r"[a-f0-9]{24}", item) for item in query.area_ids):
        raise ValueError("Use an area ID returned by Advisor24")
    if query.trade not in (None, "خرید", "فروش", "رهن و اجاره"):
        raise ValueError("Unsupported transaction type")
    if any(getattr(query, name) is False for name in ("elevator", "parking", "warehouse")):
        raise ValueError("The source only supports filtering for a feature being present")
    for low, high in ((query.price_min, query.price_max), (query.space_min, query.space_max)):
        if low is not None and high is not None and low > high:
            raise ValueError("Minimum exceeds maximum")
    params = _build_filters(filters)
    data = get_source("/properties/list", {**params, "page": page, "limit": limit})
    rows = [parse_property(row) for row in data["list"] if _is_published_property(row)]
    descriptions = fetch_descriptions([str(row.get("code") or "") for row in rows])
    fields = ("code", "title", "area", "city", "ptype", "trade_type", "space", "price",
              "price_per_meter", "deposit", "rent", "publication_status", "description",
              "description_status", "description_status_label")
    next_page = page + 1 if page < data["totalPages"] else None
    items = []
    for row in rows:
        description = descriptions.get(str(row.get("code") or ""), {
            "description": None,
            "description_status": "fetch_error",
            "description_status_label": "خطا در دریافت",
        })
        items.append({**{key: row.get(key) for key in fields if key not in description}, **description})
    return {"scope": "published_only", "items": items,
            "next_page": next_page,
            "next_request": {"query": filters, "page": next_page, "limit": limit} if next_page else None,
            "applied_filters": filters}


def share_details(code):
    import re
    from bot.api_client import _extract_from_template
    if not re.fullmatch(r"[0-9]{3,32}", code):
        raise ValueError("Invalid property code")
    data = get_source(f"/properties/share/by-code/{code}")
    template = data.get("template")
    if not isinstance(template, str) or not template:
        raise ValueError("Advisor24 Share returned no public template")
    extracted = _extract_from_template(template)
    fields = ("space", "rooms", "floor", "year", "build_type", "doc_type", "amenities",
              "price", "deposit", "rent")
    return {"code": code, "source": "Share API", "details": {key: extracted.get(key) for key in fields}}

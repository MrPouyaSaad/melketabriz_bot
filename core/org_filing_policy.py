"""Bounded, replayable filing decisions over public Gateway observations."""
from statistics import median

MAX_PAGES = 4
MAX_CANDIDATES = 16
TARGET = 10


def _priced(row):
    return all(type(row.get(key)) in (int, float) and 0 < row[key] < 10**16
               for key in ("space", "price_per_meter"))


def decide(area_id, area_name, observations):
    """Return one decision. Store its result before re-running the policy.

    observations is a JSON-compatible mapping keyed by search:N, detail:CODE,
    gallery:CODE or market. A failed observation is recorded as an empty object.
    """
    filters = {"area_ids": [area_id], "trade": "فروش", "ptype": "آپارتمان"}
    rows = {}
    scanned = 0
    coverage_complete = False
    for page in range(1, MAX_PAGES + 1):
        key = f"search:{page}"
        if key not in observations:
            return {"key": key, "tool": "search_properties",
                    "arguments": {"filters": filters, "page": page, "limit": 100},
                    "reason": "Collect local comparable asking prices and eligible candidates."}
        result = observations[key]
        items = result.get("items", [])
        scanned += len(items)
        for item in items:
            code = str(item.get("code", ""))
            if (code.isascii() and code.isdigit() and item.get("area") == area_name
                    and item.get("is_published") is True
                    and item.get("is_rental") is False
                    and item.get("ptype") == "آپارتمان" and _priced(item)):
                rows[code] = item
        if result.get("pagination", {}).get("has_more") is not True:
            coverage_complete = result.get("pagination", {}).get("has_more") is False
            break
    if len(rows) < 4 and "market" not in observations:
        return {"key": "market", "request_role": "MARKET_RESEARCH_MANAGER",
                "filters": filters, "reason": "Fewer than four priced local comparables."}

    def comparables(row, code):
        return [other["price_per_meter"] for other_code, other in rows.items()
                if other_code != code and .8 <= other["space"] / row["space"] <= 1.2]

    def score(row, peers):
        amenities = row.get("amenities")
        # Listing claims only; no credit for absent or unrecognized fields.
        quality = sum(amenities.get(key) is True for key in ("parking", "elevator", "warehouse")) if isinstance(amenities, dict) else 0
        delta = 1 - row["price_per_meter"] / median(peers) if len(peers) >= 3 else 0
        return round(max(-.25, min(.25, delta)) * 100 + quality * 6, 2)

    shortlist = sorted(rows, key=lambda code: (-score(rows[code], comparables(rows[code], code)), code))
    reviewed = []
    details_checked = 0
    for code in shortlist[:MAX_CANDIDATES]:
        key = f"detail:{code}"
        if key not in observations:
            return {"key": key, "tool": "get_property", "arguments": {"code": code},
                    "reason": "Verify candidate details before counting it."}
        detail = observations[key].get("data", {})
        details_checked += bool(detail)
        if (str(detail.get("code", "")) != code or detail.get("area") != area_name
                or detail.get("is_published") is not True or detail.get("is_rental") is not False
                or detail.get("ptype") != "آپارتمان" or not _priced(detail)
                or not detail.get("link")):
            continue
        peers = comparables(detail, code)
        if len(peers) < 3:
            if "market" not in observations:
                return {"key": "market", "request_role": "MARKET_RESEARCH_MANAGER",
                        "filters": filters, "reason": "Candidate lacks three similarly sized comparables."}
            continue
        key = f"gallery:{code}"
        if key not in observations:
            return {"key": key, "tool": "get_property_gallery", "arguments": {"code": code},
                    "reason": "Check gallery availability for a verified candidate."}
        gallery = observations[key].get("gallery", [])
        if not gallery:
            continue
        reviewed.append({"code": code, "link": detail["link"], "score": score(detail, peers),
                         "comparable_count": len(peers), "median_asking_per_meter": median(peers),
                         "asking_per_meter": detail["price_per_meter"], "gallery_count": len(gallery)})
    ranked = sorted(reviewed, key=lambda item: (-item["score"], item["code"]))[:TARGET]
    return {"decision": "review" if len(ranked) == TARGET and coverage_complete else "insufficient",
            "scanned": scanned, "eligible": len(rows), "details_checked": details_checked,
            "coverage_complete": coverage_complete, "ranked": ranked,
            "gaps": ["Asking prices, not transactions; listing claims are unverified.",
                     "Gallery availability is not a visual inspection.",
                     "Only the bounded shortlist was checked; condition and legal status are unverified."]}

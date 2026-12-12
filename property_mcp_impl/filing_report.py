"""Count and render the private filing report; no delivery or scheduling."""
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from uuid import uuid4
import re


BANDS = ((0, 10), (10, 15), (15, 20), (20, 25), (25, 30), (30, 35),
         (40, 50), (50, 60), (60, 70), (70, 90), (90, 110), (110, None))
BILLION = 10**9


def count_report(scan):
    report = {"report_id": str(uuid4()), "counted_at": datetime.now(timezone.utc).isoformat(),
              "status": "incomplete", "counts": None}
    try:
        rows = scan()
        if rows != scan():
            raise ValueError("source changed between scans")
    except Exception:
        return {**report, "reason": "source_coverage_unverified"}
    counts = []
    for low, high in BANDS:
        count = sum(low * BILLION <= price and (high is None or price < high * BILLION)
                    for price in rows.values())
        counts.append({"min_billion": low, "max_billion": high, "count": count})
    return {**report, "status": "complete", "counts": counts}


def scan_catalog():
    """Exhaust the same provider directly, bypassing ranked/bounded engine pages."""
    from bot.api_client import _is_published_property, _legacy_parse_property
    from core.search_link_cache import _build_filters
    from property_mcp_impl.published_catalog import get_source

    params = _build_filters({"trade": "فروش", "ptype": "آپارتمان"})
    limit = 50
    page = 1
    seen = {}
    source_ids = set()
    eligible = {}
    seen_pages = set()
    expected = None
    while page <= 1000:
        data = get_source("/properties/list", {**params, "page": page, "limit": limit})
        rows = data["list"]
        pages = data["totalPages"]
        totals = [data[key] for key in ("total", "totalCount", "total_count", "count") if key in data]
        if type(pages) is not int or pages < 0 or not isinstance(rows, list) or not totals:
            raise ValueError("missing source pagination metadata")
        total = totals[0]
        if (type(total) is not int or total < 0 or any(value != total for value in totals)
                or (total + limit - 1) // limit != pages and not (total == 0 and pages == 1)
                or len(rows) != max(0, min(limit, total - (page - 1) * limit))):
            raise ValueError("inconsistent source pagination")
        if expected is not None and expected != (pages, total):
            raise ValueError("source pagination changed")
        expected = (pages, total)
        codes = tuple(str(raw.get("code", "")) for raw in rows)
        if codes in seen_pages:
            raise ValueError("repeated source page")
        seen_pages.add(codes)
        for code, raw in zip(codes, rows, strict=True):
            if not re.fullmatch(r"[0-9]{3,32}", code):
                raise ValueError("missing property code")
            prop = _legacy_parse_property(raw)
            scope = (prop["city"], prop["ptype"], prop["trade_type"])
            published = _is_published_property(raw)
            if published and not all(scope):
                raise ValueError("missing property scope")
            raw_price = raw.get("totalPrice")
            price = int(str(raw_price)) if re.fullmatch(r"[0-9]{1,30}", str(raw_price)) else None
            signature = (published, scope, price)
            source_id = str(raw.get("_id") or code)
            if source_id in source_ids:
                raise ValueError("provider record repeated across offsets")
            source_ids.add(source_id)
            if code in seen and seen[code] != signature:
                raise ValueError("conflicting duplicate property")
            seen[code] = signature
            if published and scope == ("تبریز", "آپارتمان", "فروش") and price and not prop["is_rental"]:
                eligible[code] = price
        if page >= pages:
            # Without a snapshot, duplicates across provider offsets could
            # also mean a row moved and another row was skipped.
            if len(source_ids) != total:
                raise ValueError("provider offsets do not cover all unique source records")
            return eligible
        page += 1
    raise ValueError("catalog traversal bound exceeded")


def render_report(report):
    from PIL import Image, ImageDraw, ImageFont
    from arabic_reshaper import reshape
    from bidi.algorithm import get_display

    def label(band):
        low, high = band["min_billion"], band["max_billion"]
        if low == 0:
            return "زیر ۱۰"
        if high is None:
            return "۱۱۰ به بالا"
        return f"{low} تا {high}".translate(str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹"))

    if report["status"] != "complete":
        raise ValueError("incomplete report")
    counts = report["counts"]
    title = "فروش آپارتمان در تبریز | میلیارد تومان"
    lines = [title, *(f'{label(band)}: {band["count"]}' for band in counts)]
    image = Image.new("RGB", (880, 720), "#101c33")
    draw = ImageDraw.Draw(image)
    font_path = Path(__file__).resolve().parents[1] / "fonts" / "Vazirmatn-Regular.ttf"
    # Shaping and bidi are done here; Basic layout prevents Pillow/RAQM
    # from reordering the already visual-order text a second time.
    font = ImageFont.truetype(str(font_path), 26, layout_engine=ImageFont.Layout.BASIC)
    draw.text((848, 25), get_display(reshape(title), base_dir="R"), anchor="ra", font=font, fill="white")
    peak = max(band["count"] for band in counts)
    for index, band in enumerate(counts):
        y = 82 + index * 50
        count = band["count"]
        draw.text((848, y), get_display(reshape(label(band)), base_dir="R"), anchor="ra", font=font, fill="white")
        if count:
            draw.rectangle((112, y + 4, 112 + max(1, 510 * count // peak), y + 25),
                           fill="#39d98a" if count == peak else "#648dc9")
        draw.text((20, y), str(count), font=font, fill="white")
    output = BytesIO()
    image.save(output, format="PNG")
    return "\n".join(lines), output.getvalue()

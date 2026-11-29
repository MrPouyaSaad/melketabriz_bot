import re

_PERSIAN = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")

def _p(n):
    return str(n).translate(_PERSIAN)

def _parse_share(share):
    result = {}
    if not share:
        return result
    for line in share.splitlines():
        s = line.strip().lstrip("🔸").strip()
        # split by |
        for part in s.split("|"):
            part = part.strip()
            if ":" in part:
                key, val = part.split(":", 1)
                key = key.strip()
                val = val.strip()
                if key and val:
                    result[key] = val
    return result

def format_property_caption(prop, share_template=None, contact_name="مهندس احمدی", contact_phone="09143148717"):
    title = prop.get("title") or ""
    title = re.sub(r"\s+\d+\s*متری", "", title)
    trade = prop.get("trade_type") or ""
    ptype = prop.get("ptype") or ""
    area = prop.get("area") or ""
    code = prop.get("code") or ""
    full_link = prop.get("full_link") or f"https://melketabriz.com/p/{code}"

    # title
    if not title:
        title = f"{trade} {ptype}".strip()
    if not area or not code:
        raise ValueError("عنوان آگهی یافت نشد")
    if area and "در" not in title:
        first_title = f"{title} در {area}"

    # extract fields from share_template first, then prop
    parsed = _parse_share(share_template)
    def get(key_prop, key_share, share_key):
        v = prop.get(key_prop)
        if v is not None and str(v).strip():
            return str(v).strip()
        # try parsed dict
        if share_key in parsed:
            return parsed[share_key]
        # fallback fuzzy
        for k, v in parsed.items():
            if share_key in k:
                return v
        return None

    space = get("space", "space", "متراژ")
    floor = get("floor", "floor", "طبقه")
    rooms = get("rooms", "rooms", "تعداد اتاق")
    total_floors = get("total_floors", "total_floors", "کل طبقات")
    units = get("units_per_floor", "units_per_floor", "تعداد واحد در طبقه")
    year = get("year", "year", "سال ساخت")
    direction = get("direction", "direction", "موقعیت")
    build_type = get("build_type", "build_type", "نوع ساخت")
    doc_type = get("doc_type", "doc_type", "نوع سند")
    exchange = get("exchange", "exchange", "معاوضه")

    # amenities: from share_template lines containing آسانسور etc, or prop
    amenities = None
    if share_template:
        for line in share_template.splitlines():
            s = line.strip()
            if "آسانسور" in s or "پارکینگ" in s:
                if s.startswith("🔸") and "ندارد" not in s:
                    amenities = s.lstrip("🔸").strip()
                    break
    if not amenities and prop.get("amenities"):
        amenities = " | ".join(prop["amenities"])

    # build lines
    lines = []
    lines.append(f"🏡 {first_title}")
    lines.append("")
    lines.append("┈┈┈┈┈┈┈┈┈┈┈┈┈┈┈")
    lines.append("")
    lines.append("🌟 مشخصات ملک:")
    lines.append("")

    mp = []
    if space:
        if "متر" in space:
            mp.append(f"متراژ: {space.translate(_PERSIAN)}")
        else:
            mp.append(f"متراژ: {_p(space)} مترمربع")
    if floor:
        mp.append(f"طبقه: {_p(floor)}" if floor.isdigit() else f"طبقه: {floor.translate(_PERSIAN)}")
    if rooms:
        mp.append(f"تعداد اتاق: {_p(rooms)}" if rooms.isdigit() else f"تعداد اتاق: {rooms.translate(_PERSIAN)}")
    if mp:
        lines.append("🔸 " + " | ".join(mp))

    # total floors line
    tp = []
    if total_floors:
        if "طبقه" in total_floors:
            tp.append(f"کل طبقات: {total_floors.translate(_PERSIAN)}")
        else:
            tp.append(f"کل طبقات: {_p(total_floors)} طبقه")
    if units:
        if "واحد" in units:
            tp.append(f"تعداد واحد در طبقه: {units.translate(_PERSIAN)}")
        else:
            tp.append(f"تعداد واحد در طبقه: {_p(units)} واحد")
    if year:
        if "سال" in year or "ساخت" in year:
            tp.append(f"سال ساخت: {year.translate(_PERSIAN)}")
        else:
            tp.append(f"سال ساخت: {_p(year)}")
    if tp:
        lines.append("🔸 " + " | ".join(tp))

    # position line
    pp = []
    if direction:
        pp.append(f"موقعیت: {direction}")
    if build_type:
        pp.append(f"نوع ساخت: {build_type}")
    if doc_type:
        pp.append(f"نوع سند: {doc_type}")
    if pp:
        lines.append("🔸 " + " | ".join(pp))

    if exchange:
        lines.append(f"🔸 معاوضه: {exchange}")

    if amenities:
        lines.append(f"🔸 {amenities}")

    lines.append("")
    lines.append("┈┈┈┈┈┈┈┈┈┈┈┈┈┈┈")
    lines.append("")
    lines.append(f"🔖 کد آگهی: {_p(code)}")
    lines.append(f"👤 مشاور: {contact_name}")
    lines.append(f"📞 شماره: {contact_phone}")
    lines.append("")
    lines.append("🔗 مشاهده کامل در سایت:")
    lines.append(full_link)
    lines.append("")
    lines.append("🌐 برای مشاهده تصاویر و جزئیات کامل ملک در سایت ملک تبریز، لطفاً قبل از باز کردن لینک، فیلترشکن خود را خاموش کنید.")

    return "\n".join(lines)

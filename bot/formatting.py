# bot/formatting.py
"""
توابع کمک‌کننده برای نمایش.
"""

import re

from .constants import DIV, SITE_BASE, SITE_PROP_PATH
from .money import to_fa, money_words, range_text, price_per_meter
from .texts import txt, TEXTS
from . import texts as _texts_module  # ⚠️ برای خواندن پویای ADMIN_NAME/PHONE


PROPERTY_FOOTER = (
    "🌐 برای مشاهده تصاویر و جزئیات کامل ملک در سایت ملک تبریز، لطفاً قبل از باز کردن لینک، فیلترشکن خود را خاموش کنید."
)
_LEGACY_FOOTER_RE = re.compile(
    r"(?:⚠️|⚠)\s*با\s+توجه\s+به\s+نوسانات\s+بازار\s*[،,]?\s*"
    r"لطفاً\s+قیمت\s+و\s+وضعیت\s+ملک\s+را\s+پیش\s+از\s+بازدید\s+"
    r"از\s+مشاور\s+مربوطه\s+استعلام\s+فرمایید\.?",
    re.MULTILINE,
)
_CURRENT_FOOTER_RE = re.compile(
    r"🌐\s*برای\s+مشاهده\s+تصاویر\s+و\s+جزئیات\s+کامل\s+ملک\s+در\s+"
    r"سایت\s+ملک\s+تبریز،\s*لطفاً\s+قبل\s+از\s+باز\s+کردن\s+لینک،\s*"
    r"فیلترشکن\s+خود\s+را\s+خاموش\s+کنید\.?",
    re.MULTILINE,
)


def _decode_legacy_text(value: str) -> str:
    """Decode a legacy UTF-8-as-Latin-1 payload only when it is necessary."""
    try:
        decoded = value.encode("latin1").decode("utf-8")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return value
    return decoded if (_LEGACY_FOOTER_RE.search(decoded) or _CURRENT_FOOTER_RE.search(decoded)) else value


def normalize_property_message(body: str) -> str:
    """Canonicalize only a property message immediately before Bale delivery."""
    text = _decode_legacy_text(str(body or ""))
    text = _LEGACY_FOOTER_RE.sub("", text)
    text = _CURRENT_FOOTER_RE.sub("", text)
    text = re.sub(r"\n{3,}", "\n\n", text).rstrip()
    return f"{text}\n\n{PROPERTY_FOOTER}" if text else PROPERTY_FOOTER


def esc(s) -> str:
    return re.sub(r"[*_`\[\]]", "", str(s or "")).strip()


def _bot_advisor_name() -> str:
    """Return the advisor identity configured for this bot process.

    ``relatedRealtor`` belongs to the source listing and may refer to a
    different broker. It must never become the contact identity of this bot.
    """
    # The bot display name is not an advisor identity.  If the runtime did
    # not receive a per-bot owner profile, keep the field empty so we never
    # leak a bot title or another bot owner's contact information.
    return str(getattr(_texts_module, "ADMIN_NAME", "") or "").strip()


def _bot_advisor_phone() -> str:
    """Return this bot owner's configured contact phone, if available."""
    return str(getattr(_texts_module, "ADMIN_PHONE", "") or "").strip()


def _property_detail_lines(prop: dict) -> list[str]:
    """Render only real, non-empty fields parsed from the property API."""
    fields = (
        ("trade_type", "🛒 نوع معامله", ""),
        ("ptype", "🏷 نوع ملک", ""),
        ("space", "📐 متراژ", " متر"),
        ("land_area", "🌍 متراژ زمین", " متر"),
        ("rooms", "🛏 تعداد اتاق", ""),
        ("floor", "🏢 طبقه", ""),
        ("total_floors", "🏬 تعداد طبقات", ""),
        ("units_per_floor", "🚪 واحد در طبقه", ""),
        ("year", "📅 سال ساخت", ""),
        ("direction", "🧭 جهت", ""),
        ("build_type", "🏗 نوع بنا", ""),
        ("doc_type", "📄 نوع سند", ""),
        ("plot_width", "↔️ عرض زمین", ""),
        ("passage", "🛣 عرض گذر", ""),
        ("basement_area", "⬇️ متراژ زیرزمین", " متر"),
        ("height", "↕️ ارتفاع", ""),
        ("front_length", "📏 طول بر", ""),
        ("amenities", "✨ امکانات", ""),
    )
    details = []
    for key, label, suffix in fields:
        value = esc(prop.get(key))
        if value and value not in {"-", "—"}:
            details.append(f"{label}: *{to_fa(value)}*{suffix}")
    return details


def progress_text(n: int, total: int) -> str:
    n = max(0, min(n, total))
    return f"{'▰' * n}{'▱' * (total - n)}  مرحله {to_fa(n)} از {to_fa(total)}"


def format_property_local(prop: dict) -> str:
    """Format a property from fields returned by the property API."""
    title = esc(prop.get("title")) or "ملک"
    city = esc(prop.get("city"))
    area = esc(prop.get("area"))
    loc = " › ".join(part for part in (city, area) if part)

    lines = [txt("prop_title", title=title), DIV]

    # Keep the price immediately below the title.  This is deliberately built
    # from the same persisted fields/visibility rules as the old formatter.
    if prop.get("is_rental"):
        dep = money_words(prop.get("deposit"))
        rent = money_words(prop.get("rent"))
        price_lines = [txt("prop_rent_deposit", deposit_label=TEXTS["label_deposit"], amount=dep),
                       txt("prop_rent_monthly", amount=rent)]
    else:
        price_val = prop.get("price")
        price_lines = []
        if price_val:
            price_lines.append(txt("prop_total_price", amount=money_words(price_val)))
            ppm = prop.get("price_per_meter") or price_per_meter(price_val, prop.get("space"))
            if ppm:
                price_lines.append(txt("prop_meter_price", amount=money_words(ppm)))
    if price_lines:
        lines.extend(price_lines)
        lines.append("")

    if loc:
        lines.append(txt("prop_location", location=loc))

    details = _property_detail_lines(prop)
    if details:
        lines.append("🌟 *مشخصات ملک:*")
        lines.extend(details)

    lines.append(DIV)
    lines.append(txt("prop_code", code=to_fa(prop.get("code", "-"))))

    # The source listing can contain another broker's name. Always identify
    # the owner of this bot, loaded from its per-bot config.
    advisor_name = esc(_bot_advisor_name())
    if advisor_name:
        lines.append(txt("prop_realtor", realtor=advisor_name))
    advisor_phone = _bot_advisor_phone()
    if advisor_phone:
        lines.append(f"📞 شماره: {to_fa(esc(advisor_phone))}")
    if not advisor_name and not advisor_phone:
        lines.append("⚠️ اطلاعات تماس مشاور برای این بات ثبت نشده است.")

    if prop.get("full_link"):
        lines.append(txt("prop_link", url=prop["full_link"]))

    lines.append("")
    lines.append(PROPERTY_FOOTER)

    return "\n".join(lines)


def format_share_template(raw_template: str, code: str, prop: dict = None) -> str:
    """
    تبدیل متن خام API share/by-code به فرمت تمیز دلخواه.
    ⚠️ ADMIN_NAME و ADMIN_PHONE از module-level texts خوانده می‌شوند.
    """
    prop = prop or {}

    if not raw_template:
        return ""

    # Share responses can contain the legacy warning, and old disk-cache
    # entries can survive a cache-version bump.  It is presentation text, not
    # property data, so remove it before extracting fields and always append
    # the current footer below.
    raw_template = _LEGACY_FOOTER_RE.sub("", _decode_legacy_text(raw_template))
    lines = raw_template.split("\n")

    title = ""
    specs = []
    amenities = ""
    price_line_raw = ""
    site_link = prop.get("full_link") or f"{SITE_BASE}{SITE_PROP_PATH}{code}"

    # پیدا کردن تیتر؛ Share API هم نسخهٔ ساده و هم نسخهٔ Markdown را دارد.
    for line in lines:
        s = line.strip()
        if s.startswith("💥"):
            title = re.sub(r"^(💥\s*)\*?([^*\n]+?)\*?$", r"\1\2", s)
            break

    # استخراج مشخصات و هشدار
    in_specs = False
    for line in lines:
        s = line.strip()
        if not s:
            continue
        if s.startswith("🌟"):
            in_specs = True
            continue
        # خط جداکننده
        if in_specs and set(s) <= {"—", "─", "-", " ", "❉", "⊱", "•", "═", "⊰"}:
            in_specs = False
            continue
        if s.startswith("💰"):
            price_line_raw = s
            in_specs = False
            continue
        if in_specs and s.startswith("🔸"):
            # Keep every populated property row from Share API, including
            # feature rows that do not use an explicit «امکانات» label.
            specs.append(s)

    # استخراج مقادیر قیمت
    from .api_client import _fa_to_en_digits

    price_val = prop.get("price")
    deposit_val = prop.get("deposit")
    rent_val = prop.get("rent")
    space_val = prop.get("space")

    if not price_val and not deposit_val and not rent_val and price_line_raw:
        m = re.search(r"قیمت:\s*([\d۰-۹٬,]+)", price_line_raw)
        if m:
            cleaned = _fa_to_en_digits(m.group(1)).replace(",", "")
            try:
                price_val = int(cleaned)
            except ValueError:
                price_val = None

    if not space_val:
        for s in specs:
            m = re.search(r"متراژ:\s*([\d۰-۹]+)", s)
            if m:
                space_val = _fa_to_en_digits(m.group(1))
                break

    is_rental = prop.get("is_rental", False)

    # ساخت بخش قیمت
    if is_rental:
        price_parts = []
        if deposit_val:
            price_parts.append(f"💰 ودیعه: *{money_words(deposit_val)}*")
        if rent_val:
            price_parts.append(f"📆 اجاره: *{money_words(rent_val)}*")
        price_line = "\n".join(price_parts)
    elif price_val:
        price_line = f"💰 قیمت: *{money_words(price_val)}*"
        ppm = prop.get("price_per_meter") or price_per_meter(price_val, space_val)
        if ppm:
            price_line += f"\n📊 هر متر: *{money_words(ppm)}*"
    else:
        price_line = price_line_raw

    warning = PROPERTY_FOOTER

    # The only allowed contact identity is the current bot runtime profile.
    admin_name = _bot_advisor_name()
    admin_phone = _bot_advisor_phone()

    # ساخت خروجی
    out = []
    if title:
        out.append(title)
    out.append(DIV)

    # Price is intentionally emitted before the specification block.
    if price_line:
        out.append(price_line)
        out.append("")

    if specs:
        out.append("🌟 *مشخصات ملک:*")
        for s in specs:
            out.append(s)

    if amenities:
        out.append(f"🔸  امکانات: {amenities}")

    out.append("")
    out.append(DIV)
    out.append(f"🔖 کد آگهی: {to_fa(code)}")
    if admin_name:
        out.append(f"👤 مشاور: {admin_name}")
    if admin_phone:
        out.append(f"📞 شماره: {to_fa(esc(admin_phone))}")
    if not admin_name and not admin_phone:
        out.append("⚠️ اطلاعات تماس مشاور برای این بات ثبت نشده است.")
    out.append("")
    out.append(f"🔗 [مشاهده کامل در سایت]({site_link})")

    out.append("")
    if warning:
        out.append(warning)

    return "\n".join(out)


def build_search_summary(state) -> str:
    from .money import range_text
    is_rental = state.trade == "رهن و اجاره"
    price_label = TEXTS["label_deposit"] if is_rental else TEXTS["label_price"]
    from .areas import area_name
    names = [area_name(aid) for aid in state.area_ids]
    areas_txt = "، ".join(names) if names else TEXTS["label_all_areas"]
    ptype_label = {"آپارتمان": "آپارتمان", "خانه": "خانه ویلایی",
                   "any": "همه"}.get(state.ptype or "any", "همه")
    return "\n".join([
        f"🏷 نوع معامله: *{state.trade or 'همه'}*",
        f"🏠 نوع ملک: *{ptype_label}*",
        f"📐 متراژ: *{range_text(state.space_min, state.space_max, 'space')}*",
        f"💰 {price_label}: *{range_text(state.price_min, state.price_max)}*",
        f"📍 مناطق: *{areas_txt}*",
    ])


def summary_text(state) -> str:
    return txt("search_summary", summary=build_search_summary(state), DIV=DIV)


def build_sale_summary(state) -> str:
    """برای flow_sale (کد نگه‌داشته شده)."""
    from .money import price_per_meter
    land = state.sale_ptype == "زمین"
    lines = [
        TEXTS.get("sale_summary_title", "📋 *خلاصه فایل شما*\n{DIV}"),
        f"🏢 نوع ملک: *{state.sale_ptype or '؟'}*",
        f"📍 منطقه: *{esc(state.sale_region) or '؟'}*",
        f"📐 متراژ: *{to_fa(state.sale_area or '؟')}* متر",
    ]
    if not land:
        lines += [
            f"🛏 اتاق: *{state.sale_rooms or '؟'}*",
            f"🏗 طبقه: *{state.sale_floor or '؟'}*",
            f"📅 سال ساخت: *{to_fa(state.sale_year or '؟')}*",
            f"🚗 پارکینگ: *{state.sale_parking or '؟'}*",
            f"🛗 آسانسور: *{state.sale_elevator or '؟'}*",
        ]
    lines.append(f"💰 قیمت: *{state.sale_price or '؟'}*")
    ppm = price_per_meter(state.sale_price_value, state.sale_area)
    if ppm:
        lines.append(f"📊 هر متر: {money_words(ppm)}")
    lines.append(f"📞 تماس: *{to_fa(state.sale_phone or '؟')}*")
    lines.append(TEXTS.get("sale_summary_confirm", ""))
    return "\n".join(lines)

"""Isolated ReportLab renderer. Input contains no credentials or arbitrary paths."""
from __future__ import annotations

import base64
import io
import json
import logging
import math
import os
import re
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit

import arabic_reshaper
from bidi.algorithm import get_display
from PIL import Image, ImageOps
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape, portrait
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas

from .catalog_config import CatalogOptions, catalog_grid
from .catalog_media import primary_image
from .property_values import display_value, numeric_value, quantity_value

ROOT = Path(__file__).resolve().parents[1]
FONT = "CatalogAdvisorPersian"
LOGGER = logging.getLogger(__name__)
_FONT_WARNING_EMITTED = False


class CatalogLayoutError(ValueError):
    """A specific listing cannot fit the selected, otherwise valid grid."""


def catalog_number(value) -> str:
    """Group quantities in Persian; callers never pass identifiers or phones."""
    from bot.money import to_fa
    number = numeric_value(value)
    if number is None:
        raise ValueError("مقدار عددی برای قالب‌بندی معتبر نیست")
    number = float(number)
    formatted = f"{number:,.2f}".rstrip("0").rstrip(".") if not number.is_integer() else f"{int(number):,}"
    return to_fa(formatted.replace(",", "٬"))


def register_font():
    global _FONT_WARNING_EMITTED
    if FONT not in pdfmetrics.getRegisteredFontNames():
        configured = os.environ.get("ADVISOR24_CATALOG_FONT_PATH")
        font_path = Path(configured).expanduser() if configured else ROOT / "fonts" / "Vazirmatn-Regular.ttf"
        if not font_path.is_file():
            raise FileNotFoundError("فونت کاتالوگ در مسیر مجاز پیدا نشد؛ ADVISOR24_CATALOG_FONT_PATH را تنظیم کنید")
        face = TTFont(FONT, str(font_path))
        family = str(getattr(face.face, "familyName", b"")).strip("b'\"")
        if "vazir" not in family.casefold():
            raise ValueError("فونت تنظیم‌شده باید خانوادهٔ Vazir/Vazir Sharif باشد")
        if "sharif" not in family.casefold() and not _FONT_WARNING_EMITTED:
            LOGGER.warning("فونت Vazir Sharif در دسترس نیست؛ فونت محلی %s (%s) برای PDF استفاده می‌شود.", family, font_path)
            _FONT_WARNING_EMITTED = True
        pdfmetrics.registerFont(face)


def shaped(text) -> str:
    return get_display(arabic_reshaper.reshape(str(text)))


def clean(value, maximum=200):
    return display_value(value, max_length=maximum, allow_boolean=True) or ""


def lines(text: str, width: float, size: float, maximum: int):
    words, result, line = clean(text, 1500).split(), [], ""
    for word in words:
        trial = f"{line} {word}".strip()
        if pdfmetrics.stringWidth(shaped(trial), FONT, size) <= width:
            line = trial
        else:
            if line:
                result.append(line)
            # Break oversized tokens too; never paint outside a card.
            line = ""
            for character in word:
                if pdfmetrics.stringWidth(shaped(line + character), FONT, size) > width:
                    result.append(line)
                    line = ""
                line += character
    if line:
        result.append(line)
    if len(result) > maximum:
        result = result[:maximum]
        result[-1] = result[-1][:-2] + "…"
    return result


def text(canvas, value, x, y, width, *, size=9, maximum=1, color="#1F2933"):
    canvas.setFont(FONT, size)
    canvas.setFillColor(colors.HexColor(color))
    for row in lines(str(value), width, size, maximum):
        canvas.drawRightString(x + width, y, shaped(row))
        y -= size + 4
    return y


DEFAULT_PRIMARY = "#123F35"
DEEP_EMERALD = "#092E28"
WARM_PAPER = "#FAF8F4"
CHAMPAGNE = "#C3A66A"
TEXT_PRIMARY = "#23332F"
TEXT_SECONDARY = "#687773"
CARD_BORDER = "#E5E7E2"


def _header_color(primary: str) -> str:
    """Use the V5 deep emerald for the default theme, custom themes verbatim."""
    return DEEP_EMERALD if primary.upper() == DEFAULT_PRIMARY else primary


def _ellipsize(value: str, width: float, size: float) -> str:
    """Fit one user-visible line without painting beyond its measured region."""
    value = clean(value, 500)
    if pdfmetrics.stringWidth(shaped(value), FONT, size) <= width:
        return value
    suffix = "…"
    while value and pdfmetrics.stringWidth(shaped(value + suffix), FONT, size) > width:
        value = value[:-1].rstrip()
    return value + suffix if value else suffix


def _draw_searchable_line(canvas: Canvas, value: str, right: float, y: float, *,
                          size: float, color: str, align: str = "right") -> None:
    """Paint shaped Persian and keep one invisible logical text run for search."""
    if not value:
        return
    canvas.setFont(FONT, size)
    canvas.setFillColor(colors.HexColor(color))
    visible = shaped(value)
    if align == "center":
        canvas.drawCentredString(right, y, visible)
    elif align == "left":
        canvas.drawString(right, y, visible)
    else:
        canvas.drawRightString(right, y, visible)
    run_width = pdfmetrics.stringWidth(visible, FONT, size)
    hidden_x = right if align == "left" else right - run_width / 2 if align == "center" else right - run_width
    hidden = canvas.beginText(hidden_x, y)
    hidden.setTextRenderMode(3)
    hidden.setFont(FONT, size)
    logical = value
    if value.startswith(("قیمت", "هر متر")):
        logical = re.sub(r"[0-9۰-۹٠-٩][0-9۰-۹٠-٩٬,.]*",
                         lambda match: "\u200e" + match.group(0) + "\u200e", value)
    hidden.textLine(get_display(logical))
    canvas.drawText(hidden)
    # ReportLab omits the default 0 Tr command; reset the persistent PDF mode.
    canvas._code.append("BT 0 Tr ET")


def _draw_fitted_image(canvas: Canvas, content: bytes, x: float, y: float,
                       width: float, height: float, fit: str = "cover") -> None:
    with Image.open(io.BytesIO(content)) as picture:
        dimensions = (max(1, int(width * 2)), max(1, int(height * 2)))
        if fit == "cover":
            picture = ImageOps.fit(picture.convert("RGB"), dimensions)
        else:
            picture = ImageOps.pad(picture.convert("RGB"), dimensions, color=WARM_PAPER)
        canvas.drawImage(ImageReader(picture), x, y, width, height, mask="auto")


def _draw_placeholder(canvas: Canvas, x: float, y: float, width: float,
                      height: float, font_size: float) -> None:
    """Neutral vector placeholder; never substitutes another property's photo."""
    canvas.setFillColor(colors.HexColor("#F1F0EC"))
    canvas.rect(x, y, width, height, fill=1, stroke=0)
    icon = min(width, height) * .18
    cx, cy = x + width / 2, y + height * .58
    canvas.setStrokeColor(colors.HexColor("#B7C1BD"))
    canvas.setLineWidth(max(.6, icon / 20))
    path = canvas.beginPath()
    path.moveTo(cx - icon, cy)
    path.lineTo(cx, cy + icon * .75)
    path.lineTo(cx + icon, cy)
    path.moveTo(cx - icon * .72, cy)
    path.lineTo(cx - icon * .72, cy - icon)
    path.lineTo(cx + icon * .72, cy - icon)
    path.lineTo(cx + icon * .72, cy)
    canvas.drawPath(path, fill=0, stroke=1)
    _draw_searchable_line(canvas, "تصویر موجود نیست", cx, y + max(7, height * .16),
                          size=max(5.8, min(7, font_size)), color="#87918E", align="center")


def _draw_logo(canvas: Canvas, logo: bytes, x: float, y: float, size: float) -> None:
    """Square cover crop preserves portrait/logo proportions without stretching."""
    try:
        with Image.open(io.BytesIO(logo)) as picture:
            picture = ImageOps.fit(picture.convert("RGBA"), (256, 256))
            canvas.drawImage(ImageReader(picture), x, y, size, size,
                             preserveAspectRatio=True, mask="auto")
    except Exception:
        return


def _chunks(values: list[str], size: int) -> list[list[str]]:
    return [values[index:index + size] for index in range(0, len(values), size)]


def _render_legacy(payload: dict, output: str) -> int:
    register_font()
    options = CatalogOptions.model_validate(payload["settings"])
    rows = payload["properties"]
    pages = math.ceil(len(rows) / options.cards_per_page)
    page_w, page_h = landscape(A4)
    canvas = Canvas(output, pagesize=(page_w, page_h), pageCompression=1)
    canvas.setTitle(options.title)
    canvas.setAuthor("Advisor24")
    columns = 3 if options.cards_per_page == 6 else 2
    row_count = options.cards_per_page // columns
    margin, gap, header, footer = 25, 12, 72, 30
    card_w = (page_w - 2 * margin - gap * (columns - 1)) / columns
    card_h = (page_h - header - footer - gap * (row_count - 1)) / row_count
    source = payload.get("source") or {}
    logo = base64.b64decode(payload.get("logo") or "")
    deadline = time.monotonic() + float(payload.get("image_budget", 15))
    cache_root = ROOT / "runtime_data" / payload["cache_key"] / "downloaded_images"
    for page in range(pages):
        canvas.setFillColor(colors.HexColor("#F6F2E9"))
        canvas.rect(0, 0, page_w, page_h, fill=1, stroke=0)
        canvas.setFillColor(colors.HexColor(options.primary))
        canvas.rect(0, page_h - 61, page_w, 61, fill=1, stroke=0)
        text(canvas, options.title, margin, page_h - 27, page_w - 2 * margin - 55,
             size=18, color="#FFFFFF")
        branding = " | ".join(v for v in (options.business_name, options.advisor_name,
                               options.phone if options.show_contact else "", payload.get("bot_username")) if v)
        text(canvas, branding, margin, page_h - 47, page_w - 2 * margin - 55, size=9, color="#F6F2E9")
        if logo:
            canvas.drawImage(ImageReader(io.BytesIO(logo)), page_w - 66, page_h - 54,
                             40, 40, preserveAspectRatio=True, mask="auto")
        for index, prop in enumerate(rows[page * options.cards_per_page:(page + 1) * options.cards_per_page]):
            column, row = index % columns, index // columns
            x = page_w - margin - card_w - column * (card_w + gap)
            y = page_h - header - card_h - row * (card_h + gap)
            canvas.setFillColor(colors.white)
            canvas.setStrokeColor(colors.HexColor(options.accent))
            canvas.setLineWidth(0.6)
            canvas.roundRect(x, y, card_w, card_h, 8, fill=1, stroke=1)
            # Clip all painting to the card boundary.
            canvas.saveState()
            path = canvas.beginPath(); path.rect(x + 1, y + 1, card_w - 2, card_h - 2)
            canvas.clipPath(path, stroke=0)
            image_h = 97 if row_count == 2 else 180
            image = primary_image(prop.get("primary_image"), source, cache_root, deadline) if options.show_images else None
            image_y = y + card_h - image_h - 9
            if image:
                with Image.open(io.BytesIO(image)) as picture:
                    size = (int((card_w - 18) * 2), int(image_h * 2))
                    if options.image_fit == "cover":
                        picture = ImageOps.fit(picture, size)
                    else:
                        picture = ImageOps.pad(picture, size, color="#F6F2E9")
                    canvas.drawImage(ImageReader(picture), x + 9, image_y, card_w - 18, image_h)
            else:
                canvas.setFillColor(colors.HexColor("#F6F2E9"))
                canvas.rect(x + 9, image_y, card_w - 18, image_h, fill=1, stroke=0)
                text(canvas, "تصویر موجود نیست" if options.show_images else "Advisor24", x + 18,
                     image_y + image_h / 2, card_w - 36, size=11, color=options.primary)
            tx, width, cy = x + 11, card_w - 22, image_y - 15
            cy = text(canvas, prop.get("title") or "آگهی ملک", tx, cy, width, size=10, maximum=1, color=options.primary)
            cy = text(canvas, f"کد {clean(prop.get('code'))} | {clean(prop.get('area_name') or prop.get('city'))}", tx, cy, width, size=8)
            if options.show_price:
                from bot.money import money_words
                price = "ثبت نشده" if prop.get("price") is None else money_words(prop["price"])
                if prop.get("rent") is not None or prop.get("deposit") is not None:
                    price = f"رهن {money_words(prop.get('deposit'))} | اجاره {money_words(prop.get('rent'))}"
                cy = text(canvas, f"قیمت: {price}", tx, cy, width, size=9)
            specs = f"{clean(prop.get('area'))} متر | {clean(prop.get('rooms'))} اتاق | طبقه {clean(prop.get('floor'))}"
            cy = text(canvas, specs, tx, cy, width, size=8)
            age = prop.get("building_age")
            age_text = f"سن بنا: {clean(age)}" if age is not None else f"سال ساخت: {clean(prop.get('construction_year'))}"
            cy = text(canvas, f"{age_text} | پارکینگ: {clean(prop.get('parking'))} | آسانسور: {clean(prop.get('elevator'))}", tx, cy, width, size=7.5)
            available_lines = max(0, int((cy - y - 27) // 11))
            if options.show_amenities and available_lines:
                cy = text(canvas, f"امکانات: {clean(prop.get('amenities'), 120)}", tx, cy, width, size=7.5)
                available_lines -= 1
            if options.show_description and options.description_length and available_lines:
                text(canvas, clean(prop.get("description"), options.description_length), tx, cy, width,
                     size=7.5, maximum=min(3, available_lines))
            url = prop.get("advertisement_url") or ""
            parsed_url = urlsplit(url)
            if (options.show_link and parsed_url.scheme in {"https", "http"}
                    and parsed_url.hostname and not parsed_url.username and not parsed_url.password
                    and not parsed_url.query):
                text(canvas, "مشاهده جزئیات آگهی در سایت", tx, y + 12, width, size=8, color=options.primary)
                canvas.linkURL(url, (tx, y + 8, tx + width, y + 23), relative=0, thickness=0)
            canvas.restoreState()
        if options.watermark_enabled:
            canvas.saveState()
            canvas.setFillColor(colors.HexColor(options.primary))
            canvas.setFillAlpha(options.watermark_opacity)
            canvas.translate(page_w / 2, page_h / 2 if options.watermark_position == "center" else 50)
            canvas.rotate(options.watermark_rotation)
            if options.watermark_logo and logo:
                width = options.watermark_size * 3
                canvas.drawImage(ImageReader(io.BytesIO(logo)), -width / 2, -width / 2, width, width,
                                 mask="auto", preserveAspectRatio=True)
            else:
                canvas.setFont(FONT, options.watermark_size)
                canvas.drawCentredString(0, 0, shaped(options.watermark_text or options.advisor_name))
            canvas.restoreState()
        footer_text = " | ".join(v for v in (options.slogan,
                     options.phone if options.show_contact else "", payload.get("bot_link"),
                     f"صفحه {page + 1} از {pages}") if v)
        text(canvas, footer_text, margin, 14, page_w - margin * 2, size=8, color=options.primary)
        canvas.showPage()
    canvas.save()
    return pages


def render_v2(payload: dict, output: str) -> int:
    """Render the measured V5 editorial layout for portrait or landscape A4."""
    register_font()
    options = CatalogOptions.model_validate(payload["settings"])
    properties = payload["properties"]
    pages = math.ceil(len(properties) / options.cards_per_page)
    grid = catalog_grid(options.orientation, options.columns, options.rows,
                        options.content_density, options.notes_lines, options.font_size_mode,
                        options.font_size_override, options.image_proportion)
    page_w, page_h = grid.page_width, grid.page_height
    canvas = Canvas(output, pagesize=(page_w, page_h), pageCompression=1)
    canvas.setTitle(options.title)
    canvas.setAuthor("Advisor24")
    columns, margin, gap, header = options.columns, grid.margin, grid.gap, grid.header
    card_w, card_h = grid.card_width, grid.card_height
    source = payload.get("source") or {}
    logo = base64.b64decode(payload.get("logo") or "")
    deadline = time.monotonic() + float(payload.get("image_budget", 15))
    cache_root = ROOT / "runtime_data" / payload["cache_key"] / "downloaded_images"

    def available(value):
        if value is None:
            return False
        if isinstance(value, bool):
            return True
        if isinstance(value, (int, float)):
            return math.isfinite(value)
        return display_value(value) is not None

    def value_text(value, maximum=180):
        if not available(value):
            return ""
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return catalog_number(value)
        return display_value(value, max_length=maximum, allow_boolean=True) or ""

    def quantity_text(value, maximum=120):
        return quantity_value(value, max_length=maximum) or "" if available(value) else ""

    def price_text(value):
        if not available(value):
            return ""
        numeric = numeric_value(value)
        if numeric is not None:
            return f"{catalog_number(numeric)} تومان" if numeric > 0 else ""
        return display_value(value, max_length=60) or ""

    def property_values(prop):
        code = display_value(prop.get("code"), max_length=32) or ""
        location = value_text(prop.get("area_name")) or value_text(prop.get("city"))
        sale = price_text(prop.get("price"))
        deposit, rent = price_text(prop.get("deposit")), price_text(prop.get("rent"))
        price = " | ".join(part for part in (
            f"رهن {deposit}" if deposit else "", f"اجاره {rent}" if rent else "") if part) or sale
        per_meter = price_text(prop.get("price_per_square_meter"))
        specs = []
        if available(prop.get("area")):
            specs.append(f"{quantity_text(prop['area'])} متر")
        if available(prop.get("rooms")):
            specs.append(f"{quantity_text(prop['rooms'])} خواب")
        if available(prop.get("floor")):
            specs.append(f"طبقه {quantity_text(prop['floor'])}")
        age, year = prop.get("building_age"), prop.get("construction_year")
        age_number = numeric_value(age)
        if available(age) and age_number is not None and 1200 <= age_number <= 1600:
            specs.append(f"سال ساخت {quantity_text(age)}")
        elif available(age):
            age_value = quantity_text(age)
            specs.append(age_value if "سال" in age_value else f"{age_value} ساله")
        elif available(year):
            specs.append(f"سال ساخت {quantity_text(year)}")
        for key, label in (("parking", "پارکینگ"), ("elevator", "آسانسور")):
            value = prop.get(key)
            if isinstance(value, bool):
                specs.append(f"{label} {'دارد' if value else 'ندارد'}")
            elif available(value):
                specs.append(f"{label} {value_text(value)}")
        if available(prop.get("doc_type")):
            specs.append(f"سند {value_text(prop['doc_type'])}")
        if options.content_density == "full":
            for key, label in (("total_floors", "کل طبقات"), ("units_per_floor", "واحد در طبقه"),
                               ("direction", "جهت"), ("build_type", "نوع ساخت")):
                if available(prop.get(key)):
                    value = quantity_text(prop[key]) if key in {"total_floors", "units_per_floor"} else value_text(prop[key])
                    specs.append(f"{label} {value}")
        return {
            "code": code,
            "title": value_text(prop.get("title"), 180) or "آگهی ملک",
            "location": location,
            "price": price,
            "per_meter": per_meter,
            "specs": specs,
            "amenities": value_text(prop.get("amenities"), 280) if options.show_amenities else "",
            "description": (value_text(prop.get("description"), options.description_length)
                            if options.show_description and options.description_length else ""),
        }

    def measured_layout(prop, width, body_height):
        values = property_values(prop)
        selected = None
        steps = int(round((grid.font_size - grid.min_font_size) / .25))
        for step in range(steps + 1):
            size = max(grid.min_font_size, grid.font_size - step * .25)
            title_size, meta_size = size + .2, max(6.2, size - .7)
            price_size, minor_size = size + .5, max(5.9, size - 1)
            spec_size = max(5.9, size - .65)
            title_lines = lines(values["title"], width, title_size, 2)
            title_height = len(title_lines) * (title_size + 1.7)
            meta_height = meta_size + 3 if values["location"] or values["code"] else 0
            price_rows = int(bool(options.show_price and values["price"])) + int(
                bool(options.show_price and options.content_density != "summary" and values["per_meter"]))
            price_height = (price_size + 7 + max(0, price_rows - 1) * (minor_size + 1)) if price_rows else 0
            # Two-column specs remain independently aligned and legible in dense
            # portrait cards, unlike 3 compressed columns with long Persian labels.
            spec_rows = _chunks(values["specs"], 2)
            specs_height = len(spec_rows) * (spec_size + 4)
            gaps = 4 + int(bool(meta_height)) * 2 + int(bool(price_height)) * 3 + int(bool(specs_height)) * 2
            required = title_height + meta_height + price_height + specs_height + gaps
            if required <= body_height + .01:
                remaining = body_height - required
                amenities_lines, description_lines = [], []
                optional_size = max(5.9, size - .8)
                if options.content_density == "full" and values["amenities"] and remaining >= optional_size + 2:
                    amenities_lines = lines(f"امکانات: {values['amenities']}", width, optional_size, 1)
                    remaining -= len(amenities_lines) * (optional_size + 2)
                if options.content_density == "full" and values["description"] and remaining >= optional_size + 2:
                    maximum = min(2 if options.content_density == "full" else 1,
                                  max(0, int(remaining // (optional_size + 2))))
                    description_lines = lines(values["description"], width, optional_size, maximum)
                selected = dict(values=values, size=size, title_size=title_size,
                                meta_size=meta_size, price_size=price_size,
                                minor_size=minor_size, spec_size=spec_size,
                                optional_size=optional_size, title_lines=title_lines,
                                price_rows=price_rows, spec_rows=spec_rows,
                                amenities_lines=amenities_lines,
                                description_lines=description_lines)
                break
        if selected is None:
            raise CatalogLayoutError(
                f"چیدمان آگهی {values['code'] or 'بدون کد'} با تصویر، عنوان، قیمت و مشخصات ضروری "
                f"در حداقل قلم {grid.min_font_size:g} پوینت جا نمی‌شود؛ نسبت تصویر، خطوط یادداشت، "
                "تعداد سطر یا ستون را کاهش دهید."
            )
        return selected

    advisor = value_text(options.advisor_name) or value_text(options.business_name) or "مشاور املاک"
    for page in range(pages):
        canvas.setFillColor(colors.HexColor(WARM_PAPER))
        canvas.rect(0, 0, page_w, page_h, fill=1, stroke=0)
        masthead_height = header - 7
        canvas.setFillColor(colors.HexColor(_header_color(options.primary)))
        canvas.rect(0, page_h - masthead_height, page_w, masthead_height, fill=1, stroke=0)
        canvas.setFillColor(colors.HexColor(options.accent))
        canvas.rect(0, page_h - masthead_height - 1.5, page_w, 1.5, fill=1, stroke=0)

        dense = options.cards_per_page >= 9
        logo_size = 38 if dense else 46
        logo_x = page_w - margin - logo_size
        if logo:
            _draw_logo(canvas, logo, logo_x, page_h - masthead_height + (masthead_height - logo_size) / 2, logo_size)
        right = logo_x - 8 if logo else page_w - margin
        right_width = max(120, page_w * .45 - (logo_size if logo else 0))
        _draw_searchable_line(canvas, _ellipsize(advisor, right_width, 11 if dense else 15), right,
                              page_h - 18, size=11 if dense else 15, color="#FFFFFF")
        business = value_text(options.business_name)
        if business and business != advisor:
            _draw_searchable_line(canvas, _ellipsize(business, right_width, 6.8 if dense else 8), right,
                                  page_h - (32 if dense else 37), size=6.8 if dense else 8,
                                  color="#DDE7E2")
        _draw_searchable_line(canvas, _ellipsize(options.title, right_width, 6.5 if dense else 8), right,
                              page_h - (45 if dense else 54), size=6.5 if dense else 8,
                              color="#F1DFC0")

        contact_items = [item for item in (
            options.phone if options.show_contact and available(options.phone) else "",
            payload.get("bot_username") or "") if item]
        contact_right = page_w * .42
        for contact_index, item in enumerate(contact_items[:2]):
            _draw_searchable_line(canvas, _ellipsize(item, page_w * .28, 7 if dense else 8.2),
                                  contact_right, page_h - 23 - contact_index * (10 if dense else 12),
                                  size=7 if dense else 8.2, color="#FFFFFF")
        # A restrained architectural line motif separates brand and contact.
        canvas.setStrokeColor(colors.HexColor(options.accent)); canvas.setLineWidth(.7)
        motif_x = page_w * .48
        canvas.line(motif_x, page_h - 12, motif_x - 15, page_h - masthead_height + 10)
        canvas.line(motif_x + 6, page_h - 12, motif_x - 9, page_h - masthead_height + 10)

        page_rows = properties[page * options.cards_per_page:(page + 1) * options.cards_per_page]
        boxes = []
        for index, prop in enumerate(page_rows):
            column, row = index % columns, index // columns
            x = page_w - margin - card_w - column * (card_w + gap)
            y = page_h - header - card_h - row * (card_h + gap)
            boxes.append((prop, x, y))
            canvas.setFillColor(colors.white)
            canvas.setStrokeColor(colors.HexColor(CARD_BORDER))
            canvas.setLineWidth(.65)
            canvas.roundRect(x, y, card_w, card_h, 5, fill=1, stroke=1)

        # Watermark is above card paper but below every photo and text block.
        if options.watermark_enabled:
            canvas.saveState()
            canvas.setFillColor(colors.HexColor(options.primary))
            canvas.setFillAlpha(options.watermark_opacity)
            watermark_y = ((page_h - header) + grid.footer) / 2 if options.watermark_position == "center" else grid.footer + 9
            canvas.translate(page_w / 2, watermark_y)
            canvas.rotate(options.watermark_rotation)
            if options.watermark_logo and logo:
                stamp_w = min(min(page_w, page_h) * .28, options.watermark_size * 3)
                _draw_logo(canvas, logo, -stamp_w / 2, -stamp_w / 2, stamp_w)
            else:
                watermark_size = options.watermark_size if options.watermark_position == "center" else min(options.watermark_size, 11)
                canvas.setFont(FONT, watermark_size)
                canvas.drawCentredString(0, 0, shaped(options.watermark_text or advisor))
            canvas.restoreState()

        for prop, x, y in boxes:
            pad = 7 if dense else 10
            tx, width = x + pad, card_w - pad * 2
            image_h = grid.image_height if options.show_images else 0
            image_y = y + card_h - pad - image_h
            note_top = y + pad + grid.note_height
            body_top = image_y - 5
            body_height = body_top - note_top - 4
            layout = measured_layout(prop, width, body_height)
            values = layout["values"]

            canvas.saveState()
            clip = canvas.beginPath(); clip.rect(x + 1, y + 1, card_w - 2, card_h - 2)
            canvas.clipPath(clip, stroke=0)
            image = primary_image(prop.get("primary_image"), source, cache_root, deadline) if options.show_images else None
            if image:
                _draw_fitted_image(canvas, image, tx, image_y, width, image_h, options.image_fit)
            elif options.show_images:
                _draw_placeholder(canvas, tx, image_y, width, image_h, layout["size"])

            cursor = body_top
            title_leading = layout["title_size"] + 1.7
            for row in layout["title_lines"]:
                _draw_searchable_line(canvas, row, tx + width, cursor,
                                      size=layout["title_size"], color=options.primary)
                cursor -= title_leading
            cursor -= 1

            if values["location"] or values["code"]:
                meta_size = layout["meta_size"]
                meta_width = width * .62
                if values["location"]:
                    _draw_searchable_line(canvas, _ellipsize(values["location"], meta_width, meta_size),
                                          tx + width, cursor, size=meta_size, color=TEXT_SECONDARY)
                if values["code"]:
                    code_text = f"کد {values['code']}"
                    _draw_searchable_line(canvas, _ellipsize(code_text, width * .34, meta_size),
                                          tx, cursor, size=meta_size, color=TEXT_SECONDARY, align="left")
                cursor -= meta_size + 4

            if layout["price_rows"]:
                band_height = layout["price_size"] + 7
                if layout["price_rows"] > 1:
                    band_height += layout["minor_size"] + 1
                band_y = cursor - band_height + 2
                canvas.setFillColor(colors.HexColor("#F5F1E8"))
                canvas.roundRect(tx, band_y, width, band_height, 3, fill=1, stroke=0)
                canvas.setFillColor(colors.HexColor(options.accent))
                canvas.rect(tx + width - 2.2, band_y, 2.2, band_height, fill=1, stroke=0)
                price_y = band_y + band_height - layout["price_size"] - 3
                _draw_searchable_line(canvas, _ellipsize(f"قیمت {values['price']}", width - 10, layout["price_size"]),
                                      tx + width - 6, price_y, size=layout["price_size"], color=options.primary)
                if layout["price_rows"] > 1:
                    _draw_searchable_line(canvas, _ellipsize(f"هر متر {values['per_meter']}", width - 10, layout["minor_size"]),
                                          tx + width - 6, band_y + 3, size=layout["minor_size"], color=TEXT_SECONDARY)
                cursor = band_y - 3

            for spec_row in layout["spec_rows"]:
                slot_width = width / len(spec_row) if spec_row else width
                row_y = cursor - layout["spec_size"]
                for spec_index, spec in enumerate(spec_row):
                    center = tx + width - slot_width * (spec_index + .5)
                    fitted = _ellipsize(spec, slot_width - 5, layout["spec_size"])
                    _draw_searchable_line(canvas, fitted, center, row_y,
                                          size=layout["spec_size"], color=TEXT_PRIMARY, align="center")
                    if spec_index and spec_index < len(spec_row):
                        divider_x = tx + width - slot_width * spec_index
                        canvas.setStrokeColor(colors.HexColor("#E8EAE5")); canvas.setLineWidth(.35)
                        canvas.line(divider_x, row_y - 1, divider_x, row_y + layout["spec_size"])
                cursor -= layout["spec_size"] + 4
            cursor -= 1

            for optional_row in layout["amenities_lines"]:
                _draw_searchable_line(canvas, optional_row, tx + width, cursor,
                                      size=layout["optional_size"], color=TEXT_PRIMARY)
                cursor -= layout["optional_size"] + 2
            for description_row in layout["description_lines"]:
                _draw_searchable_line(canvas, description_row, tx + width, cursor,
                                      size=layout["optional_size"], color=TEXT_SECONDARY)
                cursor -= layout["optional_size"] + 2

            note_step = (grid.note_height - 13) / options.notes_lines
            note_label_y = y + pad + options.notes_lines * note_step + 2
            _draw_searchable_line(canvas, "یادداشت", tx + width, note_label_y,
                                  size=max(5.9, min(6.8, layout["size"] - .6)), color=TEXT_SECONDARY)
            canvas.setStrokeColor(colors.HexColor("#D8D4CA")); canvas.setLineWidth(.4)
            for note_index in range(options.notes_lines):
                line_y = y + pad + note_index * note_step
                canvas.line(tx, line_y, tx + width, line_y)
            canvas.restoreState()

        footer_y = max(7, grid.footer / 2 - 3)
        canvas.setStrokeColor(colors.HexColor("#D6DAD5")); canvas.setLineWidth(.45)
        canvas.line(margin, grid.footer - 3, page_w - margin, grid.footer - 3)
        brand = payload.get("bot_username") or value_text(options.business_name) or advisor
        _draw_searchable_line(canvas, _ellipsize(brand, page_w * .3, 6.3), page_w - margin,
                              footer_y, size=6.3, color=TEXT_SECONDARY)
        page_label = f"صفحه {catalog_number(page + 1)} از {catalog_number(pages)}"
        _draw_searchable_line(canvas, page_label, margin, footer_y,
                              size=6.3, color=TEXT_SECONDARY, align="left")
        if options.slogan:
            _draw_searchable_line(canvas, _ellipsize(options.slogan, page_w * .34, 5.8), page_w / 2,
                                  footer_y, size=5.8, color=TEXT_SECONDARY, align="center")
        canvas.showPage()
    canvas.save()
    return pages


# The compatibility entry point is shared by web previews and customer PDFs.
render = render_v2


if __name__ == "__main__":
    # Parent enforces wall time; Linux additionally caps address space/CPU.
    if sys.platform != "win32":
        import resource
        resource.setrlimit(resource.RLIMIT_AS, (768 * 1024**2, 768 * 1024**2))
        resource.setrlimit(resource.RLIMIT_CPU, (90, 90))
    payload = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    try:
        render(payload, sys.argv[2])
    except CatalogLayoutError:
        # The parent exposes a stable Persian message without logging source data.
        (Path(sys.argv[1]).parent / "layout_error").write_text("1", encoding="ascii")
        raise SystemExit(2)

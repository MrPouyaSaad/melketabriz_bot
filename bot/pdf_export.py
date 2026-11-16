# bot/pdf_export.py
"""
ساخت PDF A4 Landscape از لیست آگهی‌ها.
جدول راست‌چین (RTL) با فارسی صحیح.
"""

import os
import time
from pathlib import Path

from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.units import mm
from reportlab.lib import colors
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.platypus import (
    SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer,
)
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.lib.enums import TA_RIGHT, TA_CENTER

import arabic_reshaper
from bidi.algorithm import get_display


# ============================================================
#  فونت فارسی
# ============================================================

_FONT_NAME = "Vazirmatn"
_FONT_REGISTERED = False


def _register_font():
    global _FONT_REGISTERED
    if _FONT_REGISTERED:
        return
    possible_paths = [
        Path(__file__).parent.parent / "fonts" / "Vazirmatn-Regular.ttf",
        Path("C:/Windows/Fonts/Vazirmatn-Regular.ttf"),
        Path("C:/Windows/Fonts/Tahoma.ttf"),
        Path("/usr/share/fonts/truetype/vazirmatn/Vazirmatn-Regular.ttf"),
    ]
    for p in possible_paths:
        if p.exists():
            try:
                pdfmetrics.registerFont(TTFont(_FONT_NAME, str(p)))
                _FONT_REGISTERED = True
                return
            except Exception as e:
                print(f"[PDF] font register failed: {p} -> {e}")
    print("[PDF] ⚠️ no Persian font found — PDF may show squares")


def _fa(text) -> str:
    if text is None:
        return ""
    s = str(text)
    if not s:
        return ""
    try:
        return get_display(arabic_reshaper.reshape(s))
    except Exception:
        return s


def _format_price(val) -> str:
    """فرمت قیمت: 12000000000 → «۱۲ میلیارد»"""
    if val is None or val == "" or val == 0:
        return "—"
    try:
        n = int(val)
    except (ValueError, TypeError):
        return str(val)
    if n >= 1_000_000_000:
        b = n / 1_000_000_000
        if b == int(b):
            return f"{_fa(int(b))} میلیارد"
        return f"{_fa(round(b, 1))} میلیارد"
    if n >= 1_000_000:
        m = n / 1_000_000
        if m == int(m):
            return f"{_fa(int(m))} میلیون"
        return f"{_fa(round(m, 1))} میلیون"
    return _fa(n)


# ============================================================
#  ستون‌ها — ترتیب RTL (اول = راست، آخر = چپ)
# ============================================================

APARTMENT_COLUMNS = [
    ("کد آگهی", "code", 38),
    ("منطقه", "area", 55),
    ("متراژ", "space", 32),
    ("قیمت کل", "price", 60),
    ("طبقه", "floor", 28),
    ("تعداد اتاق", "rooms", 32),
    ("کل طبقات", "total_floors", 35),
    ("واحد در طبقه", "units_per_floor", 38),
    ("سال ساخت", "year", 35),
    ("موقعیت", "direction", 40),
    ("نوع ساخت", "build_type", 42),
    ("نوع سند", "doc_type", 42),
    ("امکانات", "amenities", 110),
]

HOUSE_COLUMNS = [
    ("کد آگهی", "code", 38),
    ("منطقه", "area", 55),
    ("متراژ", "space", 32),
    ("متراژ زمین", "land_area", 38),
    ("قیمت کل", "price", 60),
    ("کل طبقات", "total_floors", 35),
    ("تعداد اتاق", "rooms", 32),
    ("سال ساخت", "year", 35),
    ("عرض قطعه", "plot_width", 38),
    ("متراژ گذر", "passage", 38),
    ("موقعیت", "direction", 40),
    ("نوع سازه", "build_type", 42),
    ("نوع سند", "doc_type", 42),
    ("امکانات", "amenities", 100),
]

SHOP_COLUMNS = [
    ("کد آگهی", "code", 42),
    ("منطقه", "area", 60),
    ("متراژ زیرزمین", "basement_area", 50),
    ("ارتفاع مغازه", "height", 42),
    ("طول دهنه", "front_length", 42),
    ("متراژ گذر", "passage", 42),
    ("سال ساخت", "year", 42),
    ("نوع سند", "doc_type", 50),
    ("امکانات", "amenities", 130),
]


def _extract_value(prop: dict, key: str) -> str:
    val = prop.get(key)
    if val is None or val == "" or val == "None":
        return "—"
    if isinstance(val, list):
        return "، ".join(str(x) for x in val)
    return str(val)


# ============================================================
#  ساخت PDF
# ============================================================

def create_properties_pdf(properties: list, output_dir: str = None) -> str:
    _register_font()

    if output_dir is None:
        output_dir = str(Path(__file__).parent.parent / "pdf_exports")
    Path(output_dir).mkdir(parents=True, exist_ok=True)

    filename = f"properties_{int(time.time())}.pdf"
    filepath = os.path.join(output_dir, filename)

    page = landscape(A4)
    doc = SimpleDocTemplate(
        filepath, pagesize=page,
        rightMargin=8*mm, leftMargin=8*mm,
        topMargin=8*mm, bottomMargin=8*mm,
    )

    styles = getSampleStyleSheet()
    title_style = ParagraphStyle(
        "Title", parent=styles["Title"],
        fontName=_FONT_NAME, fontSize=16, alignment=TA_CENTER,
        spaceAfter=8,
    )
    sub_style = ParagraphStyle(
        "Sub", parent=styles["Normal"],
        fontName=_FONT_NAME, fontSize=9, alignment=TA_CENTER,
        textColor=colors.HexColor("#718096"),
    )
    section_style = ParagraphStyle(
        "Section", parent=styles["Heading2"],
        fontName=_FONT_NAME, fontSize=13, alignment=TA_RIGHT,
        spaceBefore=6, spaceAfter=4,
        textColor=colors.HexColor("#172b4d"),
    )

    cell_style = ParagraphStyle(
        "Cell", parent=styles["Normal"],
        fontName=_FONT_NAME, fontSize=6.5, alignment=TA_CENTER,
        leading=9,
    )
    cell_right = ParagraphStyle(
        "CellRight", parent=styles["Normal"],
        fontName=_FONT_NAME, fontSize=6.5, alignment=TA_RIGHT,
        leading=9,
    )

    story = []
    story.append(Paragraph(_fa("لیست آگهی‌های جستجو"), title_style))
    story.append(Paragraph(
        _fa(f"تاریخ: {time.strftime('%Y-%m-%d %H:%M')} | تعداد: {len(properties)} آگهی"),
        sub_style,
    ))
    story.append(Spacer(1, 5*mm))

    # گروه‌بندی
    apartments = [p for p in properties if (p.get("ptype") or "").lower() in ("آپارتمان", "apartment")]
    houses = [p for p in properties if (p.get("ptype") or "").lower() in ("خانه", "house", "ویلایی")]
    shops = [p for p in properties if (p.get("ptype") or "").lower() in ("مغازه", "shop", "store")]

    if not apartments and not houses and not shops:
        apartments = properties

    if apartments:
        story.append(Paragraph(_fa("آپارتمان"), section_style))
        story.append(_build_table(apartments, APARTMENT_COLUMNS, cell_style, cell_right))
        story.append(Spacer(1, 5*mm))

    if houses:
        story.append(Paragraph(_fa("خانه ویلایی"), section_style))
        story.append(_build_table(houses, HOUSE_COLUMNS, cell_style, cell_right))
        story.append(Spacer(1, 5*mm))

    if shops:
        story.append(Paragraph(_fa("مغازه"), section_style))
        story.append(_build_table(shops, SHOP_COLUMNS, cell_style, cell_right))
        story.append(Spacer(1, 5*mm))

    doc.build(story)
    return filepath


def _build_table(rows: list, columns: list, cell_style, cell_right) -> Table:
    """
    ساخت جدول — ترتیب RTL:
    ستون اول (کد) در راست، ستون آخر (امکانات) در چپ.
    """
    # هدر — به ترتیب RTL (اول = راست)
    header = [Paragraph(_fa(label), cell_style) for label, _, _ in columns]

    # داده
    data = [header]
    for prop in rows:
        row = []
        for label, key, _ in columns:
            if key in ("price", "deposit", "rent"):
                val = _format_price(prop.get(key))
            else:
                val = _extract_value(prop, key)
            row.append(Paragraph(_fa(val), cell_right))
        data.append(row)

    # عرض ستون‌ها — به ترتیب RTL (اول = راست)
    col_widths = [w * mm for _, _, w in columns]

    table = Table(data, colWidths=col_widths, repeatRows=1)
    table.setStyle(TableStyle([
        # هدر
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#172b4d")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), _FONT_NAME),
        ("FONTSIZE", (0, 0), (-1, 0), 8),
        ("ALIGN", (0, 0), (-1, 0), "CENTER"),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        # بدنه
        ("FONTNAME", (0, 1), (-1, -1), _FONT_NAME),
        ("FONTSIZE", (0, 1), (-1, -1), 7),
        ("ALIGN", (0, 1), (-1, -1), "CENTER"),
        ("VALIGN", (0, 1), (-1, -1), "MIDDLE"),
        # خطوط
        ("GRID", (0, 0), (-1, -1), 0.3, colors.HexColor("#c5d0de")),
        # ردیف‌های یک‌درمیان
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f7f9fc")]),
        # پدینگ
        ("LEFTPADDING", (0, 0), (-1, -1), 2),
        ("RIGHTPADDING", (0, 0), (-1, -1), 2),
        ("TOPPADDING", (0, 0), (-1, -1), 2),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
    ]))
    return table
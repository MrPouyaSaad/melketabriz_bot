# bot/word_export.py
"""
ساخت فایل Word (DOCX) از لیست آگهی‌ها.
"""

import os
import time
from pathlib import Path

from docx import Document
from docx.shared import Pt, Cm, RGBColor
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.enum.table import WD_ALIGN_VERTICAL
from docx.oxml.ns import qn
from docx.oxml import OxmlElement


# ============================================================
#  تنظیمات فونت فارسی
# ============================================================

FONT_NAME = "Vazirmatn"  # یا "Tahoma" یا "B Nazanin"


def _set_cell_font(cell, text: str, size: int = 8, bold: bool = False,
                    color: tuple = None, align: str = "center"):
    """نوشتن متن در سلول با فونت فارسی."""
    cell.text = ""
    p = cell.paragraphs[0]
    p.alignment = {
        "center": WD_ALIGN_PARAGRAPH.CENTER,
        "right": WD_ALIGN_PARAGRAPH.RIGHT,
        "left": WD_ALIGN_PARAGRAPH.LEFT,
    }.get(align, WD_ALIGN_PARAGRAPH.CENTER)

    run = p.add_run(text or "—")
    run.font.name = FONT_NAME
    run.font.size = Pt(size)
    run.font.bold = bold
    if color:
        run.font.color.rgb = RGBColor(*color)

    # فونت فارسی (complex script)
    r = run._element
    rPr = r.get_or_add_rPr()
    rFonts = rPr.find(qn("w:rFonts"))
    if rFonts is None:
        rFonts = OxmlElement("w:rFonts")
        rPr.append(rFonts)
    rFonts.set(qn("w:cs"), FONT_NAME)
    rFonts.set(qn("w:eastAsia"), FONT_NAME)


def _set_cell_bg(cell, color_hex: str):
    """رنگ پس‌زمینه سلول."""
    tcPr = cell._tc.get_or_add_tcPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:fill"), color_hex)
    tcPr.append(shd)


def _set_table_rtl(table):
    """راست‌چین کردن جدول."""
    tbl = table._tbl
    tblPr = tbl.tblPr
    bidiVisual = OxmlElement("w:bidiVisual")
    tblPr.append(bidiVisual)


# ============================================================
#  فرمت قیمت
# ============================================================

def _format_price(val) -> str:
    if val is None or val == "" or val == 0:
        return "—"
    try:
        n = int(val)
    except (ValueError, TypeError):
        return str(val)
    if n >= 1_000_000_000:
        b = n / 1_000_000_000
        if b == int(b):
            return f"{int(b)} میلیارد"
        return f"{round(b, 1)} میلیارد"
    if n >= 1_000_000:
        m = n / 1_000_000
        if m == int(m):
            return f"{int(m)} میلیون"
        return f"{round(m, 1)} میلیون"
    return str(n)


def _val(prop, key):
    v = prop.get(key)
    if v is None or v == "" or v == "None":
        return "—"
    if isinstance(v, list):
        return "، ".join(str(x) for x in v)
    return str(v)


# ============================================================
#  ستون‌ها
# ============================================================

APARTMENT_COLUMNS = [
    ("کد آگهی", "code", 2.5),
    ("منطقه", "area", 2.5),
    ("متراژ", "space", 1.5),
    ("قیمت کل", "price", 2.5),
    ("طبقه", "floor", 1.2),
    ("اتاق", "rooms", 1.2),
    ("کل طبقات", "total_floors", 1.5),
    ("واحد در طبقه", "units_per_floor", 1.5),
    ("سال ساخت", "year", 1.5),
    ("موقعیت", "direction", 1.8),
    ("نوع ساخت", "build_type", 2.0),
    ("نوع سند", "doc_type", 2.0),
    ("امکانات", "amenities", 4.0),
]

HOUSE_COLUMNS = [
    ("کد آگهی", "code", 2.5),
    ("منطقه", "area", 2.5),
    ("متراژ", "space", 1.5),
    ("متراژ زمین", "land_area", 1.8),
    ("قیمت کل", "price", 2.5),
    ("کل طبقات", "total_floors", 1.5),
    ("اتاق", "rooms", 1.2),
    ("سال ساخت", "year", 1.5),
    ("عرض قطعه", "plot_width", 1.8),
    ("متراژ گذر", "passage", 1.5),
    ("موقعیت", "direction", 1.8),
    ("نوع سازه", "build_type", 2.0),
    ("نوع سند", "doc_type", 2.0),
    ("امکانات", "amenities", 3.5),
]

SHOP_COLUMNS = [
    ("کد آگهی", "code", 3.0),
    ("منطقه", "area", 3.0),
    ("متراژ زیرزمین", "basement_area", 2.5),
    ("ارتفاع", "height", 2.0),
    ("طول دهنه", "front_length", 2.0),
    ("متراژ گذر", "passage", 2.0),
    ("سال ساخت", "year", 2.0),
    ("نوع سند", "doc_type", 2.5),
    ("امکانات", "amenities", 5.0),
]


# ============================================================
#  ساخت DOCX
# ============================================================

def create_properties_docx(properties: list, output_dir: str = None) -> str:
    """ساخت فایل Word از لیست آگهی‌ها."""
    if output_dir is None:
        output_dir = str(Path(__file__).parent.parent / "docx_exports")
    Path(output_dir).mkdir(parents=True, exist_ok=True)

    doc = Document()

    # تنظیمات صفحه — A4 Landscape
    section = doc.sections[0]
    section.page_width = Cm(29.7)
    section.page_height = Cm(21.0)
    section.left_margin = Cm(0.8)
    section.right_margin = Cm(0.8)
    section.top_margin = Cm(0.8)
    section.bottom_margin = Cm(0.8)

    # راست‌چین کردن کل سند
    bidi = OxmlElement("w:bidi")
    doc.styles["Normal"]._element.get_or_add_pPr().append(bidi)

    # عنوان
    title = doc.add_paragraph()
    title.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = title.add_run("لیست آگهی‌های جستجو")
    run.font.name = FONT_NAME
    run.font.size = Pt(16)
    run.font.bold = True
    run.font.color.rgb = RGBColor(0x17, 0x2B, 0x4D)

    # زیرنویس
    sub = doc.add_paragraph()
    sub.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = sub.add_run(
        f"تاریخ: {time.strftime('%Y-%m-%d %H:%M')} | تعداد: {len(properties)} آگهی"
    )
    run.font.name = FONT_NAME
    run.font.size = Pt(10)
    run.font.color.rgb = RGBColor(0x71, 0x80, 0x96)

    doc.add_paragraph()

    # گروه‌بندی
    apartments = [p for p in properties if (p.get("ptype") or "").lower() in ("آپارتمان", "apartment")]
    houses = [p for p in properties if (p.get("ptype") or "").lower() in ("خانه", "house", "ویلایی")]
    shops = [p for p in properties if (p.get("ptype") or "").lower() in ("مغازه", "shop", "store")]

    if not apartments and not houses and not shops:
        apartments = properties

    # آپارتمان
    if apartments:
        _add_section_title(doc, "آپارتمان")
        _add_table(doc, apartments, APARTMENT_COLUMNS)

    # خانه ویلایی
    if houses:
        _add_section_title(doc, "خانه ویلایی")
        _add_table(doc, houses, HOUSE_COLUMNS)

    # مغازه
    if shops:
        _add_section_title(doc, "مغازه")
        _add_table(doc, shops, SHOP_COLUMNS)

    # ذخیره
    filename = f"properties_{int(time.time())}.docx"
    filepath = os.path.join(output_dir, filename)
    doc.save(filepath)
    return filepath


def _add_section_title(doc, title_text: str):
    """عنوان بخش."""
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    run = p.add_run(title_text)
    run.font.name = FONT_NAME
    run.font.size = Pt(14)
    run.font.bold = True
    run.font.color.rgb = RGBColor(0x17, 0x2B, 0x4D)


def _add_table(doc, rows: list, columns: list):
    """ساخت جدول."""
    table = doc.add_table(rows=1 + len(rows), cols=len(columns))
    table.style = "Table Grid"
    _set_table_rtl(table)

    # هدر
    header_row = table.rows[0]
    for i, (label, _, width) in enumerate(columns):
        cell = header_row.cells[i]
        cell.width = Cm(width)
        _set_cell_bg(cell, "172B4D")
        _set_cell_font(cell, label, size=9, bold=True, color=(255, 255, 255))

    # داده
    for row_idx, prop in enumerate(rows, start=1):
        table_row = table.rows[row_idx]
        # رنگ یک‌درمیان
        bg = "F7F9FC" if row_idx % 2 == 0 else "FFFFFF"

        for col_idx, (label, key, width) in enumerate(columns):
            cell = table_row.cells[col_idx]
            cell.width = Cm(width)
            _set_cell_bg(cell, bg)

            if key in ("price", "deposit", "rent"):
                val = _format_price(prop.get(key))
            else:
                val = _val(prop, key)

            align = "right" if key == "amenities" else "center"
            _set_cell_font(cell, val, size=7, align=align)

    doc.add_paragraph()
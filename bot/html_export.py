# bot/html_export.py
"""
ساخت HTML از لیست آگهی‌ها + تبدیل به PDF.
- اول weasyprint (سرور، کیفیت بالا)
- اگر نبود: xhtml2pdf (fallback)
- اگر نبود: فقط HTML ذخیره می‌شود
"""

import os
import time
from pathlib import Path
from jinja2 import Template


# ============================================================
#  قالب HTML
# ============================================================

HTML_TEMPLATE = """
<!DOCTYPE html>
<html lang="fa" dir="rtl">
<head>
<meta charset="UTF-8">
<title>لیست آگهی‌ها</title>
<style>
@page {
    size: A4 landscape;
    margin: 8mm;
    @bottom-center {
        content: "صفحه " counter(page) " از " counter(pages);
        font-family: 'Vazirmatn', 'Tahoma', sans-serif;
        font-size: 8px;
        color: #718096;
    }
}
* { box-sizing: border-box; }
body {
    font-family: 'Vazirmatn', 'Tahoma', sans-serif;
    margin: 0;
    padding: 0;
    color: #253247;
    background: #fff;
    font-size: 10px;
    direction: rtl;
}
h1 {
    font-size: 16px;
    text-align: center;
    margin: 0 0 5px;
    color: #172b4d;
}
.sub {
    text-align: center;
    font-size: 10px;
    color: #718096;
    margin-bottom: 12px;
}
.section {
    margin-top: 12px;
    page-break-inside: avoid;
}
.section-title {
    font-size: 12px;
    font-weight: 800;
    color: #172b4d;
    margin: 8px 0 4px;
    padding: 4px 8px;
    border-right: 4px solid #e7b64d;
    background: #f7f9fc;
}
table {
    width: 100%;
    border-collapse: collapse;
    font-size: 7px;
    margin-bottom: 12px;
    table-layout: auto;
}
th {
    background: #172b4d;
    color: #fff;
    padding: 4px 2px;
    font-weight: 700;
    text-align: center;
    border: 1px solid #2a4463;
    font-size: 7px;
    word-wrap: break-word;
}
td {
    padding: 3px 2px;
    text-align: center;
    border: 1px solid #d0d8e2;
    font-size: 7px;
    word-wrap: break-word;
}
tr:nth-child(even) td {
    background: #f7f9fc;
}
.price {
    font-weight: 700;
    color: #16845b;
}
.code {
    color: #2f6fd0;
    font-weight: 700;
    font-size: 6.5px;
}
.amenities {
    text-align: right;
    font-size: 6px;
    max-width: 80px;
}
</style>
</head>
<body>

<h1>لیست آگهی‌های جستجو</h1>
<div class="sub">تاریخ: {{ date }} | تعداد: {{ total }} آگهی</div>

{% for section in sections %}
<div class="section">
    <div class="section-title">{{ section.title }}</div>
    <table>
        <thead>
            <tr>
                {% for col in section.columns %}
                <th>{{ col.label }}</th>
                {% endfor %}
            </tr>
        </thead>
        <tbody>
            {% for row in section.rows %}
            <tr>
                {% for col in section.columns %}
                <td class="{{ col.css_class or '' }}">{{ row[col.key] }}</td>
                {% endfor %}
            </tr>
            {% endfor %}
        </tbody>
    </table>
</div>
{% endfor %}

</body>
</html>
"""


# ============================================================
#  ستون‌ها
# ============================================================

APARTMENT_COLUMNS = [
    {"label": "کد آگهی", "key": "code", "css_class": "code"},
    {"label": "منطقه", "key": "area"},
    {"label": "متراژ", "key": "space"},
    {"label": "قیمت کل", "key": "price", "css_class": "price"},
    {"label": "طبقه", "key": "floor"},
    {"label": "تعداد اتاق", "key": "rooms"},
    {"label": "کل طبقات", "key": "total_floors"},
    {"label": "واحد در طبقه", "key": "units_per_floor"},
    {"label": "سال ساخت", "key": "year"},
    {"label": "موقعیت", "key": "direction"},
    {"label": "نوع ساخت", "key": "build_type"},
    {"label": "نوع سند", "key": "doc_type"},
    {"label": "امکانات", "key": "amenities", "css_class": "amenities"},
]

HOUSE_COLUMNS = [
    {"label": "کد آگهی", "key": "code", "css_class": "code"},
    {"label": "منطقه", "key": "area"},
    {"label": "متراژ", "key": "space"},
    {"label": "متراژ زمین", "key": "land_area"},
    {"label": "قیمت کل", "key": "price", "css_class": "price"},
    {"label": "کل طبقات", "key": "total_floors"},
    {"label": "تعداد اتاق", "key": "rooms"},
    {"label": "سال ساخت", "key": "year"},
    {"label": "عرض قطعه", "key": "plot_width"},
    {"label": "متراژ گذر", "key": "passage"},
    {"label": "موقعیت", "key": "direction"},
    {"label": "نوع سازه", "key": "build_type"},
    {"label": "نوع سند", "key": "doc_type"},
    {"label": "امکانات", "key": "amenities", "css_class": "amenities"},
]

SHOP_COLUMNS = [
    {"label": "کد آگهی", "key": "code", "css_class": "code"},
    {"label": "منطقه", "key": "area"},
    {"label": "متراژ زیرزمین", "key": "basement_area"},
    {"label": "ارتفاع", "key": "height"},
    {"label": "طول دهنه", "key": "front_length"},
    {"label": "متراژ گذر", "key": "passage"},
    {"label": "سال ساخت", "key": "year"},
    {"label": "نوع سند", "key": "doc_type"},
    {"label": "امکانات", "key": "amenities", "css_class": "amenities"},
]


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


def _row(prop, columns):
    row = {}
    for col in columns:
        key = col["key"]
        if key in ("price", "deposit", "rent"):
            row[key] = _format_price(prop.get(key))
        else:
            row[key] = _val(prop, key)
    return row


# ============================================================
#  تبدیل HTML → PDF
# ============================================================

def _html_to_pdf_weasyprint(html_path: str, pdf_path: str) -> bool:
    """تبدیل با weasyprint (کیفیت بالا)."""
    try:
        from weasyprint import HTML
        HTML(filename=html_path).write_pdf(pdf_path)
        return True
    except ImportError:
        print("[PDF] weasyprint not installed")
        return False
    except Exception as e:
        print(f"[PDF] weasyprint failed: {e}")
        return False


def _html_to_pdf_xhtml2pdf(html_path: str, pdf_path: str) -> bool:
    """تبدیل با xhtml2pdf (fallback، بدون GTK)."""
    try:
        from xhtml2pdf import pisa
        with open(html_path, "r", encoding="utf-8") as f:
            html = f.read()
        with open(pdf_path, "wb") as out:
            status = pisa.CreatePDF(html, dest=out, encoding="utf-8")
        return not status.err
    except ImportError:
        print("[PDF] xhtml2pdf not installed")
        return False
    except Exception as e:
        print(f"[PDF] xhtml2pdf failed: {e}")
        return False


# ============================================================
#  ساخت PDF
# ============================================================

def create_properties_pdf(properties: list, output_dir: str = None) -> str:
    """ساخت PDF از HTML."""
    if output_dir is None:
        output_dir = str(Path(__file__).parent.parent / "pdf_exports")
    Path(output_dir).mkdir(parents=True, exist_ok=True)

    # گروه‌بندی
    apartments = [p for p in properties if (p.get("ptype") or "").lower() in ("آپارتمان", "apartment")]
    houses = [p for p in properties if (p.get("ptype") or "").lower() in ("خانه", "house", "ویلایی")]
    shops = [p for p in properties if (p.get("ptype") or "").lower() in ("مغازه", "shop", "store")]

    if not apartments and not houses and not shops:
        apartments = properties

    sections = []
    if apartments:
        sections.append({
            "title": "آپارتمان",
            "columns": APARTMENT_COLUMNS,
            "rows": [_row(p, APARTMENT_COLUMNS) for p in apartments],
        })
    if houses:
        sections.append({
            "title": "خانه ویلایی",
            "columns": HOUSE_COLUMNS,
            "rows": [_row(p, HOUSE_COLUMNS) for p in houses],
        })
    if shops:
        sections.append({
            "title": "مغازه",
            "columns": SHOP_COLUMNS,
            "rows": [_row(p, SHOP_COLUMNS) for p in shops],
        })

    # رندر HTML
    html = Template(HTML_TEMPLATE).render(
        date=time.strftime("%Y-%m-%d %H:%M"),
        total=len(properties),
        sections=sections,
    )

    # ذخیره HTML
    ts = int(time.time())
    html_path = os.path.join(output_dir, f"properties_{ts}.html")
    with open(html_path, "w", encoding="utf-8") as f:
        f.write(html)

    pdf_path = os.path.join(output_dir, f"properties_{ts}.pdf")

    # تلاش ۱: weasyprint
    if _html_to_pdf_weasyprint(html_path, pdf_path):
        print(f"[PDF] created with weasyprint: {pdf_path}")
        try:
            os.remove(html_path)
        except Exception:
            pass
        return pdf_path

    # تلاش ۲: xhtml2pdf
    if _html_to_pdf_xhtml2pdf(html_path, pdf_path):
        print(f"[PDF] created with xhtml2pdf: {pdf_path}")
        try:
            os.remove(html_path)
        except Exception:
            pass
        return pdf_path

    # fallback: فقط HTML
    print("[PDF] ⚠️ no PDF converter available — only HTML saved")
    return html_path
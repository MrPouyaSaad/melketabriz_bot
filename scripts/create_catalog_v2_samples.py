"""Render local fixture-only catalog previews (no API/DB or Bale)."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.catalog_config import CatalogOptions
from core.catalog_render import render


PROPERTIES = [
    {
        "code": "DEMO-48003", "title": "آپارتمان نمونه در ولیعصر", "city": "تبریز",
        "area_name": "ولیعصر", "price": 28_000_000_000, "price_per_square_meter": 180_000_000,
        "area": 156, "rooms": 3, "building_age": None, "construction_year": 1402,
        "floor": 2, "amenities": "پارکینگ، آسانسور، انباری", "description": "نمونهٔ نمایشی؛ نورگیر و خوش‌نقشه.",
        "primary_image": None, "advertisement_url": "https://example.invalid/not-printed",
        "parking": True, "elevator": True, "doc_type": "شش‌دانگ",
    },
    {
        "code": "DEMO-58629", "title": "واحد نمونه با متراژ متوسط", "city": "تبریز",
        "area_name": "نمونهٔ محله", "price": 19_500_000_000, "price_per_square_meter": None,
        "area": 125, "rooms": 2, "building_age": 5, "construction_year": None,
        "floor": 3, "amenities": "انباری", "description": "دادهٔ نمایشی برای بررسی چیدمان و یادداشت چاپی.",
        "primary_image": None, "advertisement_url": "https://example.invalid/not-printed",
        "parking": False, "elevator": True, "doc_type": "شش‌دانگ",
    },
]


def main() -> None:
    output = ROOT / "artifacts" / "catalog-v3"
    output.mkdir(parents=True, exist_ok=True)
    import pypdfium2 as pdfium

    for orientation, columns, rows, density in (
        ("landscape", 2, 2, "standard"), ("landscape", 3, 2, "standard"),
        ("landscape", 3, 3, "summary"), ("landscape", 4, 3, "summary"),
        ("portrait", 2, 2, "standard"),
        ("portrait", 3, 3, "summary"),
    ):
        options = CatalogOptions(
            title="کاتالوگ نمونهٔ نمایشی",
            advisor_name="Advisor24 — نام مشاور نمونه",
            business_name="مشاور ۲۴ · نسخهٔ آزمایشی",
            phone="09120000000",
            slogan="نسخهٔ نمونه برای بررسی چیدمان",
            orientation=orientation,
            columns=columns,
            rows=rows,
            content_density=density,
            notes_lines=3,
            watermark_enabled=True,
            watermark_text="نمونهٔ نمایشی",
            watermark_opacity=0.05,
            watermark_position="bottom",
            show_images=True,
        )
        stem = f"advisor24-catalog-v3-{orientation}-{columns}x{rows}-sample"
        pdf_path = output / f"{stem}.pdf"
        properties = [{**PROPERTIES[index % len(PROPERTIES)], "code": f"DEMO-{48003 + index}"}
                      for index in range(columns * rows)]
        render({"properties": properties, "settings": options.model_dump(), "cache_key": "catalog-v3-demo",
                "bot_username": "@advisor24_demo", "logo": "", "source": {}}, str(pdf_path))
        with pdfium.PdfDocument(str(pdf_path)) as document:
            document[0].render(scale=1.35).to_pil().save(output / f"{stem}.png")
        print(f"{pdf_path}")


if __name__ == "__main__":
    main()

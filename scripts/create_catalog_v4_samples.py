"""Generate fixture-only V4 landscape/portrait 3x3 PDFs and PNG previews."""
from __future__ import annotations

import sys
from dataclasses import asdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.catalog_config import CatalogOptions
from core.catalog_render import render
from core.property_selection import _property


def main() -> None:
    import pypdfium2 as pdfium

    output = ROOT / "artifacts" / "catalog-v4"
    output.mkdir(parents=True, exist_ok=True)
    source = {"site_base": "https://www.melketabriz.com"}
    fixture = _property({
        "code": "60068", "title": "فروش آپارتمان مسکونی ۷۱ متری",
        "city": {"_id": "fixture-city", "name": "تبریز"},
        "area": {"_id": "6b00d77c3f63633346d66d75", "name": "بارنج"},
        "totalPrice": 10_000_000_000,
        "description": "واحد خوش‌نقشه با دسترسی مناسب.",
        "inputs": {"space": "۷۱", "rooms": "۲", "floor": None,
                    "amenities": [{"_id": "fixture-amenity", "name": "پارکینگ"}]},
        "images": [],
    }, source)
    properties = [asdict(fixture)]
    for index in range(1, 9):
        properties.append({**asdict(fixture), "code": str(60068 + index),
                           "title": "نمونهٔ آزمایشی — دادهٔ نمایشی",
                           "advertisement_url": f"https://www.melketabriz.com/p/{60068 + index}"})

    for orientation in ("landscape", "portrait"):
        options = CatalogOptions(
            title="نمونهٔ آزمایشی کاتالوگ — دادهٔ fixture",
            advisor_name="مشاور نمونهٔ Advisor24", business_name="مشاور ۲۴ · آزمایشی",
            slogan="هیچ داده‌ای از API زنده دریافت نشده است.",
            orientation=orientation, columns=3, rows=3, content_density="standard",
            font_size_mode="auto", image_proportion=25, notes_lines=2,
            watermark_enabled=True, watermark_text="نمونهٔ آزمایشی", watermark_opacity=.07,
        )
        stem = f"advisor24-catalog-v4-{orientation}-3x3-fixture"
        pdf_path = output / f"{stem}.pdf"
        render({"properties": properties, "settings": options.model_dump(),
                "cache_key": "catalog-v4-sample", "source": {}}, str(pdf_path))
        with pdfium.PdfDocument(str(pdf_path)) as document:
            document[0].render(scale=1.3).to_pil().save(output / f"{stem}.png")
        print(pdf_path)


if __name__ == "__main__":
    main()

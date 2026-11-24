"""Generate V5 3x3 visual-QA PDFs from local reference assets only.

Set ``ADVISOR24_REFERENCE_PDF`` to an operator-supplied catalog PDF.  Its
embedded listing images are reused in-memory solely for before/after visual
QA; the script never calls the property API or an external image origin.
"""
from __future__ import annotations

import base64
import io
import os
import sys
from dataclasses import asdict
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PIL import Image
from pypdf import PdfReader

from core.catalog_config import CatalogOptions
from core.catalog_render import render
from core.property_selection import SelectedProperty


LISTINGS = (
    ("54222", "فروش آپارتمان مسکونی ۸۴ متری", "دامپزشکی", 10_000_000_000, 84, 2, 3, 1393),
    ("60896", "فروش آپارتمان مسکونی ۸۴ متری", "شمس تبریزی (دوه‌چی)", 9_500_000_000, 84, 2, 4, 1392),
    ("57365", "فروش آپارتمان مسکونی ۹۴ متری", "بلوار آذربایجان", 9_500_000_000, 94, 2, 8, 1393),
    ("56771", "فروش آپارتمان مسکونی ۹۰ متری", "چایکنار", 9_500_000_000, 90, 2, 4, 1389),
    ("61550", "فروش آپارتمان مسکونی ۷۶ متری", "آخر عباسی", 9_100_000_000, 76, 1, 5, 1390),
    ("61285", "فروش آپارتمان مسکونی ۹۱ متری", "عباسی", 8_950_000_000, 91, 2, 2, 1391),
    ("57941", "فروش آپارتمان مسکونی ۸۰ متری", "بلوار آذربایجان", 8_100_000_000, 80, 2, 2, 1394),
    ("54791", "فروش آپارتمان مسکونی ۶۰ متری", "باغمیشه", 8_000_000_000, 60, 1, 2, 1389),
    ("61098", "فروش آپارتمان مسکونی ۷۸٫۵ متری با عنوان طولانی نمونه", "آذربایجان — محدوده دسترسی شهری", 7_850_000_000, 78.5, 2, None, 1391),
)


def reference_assets() -> tuple[list[bytes], bytes]:
    configured = os.getenv("ADVISOR24_REFERENCE_PDF", "").strip()
    if not configured:
        return [], b""
    reference = Path(configured).expanduser()
    if not reference.is_file():
        raise FileNotFoundError(f"reference PDF not found: {reference}")
    images, logo = [], b""
    for embedded in PdfReader(reference).pages[0].images:
        data = embedded.data
        with Image.open(io.BytesIO(data)) as picture:
            width, height = picture.size
        if width == height and width >= 200:
            logo = data
        else:
            images.append(data)
    return images, logo


def properties() -> list[dict]:
    result = []
    for index, (code, title, location, price, area, rooms, floor, year) in enumerate(LISTINGS):
        result.append(asdict(SelectedProperty(
            code=code,
            title=title,
            city="تبریز",
            area_name=location,
            price=price,
            price_per_square_meter=round(price / area),
            area=area,
            rooms=rooms,
            building_age=None,
            construction_year=year,
            floor=floor,
            amenities="انباری، بالکن" if index % 2 else "پارکینگ، آسانسور، انباری",
            description=("واحد خوش‌نقشه و نورگیر با دسترسی مناسب؛ متن نمونه برای کنترل شکست خطوط "
                         "و خوانایی در چیدمان متراکم." if index in {1, 4, 8} else "واحد خوش‌نقشه با دسترسی مناسب."),
            primary_image=f"reference:{index}",
            advertisement_url=f"https://www.melketabriz.com/p/{code}",
            parking=index % 3 != 1,
            elevator=index % 4 != 2,
        )))
    return result


def main() -> None:
    import pypdfium2 as pdfium

    output = ROOT / "artifacts" / "catalog-v5"
    output.mkdir(parents=True, exist_ok=True)
    images, logo = reference_assets()

    def local_image(raw, _source, _cache_root, _deadline):
        if not images or not raw:
            return None
        index = int(str(raw).rsplit(":", 1)[-1])
        return images[index % len(images)]

    for orientation in ("portrait", "landscape"):
        options = CatalogOptions(
            title="کاتالوگ آگهی‌های منتخب",
            advisor_name="عمو پویا",
            business_name="دستیار هوشمند عمو پویا",
            orientation=orientation,
            columns=3,
            rows=3,
            content_density="standard",
            font_size_mode="auto",
            image_proportion=28 if orientation == "portrait" else 20,
            notes_lines=2,
            watermark_enabled=True,
            watermark_text="عمو پویا",
            watermark_opacity=.05,
        )
        stem = f"advisor24-catalog-v5-{orientation}-3x3-reference"
        pdf_path = output / f"{stem}.pdf"
        payload = {
            "properties": properties(),
            "settings": options.model_dump(),
            "cache_key": "catalog-v5-visual-qa",
            "source": {},
            "bot_username": "@amoopouya1bot",
            "logo": base64.b64encode(logo).decode("ascii") if logo else "",
        }
        with patch("core.catalog_render.primary_image", side_effect=local_image):
            render(payload, str(pdf_path))
        with pdfium.PdfDocument(str(pdf_path)) as document:
            for page_index in range(len(document)):
                png_path = output / f"{stem}-page-{page_index + 1}.png"
                document[page_index].render(scale=2).to_pil().save(png_path)
                print(png_path)
        print(pdf_path)


if __name__ == "__main__":
    main()

"""Validated non-secret catalog settings shared by web, bot and renderer."""
from __future__ import annotations

import re
from dataclasses import dataclass
from reportlab.lib.pagesizes import A4, landscape, portrait
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


@dataclass(frozen=True)
class CatalogGrid:
    page_width: float
    page_height: float
    card_width: float
    card_height: float
    image_height: float
    note_height: float
    text_height: float
    font_size: float
    min_font_size: float
    line_height: float
    margin: float = 24
    gap: float = 10
    header: float = 90
    footer: float = 30


def catalog_grid(orientation: str, columns: int, rows: int, density: str, notes_lines: int,
                 font_size_mode: str = "auto", font_size_override: float | None = None,
                 image_proportion: int = 30) -> CatalogGrid:
    """Calculate a flexible grid; listing-specific fit is checked by the renderer."""
    page_width, page_height = landscape(A4) if orientation == "landscape" else portrait(A4)
    dense = columns * rows >= 9
    # ``header`` includes the masthead and its breathing room.  Dense pages
    # deliberately use a compact editorial masthead so the cards retain a
    # useful image/text ratio instead of being squeezed by decoration.
    margin, gap, header, footer = (18, 7, 64, 22) if dense else (22, 10, 78, 26)
    card_width = (page_width - 2 * margin - (columns - 1) * gap) / columns
    card_height = (page_height - header - footer - (rows - 1) * gap) / rows
    base_size = {"summary": 8.0, "standard": 9.0, "full": 10.0}[density]
    mode_size = {"auto": base_size, "small": 7.0, "medium": 8.5, "large": 10.5}[font_size_mode]
    font_size = float(font_size_override if font_size_override is not None else mode_size)
    min_font_size = 6.5
    image_height = card_height * image_proportion / 100
    note_step = 8.5 if dense else 10
    note_height = 12 + notes_lines * note_step
    text_height = card_height - 6 - image_height - 5 - note_height
    line_height = font_size + 2
    if (card_width < 145 or image_height < 31 or note_height < 12 + notes_lines * 8
            or text_height < min_font_size + 2):
        raise ValueError("فضای تصویر، متن یا یادداشت در این چیدمان کافی نیست؛ جهت صفحه یا سطر و ستون را تغییر دهید.")
    return CatalogGrid(page_width, page_height, card_width, card_height, image_height,
                       note_height, text_height, font_size, min_font_size, line_height,
                       margin, gap, header, footer)


class CatalogOptions(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(default="کاتالوگ آگهی‌های منتخب", max_length=100)
    advisor_name: str = Field(default="", max_length=100)
    business_name: str = Field(default="", max_length=100)
    phone: str = Field(default="", max_length=40)
    slogan: str = Field(default="", max_length=120)
    primary: str = "#123F35"
    accent: str = "#C6A66B"
    orientation: str = "landscape"
    columns: int = Field(default=2, ge=1, le=4)
    rows: int = Field(default=2, ge=1, le=4)
    content_density: str = "standard"
    font_size_mode: str = "auto"
    font_size_override: float | None = Field(default=None, ge=6.5, le=12)
    image_proportion: int = Field(default=30, ge=15, le=45)
    cards_per_page: int = Field(default=4, ge=1, le=12)  # Legacy settings/API compatibility.
    notes_lines: int = Field(default=3, ge=1, le=5)
    description_length: int = Field(default=160, ge=0, le=300)
    show_price: bool = True
    show_description: bool = True
    show_amenities: bool = True
    show_link: bool = True
    show_contact: bool = True
    show_images: bool = True
    image_fit: str = "cover"
    watermark_enabled: bool = False
    watermark_text: str = Field(default="", max_length=70)
    watermark_logo: bool = False
    watermark_opacity: float = Field(default=0.06, ge=0.03, le=0.25)
    watermark_position: str = "center"
    watermark_size: int = Field(default=36, ge=18, le=60)
    watermark_rotation: int = Field(default=30, ge=-60, le=60)

    @field_validator("orientation")
    @classmethod
    def page_orientation(cls, value):
        if value not in {"landscape", "portrait"}:
            raise ValueError("جهت صفحه نامعتبر است")
        return value

    @model_validator(mode="after")
    def orientation_layout(self):
        if self.content_density not in {"summary", "standard", "full"}:
            raise ValueError("تراکم اطلاعات نامعتبر است")
        if self.font_size_mode not in {"auto", "small", "medium", "large"}:
            raise ValueError("اندازه فونت کارت نامعتبر است")
        self.cards_per_page = self.columns * self.rows
        if self.cards_per_page > 12:
            raise ValueError("بیش از ۱۲ آگهی در هر صفحه مجاز نیست")
        catalog_grid(self.orientation, self.columns, self.rows, self.content_density, self.notes_lines,
                     self.font_size_mode, self.font_size_override, self.image_proportion)
        return self

    @model_validator(mode="before")
    @classmethod
    def legacy_layout(cls, values):
        if not isinstance(values, dict):
            return values
        values = dict(values)
        if "columns" not in values and "rows" not in values and "cards_per_page" in values:
            old = int(values["cards_per_page"])
            mapping = ({2: (1, 2), 4: (2, 2)} if values.get("orientation") == "portrait"
                       else {2: (2, 1), 4: (2, 2), 6: (3, 2)})
            if old not in mapping:
                raise ValueError("چیدمان قدیمی نامعتبر است")
            values["columns"], values["rows"] = mapping[old]
        if "columns" in values and "rows" in values:
            values["cards_per_page"] = int(values["columns"]) * int(values["rows"])
        return values

    @field_validator("primary", "accent")
    @classmethod
    def color(cls, value):
        if not re.fullmatch(r"#[0-9a-fA-F]{6}", value):
            raise ValueError("رنگ باید کد شش‌رقمی باشد")
        return value

    @field_validator("image_fit")
    @classmethod
    def image_mode(cls, value):
        if value not in {"cover", "contain"}:
            raise ValueError("حالت تصویر نامعتبر است")
        return value

    @field_validator("watermark_position")
    @classmethod
    def position(cls, value):
        if value not in {"center", "bottom"}:
            raise ValueError("محل واترمارک نامعتبر است")
        return value

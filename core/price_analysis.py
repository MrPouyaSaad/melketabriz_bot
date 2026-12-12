"""Price-band configuration and pure classification helpers.

Bands are configuration, not UI text. The default list below is used unless a
valid JSON override file exists (``runtime_data/price_analysis/bands.json`` or
``ADVISOR24_PRICE_ANALYSIS_BANDS``). An override that is invalid is ignored
with a visible reason so the page never shows a broken chart.

Prices are whole Iranian toman (the provider stores toman; the normalizer does
not convert currency). Bands use half-open intervals ``[min, max)`` in
billions, so a price of exactly 15 billion belongs to «۱۵ تا ۲۰» and never to
«۱۰ تا ۱۵».
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

BILLION = 1_000_000_000

# A price below one million toman or above one quadrillion toman is treated as
# invalid data, never as a real sale price. This keeps empty or placeholder
# values out of the «زیر ۱۰» band.
MIN_VALID_TOMAN = 1_000_000
MAX_VALID_TOMAN = 1_000_000_000_000_000

DEFAULT_BAND_SPEC: tuple[dict[str, Any], ...] = (
    {"key": "lt10", "label": "زیر ۱۰", "min_billion": 0, "max_billion": 10},
    {"key": "10-15", "label": "۱۰ تا ۱۵", "min_billion": 10, "max_billion": 15},
    {"key": "15-20", "label": "۱۵ تا ۲۰", "min_billion": 15, "max_billion": 20},
    {"key": "20-25", "label": "۲۰ تا ۲۵", "min_billion": 20, "max_billion": 25},
    {"key": "25-30", "label": "۲۵ تا ۳۰", "min_billion": 25, "max_billion": 30},
    {"key": "30-35", "label": "۳۰ تا ۳۵", "min_billion": 30, "max_billion": 35},
    {"key": "35-40", "label": "۳۵ تا ۴۰", "min_billion": 35, "max_billion": 40},
    {"key": "40-50", "label": "۴۰ تا ۵۰", "min_billion": 40, "max_billion": 50},
    {"key": "50-60", "label": "۵۰ تا ۶۰", "min_billion": 50, "max_billion": 60},
    {"key": "60-70", "label": "۶۰ تا ۷۰", "min_billion": 60, "max_billion": 70},
    {"key": "70-90", "label": "۷۰ تا ۹۰", "min_billion": 70, "max_billion": 90},
    {"key": "90-110", "label": "۹۰ تا ۱۱۰", "min_billion": 90, "max_billion": 110},
    {"key": "gte110", "label": "۱۱۰ و بیشتر", "min_billion": 110, "max_billion": None},
)


class BandConfigError(ValueError):
    """Raised when a band override is not a valid, gap-free partition."""


@dataclass(frozen=True)
class PriceBand:
    key: str
    label: str
    min_billion: float
    max_billion: float | None

    @property
    def min_toman(self) -> int:
        return int(round(self.min_billion * BILLION))

    @property
    def max_toman(self) -> int | None:
        return None if self.max_billion is None else int(round(self.max_billion * BILLION))

    def contains(self, price_toman: int | float) -> bool:
        if price_toman is None or isinstance(price_toman, bool):
            return False
        value = float(price_toman)
        if value < self.min_toman:
            return False
        return self.max_toman is None or value < self.max_toman

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "label": self.label,
            "min_billion": self.min_billion,
            "max_billion": self.max_billion,
            "min_toman": self.min_toman,
            "max_toman": self.max_toman,
        }


def validate_bands(spec: Iterable[dict[str, Any]]) -> list[PriceBand]:
    """Return ordered bands or raise ``BandConfigError``.

    Rules: at least one band, unique keys, non-empty labels, start at 0,
    contiguous half-open intervals, no overlap, last band open-ended.
    """
    if isinstance(spec, (str, bytes, dict)) or spec is None:
        raise BandConfigError("فهرست بازه‌ها باید یک آرایه باشد")
    raw = list(spec)
    if not raw:
        raise BandConfigError("فهرست بازه‌ها خالی است")
    if len(raw) > 60:
        raise BandConfigError("تعداد بازه‌ها بیش از حد مجاز است")
    bands: list[PriceBand] = []
    seen: set[str] = set()
    for index, item in enumerate(raw):
        if not isinstance(item, dict):
            raise BandConfigError(f"بازه {index + 1} ساختار معتبر ندارد")
        key = str(item.get("key") or "").strip()
        label = str(item.get("label") or "").strip()
        if not key or key in seen:
            raise BandConfigError(f"کلید بازه {index + 1} خالی یا تکراری است")
        if not label:
            raise BandConfigError(f"برچسب بازه {index + 1} خالی است")
        try:
            low = float(item.get("min_billion"))
        except (TypeError, ValueError):
            raise BandConfigError(f"کمینه بازه {label} عدد نیست") from None
        high_raw = item.get("max_billion")
        if high_raw is None:
            high = None
        else:
            try:
                high = float(high_raw)
            except (TypeError, ValueError):
                raise BandConfigError(f"بیشینه بازه {label} عدد نیست") from None
        if low < 0:
            raise BandConfigError(f"کمینه بازه {label} منفی است")
        if high is not None and high <= low:
            raise BandConfigError(f"بیشینه بازه {label} باید بزرگ‌تر از کمینه باشد")
        seen.add(key)
        bands.append(PriceBand(key=key, label=label, min_billion=low, max_billion=high))
    if bands[0].min_billion != 0:
        raise BandConfigError("نخستین بازه باید از صفر شروع شود")
    for previous, current in zip(bands, bands[1:]):
        if previous.max_billion is None:
            raise BandConfigError(f"بازه «{previous.label}» باید آخرین بازه باشد")
        if current.min_billion != previous.max_billion:
            raise BandConfigError(
                f"میان بازه «{previous.label}» و «{current.label}» شکاف یا هم‌پوشانی است")
    if bands[-1].max_billion is not None:
        raise BandConfigError("آخرین بازه باید باز باشد (بیشینه تهی)")
    return bands


def default_bands() -> list[PriceBand]:
    return validate_bands(DEFAULT_BAND_SPEC)


def bands_file() -> Path:
    override = str(os.getenv("ADVISOR24_PRICE_ANALYSIS_BANDS") or "").strip()
    if override:
        return Path(override)
    from .settings import BASE_DIR
    return Path(BASE_DIR) / "runtime_data" / "price_analysis" / "bands.json"


def load_bands() -> tuple[list[PriceBand], dict[str, Any]]:
    """Load bands with an optional JSON override; never raise to callers."""
    meta: dict[str, Any] = {
        "source": "default",
        "path": str(bands_file()),
        "override_error": None,
        "editable": True,
        "note": "بازه‌ها از پیکربندی مدیریت خوانده می‌شوند و متن رابط، منبع بازه‌ها نیست.",
    }
    path = bands_file()
    try:
        if not path.exists():
            return default_bands(), meta
        payload = json.loads(path.read_text(encoding="utf-8"))
        spec = payload.get("bands") if isinstance(payload, dict) else payload
        bands = validate_bands(spec)
        meta["source"] = "custom"
        return bands, meta
    except BandConfigError as exc:
        meta["override_error"] = str(exc)
        return default_bands(), meta
    except (OSError, ValueError, TypeError) as exc:
        meta["override_error"] = f"فایل بازه‌ها خوانده نشد: {type(exc).__name__}"
        return default_bands(), meta


def is_valid_price(price_toman: Any) -> bool:
    if price_toman is None or isinstance(price_toman, bool):
        return False
    if not isinstance(price_toman, (int, float)):
        return False
    value = float(price_toman)
    if value != value or value in (float("inf"), float("-inf")):  # NaN / inf
        return False
    return MIN_VALID_TOMAN <= value <= MAX_VALID_TOMAN


def classify_price(price_toman: Any, bands: list[PriceBand] | None = None) -> PriceBand | None:
    """Return the band of a valid price, or None. Invalid prices never classify."""
    if not is_valid_price(price_toman):
        return None
    for band in bands or default_bands():
        if band.contains(price_toman):
            return band
    return None


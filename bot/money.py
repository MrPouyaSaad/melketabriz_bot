# bot/money.py
"""
توابع پول و عدد فارسی.
"""

import re
from typing import Optional

from .constants import B, M
from .texts import txt, TEXTS

_DIGITS = str.maketrans(
    "۰۱۲۳۴۵۶۷۸۹" "٠١٢٣٤٥٦٧٨٩" "٫٬،",
    "0123456789" "0123456789" ".,,",
)
_TO_FA = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")

_UNITS = {"میلیارد": B, "ملیارد": B, "بیلیون": B, "میلیون": M, "ملیون": M, "هزار": 1000}
_LOWER = {B: M, M: 1000, 1000: 1}
_MONEY_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(میلیارد|ملیارد|بیلیون|میلیون|ملیون|هزار)?")


def to_fa(x) -> str:
    return str(x).translate(_TO_FA)


def money_words(amount, suffix=True) -> str:
    if amount is None:
        return TEXTS.get("label_not_specified", "نامشخص")
    try:
        n = int(amount)
    except (ValueError, TypeError):
        return str(amount)
    if n <= 0:
        return TEXTS.get("label_neg", "توافقی")
    b, r = divmod(n, B)
    m, r = divmod(r, M)
    k, r = divmod(r, 1000)
    parts = []
    if b:
        parts.append(f"{to_fa(b)} میلیارد")
    if m:
        parts.append(f"{to_fa(m)} میلیون")
    if k:
        parts.append(f"{to_fa(k)} هزار")
    if r:
        parts.append(to_fa(r))
    out = " و ".join(parts)
    return f"{out} تومان" if suffix else out


def parse_money(text, rental=False) -> Optional[int]:
    if not text:
        return None
    t = str(text).translate(_DIGITS)
    t = re.sub(r"(\d)\s*و\s*نیم", r"\1.5", t)
    t = t.replace("نیم", "0.5 ")
    t = re.sub(r"(?<=\d),(?=\d{3}(?!\d))", "", t)
    total, last, found = 0.0, None, False
    for m in _MONEY_RE.finditer(t):
        num = float(m.group(1))
        unit = _UNITS.get(m.group(2)) if m.group(2) else None
        found = True
        if unit is None:
            if last is not None:
                unit = last if num < 1 else _LOWER.get(last, 1)
            else:
                limit = 5 if rental else 100
                if num < limit:
                    unit = B
                elif num < 100_000:
                    unit = M
                else:
                    unit = 1
        total += num * unit
        last = unit
    n = int(round(total))
    if not found or n <= 0 or n > 10 ** 13:
        return None
    return n


def parse_int(text) -> Optional[int]:
    if text is None:
        return None
    t = str(text).translate(_DIGITS)
    digits = "".join(c for c in t if c.isdigit())
    return int(digits) if digits else None


def to_float(x) -> Optional[float]:
    try:
        v = float(x)
        return v if v > 0 else None
    except (ValueError, TypeError):
        return None


def round_money(n: float) -> int:
    return int(round(n / 10_000_000) * 10_000_000)


def price_per_meter(price, space) -> Optional[int]:
    price_f = to_float(price)
    space_f = to_float(space)
    if price_f and space_f:
        return int(round(price_f / space_f, -4))
    return None


def range_text(lo, hi, kind="money") -> str:
    if kind == "space":
        f = lambda v: to_fa(v)
        tail = f" {TEXTS.get('label_meter', 'متر')}"
    else:
        f = lambda v: money_words(v, suffix=False)
        tail = " تومان"
    if lo is not None and hi is not None:
        return f"{f(lo)} تا {f(hi)}{tail}"
    if lo is not None:
        return f"از {f(lo)}{tail}"
    if hi is not None:
        return f"تا {f(hi)}{tail}"
    return TEXTS.get("label_all", "همه")
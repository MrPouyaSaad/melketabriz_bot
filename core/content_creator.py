"""Content-creator orchestration for the management «محتواساز» tool.

The selectable advantages are deliberately flat.  Their ids are part of the
flow contract; button labels may change without changing stored session data
or the prompt sent to the provider.
"""
from __future__ import annotations

import logging
from functools import lru_cache
from pathlib import Path

from core import content_creation_provider as ai_provider
import re

# Keep this order stable: it is the order shown to the admin.  The ids, not the
# Persian labels, are stored in a content session.
ADVANTAGES: list[tuple[str, str]] = [
    ("reception_large_uniform", "پذیرایی بزرگ و یکدست"),
    ("reception_separated_private", "پذیرایی تفکیک‌شده"),
    ("private_public_separation", "تفکیک فضای خصوصی و عمومی"),
    ("ceiling_high", "ارتفاع سقف بالاتر از معمول"),
    ("terrace_large_arrangeable", "تراس بزرگ و قابل چیدمان"),
    ("kitchen_facing_terrace", "آشپزخانه رو به تراس"),
    ("kitchen_cold_warm", "آشپزخانه سرد و گرم"),
    ("bedrooms_large_functional", "اتاق‌خواب‌های بزرگ"),
    ("parents_master_bedroom", "اتاق‌خواب مستر والدین"),
    ("all_bedrooms_master", "تمام اتاق‌خواب‌ها مستر"),
    ("staircase_large_well_built", "راه‌پله بزرگ و خوش‌ساخت"),
    ("elevator_entry_filter", "فضای فیلتر مناسب ورودی"),
]
ADVANTAGE_LABELS = dict(ADVANTAGES)

# Legacy data shape kept for callers/tests that imported it.  The UI no longer
# renders or navigates through these groups. ARCHITECTURE_GROUPS: list[tuple[str, list[str]]] = [
ARCHITECTURE_GROUPS: list[tuple[str, list[str]]] = [
    (
        "پذیرایی و فضای نشیمن",
        [
            "پذیرایی بزرگ، یکدست و قابل چیدمان",
            "پذیرایی تفکیک‌شده از حال خصوصی",
            "تفکیک کامل فضای خصوصی و عمومی",
            "ارتفاع سقف بالاتر از معمول",
        ],
    ),
    (
        "آشپزخانه و تراس",
        [
            "تراس بزرگ و قابل چیدمان",
            "آشپزخانه رو به تراس",
            "آشپزخانه سرد و گرم (دو آشپزخانه)",
        ],
    ),
    (
        "اتاق‌خواب‌ها",
        [
            "اتاق‌خواب‌های بزرگ و کاربردی",
            "اتاق‌خواب مستر والدین",
            "تمام اتاق‌خواب‌ها مستر",
        ],
    ),
    (
        "ورودی و دسترسی",
        [
            "راه‌پله بزرگ و خوش‌ساخت",
            "فضای فیلتر مناسب بین آسانسور و درِ واحد",
        ],
    ),
]

CONTENT_ERRORS = {
    "missing_key": "کلید سرویس هوش مصنوعی در محیط تنظیم نشده است؛ به مدیر سامانه اطلاع دهید.",
    "unauthorized": "احراز هویت سرویس هوش مصنوعی ناموفق بود (۴۰۱)؛ کلید را بررسی کنید.",
    "payment_required": "اعتبار سرویس هوش مصنوعی کافی نیست (۴۰۲)؛ به مدیر سامانه اطلاع دهید.",
    "rate_limited": "سرویس هوش مصنوعی شلوغ است (۴۲۹)؛ کمی بعد دوباره تلاش کنید.",
    "server_error": "خطای موقت در سرویس هوش مصنوعی (۵۰۰)؛ دوباره تلاش کنید.",
    "timeout": "پاسخ سرویس هوش مصنوعی به‌موقع نرسید؛ دوباره تلاش کنید.",
    "network_error": "اتصال به سرویس هوش مصنوعی برقرار نشد؛ اتصال شبکه را بررسی کنید.",
    "invalid_response": "پاسخ سرویس هوش مصنوعی معتبر نبود؛ دوباره تلاش کنید.",
    "http_error": "سرویس هوش مصنوعی پاسخ ناموفق داد؛ دوباره تلاش کنید.",
    "unexpected": "خطای غیرمنتظره در تولید محتوا؛ دوباره تلاش کنید.",
}
CONTENT_ERRORS.update({
    "invalid_property": "یک توضیح یا ویژگی دربارهٔ ملک بنویسید؛ اطلاعات ناقص هم کافی است و نیازی به قالب خاصی نیست.",
    "analysis_failed": "تحلیل خودکار متن کامل نشد؛ «تحلیل دوباره» را بزنید. نیازی به تکمیل مشخصات یا تغییر قالب متن نیست؛ توضیحات شما محفوظ است.",
    "knowledge_unavailable": "راهنمای نگارش محتوا موقتاً در دسترس نیست؛ به مدیر سامانه اطلاع دهید. اطلاعات ملک محفوظ است.",
    "unauthorized": "احراز هویت سرویس تولید محتوا انجام نشد؛ به مدیر سامانه اطلاع دهید.",
    "payment_required": "اعتبار سرویس تولید محتوا کافی نیست؛ به مدیر سامانه اطلاع دهید.",
    "rate_limited": "درخواست‌های تولید محتوا موقتاً به محدودیت رسیده‌اند؛ کمی بعد دوباره تلاش کنید.",
    "model_unavailable": "مدل تولید محتوا در حال حاضر در دسترس نیست.",
    "invalid_request": "درخواست تولید محتوا پذیرفته نشد؛ به مدیر سامانه اطلاع دهید.",
    "network_error": "ارتباط با سرویس هوش مصنوعی برقرار نشد.",
    "invalid_response": "پاسخ سرویس قابل پردازش نبود؛ لطفاً دوباره تلاش کنید.",
    "changed_facts": "پاسخ سرویس با مشخصات ملک مطابقت نداشت؛ لطفاً دوباره تلاش کنید.",
    "server_error": "سرویس تولید محتوا موقتاً دچار مشکل شده است؛ دوباره تلاش کنید.",
})

TRAINING_PATH = Path(__file__).resolve().parents[1] / "docs" / "content_creator_training.md"
RUNTIME_PATH = TRAINING_PATH.with_name("content_creator_runtime_v4.txt")


@lru_cache(maxsize=1)
def load_training() -> str:
    """Compiled private runtime instructions, cached for this process.

    Failed reads are not cached, so fixing a missing file permits a retry.
    Deployments updating the guide must restart the worker to refresh its cache.
    """
    try:
        text = RUNTIME_PATH.read_text(encoding="utf-8-sig").strip()
    except (OSError, UnicodeError):
        logging.getLogger(__name__).error("content_training category=knowledge_unavailable")
        raise ai_provider.AIError("knowledge_unavailable") from None
    if not text:
        raise ai_provider.AIError("knowledge_unavailable")
    return text


def advantages_text(selected: dict | set | list | tuple | None, other: str = "") -> str:
    """Render selected stable ids, with a compatibility path for old sessions."""
    lines: list[str] = []
    selected = selected or {}
    if isinstance(selected, dict) and any(isinstance(key, int) for key in selected):
        # Sessions created by the old grouped UI used {group_id: {item_index}}.
        for gid, (title, items) in enumerate(ARCHITECTURE_GROUPS, start=1):
            for idx in sorted(selected.get(gid) or set()):
                if 0 <= idx < len(items):
                    lines.append(f"{title}: {items[idx]}")
    chosen_ids = ({key for key in selected if isinstance(key, str)}
                  if isinstance(selected, dict) else set(selected))
    for advantage_id, label in ADVANTAGES:
        if advantage_id in chosen_ids:
            lines.append(label)
    if other and other.strip():
        lines.append("سایر مزیت‌ها: " + other.strip())
    return "\n".join(lines)


def build_messages(raw_text: str, advantages: str | None = None, *, previous: str = "", correction: str = "") -> list[dict]:
    from core.content_runtime import build_messages as build
    return build(raw_text, advantages, previous=previous, correction=correction)


def numeric_facts(text: str) -> set[str]:
    """Normalize digit scripts/group separators, never infer or convert values."""
    normalized = text.translate(str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789"))
    normalized = re.sub(r'[\u064b-\u065f]', '', normalized)
    normalized = normalized.replace('\u200c', ' ')
    normalized = re.sub(r'شش\s*دانگ', '6 دانگ', normalized)
    for word, digit in {'یک':'1', 'دو':'2', 'سه':'3', 'چهار':'4', 'پنج':'5', 'شش':'6'}.items():
        normalized = re.sub(r'(?<!\w)' + word + r'(?=خوابه|اتاقه)', digit, normalized)
    facts = {value.replace(",", "").replace("٬", "").replace("٫", ".")
             for value in re.findall(r"\d+(?:[.,٬٫]\d+)*", normalized)}
    # Persian writers may spell common counts/floors. Preserve their numerical
    # meaning while accepting دو اتاق / ۲ اتاق and طبقه سوم / طبقه ۳.
    words = {"یک": "1", "دو": "2", "سه": "3", "چهار": "4", "پنج": "5", "شش": "6",
             "هفت": "7", "هشت": "8", "نه": "9", "ده": "10", "اول": "1", "دوم": "2",
             "سوم": "3", "چهارم": "4", "پنجم": "5", "ششم": "6", "همکف": "0",
             "نخست": "1", "هفتم": "7", "هشتم": "8", "نهم": "9", "دهم": "10"}
    words.update({word + 'ین': number for word, number in list(words.items())
                  if word in {'اول', 'دوم', 'سوم', 'چهارم', 'پنجم', 'ششم', 'هفتم', 'هشتم', 'نهم', 'دهم'}})
    for match in re.finditer(r"(?<!\w)(?:" + "|".join(words) + r")(?!\w)", normalized):
        before, after = normalized[:match.start()], normalized[match.end():]
        if match.group() == 'یک' and re.match(r'\s*اتاق(?:\s*خواب)?\s*مستر', after):
            continue  # Existence of a master is checked as an amenity, not total rooms.
        if (re.match(r"\s*(?:اتاق|خواب|طبقه|سال|متر|پارکینگ|میلیارد|میلیون|دانگ)", after)
                or re.search(r"(?:طبقه|اتاق|خواب|سن بنا|متراژ)\s*[:：]?\s*$", before)):
            facts.add(words[match.group()])
    return facts


def validate_generated(text: str, source: str) -> None:
    from core.content_runtime import validate_generated as validate
    validate(text, source)


async def generate(raw_text: str, *, advantages: str | None = None,
                   timeout: float = ai_provider.DEFAULT_TIMEOUT, previous: str = "", correction: str = "") -> dict:
    from core.content_runtime import generate as run
    return await run(raw_text, advantages=advantages, timeout=timeout, previous=previous, correction=correction)


async def analyze(raw_text: str, *, timeout: float = ai_provider.DEFAULT_TIMEOUT) -> dict:
    from core.content_analysis import analyze as run
    return await run(raw_text, timeout=timeout)


def split_message(text: str, limit: int = 3500) -> list[str]:
    text = text or ""
    if len(text) <= limit:
        return [text] if text else []
    chunks: list[str] = []
    current = ""
    for line in text.splitlines(keepends=True):
        while len(line) > limit:
            if current:
                chunks.append(current)
                current = ""
            chunks.append(line[:limit])
            line = line[limit:]
        if len(current) + len(line) > limit:
            chunks.append(current)
            current = line
        else:
            current += line
    if current:
        chunks.append(current)
    return chunks

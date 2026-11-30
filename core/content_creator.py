"""Content-creator orchestration for the management «محتواساز» tool.

The selectable advantages are deliberately flat.  Their ids are part of the
flow contract; button labels may change without changing stored session data
or the prompt sent to the provider.
"""
from __future__ import annotations

import asyncio
import logging
import time

from core import ai_provider

# Keep this order stable: it is the order shown to the admin.  The ids, not the
# Persian labels, are stored in a content session.
ADVANTAGES: list[tuple[str, str]] = [
    ("reception_large_uniform", "پذیرایی بزرگ، یکدست و قابل چیدمان"),
    ("reception_separated_private", "پذیرایی تفکیک‌شده از حال خصوصی"),
    ("private_public_separation", "تفکیک کامل فضای خصوصی و عمومی"),
    ("ceiling_high", "ارتفاع سقف بالاتر از معمول"),
    ("terrace_large_arrangeable", "تراس بزرگ و قابل چیدمان"),
    ("kitchen_facing_terrace", "آشپزخانه رو به تراس"),
    ("kitchen_cold_warm", "آشپزخانه سرد و گرم (دو آشپزخانه)"),
    ("bedrooms_large_functional", "اتاق‌خواب‌های بزرگ و کاربردی"),
    ("parents_master_bedroom", "اتاق‌خواب مستر والدین"),
    ("all_bedrooms_master", "تمام اتاق‌خواب‌ها مستر"),
    ("staircase_large_well_built", "راه‌پله بزرگ و خوش‌ساخت"),
    ("elevator_entry_filter", "فضای فیلتر مناسب بین آسانسور و درِ واحد"),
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

SYSTEM_PROMPT = (
    "تو دستیار حرفه‌ای تولید محتوای املاک در تبریز هستی. متن خام ارسالی مالک/مشاور را تحلیل کن و فقط "
    "مزیت‌های معماریِ قابل استنباط از همان متن را استخراج کن. هیچ ویژگی، قیمت، متراژ، منطقه، امکانات یا "
    "شماره تماسِ تأییدنشده‌ای نساز و حدس نزن. وجود یک واژه به‌تنهایی برای تأیید یک مزیت کافی نیست؛ "
    "موارد مبهم را به‌عنوان مزیت قطعی گزارش نکن. یک مزیت را در چند گروه تکرار نکن. اگر هیچ مزیتی قابل "
    "تشخیص نبود، صریح بنویس «مزیت معماری قابل تشخیص نبود».\n\n"
    "خروجی دقیقاً دو بخش داشته باشد:\n"
    "۱) تحلیل خلاصهٔ مزیت‌های معماری در چهار گروه: پذیرایی و فضای نشیمن؛ آشپزخانه و تراس؛ اتاق‌خواب‌ها؛ ورودی و دسترسی "
    "(فقط مزیت‌های تأییدشده یا واضح از متن).\n"
    "۲) یک متن تبلیغاتی فارسی صمیمی، جذاب، حرفه‌ای و غیرکلیشه‌ای، مناسب بازار املاک تبریز و آماده برای "
    "انتشار در اینستاگرام، بدون اغراق و بدون تکرار بی‌مورد مشخصات. قیمت، متراژ، منطقه، امکانات و شماره "
    "تماس فقط اگر در متن ورودی بودند ذکر شوند."
)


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


def build_messages(raw_text: str, advantages: str | None = None) -> list[dict]:
    user = raw_text or ""
    if advantages:
        user += "\n\nمزیت‌های تأییدشده توسط کاربر:\n" + advantages
    return [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": user},
    ]


async def generate(raw_text: str, *, advantages: str | None = None,
                   timeout: float = ai_provider.DEFAULT_TIMEOUT) -> dict:
    messages = build_messages(raw_text, advantages)
    started = time.monotonic()
    try:
        # urllib is synchronous, so keep it off the bot event loop.  The
        # provider owns the real socket timeout; waiting for this worker to
        # finish also prevents a retry from overlapping a timed-out request.
        text = await asyncio.to_thread(ai_provider.chat_completion, messages, timeout=timeout)
        if not isinstance(text, str) or not text.strip():
            return {"ok": False, "error_code": "invalid_response",
                    "latency_ms": int((time.monotonic() - started) * 1000)}
        return {"ok": True, "text": text.strip(),
                "latency_ms": int((time.monotonic() - started) * 1000)}
    except asyncio.TimeoutError:
        logging.getLogger(__name__).warning("content generation timed out")
        return {"ok": False, "error_code": "timeout",
                "latency_ms": int((time.monotonic() - started) * 1000)}
    except ai_provider.AIError as exc:
        return {"ok": False, "error_code": exc.code, "http_status": exc.http_status,
                "latency_ms": int((time.monotonic() - started) * 1000)}
    except Exception:
        logging.getLogger(__name__).exception("content generation failed")
        return {"ok": False, "error_code": "unexpected",
                "latency_ms": int((time.monotonic() - started) * 1000)}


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

"""Read public listing descriptions from the same Share source as the caption path."""

from concurrent.futures import ThreadPoolExecutor, as_completed
import logging
import re

from bot.share_api import fetch_share_template_result

_MAX_CONCURRENCY = 4
_CODE_RE = re.compile(r"^[0-9]{3,32}$")
_DIGIT_TRANSLATION = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
_DIGITS = "0-9۰-۹٠-٩"
_PHONE_RE = re.compile(
    rf"(?<![{_DIGITS}])(?:(?:\+?98|0098)[\s-]*)?"
    rf"(?:0?9(?:[\s-]*[{_DIGITS}]){{9}}|0[1-8](?:[\s-]*[{_DIGITS}]){{8,9}})"
    rf"(?![{_DIGITS}])"
)
_CONTACT_LINE_RE = re.compile(
    r"تماس|مشاور|موبایل|تلفن|شماره\s*(?:تماس|موبایل|تلفن)|آگهی\s*دهنده"
    r"|(?:^|\s)مالک(?:\s|[:：]|$)",
    re.IGNORECASE,
)
_STATUS_LABELS = {
    "available": "موجود",
    "available_redacted": "موجود؛ اطلاعات تماس حذف شده",
    "no_description": "بدون توضیح",
    "fetch_error": "خطا در دریافت",
}
_LOGGER = logging.getLogger(__name__)


def normalize_code(value: object) -> str:
    return str(value or "").strip().translate(_DIGIT_TRANSLATION)


def _public_description(template: str) -> tuple[str | None, bool]:
    lines = []
    redacted = False
    for line in template.splitlines():
        if _CONTACT_LINE_RE.search(line):
            redacted = True
            continue
        safe_line, count = _PHONE_RE.subn("", line)
        redacted = redacted or count > 0
        lines.append(safe_line)
    if not redacted:
        return template, False
    cleaned = "\n".join(lines).strip()
    return cleaned or None, True


def fetch_descriptions(codes: list[str]) -> dict[str, dict[str, str | None]]:
    """Fetch only the requested codes, with bounded parallelism and per-call timeouts."""
    normalized_codes = list(dict.fromkeys(normalize_code(code) for code in codes))
    results: dict[str, dict[str, str | None]] = {}
    pending = []

    for code in normalized_codes:
        if not _CODE_RE.fullmatch(code):
            results[code] = _entry(None, "fetch_error")
        else:
            pending.append(code)

    if pending:
        with ThreadPoolExecutor(max_workers=_MAX_CONCURRENCY) as executor:
            futures = {
                executor.submit(
                    fetch_share_template_result,
                    code,
                    False,
                    None,
                    cache_result=False,
                ): code
                for code in pending
            }
            for future in as_completed(futures):
                requested_code = futures[future]
                try:
                    result = future.result()
                except Exception:
                    _LOGGER.error("Share description lookup failed for property code %s", requested_code)
                    results[requested_code] = _entry(None, "fetch_error")
                    continue
                if not isinstance(result, dict) or normalize_code(result.get("code")) != requested_code:
                    results[requested_code] = _entry(None, "fetch_error")
                    continue
                status = result.get("status")
                template = result.get("template")
                if status != "available" or not isinstance(template, str) or not template:
                    normalized_status = status if status in {"no_description", "fetch_error"} else "fetch_error"
                    results[requested_code] = _entry(None, normalized_status)
                    continue
                description, redacted = _public_description(template)
                normalized_status = "available_redacted" if redacted else "available"
                results[requested_code] = _entry(description, normalized_status)

    return results


def _entry(description: str | None, status: str) -> dict[str, str | None]:
    return {
        "description": description,
        "description_status": status,
        "description_status_label": _STATUS_LABELS[status],
    }


def add_description_fields(property_data: dict, description: dict[str, str | None]) -> dict:
    """Copy a public property row and attach its source text and read status."""
    return {**property_data, **description}

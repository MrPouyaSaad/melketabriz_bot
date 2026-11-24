"""Durable, tenant-scoped scheduled publishing to verified Bale destinations.

The service deliberately owns a separate destination and delivery model from
the private reporter pipeline. It uses the existing Bale client and the same
property formatter used by the bot, but it never starts polling and never
reads ``ReporterRecipient`` rows.
"""
from __future__ import annotations

import asyncio
import json
import re
import secrets
import uuid
from dataclasses import asdict
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Callable
from urllib.parse import parse_qs, urlsplit
from zoneinfo import ZoneInfo
from baleRobot import APIError, NetworkError, ServerError, TooManyRequests

from sqlalchemy import and_, or_, select, update

from .bale import default_client_factory
from .db import session_scope
from .feature_flags import feature_states
from .models import (
    BaleBotIdentity,
    BotSearchLink,
    Owner,
    PublishingDelivery,
    PublishingDestination,
    PublishingJob,
    Subscription,
    Tenant,
    utcnow,
)
from .security import decrypt_token
from .settings import PUBLISHING_DRY_RUN
from . import property_selection


TIMEZONE_NAME = "Asia/Tehran"
TIMEZONE = ZoneInfo(TIMEZONE_NAME)
MAX_PROPERTIES = 100
MAX_DESTINATIONS = 20
MAX_MESSAGE_LENGTH = 3900
MAX_INTRO_LENGTH = 2000
MAX_CONCLUSION_LENGTH = 2000
MAX_DELIVERY_ATTEMPTS = 3
MIN_PROPERTY_SPACING_SECONDS = 2
MAX_CAMPAIGN_SPACING_SECONDS = 86_400
DELIVERY_LEASE_SECONDS = 120
JOB_LEASE_SECONDS = 300
RETRY_DELAYS = (30, 120)
SCHEDULE_TYPES = {"one_time", "daily", "weekly"}
JOB_STATUSES = {"draft", "scheduled", "paused", "running", "completed", "partial_failure", "cancelled"}


class PublishingError(ValueError):
    """A user-visible validation or authorization failure."""


class ListingNoLongerAvailable(PublishingError):
    """Fresh exact-code lookup found no currently published advertisement."""


class PropertySourceUnavailable(RuntimeError):
    """The property source was temporarily unavailable before any Bale send."""


def _utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _load_json(value: str | None, default: Any) -> Any:
    try:
        parsed = json.loads(value or "")
        return parsed
    except (TypeError, ValueError):
        return default


def _local_datetime(value: str, *, field: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError) as exc:
        raise PublishingError(f"{field} معتبر نیست") from exc
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(TIMEZONE).replace(tzinfo=None)
    return parsed.replace(tzinfo=TIMEZONE)


def _valid_local_time(value: str) -> str:
    if not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", str(value or "")):
        raise PublishingError("ساعت باید با قالب ساعت تهران، مانند ۱۸:۳۰، وارد شود")
    return str(value)


def _validated_interval(value: Any) -> int:
    try:
        seconds = int(value or 0)
    except (TypeError, ValueError):
        raise PublishingError("فاصله بین آگهی‌ها معتبر نیست") from None
    if seconds < 0 or seconds > MAX_CAMPAIGN_SPACING_SECONDS:
        raise PublishingError("فاصله باید بین صفر تا ۲۴ ساعت باشد")
    return seconds


def _next_recurring_at(schedule_type: str, local_time: str, weekdays: list[int], *, after: datetime) -> datetime:
    local_after = _utc(after).astimezone(TIMEZONE)
    hour, minute = (int(part) for part in local_time.split(":"))
    candidate_date = local_after.date()
    if schedule_type == "daily":
        candidate = datetime.combine(candidate_date, time(hour, minute), TIMEZONE)
        if candidate <= local_after:
            candidate += timedelta(days=1)
        return candidate.astimezone(timezone.utc)
    if schedule_type != "weekly" or not weekdays:
        raise PublishingError("برای برنامه هفتگی حداقل یک روز انتخاب کنید")
    for offset in range(8):
        candidate_date = local_after.date() + timedelta(days=offset)
        if candidate_date.weekday() not in weekdays:
            continue
        candidate = datetime.combine(candidate_date, time(hour, minute), TIMEZONE)
        if candidate > local_after:
            return candidate.astimezone(timezone.utc)
    raise PublishingError("زمان برنامه هفتگی معتبر نیست")


def calculate_next_run(payload: dict[str, Any], *, now: datetime | None = None) -> datetime:
    now = _utc(now or utcnow())
    schedule_type = str(payload.get("schedule_type") or "one_time")
    if schedule_type not in SCHEDULE_TYPES:
        raise PublishingError("نوع زمان‌بندی معتبر نیست")
    if schedule_type == "one_time":
        return _local_datetime(str(payload.get("scheduled_at") or ""), field="زمان اجرا").astimezone(timezone.utc)
    local_time = _valid_local_time(str(payload.get("local_time") or ""))
    weekdays = sorted({int(day) for day in (payload.get("weekdays") or [])})
    if any(day < 0 or day > 6 for day in weekdays):
        raise PublishingError("روزهای هفته معتبر نیستند")
    return _next_recurring_at(schedule_type, local_time, weekdays, after=now)


def _selection_property_dict(item: Any) -> dict[str, Any]:
    value = asdict(item) if hasattr(item, "__dataclass_fields__") else dict(item)
    # The existing formatter consumes the adapter's names. These aliases keep
    # the persisted selection compact while preserving its source values.
    return {
        **value,
        "code": str(value.get("code") or ""),
        "area": value.get("area_name") or value.get("area"),
        "space": value.get("area"),
        "price_per_meter": value.get("price_per_square_meter"),
        "full_link": value.get("advertisement_url"),
        "is_rental": bool(value.get("deposit") is not None or value.get("rent") is not None),
    }


def select_for_publishing(bot_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    """Resolve the existing selection engine once and persist its snapshot."""
    mode = str(payload.get("mode") or "codes")
    if mode == "link":
        mode = "saved"
    requested_limit = payload.get("limit")
    limit = MAX_PROPERTIES if requested_limit is None else int(requested_limit)
    if not 1 <= limit <= MAX_PROPERTIES:
        raise PublishingError(f"تعداد انتخاب باید بین ۱ و {MAX_PROPERTIES} باشد")
    short_id = None
    if mode == "saved":
        short_id = _publishing_link_id(bot_id, str(payload.get("saved_link") or ""))
    if mode == "codes":
        requested = property_selection.link_cache._normalized_codes(payload.get("codes") or [])
        if len(requested) > MAX_PROPERTIES:
            raise PublishingError(f"حداکثر {MAX_PROPERTIES} کد در یک برنامه مجاز است")
        result = property_selection.select_codes(
            bot_id, requested, page=1, page_size=MAX_PROPERTIES, include_details=True,
            force_refresh=bool(payload.get("force_refresh")),
        )
        pages = [result]
    elif mode in {"filters", "saved"}:
        filters = _validated_publishing_filters(payload.get("filters") or {}) if mode == "filters" else None
        pages = []
        seen: set[str] = set()
        selected = []
        # The existing adapter defines both page size and the maximum page.
        # Preserve its deterministic source sort; never silently take page one.
        for page in range(1, property_selection.MAX_FILTER_PAGES + 1):
            if mode == "filters":
                result = property_selection.select_filters(
                    bot_id, filters, page=page, page_size=24, include_details=True)
            else:
                result = property_selection.select_saved_link(
                    bot_id, short_id, page=page, page_size=24, include_details=True)
            pages.append(result)
            if any(issue.reason not in {"invalid_code"} for issue in result.errors):
                raise PublishingError("منبع آگهی‌ها در دسترس نیست؛ پیش‌نمایش کامل تولید نشد")
            for item in result.properties:
                if item.code and item.code not in seen:
                    seen.add(item.code)
                    selected.append(item)
            if len(selected) > limit or not result.has_more:
                break
        else:
            if result.has_more:
                raise PublishingError("سقف صفحه‌های جستجو رسید؛ انتخاب کامل و قابل اتکا نیست")
        if len(selected) > limit and requested_limit is None:
            raise PublishingError(f"بیش از {MAX_PROPERTIES} نتیجه وجود دارد؛ تعداد و ترتیب انتخاب را صریح تعیین کنید")
        selected = selected[:limit]
    else:
        raise PublishingError("روش انتخاب آگهی معتبر نیست")
    if mode == "codes" and any(issue.reason != "invalid_code" for issue in result.errors):
        raise PublishingError("منبع آگهی‌ها در دسترس نیست؛ پیش‌نمایش کامل تولید نشد")
    properties = [_selection_property_dict(item) for item in (result.properties if mode == "codes" else selected)]
    if not properties:
        raise PublishingError("حداقل یک آگهی موجود برای انتشار لازم است")
    return {
        "mode": mode,
        "request": {key: payload.get(key) for key in ("mode", "codes", "filters", "saved_link", "limit") if key in payload},
        "ordered_property_codes": [item["code"] for item in properties],
        "selected_count": len(properties),
        "more_matches": bool(mode != "codes" and (len(seen) > limit or result.has_more)),
        "snapshot_at": utcnow().isoformat(),
        "source_link_id": short_id,
        "requested_codes": list(result.requested_codes),
        "missing_codes": list(result.missing_codes),
        "invalid_codes": list(result.invalid_codes),
        "properties": properties,
        "freshness": result.freshness,
        "source": result.source,
    }


def _validated_publishing_filters(value: Any) -> dict[str, Any]:
    """Reject silent/misleading filter values before the shared search mapper."""
    if not isinstance(value, dict) or set(value) - property_selection._FILTER_KEYS:
        raise PublishingError("فیلتر جستجو معتبر نیست")
    if value.get("trade") not in {None, "", "خرید", "رهن و اجاره"}:
        raise PublishingError("نوع معامله پشتیبانی نمی‌شود")
    if value.get("ptype") not in {None, "", "any", "آپارتمان", "خانه", "مغازه"}:
        raise PublishingError("نوع ملک پشتیبانی نمی‌شود")
    for key in ("elevator", "parking", "warehouse", "installation", "luxury", "ocasion", "urgent"):
        if value.get(key) not in (None, True):
            raise PublishingError(f"حالت «ندارد» برای {key} در منبع جستجو پشتیبانی نمی‌شود")
    for key, allowed in (("deed_types", {"sixdong"}),
                         ("construct_types", {"complex", "personal", "tower"})):
        values = value.get(key) or []
        if not isinstance(values, list) or any(item not in allowed for item in values):
            raise PublishingError(f"مقدار {key} در منبع جستجو پشتیبانی نمی‌شود")
    for low, high in (("price_min", "price_max"), ("space_min", "space_max"),
                      ("rooms_min", "rooms_max"), ("floor_min", "floor_max"),
                      ("total_floors_min", "total_floors_max"), ("units_min", "units_max")):
        for key in (low, high):
            if value.get(key) is not None and (not isinstance(value[key], int) or isinstance(value[key], bool) or value[key] <= 0):
                raise PublishingError(f"مقدار {key} باید عدد مثبت باشد")
        if value.get(low) is not None and value.get(high) is not None and value[low] > value[high]:
            raise PublishingError(f"بازهٔ {low}/{high} معتبر نیست")
    return value


def _publishing_link_id(bot_id: str, value: str) -> str:
    """Resolve only this bot's persisted deep link; never fetch an input URL."""
    from .management import bale_link
    text = value.strip()
    if text.startswith("https://"):
        parsed = urlsplit(text)
        if parsed.netloc.lower() != "ble.ir" or parsed.fragment or parsed.username or parsed.password:
            raise PublishingError("فقط لینک معتبر بله برای همین بات پذیرفته می‌شود")
        query = parse_qs(parsed.query, strict_parsing=True)
        if set(query) != {"start"} or len(query["start"]) != 1:
            raise PublishingError("لینک باید فقط پارامتر start معتبر داشته باشد")
        short_id = query["start"][0]
        username = parsed.path.strip("/")
        if not username or "/" in username:
            raise PublishingError("مسیر لینک بله معتبر نیست")
    elif "://" not in text and "/" not in text and "?" not in text:
        # Existing internal API accepted opaque IDs; keep old jobs editable.
        short_id, username = text, None
    else:
        raise PublishingError("لینک بله معتبر وارد کنید")
    with session_scope() as db:
        tenant = db.scalar(select(Tenant).where(Tenant.bot_id == bot_id))
        identity = db.scalar(select(BaleBotIdentity).where(BaleBotIdentity.tenant_id == tenant.id)) if tenant else None
        if not identity or (username is not None and username.lower() != identity.username.lower()):
            raise PublishingError("لینک متعلق به بات انتخاب‌شده نیست")
        try:
            bale_link(identity.username, short_id)
        except ValueError:
            raise PublishingError("شناسهٔ لینک معتبر نیست") from None
        row = db.scalar(select(BotSearchLink).where(BotSearchLink.bot_id == bot_id,
                                                     BotSearchLink.short_id == short_id))
        if row is None or not row.is_active:
            raise PublishingError("لینک ذخیره‌شده فعال یا متعلق به این بات نیست")
        if row.expires_at and (row.expires_at if row.expires_at.tzinfo else row.expires_at.replace(tzinfo=timezone.utc)) <= utcnow():
            raise PublishingError("اعتبار لینک ذخیره‌شده تمام شده است")
    return short_id


def _chunks(text: str) -> list[str]:
    value = str(text or "").strip()
    if not value:
        return []
    return [value[index:index + MAX_MESSAGE_LENGTH] for index in range(0, len(value), MAX_MESSAGE_LENGTH)]


def _format_property(item: dict[str, Any]) -> str:
    # Keep one presentation boundary for bot and scheduled publishing.
    from bot.formatting import format_property_local
    return format_property_local(item)


def preview_sequence(selection: dict[str, Any], intro: str = "", conclusion: str = "") -> list[dict[str, Any]]:
    sequence: list[dict[str, Any]] = []
    position = 1
    for kind, code, text in (
        ("intro", None, intro),
        *[("property", str(item.get("code") or ""), _format_property(item))
          for item in selection.get("properties", [])],
        ("conclusion", None, conclusion),
    ):
        for chunk in _chunks(text):
            sequence.append({"position": position, "kind": kind, "code": code, "text": chunk})
            position += 1
    return sequence


def validate_copy(intro: str, conclusion: str) -> tuple[str, str]:
    intro, conclusion = str(intro or "").strip(), str(conclusion or "").strip()
    if len(intro) > MAX_INTRO_LENGTH or len(conclusion) > MAX_CONCLUSION_LENGTH:
        raise PublishingError("متن آغاز یا پایان طولانی‌تر از حد مجاز است")
    return intro, conclusion


def subscription_active(db, tenant_id_or_bot_id: int | str) -> bool:
    query = select(Subscription).where(Subscription.status == "active")
    if isinstance(tenant_id_or_bot_id, int):
        query = query.where(Subscription.bot_id == select(Tenant.bot_id).where(Tenant.id == tenant_id_or_bot_id).scalar_subquery())
    else:
        query = query.where(Subscription.bot_id == str(tenant_id_or_bot_id))
    now = utcnow()
    for row in db.scalars(query.order_by(Subscription.id.desc())).all():
        start = _utc(row.starts_at) if row.starts_at else None
        end = _utc(row.ends_at) if row.ends_at else None
        if (start is None or start <= now) and (end is None or end > now):
            return True
    return False


def access_reason(db, tenant: Tenant, *, owner_id: int | None = None, job: PublishingJob | None = None) -> str | None:
    if tenant.bot_type != "advisor":
        return "فقط بات‌های مشاور می‌توانند انتشار انجام دهند"
    if tenant.status in {"suspended", "deleted", "disabled", "expired", "archived"}:
        return "انتشار برای بات غیرفعال یا تعلیق‌شده مجاز نیست"
    if not feature_states(db, tenant).get("scheduled_channel_publishing", False):
        return "قابلیت انتشار زمان‌بندی‌شده برای این بات فعال نیست"
    if owner_id is not None and tenant.owner_id != owner_id:
        return "مالکیت بات تغییر کرده است"
    if job is not None and job.owner_id is not None and tenant.owner_id != job.owner_id:
        return "مالکیت بات پس از زمان‌بندی تغییر کرده است"
    if job is not None and db.scalar(select(PublishingDelivery.id).where(
            PublishingDelivery.job_id == job.id, PublishingDelivery.uncertain.is_(True)).limit(1)):
        return "حداقل یک تحویل نتیجهٔ نامشخص دارد؛ ابتدا گزارش را بررسی و برای جلوگیری از تکرار، برنامهٔ جدید بسازید"
    creator_bale_id = str(getattr(job, "created_by_bale_id", "") or "") if job is not None else ""
    if creator_bale_id:
        from .management_access import Actor, permissions
        if "publishing.create" not in permissions(db, tenant, Actor(bale_id=creator_bale_id)):
            return "دسترسی مدیر سازنده لغو شده؛ برنامه برای بررسی مالک متوقف شد"
    if tenant.owner_id:
        owner = db.get(Owner, tenant.owner_id)
        if not owner or not owner.is_active:
            return "مالک بات فعال نیست"
    if not subscription_active(db, tenant.bot_id):
        return "اشتراک فعال برای انتشار وجود ندارد"
    if not tenant.token_ciphertext:
        return "توکن بات برای اجرای انتشار ثبت نشده است"
    return None


def _destination_ids(job: PublishingJob) -> list[int]:
    values = _load_json(job.destination_ids_json, [])
    return [int(value) for value in values if str(value).isdigit()]


def destination_access_reason(db, destination: PublishingDestination, tenant: Tenant) -> str | None:
    if destination.tenant_id != tenant.id:
        return "مقصد متعلق به این بات نیست"
    if destination.destination_type not in {"group", "channel"}:
        return "مقصد باید گروه یا کانال عمومی باشد"
    if not destination.enabled or destination.verification_status != "verified" or not destination.can_post:
        return "مقصد تأییدشده یا مجوز ارسال ندارد"
    from .models import PublishingDestinationProof
    proof = db.get(PublishingDestinationProof, destination.id)
    if not proof or proof.tenant_owner_id != tenant.owner_id:
        return "اثبات کنترل مقصد لازم است؛ مقصد قدیمی را دوباره متصل کنید"
    return None


def _payload_sequence(job: PublishingJob) -> list[dict[str, Any]]:
    return preview_sequence(_load_json(job.selection_json, {}), job.intro_text, job.conclusion_text)


def _add_run_deliveries(db, job: PublishingJob, *, run_key: str) -> None:
    selection = _load_json(job.selection_json, {})
    properties = selection.get("properties", [])
    spacing = max(MIN_PROPERTY_SPACING_SECONDS, min(MAX_CAMPAIGN_SPACING_SECONDS,
                                                    int(getattr(job, "interval_seconds", 0) or 0)))
    base_at = _utc(job.next_run_at or utcnow())
    entries: list[dict[str, Any]] = []
    if job.intro_text.strip():
        entries.append({"position": 0, "kind": "intro", "code": None, "text": job.intro_text,
                        "offset": 0})
    for index, item in enumerate(properties):
        entries.append({"position": index + 1, "kind": "property", "code": str(item.get("code") or ""),
                        "text": _format_property(item), "offset": index * spacing})
    if job.conclusion_text.strip():
        entries.append({"position": len(properties) + 1, "kind": "conclusion", "code": None,
                        "text": job.conclusion_text, "offset": max(0, len(properties) - 1) * spacing})
    for destination_id in _destination_ids(job):
        for item in entries:
            db.add(PublishingDelivery(
                job_id=job.id, destination_id=destination_id, run_key=run_key,
                sequence=int(item["position"]), message_kind=item["kind"],
                property_code=item.get("code"), payload_text=item["text"],
                status="pending", text_delivery_status="pending",
                next_attempt_at=base_at + timedelta(seconds=int(item["offset"])),
                publication_id=f"{job.id}:{run_key}:{destination_id}:{item['position']}",
                idempotency_key=f"publish:{job.id}:{run_key}:{destination_id}:{item['position']}",
            ))
    job.last_run_key = run_key


def create_job(db, tenant: Tenant, actor_id: int, payload: dict[str, Any], selection: dict[str, Any],
               *, creator_bale_id: str = "") -> PublishingJob:
    intro, conclusion = validate_copy(payload.get("intro_text", ""), payload.get("conclusion_text", ""))
    destinations = [int(value) for value in dict.fromkeys(payload.get("destination_ids") or []) if str(value).isdigit()]
    if not 1 <= len(destinations) <= MAX_DESTINATIONS:
        raise PublishingError("حداقل یک و حداکثر ۲۰ مقصد عمومی انتخاب کنید")
    for key in destinations:
        destination = db.get(PublishingDestination, key)
        if not destination:
            raise PublishingError("مقصد پیدا نشد")
        if reason := destination_access_reason(db, destination, tenant):
            raise PublishingError(reason)
    schedule_type = str(payload.get("schedule_type") or "one_time")
    interval_seconds = _validated_interval(payload.get("interval_seconds"))
    status = str(payload.get("status") or "scheduled")
    if status not in {"draft", "scheduled"}:
        raise PublishingError("وضعیت اولیهٔ برنامه معتبر نیست")
    try:
        next_run = calculate_next_run(payload)
    except PublishingError:
        if status != "draft":
            raise
        next_run = None
    if status == "scheduled" and next_run <= utcnow():
        raise PublishingError("زمان اجرا باید در آینده باشد")
    job = PublishingJob(
        tenant_id=tenant.id, owner_id=tenant.owner_id, created_by=actor_id,
        created_by_bale_id=str(creator_bale_id or ""),
        status=status, schedule_type=schedule_type, timezone_name=TIMEZONE_NAME,
        interval_seconds=interval_seconds,
        delivery_format=2,
        local_time=str(payload.get("local_time") or "00:00"),
        weekdays_json=_json(sorted({int(day) for day in (payload.get("weekdays") or [])})),
        scheduled_at_utc=next_run if schedule_type == "one_time" else None,
        next_run_at=next_run if status == "scheduled" else None, intro_text=intro, conclusion_text=conclusion,
        selection_json=_json(selection), destination_ids_json=_json(destinations),
    )
    db.add(job)
    db.flush()
    _add_run_deliveries(db, job, run_key=f"run-{uuid.uuid4().hex}")
    db.flush()
    return job


def job_view(db, job: PublishingJob) -> dict[str, Any]:
    selection = _load_json(job.selection_json, {})
    destination_count = len(_destination_ids(job))
    scheduled_local = None
    if job.scheduled_at_utc:
        scheduled_value = _utc(job.scheduled_at_utc).astimezone(TIMEZONE)
        scheduled_local = scheduled_value.strftime("%Y-%m-%dT%H:%M")
    return {
        "id": job.id, "bot_id": db.get(Tenant, job.tenant_id).bot_id if db.get(Tenant, job.tenant_id) else "",
        "status": job.status, "schedule_type": job.schedule_type, "timezone": TIMEZONE_NAME,
        "local_time": job.local_time, "weekdays": _load_json(job.weekdays_json, []),
        "scheduled_at": job.scheduled_at_utc.isoformat() if job.scheduled_at_utc else None,
        "scheduled_at_local": scheduled_local,
        "next_run_at": job.next_run_at.isoformat() if job.next_run_at else None,
        "version": job.version, "run_count": job.run_count, "last_run_status": job.last_run_status,
        "interval_seconds": int(getattr(job, "interval_seconds", 0) or 0),
        "delivery_format": int(getattr(job, "delivery_format", 1) or 1),
        "intro_text": job.intro_text, "conclusion_text": job.conclusion_text,
        "destination_count": destination_count, "property_count": len(selection.get("properties", [])),
        "destination_ids": _destination_ids(job),
        "missing_codes": selection.get("missing_codes", []) + selection.get("invalid_codes", []),
        "last_error": job.last_error or "",
    }


def _claim_due_jobs(now: datetime, limit: int, bot_ids: set[str] | None = None) -> list[tuple[int, str]]:
    claimed: list[tuple[int, str]] = []
    with session_scope() as db:
        query = select(PublishingJob).where(
            PublishingJob.status == "scheduled", PublishingJob.next_run_at.is_not(None), PublishingJob.next_run_at <= now,
        )
        if bot_ids is not None:
            query = query.where(PublishingJob.tenant_id.in_(select(Tenant.id).where(Tenant.bot_id.in_(bot_ids))))
        candidates = db.scalars(query.order_by(PublishingJob.next_run_at).limit(limit)).all()
        for job in candidates:
            token = secrets.token_hex(24)
            result = db.execute(update(PublishingJob).where(
                PublishingJob.id == job.id, PublishingJob.status == "scheduled",
                or_(PublishingJob.lease_expires_at.is_(None), PublishingJob.lease_expires_at <= now),
            ).values(status="running", lease_token=token,
                     lease_expires_at=now + timedelta(seconds=JOB_LEASE_SECONDS), updated_at=now))
            if result.rowcount == 1:
                claimed.append((job.id, token))
    return claimed


def recover_stale_claims(now: datetime | None = None, *, bot_ids: set[str] | None = None) -> int:
    """Convert abandoned sends to ``uncertain`` instead of replaying them."""
    now = _utc(now or utcnow())
    with session_scope() as db:
        query = select(PublishingJob).where(
            PublishingJob.status == "running", PublishingJob.lease_expires_at < now,
        )
        if bot_ids is not None:
            query = query.where(PublishingJob.tenant_id.in_(select(Tenant.id).where(Tenant.bot_id.in_(bot_ids))))
        stale = db.scalars(query).all()
        count = 0
        for job in stale:
            stale_deliveries = db.scalars(select(PublishingDelivery).where(
                PublishingDelivery.job_id == job.id,
                PublishingDelivery.status == "sending",
                PublishingDelivery.lease_expires_at < now,
            )).all()
            for delivery in stale_deliveries:
                delivery.status, delivery.error = "uncertain", "worker_restart_outcome_unknown"
                delivery.error_type, delivery.uncertain = "worker_crash_outcome_unknown", True
                delivery.text_delivery_status = "uncertain"
                delivery.delivery_completed_at = now
                delivery.lease_token = delivery.lease_expires_at = None
                _finish_attempt(delivery, "uncertain", _load_json(delivery.bale_message_ids_json, []), delivery.error, now)
            # An abandoned in-flight upload has an unknowable remote outcome.
            # Stop the campaign for human review instead of continuing a series
            # whose first publication may already have reached the destination.
            job.status = "paused" if stale_deliveries else "partial_failure" if job.schedule_type == "one_time" else "scheduled"
            job.last_error = "یک پیام هنگام توقف worker در وضعیت نامشخص ماند؛ برای جلوگیری از ارسال تکراری دوباره ارسال نشد"
            if job.schedule_type != "one_time":
                job.next_run_at = now
            job.lease_token = None
            job.lease_expires_at = None
            job.version += 1
            count += 1
        return count


def _claim_delivery(db, job: PublishingJob, now: datetime) -> tuple[PublishingDelivery, PublishingDestination] | None:
    candidates = db.scalars(select(PublishingDelivery).where(
        PublishingDelivery.job_id == job.id,
        or_(PublishingDelivery.status.in_(["pending", "failed"]),
            and_(PublishingDelivery.status == "partial",
                 PublishingDelivery.media_delivery_status == "sent",
                 PublishingDelivery.text_delivery_status == "pending")),
        PublishingDelivery.attempts < MAX_DELIVERY_ATTEMPTS,
        or_(PublishingDelivery.next_attempt_at.is_(None), PublishingDelivery.next_attempt_at <= now),
    ).order_by(PublishingDelivery.run_key, PublishingDelivery.sequence).limit(8)).all()
    for row in candidates:
        token = secrets.token_hex(24)
        claimed = db.execute(update(PublishingDelivery).where(
            PublishingDelivery.id == row.id,
            or_(PublishingDelivery.status.in_(["pending", "failed"]),
                and_(PublishingDelivery.status == "partial",
                     PublishingDelivery.media_delivery_status == "sent",
                     PublishingDelivery.text_delivery_status == "pending")),
            PublishingDelivery.attempts < MAX_DELIVERY_ATTEMPTS,
        ).values(status="sending", attempts=PublishingDelivery.attempts + 1,
                 lease_token=token, lease_expires_at=now + timedelta(seconds=DELIVERY_LEASE_SECONDS), updated_at=now))
        if claimed.rowcount == 1:
            row.status, row.lease_token = "sending", token
            row.attempts += 1
            destination = db.get(PublishingDestination, row.destination_id)
            return row, destination
    return None


def _mark_delivery_success(delivery_id: int, token: str, result: Any, now: datetime) -> None:
    with session_scope() as db:
        row = db.get(PublishingDelivery, delivery_id)
        if row and row.status == "sending" and row.lease_token == token:
            row.status, row.lease_token, row.lease_expires_at = "sent", None, None
            row.sent_at, row.error = now, None
            row.bale_message_id = str(getattr(result, "message_id", None) or getattr(result, "id", "")) or None
            row.bale_message_ids_json = _json([row.bale_message_id] if row.bale_message_id else [])
            row.text_delivery_status = "sent"
            row.delivery_completed_at = now
            _finish_attempt(row, "sent", _load_json(row.bale_message_ids_json, []), None, now)


def _mark_delivery_error(delivery_id: int, token: str, error: str, now: datetime) -> None:
    with session_scope() as db:
        row = db.get(PublishingDelivery, delivery_id)
        if row and row.status == "sending" and row.lease_token == token:
            row.status = "partial" if row.media_delivery_status == "sent" else "failed"
            row.lease_token, row.lease_expires_at = None, None
            row.error = error[:240]
            row.error_type = "provider_rejected_or_local_error"
            row.uncertain = False
            if row.media_delivery_status == "sent":
                row.text_delivery_status = "pending"
            delay = RETRY_DELAYS[min(max(row.attempts - 1, 0), len(RETRY_DELAYS) - 1)]
            row.next_attempt_at = now + timedelta(seconds=delay) if row.attempts < MAX_DELIVERY_ATTEMPTS else None
            _finish_attempt(row, row.status, [], error, now)


def _mark_delivery_uncertain(delivery_id: int, token: str, error: str, now: datetime) -> None:
    with session_scope() as db:
        row = db.get(PublishingDelivery, delivery_id)
        if row and row.status == "sending" and row.lease_token == token:
            row.status, row.lease_token, row.lease_expires_at = "uncertain", None, None
            row.error = error[:240]
            row.error_type = "provider_outcome_unknown"
            row.uncertain = True
            row.next_attempt_at = None
            _finish_attempt(row, "uncertain", _load_json(row.bale_message_ids_json, []), error, now)
            job = db.get(PublishingJob, row.job_id)
            if job and job.status == "running":
                job.status = "paused"
                job.last_error = "یک تحویل نتیجهٔ نامشخص دارد؛ برای جلوگیری از ارسال بعدی، بررسی انسانی لازم است"
                job.version += 1
                job.lease_token = job.lease_expires_at = None


def _finish_attempt(row: PublishingDelivery, status: str, message_ids: list[str], error: str | None,
                    now: datetime) -> None:
    history = _load_json(row.attempt_history_json, [])
    if history and history[-1].get("id") == row.attempt_id:
        history[-1].update({"status": status, "message_ids": message_ids,
                            "error_type": row.error_type, "error": (error or "")[:240],
                            "completed_at": now.isoformat()})
        row.attempt_history_json = _json(history[-10:])


def _mark_property_delivery_result(delivery_id: int, token: str, result: Any, now: datetime) -> None:
    media_ids = list(getattr(result, "media_message_ids", ()) or ())
    text_ids = list(getattr(result, "text_message_ids", ()) or ())
    message_ids = list(getattr(result, "message_ids", ()) or ())
    result_status = str(getattr(result, "status", "uncertain"))
    with session_scope() as db:
        row = db.get(PublishingDelivery, delivery_id)
        if not row or row.status != "sending" or row.lease_token != token:
            return
        row.media_message_ids_json = _json(media_ids)
        row.bale_message_ids_json = _json(message_ids)
        photo_count = int(getattr(result, "photo_count", 0) or 0)
        row.media_delivery_status = "sent" if media_ids else "not_applicable" if result_status == "sent" and photo_count == 0 else "pending"
        row.caption_message_id = (text_ids[0] if getattr(result, "followup_text", "") and text_ids
                                  else (media_ids or text_ids or [None])[0])
        content = str(getattr(result, "content_text", "") or "")
        if content:
            row.payload_text = content
        row.attempt_id = row.attempt_id or uuid.uuid4().hex
        row.delivery_completed_at = now if result_status == "sent" else None
        row.lease_token = None
        row.lease_expires_at = None
        row.error = str(getattr(result, "error", "") or "")[:240] or None
        if result_status == "sent":
            row.status = "sent"
            row.text_delivery_status = "sent"
            row.bale_message_id = str(message_ids[0]) if message_ids else None
            row.error_type, row.uncertain = None, False
            _finish_attempt(row, "sent", message_ids, None, now)
        elif result_status == "uncertain":
            row.status, row.text_delivery_status = "uncertain", "uncertain"
            row.error_type, row.uncertain = "provider_outcome_unknown", True
            row.next_attempt_at = None
            _finish_attempt(row, "uncertain", message_ids, row.error, now)
            job = db.get(PublishingJob, row.job_id)
            if job and job.status == "running":
                job.status = "paused"
                job.last_error = "یک آلبوم یا پیام نتیجهٔ نامشخص دارد؛ ادامهٔ کمپین نیازمند بازبینی است"
                job.version += 1
                job.lease_token = job.lease_expires_at = None
        elif media_ids and not bool(getattr(result, "text_complete", True)):
            # Album acceptance is durable. A known text rejection may retry
            # only the companion component; the album is never resent.
            row.status, row.text_delivery_status = "partial", "pending"
            row.companion_text = str(getattr(result, "followup_text", "") or "")
            row.media_delivery_status = "sent"
            row.error_type, row.uncertain = "companion_text_rejected", False
            delay = RETRY_DELAYS[min(max(row.attempts - 1, 0), len(RETRY_DELAYS) - 1)]
            row.next_attempt_at = now + timedelta(seconds=delay) if row.attempts < MAX_DELIVERY_ATTEMPTS else None
            _finish_attempt(row, "partial", message_ids, row.error, now)
        else:
            row.status, row.text_delivery_status = "failed", "failed"
            row.error_type, row.uncertain = "provider_rejected", False
            delay = RETRY_DELAYS[min(max(row.attempts - 1, 0), len(RETRY_DELAYS) - 1)]
            row.next_attempt_at = now + timedelta(seconds=delay) if row.attempts < MAX_DELIVERY_ATTEMPTS else None
            _finish_attempt(row, "failed", message_ids, row.error, now)


def _mark_companion_success(delivery_id: int, token: str, result: Any, now: datetime) -> None:
    ids = [str(getattr(result, "message_id", None) or getattr(result, "id", ""))]
    ids = [value for value in ids if value]
    with session_scope() as db:
        row = db.get(PublishingDelivery, delivery_id)
        if row and row.status == "sending" and row.lease_token == token:
            stored = _load_json(row.bale_message_ids_json, [])
            row.bale_message_ids_json = _json(list(dict.fromkeys([*stored, *ids])))
            row.bale_message_id = row.bale_message_id or (ids[0] if ids else None)
            row.text_delivery_status = "sent"
            row.status, row.lease_token, row.lease_expires_at = "sent", None, None
            row.sent_at = row.delivery_completed_at = now
            row.error = row.error_type = None
            row.uncertain = False
            _finish_attempt(row, "sent", _load_json(row.bale_message_ids_json, []), None, now)


def _ensure_recurring_run(db, job: PublishingJob) -> None:
    if job.schedule_type == "one_time" or not job.last_run_key:
        return
    active = db.scalar(select(PublishingDelivery.id).where(
        PublishingDelivery.job_id == job.id, PublishingDelivery.run_key == job.last_run_key,
        PublishingDelivery.status.in_(["pending", "sending", "failed", "partial"]),
    ))
    if active is None and job.run_count > 0:
        _add_run_deliveries(db, job, run_key=f"run-{uuid.uuid4().hex}")


def _finish_job(job_id: int, lease_token: str, now: datetime) -> None:
    with session_scope() as db:
        job = db.get(PublishingJob, job_id)
        if not job or job.status != "running" or job.lease_token != lease_token:
            return
        deliveries = db.scalars(select(PublishingDelivery).where(
            PublishingDelivery.job_id == job.id, PublishingDelivery.run_key == job.last_run_key,
        )).all()
        statuses = {row.status for row in deliveries}
        if "pending" in statuses or "sending" in statuses or (statuses & {"failed", "partial"} and any(row.attempts < MAX_DELIVERY_ATTEMPTS for row in deliveries)):
            retry_at = min((row.next_attempt_at for row in deliveries
                            if row.status == "pending" and row.next_attempt_at
                            or row.status in {"failed", "partial"} and row.attempts < MAX_DELIVERY_ATTEMPTS
                            and row.next_attempt_at), default=None)
            job.status, job.next_run_at = "scheduled", retry_at or (now + timedelta(seconds=MIN_PROPERTY_SPACING_SECONDS))
            job.lease_token, job.lease_expires_at = None, None
            return
        failed = bool(statuses & {"failed", "uncertain", "skipped", "partial"})
        job.last_run_status = "partial_failure" if failed else "completed"
        job.run_count += 1
        job.last_error = "برخی پیام‌ها ارسال نشدند یا نتیجه ارسال نامشخص است" if failed else None
        if job.schedule_type == "one_time":
            job.status = "partial_failure" if failed else "completed"
            job.next_run_at = None
        else:
            job.status = "scheduled"
            job.next_run_at = _next_recurring_at(job.schedule_type, job.local_time,
                [int(item) for item in _load_json(job.weekdays_json, [])], after=now)
        job.lease_token, job.lease_expires_at = None, None
        job.version += 1


async def _send_fresh_property(client: Any, bot_id: str, code: str | None, chat_id: str) -> Any:
    """Re-select one current ad, then send it through the ordinary shared sender."""
    if not code:
        raise ListingNoLongerAvailable("missing_property_code")
    selected = await asyncio.to_thread(property_selection.select_codes, bot_id, [code],
        page=1, page_size=1, include_details=True, force_refresh=True)
    if selected.errors:
        reasons = {str(item.reason or "") for item in selected.errors}
        if "source_unavailable" in reasons:
            raise PropertySourceUnavailable("property_source_temporarily_unavailable")
        raise ListingNoLongerAvailable("listing_not_publishable")
    if not selected.properties:
        if code in selected.missing_codes:
            raise ListingNoLongerAvailable("listing_no_longer_published")
        raise PropertySourceUnavailable("property_source_temporarily_unavailable")
    from dataclasses import asdict
    fresh = _selection_property_dict(asdict(selected.properties[0]))
    if str(fresh.get("code") or "") != str(code):
        raise ListingNoLongerAvailable("source_property_identity_mismatch")
    fresh["__source_config"] = property_selection.delivery_source(bot_id)
    from bot.send import send_property
    result = await send_property(fresh, chat_id, client=client, refresh_gallery=True)
    if getattr(result, "status", "") == "unavailable":
        raise RuntimeError("shared_property_sender_unavailable")
    return result


def _mark_delivery_skipped(delivery_id: int, token: str, reason: str, now: datetime) -> None:
    with session_scope() as db:
        row = db.get(PublishingDelivery, delivery_id)
        if row and row.status == "sending" and row.lease_token == token:
            row.status, row.lease_token, row.lease_expires_at = "skipped", None, None
            row.error, row.error_type = reason[:240], "source_listing_unavailable"
            row.uncertain, row.next_attempt_at = False, None
            row.delivery_completed_at = now
            _finish_attempt(row, "skipped", [], reason, now)


def _defer_campaign_followups(job_id: int, run_key: str, destination_id: int,
                              sequence: int, now: datetime) -> None:
    """Do not burst a delayed campaign merely because several slots are overdue."""
    not_before = now + timedelta(seconds=MIN_PROPERTY_SPACING_SECONDS)
    with session_scope() as db:
        following = db.scalars(select(PublishingDelivery).where(
            PublishingDelivery.job_id == job_id,
            PublishingDelivery.run_key == run_key,
            PublishingDelivery.destination_id == destination_id,
            PublishingDelivery.sequence > sequence,
            PublishingDelivery.status == "pending",
        )).all()
        for row in following:
            if row.next_attempt_at is None or _utc(row.next_attempt_at) < not_before:
                row.next_attempt_at = not_before


async def process_due_jobs(*, now: datetime | None = None, limit: int = 4,
                           bot_ids: set[str] | None = None,
                           client_factory: Callable[[str], Any] = default_client_factory) -> int:
    """Process a bounded number of jobs; safe to call from the existing worker loop."""
    now = _utc(now or utcnow())
    recover_stale_claims(now, bot_ids=bot_ids)
    claimed = _claim_due_jobs(now, max(1, min(limit, 10)), bot_ids=bot_ids)
    processed = 0
    for job_id, lease_token in claimed:
        client = None
        try:
            with session_scope() as db:
                job = db.get(PublishingJob, job_id)
                tenant = db.get(Tenant, job.tenant_id) if job else None
                reason = access_reason(db, tenant, job=job) if job and tenant else "job not found"
                if reason:
                    if job and job.lease_token == lease_token:
                        job.status, job.last_error = "paused", reason
                        job.lease_token, job.lease_expires_at = None, None
                    continue
                if PUBLISHING_DRY_RUN:
                    if job and job.lease_token == lease_token:
                        job.status = "paused"
                        job.last_error = "publishing dry-run is enabled; no Bale delivery was attempted"
                        job.lease_token, job.lease_expires_at = None, None
                    continue
                _ensure_recurring_run(db, job)
                token = decrypt_token(tenant.token_ciphertext)
                destination_ids = _destination_ids(job)
                if not destination_ids:
                    job.status, job.last_error = "partial_failure", "مقصدی برای انتشار باقی نمانده است"
                    job.lease_token, job.lease_expires_at = None, None
                    continue
            client = client_factory(token)
            # Revalidate before any ledger row is claimed. No test messages,
            # no second scheduler, no retry of uncertain delivery outcomes.
            from .destinations import refresh_before_delivery
            preflight_limit = asyncio.Semaphore(3)
            async def preflight(destination_id):
                async with preflight_limit:
                    return await refresh_before_delivery(destination_id, client_factory=client_factory)
            ready = all(await asyncio.gather(*(preflight(key) for key in destination_ids)))
            if not ready:
                with session_scope() as db:
                    job = db.get(PublishingJob, job_id)
                    if job and job.lease_token == lease_token:
                        job.status, job.last_error = "paused", "بررسی مجدد مقصد ناموفق بود؛ مجوز یا ارتباط را بررسی کنید"
                        job.lease_token, job.lease_expires_at = None, None
                continue
            while True:
                with session_scope() as db:
                    job = db.get(PublishingJob, job_id)
                    if not job or job.status != "running" or job.lease_token != lease_token:
                        break
                    delivery_target = _claim_delivery(db, job, now)
                    if not delivery_target:
                        break
                    delivery, destination = delivery_target
                    tenant = db.get(Tenant, job.tenant_id)
                    reason = access_reason(db, tenant, job=job) if tenant else "job not found"
                    destination_reason = destination_access_reason(db, destination, tenant) if destination and tenant else "destination not found"
                    if reason or destination_reason:
                        _mark_delivery_error(delivery.id, delivery.lease_token, (reason or destination_reason or "destination unavailable"), now)
                        continue
                    delivery_id, delivery_token, chat_id, body = delivery.id, delivery.lease_token, destination.bale_chat_id, delivery.payload_text
                    run_key, destination_id, sequence = delivery.run_key, delivery.destination_id, delivery.sequence
                    delivery_kind, property_code = delivery.message_kind, delivery.property_code
                    companion_only = (delivery.media_delivery_status == "sent"
                                      and delivery.text_delivery_status == "pending")
                    companion_text = delivery.companion_text
                    delivery_format = int(getattr(job, "delivery_format", 1) or 1)
                    job_bot_id = tenant.bot_id
                    delivery_started_at = now
                    delivery.attempt_id = uuid.uuid4().hex
                    delivery.delivery_started_at = delivery_started_at
                    history = _load_json(delivery.attempt_history_json, [])
                    history.append({"id": delivery.attempt_id, "started_at": delivery_started_at.isoformat(),
                                    "status": "sending", "message_ids": []})
                    delivery.attempt_history_json = _json(history[-10:])
                try:
                    if companion_only:
                        result = await client.send_message(chat_id, companion_text)
                    elif delivery_format >= 2 and delivery_kind == "property":
                        result = await _send_fresh_property(client, job_bot_id, property_code, chat_id)
                    else:
                        result = await client.send_message(chat_id, body)
                except asyncio.CancelledError:
                    _mark_delivery_uncertain(delivery_id, delivery_token, "delivery_cancelled_outcome_unknown", now)
                    raise
                except ListingNoLongerAvailable as exc:
                    _mark_delivery_skipped(delivery_id, delivery_token, str(exc), now)
                except PropertySourceUnavailable as exc:
                    _mark_delivery_error(delivery_id, delivery_token, str(exc), now)
                except TooManyRequests as exc:
                    _mark_delivery_error(delivery_id, delivery_token, f"rate_limited:{exc.retry_after}", now)
                except APIError as exc:
                    if (exc.error_code or 0) >= 500:
                        _mark_delivery_uncertain(delivery_id, delivery_token, "provider_5xx_outcome_unknown_no_replay", now)
                    else:
                        _mark_delivery_error(delivery_id, delivery_token, f"provider_rejected:{exc.error_code}", now)
                except (TimeoutError, NetworkError, ServerError):
                    _mark_delivery_uncertain(delivery_id, delivery_token, "provider_outcome_unknown_no_automatic_replay", now)
                except Exception as exc:
                    _mark_delivery_uncertain(delivery_id, delivery_token, f"unclassified_provider_outcome:{type(exc).__name__}", now)
                else:
                    if companion_only:
                        _mark_companion_success(delivery_id, delivery_token, result, now)
                    elif delivery_format >= 2 and delivery_kind == "property":
                        _mark_property_delivery_result(delivery_id, delivery_token, result, now)
                        if getattr(result, "status", "") == "sent" or getattr(result, "media_message_ids", ()):
                            _defer_campaign_followups(job_id, run_key, destination_id, sequence, now)
                    else:
                        _mark_delivery_success(delivery_id, delivery_token, result, now)
            _finish_job(job_id, lease_token, now)
            processed += 1
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            with session_scope() as db:
                job = db.get(PublishingJob, job_id)
                if job and job.status == "running" and job.lease_token == lease_token:
                    job.status = "partial_failure" if job.schedule_type == "one_time" else "scheduled"
                    job.last_error = f"اجرای انتشار با خطا متوقف شد: {type(exc).__name__}: {exc}"[:500]
                    job.lease_token, job.lease_expires_at = None, None
            processed += 1
        finally:
            if client is not None:
                try:
                    await client.aclose()
                except Exception:
                    pass
    return processed


async def verify_destination(token: str, chat_id: str, expected_type: str,
                             client_factory: Callable[[str], Any] = default_client_factory) -> dict[str, Any]:
    """Verify chat identity, bot membership and effective posting permission."""
    if expected_type not in {"group", "channel"}:
        raise PublishingError("نوع مقصد باید گروه یا کانال باشد")
    chat_id = str(chat_id or "").strip()
    if not chat_id or len(chat_id) > 100:
        raise PublishingError("شناسه مقصد معتبر نیست")
    client = None
    try:
        client = client_factory(token)
        identity = await client.get_me()
        chat = await client.get_chat(chat_id)
        chat_type = str(getattr(chat, "type", "") or "").lower()
        allowed_types = {"channel"} if expected_type == "channel" else {"group", "supergroup"}
        if chat_type not in allowed_types:
            raise PublishingError("نوع مقصد با انتخاب شما یکسان نیست")
        member = await client.get_chat_member(chat_id, int(identity.id))
        status = str(getattr(member, "status", "") or "").lower()
        if status not in {"administrator", "creator"}:
            raise PublishingError("بات در مقصد عضو مدیر نیست")
        permission_name = "can_post_messages" if expected_type == "channel" else "can_send_messages"
        permission = getattr(member, permission_name, None)
        if permission is not True and status != "creator":
            raise PublishingError("بات مجوز واقعی ارسال پیام در این مقصد را ندارد")
        return {
            "display_name": str(getattr(chat, "title", "") or getattr(chat, "first_name", "") or chat_id)[:240],
            "username": str(getattr(chat, "username", "") or "")[:160],
            "destination_type": expected_type,
            "bale_chat_id": chat_id,
            "verification_method": "bot_chat_membership_and_post_permission",
            "verification_status": "awaiting_proof",
        }
    except PublishingError:
        raise
    except Exception as exc:
        raise PublishingError(f"بررسی مقصد در بله ناموفق بود: {type(exc).__name__}") from exc
    finally:
        if client is not None:
            try:
                await client.aclose()
            except Exception:
                pass


def job_sequence(job_id: int) -> dict[str, Any]:
    with session_scope() as db:
        job = db.get(PublishingJob, job_id)
        if not job:
            raise PublishingError("job پیدا نشد")
        deliveries = db.scalars(select(PublishingDelivery).where(
            PublishingDelivery.job_id == job.id).order_by(PublishingDelivery.created_at, PublishingDelivery.sequence)).all()
        ledger = [{"id": row.id, "run_key": row.run_key, "publication_id": row.publication_id,
                   "destination_id": row.destination_id, "sequence": row.sequence,
                   "property_code": row.property_code, "kind": row.message_kind, "status": row.status,
                   "attempt_id": row.attempt_id, "message_ids": _load_json(row.bale_message_ids_json, []),
                   "attempts": _load_json(row.attempt_history_json, []),
                   "media_message_ids": _load_json(row.media_message_ids_json, []),
                   "caption_message_id": row.caption_message_id, "text_status": row.text_delivery_status,
                   "started_at": row.delivery_started_at.isoformat() if row.delivery_started_at else None,
                   "completed_at": row.delivery_completed_at.isoformat() if row.delivery_completed_at else None,
                   "error_type": row.error_type, "uncertain": bool(row.uncertain)} for row in deliveries]
        return {"job": job_view(db, job), "selection": _load_json(job.selection_json, {}),
                "sequence": _payload_sequence(job), "deliveries": ledger}

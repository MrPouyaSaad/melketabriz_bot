"""Registry and persisted per-tenant feature overrides.

Adding a future feature requires one registry entry and, when it has a Bale
entry point, its action/callback binding. This module does not implement it.
"""
from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from .db import session_scope
from .models import Tenant, TenantFeature


@dataclass(frozen=True)
class Feature:
    key: str
    title: str
    group: str
    description: str
    default: bool = False
    available: bool = False
    menu_actions: tuple[str, ...] = ()
    callback_prefixes: tuple[str, ...] = ()


FEATURES: tuple[Feature, ...] = (
    Feature("assistant_sharing", "اشتراک‌گذاری دستیار", "رشد", "لینک معرفی و اشتراک‌گذاری دستیار", True, True,
            ("menu_share_assistant",), ()),
    Feature("property_comparison", "مقایسهٔ دو ملک", "آگهی‌ها", "مقایسهٔ دو آگهی", False, True,
            (), ("comparison_",)),
    Feature("property_pdf", "کاتالوگ PDF", "آگهی‌ها", "کاتالوگ فارسی آگهی‌های منتخب", False, True,
            (), ("catalog_",)),
    Feature("property_favorites", "علاقه‌مندی‌ها", "آگهی‌ها", "ذخیرهٔ ملک‌های پسندیده"),
    Feature("property_alerts", "هشدار ملک", "آگهی‌ها", "اعلان ملک‌های تازه"),
    Feature("scheduled_channel_publishing", "انتشار زمان‌بندی‌شده", "انتشار", "انتشار در کانال در زمان مقرر"),
    Feature("property_analytics", "تحلیل ملک", "تحلیل و محتوا", "آمار و تحلیل آگهی"),
    Feature("property_qr", "کد QR ملک", "تحلیل و محتوا", "کد اشتراک‌گذاری آگهی"),
    Feature("story_builder", "ساخت استوری", "تحلیل و محتوا", "ساخت استوری از آگهی", True, True,
            ("menu_story",), ("story_",)),
    Feature("golden_property_scoring", "امتیازدهی ملک طلایی", "تحلیل و محتوا", "رادار قابل توضیح فایل‌های طلایی", False, True),
)
FEATURE_BY_KEY = {feature.key: feature for feature in FEATURES}


def feature_states(db: Session, tenant: Tenant) -> dict[str, bool]:
    states = {item.key: item.default for item in FEATURES}
    for row in db.scalars(select(TenantFeature).where(TenantFeature.tenant_id == tenant.id)):
        if row.feature_key in states:
            states[row.feature_key] = row.enabled
    return states


def set_feature(db: Session, tenant: Tenant, key: str, enabled: bool, actor_id: int) -> bool:
    if key not in FEATURE_BY_KEY:
        raise ValueError("unknown feature")
    row = db.scalar(select(TenantFeature).where(
        TenantFeature.tenant_id == tenant.id, TenantFeature.feature_key == key
    ))
    old = row.enabled if row else FEATURE_BY_KEY[key].default
    if old == enabled:
        return False
    if row is None:
        row = TenantFeature(tenant_id=tenant.id, feature_key=key, enabled=enabled, updated_by=actor_id)
        db.add(row)
    else:
        row.enabled = enabled
        row.updated_by = actor_id
    return True


def enabled_for_bot(bot_id: str, key: str) -> bool:
    feature = FEATURE_BY_KEY[key]
    with session_scope() as db:
        tenant = db.scalar(select(Tenant).where(Tenant.bot_id == bot_id))
        return feature_states(db, tenant)[key] if tenant else feature.default


def action_feature(action: str) -> str | None:
    return next((feature.key for feature in FEATURES if action in feature.menu_actions), None)


def callback_feature(data: str) -> str | None:
    return next((feature.key for feature in FEATURES
                 if any(data.startswith(prefix) for prefix in feature.callback_prefixes)), None)

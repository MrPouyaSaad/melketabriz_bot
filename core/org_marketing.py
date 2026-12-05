"""Evidence-backed campaign planning. No publishing or external integrations."""
from datetime import date
from statistics import median
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from core.content_property import Property
from core.content_style import title_for


COUNTS = ("views", "reach", "interactions", "saves", "shares")


class ContentObservation(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    content_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,100}$")
    format: Literal["story", "carousel", "post", "reel"]
    topic: str = Field(min_length=1, max_length=100)
    campaign: str | None = Field(default=None, min_length=1, max_length=100)
    views: int | None = Field(default=None, ge=0, le=10**12, strict=True)
    reach: int | None = Field(default=None, ge=0, le=10**12, strict=True)
    interactions: int | None = Field(default=None, ge=0, le=10**12, strict=True)
    saves: int | None = Field(default=None, ge=0, le=10**12, strict=True)
    shares: int | None = Field(default=None, ge=0, le=10**12, strict=True)


class MarketingSnapshot(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    source: Literal["metricool"]
    source_reference: str = Field(min_length=1, max_length=200)
    start: date
    end: date
    items: list[ContentObservation] = Field(min_length=1, max_length=200)


def _group(rows):
    comparable = [row for row in rows if row.reach and row.interactions is not None]
    reach = sum(row.reach for row in comparable)
    return {"samples": len(rows), "comparable_samples": len(comparable),
            "observed": {key: sum(getattr(row, key) is not None for row in rows) for key in COUNTS},
            "totals": {key: sum(getattr(row, key) for row in rows) if all(
                getattr(row, key) is not None for row in rows) else None for key in COUNTS},
            "engagement_per_100_reached": round(100 * sum(row.interactions for row in comparable) / reach, 2)
            if reach else None,
            "comparable_content_ids": [row.content_id for row in comparable]}


def analyze(snapshot):
    rows = snapshot.items
    if snapshot.end < snapshot.start or len({(row.format, row.content_id) for row in rows}) != len(rows):
        raise ValueError("Invalid window or duplicate format/content identifier")
    formats, topics, campaigns, signals, content = {}, {}, {}, [], []
    for kind in sorted({row.format for row in rows}):
        members = [row for row in rows if row.format == kind]
        formats[kind] = _group(members)
        topics[kind] = {label: _group([row for row in members if row.topic == label])
                        for label in sorted({row.topic for row in members})}
        campaigns[kind] = {label: _group([row for row in members if row.campaign == label])
                           for label in sorted({row.campaign for row in members if row.campaign})}
        rates = [100 * row.interactions / row.reach for row in members if row.reach and row.interactions is not None]
        baseline = median(rates) if len(rates) >= 3 else None
        for row in members:
            rate = 100 * row.interactions / row.reach if row.reach and row.interactions is not None else None
            performance = "insufficient_data"
            if rate is not None and baseline is not None:
                performance = "above_median" if rate > baseline else "below_median" if rate < baseline else "median"
            content.append({**row.model_dump(), "engagement_per_100_reached": round(rate, 2) if rate is not None else None,
                            "format_median": round(baseline, 2) if baseline is not None else None,
                            "performance": performance})
        peers = sorted(((label, data) for label, data in topics[kind].items()
                        if data["samples"] >= 2 and data["samples"] == data["comparable_samples"]),
                       key=lambda pair: (pair[1]["engagement_per_100_reached"], pair[0]))
        if len(peers) < 2 or peers[0][1]["engagement_per_100_reached"] == peers[-1][1]["engagement_per_100_reached"]:
            continue
        low, high = peers[0], peers[-1]
        signals.append({"id": f"{kind}-engagement", "format": kind, "test_topic": high[0],
                        "weaker_peer": low[0], "test_evidence": high[1], "peer_evidence": low[1],
                        "reason": "Higher within-format engagement per 100 reached in the observed window; test, not a market-demand claim."})
    return {"source": snapshot.source, "source_reference": snapshot.source_reference,
            "start": snapshot.start.isoformat(), "end": snapshot.end.isoformat(),
            "formats": formats, "topics": topics, "campaigns": campaigns, "signals": signals,
            "content": content}


def content_proposal(listing):
    specs = listing["specifications"]
    facts = tuple((label, str(specs[key])) for key, label in (
        ("ptype", "نوع معامله و ملک"), ("space", "متراژ"), ("area", "منطقه"),
        ("rooms", "تعداد اتاق"), ("price", "قیمت"), ("amenities", "امکانات صریح"),
    ) if key in specs and specs[key] not in (None, ""))
    facts = tuple((label, value + (" تومان" if label == "قیمت" else " مترمربع" if label == "متراژ" else ""))
                  for label, value in facts)
    heading = title_for(Property(facts, (), ()))
    summary = " | ".join(f"{label}: {value}" for label, value in facts)
    code = listing["code"]
    images = specs.get("images") or []
    cta = f"برای جزئیات و هماهنگی بازدید، کد {code} را به ملک تبریز اعلام کنید."
    highlight = " | ".join(f"{label}: {value}" for label, value in facts if label in {"منطقه", "متراژ", "قیمت"})
    slides = [heading, *(f"{label}: {value}" for label, value in facts), cta]
    return {"code": code, "source": listing["source"], "queried_at": listing["queried_at"],
            "brand": "ملک تبریز", "assets": images, "asset_status": "available" if images else "missing",
            "visual_direction": "چیدمان راست‌به‌چپ، نشان موجود ملک تبریز، تصویر واقعی فایل و نوشتهٔ خوانا.",
            "story": [heading, highlight or summary, cta], "carousel": slides,
            "reel": {"hook": heading, "overlay": highlight or summary, "end_card": cta},
            "video_scenario": ["نمای واقعی فایل از تصاویر منبع", "نمای جزئیات تأییدشده", "کارت پایانی کد فایل"],
            "caption": f"{heading}\n{summary}\n{cta}", "cta": cta, "status": "draft"}

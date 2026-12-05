"""Persistent, fenced schedule slots for the executive worker."""
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError

from core.org_core import ExecutiveCycle


TEHRAN = ZoneInfo("Asia/Tehran")
LEASE = 300


class Schedule(BaseModel):
    model_config = ConfigDict(extra="forbid")
    daily_at: time | None = None
    weekly_at: time | None = None
    weekly_weekday: int = Field(default=0, ge=0, le=6)
    lookback_days: int = Field(default=0, ge=0, le=7)
    area: str | None = Field(default=None, max_length=100)
    max_budget: int | None = Field(default=None, ge=1, le=10**18)


def enqueue_due(schedule, now, sessions):
    today = now.astimezone(TEHRAN).date()
    for offset in range(schedule.lookback_days, -1, -1):
        day = today - timedelta(days=offset)
        for kind, slot in (("daily", schedule.daily_at),
                           ("weekly", schedule.weekly_at if day.weekday() == schedule.weekly_weekday else None)):
            if slot is None:
                continue
            due = datetime.combine(day, slot, TEHRAN).timestamp()
            if due > now.timestamp():
                continue
            key = f"{kind}:{day.isoformat()}"
            try:
                with sessions() as db:
                    if db.get(ExecutiveCycle, key) is None:
                        db.add(ExecutiveCycle(key=key, next_at=due, config={
                            "day": day.isoformat(), "kind": kind, "area": schedule.area,
                            "max_budget": schedule.max_budget,
                            "deadline": datetime.combine(day + timedelta(days=1), time(12), TEHRAN).isoformat(),
                        }))
            except IntegrityError:
                with sessions() as db:
                    if db.get(ExecutiveCycle, key) is None:
                        raise


def claim(sessions, now):
    eligible = (
        ExecutiveCycle.status.in_(("queued", "waiting", "failed"))
        & (ExecutiveCycle.next_at <= now)
    ) | ((ExecutiveCycle.status == "processing") & (ExecutiveCycle.lease_until <= now))
    with sessions() as db:
        row = db.scalar(select(ExecutiveCycle).where(eligible)
                        .order_by(ExecutiveCycle.next_at, ExecutiveCycle.key).limit(1))
        if row is None:
            return None
        key, fence = row.key, row.fence + 1
        config, run_id = dict(row.config), row.run_id
        won = db.execute(update(ExecutiveCycle).where(
            ExecutiveCycle.key == key, ExecutiveCycle.fence == fence - 1, eligible,
        ).values(status="processing", fence=fence, lease_until=now + LEASE))
        return (key, fence, config, run_id) if won.rowcount == 1 else None


def checkpoint(sessions, key, fence, **fields):
    with sessions() as db:
        matched = db.execute(update(ExecutiveCycle).where(
            ExecutiveCycle.key == key, ExecutiveCycle.fence == fence,
            ExecutiveCycle.status == "processing",
        ).values(**fields))
        return matched.rowcount == 1

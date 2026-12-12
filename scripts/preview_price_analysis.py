"""Local owner review for the price-analysis page. No production calls.

Run from the repository root. The app, auth and report handlers are the real
production code; only the external property provider and area list are
replaced with clearly labelled preview fixtures (``data_mode=preview``).
Credentials are written to .ui-work/price-analysis-access.json.
"""
from __future__ import annotations

import json
import math
import os
import secrets
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
WORK = ROOT / ".ui-work"
WORK.mkdir(exist_ok=True)
os.environ.update(
    DATABASE_URL=f"sqlite:///{(WORK / 'price-analysis-preview.db').as_posix()}",
    APP_BASE_URL="http://127.0.0.1:8093",
    APP_SECRET_KEY="isolated-price-analysis-preview-key",
    ADMIN_LOGIN_PATH="/login",
    BOT_MOCK_DATA="1",
)

from core.db import init_db, session_scope  # noqa: E402
from core.models import Owner, Tenant  # noqa: E402
from core.security import hash_password  # noqa: E402
from sqlalchemy import select  # noqa: E402

BOT_ID = "pa_advisor"
BAND_COUNTS = {
    "lt10": 8, "10-15": 22, "15-20": 31, "20-25": 27, "25-30": 21,
    "30-35": 16, "35-40": 12, "40-50": 14, "50-60": 8, "60-70": 5,
    "70-90": 6, "90-110": 3, "gte110": 2,
}
BAND_PRICE_BILLION = {
    "lt10": 7.5, "10-15": 12.5, "15-20": 17.5, "20-25": 22.5, "25-30": 27.5,
    "30-35": 32.5, "35-40": 37.5, "40-50": 45, "50-60": 55, "60-70": 65,
    "70-90": 80, "90-110": 100, "gte110": 130,
}


def _row(index: int, price: int | None, *, hide=False, published=True, day: int = 0) -> dict:
    return {
        "code": str(70000 + index),
        "title": f"آپارتمان نمایشی {index}",
        "propertyType": "آپارتمان",
        "buildingType": "مسکونی",
        "tradeType": "فروش",
        "totalPrice": price,
        "hidePrice": hide,
        "space": 80 + (index % 90),
        "isPublished": published,
        "updatedAt": (datetime.now(timezone.utc) - timedelta(days=day)).isoformat(),
        "city": "تبریز",
        "area": "ولیعصر" if index % 2 else "رشدیه",
        "inputs": {"space": 80 + (index % 90), "room_whole": 2},
        "details": [],
        "options": ["elevator", "parking"],
    }


def fixture_rows() -> list[dict]:
    rows: list[dict] = []
    index = 1
    for band_key, count in BAND_COUNTS.items():
        for _ in range(count):
            price = int(BAND_PRICE_BILLION[band_key] * 1_000_000_000)
            rows.append(_row(index, price, day=index % 90))
            index += 1
    for _ in range(9):
        rows.append(_row(index, 30_000_000_000, hide=True, day=index % 60))
        index += 1
    for _ in range(5):
        rows.append(_row(index, None, day=index % 30))
        index += 1
    for _ in range(2):
        rows.append(_row(index, 18_000_000_000, published=False, day=index % 45))
        index += 1
    # Duplicate rows: same code on a later page must count once.
    rows.append(dict(rows[0]))
    rows.append(dict(rows[5]))
    return rows


class PreviewProvider:
    """Same contract as MelkTabrizProvider.search_list_page, local data only."""

    is_fixture = True

    def __init__(self, rows: list[dict]):
        self.rows = rows
        self.calls = 0
        self.unique = len({row.get("code") for row in rows})

    def search_list_page(self, params: dict, source: dict | None = None) -> dict:
        self.calls += 1
        page = max(1, int(params.get("page") or 1))
        limit = max(1, min(int(params.get("limit") or 100), 100))
        start = (page - 1) * limit
        return {
            "status": True,
            "list": self.rows[start:start + limit],
            "pagination": {
                "has_more": start + limit < len(self.rows),
                "total_pages": math.ceil(len(self.rows) / limit),
                "total_count": self.unique,
            },
        }


def seed() -> str:
    init_db()
    password = secrets.token_urlsafe(18)
    (WORK / "price-analysis-access.json").write_text(
        json.dumps({"username": "price-preview", "password": password, "url": "http://127.0.0.1:8093/panel/price-analysis"},
                   ensure_ascii=False),
        encoding="utf-8")
    now = datetime.now(timezone.utc)
    with session_scope() as db:
        owner = db.scalar(select(Owner).where(Owner.username == "price-preview"))
        if owner is None:
            owner = Owner(username="price-preview", display_name="مدیر بازبینی", role="superadmin",
                          password_hash=hash_password(password))
            db.add(owner)
        else:
            owner.password_hash = hash_password(password)
            owner.role = "superadmin"
            owner.is_active = True
        db.flush()
        tenant = db.scalar(select(Tenant).where(Tenant.bot_id == BOT_ID))
        if tenant is None:
            tenant = Tenant(bot_id=BOT_ID, display_name="دستیار مهندس احمدی", bot_type="advisor",
                            environment="production", execution_mode="external", owner_id=owner.id,
                            config_json=json.dumps({"bot_type": "advisor", "environment": "production",
                                                    "execution_mode": "external", "advisor_name": "مهندس احمدی",
                                                    "connection_status": "verified"}),
                            last_seen_at=now)
            db.add(tenant)
        else:
            tenant.owner_id = owner.id
            tenant.environment = "production"
            tenant.bot_type = "advisor"
    return password


if __name__ == "__main__":
    seed()
    from core import price_analysis_service as service
    from apps.web import price_analysis_routes, main

    provider = PreviewProvider(fixture_rows())
    service.provider_for = lambda bot_id: provider
    price_analysis_routes.area_options_for_bot = lambda bot_id: {
        "areas": [{"id": "ui-area-1", "name": "ولیعصر"}, {"id": "ui-area-2", "name": "رشدیه"},
                  {"id": "ui-area-3", "name": "ائل‌گلی"}, {"id": "ui-area-4", "name": "باغمیشه"}],
        "cached": True, "stale": False, "last_valid_at": datetime.now(timezone.utc).isoformat(), "error": None,
    }
    import uvicorn
    uvicorn.run(main.app, host="127.0.0.1", port=8093)

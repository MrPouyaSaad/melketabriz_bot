"""Offline smoke for the one-time advisor activation link."""
from __future__ import annotations

import asyncio
import hashlib
import json
import secrets
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from starlette.requests import Request

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from apps.web import main as web
from core.bale import BotVerification
from core.db import init_db, session_scope
from core.models import BaleBotIdentity, Order, SalesActivationInvite, Subscription, Tenant
from sqlalchemy import select


async def run() -> None:
    init_db()
    raw = secrets.token_urlsafe(16)
    with session_scope() as db:
        order = Order(bot_id="test_sales_bot", status="paid", base_amount=1, final_amount=1, snapshot_json=json.dumps({"name": "Activation Smoke", "phone": "09120000000", "environment": "test"}))
        db.add(order)
        db.flush()
        db.add(Subscription(bot_id="test_sales_bot", order_id=order.id, status="active", starts_at=datetime.now(timezone.utc), ends_at=datetime.now(timezone.utc) + timedelta(days=30)))
        db.add(SalesActivationInvite(order_id=order.id, token_hash=hashlib.sha256(raw.encode()).hexdigest(), expires_at=datetime.now(timezone.utc) + timedelta(hours=1)))
        order_id = order.id

    async def fake_verify(token: str):
        return BotVerification(
            True,
            "verified",
            "smoke-bale-id",
            "smoke_buyer_bot",
            "smoke_buyer_bot",
            "Smoke Buyer",
        )

    original = web.verify_token
    web.verify_token = fake_verify
    try:
        request = Request({"type": "http", "method": "POST", "path": f"/activate/{raw}"})
        first = await web.activate_bot(request, raw, "fake-token")
        second = await web.activate_bot(request, raw, "fake-token")
        assert first.status_code == 200 and second.status_code == 410
        body = first.body.decode("utf-8")
        assert "توکن با موفقیت ثبت شد" in body
        assert "https://ble.ir/smoke_buyer_bot" in body
        assert "بازگشت به بات فروش" in body
        assert "fake-token" not in body
        print("activation-ok", first.status_code, second.status_code)
    finally:
        web.verify_token = original
        with session_scope() as db:
            invite = db.get(SalesActivationInvite, order_id)
            if invite:
                if invite.bot_id:
                    tenant = db.scalar(select(Tenant).where(Tenant.bot_id == invite.bot_id))
                    identity = db.scalar(select(BaleBotIdentity).where(BaleBotIdentity.tenant_id == tenant.id)) if tenant else None
                    if identity:
                        db.delete(identity)
                    if tenant:
                        db.delete(tenant)
                db.delete(invite)
            subscription = db.scalar(select(Subscription).where(Subscription.order_id == order_id))
            if subscription:
                db.delete(subscription)
            order = db.get(Order, order_id)
            if order:
                db.delete(order)


if __name__ == "__main__":
    asyncio.run(run())

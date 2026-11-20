"""Offline acceptance smoke for the test sales bot; no Bale network calls."""
from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import delete, select

from bot import sales_bot
from core.db import init_db, session_scope
from core.models import DiscountCode, Order, Plan, Receipt, SalesConversation, SupportTicket, Subscription, Tenant


USER_ID = "smoke-sales-user"
BOT_ID = "test_sales_bot"
PLAN_NAME = "Smoke Sales Plan"
DISCOUNT = "SMOKE20"
os.environ["BOT_RUNTIME_ID"] = BOT_ID
os.environ["BOT_ENVIRONMENT"] = "test"


class FakeClient:
    async def download_file(self, file_id: str, destination: str):
        Path(destination).write_bytes(b"fake-receipt")


class FailingClient:
    async def download_file(self, file_id: str, destination: str):
        raise OSError("simulated download failure")


async def main() -> None:
    init_db()
    sent: list[str] = []
    async def fake_send(chat_id, text, **kwargs):
        sent.append(str(text))
    sales_bot.send_text = fake_send
    sales_bot.get_client = lambda: FakeClient()

    with session_scope() as db:
        smoke_orders = db.scalars(select(Order).where(Order.bot_id == BOT_ID, Order.snapshot_json.like("%smoke-%"))).all()
        smoke_order_ids = [item.id for item in smoke_orders]
        if smoke_order_ids:
            db.execute(delete(Receipt).where(Receipt.order_id.in_(smoke_order_ids)))
            db.execute(delete(Subscription).where(Subscription.order_id.in_(smoke_order_ids)))
            db.execute(delete(Order).where(Order.id.in_(smoke_order_ids)))
        db.execute(delete(SalesConversation).where(SalesConversation.bot_id == BOT_ID, SalesConversation.bale_user_id.in_((USER_ID, "smoke-failed-user"))))
        db.execute(delete(SupportTicket).where(SupportTicket.bot_id == BOT_ID, SupportTicket.bale_user_id == USER_ID, SupportTicket.subject == "smoke"))
        db.execute(delete(Plan).where(Plan.name == PLAN_NAME))
        db.execute(delete(DiscountCode).where(DiscountCode.code == DISCOUNT))
        tenant = db.scalar(select(Tenant).where(Tenant.bot_id == BOT_ID))
        if tenant is None:
            tenant = Tenant(bot_id=BOT_ID, display_name="تست فروش", bot_type="sales", environment="test", execution_mode="central", status="running", config_json='{"bot_type":"sales","environment":"test"}')
            db.add(tenant)
        plan = db.scalar(select(Plan).where(Plan.name == PLAN_NAME))
        if plan is None:
            plan = Plan(name=PLAN_NAME, environment="test", price=100000, duration_days=30, description="smoke", features_json="[]", is_active=True)
            db.add(plan)
        discount = db.scalar(select(DiscountCode).where(DiscountCode.code == DISCOUNT))
        if discount is None:
            discount = DiscountCode(code=DISCOUNT, kind="percent", percent=20, max_uses=1, plan_ids_json="[]", is_active=True)
            db.add(discount)
        db.flush()
        plan_id = plan.id

    def message(text: str | None, photo=None, user_id: str = USER_ID):
        return SimpleNamespace(chat_id="smoke-chat", text=text, photo=photo, from_user=SimpleNamespace(id=user_id, first_name="Smoke", username="smoke"))

    await sales_bot.handle_message(message("/start"))
    await sales_bot.handle_message(message("خرید اشتراک"))
    await sales_bot.handle_message(message(f"خرید پلن {plan_id} · 30 روز · 100,000 تومان"))
    await sales_bot.handle_message(message("مشاور تست"))
    await sales_bot.handle_message(message("09120000000"))
    await sales_bot.handle_message(message("🏷 کد تخفیف دارید؟"))
    await sales_bot.handle_message(message("INVALID-CODE"))
    assert "معتبر نیست" in sent[-1]
    await sales_bot.handle_message(message(DISCOUNT))
    assert "اعمال شد" in sent[-2]
    await sales_bot.handle_message(message("💳 ادامه و مشاهدهٔ اطلاعات پرداخت"))

    with session_scope() as db:
        order = db.scalar(select(Order).where(Order.bot_id == BOT_ID, Order.snapshot_json.like(f'%%"bale_user_id": "{USER_ID}"%%')).order_by(Order.id.desc()))
        convo = db.scalar(select(SalesConversation).where(SalesConversation.bot_id == BOT_ID, SalesConversation.bale_user_id == USER_ID))
        print("conversation", convo.step if convo else None, len(convo.data_json) if convo else 0)
        print("order-check", order.id if order else None, order.final_amount if order else None, order.discount_amount if order else None, "messages", len(sent), "last-length", len(sent[-1]) if sent else 0)
        assert order is not None and order.discount_amount == 20000 and order.final_amount == 80000
        assert not any("شهر" in item or "دفتر" in item for item in sent)
        duplicate = sales_bot._create_order(USER_ID, "smoke-chat", {"name": "مشاور تست"}, plan_id, DISCOUNT)
        assert duplicate[0] == order.id

    await sales_bot.handle_message(message(None, photo=[SimpleNamespace(file_id="fake-file")]))
    await sales_bot.handle_message(message(None, photo=[SimpleNamespace(file_id="fake-file")]))
    with session_scope() as db:
        order = db.get(Order, order.id)
        receipt = db.get(Receipt, order.id)
        assert receipt is not None and receipt.status == "pending"
        receipt_messages = [item for item in sent if "🧾 رسید دریافت شد" in item]
        assert receipt_messages and "شماره سفارش" not in receipt_messages[-1] and "انتظار بررسی" in receipt_messages[-1]
        order.status = "paid"
    await sales_bot.handle_message(message("ادامه سفارش نیمه‌تمام"))
    assert "پرداخت این سفارش تأیید شده" in sent[-1] and "پیدا نشد" not in sent[-1]
    with session_scope() as db:
        order = db.get(Order, order.id)
        failed_created = sales_bot._create_order("smoke-failed-user", "smoke-chat", {"name": "خطای تست", "phone": "09121111111"}, plan_id)
        failed_order_id = failed_created[0]
        db.add(SupportTicket(bot_id=BOT_ID, bale_user_id=USER_ID, subject="smoke", body="درخواست تست"))
    sales_bot.get_client = lambda: FailingClient()
    await sales_bot.handle_message(message(None, photo=[SimpleNamespace(file_id="failing-file")], user_id="smoke-failed-user"))
    with session_scope() as db:
        failed_receipt = db.get(Receipt, failed_order_id)
        assert failed_receipt is not None and failed_receipt.status == "failed"
        assert "عکس رسید ذخیره نشد" in sent[-1]
    sales_bot.get_client = lambda: FakeClient()
    print(json.dumps({"start": True, "order_amount": order.final_amount, "discount": order.discount_amount, "duplicate_order_id": duplicate[0], "receipt_status": receipt.status, "sent_messages": len(sent), "support": True}))

    with session_scope() as db:
        order = db.get(Order, order.id)
        if order:
            db.delete(order)
        db.execute(delete(Receipt).where(Receipt.order_id == order.id if order else False))
        db.execute(delete(SalesConversation).where(SalesConversation.bot_id == BOT_ID, SalesConversation.bale_user_id == USER_ID))
        db.execute(delete(SupportTicket).where(SupportTicket.bot_id == BOT_ID, SupportTicket.bale_user_id == USER_ID, SupportTicket.subject == "smoke"))
        db.execute(delete(Subscription).where(Subscription.order_id == (order.id if order else -1)))
        db.execute(delete(Receipt).where(Receipt.order_id == failed_order_id))
        db.execute(delete(Order).where(Order.id == failed_order_id))
        plan_row = db.scalar(select(Plan).where(Plan.name == PLAN_NAME))
        if plan_row:
            db.delete(plan_row)
        discount_row = db.scalar(select(DiscountCode).where(DiscountCode.code == DISCOUNT))
        if discount_row:
            db.delete(discount_row)


if __name__ == "__main__":
    asyncio.run(main())

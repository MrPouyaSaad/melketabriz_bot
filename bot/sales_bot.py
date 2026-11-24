"""Sales bot flow backed by shared plans, orders, receipts and subscriptions."""
from __future__ import annotations

import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import select

from core.db import ensure_db_ready, session_scope
from core.models import DiscountCode, Order, Plan, Receipt, SalesActivationInvite, SalesConversation, SalesMenuButton, SalesMessage, SalesSetting, Subscription, SupportTicket, Tenant

from .keyboards import rk
from .send import get_client, send_text


def _runtime_bot_id() -> str:
    return os.getenv("BOT_RUNTIME_ID", "sales_bot")


def _runtime_environment() -> str:
    value = os.getenv("BOT_ENVIRONMENT", "production")
    return value if value in {"production", "test"} else "production"


def _has_pending_order(user_id: str) -> bool:
    with session_scope() as db:
        return db.scalar(select(Order.id).where(Order.bot_id == _runtime_bot_id(), Order.status.in_(("pending", "receipt_pending", "receipt_failed", "receipt_rejected")), Order.snapshot_json.like(f'%%"bale_user_id": "{user_id}"%%')).order_by(Order.created_at.desc())) is not None


def _menu(user_id: str | None = None):
    ensure_db_ready()
    with session_scope() as db:
        rows = db.scalars(select(SalesMenuButton).where(SalesMenuButton.environment == _runtime_environment(), SalesMenuButton.is_active.is_(True), SalesMenuButton.is_published.is_(True), SalesMenuButton.deleted_at.is_(None)).order_by(SalesMenuButton.row, SalesMenuButton.position)).all()
        grouped: dict[int, list[str]] = {}
        for row in rows:
            grouped.setdefault(int(row.row or 1), []).append(row.title)
        menu_rows = [grouped[key] for key in sorted(grouped)]
    if not menu_rows:
        menu_rows = [["🛒 خرید اشتراک"], ["🔄 تمدید اشتراک", "📦 پیگیری سفارش"], ["✨ معرفی سرویس", "💬 پشتیبانی"]]
    if user_id and _has_pending_order(user_id):
        menu_rows.insert(0, ["ادامه سفارش نیمه‌تمام"])
    return rk(menu_rows)


def _copy(key: str, values: dict | None = None) -> str:
    values = values or {}
    with session_scope() as db:
        row = db.scalar(select(SalesMessage).where(SalesMessage.environment == _runtime_environment(), SalesMessage.message_key == key))
        if row and row.published_text:
            allowed = set(json.loads(row.allowed_variables_json or "[]"))
            safe = {name: str(value) for name, value in values.items() if name in allowed}
            for name in allowed:
                safe.setdefault(name, "—")
            try:
                return row.published_text.format_map(safe)
            except (KeyError, ValueError):
                return row.published_text
    return str(values.get("fallback", ""))


def _button_action(title: str) -> tuple[str, str] | None:
    with session_scope() as db:
        row = db.scalar(select(SalesMenuButton).where(SalesMenuButton.environment == _runtime_environment(), SalesMenuButton.title == title, SalesMenuButton.is_active.is_(True), SalesMenuButton.is_published.is_(True), SalesMenuButton.deleted_at.is_(None)))
        return (row.target, row.target_value) if row else None


def _conversation(user_id: str, chat_id: str) -> tuple[str, dict]:
    with session_scope() as db:
        item = db.scalar(select(SalesConversation).where(SalesConversation.bot_id == _runtime_bot_id(), SalesConversation.bale_user_id == user_id))
        if item is None:
            db.add(SalesConversation(bot_id=_runtime_bot_id(), bale_user_id=user_id, chat_id=str(chat_id), step="idle", data_json="{}"))
            return "idle", {}
        return item.step, json.loads(item.data_json or "{}")


def _save_conversation(user_id: str, chat_id: str, step: str, data: dict) -> None:
    with session_scope() as db:
        item = db.scalar(select(SalesConversation).where(SalesConversation.bot_id == _runtime_bot_id(), SalesConversation.bale_user_id == user_id))
        if item is None:
            item = SalesConversation(bot_id=_runtime_bot_id(), bale_user_id=user_id)
            db.add(item)
        item.chat_id, item.step, item.data_json = str(chat_id), step, json.dumps(data, ensure_ascii=False)


def _plans() -> list[Plan]:
    ensure_db_ready()
    with session_scope() as db:
        return db.scalars(select(Plan).where(Plan.is_active.is_(True), Plan.environment == _runtime_environment()).order_by(Plan.price, Plan.id)).all()


def _duration_label(plan: Plan) -> str:
    value = getattr(plan, "duration_value", None) or plan.duration_days
    return f"{value} {'ماه' if getattr(plan, 'duration_unit', 'day') == 'month' else 'روز'}"


def _snapshot_duration_label(snapshot: dict) -> str:
    value = snapshot.get("duration_value") or snapshot.get("duration_days", 0)
    return f"{value} {'ماه' if snapshot.get('duration_unit') == 'month' else 'روز'}"


async def _send_plans(chat_id):
    plans = _plans()
    if not plans:
        await send_text(chat_id, "در این محیط پلن فعال ثبت نشده است.", reply_markup=_menu())
        return
    labels = [[f"خرید پلن {p.id} · {_duration_label(p)} · {p.price:,} تومان"] for p in plans]
    labels.append(["‹ بازگشت به منوی اصلی"])
    await send_text(chat_id, "مدت و مبلغ پلن را انتخاب کن:", reply_markup=rk(labels))


def _invoice_markup():
    return rk([["💳 ادامه و مشاهدهٔ اطلاعات پرداخت"], ["🏷 کد تخفیف دارید؟", "‹ بازگشت"]])


def _payment_markup():
    return rk([["‹ بازگشت به صورت‌حساب"], ["‹ بازگشت به منوی اصلی"]])


def _invoice_values(snapshot: dict, order_id: int, final_amount: int) -> dict:
    return {**snapshot, "order_id": order_id, "duration_days": _snapshot_duration_label(snapshot), "base_amount": f"{int(snapshot.get('base_amount', 0) or 0):,}", "discount_amount": f"{int(snapshot.get('discount_amount', 0) or 0):,}", "final_amount": f"{int(final_amount):,}"}


async def _send_invoice(chat_id: str, order_id: int, user_id: str):
    with session_scope() as db:
        order = db.get(Order, order_id)
        if not order or order.bot_id != _runtime_bot_id():
            await send_text(chat_id, "صورت‌حساب پیدا نشد؛ دوباره خرید را شروع کن.", reply_markup=_menu(user_id))
            return
        snapshot = json.loads(order.snapshot_json or "{}")
    await send_text(chat_id, _copy("order_summary", {**_invoice_values(snapshot, order.id, order.final_amount), "fallback": "صورت‌حساب آماده است."}), reply_markup=_invoice_markup())


def _find_user_subscription(db, user_id: str):
    subscriptions = db.scalars(select(Subscription).join(Order, Subscription.order_id == Order.id).where(Order.snapshot_json.like(f'%%"bale_user_id": "{user_id}"%%')).order_by(Subscription.ends_at.desc(), Subscription.id.desc())).all()
    return subscriptions[0] if subscriptions else None


def _update_order_discount(user_id: str, code: str):
    with session_scope() as db:
        order = db.scalar(select(Order).where(Order.bot_id == _runtime_bot_id(), Order.status == "pending", Order.snapshot_json.like(f'%%"bale_user_id": "{user_id}"%%')).order_by(Order.created_at.desc()))
        if not order:
            return None, "order_missing"
        plan = db.get(Plan, order.plan_id)
        snapshot = json.loads(order.snapshot_json or "{}")
        discount = _valid_discount(db, code, plan, datetime.now(timezone.utc)) if plan else None
        if not discount:
            return order.id, "invalid"
        discount_amount = min(round(plan.price * discount.percent / 100) if discount.kind == "percent" else discount.amount, plan.price)
        order.discount_code, order.discount_amount, order.final_amount = discount.code, discount_amount, plan.price - discount_amount
        snapshot.update({"discount_code": discount.code, "discount_amount": discount_amount, "final_amount": order.final_amount})
        order.snapshot_json = json.dumps(snapshot, ensure_ascii=False)
        return order.id, "applied"


def _valid_discount(db, code: str, plan: Plan, now: datetime):
    if not code:
        return None
    discount = db.scalar(select(DiscountCode).where(DiscountCode.code == code.strip().upper(), DiscountCode.is_active.is_(True)))
    if not discount or (discount.starts_at and discount.starts_at > now) or (discount.expires_at and discount.expires_at < now) or (discount.max_uses is not None and discount.used_count >= discount.max_uses):
        return None
    plan_ids = json.loads(discount.plan_ids_json or "[]")
    return discount if not plan_ids or plan.id in plan_ids else None


def _discount_is_valid(code: str, plan_id: int) -> bool:
    with session_scope() as db:
        plan = db.get(Plan, plan_id)
        return bool(plan and _valid_discount(db, code, plan, datetime.now(timezone.utc)))


def _create_order(user_id: str, chat_id: str, details: dict, plan_id: int, discount_code: str = ""):
    ensure_db_ready()
    with session_scope() as db:
        plan = db.get(Plan, plan_id)
        tenant = db.scalar(select(Tenant).where(Tenant.bot_id == _runtime_bot_id()))
        if not plan or not tenant or not plan.is_active or plan.environment != _runtime_environment():
            return None
        existing = db.scalar(select(Order).where(Order.bot_id == tenant.bot_id, Order.status.in_(("pending", "receipt_pending", "receipt_failed")), Order.snapshot_json.like(f'%%"bale_user_id": "{user_id}"%%')).order_by(Order.created_at.desc()))
        if existing:
            return existing.id, existing.final_amount, existing.discount_code or "", json.loads(existing.snapshot_json or "{}")
        now = datetime.now(timezone.utc)
        discount = _valid_discount(db, discount_code, plan, now)
        discount_amount = min(round(plan.price * discount.percent / 100) if discount and discount.kind == "percent" else (discount.amount if discount else 0), plan.price)
        snapshot = {"bale_user_id": user_id, "chat_id": str(chat_id), "name": details.get("name", ""), "phone": details.get("phone", ""), "city": details.get("city", ""), "office": details.get("office", ""), "renew": bool(details.get("renew")), "target_bot_id": details.get("target_bot_id", ""), "plan_name": plan.name, "duration_days": plan.duration_days, "duration_value": getattr(plan, "duration_value", None) or plan.duration_days, "duration_unit": getattr(plan, "duration_unit", "day"), "base_amount": plan.price, "discount_amount": discount_amount, "discount_code": discount.code if discount else "", "final_amount": plan.price - discount_amount, "environment": _runtime_environment()}
        order = Order(bot_id=tenant.bot_id, plan_id=plan.id, status="pending", base_amount=plan.price, discount_amount=discount_amount, discount_code=discount.code if discount else None, final_amount=plan.price - discount_amount, snapshot_json=json.dumps(snapshot, ensure_ascii=False))
        db.add(order)
        db.flush()
        return order.id, order.final_amount, discount.code if discount else "", snapshot


async def _receive_receipt(message) -> bool:
    photos = getattr(message, "photo", None) or []
    if not photos:
        return False
    user = getattr(message, "from_user", None)
    user_id, chat_id = str(getattr(user, "id", "")), str(getattr(message, "chat_id", ""))
    with session_scope() as db:
        order = db.scalar(select(Order).where(Order.bot_id == _runtime_bot_id(), Order.status.in_(("pending", "receipt_pending", "receipt_failed", "receipt_rejected")), Order.snapshot_json.like(f'%%"bale_user_id": "{user_id}"%%')).order_by(Order.created_at.desc()))
        if not order:
            await send_text(chat_id, "ابتدا یک پلن را انتخاب کنید و سفارش بسازید.", reply_markup=_menu())
            return True
        existing = db.get(Receipt, order.id)
        if existing and existing.status in {"pending", "approved"}:
            await send_text(chat_id, "این رسید قبلاً دریافت شده و در حال بررسی است.", reply_markup=_menu())
            return True
        target = Path(os.getenv("RECEIPT_STORAGE_DIR", Path(os.getenv("BOT_DATA_DIR", ".")) / "private_receipts")) / f"order_{order.id}.jpg"
        try:
            client = get_client()
            file_id = str(getattr(photos[-1], "file_id", "") or "")
            if not client or not file_id:
                raise OSError("file client unavailable")
            target.parent.mkdir(parents=True, exist_ok=True)
            await client.download_file(file_id, destination=str(target))
            if not target.is_file() or target.stat().st_size == 0:
                raise OSError("receipt download failed")
            if existing:
                existing.storage_path, existing.status, existing.failure_reason, existing.submitted_at = str(target), "pending", None, datetime.now(timezone.utc)
            else:
                db.add(Receipt(order_id=order.id, bot_id=order.bot_id or _runtime_bot_id(), bale_user_id=user_id, storage_path=str(target), original_name="receipt.jpg", mime_type="image/jpeg", status="pending"))
            order.status = "receipt_pending"
        except Exception:
            order.status = "receipt_failed"
            if existing:
                existing.status, existing.failure_reason = "failed", "دریافت فایل از بله ناموفق بود"
            else:
                db.add(Receipt(order_id=order.id, bot_id=order.bot_id or _runtime_bot_id(), bale_user_id=user_id, storage_path=str(target), original_name="receipt.jpg", mime_type="image/jpeg", status="failed", failure_reason="ذخیرهٔ فایل از بله ناموفق بود"))
            await send_text(chat_id, "عکس رسید ذخیره نشد؛ لطفاً دوباره ارسال کنید", reply_markup=_menu(user_id))
            return True
        order_id = order.id
    await send_text(chat_id, _copy("receipt_received", {"fallback": "🧾 رسید دریافت شد و در انتظار بررسیه"}), reply_markup=_menu(user_id))
    return True


async def handle_message(message):
    chat_id = str(message.chat_id)
    text = (getattr(message, "text", "") or "").strip()
    user = getattr(message, "from_user", None)
    user_id = str(getattr(user, "id", ""))
    if await _receive_receipt(message):
        return
    step, data = _conversation(user_id, chat_id)
    custom_action = _button_action(text) if text else None
    if custom_action:
        target, target_value = custom_action
        if target in {"plans", "buy"}:
            _save_conversation(user_id, chat_id, "choose_plan", {})
            await _send_plans(chat_id)
            return
        if target == "renew":
            text = "تمدید اشتراک"
        elif target == "status":
            text = "/status"
        elif target == "support":
            text = "پشتیبانی"
        elif target == "demo":
            text = "معرفی سرویس"
        elif target == "submenu":
            await send_text(chat_id, "زیرمنوی فعال: " + (target_value or "گزینه‌ای تعریف نشده است."), reply_markup=_menu(user_id))
            return
        elif target == "link":
            await send_text(chat_id, target_value or "لینک در دسترس نیست.", reply_markup=_menu(user_id))
            return
        elif target in {"text", "media"}:
            await send_text(chat_id, _copy(target_value, {"fallback": target_value or "محتوا در دسترس نیست."}), reply_markup=_menu(user_id))
            return
    if text.lower() == "/start":
        _save_conversation(user_id, chat_id, "idle", {})
        welcome = _copy("welcome", {"user_name": getattr(user, "first_name", "دوست"), "bot_username": _runtime_bot_id(), "fallback": "سلام! به بات فروش مشاور ۲۴ خوش آمدید."})
        if _has_pending_order(user_id):
            welcome += "\n\nیک سفارش نیمه‌تمام داری؛ می‌توانی از منو ادامه‌اش بدهی."
        await send_text(chat_id, welcome, reply_markup=_menu(user_id))
        return
    if text == "ادامه سفارش نیمه‌تمام":
        with session_scope() as db:
            order = db.scalar(select(Order).where(Order.bot_id == _runtime_bot_id(), Order.snapshot_json.like(f'%%"bale_user_id": "{user_id}"%%')).order_by(Order.created_at.desc()))
            subscription = db.scalar(select(Subscription).where(Subscription.order_id == order.id)) if order else None
            invite = db.scalar(select(SalesActivationInvite).where(SalesActivationInvite.order_id == order.id)) if order else None
        if not order:
            await send_text(chat_id, "سفارش نیمه‌تمامی برای شما پیدا نشد.", reply_markup=_menu(user_id))
        elif order.status == "receipt_pending":
            await send_text(chat_id, "🧾 رسید دریافت شده و در انتظار بررسی است.", reply_markup=_menu(user_id))
        elif order.status == "receipt_failed":
            await send_text(chat_id, "عکس رسید ذخیره نشده؛ لطفاً دوباره ارسال کنید.", reply_markup=_payment_markup())
        elif order.status == "receipt_rejected":
            await send_text(chat_id, "رسید قبلی رد شده؛ لطفاً از مسیر پیگیری سفارش، دلیل را ببین و عکس جدید را ارسال کن.", reply_markup=_payment_markup())
        elif order.status == "paid":
            if invite and not invite.used_at:
                await send_text(chat_id, "✅ پرداخت این سفارش تأیید شده. لینک امن ثبت توکن در پیام قبلی قرار دارد؛ برای ادامه همان لینک را باز کن.", reply_markup=_menu(user_id))
            elif subscription:
                await send_text(chat_id, "✅ این سفارش قبلاً تکمیل شده و اشتراک/راه‌اندازی آن ثبت شده است. برای دیدن وضعیت، «📦 پیگیری سفارش» را بزن.", reply_markup=_menu(user_id))
            else:
                await send_text(chat_id, "✅ پرداخت این سفارش تأیید شده و راه‌اندازی آن در حال پیگیری است. از «📦 پیگیری سفارش» وضعیت را ببین.", reply_markup=_menu(user_id))
        else:
            _save_conversation(user_id, chat_id, "invoice", {"order_id": order.id})
            await _send_invoice(chat_id, order.id, user_id)
        return
    if text.lower() in {"/status", "پیگیری سفارش"}:
        with session_scope() as db:
            order = db.scalar(select(Order).where(Order.bot_id == _runtime_bot_id(), Order.snapshot_json.like(f'%%"bale_user_id": "{user_id}"%%')).order_by(Order.created_at.desc()))
            status = "هنوز سفارشی برای این حساب ثبت نشده."
            if order:
                labels = {"pending": "در انتظار تکمیل پرداخت", "receipt_pending": "در انتظار بررسی رسید", "receipt_failed": "در انتظار ارسال دوبارهٔ رسید", "receipt_rejected": "رسید رد شده", "paid": "پرداخت تأیید شده"}
                status = f"سفارش {order.id}: {labels.get(order.status, order.status)}"
                sub = db.scalar(select(Subscription).where(Subscription.order_id == order.id))
                if sub:
                    status += f"\nاشتراک: {sub.status} تا {sub.ends_at or '—'}"
                if order.status == "receipt_rejected":
                    status += "\nدلیل رد رسید را در پنل ببین و عکس جدید را بفرست."
                if order.status == "paid" and not sub:
                    status += "\nمرحله بعد: تکمیل راه‌اندازی بات اختصاصی"
        status_markup = rk([["📎 ارسال دوبارهٔ رسید"], ["‹ بازگشت به منوی اصلی"]]) if order and order.status == "receipt_rejected" else _menu(user_id)
        await send_text(chat_id, status, reply_markup=status_markup)
        return
    if text in {"‹ بازگشت به منوی اصلی", "بازگشت به منوی فروش", "انصراف"}:
        _save_conversation(user_id, chat_id, "idle", {})
        await send_text(chat_id, "به منوی اصلی برگشتی.", reply_markup=_menu(user_id))
        return
    if text in {"‹ بازگشت", "‹ بازگشت به صورت‌حساب"}:
        with session_scope() as db:
            order = db.scalar(select(Order).where(Order.bot_id == _runtime_bot_id(), Order.status == "pending", Order.snapshot_json.like(f'%%"bale_user_id": "{user_id}"%%')).order_by(Order.created_at.desc()))
        if order:
            _save_conversation(user_id, chat_id, "invoice", {"order_id": order.id})
            await _send_invoice(chat_id, order.id, user_id)
        else:
            _save_conversation(user_id, chat_id, "idle", {})
            await send_text(chat_id, "صورت‌حساب فعالی پیدا نشد.", reply_markup=_menu(user_id))
        return
    if text in {"معرفی سرویس", "intro"}:
        await send_text(chat_id, _copy("intro", {"fallback": "دستیار اختصاصی املاک در بله برای مشتری‌های تو."}), reply_markup=rk([["🛒 خرید اشتراک"], ["‹ بازگشت به منوی اصلی"]]))
        return
    if text in {"دمو", "demo"}:
        await send_text(chat_id, _copy("intro", {"fallback": "دستیار اختصاصی املاک در بله برای مشتری‌های تو."}), reply_markup=rk([["🛒 خرید اشتراک"], ["‹ بازگشت به منوی اصلی"]]))
        return
    if text in {"پلن‌ها و قیمت", "/plans", "plans", "🛒 خرید اشتراک", "خرید اشتراک", "buy"}:
        _save_conversation(user_id, chat_id, "choose_plan", {})
        await _send_plans(chat_id)
        return
    if text in {"تمدید اشتراک", "/renew", "renew"}:
        with session_scope() as db:
            pending = db.scalar(select(Order.id).where(Order.bot_id == _runtime_bot_id(), Order.status.in_(("pending", "receipt_pending")), Order.snapshot_json.like(f'%%"bale_user_id": "{user_id}"%%')).order_by(Order.created_at.desc()))
            existing = _find_user_subscription(db, user_id)
            target_bot = existing.bot_id if existing else ""
        if pending:
            await send_text(chat_id, "خرید اولت هنوز در حال بررسی یا راه‌اندازی است.", reply_markup=rk([["📦 پیگیری سفارش"], ["‹ بازگشت به منوی اصلی"]]))
            return
        if not existing:
            await send_text(chat_id, "هنوز اشتراکی برای این حساب ثبت نشده.", reply_markup=rk([["🛒 خرید اشتراک"], ["‹ بازگشت به منوی اصلی"]]))
            return
        _save_conversation(user_id, chat_id, "choose_plan", {"renew": True, "target_bot_id": target_bot})
        await send_text(chat_id, f"اشتراک بات {target_bot} تا {existing.ends_at or '—'} معتبر است. پلن تمدید را انتخاب کن:", reply_markup=rk([[f"تمدید پلن {p.id} · {_duration_label(p)} · {p.price:,} تومان"] for p in _plans()] + [["‹ بازگشت به منوی اصلی"]]))
        return
    plan_match = re.match(r"(?:خرید پلن|تمدید پلن|buy plan)\s+(\d+)", text, re.I)
    if plan_match:
        plan_id = int(plan_match.group(1))
        renew = bool(data.get("renew"))
        if renew:
            with session_scope() as db:
                existing = _find_user_subscription(db, user_id)
                target_bot = existing.bot_id if existing else ""
            data.update({"plan_id": plan_id, "target_bot_id": target_bot})
            created = _create_order(user_id, chat_id, data, plan_id)
            if created:
                _save_conversation(user_id, chat_id, "invoice", {"order_id": created[0]})
                await _send_invoice(chat_id, created[0], user_id)
            else:
                await send_text(chat_id, "پلن انتخاب‌شده دیگر فعال نیست.", reply_markup=_menu(user_id))
        else:
            _save_conversation(user_id, chat_id, "name", {"plan_id": plan_id, "renew": False})
            await send_text(chat_id, "نام و نام خانوادگی را وارد کن. برای انصراف «انصراف» بنویس.", reply_markup=rk([["‹ بازگشت به منوی اصلی"]]))
        return
    if text == "📎 ارسال دوبارهٔ رسید":
        with session_scope() as db:
            order = db.scalar(select(Order).where(Order.bot_id == _runtime_bot_id(), Order.status == "receipt_rejected", Order.snapshot_json.like(f'%%"bale_user_id": "{user_id}"%%')).order_by(Order.created_at.desc()))
            setting = db.get(SalesSetting, _runtime_environment())
            card, owner, bank = (setting.card_number, setting.card_owner, setting.bank_name) if setting else ("ثبت نشده", "ثبت نشده", "ثبت نشده")
        if order:
            _save_conversation(user_id, chat_id, "payment", {"order_id": order.id})
            await send_text(chat_id, f"مبلغ قابل پرداخت: {order.final_amount:,} تومان\nشماره کارت: {card or 'ثبت نشده'}\nبه نام: {owner or 'ثبت نشده'}\nبانک: {bank or 'ثبت نشده'}\nشماره سفارش: {order.id}\n\nبعد از واریز، عکس رسید رو همین‌جا دوباره بفرست 📎", reply_markup=_payment_markup())
        return
    if text in {"💳 ادامه و مشاهدهٔ اطلاعات پرداخت", "ادامه پرداخت"} and step == "invoice":
        with session_scope() as db:
            order = db.get(Order, int(data.get("order_id", 0)))
            setting = db.get(SalesSetting, _runtime_environment())
            snapshot = json.loads(order.snapshot_json or "{}") if order else {}
            card, owner, bank = (setting.card_number, setting.card_owner, setting.bank_name) if setting else ("ثبت نشده", "ثبت نشده", "ثبت نشده")
            amount, order_id = (order.final_amount, order.id) if order else (0, 0)
        _save_conversation(user_id, chat_id, "payment", {"order_id": order_id})
        await send_text(chat_id, f"💳 اطلاعات پرداخت\n\nمبلغ قابل پرداخت: {amount:,} تومان\nشماره کارت: {card or 'ثبت نشده'}\nبه نام: {owner or 'ثبت نشده'}\nبانک: {bank or 'ثبت نشده'}\nشماره سفارش: {order_id}\n\nبعد از واریز، عکس رسید رو همین‌جا بفرست 📎", reply_markup=_payment_markup())
        return
    if text == "🏷 کد تخفیف دارید؟" and step == "invoice":
        _save_conversation(user_id, chat_id, "discount", data)
        await send_text(chat_id, "🏷 کد تخفیفت رو وارد کن", reply_markup=rk([["‹ بازگشت به صورت‌حساب"]]))
        return
    if plan_match is None and step == "name":
        data["name"] = text
        _save_conversation(user_id, chat_id, "phone", data)
        await send_text(chat_id, "شماره موبایل معتبر را وارد کن (مثلاً 09120000000).")
        return
    if step == "phone":
        phone = text.translate(str.maketrans("۰۱۲۳۴۵۶۷۸۹", "0123456789"))
        if not re.fullmatch(r"09\d{9}", phone):
            await send_text(chat_id, "شماره معتبر نیست؛ دوباره با قالب 09 و 11 رقم وارد کن.")
            return
        data["phone"] = phone
        created = _create_order(user_id, chat_id, data, int(data["plan_id"]))
        if not created:
            await send_text(chat_id, "پلن انتخاب‌شده دیگر فعال نیست یا سفارش نیمه‌تمام موجود است.", reply_markup=_menu(user_id))
            return
        _save_conversation(user_id, chat_id, "invoice", {"order_id": created[0]})
        await _send_invoice(chat_id, created[0], user_id)
        return
    if step in {"city", "office"}:
        # Legacy conversations skip removed city/office questions and create
        # the same frozen invoice instead of losing the half-finished order.
        created = _create_order(user_id, chat_id, data, int(data.get("plan_id", 0)))
        if created:
            _save_conversation(user_id, chat_id, "invoice", {"order_id": created[0]})
            await _send_invoice(chat_id, created[0], user_id)
        return
    if step == "invoice":
        await send_text(chat_id, "از دکمه‌های همین صورت‌حساب استفاده کن.", reply_markup=_invoice_markup())
        return
    if step == "discount":
        if text in {"بدون تخفیف", "لغو"}:
            await _send_invoice(chat_id, int(data.get("order_id", 0)), user_id)
            return
        order_id, result = _update_order_discount(user_id, text)
        if result == "applied":
            _save_conversation(user_id, chat_id, "invoice", {"order_id": order_id})
            await send_text(chat_id, "✅ کد تخفیف اعمال شد")
            await _send_invoice(chat_id, order_id, user_id)
        else:
            await send_text(chat_id, "کد تخفیف معتبر نیست یا برای این پلن قابل استفاده نیست؛ دوباره وارد کن یا به صورت‌حساب برگرد.", reply_markup=rk([["‹ بازگشت به صورت‌حساب"]]))
        return
    if text in {"پشتیبانی", "پشتیبانی فروش", "support"}:
        _save_conversation(user_id, chat_id, "support", {})
        await send_text(chat_id, _copy("support", {"fallback": "پیامت را برای پشتیبانی بفرست."}), reply_markup=rk([["‹ بازگشت به منوی اصلی"]]))
        return
    if step == "support":
        with session_scope() as db:
            db.add(SupportTicket(bot_id=_runtime_bot_id(), bale_user_id=user_id, subject="درخواست فروش", body=text))
        _save_conversation(user_id, chat_id, "idle", {})
        await send_text(chat_id, "تیکتت ثبت شد و پاسخ از همین گفت‌وگو می‌آید.", reply_markup=_menu(user_id))
        return
    await send_text(chat_id, "از منوی فروش یک گزینه را انتخاب کن.", reply_markup=_menu(user_id))


async def handle_update(update):
    if update.message:
        await handle_message(update.message)

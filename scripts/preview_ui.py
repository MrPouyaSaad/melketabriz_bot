"""Local UI review with a separate, disposable database and no bot worker.

Run from the repository root. Preview credentials are written to .ui-work/access.json.
The application and its authentication/API handlers are the production code.
Only test fixtures and the external area provider are replaced in this process.
"""
from pathlib import Path
import os
import sys
import json
import secrets
from datetime import datetime, timedelta, timezone

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
WORK = ROOT / ".ui-work"
WORK.mkdir(exist_ok=True)
os.environ.update(DATABASE_URL=f"sqlite:///{(WORK / 'preview.db').as_posix()}", APP_BASE_URL="http://127.0.0.1:8091", APP_SECRET_KEY="isolated-ui-preview-key", ADMIN_LOGIN_PATH="/login", RECEIPT_STORAGE_ROOT=str(WORK), BOT_MOCK_DATA="1")

from core.db import init_db, session_scope
from core.models import Owner, Tenant, BaleBotIdentity, Event, BotUser, Plan, Order, Receipt, Subscription
from core.security import hash_password
from sqlalchemy import select
from apps.web import main

init_db()
password = secrets.token_urlsafe(18)
(WORK / "access.json").write_text(json.dumps({"username": "ui-preview", "password": password}), encoding="utf-8")
now = datetime.now(timezone.utc)
with session_scope() as db:
    owner = db.scalar(select(Owner).where(Owner.username == "ui-preview"))
    if owner is None:
        owner = Owner(username="ui-preview", display_name="مدیر آزمایشی", role="superadmin", password_hash=hash_password(password))
        db.add(owner)
    else:
        owner.password_hash = hash_password(password)
    db.flush()
    for fixture in db.scalars(select(Tenant).where(Tenant.bot_id.in_(["ui_advisor", "ui_sales"]))):
        config = json.loads(fixture.config_json)
        config.update(environment="test", execution_mode="external", bot_type="sales" if fixture.bot_id == "ui_sales" else "advisor")
        fixture.config_json = json.dumps(config)
        fixture.environment = "test"
        fixture.execution_mode = "external"
    if not db.scalar(select(Tenant).where(Tenant.bot_id == "ui_advisor")):
        for index, (bot_id, name, kind) in enumerate([("ui_advisor", "دستیار مهندس احمدی", "advisor"), ("ui_sales", "فروش آزمایشی", "sales")]):
            tenant = Tenant(bot_id=bot_id, display_name=name, bot_type=kind, environment="test", execution_mode="external", owner_id=owner.id, config_json=json.dumps({"bot_type":kind,"environment":"test","execution_mode":"external","advisor_name":"مهندس احمدی" if kind == "advisor" else "", "advisor_phone":"09140000000", "connection_status":"verified", "external_health":"unknown"}), last_seen_at=now)
            db.add(tenant); db.flush()
            db.add(BaleBotIdentity(tenant_id=tenant.id, bale_bot_id=str(990000+index), username=f"advisor24_ui_example_{index}", display_name=name))
            for day in range(14):
                for count in range((day*7+index*3)%17+1):
                    db.add(Event(bot_id=bot_id, bale_user_id=str(100+count), event_type="search", occurred_at=now-timedelta(days=day,minutes=count)))
        for index in range(8):
            db.add(BotUser(bot_id="ui_advisor", bale_user_id=str(100+index), first_name=f"کاربر آزمایشی {index+1}"))
        plan = Plan(name="پلن نمایشی سه‌ماهه", environment="test", price=700000, duration_days=90, duration_value=3, duration_unit="month")
        db.add(plan); db.flush()
        for index in range(3):
            order=Order(bot_id="ui_sales", plan_id=plan.id, base_amount=700000, discount_amount=50000, final_amount=650000, status="pending", snapshot_json=json.dumps({"name":"مشاور آزمایشی", "phone":"09140000000", "plan_name":plan.name,"duration_days":90,"environment":"test","bale_user_id":"100"}))
            db.add(order); db.flush()
            receipt_path=WORK/f"receipt-{index}.svg"
            receipt_path.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="600" height="800"><rect width="600" height="800" fill="#eef3f8"/><text x="300" y="250" text-anchor="middle" font-size="28">TEST RECEIPT</text><text x="300" y="320" text-anchor="middle" font-size="32">650,000 TOMAN</text><text x="300" y="400" text-anchor="middle" font-size="18">UI review fixture - not a real payment</text></svg>',encoding="utf-8")
            db.add(Receipt(order_id=order.id, bot_id="ui_sales", bale_user_id="100", storage_path=str(receipt_path), mime_type="image/svg+xml"))
        db.add(Subscription(bot_id="ui_advisor", plan_id=plan.id, status="active", starts_at=now-timedelta(days=87), ends_at=now+timedelta(days=3)))

# Explicit external-provider fixture: no production property requests or Bale sends.
main.area_options_for_bot = lambda bot_id: {"areas":[{"id":"ui-area-1","name":"ولیعصر"},{"id":"ui-area-2","name":"رشدیه"}], "last_valid_at":now.isoformat(), "cached":True}
main.validate_source_area_ids = lambda bot_id, ids: ids

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(main.app, host="127.0.0.1", port=8091)

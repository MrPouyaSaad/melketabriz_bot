"""Disposable panel-only preview. No external APIs, workers or operational DB.

Login at http://127.0.0.1:8099/login with panel-preview / local-panel-preview.
"""
from pathlib import Path
import json
import os
import sys
import tempfile
from unittest.mock import patch

TEMP = tempfile.TemporaryDirectory(prefix="advisor24-panel-preview-")
DATA = Path(TEMP.name)
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.update(DATABASE_URL=f"sqlite:///{(DATA/'panel.db').as_posix()}",
    APP_BASE_URL="http://127.0.0.1:8099", APP_SECRET_KEY="disposable-panel-preview-only",
    ADMIN_LOGIN_PATH="/login", BOT_DATA_DIR=str(DATA), BOT_CONFIG_PATH=str(DATA/'config.json'))

from core.db import init_db, session_scope, engine
from core.models import Owner, Tenant, BaleBotIdentity, BotSearchLink
from core.security import hash_password
from apps.web import main as web
from core import search_link_cache as cache


def preparation(bot_id, short_id, filters, environment):
    codes = filters.get("codes", [])
    return {"status": "ready", "status_label": "آماده", "mode": filters.get("mode", "codes"),
            "requested_count": len(codes), "result_count": max(0,len(codes)-1), "missing_codes": codes[-1:],
            "temporary_failed_codes": [], "last_successful_update": "2026-11-23T12:00:00Z"}


def seed():
    init_db()
    cache.BASE_DIR = DATA
    with session_scope() as db:
        owner = Owner(username="panel-preview", display_name="مشاور آزمایشی", password_hash=hash_password("local-panel-preview"), role="owner")
        db.add(owner); db.flush()
        for i, name in enumerate(("مشاور املاک ولیعصر", "گروه مشاوران املاک با نام بسیار طولانی برای آزمون نمایش و چیدمان")):
            tenant = Tenant(bot_id=f"preview_{i}", display_name=name, owner_id=owner.id, bot_type="advisor", environment="test")
            db.add(tenant); db.flush()
            db.add(BaleBotIdentity(tenant_id=tenant.id, bale_bot_id=str(900+i), username="advisor_preview_" + "long_name_"*4 + str(i)))
            if i == 0:
                for j in range(16):
                    db.add(BotSearchLink(bot_id=tenant.bot_id, title=f"منتخب آپارتمان‌های نورگیر ولیعصر — مجموعه {j+1}", short_id=f"sample_{j}_abcdefghij",
                        filters_json=json.dumps({"mode":"codes","codes":["48003","58629","99999"]}), created_by=owner.id))


if __name__ == "__main__":
    import uvicorn
    try:
        seed()
        with patch("requests.sessions.Session.request", side_effect=AssertionError("external network forbidden")), \
             patch.object(web,"link_status",side_effect=preparation), \
             patch.object(web,"area_options_for_bot",return_value={"areas":[{"id":"1","name":"ولیعصر"},{"id":"2","name":"رشدیه"}],"error":None}), \
             patch.object(web,"validate_source_area_ids",side_effect=lambda bot,ids:ids):
            print("ISOLATED PANEL PREVIEW http://127.0.0.1:8099/panel/link-builder",flush=True)
            uvicorn.run(web.app,host="127.0.0.1",port=8099,log_level="warning")
    finally:
        engine.dispose(); TEMP.cleanup()

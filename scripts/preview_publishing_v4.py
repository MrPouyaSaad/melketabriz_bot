"""Disposable local publishing UI preview; no worker, external API or real Bale send."""
from pathlib import Path
import importlib
import os
import sys
import tempfile
from datetime import timedelta
from unittest.mock import patch
from cryptography.fernet import Fernet

TEMP = tempfile.TemporaryDirectory(prefix="advisor24-publishing-preview-")
DATA = Path(TEMP.name)
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.update(DATABASE_URL=f"sqlite:///{(DATA/'panel.db').as_posix()}",
    APP_BASE_URL="http://127.0.0.1:8101", APP_SECRET_KEY="disposable-publishing-preview",
    TOKEN_ENCRYPTION_KEY=Fernet.generate_key().decode(),
    ADMIN_LOGIN_PATH="/login", BOT_DATA_DIR=str(DATA), BOT_CONFIG_PATH=str(DATA/'config.json'))

from core.db import init_db, session_scope, engine
from core.models import Owner, Tenant, Subscription, TenantFeature, BaleBotIdentity, PublishingDestination, PublishingDestinationProof, utcnow
from core.security import hash_password, encrypt_token
from apps.web import main as web


def seed():
    init_db()
    with session_scope() as db:
        owner=Owner(username="publishing-preview",display_name="مشاور آزمایشی",password_hash=hash_password("local-publishing-preview"),role="owner")
        db.add(owner);db.flush()
        tenant=Tenant(bot_id="publishing_preview",display_name="مشاور آزمایشی",bot_type="advisor",owner_id=owner.id,environment="test",status="active",token_ciphertext=encrypt_token('fake-preview-token'))
        db.add(tenant);db.flush()
        db.add(BaleBotIdentity(tenant_id=tenant.id,bale_bot_id="900",username="advisor_preview_bot"))
        db.add(Subscription(bot_id=tenant.bot_id,status="active",starts_at=utcnow()-timedelta(days=1),ends_at=utcnow()+timedelta(days=1)))
        db.add(TenantFeature(tenant_id=tenant.id,feature_key="scheduled_channel_publishing",enabled=True))
        for number in range(1,6):
            destination=PublishingDestination(tenant_id=tenant.id,bale_chat_id=str(-100-number),destination_type="channel",
                display_name=f"کانال آزمایشی شماره {number}",verification_status="verified",can_post=True,enabled=True,verified_at=utcnow())
            db.add(destination);db.flush()
            db.add(PublishingDestinationProof(destination_id=destination.id,chat_key=destination.bale_chat_id,
                method="preview",connected_by="preview",manager_bale_id="900",tenant_owner_id=owner.id,checked_at=utcnow()))


if __name__ == "__main__":
    import uvicorn
    try:
        seed()
        routes=importlib.import_module("apps.web.publishing_routes")
        with patch("requests.sessions.Session.request",side_effect=AssertionError("external network forbidden")), \
             patch.object(routes,"area_options_for_bot",return_value={"areas":[{"id":"1","name":"ولیعصر"},{"id":"2","name":"رشدیه"}],"error":None}):
            print("LOCAL ONLY http://127.0.0.1:8101/panel/publishing",flush=True)
            uvicorn.run(web.app,host="127.0.0.1",port=8101,log_level="warning")
    finally:
        engine.dispose();TEMP.cleanup()

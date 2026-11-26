"""Isolated regression suite for Smart Sharing and referral telemetry."""
from __future__ import annotations

import json
import os
import tempfile
import unittest

DATA = tempfile.TemporaryDirectory(prefix="advisor24-smart-share-")
os.environ.update(
    DATABASE_URL=f"sqlite:///{os.path.join(DATA.name, 'smart-share.sqlite')}",
    APP_SECRET_KEY="smart-sharing-isolated-secret",
    TOKEN_ENCRYPTION_KEY="v8r7R7vO4vVv0V9k2s2W7V5x7z8f2n3m4a5b6c7d8e9=",
    APP_BASE_URL="https://smart-share.example.test",
    BOT_RUNTIME_ID="smart_share_fixture",
    BOT_ENVIRONMENT="test",
    ADVISOR24_PUBLISHING_DRY_RUN="true",
)

from core.db import Base, engine, init_db, session_scope
from core.models import BaleBotIdentity, ShareEvent, ShareReferral, Tenant, TenantFeature
from core.share import record_referral_start, record_share_event, share_payload_for_bot, share_stats


class SmartSharingSmoke(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(engine)
        init_db()
        with session_scope() as db:
            tenant = Tenant(bot_id="smart_share_fixture", display_name="مشاور آزمایشی", environment="test", status="active")
            other = Tenant(bot_id="smart_share_other", display_name="مشاور دوم", environment="test", status="active")
            db.add_all([tenant, other])
            db.flush()
            db.add_all([
                BaleBotIdentity(tenant_id=tenant.id, bale_bot_id="bale-smart-one", username="smart_advisor", display_name="مشاور آزمایشی"),
                BaleBotIdentity(tenant_id=other.id, bale_bot_id="bale-smart-two", username="smart_advisor_two", display_name="مشاور دوم"),
            ])

    @classmethod
    def tearDownClass(cls):
        engine.dispose()
        DATA.cleanup()

    def test_stable_opaque_referral_is_tenant_and_user_specific(self):
        first = share_payload_for_bot("smart_share_fixture", bale_user_id="user-1")
        repeat = share_payload_for_bot("smart_share_fixture", bale_user_id="user-1")
        second = share_payload_for_bot("smart_share_fixture", bale_user_id="user-2")
        other = share_payload_for_bot("smart_share_other", bale_user_id="user-1")
        self.assertEqual(first["referral_code"], repeat["referral_code"])
        self.assertNotEqual(first["referral_code"], second["referral_code"])
        self.assertNotEqual(first["referral_code"], other["referral_code"])
        self.assertNotIn("user-1", first["share_url"])
        self.assertNotIn("user-1", first["message"])

    def test_event_allowlist_deduplicates_and_counts_verified_start(self):
        payload = share_payload_for_bot("smart_share_fixture", bale_user_id="user-events")
        code = payload["referral_code"]
        self.assertTrue(record_share_event(bot_id="smart_share_fixture", event_type="view", referral_code=code, visitor_hint="v1"))
        self.assertFalse(record_share_event(bot_id="smart_share_fixture", event_type="view", referral_code=code, visitor_hint="v1"))
        self.assertTrue(record_share_event(bot_id="smart_share_fixture", event_type="share", referral_code=code, visitor_hint="v1"))
        self.assertTrue(record_referral_start("smart_share_fixture", code, "recipient-1"))
        self.assertFalse(record_share_event(bot_id="smart_share_fixture", event_type="bad", referral_code=code, visitor_hint="v1"))
        with session_scope() as db:
            stats = share_stats(db, "smart_share_fixture")
            self.assertEqual(stats["view"], 1)
            self.assertEqual(stats["share"], 1)
            self.assertEqual(stats["bot_start"], 1)
            rows = db.query(ShareEvent).all()
            self.assertTrue(all("recipient-1" not in (row.dedupe_key or "") for row in rows))
            self.assertTrue(all(not hasattr(row, "bale_user_id") for row in rows))

    def test_feature_disable_fails_closed_for_menu_and_public_page(self):
        with session_scope() as db:
            tenant = db.query(Tenant).filter(Tenant.bot_id == "smart_share_fixture").one()
            db.add(TenantFeature(tenant_id=tenant.id, feature_key="assistant_sharing", enabled=False, updated_by=None))
        self.assertIsNone(share_payload_for_bot("smart_share_fixture"))
        self.assertFalse(record_share_event(bot_id="smart_share_fixture", event_type="view", visitor_hint="blocked"))

    def test_public_page_without_logo_and_event_endpoint(self):
        with session_scope() as db:
            tenant = db.query(Tenant).filter(Tenant.bot_id == "smart_share_fixture").one()
            db.query(TenantFeature).filter(TenantFeature.tenant_id == tenant.id).delete()
        payload = share_payload_for_bot("smart_share_fixture", bale_user_id="page-user")
        from fastapi.testclient import TestClient
        from apps.web.main import app
        with TestClient(app) as client:
            page = client.get("/share/smart_advisor", params={"ref": payload["referral_code"]})
            self.assertEqual(page.status_code, 200)
            self.assertNotIn('property="og:image"', page.text)
            event = client.post("/api/share/smart_advisor/event", json={"event": "copy", "ref": payload["referral_code"], "source": "browser"})
            self.assertEqual(event.status_code, 200)
            share_sheet = client.post("/api/share/smart_advisor/event", json={"event": "share_sheet_request", "ref": payload["referral_code"], "source": "browser"})
            self.assertEqual(share_sheet.status_code, 200)
            with session_scope() as db:
                self.assertEqual(share_stats(db, "smart_share_fixture")["share_sheet_request"], 1)
            for variant in ("logo", "square", "story", "og"):
                image = client.get("/share/smart_advisor/image", params={"variant": variant, "ref": payload["referral_code"]})
                self.assertEqual(image.status_code, 404)


if __name__ == "__main__":
    unittest.main()

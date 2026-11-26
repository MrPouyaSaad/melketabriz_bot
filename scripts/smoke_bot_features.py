"""Isolated feature-flag regressions; no Bale calls or production data."""
from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
TEMP = tempfile.TemporaryDirectory(prefix="advisor24-features-")
os.environ.update(DATABASE_URL=f"sqlite:///{(Path(TEMP.name) / 'features.db').as_posix()}",
                  APP_SECRET_KEY="isolated-bot-feature-key", APP_BASE_URL="http://testserver",
                  BOT_DATA_DIR=TEMP.name, BOT_RUNTIME_ID="feature_bot_a")

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import select  # noqa: E402
from sqlalchemy.dialects.postgresql import dialect as pg_dialect  # noqa: E402
from sqlalchemy.schema import CreateTable  # noqa: E402
from core.db import Base, engine, init_db, session_scope  # noqa: E402
from core.feature_flags import FEATURES, enabled_for_bot, feature_states, set_feature  # noqa: E402
from core.models import AdminAudit, BaleBotIdentity, Owner, Tenant, TenantFeature  # noqa: E402
from core.security import issue_csrf, issue_session  # noqa: E402
from core.settings import CSRF_COOKIE, SESSION_COOKIE  # noqa: E402
from apps.web import main as web  # noqa: E402
from bot import callbacks, keyboards  # noqa: E402


class FeatureFlags(unittest.TestCase):
    def setUp(self):
        Base.metadata.drop_all(engine)
        init_db()
        with session_scope() as db:
            admin = Owner(username="admin", password_hash="unused", role="superadmin")
            owner_a = Owner(username="owner-a", password_hash="unused", role="owner")
            owner_b = Owner(username="owner-b", password_hash="unused", role="owner")
            db.add_all([admin, owner_a, owner_b]); db.flush()
            db.add_all([Tenant(bot_id="feature_bot_a", display_name="بات الف", owner_id=owner_a.id, status="active"),
                        Tenant(bot_id="feature_bot_b", display_name="بات ب", owner_id=owner_b.id, status="active")])
            self.admin_id, self.owner_a_id, self.owner_b_id = admin.id, owner_a.id, owner_b.id
        self.client = TestClient(web.app, raise_server_exceptions=False)
        self.csrf = issue_csrf()
        self.client.cookies.set(CSRF_COOKIE, self.csrf)
        self.login(self.admin_id, "superadmin")

    def tearDown(self):
        self.client.close()

    def login(self, owner_id: int, role: str):
        self.client.cookies.set(SESSION_COOKIE, issue_session(owner_id, role, 600))

    def save(self, bot_id="feature_bot_a", **overrides):
        values = {feature.key: "on" for feature in FEATURES if feature.default}
        values.update(overrides)
        return self.client.post(f"/admin/bots/{bot_id}/features",
                                data={"csrf_token": self.csrf, "confirm_changes": "yes", **values},
                                follow_redirects=False)

    def test_registry_and_compatible_defaults(self):
        self.assertEqual(len(FEATURES), 10)
        self.assertTrue(enabled_for_bot("feature_bot_a", "story_builder"))
        self.assertFalse(enabled_for_bot("feature_bot_a", "property_pdf"))
        self.assertEqual({item.key for item in FEATURES}, {
            "assistant_sharing",
            "property_comparison", "property_pdf", "property_favorites", "property_alerts",
            "scheduled_channel_publishing", "property_analytics", "property_qr",
            "story_builder", "golden_property_scoring"})

    def inventory(self, path, **params):
        """Capture real authenticated HTTP/template context, not a substitute query."""
        contexts = []
        original = web._user_template

        def capture(*args, **kwargs):
            contexts.append(kwargs)
            return original(*args, **kwargs)

        with patch.object(web, "_user_template", side_effect=capture):
            response = self.client.get(path, params=params)
        self.assertEqual(response.status_code, 200, response.text[:200])
        return response, contexts[-1]

    def test_inventory_real_test_bot_without_owner_or_flags(self):
        with session_scope() as db:
            bot = Tenant(bot_id="test_bot", display_name="بات تست",
                         environment="test", status="connection_verified",
                         config_json=json.dumps({"advisor_name": "عمو پویا", "connection_status": "verified", "runtime_status": "running"}))
            db.add(bot); db.flush()
            db.add(BaleBotIdentity(tenant_id=bot.id, bale_bot_id="1879821499", username="amoopouya1bot"))
        response, features = self.inventory("/admin/bot-features", environment="test", q="amoopouya1bot")
        _, management = self.inventory("/admin/bots", environment="test", q="amoopouya1bot")
        self.assertEqual([x["bot_id"] for x in features["bots"]], ["test_bot"])
        self.assertEqual([x["bot_id"] for x in management["bots"]], ["test_bot"])
        self.assertIn("دستیار هوشمند عمو پویا", response.text)
        self.assertIn("@amoopouya1bot", response.text)
        self.assertIn('href="/admin/bots/test_bot"', response.text)
        self.assertIn('href="/admin/bots/test_bot/features"', response.text)
        self.assertNotIn('/admin/bots/1879821499', response.text)
        self.assertEqual(features["bots"][0]["runtime"], "running")
        self.assertEqual(features["bots"][0]["enabled"], sum(item.default for item in FEATURES))
        with session_scope() as db:
            self.assertEqual(db.query(TenantFeature).count(), 0)
            self.assertIsNone(db.scalar(select(Tenant).where(Tenant.bot_id == "test_bot")).owner_id)

    def test_inventory_equivalent_filters_pagination_and_no_duplicates(self):
        with session_scope() as db:
            db.add_all([Tenant(bot_id=f"inventory_{i:02}", display_name=f"مشاور {i}",
                               environment="test", status="active") for i in range(23)])
            db.add_all([Tenant(bot_id="inventory_sales", display_name="فروش", bot_type="sales", environment="test"),
                        Tenant(bot_id="inventory_archived", display_name="بایگانی", environment="test", status="archived")])
        # Bootstrap is an existing main-management behavior, not a feature-page write.
        self.client.get("/admin/bots")
        seen = []
        for page in range(1, 6):
            params = dict(environment="test", category="advisor", q="inventory_", page=page, page_size=5)
            _, management = self.inventory("/admin/bots", **params)
            _, features = self.inventory("/admin/bot-features", **params)
            ids = [x["bot_id"] for x in features["bots"]]
            self.assertEqual(ids, [x["bot_id"] for x in management["bots"]])
            self.assertEqual(features["pagination"]["pages"], 5)
            if page < 5:
                self.assertIn("environment=test", features["pagination"]["next"])
                self.assertIn("page_size=5", features["pagination"]["next"])
            seen.extend(ids)
        self.assertEqual(len(seen), 23)
        self.assertEqual(len(set(seen)), 23)
        for params in [dict(environment="test", category="sales"), dict(environment="production"),
                       dict(environment="test", q="inventory_19")]:
            _, management = self.inventory("/admin/bots", **params)
            _, features = self.inventory("/admin/bot-features", **params)
            self.assertEqual([x["bot_id"] for x in features["bots"]], [x["bot_id"] for x in management["bots"]])

    def test_inventory_does_not_write_or_hide_legacy_by_name(self):
        with session_scope() as db:
            tenant = db.scalar(select(Tenant).where(Tenant.bot_id == "feature_bot_a"))
            set_feature(db, tenant, "property_pdf", True, self.admin_id)
            db.add(Tenant(bot_id="event_smoke_a", display_name="A", status="active"))
        with session_scope() as db:
            before = [(x.id, x.bot_id, x.config_json, x.owner_id, x.status) for x in db.scalars(select(Tenant)).all()]
            flags = [(x.id, x.tenant_id, x.feature_key, x.enabled, x.updated_at) for x in db.scalars(select(TenantFeature)).all()]
            audit_count = db.query(AdminAudit).count()
        _, context = self.inventory("/admin/bot-features")
        self.assertIn("event_smoke_a", [x["bot_id"] for x in context["bots"]])
        self.assertEqual(next(x for x in context["bots"] if x["bot_id"] == "feature_bot_a")["enabled"], 3)
        with session_scope() as db:
            self.assertEqual(before, [(x.id, x.bot_id, x.config_json, x.owner_id, x.status) for x in db.scalars(select(Tenant)).all()])
            self.assertEqual(flags, [(x.id, x.tenant_id, x.feature_key, x.enabled, x.updated_at) for x in db.scalars(select(TenantFeature)).all()])
            self.assertEqual(audit_count, db.query(AdminAudit).count())

    def test_inventory_known_fixture_exclusion_matches_management(self):
        with session_scope() as db:
            fixture = Tenant(bot_id="reporter_smoke_tenant", display_name="Reporter Smoke Tenant", environment="test")
            db.add(fixture); db.flush()
            db.add(BaleBotIdentity(tenant_id=fixture.id, bale_bot_id="advisor-smoke-id", username="advisor_smoke"))
        self.client.get("/admin/bots")
        for path in ("/admin/bots", "/admin/bot-features"):
            _, context = self.inventory(path, environment="test")
            self.assertNotIn("reporter_smoke_tenant", [x["bot_id"] for x in context["bots"]])
            self.assertEqual(context["hidden_fixtures"], 1)

    def test_admin_save_is_independent_audited_and_idempotent(self):
        listing = self.client.get("/admin/bot-features")
        self.assertEqual(listing.status_code, 200)
        self.assertIn("بات الف", listing.text)
        page = self.client.get("/admin/bots/feature_bot_a/features")
        self.assertEqual(page.status_code, 200)
        self.assertIn("مدیریت امکانات بات", page.text)
        self.assertIn("story_builder", page.text)
        response = self.save(story_builder="", property_pdf="on")
        self.assertEqual(response.status_code, 303)
        self.assertFalse(enabled_for_bot("feature_bot_a", "story_builder"))
        self.assertTrue(enabled_for_bot("feature_bot_a", "property_pdf"))
        self.assertTrue(enabled_for_bot("feature_bot_b", "story_builder"))
        with session_scope() as db:
            self.assertEqual(db.query(AdminAudit).filter_by(action="bot.feature.changed").count(), 2)
        self.save(story_builder="", property_pdf="on")
        with session_scope() as db:
            self.assertEqual(db.query(AdminAudit).filter_by(action="bot.feature.changed").count(), 2)
            self.assertEqual(db.query(TenantFeature).count(), 2)

    def test_owner_read_only_and_tenant_isolation(self):
        self.login(self.owner_a_id, "owner")
        self.assertEqual(self.client.get("/panel/features").status_code, 200)
        self.assertIn("بات الف", self.client.get("/panel/features").text)
        self.assertNotIn("بات ب", self.client.get("/panel/features").text)
        self.assertEqual(self.client.get("/api/tenants/feature_bot_a/features").status_code, 200)
        self.assertEqual(self.client.get("/api/tenants/feature_bot_b/features").status_code, 403)
        self.assertEqual(self.save().status_code, 403)
        self.assertEqual(self.client.get("/admin/bot-features").status_code, 403)

    def test_csrf_and_confirmation_required(self):
        self.assertEqual(self.client.post("/admin/bots/feature_bot_a/features",
                                         data={"confirm_changes": "yes"}).status_code, 403)
        self.assertEqual(self.client.post("/admin/bots/feature_bot_a/features",
                                         data={"csrf_token": self.csrf}).status_code, 400)
        self.assertEqual(self.client.post("/admin/bots/feature_bot_a/features",
                                         data={"csrf_token": self.csrf, "confirm_changes": "yes",
                                               "unknown_feature": "on"}).status_code, 400)
        self.assertTrue(enabled_for_bot("feature_bot_a", "story_builder"))

    def test_story_keyboard_and_callback_blocked(self):
        with session_scope() as db:
            tenant = db.scalar(select(Tenant).where(Tenant.bot_id == "feature_bot_a"))
            set_feature(db, tenant, "story_builder", False, self.admin_id)
        markup = keyboards.pick_kb("48003")
        self.assertNotIn("story_48003", str(markup))
        self.assertNotIn("story_48003", str(keyboards.liked_kb("48003")))
        call = SimpleNamespace(data="story_48003")
        with patch.object(callbacks, "answer", new_callable=AsyncMock) as answer, \
                patch.object(callbacks, "cb_story", new_callable=AsyncMock) as story:
            asyncio.run(callbacks.handle_callback(call))
            answer.assert_awaited_once()
            story.assert_not_awaited()
        with session_scope() as db:
            tenant = db.scalar(select(Tenant).where(Tenant.bot_id == "feature_bot_a"))
            set_feature(db, tenant, "story_builder", True, self.admin_id)
        self.assertIn("story_48003", str(keyboards.pick_kb("48003")))

    def test_repeatable_migration_and_postgresql_ddl(self):
        from scripts.migrate_bot_features import main as migrate
        migrate()
        migrate()
        ddl = str(CreateTable(TenantFeature.__table__).compile(dialect=pg_dialect()))
        self.assertIn("tenant_features", ddl)
        self.assertIn("uq_tenant_feature", ddl)


if __name__ == "__main__":
    result = unittest.main(verbosity=2, exit=False).result
    engine.dispose()
    TEMP.cleanup()
    sys.exit(0 if result.wasSuccessful() else 1)

"""Focused regression tests for stable public code links.

Uses a disposable SQLite database and synthetic identities only. No Bale API,
worker, publishing action, or production database is contacted.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
TEMP = tempfile.TemporaryDirectory(prefix="advisor-editable-links-")
os.environ.update(
    DATABASE_URL="sqlite:///" + str(Path(TEMP.name) / "links.sqlite").replace("\\", "/"),
    AUTO_SCHEMA="true",
    APP_BASE_URL="http://testserver",
    BOT_DATA_DIR=TEMP.name,
)

from core.db import Base, engine, init_db, session_scope  # noqa: E402
from core import management  # noqa: E402
from core.management_access import AccessDenied, Actor  # noqa: E402
from core.models import BaleBotIdentity, BaleOwnerIdentity, BotSearchLink, Owner, Tenant  # noqa: E402
from core.security import hash_password  # noqa: E402


class EditableCodeLinkTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        init_db()

    def setUp(self):
        with engine.begin() as connection:
            for table in reversed(Base.metadata.sorted_tables):
                connection.execute(table.delete())
        with session_scope() as db:
            owner = Owner(username="link-owner", password_hash=hash_password("test"), role="owner")
            other = Owner(username="other-owner", password_hash=hash_password("test"), role="owner")
            db.add_all([owner, other])
            db.flush()
            self.owner_id, self.other_owner_id = owner.id, other.id
            self.tenants = {}
            for bot_id, owner_id, bale_id in (("links-a", owner.id, "101"), ("links-b", other.id, "202")):
                tenant = Tenant(
                    bot_id=bot_id, display_name=bot_id, bot_type="advisor", status="active",
                    owner_id=owner_id, config_json=json.dumps({"bale_owner_id": bale_id, "code_links_max_codes": 12}),
                )
                db.add(tenant)
                db.flush()
                db.add(BaleOwnerIdentity(
                    tenant_id=tenant.id, owner_id=owner_id, bale_user_id=bale_id,
                    status="verified", verification_method="admin_mapping", verified_by=owner_id,
                ))
                db.add(BaleBotIdentity(tenant_id=tenant.id, bale_bot_id=bot_id, username=f"{bot_id.replace('-', '')}_bot"))
                self.tenants[bot_id] = tenant.id
        self.actor = Actor(account_id=self.owner_id)
        self.other_actor = Actor(account_id=self.other_owner_id)
        self.marker_calls = []
        self.cache_patches = [
            patch.object(management, "mark_link_preparing", side_effect=self._mark),
            patch.object(management, "link_status", return_value={"status": "preparing"}),
        ]
        for item in self.cache_patches:
            item.start()

    def tearDown(self):
        for item in reversed(self.cache_patches):
            item.stop()

    def _mark(self, bot_id, short_id, filters, environment):
        self.marker_calls.append((bot_id, short_id, filters, environment))
        return {"status": "preparing"}

    def tenant(self, db, bot_id="links-a"):
        return db.get(Tenant, self.tenants[bot_id])

    def test_create_edit_preserves_url_and_versioned_content(self):
        original_codes = [str(value) for value in range(100, 110)]
        with session_scope() as db:
            tenant = self.tenant(db)
            created = management.create_code_link(
                db, tenant, self.actor, original_codes, "فایل اول",
                reuse=False, cache_marker=self._mark,
            )
            row = db.query(BotSearchLink).filter_by(short_id=created["short_id"]).one()
            public_url = created["url"]
            self.assertEqual(row.content_version, 1)
            updated_codes = [*original_codes[:2], *reversed(original_codes[2:7]), "200", "201"]
            updated = management.update_link(
                db, tenant, self.actor, row.short_id,
                {"mode": "codes", "codes": updated_codes}, "فایل ویرایش‌شده", None, 1,
                cache_marker=self._mark,
            )
            self.assertEqual(updated.short_id, row.short_id)
            self.assertEqual(updated.content_version, 2)
            self.assertEqual(management.bale_link("linksa_bot", updated.short_id), public_url)
            self.assertEqual(json.loads(updated.filters_json)["codes"], list(dict.fromkeys(updated_codes)))
            self.assertEqual(self.marker_calls[-1][1], row.short_id)

    def test_stale_version_and_cross_tenant_are_rejected(self):
        with session_scope() as db:
            row_data = management.create_code_link(
                db, self.tenant(db), self.actor, ["1", "2"], "قابل ویرایش",
                reuse=False, cache_marker=self._mark,
            )
            with self.assertRaises(ValueError):
                management.update_link(
                    db, self.tenant(db), self.actor, row_data["short_id"],
                    {"mode": "codes", "codes": ["3"]}, "قدیمی", None, 99,
                    cache_marker=self._mark,
                )
            other = management.create_code_link(
                db, self.tenant(db, "links-b"), self.other_actor, ["9"], "بات دوم",
                reuse=False, cache_marker=self._mark,
            )
            with self.assertRaises(AccessDenied):
                management.update_link(
                    db, self.tenant(db, "links-b"), self.actor, other["short_id"],
                    {"mode": "codes", "codes": ["8"]}, "غیرمجاز", None, 1,
                    cache_marker=self._mark,
                )

    def test_capacity_and_backend_feature_flag_are_enforced(self):
        with session_scope() as db:
            tenant = self.tenant(db)
            with self.assertRaises(ValueError):
                management.create_code_link(
                    db, tenant, self.actor, [str(value) for value in range(13)], "بیش از ظرفیت",
                    reuse=False, cache_marker=self._mark,
                )
            tenant.config_json = json.dumps({"code_links_enabled": False, "code_links_max_codes": 12})
            with self.assertRaises(AccessDenied):
                management.create_code_link(db, tenant, self.actor, ["1"], "خاموش", reuse=False, cache_marker=self._mark)


def main() -> int:
    try:
        result = unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(EditableCodeLinkTests))
        return 0 if result.wasSuccessful() else 1
    finally:
        engine.dispose()
        TEMP.cleanup()


if __name__ == "__main__":
    raise SystemExit(main())

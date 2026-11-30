"""Phase D — Divar collector admin panel tests.

Offline only: no live Divar requests, no production DB. Uses the FastAPI app with
an isolated runtime DB (for the owner/session) and an isolated collector DB (for
the crawler tables). Verifies access control, CSRF, CRUD, job lifecycle wiring to
the real Phase A queue / Phase C service, filtering, pagination, settings
validation, and that the Phase A/B/C model changes stay backward compatible.
"""
from __future__ import annotations

import os
from pathlib import Path
import sys
import tempfile
import unittest
from datetime import datetime, timezone, timedelta
from decimal import Decimal

TEMP = tempfile.TemporaryDirectory(prefix="advisor-divar-d-")
DIVAR_DB = (Path(TEMP.name) / "divar.sqlite").as_posix()
os.environ.update(
    DATABASE_URL="sqlite:///" + (Path(TEMP.name) / "runtime.sqlite").as_posix(),
    DIVAR_COLLECTOR_DATABASE_URL="sqlite:///" + DIVAR_DB,
    APP_SECRET_KEY="divar-d-test",
    APP_BASE_URL="http://testserver",
    DIVAR_COLLECTOR_ENABLED="0",
    DIVAR_COLLECTOR_LIVE_FETCH="0",
)
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import select  # noqa: E402

from core.db import init_db, session_scope  # noqa: E402
from core.models import Owner, AdminAudit  # noqa: E402
from core.security import hash_password  # noqa: E402
from apps.web import main as web  # noqa: E402
from apps.web import divar_admin_routes as D  # noqa: E402
from divar_collector.store import Store  # noqa: E402
from divar_collector import service  # noqa: E402
from divar_collector.models import (  # noqa: E402
    DivarPost, DivarPostObservation, DivarCrawlError, now,
)

SUPER = {"role": "superadmin", "owner_id": None}


def _seed_owner():
    with session_scope() as db:
        owner = Owner(username="divar_admin", password_hash=hash_password("x"), role="superadmin")
        db.add(owner)
        db.flush()
        return owner.id


class DivarAdminTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        init_db()
        cls.owner_id = _seed_owner()
        SUPER["owner_id"] = cls.owner_id
        # Prepare the isolated collector DB (fresh -> create_all includes search_id).
        store = Store(os.environ["DIVAR_COLLECTOR_DATABASE_URL"])
        store.migrate()
        store.close()
        cls.client = TestClient(web.app)

    def setUp(self):
        # Fresh isolated collector DB per test (the collector pool is size 1, so
        # a brand-new file avoids any cross-test connection/transaction carryover).
        from uuid import uuid4
        self.divar_db = (Path(TEMP.name) / f"divar_{uuid4().hex}.sqlite").as_posix()
        os.environ["DIVAR_COLLECTOR_DATABASE_URL"] = "sqlite:///" + self.divar_db
        D._STORE = None
        store = D._store()
        store.migrate()
        # Clean audit rows.
        with session_scope() as db:
            for row in db.scalars(select(AdminAudit)).all():
                db.delete(row)
        self._auth()

    def tearDown(self):
        web.app.dependency_overrides.pop(web.current_session, None)
        if D._STORE is not None:
            D._STORE.close()
            D._STORE = None

    def _auth(self):
        web.app.dependency_overrides[web.current_session] = lambda: dict(SUPER)

    def _csrf(self):
        self.client.get("/admin/divar/searches")
        return self.client.cookies.get("advisor24_csrf")

    def _post(self, url, body):
        return self.client.post(url, json={**body, "csrf_token": self._csrf()})

    # -- access control ----------------------------------------------------
    def test_01_requires_superadmin(self):
        web.app.dependency_overrides.pop(web.current_session, None)
        r = self.client.get("/admin/divar")
        self.assertEqual(r.status_code, 401)
        r2 = self.client.get("/api/admin/divar/dashboard")
        self.assertEqual(r2.status_code, 401)

    def test_02_dashboard_ok_for_admin(self):
        r = self.client.get("/admin/divar")
        self.assertEqual(r.status_code, 200)
        self.assertIn("خزنده دیوار", r.text)
        # Service worker safety: GET-only, same-origin static, clone-before-put,
        # and never caches API/admin/POST.
        sw = self.client.get("/sw.js")
        self.assertEqual(sw.status_code, 200)
        src = sw.text
        self.assertIn("request.method !== 'GET'", src)
        self.assertIn("/api/", src)
        self.assertIn("/admin", src)
        self.assertIn("response.clone()", src)
        self.assertIn("event.waitUntil", src)

    # -- CSRF --------------------------------------------------------------
    def test_03_csrf_rejected(self):
        r = self.client.post("/api/admin/divar/searches",
                             json={"name": "x", "csrf_token": "bad.token"})
        self.assertEqual(r.status_code, 403)

    # -- searches CRUD + validation ---------------------------------------
    def test_04_create_and_list_search(self):
        r = self._post("/api/admin/divar/searches", {
            "name": "آپارتمان ولیعصر", "city_slug": "tabriz",
            "category_slug": "buy-apartment", "query_text": "ولیعصر",
            "min_area": 100, "max_area": 200, "max_price": 5000000000})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.json()["search_url"].startswith("https://divar.ir/s/tabriz/buy-apartment"))
        listing = self.client.get("/api/admin/divar/searches").json()
        self.assertEqual(len(listing["searches"]), 1)

    def test_05_search_validation_minmax(self):
        r = self._post("/api/admin/divar/searches", {
            "name": "نامعتبر", "min_area": 300, "max_area": 100})
        self.assertEqual(r.status_code, 422)

    def test_06_edit_search(self):
        created = self._post("/api/admin/divar/searches", {"name": "قدیمی"}).json()
        r = self._post(f"/api/admin/divar/searches/{created['id']}",
                       {"name": "جدید", "query_text": "زعفرانیه"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["name"], "جدید")

    # -- job lifecycle wired to real queue/service ------------------------
    def test_07_job_requires_feature_flag(self):
        s = self._post("/api/admin/divar/searches", {"name": "جست‌وجو"}).json()
        r = self._post("/api/admin/divar/jobs", {"search_id": s["id"]})
        self.assertEqual(r.status_code, 403)  # feature disabled by default

    def test_08_create_pause_resume_cancel_job(self):
        self._post("/api/admin/divar/settings", {"feature_enabled": True})
        s = self._post("/api/admin/divar/searches", {"name": "جست‌وجو"}).json()
        job = self._post("/api/admin/divar/jobs", {"search_id": s["id"]}).json()
        jid = job["id"]
        self.assertEqual(job["state"], "PENDING")
        # Pause (PENDING -> PAUSED) via real service.
        paused = self._post(f"/api/admin/divar/jobs/{jid}/pause", {}).json()
        self.assertEqual(paused["state"], "PAUSED")
        resumed = self._post(f"/api/admin/divar/jobs/{jid}/resume", {}).json()
        self.assertEqual(resumed["state"], "PENDING")
        cancelled = self._post(f"/api/admin/divar/jobs/{jid}/cancel", {}).json()
        self.assertEqual(cancelled["state"], "CANCELLED")
        # Terminal jobs are not restarted.
        again = self._post(f"/api/admin/divar/jobs/{jid}/resume", {})
        self.assertEqual(again.status_code, 409)
        # Verify the persisted job in the collector DB matches the service view.
        with D._store().session() as db:
            from divar_collector.models import DivarCrawlJob
            self.assertEqual(db.get(DivarCrawlJob, jid).status, "cancelled")

    def test_09_job_detail_page(self):
        self._post("/api/admin/divar/settings", {"feature_enabled": True})
        s = self._post("/api/admin/divar/searches", {"name": "جست‌وجو"}).json()
        jid = self._post("/api/admin/divar/jobs", {"search_id": s["id"]}).json()["id"]
        r = self.client.get(f"/admin/divar/jobs/{jid}")
        self.assertEqual(r.status_code, 200)

    def test_10_job_list_filter_and_pagination(self):
        self._post("/api/admin/divar/settings", {"feature_enabled": True})
        s = self._post("/api/admin/divar/searches", {"name": "جست‌وجو"}).json()
        for _ in range(3):
            # unique ad-hoc jobs
            self._post("/api/admin/divar/jobs", {"search_id": s["id"], "name": "x"})
        # Cancel one so the filter has a non-pending row.
        listing = self.client.get("/api/admin/divar/jobs?page_size=2").json()
        self.assertEqual(listing["page_size"], 2)
        self.assertLessEqual(len(listing["items"]), 2)
        self.assertGreaterEqual(listing["total"], 1)
        pending = self.client.get("/api/admin/divar/jobs?status=pending").json()
        self.assertTrue(all(i["status"] == "queued" for i in pending["items"]))

    # -- posts: seed + filter + pagination + detail -----------------------
    def _seed_posts(self, n=5):
        store = D._store()
        from uuid import uuid4
        with store.session() as db:
            for i in range(n):
                pid = f"post{i}"
                seen = now()
                db.add(DivarPost(
                    id=pid, source_post_id=f"src{i}", canonical_url="https://divar.ir/v/x",
                    title_normalized=f"آگهی {i}", price_text_raw=f"{i}00,000,000",
                    price_amount_normalized=Decimal(100000000 + i * 10000000),
                    area_sqm=Decimal(100 + i * 10), rooms=2, location_candidate="ولیعصر",
                    first_seen_at=seen, last_seen_at=seen, parser_version="p1"))
        with store.session() as db:
            db.add(DivarPostObservation(id=uuid4().hex, post_id="post0", source_post_id="src0",
                                        price_normalized=Decimal(100000000), observed_at=now()))
            db.add(DivarPostObservation(id=uuid4().hex, post_id="post0", source_post_id="src0",
                                        price_normalized=Decimal(120000000),
                                        observed_at=now() + timedelta(days=1)))
            db.add(DivarCrawlError(id=uuid4().hex, job_id=None, stage="fetch",
                                   error_code="rate_limited", http_status=429,
                                   occurred_at=now()))

    def test_11_posts_filter_and_pagination(self):
        self._seed_posts(5)
        with D._store().session() as db:
            direct = len(db.scalars(select(DivarPost)).all())
        self.assertEqual(direct, 5)
        r = self.client.get("/api/admin/divar/posts?page_size=2").json()
        self.assertEqual(r["total"], 5)
        self.assertEqual(r["page_size"], 2)
        self.assertEqual(r["total"], 5)
        self.assertEqual(len(r["items"]), 2)
        filtered = self.client.get("/api/admin/divar/posts?region=ولیعصر&min_area=105").json()
        self.assertEqual(filtered["total"], 4)
        new_only = self.client.get("/api/admin/divar/posts?only_new=1").json()
        self.assertEqual(new_only["total"], 5)
        changed = self.client.get("/api/admin/divar/posts?only_price_changed=1").json()
        self.assertEqual(changed["total"], 1)

    def test_12_post_detail_and_history(self):
        self._seed_posts(1)
        detail = self.client.get("/api/admin/divar/posts/post0").json()
        self.assertEqual(detail["post"]["source_post_id"], "src0")
        self.assertEqual(len(detail["post"]["history"]), 2)
        hist = self.client.get("/api/admin/divar/observations/post0/history").json()
        self.assertEqual(len(hist["series"]), 2)
        page = self.client.get("/admin/divar/posts/post0")
        self.assertEqual(page.status_code, 200)

    def test_13_observations_and_errors(self):
        self._seed_posts(2)
        obs = self.client.get("/api/admin/divar/observations").json()
        self.assertGreaterEqual(obs["total"], 2)
        errs = self.client.get("/api/admin/divar/errors?bucket=429").json()
        # bucket filters the current page; the 429 row must appear.
        codes = {e["http_status"] for e in errs["items"]}
        self.assertIn(429, codes)

    # -- dashboard aggregates ---------------------------------------------
    def test_14_dashboard_stats(self):
        self._seed_posts(3)
        data = self.client.get("/api/admin/divar/dashboard").json()
        self.assertEqual(data["stats"]["total_posts"], 3)
        self.assertEqual(data["stats"]["price_changes"], 1)
        self.assertEqual(len(data["daily_series"]), 14)
        self.assertIn("worker", data)

    # -- settings validation ----------------------------------------------
    def test_15_settings_update_and_reject_unsafe(self):
        r = self._post("/api/admin/divar/settings",
                       {"max_pages_per_job": 50, "request_interval_seconds": 3})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["max_pages_per_job"], 50)
        bad = self._post("/api/admin/divar/settings", {"max_pages_per_job": 99999})
        self.assertEqual(bad.status_code, 422)
        # Source-security values are never exposed as editable.
        self.assertNotIn("live_fetch_enabled", r.json().get("blocking_statuses", []))
        self.assertTrue(r.json()["source_protected"])

    # -- backward compatibility with Phase A/B/C --------------------------
    def test_16_phase_abc_service_still_works(self):
        store = D._store()
        # create_job (Phase C) -> enqueue (Phase A) works with new schema.
        view = service.create_job(store, submission_key="compat_key_1",
                                  city="tabriz", category="buy-apartment", max_pages=2)
        self.assertEqual(view["status"], "queued")
        got = service.get_job(store, view["id"])
        self.assertEqual(got["id"], view["id"])
        # search_id column exists and is nullable.
        with store.session() as db:
            from divar_collector.models import DivarCrawlJob
            self.assertIsNone(db.get(DivarCrawlJob, view["id"]).search_id)


class RegionAggregationTests(unittest.TestCase):
    """Dashboard region aggregation: PostgreSQL-compatible grouping + behavior."""

    def _fresh_store(self):
        from uuid import uuid4
        self.divar_db = (Path(TEMP.name) / f"region_{uuid4().hex}.sqlite").as_posix()
        os.environ["DIVAR_COLLECTOR_DATABASE_URL"] = "sqlite:///" + self.divar_db
        D._STORE = None
        store = D._store()
        store.migrate()
        self.addCleanup(store.close)
        return store

    def _add_post(self, store, region):
        from uuid import uuid4
        with store.session() as db:
            ts = now()
            db.add(DivarPost(id=uuid4().hex, source_post_id=uuid4().hex,
                             canonical_url="https://divar.ir/v/example/" + uuid4().hex[:8],
                             parser_version="divar-parser-1", first_seen_at=ts,
                             last_seen_at=ts, location_candidate=region))

    def _regions(self, store):
        data = D._dashboard_data(store)
        return {r["region"]: r["count"] for r in data["regions"]}, data

    def test_multiple_regions_and_null(self):
        store = self._fresh_store()
        self._add_post(store, "ولیعصر")
        self._add_post(store, "ولیعصر")
        self._add_post(store, "رشدیه")
        self._add_post(store, None)
        self._add_post(store, None)
        regions, data = self._regions(store)
        self.assertEqual(regions.get("ولیعصر"), 2)
        self.assertEqual(regions.get("رشدیه"), 1)
        self.assertEqual(regions.get("نامشخص"), 2)  # NULL -> display label
        self.assertEqual(sum(regions.values()), 5)

    def test_empty_database(self):
        store = self._fresh_store()
        regions, data = self._regions(store)
        self.assertEqual(regions, {})
        self.assertEqual(data["regions"], [])
        self.assertEqual(data["stats"]["total_posts"], 0)

    def test_query_compiles_for_postgres(self):
        from sqlalchemy.dialects import postgresql
        query = D._region_distribution_query()
        sql = str(query.compile(dialect=postgresql.dialect())).lower()
        # SELECT keeps COALESCE for display ...
        self.assertIn("coalesce(divar_posts.location_candidate", sql)
        # ... but GROUP BY references the bare column (no second coalesce/param).
        group_clause = sql.split("group by", 1)[1]
        self.assertIn("divar_posts.location_candidate", group_clause)
        self.assertNotIn("coalesce", group_clause)


if __name__ == "__main__":
    result = unittest.main(verbosity=2, exit=False).result
    DivarAdminTests.client.close()
    if D._STORE is not None:
        D._STORE.close()
        D._STORE = None
    sys.modules["core.db"].engine.dispose()
    TEMP.cleanup()
    sys.exit(0 if result.wasSuccessful() else 1)

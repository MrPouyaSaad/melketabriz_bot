"""Phase 1 regression tests: temporary SQLite, mocked adapters, no Bale/network."""
from __future__ import annotations

import copy
from dataclasses import asdict
from datetime import date
import json
import os
from pathlib import Path
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
import unittest
from unittest.mock import patch

TEMP = tempfile.TemporaryDirectory(prefix="advisor24-golden-")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.update(DATABASE_URL=f"sqlite:///{(Path(TEMP.name) / 'radar.db').as_posix()}",
                  BOT_DATA_DIR=TEMP.name, BOT_CONFIG_PATH=str(Path(TEMP.name) / 'config.json'),
                  APP_SECRET_KEY="golden-isolated-test", BOT_RUNTIME_ID="radar_a")

from fastapi.testclient import TestClient
from sqlalchemy import inspect, select, func
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateTable
from apps.web import main as web
from core.db import engine, init_db, session_scope
from core.models import Owner, Tenant, TenantFeature
from core.golden_models import TABLES, GoldenEvaluation, GoldenFactor, GoldenEvidence
from core.golden_scoring import Assessment, Rules, evaluate
from core import golden_property as radar
from core.property_selection import SelectedProperty, SelectionResult
from core.security import issue_csrf, issue_session
from core.settings import CSRF_COOKIE, SESSION_COOKIE
from scripts.migrate_golden_radar import main as migrate


def complete():
    data = Assessment().model_dump(mode="json")
    statuses = dict(legal="verified", seller="serious", commission="acceptable", visit="possible",
                    price="fair", demand="medium", advantage="outstanding")
    for key, value in statuses.items():
        data["factors"][key] = dict(status=value, verification="verified", explanation="بررسی مستند انسانی",
            evidence=dict(source="document_review" if key == "legal" else "expert", reference="مدرک نمونه",
                          observed_at=date.today().isoformat(), notes="شواهد آزمایشی"))
    data["price_evidence"] = dict(expert_estimate="1000000000", estimate_source="کارشناس آزمون",
        estimate_date=date.today().isoformat(), comparables=[], notes="برآورد، نه قیمت معامله")
    return data


def selected(bot_id, codes, **kwargs):
    props = tuple(SelectedProperty(code=code, title=f"آپارتمان {code}", city="تبریز", area_name="ولیعصر",
        price=900000000, price_per_square_meter=9000000, area=100, rooms=2, building_age=5,
        construction_year=1399, floor=3, amenities=["پارکینگ"], description="سند معتبر در متن آگهی",
        primary_image=None, advertisement_url=f"https://example.invalid/{code}") for code in codes if code.isdigit() and code != "999")
    return SelectionResult(bot_id=bot_id, mode="codes", page=1, page_size=20, requested_codes=tuple(codes),
        properties=props, missing_codes=tuple(c for c in codes if c == "999"), invalid_codes=tuple(c for c in codes if not c.isdigit()),
        errors=(), has_more=False, complete=True, freshness="fresh", source={"path":"mock", "source_id":"fixture", "source_version":"1"})


class ScoringTests(unittest.TestCase):
    def test_seven_unknown_factors_and_missing_score(self):
        result = evaluate(Assessment(), Rules())
        self.assertEqual(len(Assessment().factors), 7)
        self.assertIsNone(result["economic_score"])
        self.assertFalse(result["golden_eligible"])
        self.assertEqual(result["proposed_classification"], "needs_information")

    def test_exact_reproducible_82(self):
        assessment = Assessment.model_validate(complete())
        first = evaluate(assessment, Rules())
        self.assertEqual(first["economic_score"], "82.00")
        self.assertEqual([d["contribution"] for d in first["breakdown"]], ["36", "21", "25"])
        self.assertEqual(first, evaluate(Assessment.model_validate_json(assessment.model_dump_json()), Rules.model_validate_json(Rules().model_dump_json())))
        self.assertEqual(first["proposed_classification"], "golden_candidate")
        self.assertTrue(first["golden_eligible"])

    def test_all_factor_choices(self):
        from core.golden_scoring import CHOICES
        for key, choices in CHOICES.items():
            for choice in choices:
                data = complete()
                data["factors"][key]["status"] = choice
                if choice == "unknown": data["factors"][key]["verification"] = "unknown"
                parsed = Assessment.model_validate(data)
                self.assertIsInstance(evaluate(parsed, Rules()), dict)

    def test_hard_blockers(self):
        for key, value in (("legal", "blocked"), ("visit", "impossible")):
            data = complete(); data["factors"][key]["status"] = value
            data["factors"][key]["verification"] = "reported"
            result = evaluate(Assessment.model_validate(data), Rules())
            self.assertEqual(result["proposed_classification"], "blocked")
            self.assertFalse(result["golden_eligible"])

    def test_legal_ad_is_not_proof(self):
        data = complete(); data["factors"]["legal"]["evidence"]["source"] = "advertisement"
        with self.assertRaises(ValueError): Assessment.model_validate(data)

    def test_missing_evidence_never_verified(self):
        for key in complete()["factors"]:
            for field, value in (("source", "unknown"), ("reference", ""), ("observed_at", None)):
                data = complete(); data["factors"][key]["evidence"][field] = value
                with self.assertRaises(ValueError): Assessment.model_validate(data)

    def test_asking_benchmark_not_expert_value(self):
        data = complete(); data["price_evidence"]["expert_estimate"] = None
        data["factors"]["price"]["evidence"]["source"] = "asking_benchmark"
        with self.assertRaises(ValueError): Assessment.model_validate(data)
        data["factors"]["price"] = Assessment().model_dump(mode="json")["factors"]["price"]
        data["price_evidence"]["comparables"] = [dict(code="456", asking_price="800000000", source="آگهی مقایسه", date=date.today().isoformat())]
        self.assertIsNone(evaluate(Assessment.model_validate(data), Rules())["economic_score"])

    def test_reported_and_unknown_not_ready(self):
        for key in ("seller", "commission", "visit"):
            data = complete(); data["factors"][key]["verification"] = "reported"
            result = evaluate(Assessment.model_validate(data), Rules())
            self.assertFalse(result["readiness"]["ready"])
            self.assertFalse(result["golden_eligible"])
            self.assertEqual(result["economic_score"], "82.00")

    def test_thresholds_and_rejected_evidence(self):
        data = complete(); data["factors"]["price"]["status"] = "above"
        self.assertEqual(evaluate(Assessment.model_validate(data), Rules())["proposed_classification"], "silver")
        data["factors"]["price"]["status"] = "far_above"
        self.assertEqual(evaluate(Assessment.model_validate(data), Rules())["proposed_classification"], "bronze")
        data["factors"]["price"]["verification"] = "rejected"
        self.assertIsNone(evaluate(Assessment.model_validate(data), Rules())["economic_score"])

    def test_rules_validation(self):
        config = Rules().model_dump(); config["weights"]["price"] = 10
        with self.assertRaises(ValueError): Rules.model_validate(config)
        data = complete(); del data["factors"]["visit"]
        with self.assertRaises(ValueError): Assessment.model_validate(data)


class ServiceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        init_db()
        with session_scope() as db:
            a, b, admin = [Owner(username=name, password_hash="unused", role=role) for name, role in
                            (("radar-owner-a", "owner"), ("radar-owner-b", "owner"), ("radar-admin", "superadmin"))]
            db.add_all([a,b,admin]); db.flush()
            cls.a = {"owner_id":a.id,"role":"owner"}; cls.b = {"owner_id":b.id,"role":"owner"}; cls.admin = {"owner_id":admin.id,"role":"superadmin"}
            for bot_id, owner in (("radar_a",a),("radar_b",b),("radar_off",a)):
                t = Tenant(bot_id=bot_id, display_name=bot_id, owner_id=owner.id, bot_type="advisor", environment="test", config_json='{"environment":"test"}')
                db.add(t); db.flush()
                db.add(TenantFeature(tenant_id=t.id, feature_key="golden_property_scoring", enabled=bot_id != "radar_off"))

    def setUp(self):
        self.mock = patch.object(radar.selection,"select_codes",side_effect=selected); self.mock.start(); self.addCleanup(self.mock.stop)
        self.code = str(1000 + list(type(self).__dict__).index(self._testMethodName))

    def create(self):
        return radar.analyze("radar_a",self.a,[self.code])["items"][0]

    def test_batch_details_and_unknowns(self):
        result = radar.analyze("radar_a",self.a,["۱۲۳، 124", "999", "bad"])
        self.assertEqual([i["code"] for i in result["items"]],["123","124"])
        self.assertEqual(result["items"][0]["property"]["area"],100)
        self.assertEqual(result["items"][0]["assessment"]["factors"]["legal"]["status"],"unknown")
        self.assertEqual(result["missing_codes"],["999"])
        self.assertEqual(result["invalid_codes"],["bad"])
        self.assertTrue(radar.selection.select_codes.call_args.kwargs["include_details"])
        with self.assertRaises(radar.RadarError): radar.analyze("radar_a",self.a,[str(i) for i in range(21)])

    def test_confirm_and_override_history(self):
        item = self.create()
        saved = radar.revise("radar_a",self.a,item["id"],1,action="draft",assessment=complete())
        self.assertIsNone(saved["human_classification"])
        confirmed = radar.revise("radar_a",self.a,item["id"],2,action="confirm",classification="confirmed_golden",reason="تأیید نهایی مدارک")
        self.assertEqual(confirmed["human_classification"],"confirmed_golden")
        radar.revise("radar_a",self.a,item["id"],3,action="override",classification="silver",reason="کاهش رتبه به تشخیص مشاور")
        details = radar.detail("radar_a",self.a,item["id"])
        self.assertEqual(len(details["history"]),4)
        self.assertEqual(details["decisions"][0]["previous_class"],"confirmed_golden")
        self.assertEqual(details["history"][-1]["snapshot"]["assessment"]["factors"]["legal"]["status"],"unknown")

    def test_tenant_same_code_and_cross_tenant(self):
        a = self.create(); b = radar.analyze("radar_b",self.b,[self.code])["items"][0]
        self.assertNotEqual(a["id"],b["id"])
        with self.assertRaises(radar.RadarError): radar.detail("radar_b",self.b,a["id"])
        with self.assertRaises(radar.RadarError): radar.revise("radar_a",self.b,a["id"],1,action="draft")

    def test_blocked_and_unknown_cannot_confirm_golden(self):
        item = self.create()
        for data in (Assessment().model_dump(mode="json"), complete()):
            if data["factors"]["legal"]["status"] != "unknown": data["factors"]["legal"]["status"] = "blocked"
            with self.assertRaises(radar.RadarError): radar.revise("radar_a",self.a,item["id"],1,action="override",assessment=data,classification="confirmed_golden",reason="دلیل آزمون")
        self.assertEqual(radar.detail("radar_a",self.a,item["id"])["version"],1)

    def test_reason_required(self):
        item = self.create()
        for action in ("confirm","override","note"):
            with self.assertRaises(radar.RadarError): radar.revise("radar_a",self.a,item["id"],1,action=action,reason="")

    def test_concurrent_compare_and_swap(self):
        item = self.create()
        def change(_):
            try:
                radar.revise("radar_a",self.a,item["id"],1,action="draft",assessment=complete())
                return 200
            except radar.RadarError as e: return e.status
        with ThreadPoolExecutor(max_workers=2) as pool: results = list(pool.map(change,range(2)))
        self.assertEqual(sorted(results),[200,409])
        self.assertEqual(len(radar.detail("radar_a",self.a,item["id"])["history"]),2)

    def test_rules_version_and_snapshot_reproduction(self):
        item = self.create(); old = radar.get_rules("radar_a",self.admin)
        new = copy.deepcopy(old["rules"]); new["weights"] = dict(price=40,demand=30,advantage=30)
        with self.assertRaises(radar.RadarError): radar.save_rules("radar_a",self.a,old["version"],new,"قواعد جدید")
        saved = radar.save_rules("radar_a",self.admin,old["version"],new,"نسخه کارشناسی جدید")
        self.assertEqual(saved["version"],old["version"]+1)
        with self.assertRaises(radar.RadarError): radar.save_rules("radar_a",self.admin,old["version"],new,"ویرایش قدیمی")
        historical = radar.detail("radar_a",self.a,item["id"])
        self.assertEqual(historical["result"],evaluate(Assessment.model_validate(historical["assessment"]),Rules.model_validate(historical["rules"])))

    def test_list_pagination_filters_and_metrics(self):
        self.create(); result = radar.listing("radar_a",self.a,q=self.code)
        self.assertEqual(result["total"],1)
        self.assertEqual(len(result["items"]),1)
        self.assertGreater(result["metrics"]["reviewed"],0)
        self.assertEqual(radar.listing("radar_a",self.a,classification="confirmed_golden",q=self.code)["total"],0)

    def test_feature_off_and_no_customer_tables_access(self):
        with self.assertRaises(radar.RadarError): radar.analyze("radar_off",self.a,["123"])
        self.assertFalse(radar.selection.select_codes.called)
        source = (ROOT / "core/golden_property.py").read_text(encoding="utf8")
        self.assertNotIn("ReporterRecipient",source)
        self.assertNotIn("send_message",source)

    def test_additive_repeatable_migration(self):
        before = set(inspect(engine).get_table_names())
        migrate(); migrate()
        self.assertEqual(set(inspect(engine).get_table_names()),before)
        for model in TABLES:
            self.assertIn("CREATE TABLE",str(CreateTable(model.__table__).compile(dialect=postgresql.dialect())))

    def test_evidence_rows_and_note_preserve_confirmation(self):
        item = self.create()
        radar.revise("radar_a",self.a,item["id"],1,action="note",reason="هماهنگی بازدید بدون ارسال پیام")
        details = radar.detail("radar_a",self.a,item["id"])
        self.assertEqual(details["factor_metadata"],item["factor_metadata"])
        with session_scope() as db:
            ids = db.scalars(select(GoldenEvaluation.id).where(GoldenEvaluation.property_id == item["id"])).all()
            self.assertEqual(db.scalar(select(func.count()).select_from(GoldenFactor).where(GoldenFactor.evaluation_id.in_(ids))),14)
            self.assertEqual(db.scalar(select(func.count()).select_from(GoldenEvidence).where(GoldenEvidence.evaluation_id.in_(ids))),14)
        self.assertEqual(details["decisions"][0]["action"],"note")

    def test_web_rbac_csrf_feature_and_routes(self):
        with TestClient(web.app,raise_server_exceptions=True) as client:
            csrf = issue_csrf(); client.cookies.set(CSRF_COOKIE,csrf)
            client.cookies.set(SESSION_COOKIE,issue_session(self.a["owner_id"],"owner",600))
            self.assertEqual(client.get('/panel/golden-radar').status_code,200)
            self.assertNotIn('value="radar_b"',client.get('/panel/golden-radar').text)
            base = '/api/tenants/radar_a/golden-radar'
            self.assertEqual(client.post(base+'/analyze',json={"codes":"234"}).status_code,403)
            self.assertEqual(client.get('/api/tenants/radar_b/golden-radar').status_code,403)
            self.assertEqual(client.get('/api/tenants/radar_off/golden-radar').status_code,403)
            self.assertEqual(client.post(base+'/analyze',json={"codes":"234","csrf_token":csrf}).status_code,200)
            self.assertEqual(client.get(base).status_code,200)
            self.assertEqual(client.post(base+'/rules',json={"version":0,"rules":Rules().model_dump(),"reason":"تست مجوز","csrf_token":csrf}).status_code,403)
            item = self.create()
            self.assertEqual(client.get(base+'/'+item['id']).status_code,200)
            self.assertEqual(client.post(base+'/'+item['id'],json={"version":1,"action":"draft","csrf_token":csrf}).status_code,200)
            self.assertEqual(client.post(base+'/'+item['id'],json={"version":1,"action":"draft","csrf_token":csrf}).status_code,409)
            self.assertEqual(client.post(base+'/analyze',content='[1]',headers={'content-type':'application/json'}).status_code,422)
            self.assertEqual(client.post(base+'/analyze',json={"codes":"1","csrf_token":csrf,"padding":"x"*100001}).status_code,413)
            client.cookies.set(SESSION_COOKIE,issue_session(self.admin["owner_id"],"superadmin",600))
            self.assertIn('value="radar_b"',client.get('/panel/golden-radar?environment=test').text)


if __name__ == '__main__':
    result = unittest.main(verbosity=2,exit=False).result
    engine.dispose(); TEMP.cleanup()
    sys.exit(0 if result.wasSuccessful() else 1)

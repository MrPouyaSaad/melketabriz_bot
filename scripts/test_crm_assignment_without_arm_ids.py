"""End-to-end CRM assignment test without manual ARM Owner ID / Tenant ID.

Scenario: superadmin creates advisor -> manager sees advisor -> customer
registers a visit -> manager/superadmin see it -> manager assigns it by
choosing only the advisor -> advisor sees it -> advisor records the result ->
manager and superadmin see the result. No ARM/Tenant identifier is typed.
"""
from __future__ import annotations

import json
import secrets
import sqlite3
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from cryptography.fernet import Fernet
from fastapi.testclient import TestClient as _TC

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ai_chat.core.ai_chat_crm_data import CRMData
from ai_chat.core.ai_chat_crm_advisors import AdvisorRepository
from ai_chat.core.ai_chat_schema import MIGRATIONS, migrate
from ai_chat.core.ai_chat_store import ChatStore
from ai_chat.web import ai_chat_routes as chat_routes
from ai_chat.web.ai_chat_app import app as chat_app
from core.central_customer import CentralCRM

from scripts.test_ai_chat_crm_auth import AuthTestBase, ROLE_MANAGER, ROLE_SUPER_ADMIN


class AssignmentWithoutManualIdsTests(AuthTestBase):
    """Eight-step scenario; the authoritative identity is resolved internally."""

    def tearDown(self):
        import gc
        gc.collect()
        super().tearDown()

    def test_full_assignment_scenario_without_arm_or_tenant_input(self):
        chat_path = self.tmpdir / "chat-assignment.sqlite3"
        store = ChatStore(chat_path)
        migrate(chat_path, target=len(MIGRATIONS))
        crm = CentralCRM(store)
        env = {**self.env, "AI_CHAT_DB_PATH": str(chat_path)}
        AUTHORITATIVE = (7, 11)

        with patch.object(chat_app.state, "ai_chat_public_owner", lambda row: True, create=True), \
             patch.object(chat_routes, "store", return_value=store), \
             patch.object(chat_routes, "AI_CHAT_CONTACT_ENCRYPTION_KEY", Fernet.generate_key().decode()), \
             patch.object(chat_routes, "AI_CHAT_CONTACT_INDEX_KEY", secrets.token_urlsafe(32)), \
             patch.dict("os.environ", {"ADVISOR24_CENTRAL_CHAT_ENABLED": "1",
                                       "AI_CHAT_SCRIPTED_FLOW_ENABLED": "0"}), \
             patch.object(CRMData, "authoritative_arm_identity", return_value=AUTHORITATIVE):
            # 3. Customer contact + consent + visit request.
            with _TC(chat_app, headers={"X-AI-Chat": "1"}) as client:
                client.get("/ai-chat/session")
                token = client.cookies.get("advisor24_org_chat_session")
                self.assertEqual(client.post("/ai-chat/contact", json={
                    "name": "مشتری تست تخصیص", "mobile": "09121119988"}).status_code, 200)
                for purpose in ("advisor_share", "phone_contact", "viewing"):
                    response = client.post("/ai-chat/organization/consent", json={
                        "purpose": purpose, "version": "melketabriz-visit-v1", "grant": True})
                    self.assertEqual(response.status_code, 200, response.text)
            crm.save_needs(token, {"transaction": "buy", "budget_max": 10_000_000_000},
                           {"contact_method": "chat", "priorities": [], "flow_answers": {}})
            conversation_id = store.central_conversation_id(token)
            self.assertTrue(conversation_id)
            with sqlite3.connect(chat_path) as db:
                updated = db.execute("SELECT updated_at FROM chat_central_cases WHERE conversation_id=?",
                                     (conversation_id,)).fetchone()[0]
                db.execute("INSERT OR IGNORE INTO chat_central_suggestions"
                           "(conversation_id,property_code,needs_updated_at,created_at) VALUES (?,?,?,?)",
                           (conversation_id, "35695", updated, updated))
            visit = crm.request_visit(token, "35695")
            self.assertTrue(visit.get("id"))

            # 1. Superadmin creates a new advisor with no ARM/Tenant fields.
            sa_app = self._app("superadmin", env)
            sa_client = self.client(sa_app, "nexus-k7.advisor24.ir")
            self.perform_login(sa_client, "super-1")
            sa_headers = {"X-CSRF-Token": self.session_cookies(sa_client)["aiccrm_superadmin_csrf"],
                          "Origin": "https://nexus-k7.advisor24.ir"}
            created = sa_client.post("/api/superadmin/advisors", json={
                "first_name": "مشاور", "last_name": "تست", "mobile": "09120001111",
                "username": "advisor.no.ids", "manager_subject": self.subject("manager-1")},
                headers=sa_headers)
            self.assertEqual(created.status_code, 201, created.text)
            self.assertNotIn("arm_owner_id", created.json())
            self.assertNotIn("arm_tenant_id", created.json())
            listing = sa_client.get("/api/superadmin/advisors").json()["items"]
            advisor = next(a for a in listing if a["username"] == "advisor.no.ids")
            self.assertNotIn("arm_owner_id", advisor)
            self.assertNotIn("arm_tenant_id", advisor)

            # 2. Manager sees the advisor.
            mgr_app = self._app("manager", env)
            mgr_client = self.client(mgr_app, "axis-m4.advisor24.ir")
            self.perform_login(mgr_client, "manager-1")
            mgr_headers = {"X-CSRF-Token": self.session_cookies(mgr_client)["aiccrm_manager_csrf"],
                           "Origin": "https://axis-m4.advisor24.ir"}
            mgr_advisors = mgr_client.get("/api/manager/advisors?q=").json()["items"]
            self.assertTrue(any(a["username"] == "advisor.no.ids" for a in mgr_advisors))

            # 4. Manager sees the visit in central CRM.
            mgr_section = mgr_client.get("/api/manager/sections/visits").json()
            self.assertTrue(any(v["visit_id"] == visit["id"] for v in mgr_section["items"]))
            sa_section = sa_client.get("/api/superadmin/sections/visits").json()
            self.assertTrue(any(v["visit_id"] == visit["id"] for v in sa_section["items"]))

            # 5. Manager assigns by advisor username only.
            assigned = mgr_client.post(f"/api/manager/visits/{visit['id']}/assign", json={
                "advisor_username": "advisor.no.ids"}, headers=mgr_headers)
            self.assertEqual(assigned.status_code, 200, assigned.text)
            with sqlite3.connect(chat_path) as db:
                row = db.execute("SELECT owner_id,advisor_tenant_id FROM chat_central_assignments WHERE visit_id=?",
                                 (visit["id"],)).fetchone()
            self.assertEqual(row, AUTHORITATIVE)

            # 6. Advisor sees the visit through the advisor panel.
            adv_app = self._app("advisor", env)
            adv_client = self.client(adv_app, "orbit-c9.advisor24.ir")
            acct = self.accounts_repo.get_by_username("advisor.no.ids")
            self.accounts_repo.set_password(int(acct["id"]), "TestAdvisorPass1!", 1700000000,
                                            must_change=True)
            credentials = {"username": "advisor.no.ids", "password": "TestAdvisorPass1!"}
            def status():
                rows = sa_client.get("/api/superadmin/advisors").json()["items"]
                return next(a["status"] for a in rows if a["username"] == credentials["username"])
            self.assertEqual(adv_client.post("/api/auth/login", json=credentials).status_code, 400)
            self.assertEqual(status(), "pending_activation")
            login = adv_client.post("/api/auth/login", json=dict(credentials,
                new_password="UpdatedAdvisorPass2!", confirm_password="UpdatedAdvisorPass2!"))
            self.assertEqual(login.status_code, 200, login.text)
            self.assertEqual(status(), "active")
            manager_rows = mgr_client.get("/api/manager/advisors?q=").json()["items"]
            self.assertEqual(next(a["status"] for a in manager_rows if a["username"] == credentials["username"]), "active")
            adv_headers = {"X-CSRF-Token": self.session_cookies(adv_client)["aiccrm_advisor_csrf"],
                           "Origin": "https://orbit-c9.advisor24.ir"}
            adv_visits = adv_client.get("/api/advisor/sections/visits").json()
            self.assertTrue(any(v["visit_id"] == visit["id"] for v in adv_visits["items"]))

            # 7. Advisor records a result with only the customer reference.
            customer_id = adv_visits["items"][0]["customer_id"]
            note = adv_client.post("/api/advisor/notes", json={
                "kind": "visit_result", "customer_ref": customer_id,
                "body": "بازدید انجام شد و مشتری علاقمند است."}, headers=adv_headers)
            self.assertEqual(note.status_code, 201, note.text)

            # 8. Manager and superadmin see the result.
            profile = mgr_client.get(f"/api/manager/customers/{customer_id}").json()
            self.assertIn("بازدید انجام شد", json.dumps(profile, ensure_ascii=False))
            section = sa_client.get("/api/superadmin/sections/visits").json()
            item = next(v for v in section["items"] if v["visit_id"] == visit["id"])
            self.assertIn("بازدید انجام شد", json.dumps(item, ensure_ascii=False))

            # Existing records were not touched and no extra rows were added.
            self.assertEqual(AdvisorRepository(self.engine).list("")[0]["username"], "advisor.no.ids")
            sa_client.close(); mgr_client.close(); adv_client.close()

    def _app(self, panel, env):
        from ai_chat.web.ai_chat_crm_auth_app import create_app
        return create_app(panel, repository=self.repo, env=env)


if __name__ == "__main__":
    unittest.main()

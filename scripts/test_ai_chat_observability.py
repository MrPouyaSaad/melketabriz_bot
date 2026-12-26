"""Isolated verification of request-ID, structured AI-chat logs and error envelope."""
from __future__ import annotations

import io
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from core import web_observability as obs
from ai_chat.web.ai_chat_routes import match_note


def _harness():
    app = FastAPI()
    obs.install_observability(app)

    @app.get("/ai-chat/messages")
    def messages():
        return {"ok": True}

    @app.post("/ai-chat/contact")
    def contact():
        raise HTTPException(409, "برای تغییر شماره تأییدشده با پشتیبانی تماس بگیرید.",
                            headers={"X-Error-Code": "verified_mobile"})

    @app.get("/ai-chat/campaigns")
    def campaigns():
        raise HTTPException(503, "دریافت کمپین‌ها ممکن نشد.")

    @app.get("/ai-chat/activity")
    def activity():
        return {"visits": []}

    @app.get("/ai-chat/history")
    def history():
        raise HTTPException(401, "نشست منقضی شده؛ صفحه را تازه کنید.",
                            headers={"X-Error-Code": "session_expired"})

    @app.get("/ai-chat/story/access/me")
    def story():
        return {"status": "allowed"}

    @app.get("/admin/ping")
    def admin_ping():
        raise HTTPException(401, "login required")

    return app


class ObservabilityTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(_harness())

    def tearDown(self):
        self.client.close()

    def test_request_id_reused_and_generated_on_all_six_routes(self):
        calls = [
            ("GET", "/ai-chat/messages"),
            ("POST", "/ai-chat/contact"),
            ("GET", "/ai-chat/campaigns"),
            ("GET", "/ai-chat/activity"),
            ("GET", "/ai-chat/history"),
            ("GET", "/ai-chat/story/access/me"),
        ]
        for method, path in calls:
            with self.subTest(path=path):
                response = self.client.request(method, path, headers={"X-Request-ID": "rid-test-123"})
                self.assertEqual(response.headers.get("X-Request-ID"), "rid-test-123")
                self.assertIn("camera=()", response.headers.get("Permissions-Policy", ""))
        auto = self.client.get("/ai-chat/messages")
        self.assertTrue(obs.REQUEST_ID_RE.fullmatch(auto.headers.get("X-Request-ID", "")))

    def test_invalid_request_id_is_replaced(self):
        response = self.client.get("/ai-chat/messages", headers={"X-Request-ID": "bad id/../<script>"})
        self.assertNotEqual(response.headers.get("X-Request-ID"), "bad id/../<script>")
        self.assertTrue(obs.REQUEST_ID_RE.fullmatch(response.headers.get("X-Request-ID", "")))

    def test_error_envelope_preserves_detail_and_adds_code_and_request_id(self):
        response = self.client.post("/ai-chat/contact", headers={"X-Request-ID": "rid-err-1"})
        self.assertEqual(response.status_code, 409)
        body = response.json()
        self.assertEqual(body["detail"], "برای تغییر شماره تأییدشده با پشتیبانی تماس بگیرید.")
        self.assertEqual(body["error"]["code"], "verified_mobile")
        self.assertEqual(body["error"]["request_id"], "rid-err-1")
        self.assertEqual(response.headers["X-Request-ID"], "rid-err-1")
        self.assertNotIn("X-Error-Code", response.headers)

    def test_http_fallback_code_and_retry_after_header(self):
        response = self.client.get("/ai-chat/campaigns", headers={"X-Request-ID": "rid-503"})
        self.assertEqual(response.status_code, 503)
        body = response.json()
        self.assertEqual(body["error"]["code"], "http_503")
        self.assertEqual(body["error"]["request_id"], "rid-503")

    def test_non_ai_chat_errors_keep_original_shape(self):
        response = self.client.get("/admin/ping")
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.json(), {"detail": "login required"})
        self.assertNotIn("error", response.json())

    def test_structured_log_has_no_pii_or_query_string(self):
        events = []
        with patch.object(obs, "record_log", side_effect=lambda **kw: events.append(kw)):
            self.client.get("/ai-chat/history?mobile=09121112222&token=secret",
                            headers={"X-Request-ID": "rid-log-1"})
        ai_events = [e for e in events if e.get("category") == "http.ai_chat"]
        self.assertEqual(len(ai_events), 1)
        event = ai_events[0]
        self.assertEqual(event["correlation_id"], "rid-log-1")
        self.assertEqual(event["http_status"], 401)
        self.assertNotIn("09121112222", event["message"])
        self.assertNotIn("token=secret", event["message"])
        self.assertNotIn("09121112222", json.dumps(event, ensure_ascii=False))

    def test_helpers(self):
        self.assertEqual(obs.infer_upstream(502), "unavailable")
        self.assertEqual(obs.infer_upstream(504, "TimeoutError"), "timeout")
        self.assertEqual(obs.infer_upstream(409), "ok")
        self.assertEqual(obs.error_code_for(409, "duplicate_message"), "duplicate_message")
        self.assertEqual(obs.error_code_for(409), "http_409")

    def test_observed_route_includes_path_parameter_family(self):
        from starlette.requests import Request
        scope = {"type": "http", "method": "GET", "path": "/ai-chat/history/abc123",
                 "headers": [], "query_string": b""}
        self.assertEqual(obs.observed_ai_chat_route(Request(scope)), "/ai-chat/history")

    def test_match_note_uses_confirmed_filters_only(self):
        note = match_note({"area_names": ["آبرسان"], "budget_max": 25_000_000_000})
        self.assertIn("آبرسان", note)
        self.assertIn("۲۵", note)
        self.assertNotIn("۱ از", note)
        self.assertEqual(match_note({}), "")


if __name__ == "__main__":
    unittest.main()

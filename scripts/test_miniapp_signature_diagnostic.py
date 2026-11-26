"""No-network tests for the bounded Mini App transport diagnostic."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from baleRobot import InvalidInitData, validate_init_data

from core import app_logging, miniapp
from scripts.test_bale_init_data_contract import TOKEN, signed_init_data


NONCE = "a" * 64


def transport_fingerprint(raw: str, nonce: str = NONCE) -> str:
    return hmac.new(nonce.encode("utf-8"), raw.encode("utf-8"), hashlib.sha256).hexdigest()


class MiniAppSignatureDiagnosticTests(unittest.TestCase):
    def setUp(self):
        miniapp._signature_diagnostic_events = 0
        self.environment = {
            "MINIAPP_AUTH_DIAGNOSTIC_APPROVED": "1",
            "MINIAPP_AUTH_DIAGNOSTIC_SOURCE_BOT_ID": "tenant_001",
            "MINIAPP_AUTH_DIAGNOSTIC_FEATURE": "links",
            "MINIAPP_AUTH_DIAGNOSTIC_UNTIL_EPOCH": str(int(time.time()) + 60),
        }

    def _diagnose(self, raw: str, **kwargs):
        with patch.dict(os.environ, self.environment, clear=False), \
             patch.object(app_logging, "record_log") as record:
            miniapp._diagnose_init_data_signature(
                raw, "tenant_001", TOKEN, "links", diagnostic_nonce=NONCE,
                client_fingerprint=transport_fingerprint(raw),
                source_binding_match=True, runtime_registry_match=True, **kwargs,
            )
        self.assertTrue(record.called)
        report = json.loads(record.call_args.kwargs["message"])
        self.assertEqual(set(report), {
            "transport_fingerprint_match", "official_hmac_match",
            "source_binding_match", "runtime_registry_match",
        } | ({"diagnostic_error_code"} if "diagnostic_error_code" in report else set()))
        self.assertEqual(record.call_args.kwargs["bot_id"], "tenant_001")
        return report

    def test_valid_signed_data_matches_transport_and_official_hmac(self):
        report = self._diagnose(signed_init_data())
        self.assertTrue(report["transport_fingerprint_match"])
        self.assertTrue(report["official_hmac_match"])
        self.assertTrue(report["source_binding_match"])
        self.assertTrue(report["runtime_registry_match"])

    def test_wrong_signature_does_not_change_transport_result_or_authentication(self):
        raw = signed_init_data()
        tampered = raw[:-1] + ("0" if raw[-1] != "0" else "1")
        report = self._diagnose(tampered)
        self.assertTrue(report["transport_fingerprint_match"])
        self.assertFalse(report["official_hmac_match"])
        with self.assertRaises(InvalidInitData):
            validate_init_data(tampered, TOKEN)

    def test_transport_mutation_is_detected_while_official_signature_can_remain_valid(self):
        raw = signed_init_data()
        with patch.dict(os.environ, self.environment, clear=False), \
             patch.object(app_logging, "record_log") as record:
            miniapp._diagnose_init_data_signature(
                raw, "tenant_001", TOKEN, "links", diagnostic_nonce=NONCE,
                client_fingerprint=transport_fingerprint(raw + "&transport_mutation"),
                source_binding_match=True, runtime_registry_match=True,
            )
        report = json.loads(record.call_args.kwargs["message"])
        self.assertFalse(report["transport_fingerprint_match"])
        self.assertTrue(report["official_hmac_match"])
        self.assertIsNotNone(validate_init_data(raw, TOKEN))

    def test_missing_hash_and_duplicate_fields_are_observational_only(self):
        raw = signed_init_data()
        missing_hash = "&".join(part for part in raw.split("&") if not part.startswith("hash="))
        report = self._diagnose(missing_hash)
        self.assertFalse(report["official_hmac_match"])

        duplicate = raw.replace("chat_type=private", "chat_type=private&chat_type=group", 1)
        report = self._diagnose(duplicate)
        self.assertFalse(report["official_hmac_match"])
        with self.assertRaises(InvalidInitData):
            validate_init_data(duplicate, TOKEN)

    def test_frontend_uses_raw_init_data_and_crypto_fingerprint_contract(self):
        script = (Path(__file__).parents[1] / "apps" / "web" / "static" / "js" / "miniapp.js").read_text(encoding="utf-8")
        self.assertIn("const rawInitData = webApp?.initData || '';", script)
        self.assertIn("init_data:rawInitData", script)
        self.assertIn("crypto.subtle.sign('HMAC'", script)
        template = (Path(__file__).parents[1] / "apps" / "web" / "templates" / "miniapp.html").read_text(encoding="utf-8")
        self.assertIn("data-diagnostic-transport-nonce", template)

    def test_invalid_diagnostic_input_is_bounded_and_never_persists_secrets(self):
        raw = signed_init_data()
        with patch.dict(os.environ, self.environment, clear=False), \
             patch.object(app_logging, "record_log") as record:
            miniapp._diagnose_init_data_signature(
                raw, "tenant_001", TOKEN, "links", diagnostic_nonce=NONCE,
                client_fingerprint="not-a-fingerprint", diagnostic_error_code="fingerprint_failed",
                source_binding_match=True, runtime_registry_match=None,
            )
        message = record.call_args.kwargs["message"]
        report = json.loads(message)
        self.assertEqual(report["diagnostic_error_code"], "fingerprint_failed")
        self.assertNotIn(TOKEN, message)
        self.assertNotIn("example.invalid", message)
        self.assertNotIn('"id":101', message)
        self.assertNotIn("hash=", message)
        self.assertNotIn(transport_fingerprint(raw), message)

    def test_activation_requires_exact_bot_feature_approval_and_short_window(self):
        with patch.dict(os.environ, {**self.environment, "MINIAPP_AUTH_DIAGNOSTIC_APPROVED": "0"}, clear=False):
            self.assertFalse(miniapp._signature_diagnostic_enabled("tenant_001", "links"))
        with patch.dict(os.environ, {**self.environment, "MINIAPP_AUTH_DIAGNOSTIC_SOURCE_BOT_ID": "other_bot"}, clear=False):
            self.assertFalse(miniapp._signature_diagnostic_enabled("tenant_001", "links"))
        with patch.dict(os.environ, {**self.environment, "MINIAPP_AUTH_DIAGNOSTIC_FEATURE": "publishing"}, clear=False):
            self.assertFalse(miniapp._signature_diagnostic_enabled("tenant_001", "publishing"))
        with patch.dict(os.environ, {**self.environment, "MINIAPP_AUTH_DIAGNOSTIC_UNTIL_EPOCH": str(int(time.time()) - 1)}, clear=False):
            self.assertFalse(miniapp._signature_diagnostic_enabled("tenant_001", "links"))
        with patch.dict(os.environ, self.environment, clear=False):
            self.assertFalse(miniapp._signature_diagnostic_enabled("other_bot", "links"))

    def test_nonce_is_exposed_only_for_the_approved_source_and_feature(self):
        with patch.dict(os.environ, self.environment, clear=False), \
             patch.object(miniapp, "peek_launch", return_value=(
                 SimpleNamespace(bot_id="tenant_001"), "101", {
                     "feature": "links", "source_bot_id": "tenant_001",
                     "diagnostic_transport_nonce": NONCE,
                 }
             )):
            self.assertEqual(miniapp.diagnostic_nonce_for_launch("a" * 32, "links"), NONCE)
        with patch.dict(os.environ, self.environment, clear=False), \
             patch.object(miniapp, "peek_launch", return_value=(
                 SimpleNamespace(bot_id="tenant_001"), "101", {
                     "feature": "publishing", "source_bot_id": "tenant_001",
                     "diagnostic_transport_nonce": NONCE,
                 }
             )):
            self.assertEqual(miniapp.diagnostic_nonce_for_launch("a" * 32, "links"), "")

    def test_event_budget_is_bounded(self):
        raw = signed_init_data()
        with patch.dict(os.environ, self.environment, clear=False), \
             patch.object(app_logging, "record_log") as record:
            for _ in range(miniapp._SIGNATURE_DIAGNOSTIC_MAX_EVENTS + 1):
                miniapp._diagnose_init_data_signature(
                    raw, "tenant_001", TOKEN, "links", diagnostic_nonce=NONCE,
                    client_fingerprint=transport_fingerprint(raw),
                    source_binding_match=True, runtime_registry_match=True,
                )
        self.assertEqual(record.call_count, miniapp._SIGNATURE_DIAGNOSTIC_MAX_EVENTS)


if __name__ == "__main__":
    unittest.main()

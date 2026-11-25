"""No-network tests for the bounded Mini App signature diagnostic."""
from __future__ import annotations

import json
import os
import time
import unittest
from unittest.mock import patch
from urllib.parse import parse_qsl, urlencode

from baleRobot import InvalidInitData, validate_init_data

from core import app_logging, miniapp
from scripts.test_bale_init_data_contract import TOKEN, signed_init_data


def _duplicate_preserving_fixture() -> str:
    pairs = parse_qsl(signed_init_data(), keep_blank_values=True)
    pairs = [(key, value) for key, value in pairs if key != "hash"]
    index = next(index for index, pair in enumerate(pairs) if pair[0] == "chat_type")
    pairs.insert(index + 1, ("chat_type", "group"))
    check = "\n".join(f"{key}={value}" for key, value in sorted(pairs, key=lambda pair: pair[0]))
    import hashlib
    import hmac
    secret = hmac.new(TOKEN.encode("utf-8"), b"WebAppData", hashlib.sha256).digest()
    digest = hmac.new(secret, check.encode("utf-8"), hashlib.sha256).hexdigest()
    return urlencode(pairs + [("hash", digest)], encoding="utf-8")


class MiniAppSignatureDiagnosticTests(unittest.TestCase):
    def setUp(self):
        miniapp._signature_diagnostic_events = 0
        self.environment = {
            "MINIAPP_AUTH_DIAGNOSTIC_APPROVED": "1",
            "MINIAPP_AUTH_DIAGNOSTIC_SOURCE_BOT_ID": "tenant_001",
            "MINIAPP_AUTH_DIAGNOSTIC_FEATURE": "publishing",
            "MINIAPP_AUTH_DIAGNOSTIC_UNTIL_EPOCH": str(int(time.time()) + 60),
        }

    def _diagnose(self, raw: str):
        with patch.dict(os.environ, self.environment, clear=False), \
             patch.object(app_logging, "record_log") as record:
            miniapp._diagnose_init_data_signature(raw, "tenant_001", TOKEN, "publishing")
        self.assertTrue(record.called)
        return json.loads(record.call_args.kwargs["message"])

    def test_valid_wrong_case_missing_and_malformed_inputs_are_only_described(self):
        valid = self._diagnose(signed_init_data())
        self.assertTrue(valid["official_hmac_match"])
        self.assertTrue(valid["hash_hexadecimal"])
        self.assertTrue(valid["hash_lowercase"])
        self.assertGreater(valid["signed_parameter_count"], 3)
        self.assertIn("start_param", valid["known_parameter_names"])

        wrong = signed_init_data()[:-1] + ("0" if signed_init_data()[-1] != "0" else "1")
        invalid = self._diagnose(wrong)
        self.assertFalse(invalid["official_hmac_match"])

        uppercase = self._diagnose(signed_init_data(uppercase_hash=True))
        self.assertFalse(uppercase["official_hmac_match"])
        self.assertFalse(uppercase["hash_lowercase"])

        missing_hash = "&".join(part for part in signed_init_data().split("&") if not part.startswith("hash="))
        missing = self._diagnose(missing_hash)
        self.assertFalse(missing["hash_exists"])
        self.assertFalse(missing["official_hmac_match"])

        malformed = self._diagnose(signed_init_data() + "&malformed")
        self.assertGreaterEqual(malformed["malformed_segment_count"], 1)

    def test_duplicate_preserving_comparison_is_diagnostic_only(self):
        raw = _duplicate_preserving_fixture()
        report = self._diagnose(raw)
        self.assertGreaterEqual(report["duplicate_parameter_count"], 1)
        self.assertFalse(report["official_hmac_match"])
        self.assertTrue(report["duplicate_preserving_hmac_match"])
        self.assertTrue(report["duplicate_preserving_differs"])
        with self.assertRaises(InvalidInitData):
            validate_init_data(raw, TOKEN)

    def test_no_sensitive_content_is_persisted_and_validation_is_unchanged(self):
        raw = signed_init_data()
        before = validate_init_data(raw, TOKEN).user.id
        with patch.dict(os.environ, self.environment, clear=False), \
             patch.object(app_logging, "record_log") as record:
            miniapp._diagnose_init_data_signature(raw, "tenant_001", TOKEN, "publishing")
        message = record.call_args.kwargs["message"]
        self.assertEqual(before, validate_init_data(raw, TOKEN).user.id)
        self.assertNotIn(TOKEN, message)
        self.assertNotIn("example.invalid", message)
        self.assertNotIn('"id":101', message)
        self.assertNotIn("hash=", message)

    def test_activation_requires_approval_exact_source_and_short_window(self):
        with patch.dict(os.environ, {"MINIAPP_AUTH_DIAGNOSTIC_APPROVED": "0",
                                     "MINIAPP_AUTH_DIAGNOSTIC_SOURCE_BOT_ID": "tenant_001",
                                     "MINIAPP_AUTH_DIAGNOSTIC_UNTIL_EPOCH": str(int(time.time()) + 60)},
                        clear=False):
            self.assertFalse(miniapp._signature_diagnostic_enabled("tenant_001", "publishing"))
        with patch.dict(os.environ, {**self.environment,
                                     "MINIAPP_AUTH_DIAGNOSTIC_SOURCE_BOT_ID": "other_bot"}, clear=False):
            self.assertFalse(miniapp._signature_diagnostic_enabled("tenant_001", "publishing"))
        with patch.dict(os.environ, {**self.environment,
                                     "MINIAPP_AUTH_DIAGNOSTIC_UNTIL_EPOCH": str(int(time.time()) + 901)},
                        clear=False):
            self.assertFalse(miniapp._signature_diagnostic_enabled("tenant_001", "publishing"))


if __name__ == "__main__":
    unittest.main()

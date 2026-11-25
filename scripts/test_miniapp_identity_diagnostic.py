"""No-network regression tests for the read-only production diagnostic."""
from __future__ import annotations

import io
import json
import unittest
from contextlib import redirect_stdout
from unittest.mock import AsyncMock, patch

from scripts import diagnose_miniapp_bot_identity as diagnostic


class DiagnosticTests(unittest.TestCase):
    def test_offline_detects_stale_runtime_without_network_or_secret_output(self):
        output = io.StringIO()
        with patch.object(diagnostic, "_registry_credentials",
                          return_value=(b"synthetic-registry-secret", "123", 123, None)), \
             patch.object(diagnostic, "_runtime_credentials",
                          return_value=("source_bot", b"synthetic-runtime-secret")), \
             patch.object(diagnostic, "_getme", new_callable=AsyncMock) as getme, \
             patch.object(diagnostic, "_asset_contract", return_value=True), \
             redirect_stdout(output):
            result = diagnostic.main(["--env-file", "unused", "--source-bot-id", "source_bot"])
        report = json.loads(output.getvalue())
        self.assertEqual(result, 1)
        self.assertEqual(report["checks"]["credential_consistency"], "MISMATCH")
        self.assertEqual(report["checks"]["rotation_cause"], "UNKNOWN")
        self.assertIn("stale_runtime_credential", report["reason_codes"])
        self.assertNotIn("synthetic-runtime-secret", output.getvalue())
        self.assertNotIn("synthetic-registry-secret", output.getvalue())
        getme.assert_not_called()

    def test_offline_match_does_not_claim_getme_or_browser_verified(self):
        output = io.StringIO()
        with patch.object(diagnostic, "_registry_credentials",
                          return_value=(b"synthetic-token", "123", 123, None)), \
             patch.object(diagnostic, "_runtime_credentials",
                          return_value=("source_bot", b"synthetic-token")), \
             patch.object(diagnostic, "_asset_contract", return_value=True), \
             redirect_stdout(output):
            result = diagnostic.main(["--env-file", "unused", "--source-bot-id", "source_bot"])
        report = json.loads(output.getvalue())
        self.assertEqual(result, 2)
        self.assertEqual(report["checks"]["stored_bot_identity"], "PRESENT_UNVERIFIED")
        self.assertEqual(report["checks"]["browser_cached_assets"], "UNKNOWN")
        self.assertIsNone(report["runtime_registry_getme_match"])
        self.assertIn("webview_signature_unverified", report["reason_codes"])
        self.assertIn("stored_identity_unverified", report["reason_codes"])

    def test_correlation_binding_is_compared_without_exposing_identifiers(self):
        output = io.StringIO()
        with patch.object(diagnostic, "_registry_credentials",
                          return_value=(b"synthetic-token", "123", 123, None)), \
             patch.object(diagnostic, "_runtime_credentials",
                          return_value=("source_bot", b"synthetic-token")), \
             patch.object(diagnostic, "_launch_binding",
                          return_value={"event_found": True, "source_match": True,
                                        "target_match": True, "signature_failure": True,
                                        "reason_codes": []}), \
             patch.object(diagnostic, "_asset_contract", return_value=True), \
             redirect_stdout(output):
            result = diagnostic.main(["--env-file", "unused", "--source-bot-id", "source_bot",
                                      "--target-bot-id", "target_bot", "--correlation-id", "cid"])
        report = json.loads(output.getvalue())
        self.assertEqual(result, 2)
        self.assertEqual(report["checks"]["launch_binding"], "VERIFIED")
        self.assertTrue(report["launch_binding"]["signature_failure"])
        self.assertNotIn("source_bot", output.getvalue())
        self.assertNotIn("target_bot", output.getvalue())
        self.assertNotIn("cid", output.getvalue())
        self.assertIn("webview_signature_unverified", report["reason_codes"])

    def test_approved_getme_still_requires_real_webview_verification(self):
        output = io.StringIO()
        with patch.object(diagnostic, "_registry_credentials",
                          return_value=(b"synthetic-token", "123", 123, None)), \
             patch.object(diagnostic, "_runtime_credentials",
                          return_value=("source_bot", b"synthetic-token")), \
             patch.object(diagnostic, "_getme", new=AsyncMock(side_effect=["123", "123"])), \
             patch.object(diagnostic, "_asset_contract", return_value=True), \
             redirect_stdout(output):
            result = diagnostic.main(["--env-file", "unused", "--source-bot-id", "source_bot",
                                      "--approved-getme"])
        report = json.loads(output.getvalue())
        self.assertEqual(result, 2)
        self.assertEqual(report["checks"]["stored_bot_identity"], "VERIFIED")
        self.assertIn("webview_signature_unverified", report["reason_codes"])

    def test_source_and_launch_binding_fail_closed(self):
        output = io.StringIO()
        with patch.object(diagnostic, "_registry_credentials",
                          return_value=(b"synthetic-token", "123", 123, True)), \
             patch.object(diagnostic, "_runtime_credentials",
                          return_value=("source_bot", b"synthetic-token")), \
             patch.object(diagnostic, "_asset_contract", return_value=True), \
             redirect_stdout(output):
            result = diagnostic.main(["--env-file", "unused", "--source-bot-id", "source_bot"])
        self.assertEqual(result, 1)
        self.assertIn("incorrect_launch_binding_observed", json.loads(output.getvalue())["reason_codes"])

        output = io.StringIO()
        with patch.object(diagnostic, "_registry_credentials",
                          return_value=(b"synthetic-token", "123", 123, None)), \
             patch.object(diagnostic, "_runtime_credentials",
                          return_value=("other_bot", b"synthetic-token")), \
             redirect_stdout(output):
            result = diagnostic.main(["--env-file", "unused", "--source-bot-id", "source_bot"])
        self.assertEqual(result, 1)
        self.assertEqual(json.loads(output.getvalue())["reason_codes"], ["runtime_source_id_mismatch"])


if __name__ == "__main__":
    unittest.main()

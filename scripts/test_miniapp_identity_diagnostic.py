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
        self.assertEqual(result, 0)
        self.assertEqual(report["checks"]["stored_bot_identity"], "PRESENT_UNVERIFIED")
        self.assertEqual(report["checks"]["browser_cached_assets"], "UNKNOWN")
        self.assertIsNone(report["runtime_registry_getme_match"])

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

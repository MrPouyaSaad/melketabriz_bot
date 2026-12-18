"""Focused release-policy tests for the search-pagination feature bundle."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import zipfile
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from deploy import release
from scripts import deployment_preflight as preflight


class SearchPaginationReleaseTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.module = release.FEATURE_RELEASE_MODULES["search_pagination"]

    def test_search_pagination_requires_runtime_attestations_only(self):
        required = preflight.required_human_evidence_checks(
            release.RELEASE_SCOPE_FEATURE, "search_pagination")
        self.assertEqual(required, ("single_worker_and_scheduler", "no_peer_pollers"))
        self.assertNotIn("separate_bot_credentials", required)
        self.assertNotIn("postgres_migration_rehearsed", required)
        self.assertNotIn("bale_csp_verified", required)

    def test_full_release_still_requires_every_human_attestation(self):
        self.assertEqual(
            preflight.required_human_evidence_checks(release.RELEASE_SCOPE_FULL),
            release.HUMAN_EVIDENCE_CHECKS,
        )

    def test_security_feature_requires_its_security_attestations(self):
        with patch.dict(preflight.controller_policy.FEATURE_RELEASE_MODULES, {
            "security_feature_test": {
                "human_evidence_impacts": ("bot_credentials", "bale_csp"),
            },
        }):
            required = preflight.required_human_evidence_checks(
                release.RELEASE_SCOPE_FEATURE, "security_feature_test")
        self.assertEqual(required, ("separate_bot_credentials", "bale_csp_verified"))

    def test_legacy_ai_chat_feature_policy_is_unchanged(self):
        self.assertEqual(
            preflight.required_human_evidence_checks(
                release.RELEASE_SCOPE_FEATURE, "ai_chat"),
            (),
        )

    def archive(self, path: Path, extra: dict[str, str] | None = None):
        files = {name: "# fixture\n" for name in self.module["required_files"]}
        files["release-manifest.json"] = json.dumps({
            "protocol": release.PROTOCOL_VERSION,
            "version": "advisor24-search-pagination-test",
        })
        files.update(extra or {})
        with zipfile.ZipFile(path, "w") as bundle:
            for name, value in files.items():
                bundle.writestr(name, value)
        checksum = Path(str(path) + ".sha256")
        checksum.write_text(hashlib.sha256(path.read_bytes()).hexdigest(), encoding="ascii")
        return checksum, files

    def test_exact_allowlist_and_no_database_migration(self):
        path = self.root / "advisor24-search-pagination-test.zip"
        checksum, files = self.archive(path)
        self.assertEqual(
            release.validate_archive(path, checksum, release.RELEASE_SCOPE_FEATURE,
                                    "search_pagination")["version"],
            "advisor24-search-pagination-test",
        )
        self.assertNotIn("deploy/migrate.py", files)
        self.archive(path, {"ai_chat/core/ai_chat_crm.py": "# unrelated\n"})
        with self.assertRaisesRegex(release.ReleaseError, "allowlist"):
            release.validate_archive(path, checksum, release.RELEASE_SCOPE_FEATURE,
                                     "search_pagination")

    def test_builder_matches_allowlist(self):
        archive = self.root / "advisor24-search-pagination-test.zip"
        result = subprocess.run(
            [
                "powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass",
                "-File", str(ROOT / "scripts" / "build_release.ps1"),
                "-ProjectRoot", str(ROOT), "-OutputPath", str(archive),
                "-Version", "advisor24-search-pagination-test",
                "-Scope", "FEATURE_RELEASE", "-FeatureModule", "search_pagination",
            ],
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        with zipfile.ZipFile(archive) as bundle:
            self.assertEqual(set(bundle.namelist()),
                             set(self.module["required_files"]) | {"release-manifest.json"})

    def test_only_worker_is_health_required_and_refresh_timer_is_preserved(self):
        config = release.load_config(ROOT / "deploy" / "release.conf.example")
        config.update(RELEASE_SCOPE=release.RELEASE_SCOPE_FEATURE,
                      FEATURE_MODULE="search_pagination")
        self.assertEqual(release._required_service_units(config), [config["WORKER_UNIT"]])
        self.assertEqual(set(release.unit_templates(config)), {
            "advisor24-worker@.service",
            "advisor24-link-refresh.service",
            "advisor24-link-refresh.timer",
        })
        timer = config["REFRESH_TIMER"]
        with patch.object(release, "_restart_baseline", return_value={}), \
             patch.object(release, "run_command") as run, \
             patch.object(release, "service_health"):
            release.start_and_verify(config, scope=release.RELEASE_SCOPE_FEATURE,
                                     feature_module="search_pagination",
                                     runtime_states={timer: True})
        commands = [call.args[2] for call in run.call_args_list]
        self.assertIn(["systemctl", "start", timer], commands)
        self.assertIn(["systemctl", "start", config["WORKER_UNIT"]], commands)

    def test_refresh_in_progress_blocks_worker_stop(self):
        config = release.load_config(ROOT / "deploy" / "release.conf.example")
        config.update(RELEASE_SCOPE=release.RELEASE_SCOPE_FEATURE,
                      FEATURE_MODULE="search_pagination")
        with patch.object(release, "run_command") as run, \
             patch.object(release, "_systemd_properties",
                          side_effect=lambda _cfg, unit: {
                              "ActiveState": "active" if unit == config["REFRESH_SERVICE"] else "inactive",
                              "MainPID": "123" if unit == config["REFRESH_SERVICE"] else "0",
                          }):
            with self.assertRaisesRegex(release.ReleaseError, "refresh is active"):
                release.stop_units(config)
        commands = [call.args[2] for call in run.call_args_list]
        self.assertEqual(commands, [["systemctl", "stop", config["REFRESH_TIMER"]]])

    def test_search_overlay_does_not_change_web_routes_or_ai_dependencies(self):
        path = self.root / "advisor24-search-pagination-test.zip"
        checksum, _ = self.archive(path)
        baseline = self.root / "baseline"
        (baseline / "apps" / "web").mkdir(parents=True)
        (baseline / "apps" / "web" / "main.py").write_text(
            'app = FastAPI(title="existing production")\n', encoding="utf-8")
        (baseline / "requirements.txt").write_text("existing-package==1\n", encoding="utf-8")
        (baseline / "worker.py").write_text("worker = True\n", encoding="utf-8")
        config = release.load_config(ROOT / "deploy" / "release.conf.example")
        config.update(RELEASE_SCOPE=release.RELEASE_SCOPE_FEATURE,
                      FEATURE_MODULE="search_pagination",
                      RELEASES_DIR=str(self.root / "releases"),
                      CURRENT_LINK=str(self.root / "current"),
                      ENV_FILE=str(self.root / "production.env"),
                      STARTUP_SETTLE_SECONDS="0")
        Path(config["ENV_FILE"]).write_text("", encoding="utf-8")
        with patch.object(release, "get_previous", return_value=str(baseline)), \
             patch.object(release, "link_storage"), \
             patch.object(release, "chown_tree"), \
             patch.object(release, "seal_release"), \
             patch.object(release, "run_command"), \
             patch.object(release, "command_output", return_value='[{"name":"existing-package","version":"1"}]'):
            destination, manifest, _ = release.prepare_release(
                config, path, checksum.read_text(encoding="ascii"),
                release.RELEASE_SCOPE_FEATURE, "search_pagination")
        self.assertEqual((destination / "apps" / "web" / "main.py").read_text(encoding="utf-8"),
                         'app = FastAPI(title="existing production")\n')
        self.assertEqual((destination / "requirements.txt").read_text(encoding="utf-8"),
                         "existing-package==1\n")
        self.assertTrue((destination / "core" / "search_link_cache.py").is_file())
        self.assertEqual(manifest["baseline_release"], "baseline")
        release.validate_feature_environment(config, "search_pagination")


if __name__ == "__main__":
    unittest.main(verbosity=2)

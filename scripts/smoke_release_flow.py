"""Isolated deployment-flow tests; no network, systemd, PostgreSQL or Bale calls."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import importlib.util
import json
import os
import shutil
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch


SPEC = importlib.util.spec_from_file_location("advisor24_release_flow", Path(__file__).resolve().parents[1] / "deploy/release.py")
assert SPEC and SPEC.loader
release = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(release)


def config(root: Path) -> dict[str, str]:
    return {
        "CURRENT_LINK": str(root / "current"),
        "PREFLIGHT_PROFILE": "routine-release",
        "PREFLIGHT_EVIDENCE": str(root / "evidence.json"),
        "STAGING_EXISTS": "1",
        "PEER_ENV_FILE": str(root / "peer.env"),
        "PEER_ROOT": str(root / "peer"),
        "ENV_FILE": str(root / "production.env"),
        "SHARED_DIR": str(root / "shared"), "RUNTIME_DATA_ROOT": str(root / "runtime_data"),
        "SERVICE_USER": "advisor24",
        "SYSTEMD_UNIT_DIR": str(root / "units"), "BACKUP_DIR": str(root / "backups"),
        "WEB_UNIT": "web.service", "WORKER_UNIT": "worker.service",
        "REPORTER_UNIT": "reporter.service", "REFRESH_TIMER": "refresh.timer",
        "REFRESH_SERVICE": "refresh.service", "REPORTER_REQUIRED": "1",
        "ENABLE_LINK_REFRESH": "1", "PGSERVICE": "test-service",
        "STARTUP_SETTLE_SECONDS": "0", "WEB_READY_TIMEOUT": "5",
        "HEALTH_URL": "https://example.test/health", "MINIAPP_URL": "https://example.test/miniapp/links",
        "STATIC_JS_URL": "https://example.test/miniapp.js", "STATIC_CSS_URL": "https://example.test/miniapp.css",
    }


class FlowTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="advisor24-release-flow-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.cfg = config(self.root)
        self.old = self.root / "old"
        self.new = self.root / "new"
        self.old.mkdir(); self.new.mkdir()
        (self.old / "original-data").write_text("preserve", encoding="utf-8")
        (self.new / "new-code").write_text("new", encoding="utf-8")
        (self.root / "current").symlink_to(self.old, target_is_directory=True)
        (self.root / "evidence.json").write_text("{}", encoding="utf-8")
        (self.root / "peer.env").write_text("", encoding="utf-8")
        (self.root / "production.env").write_text("", encoding="utf-8")
        (self.root / "peer").mkdir()
        if os.name == "nt":
            original_replace = os.replace
            def windows_symlink_replace(source, target):
                # Windows does not permit replacing an existing directory
                # symlink with os.replace. Exercise real links and target paths;
                # Linux atomic rename remains a separate platform property.
                target = Path(target)
                if target.is_symlink():
                    target.unlink()
                return original_replace(source, target)
            patcher = patch.object(release.os, "replace", side_effect=windows_symlink_replace)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_real_nonempty_current_switch_and_previous(self):
        self.assertEqual(release.get_previous(self.cfg), str(self.old))
        release.atomic_switch(self.cfg, self.new)
        self.assertTrue((self.root / "current").is_symlink())
        self.assertEqual((self.root / "current").resolve(), self.new)
        self.assertEqual((self.old / "original-data").read_text(encoding="utf-8"), "preserve")
        release.atomic_switch(self.cfg, self.old)
        self.assertEqual((self.root / "current").resolve(), self.old)

    def test_preflight_has_real_http_peer_and_evidence_flags(self):
        with patch.object(release, "run_command") as command:
            release.run_preflight(self.cfg, self.old, python=self.new / ".venv/bin/python", tool_root=self.new)
        arguments = command.call_args.args[2]
        self.assertEqual(arguments[0], str(self.new / ".venv/bin/python"))
        self.assertIn("--http", arguments)
        self.assertEqual(arguments[arguments.index("--peer-env-file") + 1], self.cfg["PEER_ENV_FILE"])
        self.assertEqual(arguments[arguments.index("--peer-root") + 1], self.cfg["PEER_ROOT"])
        self.assertEqual(arguments[arguments.index("--root") + 1], str(self.old))
        self.assertIn("--evidence", arguments)
        self.cfg["STAGING_EXISTS"] = "0"
        with patch.object(release, "run_command") as command:
            release.run_preflight(self.cfg, self.old)
        self.assertIn("--staging-absent", command.call_args.args[2])

    def test_refresh_writer_stops_before_backup_and_children_checked(self):
        stopped = []
        with patch.object(release, "run_command", side_effect=lambda _cfg, label, _args: stopped.append(label)), \
             patch.object(release.subprocess, "run", return_value=Mock(returncode=1)), \
             patch.object(release, "_systemd_properties", return_value={"MainPID": "0", "ActiveState": "inactive", "ControlGroup": ""}):
            release.stop_units(self.cfg)
        self.assertEqual(stopped[:2], ["stop-refresh.timer", "stop-refresh.service"])
        self.assertEqual(len(stopped), 5)
        with patch.object(release, "run_command"), patch.object(release.subprocess, "run", return_value=Mock(returncode=1)), \
             patch.object(release, "_systemd_properties", return_value={"MainPID": "9", "ActiveState": "deactivating"}):
            with self.assertRaises(release.ReleaseError):
                release.stop_units(self.cfg)

    def test_web_502_retry_then_worker_start(self):
        labels = []
        requests = []
        class Response:
            headers = {"Content-Type": "application/json"}
            def __init__(self, url):
                self.status = 502 if url.endswith("/health") and not requests else 200
                self.headers = {"Content-Type": "application/json" if url.endswith("/health") else
                                ("text/html" if "miniapp/links" in url else "text/javascript" if url.endswith(".js") else "text/css")}
                self.body = b'{"ok":true}' if url.endswith("/health") else b"ok"
                requests.append(url)
            def read(self, _limit): return self.body
            def __enter__(self): return self
            def __exit__(self, *_args): return False
        class Opener:
            def open(self, request, timeout=10): return Response(request.full_url)
        with patch.object(release, "run_command", side_effect=lambda _cfg, label, _args, **_kw: labels.append(label)), \
             patch.object(release, "_systemd_properties", return_value={"MainPID": "123", "NRestarts": "0"}), \
             patch.object(release, "_runtime_not_ready", return_value=[]), patch.object(release, "pg_env", return_value={}), \
             patch.object(release, "build_opener", return_value=Opener()), patch.object(release.time, "sleep"):
            release.start_and_verify(self.cfg)
        self.assertGreaterEqual(requests.count(self.cfg["HEALTH_URL"]), 3)
        self.assertLess(labels.index("start-web"), labels.index("start-worker"))
        self.assertIn("enable-services", labels)

    def _run_deploy(self, *, fail_health=False, migrated=False):
        events = []
        backup_dir = self.root / "backup"
        backup_dir.mkdir(exist_ok=True)
        plan_before = {"applied": {}, "pending": ["add.sql"] if migrated else [], "changed": []}
        plan_after = {"applied": {"add.sql": "hash"} if migrated else {}, "pending": [], "changed": []}
        plan_calls = []
        def plan(_cfg, _release):
            plan_calls.append(1)
            return plan_before if len(plan_calls) == 1 else plan_after
        def stop(_cfg): events.append("stop")
        def backup(_cfg, previous, _plan):
            self.assertEqual(previous, str(self.old))
            self.assertIn("stop", events)
            events.append("pg_backup")
            return backup_dir
        def storage(_cfg, _path):
            self.assertIn("pg_backup", events)
            events.append("file_backup")
        def command(_cfg, label, _args, **_kwargs):
            if label == "apply-migrations":
                self.assertIn("file_backup", events)
                events.append("migration")
        def start(_cfg):
            events.append("start")
            if fail_health and events.count("start") == 1:
                raise release.ReleaseError("bot crash")
        args = argparse.Namespace(archive=str(self.root / "archive.zip"), sha256=str(self.root / "sha"),
                                  apply_migrations=migrated, migration_approval="ticket-1", config=self.root / "config")
        with patch.object(release, "validate_storage"), patch.object(release, "assert_legacy_units_stopped"), \
             patch.object(release, "assert_dropins_clear"), patch.object(release, "assert_units_backable"), patch.object(release, "verify_checksum", return_value="digest"), \
             patch.object(release, "prepare_release", return_value=(self.new, {"version": "new"}, self.new / ".venv")), \
             patch.object(release, "run_preflight", side_effect=lambda *_a, **_k: events.append("preflight")), \
             patch.object(release, "migration_plan", side_effect=plan), \
             patch.object(release, "source_schema_delta", return_value={"missing": {"tenants": ["new_column"]} if migrated else {}}), \
             patch.object(release, "stop_units", side_effect=stop), \
             patch.object(release, "backup", side_effect=backup), patch.object(release, "backup_storage", side_effect=storage), \
             patch.object(release, "run_command", side_effect=command), patch.object(release, "install_units", side_effect=lambda *_a: events.append("install")), \
             patch.object(release, "restore_units", side_effect=lambda *_a: events.append("restore_units")), \
             patch.object(release, "start_and_verify", side_effect=start):
            if fail_health:
                with self.assertRaises(release.ReleaseError) as caught:
                    release._deploy_locked(args, self.cfg)
                self.assertIn("prior release restored and health verified" if not migrated else "automatic rollback blocked", str(caught.exception))
            else:
                release._deploy_locked(args, self.cfg)
        return events

    def test_deploy_order_with_reviewed_migration(self):
        events = self._run_deploy(migrated=True)
        self.assertLess(events.index("preflight"), events.index("stop"))
        self.assertLess(events.index("pg_backup"), events.index("file_backup"))
        self.assertLess(events.index("file_backup"), events.index("migration"))
        self.assertEqual((self.root / "current").resolve(), self.new)

    def test_unknown_schema_delta_blocks_before_stopping_writer(self):
        args = argparse.Namespace(archive=str(self.root / "archive.zip"), sha256=str(self.root / "sha"),
                                  apply_migrations=False, migration_approval="", config=self.root / "config")
        with patch.object(release, "validate_storage"), patch.object(release, "assert_legacy_units_stopped"), \
             patch.object(release, "assert_dropins_clear"), patch.object(release, "assert_units_backable"), \
             patch.object(release, "verify_checksum", return_value="digest"), \
             patch.object(release, "prepare_release", return_value=(self.new, {"version": "new"}, self.new / ".venv")), \
             patch.object(release, "run_preflight"), patch.object(release, "migration_plan", return_value={"applied": {}, "pending": [], "changed": []}), \
             patch.object(release, "source_schema_delta", return_value={"missing": {"tenants": ["unknown"]}}), \
             patch.object(release, "stop_units") as stop:
            with self.assertRaisesRegex(release.ReleaseError, "requires migration"):
                release._deploy_locked(args, self.cfg)
            stop.assert_not_called()

    def test_crash_auto_rolls_back_compatible_first_release(self):
        events = self._run_deploy(fail_health=True)
        self.assertIn("restore_units", events)
        self.assertEqual(events.count("start"), 2)
        self.assertEqual((self.root / "current").resolve(), self.old)
        self.assertFalse((self.old / "deploy/migrate.py").exists())
        self.assertFalse((self.old / ".venv").exists())

    def test_migration_change_refuses_unsafe_auto_rollback(self):
        events = self._run_deploy(fail_health=True, migrated=True)
        self.assertNotIn("restore_units", events)
        self.assertEqual(events.count("start"), 1)

    def test_manual_rollback_to_old_release_without_venv_or_runner(self):
        release.atomic_switch(self.cfg, self.new)
        backup = self.root / "rollback-backup"
        backup.mkdir()
        (backup / "previous_release").write_text(str(self.old), encoding="utf-8")
        (backup / "migration-state-before.json").write_text(json.dumps({"applied": {}}), encoding="utf-8")
        args = argparse.Namespace(backup=str(backup), restore_db=False)
        events = []
        with patch.object(release, "migration_plan", return_value={"applied": {}}), \
             patch.object(release, "assert_legacy_units_stopped"), \
             patch.object(release, "stop_units", side_effect=lambda _cfg: events.append("stop")), \
             patch.object(release, "restore_units", side_effect=lambda *_a: events.append("restore")), \
             patch.object(release, "start_and_verify", side_effect=lambda _cfg: events.append("health")):
            release._rollback_locked(args, self.cfg)
        self.assertEqual(events, ["stop", "restore", "health"])
        self.assertEqual((self.root / "current").resolve(), self.old)
        self.assertFalse((self.old / ".venv").exists())
        self.assertFalse((self.old / "deploy/migrate.py").exists())

    def test_first_cutover_unit_snapshot_restores_old_unit_files(self):
        unit_root = Path(self.cfg["SYSTEMD_UNIT_DIR"])
        unit_root.mkdir()
        for name in release.unit_templates(self.cfg):
            (unit_root / name).write_text("old-" + name, encoding="utf-8")
        def command(_cfg, label, arguments, **_kwargs):
            if label == "postgres-backup":
                Path(arguments[-1]).write_bytes(b"isolated-fixture")
            elif label.startswith("restore-unit-"):
                shutil.copyfile(arguments[-2], arguments[-1])
        with patch.object(release, "run_command", side_effect=command), \
             patch.object(release, "_systemd_properties", return_value={"FragmentPath": ""}):
            backup = release.backup(self.cfg, str(self.old), {"applied": {}})
            for name in release.unit_templates(self.cfg):
                (unit_root / name).write_text("new-" + name, encoding="utf-8")
            release.restore_units(self.cfg, backup)
        for name in release.unit_templates(self.cfg):
            self.assertEqual((unit_root / name).read_text(encoding="utf-8"), "old-" + name)

    def test_old_runtime_pid_is_not_new_worker_readiness(self):
        self.cfg["WORKER_UNIT"] = "worker.service"
        old = datetime(2020, 1, 1, tzinfo=timezone.utc).isoformat()
        output = "tenant_001\t" + json.dumps({"desired_status": "running", "runtime_status": "running", "runtime_pid": os.getpid(), "startup_at": old})
        with patch.object(release, "command_output", return_value=output), patch.object(release, "_systemd_properties", return_value={"ControlGroup": "/system.slice/worker.service"}):
            self.assertEqual(release._runtime_not_ready(self.cfg, datetime.now(timezone.utc)), ["tenant_001"])


if __name__ == "__main__":
    unittest.main(verbosity=2)

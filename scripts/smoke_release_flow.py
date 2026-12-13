"""Isolated deployment-flow tests; no network, systemd, PostgreSQL or Bale calls."""
from __future__ import annotations

import argparse
import ast
from datetime import datetime, timezone
import importlib.util
import json
import os
import shutil
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import Mock, patch


SPEC = importlib.util.spec_from_file_location("advisor24_release_flow", Path(__file__).resolve().parents[1] / "deploy/release.py")
assert SPEC and SPEC.loader
release = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(release)

MIGRATE_SPEC = importlib.util.spec_from_file_location("advisor24_migrate_flow", Path(__file__).resolve().parents[1] / "deploy/migrate.py")
assert MIGRATE_SPEC and MIGRATE_SPEC.loader
migrate = importlib.util.module_from_spec(MIGRATE_SPEC)
MIGRATE_SPEC.loader.exec_module(migrate)


def config(root: Path) -> dict[str, str]:
    return {
        "CURRENT_LINK": str(root / "current"),
        "PREFLIGHT_PROFILE": "routine-release",
        "HUMAN_EVIDENCE_SCOPE": "production-topology-v1",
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
        "AI_CHAT_REPORTER_UNIT": "ai-chat-reporter.service",
        "AI_CHAT_VISIT_UNIT": "ai-chat-visit.service",
        "REFRESH_SERVICE": "refresh.service", "REPORTER_REQUIRED": "1",
        "ENABLE_LINK_REFRESH": "1", "PGSERVICE": "test-service",
        "LOG_FILE": str(root / "release.log"),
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
        self.assertIn("--profile", arguments)
        self.assertEqual(arguments[arguments.index("--profile") + 1], "routine-release")
        self.assertIn("--human-scope", arguments)
        self.cfg["STAGING_EXISTS"] = "0"
        with patch.object(release, "run_command") as command:
            release.run_preflight(self.cfg, self.old)
        self.assertIn("--staging-absent", command.call_args.args[2])

    def test_rehearsal_conninfo_explicitly_uses_private_passfile(self):
        source = self.root / "source.pgpass"
        source.write_text("127.0.0.1:5432:advisor24:advisor24_app:test-only-secret\n", encoding="utf-8")
        previous = os.environ.get("PGPASSFILE")
        with patch.dict(os.environ, {"PGPASSFILE": str(source)}, clear=False):
            with release._temporary_rehearsal_pgpass():
                private = Path(os.environ["PGPASSFILE"])
                self.assertNotEqual(private, source)
                self.assertIn(":*:advisor24_app:test-only-secret", private.read_text(encoding="utf-8"))
                target = release._database_conninfo(self.cfg, "advisor24_rehearsal_test")
                self.assertIn("dbname=advisor24_rehearsal_test", target)
                self.assertIn("passfile=", target)
                self.assertNotIn("test-only-secret", target)
        self.assertEqual(os.environ.get("PGPASSFILE"), previous)

    def test_migration_runner_passes_private_pgpassfile_to_psycopg(self):
        connector = Mock(return_value=object())
        psycopg = types.ModuleType("psycopg")
        psycopg.connect = connector
        with patch.dict(os.environ, {"PGSERVICE": "test-service", "PGPASSFILE": "/tmp/private.pgpass"}, clear=False), \
             patch.dict(sys.modules, {"psycopg": psycopg}):
            migrate.connect({"PGSERVICE": "fallback-service"}, "advisor24_rehearsal_test")
        connector.assert_called_once_with(
            service="test-service",
            passfile="/tmp/private.pgpass",
            dbname="advisor24_rehearsal_test",
        )

    def test_evidence_plan_parses_multiline_preflight_json(self):
        report = {"ready": True, "checks": [{"check": "database", "status": "PASS"}]}
        result = Mock(returncode=1, stdout=json.dumps(report, indent=2))
        with patch.object(release.subprocess, "run", return_value=result):
            actual = release._preflight_report(self.cfg, self.old)
        self.assertEqual(actual["checks"], report["checks"])
        self.assertEqual(actual["controller_exit_code"], 1)

    def _rehearsal_failure(self, failing_label: str):
        events = []
        production_plan = {"applied": {}, "pending": ["add.sql"], "changed": []}

        def command(_cfg, label, arguments, **_kwargs):
            events.append(label)
            if label == "preflight-postgres-backup":
                Path(arguments[arguments.index("--file") + 1]).write_bytes(b"dump")
            if label == failing_label:
                raise release.ReleaseError(failing_label + " failed")

        def plan(_cfg, _release, **_kwargs):
            return production_plan

        with patch.object(release, "_database_owner", return_value="advisor24_app"), \
             patch.object(release, "migration_plan", side_effect=plan), \
             patch.object(release, "run_command", side_effect=command):
            with self.assertRaisesRegex(release.ReleaseError, "pre-stop database rehearsal failed") as caught:
                release.database_rehearsal(self.cfg, self.new, "new", "rehearsal-" + failing_label, production_plan)
        report_text = str(caught.exception)
        report_path = Path(report_text.split("report=", 1)[1])
        report = json.loads(report_path.read_text(encoding="utf-8"))
        self.assertEqual(report["status"], "BLOCK")
        self.assertFalse(report["production_services_touched"])
        self.assertFalse(report["application_processes_started"])
        if failing_label != "preflight-postgres-backup":
            self.assertIn("rehearsal-drop-database", events)

    def test_rehearsal_backup_failure_is_before_service_stop(self):
        self._rehearsal_failure("preflight-postgres-backup")

    def test_rehearsal_restore_failure_drops_isolated_database(self):
        self._rehearsal_failure("rehearsal-restore")

    def test_rehearsal_migration_failure_drops_isolated_database(self):
        self._rehearsal_failure("rehearsal-apply-migrations")

    def test_rehearsal_success_runs_real_gate_sequence_and_records_report(self):
        events = []
        production_plan = {"applied": {}, "pending": ["add.sql"], "changed": []}
        after_plan = {"applied": {"add.sql": "hash"}, "pending": [], "changed": []}

        def command(_cfg, label, arguments, **_kwargs):
            events.append(label)
            if label == "preflight-postgres-backup":
                Path(arguments[arguments.index("--file") + 1]).write_bytes(b"dump")

        plans = iter((production_plan, after_plan))
        with patch.object(release, "_database_owner", return_value="advisor24_app"), \
             patch.object(release, "migration_plan", side_effect=lambda *_a, **_k: next(plans)), \
             patch.object(release, "source_schema_delta", return_value={"missing": {}, "source_tables": 1}), \
             patch.object(release, "run_command", side_effect=command):
            result = release.database_rehearsal(self.cfg, self.new, "new", "rehearsal-success", production_plan)
        self.assertEqual(result["status"], "PASS")
        self.assertLess(events.index("preflight-postgres-backup"), events.index("rehearsal-create-database"))
        self.assertLess(events.index("rehearsal-create-database"), events.index("rehearsal-restore"))
        self.assertLess(events.index("rehearsal-restore"), events.index("rehearsal-apply-migrations"))
        self.assertLess(events.index("rehearsal-apply-migrations"), events.index("rehearsal-drop-database"))
        report = json.loads(Path(result["report"]).read_text(encoding="utf-8"))
        self.assertEqual(report["status"], "PASS")
        self.assertTrue(report["database"]["dropped"])

    def test_refresh_writer_stops_before_backup_and_children_checked(self):
        stopped = []
        with patch.object(release, "run_command", side_effect=lambda _cfg, label, _args: stopped.append(label)), \
             patch.object(release.subprocess, "run", return_value=Mock(returncode=1)), \
             patch.object(release, "_systemd_properties", return_value={"MainPID": "0", "ActiveState": "inactive", "ControlGroup": ""}):
            release.stop_units(self.cfg)
        self.assertEqual(stopped[:2], ["stop-refresh.timer", "stop-refresh.service"])
        self.assertEqual(len(stopped), 7)
        self.assertIn("stop-ai-chat-reporter.service", stopped)
        self.assertIn("stop-ai-chat-visit.service", stopped)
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
        def start(_cfg, **_kwargs):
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
             patch.object(release, "database_rehearsal", side_effect=lambda *_a, **_k: events.append("rehearsal") or {"status": "PASS", "report": "rehearsal.json", "database": "isolated"}), \
             patch.object(release, "stop_units", side_effect=stop), \
             patch.object(release, "backup", side_effect=backup), patch.object(release, "backup_storage", side_effect=storage), \
             patch.object(release, "run_command", side_effect=command), patch.object(release, "install_units", side_effect=lambda *_a: events.append("install")), \
             patch.object(release, "restore_units", side_effect=lambda *_a: events.append("restore_units")), \
             patch.object(release, "runtime_snapshot", return_value={"web.service": True}), \
             patch.object(release, "restore_runtime", side_effect=lambda *_a: start(self.cfg)), \
             patch.object(release, "start_and_verify", side_effect=start):
            if fail_health:
                with self.assertRaises(release.ReleaseError) as caught:
                    release._deploy_locked(args, self.cfg)
                self.assertIn("prior release restored and health verified" if not migrated else "rollback:", str(caught.exception))
            else:
                release._deploy_locked(args, self.cfg)
        return events

    def test_deploy_order_with_reviewed_migration(self):
        events = self._run_deploy(migrated=True)
        self.assertLess(events.index("preflight"), events.index("stop"))
        self.assertLess(events.index("rehearsal"), events.index("stop"))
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
             patch.object(release, "run_preflight"), patch.object(release, "refresh_automated_evidence"), \
             patch.object(release, "migration_plan", return_value={"applied": {}, "pending": [], "changed": []}), \
             patch.object(release, "source_schema_delta", return_value={"missing": {"tenants": ["unknown"]}}), \
             patch.object(release, "stop_units") as stop:
            with self.assertRaisesRegex(release.ReleaseError, "requires migration"):
                release._deploy_locked(args, self.cfg)
            stop.assert_not_called()

    def test_changed_applied_migration_blocks_before_rehearsal_or_stopping_writer(self):
        args = argparse.Namespace(archive=str(self.root / "archive.zip"), sha256=str(self.root / "sha"),
                                  apply_migrations=False, migration_approval="", config=self.root / "config")
        with patch.object(release, "validate_storage"), patch.object(release, "assert_legacy_units_stopped"), \
             patch.object(release, "assert_dropins_clear"), patch.object(release, "assert_units_backable"), \
             patch.object(release, "verify_checksum", return_value="digest"), \
             patch.object(release, "prepare_release", return_value=(self.new, {"version": "new"}, self.new / ".venv")), \
             patch.object(release, "run_preflight"), patch.object(release, "refresh_automated_evidence"), \
             patch.object(release, "migration_plan", return_value={
                 "applied": {"20261124_0001_app_log_observability.sql": "old-checksum"},
                 "pending": [], "changed": ["20261124_0001_app_log_observability.sql"],
             }), \
             patch.object(release, "source_schema_delta", return_value={"missing": {}}), \
             patch.object(release, "database_rehearsal") as rehearsal, \
             patch.object(release, "stop_units") as stop:
            with self.assertRaisesRegex(release.ReleaseError, "checksum changed"):
                release._deploy_locked(args, self.cfg)
            rehearsal.assert_not_called()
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
             patch.object(release, "start_and_verify", side_effect=lambda _cfg, **_kw: events.append("health")):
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

    def test_manifest_loads_bom_and_rejects_invalid_json(self):
        root = self.root / "manifest"
        root.mkdir()
        for item in ("requirements.txt", "web_server.py", "worker.py", "reporter_worker.py", "core", "apps", "bot", "deploy"):
            path = root / item
            path.mkdir() if "." not in item else path.write_text("", encoding="utf-8")
        (root / "deploy/release.py").write_text("", encoding="utf-8")
        payload = json.dumps({"protocol": release.PROTOCOL_VERSION, "version": "release-test"})
        manifest = root / "release-manifest.json"
        for encoded in (payload.encode("utf-8"), b"\xef\xbb\xbf" + payload.encode("utf-8")):
            manifest.write_bytes(encoded)
            self.assertEqual(release.validate_manifest(root, "a" * 64)["version"], "release-test")
        manifest.write_bytes(b"{broken")
        with self.assertRaises(release.ReleaseError):
            release.validate_manifest(root, "a" * 64)

    def test_release_tool_syntax_is_python_312_compatible(self):
        root = Path(__file__).resolve().parents[1]
        for source in (root / "deploy/release.py", root / "deploy/migrate.py", root / "scripts/deployment_preflight.py"):
            tree = ast.parse(source.read_text(encoding="utf-8"), filename=str(source), feature_version=(3, 12))
            for node in ast.walk(tree):
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                    self.assertFalse(isinstance(node.func.value, ast.Name) and node.func.value.id == "shutil" and node.func.attr == "chown"
                                     and any(keyword.arg == "follow_symlinks" for keyword in node.keywords),
                                     "shutil.chown does not accept follow_symlinks")
                    self.assertFalse(isinstance(node.func.value, ast.Name) and node.func.value.id == "os" and node.func.attr == "process_cpu_count",
                                     "os.process_cpu_count is newer than Python 3.12")

    def test_chown_tree_uses_non_following_os_chown(self):
        import types
        path = self.root / "ownership"
        path.mkdir()
        target = self.root / "ownership-target"
        target.mkdir()
        link = path / "linked-dir"
        try:
            link.symlink_to(target, target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("symlink creation is unavailable on this host")
        fake_pwd = types.SimpleNamespace(getpwnam=lambda _name: types.SimpleNamespace(pw_uid=123))
        fake_grp = types.SimpleNamespace(getgrnam=lambda _name: types.SimpleNamespace(gr_gid=456))
        with patch.dict("sys.modules", {"pwd": fake_pwd, "grp": fake_grp}), patch.object(release.os, "chown", create=True) as chown:
            release.chown_tree(path, {"SERVICE_USER": "svc", "SERVICE_GROUP": "svc"})
        calls = {Path(call.args[0]) for call in chown.call_args_list}
        self.assertIn(link, calls)
        self.assertNotIn(target, calls)
        self.assertTrue(all(call.kwargs.get("follow_symlinks") is False for call in chown.call_args_list))

    def test_job_status_does_not_call_running_result_success(self):
        job_id = "advisor24-test-job"
        path = self.root / "jobs" / f"{job_id}.json"
        path.parent.mkdir()
        path.write_text(json.dumps({"job_id": job_id, "status": "running"}), encoding="utf-8")
        output = "LoadState=loaded\nActiveState=activating\nSubState=start\nResult=success\nExecMainCode=\nExecMainStatus=0\n"
        with patch.object(release.subprocess, "run", return_value=Mock(returncode=0, stdout=output)):
            status = release.read_job_status({"JOB_DIR": str(path.parent)}, job_id)
        self.assertEqual(status["state"], "running")
        self.assertFalse(status["health_verified"])

    def test_job_status_requires_exit_and_health_record(self):
        job_id = "advisor24-test-job"
        path = self.root / "jobs" / f"{job_id}.json"
        path.parent.mkdir()
        path.write_text(json.dumps({"job_id": job_id, "status": "success", "exit_code": 0, "health_verified": True}), encoding="utf-8")
        output = "LoadState=loaded\nActiveState=active\nSubState=exited\nResult=success\nExecMainCode=1\nExecMainStatus=0\n"
        with patch.object(release.subprocess, "run", return_value=Mock(returncode=0, stdout=output)):
            status = release.read_job_status({"JOB_DIR": str(path.parent)}, job_id)
        self.assertEqual(status["state"], "success")
        self.assertTrue(status["health_verified"])

    def test_job_status_uses_stable_success_when_systemd_result_is_stale(self):
        job_id = "advisor24-stale-result"
        path = self.root / "jobs" / f"{job_id}.json"
        path.parent.mkdir()
        path.write_text(json.dumps({"job_id": job_id, "status": "success", "exit_code": 0, "health_verified": True}), encoding="utf-8")
        output = "LoadState=loaded\nActiveState=active\nSubState=exited\nResult=exit-code\nExecMainCode=exited\nExecMainStatus=0\n"
        with patch.object(release.subprocess, "run", return_value=Mock(returncode=0, stdout=output)):
            status = release.read_job_status({"JOB_DIR": str(path.parent)}, job_id)
        self.assertEqual(status["state"], "success")
        self.assertEqual(status["exit_code"], 0)
        self.assertTrue(status["health_verified"])
        self.assertEqual(status["systemd_result_warning"], "exit-code")

    def test_job_status_transport_failure_is_not_deploy_failure(self):
        with patch.object(release.subprocess, "run", side_effect=OSError("offline")):
            status = release.read_job_status({"JOB_DIR": str(self.root / "jobs")}, "advisor24-test-job")
        self.assertEqual(status["state"], "status_unavailable")
        self.assertEqual(status["reason"], "systemd_unavailable")

    def test_duplicate_job_id_never_invokes_second_deploy(self):
        args = argparse.Namespace(config=self.root / "config", archive=self.root / "a.zip", sha256=self.root / "a.sha",
                                  job_id="advisor24-repeat", apply_migrations=False, migration_approval="")
        cfg = {"JOB_DIR": str(self.root / "jobs")}
        with patch.object(release, "require_root"), patch.object(release, "load_config", return_value=cfg), \
             patch.object(release, "deploy", return_value=0) as deploy:
            self.assertEqual(release.run_deploy_job(args), 0)
            with self.assertRaisesRegex(release.ReleaseError, "already registered"):
                release.run_deploy_job(args)
        deploy.assert_called_once()

    def test_publish_uses_transient_job_and_status_only_reconnect(self):
        script = (Path(__file__).resolve().parents[1] / "scripts/publish.ps1").read_text(encoding="utf-8")
        self.assertIn("systemd-run --quiet --no-block", script)
        self.assertIn("job-status --config", script)
        self.assertIn("plan-release --archive", script)
        self.assertIn("evidence-plan --config", script)
        self.assertIn("attest-human --config", script)
        self.assertIn("no package was built or uploaded", script)
        self.assertIn("Read-OperatorInput", script)
        self.assertIn("Read-Host -Prompt", script)
        self.assertIn("Invoke-SshCapture", script)
        self.assertIn("[switch]$SkipTests", script)
        self.assertIn("[string]$ArchivePath", script)
        self.assertIn("Existing release archive version does not match its manifest", script)
        self.assertIn("$MigrationApprovalFingerprint -ne [string]$releasePlan.approval_fingerprint", script)
        self.assertIn("Configured test commands were not rerun", script)
        self.assertLess(script.index("evidence-plan --config"), script.index("release package"))
        self.assertIn("if ($JobId)", script)
        self.assertIn("RemainAfterExit=yes", script)
        self.assertIn('$jobId = "$version-$($hash.Substring(0,12))"', script)
        self.assertIn("systemd-run can have accepted the job just before SSH loses its", script)
        self.assertIn("same immutable unit", script)
        self.assertNotIn("Guid]::NewGuid", script)
        self.assertNotIn("'deploy --archive '", script)


if __name__ == "__main__":
    unittest.main(verbosity=2)

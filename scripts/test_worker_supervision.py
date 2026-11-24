"""Offline supervision checks: temporary DB only, mock processes and Bale."""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import create_engine
from core.runtime_guards import (
    LifetimeLock, RuntimeGuardError, validate_runtime_database,
    check_bot_policy, poller_lock, runtime_environment, supervisor_lock,
    token_fingerprint, validate_registered_poller, watch_registered_credential,
)


class GuardTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.env = patch.dict(os.environ, {
            "BOT_ENVIRONMENT": "staging", "ADVISOR24_PUBLISHING_DRY_RUN": "true",
            "BOT_RUNTIME_ALLOWED_IDS": "approved",
            "BOT_RUNTIME_DISABLED_IDS": "",
            "BOT_RUNTIME_LOCK_DIR": self.folder.name,
        })
        self.env.start()
        self.addCleanup(self.env.stop)
        self.engine = create_engine("sqlite:///" + str(Path(self.folder.name) / "test.db"))
        self.addCleanup(self.engine.dispose)

    def test_policy_fail_closed_and_staging_test_mapping(self):
        check_bot_policy("approved", "test")
        for bot_id, environment in [("other", "test"), ("approved", "production"), ("../approved", "test")]:
            with self.assertRaises(RuntimeGuardError):
                check_bot_policy(bot_id, environment)
        for value in ("", "false", "invalid"):
            with patch.dict(os.environ, {"ADVISOR24_PUBLISHING_DRY_RUN": value}):
                with self.assertRaises(RuntimeGuardError):
                    runtime_environment()
        with patch.dict(os.environ, {"BOT_ENVIRONMENT": "unknown"}):
            with self.assertRaises(RuntimeGuardError):
                runtime_environment()
        with patch.dict(os.environ, {"BOT_RUNTIME_ALLOWED_IDS": ""}):
            with self.assertRaises(RuntimeGuardError):
                check_bot_policy("approved", "test")
        with patch.dict(os.environ, {"BOT_RUNTIME_DISABLED_IDS": "approved"}):
            with self.assertRaises(RuntimeGuardError):
                check_bot_policy("approved", "test")

    def test_sqlite_token_uniqueness_release_and_different_tokens(self):
        first = poller_lock(self.engine, "fake-token")
        second = poller_lock(self.engine, "fake-token")
        other = poller_lock(self.engine, "other-token")
        self.addCleanup(first.release)
        self.addCleanup(second.release)
        self.addCleanup(other.release)
        self.assertTrue(first.acquire())
        self.assertFalse(second.acquire())
        self.assertTrue(other.acquire())
        first.assert_owned()
        first.release()
        with self.assertRaises(RuntimeGuardError):
            first.assert_owned()
        self.assertTrue(second.acquire())
        for path in Path(self.folder.name).glob("*.lock"):
            self.assertNotIn("fake-token", path.name)

    def test_sqlite_lock_cross_process_and_crash_release(self):
        # This is only a lock-holder interpreter, never a bot or worker.
        code = (
            "import sys, os; from sqlalchemy import create_engine; "
            "from core.runtime_guards import poller_lock; "
            "lock=poller_lock(create_engine(sys.argv[1]), 'child-token'); "
            "print(lock.acquire(), flush=True); sys.stdin.readline(); os._exit(0)"
        )
        child = subprocess.Popen([sys.executable, "-B", "-c", code, str(self.engine.url)],
                                 stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        try:
            self.assertEqual(child.stdout.readline().strip(), "True")
            lock = poller_lock(self.engine, "child-token")
            self.addCleanup(lock.release)
            self.assertFalse(lock.acquire())
            child.stdin.write("exit\n")
            child.stdin.flush()
            child.wait(timeout=5)
            self.assertTrue(lock.acquire())
        finally:
            if child.poll() is None:
                child.kill()
                child.wait(timeout=5)
            child.stdin.close()
            child.stdout.close()

    def test_supervisor_singleton_and_no_memory_sqlite(self):
        one, two = supervisor_lock(self.engine), supervisor_lock(self.engine)
        self.addCleanup(one.release)
        self.addCleanup(two.release)
        self.assertTrue(one.acquire())
        self.assertFalse(two.acquire())
        memory = create_engine("sqlite:///:memory:")
        self.addCleanup(memory.dispose)
        with self.assertRaises(RuntimeGuardError):
            supervisor_lock(memory).acquire()

    def test_postgres_dedicated_lock_query_loss_and_no_raw_token(self):
        connection = Mock()
        cursor = connection.cursor.return_value
        cursor.fetchone.return_value = (True,)
        engine = SimpleNamespace(dialect=SimpleNamespace(name="postgresql"), url="postgresql://unused")
        dedicated = Mock()
        dedicated.raw_connection.return_value = connection
        with patch("core.runtime_guards.create_engine", return_value=dedicated):
            lock = poller_lock(engine, "never-persist-this-token")
            self.assertTrue(lock.acquire())
            query, args = cursor.execute.call_args.args
            self.assertEqual(query, "SELECT pg_try_advisory_lock(%s)")
            self.assertIsInstance(args[0], int)
            self.assertNotIn("never-persist-this-token", lock.resource)
            self.assertIn(token_fingerprint("never-persist-this-token"), lock.resource)
            lock.assert_owned()
            cursor.execute.side_effect = OSError("secret connection info")
            with self.assertRaisesRegex(RuntimeGuardError, "ownership connection lost"):
                lock.assert_owned()
            lock.release()
            connection.close.assert_called_once()
            dedicated.dispose.assert_called_once()

    def test_postgres_contended_and_unavailable_fail_closed(self):
        engine = SimpleNamespace(dialect=SimpleNamespace(name="postgresql"), url="postgresql://unused")
        dedicated = Mock()
        dedicated.raw_connection.return_value.cursor.return_value.fetchone.return_value = (False,)
        with patch("core.runtime_guards.create_engine", return_value=dedicated):
            self.assertFalse(supervisor_lock(engine).acquire())
            dedicated.raw_connection.return_value.close.assert_called_once()
        with patch("core.runtime_guards.create_engine", side_effect=OSError("secret")):
            with self.assertRaisesRegex(RuntimeGuardError, "^runtime ownership lock unavailable$"):
                supervisor_lock(engine).acquire()


class RuntimeTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        from cryptography.fernet import Fernet
        cls.folder = tempfile.TemporaryDirectory()
        cls.env = patch.dict(os.environ, {
            "DATABASE_URL": "sqlite:///" + str(Path(cls.folder.name) / "runtime.db"),
            "TOKEN_ENCRYPTION_KEY": Fernet.generate_key().decode(),
            "BOT_ENVIRONMENT": "staging", "ADVISOR24_PUBLISHING_DRY_RUN": "true",
            "BOT_RUNTIME_ALLOWED_IDS": "approved,stopped,unverified",
            "BOT_RUNTIME_DISABLED_IDS": "",
            "ADVISOR24_AUTO_SCHEMA": "1",
        })
        cls.env.start()
        from core import db, runtime
        from core.models import Tenant, BaleBotIdentity
        from core.security import encrypt_token
        cls.db, cls.runtime = db, runtime
        if Path(db.engine.url.database or "").resolve() != (Path(cls.folder.name) / "runtime.db").resolve():
            raise RuntimeError("refusing to initialize a database outside this test's temporary directory")
        db.init_db()  # Brand-new temporary database only.
        with db.session_scope() as session:
            for index, (bot_id, environment, desired) in enumerate([
                ("approved", "test", "running"), ("live", "production", "running"),
                ("stopped", "test", "stopped"), ("unverified", "test", "running"),
            ]):
                tenant = Tenant(bot_id=bot_id, display_name=bot_id, environment=environment,
                                execution_mode="central", bot_type="advisor",
                                token_ciphertext=encrypt_token("fake-" + bot_id),
                                config_json=json.dumps({"desired_status": desired, "connection_status": "verified"}))
                session.add(tenant)
                session.flush()
                if bot_id != "unverified":
                    session.add(BaleBotIdentity(tenant_id=tenant.id, bale_bot_id=str(9000 + index)))

    @classmethod
    def tearDownClass(cls):
        cls.db.engine.dispose()
        cls.env.stop()
        cls.folder.cleanup()

    async def asyncSetUp(self):
        self.logs = patch.object(self.runtime, "record_log")
        self.logs.start()
        self.addCleanup(self.logs.stop)

    async def test_recovery_scope_crash_backoff_and_shutdown(self):
        process = Mock(pid=123)
        process.poll.return_value = None
        launcher = Mock(return_value=process)
        supervisor = self.runtime.RuntimeSupervisor(launcher=launcher, base_dir=Path(self.folder.name))
        first = await supervisor.restore_desired_runtimes()
        self.assertEqual(first["approved"], "started")
        self.assertEqual(first["live"], "skipped_environment_policy")
        self.assertEqual(first["stopped"], "skipped_not_requested")
        self.assertEqual(first["unverified"], "error_unverified_identity")
        await supervisor.restore_desired_runtimes()
        launcher.assert_called_once()
        process.poll.return_value = 1
        await supervisor.refresh_runtime()
        self.assertEqual((await supervisor.restore_desired_runtimes())["approved"], "backoff")
        supervisor.restart_after.clear()
        process.poll.return_value = None
        await supervisor.restore_desired_runtimes()
        self.assertEqual(launcher.call_count, 2)
        await supervisor.shutdown()
        process.terminate.assert_called_once()
        process.wait.assert_called_once_with(10)

    async def test_staging_never_invokes_global_schedulers_or_notifications(self):
        supervisor = self.runtime.RuntimeSupervisor(launcher=Mock(), base_dir=Path(self.folder.name))
        with patch.object(supervisor, "process_queued", new=AsyncMock()), \
             patch.object(supervisor, "restore_desired_runtimes", new=AsyncMock()), \
             patch.object(self.runtime, "cleanup_expired_property_cache"), \
             patch.object(self.runtime, "process_due_jobs", new=AsyncMock()) as publishing, \
             patch.object(self.runtime, "retry_failed_reports", new=AsyncMock()) as reporter, \
             patch.object(self.runtime, "default_client_factory") as client:
            task = asyncio.create_task(supervisor.run_forever(interval=0.001, ownership=SimpleNamespace(assert_owned=Mock())))
            await asyncio.sleep(0.015)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
            await supervisor._notify_ready("approved")
            publishing.assert_not_called()
            reporter.assert_not_called()
            client.assert_not_called()

    async def test_environment_is_checked_before_writes_and_no_pid_adoption(self):
        supervisor = self.runtime.RuntimeSupervisor(launcher=Mock(), base_dir=Path(self.folder.name))
        root = supervisor.runtime_dir
        with self.assertRaises(RuntimeGuardError):
            supervisor._prepare_env(SimpleNamespace(bot_id="live", environment="production"), "fake")
        self.assertFalse((root / "live").exists())
        process = Mock(pid=os.getpid())
        process.poll.return_value = None
        supervisor.launcher = Mock(return_value=process)
        from core.models import Tenant
        with self.db.session_scope() as session:
            tenant = session.query(Tenant).filter_by(bot_id="approved").one()
            config = self.runtime.config_of(tenant)
            config["runtime_pid"] = os.getpid()
            self.runtime.save_config(tenant, config)
        self.assertEqual((await supervisor.restore_desired_runtimes())["approved"], "started")
        supervisor.launcher.assert_called_once()
        await supervisor.shutdown()

    async def test_mixed_production_database_selects_only_production(self):
        supervisor = self.runtime.RuntimeSupervisor(launcher=Mock(), base_dir=Path(self.folder.name))
        with patch.dict(os.environ, {"BOT_ENVIRONMENT": "production", "BOT_RUNTIME_ALLOWED_IDS": ""}):
            self.assertEqual(supervisor.eligible_bot_ids(), {"live"})

    async def test_test_environment_requires_explicit_allowlist_and_excludes_production(self):
        supervisor = self.runtime.RuntimeSupervisor(launcher=Mock(), base_dir=Path(self.folder.name))
        with patch.dict(os.environ, {
            "BOT_ENVIRONMENT": "test",
            "ADVISOR24_PUBLISHING_DRY_RUN": "true",
            "BOT_RUNTIME_ALLOWED_IDS": "approved",
            "BOT_RUNTIME_DISABLED_IDS": "live",
        }):
            self.assertEqual(supervisor.eligible_bot_ids(), {"approved"})
        with patch.dict(os.environ, {
            "BOT_ENVIRONMENT": "test",
            "ADVISOR24_PUBLISHING_DRY_RUN": "true",
            "BOT_RUNTIME_ALLOWED_IDS": "",
            "BOT_RUNTIME_DISABLED_IDS": "",
        }):
            self.assertEqual(supervisor.eligible_bot_ids(), set())

    async def test_production_background_passes_scope_to_all_dispatchers(self):
        supervisor = self.runtime.RuntimeSupervisor(launcher=Mock(), base_dir=Path(self.folder.name))
        with patch.dict(os.environ, {"BOT_ENVIRONMENT": "production", "BOT_RUNTIME_ALLOWED_IDS": "live"}), \
             patch.object(supervisor, "process_queued", new=AsyncMock()), \
             patch.object(supervisor, "restore_desired_runtimes", new=AsyncMock()), \
             patch.object(self.runtime, "cleanup_expired_property_cache"), \
             patch.object(self.runtime, "process_due_jobs", new=AsyncMock()) as publishing, \
             patch.object(self.runtime, "retry_failed_reports", new=AsyncMock()) as reporter, \
             patch.object(self.runtime, "refresh_pending_search_links") as links:
            task = asyncio.create_task(supervisor.run_forever(interval=0.001, ownership=Mock(spec=LifetimeLock)))
            for _ in range(100):
                if publishing.called and reporter.called and links.called:
                    break
                await asyncio.sleep(0.005)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
            publishing.assert_awaited_once_with(limit=4, bot_ids={"live"})
            reporter.assert_awaited_once_with(bot_ids={"live"})
            links.assert_called_once_with(2, bot_ids={"live"})

    async def test_schema_gate_is_read_only_in_deployments(self):
        with patch.object(self.db, "AUTO_SCHEMA", True), patch.object(self.db, "init_db") as init:
            with self.assertRaisesRegex(RuntimeGuardError, "ADVISOR24_AUTO_SCHEMA=0"):
                validate_runtime_database()
            init.assert_not_called()
        with patch.object(self.db, "AUTO_SCHEMA", False), patch.object(self.db, "init_db") as init:
            validate_runtime_database()
            init.assert_called_once()

    async def test_staging_queue_does_not_claim_production_commands(self):
        from core.models import RuntimeCommand
        with self.db.session_scope() as db:
            db.add(RuntimeCommand(command_id="foreign-env", bot_id="live", command="start", status="queued"))
        supervisor = self.runtime.RuntimeSupervisor(launcher=Mock(), base_dir=Path(self.folder.name))
        with patch.object(supervisor, "refresh_runtime", new=AsyncMock()):
            self.assertEqual(await supervisor.process_queued(), 0)
        with self.db.session_scope() as db:
            self.assertEqual(db.query(RuntimeCommand).filter_by(command_id="foreign-env").one().status, "queued")

    async def test_stop_timeout_kills_only_owned_process(self):
        supervisor = self.runtime.RuntimeSupervisor(launcher=Mock(), base_dir=Path(self.folder.name))
        process = Mock()
        process.poll.return_value = None
        process.wait.side_effect = [subprocess.TimeoutExpired("fake", 10), 0]
        supervisor.processes["approved"] = process
        await supervisor.shutdown()
        process.terminate.assert_called_once()
        process.kill.assert_called_once()
        self.assertEqual(process.wait.call_count, 2)
        self.assertFalse(supervisor.processes)

    async def test_bot_startup_failure_releases_lock_before_any_network(self):
        from bot import main as bot_main
        ownership = Mock(spec=LifetimeLock)
        ownership.acquire.return_value = True
        with patch.dict(os.environ, {"BOT_RUNTIME_ID": "approved", "BOT_TENANT_ENVIRONMENT": "test"}), \
             patch.object(bot_main, "BALE_TOKEN", "fake-approved"), \
             patch.object(bot_main, "poller_lock", return_value=ownership), \
             patch.object(bot_main, "install_database_logging"), \
             patch.object(bot_main, "validate_runtime_database"), \
             patch.object(bot_main, "log"), patch.object(bot_main, "_runtime_event"), \
             patch.object(bot_main, "shutdown_images"), \
             patch.object(bot_main.config_loader, "load_config", side_effect=ValueError("bad config")), \
             patch.object(bot_main, "AsyncBaleClient") as client:
            with self.assertRaises(ValueError):
                await bot_main.main()
            client.assert_not_called()
            ownership.release.assert_called_once()

    async def test_manual_poller_rejects_registry_mismatch_before_client_or_lock(self):
        from bot import main as bot_main
        for bot_id, token, claim, expected in (
            ("live", "fake-live", "test", "tenant environment does not match"),
            ("approved", "fake-live", "test", "token does not match"),
            ("approved", "fake-approved", "production", "environment label differs"),
            ("unknown", "fake-approved", "test", "not registered"),
            ("approved", "", "test", "token does not match"),
        ):
            with self.subTest(bot_id=bot_id, claim=claim, expected=expected), \
                 patch.dict(os.environ, {"BOT_RUNTIME_ID": bot_id, "BOT_TENANT_ENVIRONMENT": claim,
                                        "BOT_RUNTIME_ALLOWED_IDS": bot_id}), \
                 patch.object(bot_main, "BALE_TOKEN", token), \
                 patch.object(bot_main, "validate_runtime_database"), \
                 patch.object(bot_main, "poller_lock") as lock, \
                 patch.object(bot_main, "AsyncBaleClient") as client:
                with self.assertRaisesRegex(RuntimeGuardError, expected):
                    await bot_main.main()
                client.assert_not_called()
                lock.assert_not_called()

    async def test_registered_token_comparison_is_constant_time_and_claim_optional(self):
        import hmac
        with patch.dict(os.environ, {"BOT_TENANT_ENVIRONMENT": ""}), \
             patch("core.runtime_guards.hmac.compare_digest", wraps=hmac.compare_digest) as compare:
            validate_registered_poller("approved", "fake-approved")
            compare.assert_called_once_with(b"fake-approved", b"fake-approved")

    async def test_rotated_registry_token_stops_stale_poller(self):
        from core.security import encrypt_token
        with self.db.session_scope() as db:
            tenant = db.query(self.runtime.Tenant).filter_by(bot_id="approved").one()
            original = tenant.token_ciphertext
            tenant.token_ciphertext = encrypt_token("fake-rotated")
        try:
            with patch("core.runtime_guards.asyncio.sleep", new=AsyncMock()):
                with self.assertRaisesRegex(RuntimeGuardError, "runtime token does not match registered tenant"):
                    await watch_registered_credential("approved", "fake-approved", interval=0)
        finally:
            with self.db.session_scope() as db:
                db.query(self.runtime.Tenant).filter_by(bot_id="approved").one().token_ciphertext = original

    async def test_registry_read_failure_retries_before_rotation_stop(self):
        transient = RuntimeGuardError("runtime registry credential validation failed")
        rotated = RuntimeGuardError("runtime token does not match registered tenant")
        with patch("core.runtime_guards.validate_registered_poller",
                   side_effect=[transient, rotated]) as validate, \
             patch("core.runtime_guards.asyncio.sleep", new=AsyncMock()) as sleep:
            with self.assertRaisesRegex(RuntimeGuardError, "runtime token does not match"):
                await watch_registered_credential("approved", "fake-approved", interval=0)
        self.assertEqual(validate.call_count, 2)
        self.assertEqual([call.args[0] for call in sleep.await_args_list], [0, 2, 0])

    async def test_registry_read_failure_recovers_without_stopping_poller(self):
        transient = RuntimeGuardError("runtime registry credential validation failed")
        with patch("core.runtime_guards.validate_registered_poller",
                   side_effect=[transient, None]) as validate, \
             patch("core.runtime_guards.asyncio.sleep",
                   new=AsyncMock(side_effect=[None, None, None, asyncio.CancelledError()])) as sleep:
            with self.assertRaises(asyncio.CancelledError):
                await watch_registered_credential("approved", "fake-approved", interval=0)
        self.assertEqual(validate.call_count, 2)
        self.assertEqual([call.args[0] for call in sleep.await_args_list], [0, 2, 0, 0])

    async def test_sustained_registry_outage_stops_only_after_grace(self):
        transient = RuntimeGuardError("runtime registry credential validation failed")
        with patch("core.runtime_guards.validate_registered_poller", side_effect=transient), \
             patch("core.runtime_guards.REGISTRY_UNAVAILABLE_GRACE_SECONDS", 5), \
             patch("core.runtime_guards._monotonic", side_effect=[10, 16]), \
             patch("core.runtime_guards.asyncio.sleep", new=AsyncMock()) as sleep:
            with self.assertRaisesRegex(RuntimeGuardError, "beyond grace period"):
                await watch_registered_credential("approved", "fake-approved", interval=0)
        sleep.assert_awaited_once_with(0)

    async def test_recovery_after_rotation_uses_only_current_registry_token(self):
        from core.security import encrypt_token
        process = Mock(pid=123)
        process.poll.return_value = None
        launcher = Mock(return_value=process)
        supervisor = self.runtime.RuntimeSupervisor(launcher=launcher, base_dir=Path(self.folder.name))
        assert (await supervisor.restore_desired_runtimes())["approved"] == "started"
        self.assertEqual(launcher.call_args.args[1], "fake-approved")
        with self.db.session_scope() as db:
            tenant = db.query(self.runtime.Tenant).filter_by(bot_id="approved").one()
            original = tenant.token_ciphertext
            tenant.token_ciphertext = encrypt_token("fake-rotated")
        try:
            process.poll.return_value = 1
            await supervisor.refresh_runtime()
            supervisor.restart_after.clear()
            new_process = Mock(pid=124)
            new_process.poll.return_value = None
            launcher.return_value = new_process
            assert (await supervisor.restore_desired_runtimes())["approved"] == "started"
            self.assertEqual(launcher.call_args.args[1], "fake-rotated")
            await supervisor.shutdown()
        finally:
            with self.db.session_scope() as db:
                db.query(self.runtime.Tenant).filter_by(bot_id="approved").one().token_ciphertext = original

    async def test_registry_decryption_errors_are_sanitized_and_block_client(self):
        from bot import main as bot_main
        with patch.dict(os.environ, {"BOT_RUNTIME_ID": "approved", "BOT_TENANT_ENVIRONMENT": "test"}), \
             patch.object(bot_main, "BALE_TOKEN", "fake-approved"), \
             patch.object(bot_main, "validate_runtime_database"), \
             patch("core.security.decrypt_token", side_effect=ValueError("private-token-and-key")), \
             patch.object(bot_main, "AsyncBaleClient") as client:
            with self.assertRaisesRegex(RuntimeGuardError, "^runtime registry credential validation failed$"):
                await bot_main.main()
            client.assert_not_called()

    async def test_legacy_run_launcher_preserves_selected_bot_environment(self):
        import run
        selected = {"BOT_RUNTIME_ID": "approved", "BOT_TENANT_ENVIRONMENT": "test",
                    "BOT_RUNTIME_TOKEN": "fake-approved"}
        with patch.dict(os.environ, selected), patch.object(run, "log"), \
             patch.object(run.subprocess, "call", side_effect=KeyboardInterrupt) as launch:
            run.run_bot_loop()
            inherited = launch.call_args.kwargs["env"]
            self.assertTrue(all(inherited[key] == value for key, value in selected.items()))

    async def test_bot_graceful_cleanup_and_client_close(self):
        from bot import main as bot_main
        ownership = Mock(spec=LifetimeLock)
        ownership.acquire.return_value = True
        client = Mock(aclose=AsyncMock(), get_me=AsyncMock())
        restore = Mock()

        async def forever(*_):
            await asyncio.Event().wait()

        with patch.dict(os.environ, {"BOT_RUNTIME_ID": "approved", "BOT_TENANT_ENVIRONMENT": "test"}), \
             patch.object(bot_main, "BALE_TOKEN", "fake-approved"), \
             patch.object(bot_main, "poller_lock", return_value=ownership), \
             patch.object(bot_main, "install_database_logging"), \
             patch.object(bot_main, "validate_runtime_database"), \
             patch.object(bot_main, "install_stop_signals", return_value=restore), \
             patch.object(bot_main, "log"), patch.object(bot_main, "_runtime_event"), \
             patch.object(bot_main, "shutdown_images"), patch.object(bot_main, "set_client"), \
             patch.object(bot_main.config_loader, "load_config"), \
             patch.object(bot_main, "AsyncBaleClient", return_value=client), \
             patch.object(bot_main, "_poll_loop", side_effect=forever), \
             patch.object(bot_main, "watch_ownership", side_effect=forever), \
             patch.object(bot_main, "_restart_watcher", new=AsyncMock()):
            await bot_main.main()
            client.aclose.assert_awaited_once()
            ownership.release.assert_called_once()
            restore.assert_called_once()

    async def test_poller_ownership_loss_never_retries_or_calls_bale(self):
        from bot import main as bot_main
        ownership = Mock(spec=LifetimeLock)
        ownership.assert_owned.side_effect = RuntimeGuardError("lost")
        client = Mock(get_updates=AsyncMock())
        with self.assertRaises(RuntimeGuardError):
            await bot_main._poll_loop(client, ownership)
        client.get_updates.assert_not_called()

    async def test_poll_failure_backoff_and_sanitized_error(self):
        from bot import main as bot_main
        client = Mock(get_updates=AsyncMock(side_effect=OSError("raw-secret-token")))
        with patch.object(bot_main, "log") as log, patch.object(bot_main, "_runtime_event"), \
             patch.object(bot_main.asyncio, "sleep", new=AsyncMock(side_effect=asyncio.CancelledError)) as sleep:
            with self.assertRaises(asyncio.CancelledError):
                await bot_main._poll_loop(client, Mock(spec=LifetimeLock))
            sleep.assert_awaited_once_with(3)
            self.assertNotIn("raw-secret-token", str(log.call_args))

    async def test_worker_lock_loss_cancels_supervision_and_releases(self):
        import worker
        ownership = Mock(spec=LifetimeLock)
        ownership.acquire.return_value = True

        async def run_forever(**_):
            await asyncio.Event().wait()

        with patch.object(worker, "supervisor_lock", return_value=ownership), \
             patch.object(worker.db, "AUTO_SCHEMA", False), \
             patch.object(worker, "install_database_logging"), \
             patch.object(worker, "validate_runtime_database"), \
             patch.object(worker, "install_stop_signals", return_value=Mock()), \
             patch.object(worker, "RuntimeSupervisor", return_value=SimpleNamespace(run_forever=run_forever)), \
             patch.object(worker, "watch_ownership", new=AsyncMock(side_effect=RuntimeGuardError("lost"))):
            with self.assertRaises(RuntimeGuardError):
                await worker.main()
            ownership.release.assert_called_once()

    async def test_worker_normalization_only_for_auto_schema_bootstrap(self):
        import worker
        for auto_schema in (False, True):
            ownership = Mock(spec=LifetimeLock)
            ownership.acquire.return_value = True
            # Stop before constructing a supervisor; this exercises startup
            # gates with no real schema work, signals or pollers.
            with self.subTest(auto_schema=auto_schema), \
                 patch.dict(os.environ, {"BOT_ENVIRONMENT": "test"}), \
                 patch.object(worker.db, "AUTO_SCHEMA", auto_schema), \
                 patch.object(worker, "supervisor_lock", return_value=ownership), \
                 patch.object(worker, "validate_runtime_database") as validate, \
                 patch.object(worker, "normalize_tenant_dimensions") as normalize, \
                 patch.object(worker, "install_stop_signals", side_effect=RuntimeError("stop after startup gates")), \
                 patch.object(worker, "RuntimeSupervisor") as supervisor:
                with self.assertRaisesRegex(RuntimeError, "stop after startup gates"):
                    await worker.main()
                validate.assert_called_once()
                if auto_schema:
                    normalize.assert_called_once()
                else:
                    normalize.assert_not_called()
                supervisor.assert_not_called()
                ownership.release.assert_called_once()


if __name__ == "__main__":
    unittest.main(verbosity=2)

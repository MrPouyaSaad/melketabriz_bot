"""Isolated tests for release gates and health controls.

No SSH, systemd, PostgreSQL, HTTP, application import, or production path is
used. External commands and HTTPS responses are replaced with bounded fakes.
"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import tempfile
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("advisor24_release_controls", ROOT / "deploy" / "release.py")
assert SPEC and SPEC.loader
release = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(release)


class Response:
    def __init__(self, status: int, content_type: str, body: bytes):
        self.status = status
        self.headers = {"Content-Type": content_type}
        self._body = body

    def read(self, _limit: int) -> bytes:
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False


class Opener:
    def __init__(self, failed: bool = False):
        self.failed = failed

    def open(self, request, timeout=10):
        if self.failed:
            return Response(500, "application/json", b'{"ok":false}')
        url = request.full_url
        if url.endswith("/health"):
            return Response(200, "application/json", b'{"ok":true}')
        if url.endswith(".js"):
            return Response(200, "text/javascript", b"ok")
        if url.endswith(".css"):
            return Response(200, "text/css", b"ok")
        return Response(200, "text/html", b"<html></html>")


def config(root: Path) -> dict[str, str]:
    shared = root / "shared"
    return {
        "SERVICE_USER": "advisor24",
        "SERVICE_GROUP": "advisor24",
        "ENV_FILE": str(root / "production.env"),
        "SHARED_DIR": str(shared),
        "RUNTIME_DATA_ROOT": str(root / "runtime_data"),
        "PGSERVICE": "advisor24-test",
        "HEALTH_URL": "https://advisor24.ir/health",
        "MINIAPP_URL": "https://advisor24.ir/miniapp/links",
        "STATIC_JS_URL": "https://advisor24.ir/static/js/miniapp.js",
        "STATIC_CSS_URL": "https://advisor24.ir/static/css/miniapp.css",
        "WEB_UNIT": "web.service",
        "WORKER_UNIT": "worker.service",
        "REPORTER_UNIT": "reporter.service",
        "AI_CHAT_REPORTER_UNIT": "ai-chat-reporter.service",
        "AI_CHAT_VISIT_UNIT": "ai-chat-visit.service",
        "REFRESH_TIMER": "refresh.timer",
        "REPORTER_REQUIRED": "1",
        "ENABLE_LINK_REFRESH": "1",
        "MAX_NEW_RESTARTS": "2",
        "LOG_FILE": str(root / "release.log"),
    }


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="advisor24-release-controls-") as folder:
        root = Path(folder)
        cfg = config(root)
        (root / "production.env").write_text("RECEIPT_STORAGE_ROOT=" + str(root / "runtime_data") + "\n", encoding="utf-8")
        for path in release.stable_paths(cfg).values():
            path.mkdir(parents=True, exist_ok=True)

        with patch.object(release.subprocess, "run", return_value=type("Result", (), {"returncode": 0})()) as run:
            release.validate_storage(cfg)
            assert run.call_count == len(release.stable_paths(cfg))

        missing = next(iter(release.stable_paths(cfg).values()))
        missing.rmdir()
        try:
            release.validate_storage(cfg)
        except release.ReleaseError as exc:
            assert "incomplete" in str(exc)
        else:
            raise AssertionError("missing storage was accepted")
        missing.mkdir()

        failed_result = type("Result", (), {"returncode": 1})()
        with patch.object(release.subprocess, "run", return_value=failed_result):
            try:
                release.validate_storage(cfg)
            except release.ReleaseError as exc:
                assert "cannot write" in str(exc)
            else:
                raise AssertionError("unwritable storage was accepted")

        with patch.object(release, "run_command"), patch.object(release, "pg_env", return_value={}), patch.object(release, "build_opener", return_value=Opener()):
            release.service_health(cfg, require_running=False)

        with patch.object(release, "run_command"), patch.object(release, "pg_env", return_value={}), patch.object(release, "build_opener", return_value=Opener(failed=True)):
            try:
                release.service_health(cfg, require_running=False)
            except release.ReleaseError as exc:
                assert "HTTP health" in str(exc)
            else:
                raise AssertionError("failed HTTPS health was accepted")

        with patch.object(release, "run_command"), patch.object(release, "_systemd_properties", return_value={"MainPID": "123", "NRestarts": "5"}):
            try:
                release.service_health(cfg, require_running=True, restart_baseline={unit: 2 for unit in release._required_service_units(cfg)})
            except release.ReleaseError as exc:
                assert "restart loop" in str(exc)
            else:
                raise AssertionError("restart loop was accepted")

        backup = root / "backup"
        backup.mkdir()
        (backup / "migration-state-before.json").write_text(json.dumps({"applied": {"001": "abc"}}), encoding="utf-8")
        current = root / "current"
        current.mkdir()
        with patch.object(release, "migration_plan", return_value={"applied": {"001": "different"}}):
            try:
                release.validate_rollback_schema(cfg, backup, current)
            except release.ReleaseError as exc:
                assert "schema differs" in str(exc)
            else:
                raise AssertionError("incompatible rollback was accepted")
        with patch.object(release, "migration_plan", return_value={"applied": {"001": "abc"}}):
            release.validate_rollback_schema(cfg, backup, current)

    print("RELEASE_CONTROLS_SMOKE: PASS (storage, HTTPS health, restart loop, rollback schema gate)")


if __name__ == "__main__":
    main()

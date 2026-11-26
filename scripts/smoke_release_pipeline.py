"""Isolated deployment-pipeline safety tests; no SSH, systemd, DB, or app import."""
from __future__ import annotations

import hashlib
import importlib.util
import json
from pathlib import Path
import tempfile
import zipfile
from unittest.mock import Mock, patch


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("advisor24_release", ROOT / "deploy" / "release.py")
assert SPEC and SPEC.loader
release = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(release)
MIGRATION_SPEC = importlib.util.spec_from_file_location("advisor24_migrate", ROOT / "deploy" / "migrate.py")
assert MIGRATION_SPEC and MIGRATION_SPEC.loader
migrate = importlib.util.module_from_spec(MIGRATION_SPEC)
MIGRATION_SPEC.loader.exec_module(migrate)


def valid_archive(path: Path) -> None:
    manifest = {
        "protocol": release.PROTOCOL_VERSION,
        "version": "advisor24-test-1",
        "build_utc": "2026-11-23T00:00:00Z",
    }
    with zipfile.ZipFile(path, "w") as bundle:
        bundle.writestr("release-manifest.json", json.dumps(manifest))
        for item in ("requirements.txt", "web_server.py", "worker.py", "reporter_worker.py", "deploy/release.py"):
            bundle.writestr(item, "pass\n")
        for item in ("core/__init__.py", "apps/__init__.py", "bot/__init__.py"):
            bundle.writestr(item, "")


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="advisor24-release-smoke-") as folder:
        root = Path(folder)
        archive = root / "advisor24-test-1.zip"
        valid_archive(archive)
        digest = hashlib.sha256(archive.read_bytes()).hexdigest()
        checksum = root / "archive.sha256"
        checksum.write_text(f"{digest} *{archive.name}\n", encoding="ascii")
        assert release.verify_checksum(archive, checksum) == digest
        extracted = root / "extract"
        extracted.mkdir()
        release.safe_extract(archive, extracted)
        assert release.validate_manifest(extracted, digest)["version"] == "advisor24-test-1"

        manifest_path = extracted / "release-manifest.json"
        manifest_bytes = manifest_path.read_bytes()
        manifest_path.write_bytes(manifest_bytes)
        assert release.validate_manifest(extracted, digest)["version"] == "advisor24-test-1"
        manifest_path.write_bytes(b"\xef\xbb\xbf" + manifest_bytes)
        assert release.validate_manifest(extracted, digest)["version"] == "advisor24-test-1"
        manifest_path.write_bytes(b"{not-json")
        try:
            release.validate_manifest(extracted, digest)
        except release.ReleaseError:
            pass
        else:
            raise AssertionError("invalid JSON manifest was accepted")
        manifest_path.write_bytes(manifest_bytes)

        checksum.write_text("0" * 64 + " *advisor24-test-1.zip\n", encoding="ascii")
        try:
            release.verify_checksum(archive, checksum)
        except release.ReleaseError:
            pass
        else:
            raise AssertionError("checksum failure was accepted")

        traversal = root / "traversal.zip"
        with zipfile.ZipFile(traversal, "w") as bundle:
            bundle.writestr("../escaped.txt", "blocked")
        try:
            release.safe_extract(traversal, root / "bad-extract")
        except release.ReleaseError:
            pass
        else:
            raise AssertionError("archive traversal was accepted")

        migrations = root / "migrations"
        migrations.mkdir()
        good = migrations / "20261123_0001_add_index.sql"
        good.write_text("-- advisor24: additive\nCREATE INDEX IF NOT EXISTS test_idx ON sample(id);\n", encoding="utf-8")
        assert migrate.validate_file(good)[0] == good.name
        bad = migrations / "20261123_0002_bad.sql"
        bad.write_text("-- advisor24: additive\nDROP TABLE sample;\n", encoding="utf-8")
        try:
            migrate.validate_file(bad)
        except migrate.MigrationError:
            pass
        else:
            raise AssertionError("destructive migration was accepted")

        assert release.safe_text("token=secret https://example.invalid/launch") == "token=[REDACTED] [URL]"

        preflight = json.dumps({
            "ready": False,
            "checks": [
                {"check": "single_worker_and_scheduler", "status": "BLOCK", "message": "Evidence is stale."},
                {"check": "schema", "status": "PASS", "message": "ok"},
            ],
        })
        with patch.object(release.subprocess, "run", return_value=Mock(returncode=1, stdout=preflight)), \
             patch.object(release, "_write_log") as write_log:
            try:
                release.run_command({"LOG_FILE": str(root / "release.log")}, "read-only-preflight", ["preflight"])
            except release.ReleaseError as exc:
                assert "single_worker_and_scheduler" in str(exc)
                assert "Evidence is stale." in str(exc)
            else:
                raise AssertionError("preflight blockers were not surfaced")
            assert any("blocked checks: single_worker_and_scheduler" in call.args[1] for call in write_log.call_args_list)
    print("RELEASE_PIPELINE_SMOKE: PASS (checksum, archive traversal, BOM/no-BOM/invalid manifest, storage policy, migration rejection, redaction)")


if __name__ == "__main__":
    main()

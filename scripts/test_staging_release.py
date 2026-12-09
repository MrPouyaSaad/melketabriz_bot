"""Staging release tests use synthetic files and temporary SQLite databases."""
from contextlib import redirect_stdout
from io import StringIO
import hashlib
from pathlib import Path
import re
import subprocess
import tempfile
import unittest
import zipfile

from core.org_core import OrgBase
from divar_collector.models import Base as DivarBase
from deploy import migrate as pg_migrate
from deploy.release import RELEASE_SCOPE_FULL, validate_archive
from scripts.staging_smoke import main as staging_smoke


ROOT = Path(__file__).resolve().parents[1]
ORG_MIGRATION = ROOT / "deploy" / "migrations" / "20261204_0001_org_core.sql"


class StagingReleaseTests(unittest.TestCase):
    def test_registered_postgres_migration_covers_organization_tables(self):
        names = {path.name for path in pg_migrate.migration_files(ROOT / "deploy")}
        self.assertIn(ORG_MIGRATION.name, names)
        name, digest = pg_migrate.validate_file(ORG_MIGRATION)
        self.assertEqual(name, ORG_MIGRATION.name)
        self.assertEqual(len(digest), 64)
        sql = ORG_MIGRATION.read_text(encoding="utf-8")
        blocks = {
            name: body for name, body in re.findall(
                r"CREATE\s+TABLE\s+IF\s+NOT\s+EXISTS\s+([A-Za-z_]\w*)\s*\((.*?)\n\);",
                sql, re.I | re.S,
            )
        }
        self.assertEqual(set(blocks), set(OrgBase.metadata.tables))
        for name, table in OrgBase.metadata.tables.items():
            columns = {
                line.strip().split()[0].rstrip(",")
                for line in blocks[name].splitlines()
                if line.strip() and line.strip().split()[0].upper() not in {
                    "CONSTRAINT", "PRIMARY", "UNIQUE", "CHECK", "FOREIGN",
                }
            }
            self.assertEqual(columns, {column.name for column in table.columns}, name)
        self.assertIn("REFERENCES owners(id)", sql)

    def test_registered_migrations_cover_every_divar_orm_index(self):
        index_pattern = re.compile(
            r"CREATE\s+(UNIQUE\s+)?INDEX\s+IF\s+NOT\s+EXISTS\s+"
            r"[A-Za-z_]\w*\s+ON\s+([A-Za-z_]\w*)\s*\(([^)]*)\)",
            re.I,
        )
        migrated_indexes = set()
        for path in pg_migrate.migration_files(ROOT / "deploy"):
            for unique, table, columns in index_pattern.findall(
                path.read_text(encoding="utf-8")
            ):
                migrated_indexes.add(
                    (
                        table,
                        tuple(column.strip().strip('"') for column in columns.split(",")),
                        bool(unique),
                    )
                )
        model_indexes = {
            (
                table.name,
                tuple(expression.name for expression in index.expressions),
                bool(index.unique),
            )
            for table in DivarBase.metadata.tables.values()
            for index in table.indexes
        }
        self.assertEqual(model_indexes - migrated_indexes, set())

    def test_worker_services_are_staging_only_restartable_and_opt_in(self):
        service_dir = ROOT / "deploy" / "org-sandbox"
        files = {
            "web": service_dir / "advisor24-staging-web.service.example",
            "ceo": service_dir / "advisor24-ceo-autonomy.service.example",
            "visit": service_dir / "central-visit-worker.service.example",
            "reporter": service_dir / "reporter-worker.service.example",
        }
        for role, path in files.items():
            contents = path.read_text(encoding="utf-8")
            self.assertIn("User=advisor24-staging", contents, role)
            self.assertIn("Restart=on-failure", contents, role)
            self.assertIn("ProtectSystem=strict", contents, role)
        self.assertIn("ConditionPathExists=/etc/advisor24-staging/ENABLE_ORG_AUTONOMY",
                      files["ceo"].read_text(encoding="utf-8"))
        self.assertIn("ConditionPathExists=/etc/advisor24-staging/ENABLE_CENTRAL_VISIT_WORKER",
                      files["visit"].read_text(encoding="utf-8"))
        reporter = files["reporter"].read_text(encoding="utf-8")
        self.assertIn("ConditionPathExists=/etc/advisor24-staging/ENABLE_REPORTER_WORKER", reporter)
        self.assertIn("/usr/bin/flock -n", reporter)

    def test_internal_api_ingress_is_private_and_rate_limited(self):
        nginx = (ROOT / "deploy" / "nginx" / "advisor24-staging.conf.example").read_text(encoding="utf-8")
        self.assertIn("limit_req_zone $binary_remote_addr zone=advisor24_staging_org_api", nginx)
        self.assertIn("location ^~ /api/internal/org/v1/", nginx)
        self.assertIn("allow 127.0.0.1;", nginx)
        self.assertIn("allow ::1;", nginx)
        self.assertIn("deny all;", nginx)
        self.assertIn("limit_req_status 429;", nginx)
        self.assertIn("location ^~ /ai-chat/organization", nginx)

    def test_dot_real_data_bridge_is_explicitly_proxied_on_staging_only(self):
        nginx = (ROOT / "deploy" / "nginx" / "advisor24-dot-staging.conf.example").read_text(encoding="utf-8")
        self.assertIn("location = /dot-console/bridge", nginx)
        self.assertIn("proxy_pass http://127.0.0.1:8082;", nginx)
        self.assertNotIn("/dot-console/bridge", (ROOT / "deploy" / "nginx" / "advisor24.conf.example").read_text(encoding="utf-8"))

    def test_environment_template_has_disabled_flags_and_no_secret_values(self):
        template = (ROOT / "deploy" / "staging.env.example").read_text(encoding="utf-8")
        self.assertIn("BOT_ENVIRONMENT=staging", template)
        self.assertIn("WEB_HOST=127.0.0.1", template)
        self.assertIn("ADVISOR24_ORG_CORE_ENABLED=0", template)
        self.assertIn("ADVISOR24_ORG_AUTONOMY_ENABLED=0", template)
        secret_names = re.compile(r"(?:SECRET|TOKEN|PASSWORD|ENCRYPTION|CONTACT_KEY)", re.I)
        for line in template.splitlines():
            if "=" in line and secret_names.search(line.split("=", 1)[0]):
                self.assertEqual(line.split("=", 1)[1], "", line.split("=", 1)[0])

    def test_synthetic_schema_smoke_has_no_operational_database(self):
        output = StringIO()
        with redirect_stdout(output):
            self.assertEqual(staging_smoke(), 0)
        self.assertIn("STAGING_SMOKE: PASS", output.getvalue())

    def test_full_release_is_reproducible_validated_and_non_overwriting(self):
        powershell = "powershell.exe"
        with tempfile.TemporaryDirectory(prefix="advisor24-release-test-") as directory:
            root = Path(directory)
            outputs = [root / "advisor24-staging-repro-a.zip", root / "advisor24-staging-repro-b.zip"]
            for output in outputs:
                result = subprocess.run(
                    [powershell, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                     str(ROOT / "scripts" / "build_release.ps1"),
                     "-ProjectRoot", str(ROOT), "-OutputPath", str(output),
                     "-Version", "advisor24-staging-repro-test"],
                    capture_output=True, text=True, check=False,
                )
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            first_hash = hashlib.sha256(outputs[0].read_bytes()).digest()
            second_hash = hashlib.sha256(outputs[1].read_bytes()).digest()
            self.assertEqual(first_hash, second_hash)
            for output in outputs:
                checksum = output.with_name(output.name + ".sha256")
                self.assertEqual(checksum.read_text(encoding="utf-8").strip(),
                                 hashlib.sha256(output.read_bytes()).hexdigest())
                manifest = validate_archive(output, checksum, RELEASE_SCOPE_FULL)
                self.assertEqual(manifest["version"], "advisor24-staging-repro-test")
                with zipfile.ZipFile(output) as bundle:
                    names = set(bundle.namelist())
                    self.assertIn("deploy/STAGING_RELEASE.md", names)
                    self.assertIn("deploy/migrations/20261204_0001_org_core.sql", names)
                    for required in (
                        "scripts/bootstrap_staging_postgres.py",
                        "scripts/grant_staging_app_access.py",
                        "scripts/staging_postgres_rehearsal.py",
                        "deploy/staging-bootstrap.env.example",
                        "deploy/staging-pg-service.conf.example",
                    ):
                        self.assertIn(required, names)
                    self.assertFalse(any(Path(name).name.lower().startswith(".env") for name in names))
                    self.assertFalse(any(name.lower().endswith((".db", ".sqlite", ".sqlite3")) for name in names))
            preserved = outputs[0].read_bytes()
            refused = subprocess.run(
                [powershell, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                 str(ROOT / "scripts" / "build_release.ps1"),
                 "-ProjectRoot", str(ROOT), "-OutputPath", str(outputs[0]),
                 "-Version", "advisor24-staging-repro-test"],
                capture_output=True, text=True, check=False,
            )
            self.assertNotEqual(refused.returncode, 0)
            self.assertEqual(outputs[0].read_bytes(), preserved)


if __name__ == "__main__":
    unittest.main(verbosity=2)

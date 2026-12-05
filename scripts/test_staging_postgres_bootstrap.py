import os
from pathlib import Path
import sys
import unittest

from sqlalchemy import create_engine, text

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.bootstrap_staging_postgres import (
    BASELINE_TABLE_NAME,
    BootstrapError,
    _check_expression,
    apply_baseline,
    load_core_metadata,
    metadata_fingerprint,
    plan_baseline,
    schema_issues,
    validate_staging_url,
)
from scripts.grant_staging_app_access import (
    is_allowed_staging_database,
    validate_runtime_role,
)


class StagingPostgresBootstrapTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ["DATABASE_URL"] = "sqlite://"
        os.environ["ADVISOR24_AUTO_SCHEMA"] = "0"
        cls.metadata = load_core_metadata()
        from core.org_core import OrgBase
        from divar_collector.models import Base as DivarBase
        from intelligence.models import Base as AnalyticsBase

        cls.related_metadata = (
            OrgBase.metadata,
            DivarBase.metadata,
            AnalyticsBase.metadata,
        )

    def setUp(self):
        self.engine = create_engine("sqlite:///:memory:")
        self.addCleanup(self.engine.dispose)

    def test_baseline_creates_and_verifies_complete_metadata(self):
        planned = plan_baseline(self.engine, self.metadata)
        self.assertEqual(planned["status"], "ready")
        self.assertEqual(planned["tables"], 58)
        self.assertEqual(planned["columns"], 582)
        self.assertEqual(planned["indexes"], 201)
        self.assertEqual(planned["constraints"], 173)

        result = apply_baseline(
            self.engine, self.metadata, "staging:synthetic-bootstrap-test"
        )
        self.assertEqual(result["status"], "initialized")
        with self.engine.connect() as connection:
            self.assertEqual(schema_issues(connection, self.metadata), [])
            marker = connection.execute(
                text(
                    f"SELECT approval_reference FROM {BASELINE_TABLE_NAME}"
                )
            ).scalar_one()
        self.assertEqual(marker, "staging:synthetic-bootstrap-test")

    def test_related_metadata_indexes_constraints_and_foreign_keys_verify(self):
        self.metadata.create_all(self.engine)
        for metadata in self.related_metadata:
            metadata.create_all(self.engine)
        with self.engine.connect() as connection:
            for metadata in (self.metadata, *self.related_metadata):
                with self.subTest(metadata=metadata):
                    self.assertEqual(schema_issues(connection, metadata), [])

    def test_repeat_apply_is_noop_and_preserves_original_approval(self):
        first = apply_baseline(
            self.engine, self.metadata, "staging:first-approval"
        )
        second = apply_baseline(
            self.engine, self.metadata, "staging:retry-approval"
        )
        self.assertEqual(first["status"], "initialized")
        self.assertEqual(second["status"], "already_initialized")
        with self.engine.connect() as connection:
            marker = connection.execute(
                text(
                    f"SELECT approval_reference FROM {BASELINE_TABLE_NAME}"
                )
            ).scalar_one()
        self.assertEqual(marker, "staging:first-approval")

    def test_nonempty_database_without_marker_is_never_changed(self):
        with self.engine.begin() as connection:
            connection.execute(text("CREATE TABLE preexisting_data (id INTEGER)"))
        with self.assertRaisesRegex(BootstrapError, "not empty"):
            apply_baseline(
                self.engine, self.metadata, "staging:synthetic-bootstrap-test"
            )
        with self.engine.connect() as connection:
            self.assertEqual(
                inspect_table_names(connection),
                {"preexisting_data"},
            )

    def test_marked_schema_drift_blocks_instead_of_recreating_tables(self):
        apply_baseline(self.engine, self.metadata, "staging:synthetic-bootstrap-test")
        with self.engine.begin() as connection:
            connection.execute(text("DROP TABLE tenants"))
        with self.assertRaisesRegex(BootstrapError, "schema drift"):
            apply_baseline(
                self.engine, self.metadata, "staging:synthetic-bootstrap-test"
            )
        with self.engine.connect() as connection:
            self.assertNotIn("tenants", inspect_table_names(connection))

    def test_fingerprint_is_stable_and_approval_is_mandatory(self):
        self.assertEqual(
            metadata_fingerprint(self.metadata),
            metadata_fingerprint(self.metadata),
        )
        with self.assertRaisesRegex(BootstrapError, "explicit staging"):
            apply_baseline(self.engine, self.metadata, "production:forbidden")

    def test_target_guard_accepts_only_the_fixed_password_free_staging_url(self):
        self.assertEqual(
            validate_staging_url(
                "postgresql+psycopg://advisor24_staging_admin@127.0.0.1:55432/"
                "advisor24_staging"
            ).database,
            "advisor24_staging",
        )
        for value in (
            "postgresql+psycopg://app@db.example/advisor24_staging",
            "postgresql+psycopg://advisor24_staging_admin:secret@127.0.0.1:55432/"
            "advisor24_staging",
            "postgresql+psycopg://advisor24_staging_admin@127.0.0.1:55432/production",
            "sqlite:///unsafe.db",
        ):
            with self.subTest(value=value), self.assertRaises(BootstrapError):
                validate_staging_url(value)


class StagingRuntimeRoleTests(unittest.TestCase):
    def setUp(self):
        self.role = {
            "rolcanlogin": True,
            "rolsuper": False,
            "rolcreatedb": False,
            "rolcreaterole": False,
            "rolreplication": False,
            "rolbypassrls": False,
        }

    def test_runtime_role_with_no_privileged_attributes_or_memberships_is_allowed(self):
        validate_runtime_role(self.role, 0)

    def test_runtime_role_cannot_be_member_of_any_other_role(self):
        with self.assertRaisesRegex(BootstrapError, "must not inherit privileges"):
            validate_runtime_role(self.role, 1)

    def test_runtime_role_cannot_have_administrative_attributes(self):
        for attribute in (
            "rolsuper",
            "rolcreatedb",
            "rolcreaterole",
            "rolreplication",
            "rolbypassrls",
        ):
            role = dict(self.role)
            role[attribute] = True
            with self.subTest(attribute=attribute), self.assertRaisesRegex(
                BootstrapError, "no administrative attributes"
            ):
                validate_runtime_role(role, 0)


class StagingDatabaseNameTests(unittest.TestCase):
    def test_only_primary_or_exact_synthetic_rehearsal_databases_are_allowed(self):
        self.assertTrue(is_allowed_staging_database("advisor24_staging"))
        self.assertTrue(
                is_allowed_staging_database(
                    "advisor24_staging_rehearsal_source_012345abcdef"
                )
        )
        self.assertTrue(
                is_allowed_staging_database(
                    "advisor24_staging_rehearsal_restore_012345abcdef"
                )
        )
        for database in (
                "production",
                "advisor24_staging_rehearsal_source_012345abcde",
                "advisor24_staging_rehearsal_source_012345abcdefg",
                "advisor24_staging_rehearsal_other_012345abcdef",
        ):
                with self.subTest(database=database):
                    self.assertFalse(is_allowed_staging_database(database))


def inspect_table_names(connection):
    from sqlalchemy import inspect

    return set(inspect(connection).get_table_names())


class CheckExpressionTests(unittest.TestCase):
    def test_postgres_between_deparse_matches_the_model_expression(self):
        expected = "attempts >= 0 AND max_attempts BETWEEN 1 AND 10"
        reflected = "attempts >= 0 AND max_attempts >= 1 AND max_attempts <= 10"
        self.assertEqual(_check_expression(expected), _check_expression(reflected))

    def test_postgres_any_array_deparse_matches_an_in_constraint(self):
        expected = "kind IN ('demand','supply')"
        reflected = "kind = ANY (ARRAY['demand'::text, 'supply'::text][])"
        self.assertEqual(_check_expression(expected), _check_expression(reflected))

    def test_postgres_redundant_parentheses_preserve_boolean_precedence(self):
        expected = "confidence IS NULL OR (confidence >= 0 AND confidence <= 1)"
        reflected = "confidence IS NULL OR confidence >= 0 AND confidence <= 1"
        self.assertEqual(_check_expression(expected), _check_expression(reflected))


if __name__ == "__main__":
    unittest.main(verbosity=2)

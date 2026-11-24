"""Read-only deployment audit. Never imports app startup, initializes DBs or polls Bale.

Exit 1 means deployment blockers; exit 2 means invalid invocation. Output contains
only fixed messages/check identifiers, never configuration values or DB exceptions.
Run --self-test for isolated mocked checks without loading any environment file.
"""
from __future__ import annotations

import argparse
import ast
import hashlib
from datetime import datetime, timezone
import ipaddress
import json
import os
from pathlib import Path
import sys
from urllib.parse import urlsplit
from urllib.request import Request, build_opener, HTTPRedirectHandler

ROOT = Path(__file__).resolve().parents[1]
TRUE = {"1", "true", "yes", "on"}


def public_origin(value: str) -> bool:
    try:
        url = urlsplit(value)
        host = (url.hostname or "").lower()
        if (url.scheme != "https" or not host or url.username or url.password
                or url.path not in {"", "/"} or url.query or url.fragment
                or url.port not in {None, 443} or "." not in host
                or host.endswith((".local", ".internal", ".lan", ".localhost"))):
            return False
        try:
            return ipaddress.ip_address(host).is_global
        except ValueError:
            return host != "localhost"
    except ValueError:
        return False


def expected_schema(root: Path) -> dict[str, set[str]]:
    """Read declarative table/column declarations without importing core.db."""
    result = {}
    for filename in ("core/models.py", "core/golden_models.py"):
        source = root / filename
        if not source.is_file() and filename == "core/golden_models.py":
            continue  # Older current releases need not contain the later module.
        tree = ast.parse(source.read_text(encoding="utf-8-sig"))
        for node in tree.body:
            if not isinstance(node, ast.ClassDef):
                continue
            table, columns = None, set()
            for item in node.body:
                if isinstance(item, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "__tablename__" for t in item.targets):
                    table = ast.literal_eval(item.value)
                if (isinstance(item, ast.AnnAssign) and isinstance(item.target, ast.Name)
                        and isinstance(item.annotation, ast.Subscript)
                        and isinstance(item.annotation.value, ast.Name)
                        and item.annotation.value.id == "Mapped"
                        and not (isinstance(item.value, ast.Call) and isinstance(item.value.func, ast.Name)
                                 and item.value.func.id == "relationship")):
                    columns.add(item.target.id)
            if table:
                result[table] = columns
    return result


def schema_diff(env_file: Path, root: Path) -> dict:
    """Read-only source-to-database delta; no application import or DDL."""
    from dotenv import dotenv_values
    from sqlalchemy import create_engine, inspect, text
    environment = dict(dotenv_values(env_file, interpolate=False))
    url = environment.get("DATABASE_URL", "")
    if not url.startswith(("postgresql://", "postgresql+psycopg://")):
        raise ValueError("PostgreSQL configuration is required")
    engine = create_engine(url, pool_pre_ping=False)
    try:
        with engine.connect() as connection:
            transaction = connection.begin()
            try:
                connection.execute(text("SET TRANSACTION READ ONLY"))
                inspector = inspect(connection)
                present = set(inspector.get_table_names())
                missing = {}
                source_schema = expected_schema(root)
                for table, columns in source_schema.items():
                    if table not in present:
                        missing[table] = sorted(columns)
                    else:
                        absent = columns - {item["name"] for item in inspector.get_columns(table)}
                        if absent:
                            missing[table] = sorted(absent)
                return {"missing": missing, "source_tables": len(source_schema)}
            finally:
                transaction.rollback()
    finally:
        engine.dispose()


class Audit:
    def __init__(self):
        self.checks = []

    def check(self, name: str, ok: bool, message: str):
        self.checks.append({"check": name, "status": "PASS" if ok else "BLOCK", "message": message})

    @property
    def blocked(self):
        return any(c["status"] == "BLOCK" for c in self.checks)


def configuration(audit: Audit, env: dict, root: Path, peer: dict | None, peer_root: Path | None, *, staging_exists: bool = True):
    from cryptography.fernet import Fernet
    app, mini = env.get("APP_BASE_URL", ""), env.get("MINIAPP_BASE_URL", "")
    audit.check("https_origins", public_origin(app) and public_origin(mini), "Both origins require public HTTPS; this does not verify DNS/TLS.")
    hosts = {s.strip().lower() for s in env.get("PANEL_TRUSTED_HOSTS", "").split(",") if s.strip()}
    required = {urlsplit(v).hostname for v in (app, mini)}
    audit.check("trusted_hosts", bool(hosts) and required <= hosts and all("*" not in h and ":" not in h and "/" not in h for h in hosts), "Explicit trusted hosts must include panel and Mini App origins without wildcards.")
    secret = env.get("APP_SECRET_KEY", "")
    audit.check("session_secret", len(secret) >= 32 and not any(s in secret.lower() for s in ("change", "example", "development", "replace")), "Use an operator-managed session signing secret of at least 32 characters.")
    try:
        Fernet(env.get("TOKEN_ENCRYPTION_KEY", "").encode())
        key_ok = True
    except Exception:
        key_ok = False
    audit.check("encryption_key", key_ok, "Existing encrypted bot credentials require the original valid Fernet key.")
    audit.check("session_security", public_origin(app) and public_origin(mini) and env.get("ADVISOR24_LOCAL_MINIAPP_MOCKS", "0").lower() not in TRUE, "Secure cookies derive from HTTPS origins; local Mini App mocks must be off.")
    audit.check("proxy_boundary", env.get("WEB_HOST") == "127.0.0.1" and env.get("FORWARDED_ALLOW_IPS") in {"127.0.0.1", "127.0.0.1,::1"}, "Bind web to loopback and trust only the local Nginx proxy.")
    environment = env.get("BOT_ENVIRONMENT", "")
    audit.check("environment", environment in {"staging", "production"}, "Deployment environment must explicitly be staging or production.")
    audit.check("explicit_schema", env.get("ADVISOR24_AUTO_SCHEMA") == "0", "Deployed services must validate schema without automatic schema creation or startup data backfills.")
    audit.check("publishing_policy", env.get("ADVISOR24_PUBLISHING_DRY_RUN", "").lower() in TRUE | {"0", "false", "no", "off"}, "Publishing policy must be explicitly preserved or approved, never defaulted silently.")
    if environment == "staging":
        audit.check("staging_dry_run", env.get("ADVISOR24_PUBLISHING_DRY_RUN", "").lower() in TRUE, "Staging publishing must be dry-run.")
        audit.check("staging_allowlist", bool(env.get("BOT_RUNTIME_ALLOWED_IDS", "").strip()), "Staging must restrict runtimes to approved test bot IDs.")
    audit.check("postgresql", env.get("DATABASE_URL", "").startswith(("postgresql://", "postgresql+psycopg://")), "Shared PostgreSQL is required for the proposed deployed environments.")
    for name, path in storage_paths(env, root).items():
        audit.check("directory_" + name, path.is_dir() and os.access(path, os.R_OK | os.W_OK | os.X_OK), "Required private storage must exist and be accessible to the service account.")
    isolated = bool(peer and peer_root and root.resolve() != peer_root.resolve())
    if peer and peer_root:
        for key in ("DATABASE_URL", "APP_SECRET_KEY", "TOKEN_ENCRYPTION_KEY", "APP_BASE_URL", "MINIAPP_BASE_URL"):
            isolated = isolated and bool(env.get(key)) and bool(peer.get(key)) and env[key] != peer[key]
        left, right = storage_paths(env, root), storage_paths(peer, peer_root)
        isolated = isolated and all(not (a == b or a in b.parents or b in a.parents) for a in left.values() for b in right.values())
    audit.check("peer_isolation", isolated if staging_exists else peer is None and peer_root is None,
                "When staging exists, supply its environment and release root and verify separate DB, keys, origins and storage; absence must be explicit.")


def storage_paths(env: dict, root: Path) -> dict[str, Path]:
    def location(key, default):
        value = Path(env.get(key) or default)
        return (value if value.is_absolute() else root / value).resolve()
    return {"runtime": (root / "runtime_data").resolve(),
            "receipts": location("RECEIPT_STORAGE_ROOT", "runtime_data"),
            "catalogs": location("CATALOG_STORAGE_ROOT", "private_catalogs"),
            "private_media": (root / "apps/web/private_media").resolve()}


def inspect_database(connection, audit: Audit, env: dict, root: Path):
    from sqlalchemy import inspect, text
    from cryptography.fernet import Fernet
    inspector = inspect(connection)
    present = set(inspector.get_table_names())
    expected = expected_schema(root)
    complete = all(table in present and cols <= {c["name"] for c in inspector.get_columns(table)} for table, cols in expected.items())
    audit.check("schema", complete, "All declared application tables/columns must exist. No migration ledger exists; indexes/types/constraints still require rehearsal review.")
    if not complete:
        return
    tenants = connection.execute(text("SELECT id, bot_id, bot_type, environment, execution_mode, token_ciphertext, config_json, owner_id FROM tenants")).mappings().all()
    identities = connection.execute(text("SELECT tenant_id, bale_bot_id FROM bale_bot_identities")).mappings().all()
    mapping = {row["tenant_id"]: row["bale_bot_id"] for row in identities}
    identities_unique = len(mapping) == len(identities) and len(set(mapping.values())) == len(identities)
    seen, valid_tokens, valid_mapping, allowed = set(), True, identities_unique, True
    allowlist = {v.strip() for v in env.get("BOT_RUNTIME_ALLOWED_IDS", "").split(",") if v.strip()}
    for row in tenants:
        try:
            config = json.loads(row["config_json"] or "{}")
            desired = config.get("desired_status") == "running" and row["execution_mode"] == "central"
            if row["token_ciphertext"]:
                token = Fernet(env["TOKEN_ENCRYPTION_KEY"].encode()).decrypt(row["token_ciphertext"].encode()).decode()
                fingerprint = hashlib.sha256(token.encode()).digest()
                if fingerprint in seen:
                    valid_tokens = False
                seen.add(fingerprint)
            else:
                token = ""
            if desired:
                owner_ok = row["bot_type"] == "sales" or bool(row["owner_id"])
                valid_mapping = valid_mapping and bool(token and mapping.get(row["id"]) and config.get("connection_status") == "verified" and owner_ok)
            if env.get("BOT_ENVIRONMENT") == "staging" and row["token_ciphertext"]:
                allowed = allowed and row["environment"] in {"test", "staging"} and row["bot_id"] in allowlist
        except Exception:
            valid_tokens = valid_mapping = False
    audit.check("bot_tokens_unique", valid_tokens, "Encrypted bot credentials must decrypt with this key and be unique; values are never displayed.")
    audit.check("tenant_identity_mapping", bool(tenants) and valid_mapping, "Desired central runtimes require verified unique Bale bot identity, owner and token.")
    audit.check("staging_registry", allowed, "Every credential-bearing staging tenant must be test-only and explicitly allowlisted; never clone live tokens.")
    # Registry contract is coordinated with the platform authorization owner.
    registry = "platform_administrators"
    if registry in present:
        count = connection.execute(text('SELECT COUNT(*) FROM platform_administrators a JOIN platform_admin_enrollments e ON e.token_hash = a.enrollment_hash AND e.bale_user_id = a.bale_user_id WHERE a.status = \'active\' AND a.revoked_at IS NULL AND a.verified_at IS NOT NULL AND a.approved_at IS NOT NULL AND e.proved_at IS NOT NULL AND e.approved_at IS NOT NULL AND e.cancelled_at IS NULL')).scalar()
        audit.check("superadmin_enrolled", bool(count), "An operator-approved active Bale Super Admin enrollment is required.")
    else:
        audit.check("superadmin_enrolled", False, "Platform Bale registry schema/enrollment is absent; panel Owner.role is insufficient.")
    return seen if valid_tokens else None


def peer_fingerprints(env: dict):
    """Read encrypted peer tokens, compare only in-memory digests; never log rows."""
    from cryptography.fernet import Fernet
    from sqlalchemy import create_engine, text
    from sqlalchemy.engine import make_url
    engine = None
    try:
        url = make_url(env.get("DATABASE_URL", ""))
        if url.get_backend_name() != "postgresql":
            return None
        if url.drivername == "postgresql":
            url = url.set(drivername="postgresql+psycopg")
        engine = create_engine(url, connect_args={"connect_timeout": 5}, hide_parameters=True)
        key = Fernet(env["TOKEN_ENCRYPTION_KEY"].encode())
        with engine.connect() as connection:
            with connection.begin():
                connection.execute(text("SET TRANSACTION READ ONLY"))
                connection.execute(text("SET LOCAL statement_timeout = '5000'"))
                rows = connection.execute(text("SELECT token_ciphertext FROM tenants WHERE token_ciphertext IS NOT NULL")).scalars()
                result = {hashlib.sha256(key.decrypt(value.encode())).digest() for value in rows if value}
                connection.rollback()
                return result
    except Exception:
        return None
    finally:
        if engine is not None:
            engine.dispose()


def database(audit: Audit, env: dict, root: Path):
    from sqlalchemy import create_engine, text
    from sqlalchemy.engine import make_url
    engine = None
    try:
        url = make_url(env.get("DATABASE_URL", ""))
        if url.get_backend_name() != "postgresql":
            audit.check("database_read", False, "Read-only deployment DB inspection requires PostgreSQL; no fallback DB is opened.")
            return
        if url.drivername == "postgresql":
            url = url.set(drivername="postgresql+psycopg")
        engine = create_engine(url, connect_args={"connect_timeout": 5}, hide_parameters=True)
        with engine.connect() as connection:
            with connection.begin():
                connection.execute(text("SET TRANSACTION READ ONLY"))
                connection.execute(text("SET LOCAL statement_timeout = '5000'"))
                connection.execute(text("SELECT 1"))
                audit.check("database_read", True, "Database connected in a read-only transaction.")
                fingerprints = inspect_database(connection, audit, env, root)
                connection.rollback()
                return fingerprints
    except Exception:
        audit.check("database_audit", False, "Database/configuration/schema inspection failed; exception suppressed to protect secrets.")
    finally:
        if engine is not None:
            engine.dispose()


def evidence(audit: Audit, path: Path | None, env: dict):
    try:
        data = json.loads(path.read_text(encoding="utf-8")) if path else {}
        age = (datetime.now(timezone.utc) - datetime.fromisoformat(data["verified_at"].replace("Z", "+00:00"))).total_seconds()
        fresh = 0 <= age <= 86400 and data["environment"] == env.get("BOT_ENVIRONMENT")
    except Exception:
        data, fresh = {}, False
    for name in ("single_worker_and_scheduler", "no_peer_pollers", "separate_bot_credentials", "postgres_migration_rehearsed", "bale_csp_verified"):
        audit.check(name, fresh and data.get(name) is True, "Requires a fresh operator-reviewed cutover evidence file; local inspection cannot prove remote ownership or real Bale compatibility.")


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def http_checks(audit: Audit, env: dict, enabled: bool):
    if not enabled:
        audit.check("https_routes_assets", False, "Run --http against the prepared HTTPS environment to verify TLS, health, Mini App and static assets.")
        return
    opener = build_opener(NoRedirect)
    for base, route, kind in ((env.get("APP_BASE_URL", ""), "/health", "health"),
                              (env.get("MINIAPP_BASE_URL", ""), "/miniapp/links", "miniapp"),
                              (env.get("MINIAPP_BASE_URL", ""), "/miniapp/publishing", "miniapp"),
                              (env.get("MINIAPP_BASE_URL", ""), "/static/js/miniapp.js", "javascript"),
                              (env.get("MINIAPP_BASE_URL", ""), "/static/css/miniapp.css", "css")):
        ok = False
        if public_origin(base):
            try:
                with opener.open(Request(base.rstrip("/") + route, headers={"User-Agent": "Advisor24-readonly-preflight"}), timeout=8) as response:
                    body = response.read(1024 * 1024)
                    content_type = response.headers.get("Content-Type", "")
                    ok = response.status == 200 and bool(body)
                    if kind == "health":
                        ok = ok and json.loads(body).get("ok") is True
                    elif kind == "miniapp":
                        csp = response.headers.get("Content-Security-Policy", "")
                        ok = ok and "text/html" in content_type and "https://tapi.bale.ai" in csp and "frame-ancestors" in csp and not response.headers.get("X-Frame-Options")
                    else:
                        ok = ok and kind in content_type
            except Exception:
                pass
        audit.check("https_" + route, ok, "HTTPS GET must succeed without redirects; Mini App embedding policy and static content types are checked.")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", type=Path)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--peer-env-file", type=Path)
    parser.add_argument("--peer-root", type=Path)
    parser.add_argument("--evidence", type=Path)
    parser.add_argument("--http", action="store_true", help="Only unauthenticated GETs; never sends Bale messages")
    parser.add_argument("--staging-absent", action="store_true", help="Operator configuration explicitly declares no staging environment")
    parser.add_argument("--self-test", action="store_true")
    parser.add_argument("--schema-diff", action="store_true", help="Read-only JSON source-to-PostgreSQL delta before migration")
    args = parser.parse_args(argv)
    if args.self_test:
        return self_test()
    if args.env_file is None:
        parser.error("--env-file is required; ambient environment and .env are not loaded implicitly")
    if args.schema_diff:
        try:
            print(json.dumps(schema_diff(args.env_file, args.root), sort_keys=True))
            return 0
        except Exception:
            print("SCHEMA DIFF BLOCKED: read-only source/database comparison failed", file=sys.stderr)
            return 2
    audit = Audit()
    try:
        from dotenv import dotenv_values
        env = dict(dotenv_values(args.env_file, interpolate=False)) if args.env_file.is_file() else {}
        peer = dict(dotenv_values(args.peer_env_file, interpolate=False)) if args.peer_env_file and args.peer_env_file.is_file() else None
        configuration(audit, env, args.root, peer, args.peer_root, staging_exists=not args.staging_absent)
        fingerprints = database(audit, env, args.root)
        other_fingerprints = peer_fingerprints(peer) if peer else None
        audit.check("peer_bot_credentials", (fingerprints is not None and other_fingerprints is not None and fingerprints.isdisjoint(other_fingerprints)) if not args.staging_absent else fingerprints is not None and peer is None, "When staging exists, both PostgreSQL registries must have disjoint bot-token fingerprints.")
        evidence(audit, args.evidence, env)
        http_checks(audit, env, args.http)
    except Exception:
        audit.check("preflight_execution", False, "Preflight could not finish; verify dependencies and configuration privately.")
    print(json.dumps({"ready": not audit.blocked, "checks": audit.checks}, indent=2))
    return int(audit.blocked)


def self_test():
    import tempfile
    import unittest
    from unittest.mock import Mock, patch
    from cryptography.fernet import Fernet

    class Tests(unittest.TestCase):
        def test_origins(self):
            self.assertTrue(public_origin("https://advisor24.ir"))
            for value in ("http://advisor24.ir", "https://127.0.0.1", "https://x.local", "https://user:password@example.org", "https://example.org/path", "https://[::1]", "https://example.org:bad"):
                self.assertFalse(public_origin(value))

        def test_no_environment_or_database_loading(self):
            with patch.dict(os.environ, {"DATABASE_URL": "sentinel-secret"}), patch("sqlalchemy.create_engine") as create:
                audit = Audit()
                database(audit, {}, ROOT)
                create.assert_not_called()
                self.assertTrue(audit.blocked)
                self.assertNotIn("sentinel-secret", json.dumps(audit.checks))

        def test_read_only_and_exception_redaction(self):
            engine = Mock()
            engine.connect.side_effect = RuntimeError("secret-db-password")
            with patch("sqlalchemy.create_engine", return_value=engine):
                audit = Audit()
                database(audit, {"DATABASE_URL": "postgresql+psycopg://user:secret@localhost/db"}, ROOT)
                self.assertTrue(audit.blocked)
                self.assertNotIn("secret", json.dumps(audit.checks).replace("secrets", ""))
                engine.dispose.assert_called_once()

        def test_transaction_readonly(self):
            engine, connection = Mock(), Mock()
            engine.connect.return_value.__enter__ = Mock(return_value=connection)
            engine.connect.return_value.__exit__ = Mock(return_value=False)
            connection.begin.return_value.__enter__ = Mock()
            connection.begin.return_value.__exit__ = Mock(return_value=False)
            with patch("sqlalchemy.create_engine", return_value=engine), patch.object(sys.modules[__name__], "inspect_database") as inspect_db:
                audit = Audit()
                database(audit, {"DATABASE_URL": "postgresql://localhost/test"}, ROOT)
                self.assertEqual(str(connection.execute.call_args_list[0].args[0]), "SET TRANSACTION READ ONLY")
                inspect_db.assert_called_once()
                connection.rollback.assert_called_once()

        def test_missing_evidence_blocks(self):
            audit = Audit()
            evidence(audit, None, {})
            self.assertEqual(len(audit.checks), 5)
            self.assertTrue(all(c["status"] == "BLOCK" for c in audit.checks))

        def test_staging_unsafe_defaults(self):
            with tempfile.TemporaryDirectory() as folder:
                audit = Audit()
                configuration(audit, {"BOT_ENVIRONMENT": "staging", "TOKEN_ENCRYPTION_KEY": Fernet.generate_key().decode()}, Path(folder), None, None)
                blocked = {c["check"] for c in audit.checks if c["status"] == "BLOCK"}
                self.assertTrue({"staging_dry_run", "staging_allowlist", "peer_isolation", "session_secret", "https_origins"} <= blocked)

        def test_schema_is_source_only(self):
            schema = expected_schema(ROOT)
            self.assertIn("token_ciphertext", schema["tenants"])
            self.assertIn("token_hash", schema["panel_sessions"])

        def test_registry_ownerless_sales_and_duplicate_tokens(self):
            key = Fernet.generate_key()
            token = "fixture-token-never-output"
            ciphertext = Fernet(key).encrypt(token.encode()).decode()
            row = {"id": 1, "bot_id": "sales_fixture", "bot_type": "sales", "environment": "staging", "execution_mode": "central", "token_ciphertext": ciphertext, "owner_id": None, "config_json": json.dumps({"desired_status": "running", "connection_status": "verified"})}
            inspector = Mock()
            inspector.get_table_names.return_value = ["tenants", "platform_administrators"]
            inspector.get_columns.return_value = []
            env = {"TOKEN_ENCRYPTION_KEY": key.decode(), "BOT_ENVIRONMENT": "staging", "BOT_RUNTIME_ALLOWED_IDS": "sales_fixture"}
            def run(rows):
                connection = Mock()
                tenant_result, identity_result, registry_result = Mock(), Mock(), Mock()
                tenant_result.mappings.return_value.all.return_value = rows
                identity_result.mappings.return_value.all.return_value = [{"tenant_id": 1, "bale_bot_id": "123"}]
                registry_result.scalar.return_value = 1
                connection.execute.side_effect = [tenant_result, identity_result, registry_result]
                audit = Audit()
                with patch("sqlalchemy.inspect", return_value=inspector), patch.object(sys.modules[__name__], "expected_schema", return_value={"tenants": set()}):
                    fingerprints = inspect_database(connection, audit, env, ROOT)
                return audit, fingerprints
            audit, fingerprints = run([row])
            self.assertFalse(audit.blocked)
            self.assertEqual(fingerprints, {hashlib.sha256(token.encode()).digest()})
            self.assertNotIn(token, json.dumps(audit.checks))
            audit, fingerprints = run([row, {**row, "id": 2}])
            self.assertTrue(audit.blocked)
            self.assertIsNone(fingerprints)

        def test_peer_credentials_readonly_and_redacted(self):
            key = Fernet.generate_key()
            token = b"peer-secret-fixture"
            engine, connection = Mock(), Mock()
            engine.connect.return_value.__enter__ = Mock(return_value=connection)
            engine.connect.return_value.__exit__ = Mock(return_value=False)
            connection.begin.return_value.__enter__ = Mock()
            connection.begin.return_value.__exit__ = Mock(return_value=False)
            result = Mock()
            result.scalars.return_value = [Fernet(key).encrypt(token).decode()]
            connection.execute.return_value = result
            with patch("sqlalchemy.create_engine", return_value=engine):
                fingerprints = peer_fingerprints({"DATABASE_URL": "postgresql://localhost/peer", "TOKEN_ENCRYPTION_KEY": key.decode()})
            self.assertEqual(fingerprints, {hashlib.sha256(token).digest()})
            self.assertEqual(str(connection.execute.call_args_list[0].args[0]), "SET TRANSACTION READ ONLY")
            connection.rollback.assert_called_once()
            engine.dispose.assert_called_once()

    return int(not unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(Tests)).wasSuccessful())


if __name__ == "__main__":
    raise SystemExit(main())

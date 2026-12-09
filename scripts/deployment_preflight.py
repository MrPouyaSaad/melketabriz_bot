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
import re
import sys
import tempfile
from urllib.parse import urlsplit
from urllib.error import HTTPError
from urllib.request import Request, build_opener, HTTPRedirectHandler

ROOT = Path(__file__).resolve().parents[1]
import importlib.util

# A staged or installed preflight must use the controller shipped beside it,
# never the older controller in the currently active application release.
CONTROLLER = Path(__file__).with_name("release.py")
if not CONTROLLER.is_file():
    CONTROLLER = ROOT / "deploy" / "release.py"
spec = importlib.util.spec_from_file_location("advisor24_preflight_controller", CONTROLLER)
if spec is None or spec.loader is None:
    raise RuntimeError("controller policy is unavailable")
controller_policy = importlib.util.module_from_spec(spec)
spec.loader.exec_module(controller_policy)
HUMAN_EVIDENCE_CHECKS = controller_policy.HUMAN_EVIDENCE_CHECKS
required_human_evidence_checks = controller_policy.required_human_evidence_checks

TRUE = {"1", "true", "yes", "on"}
EVIDENCE_SCHEMA = "advisor24-production-evidence-2"
EVIDENCE_MAX_AGE_SECONDS = 86400
VERSION_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,79}$")
DATABASE_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,62}$")
HUMAN_SCOPE_SCHEMA = "advisor24-production-human-scope-1"
DEFAULT_HUMAN_SCOPE = "production-topology-v1"
RELEASE_SCOPE_FULL = "FULL_RELEASE"
RELEASE_SCOPE_FEATURE = "FEATURE_RELEASE"
VALID_SCOPES = {RELEASE_SCOPE_FULL, RELEASE_SCOPE_FEATURE}

AUTOMATED_EVIDENCE_REQUIRED = {
    "release_manifest",
    "environment",
    "explicit_schema",
    "database_read",
    "schema",
    "peer_bot_credentials",
    "https_/health",
    "https_/miniapp/links",
    "https_/miniapp/publishing",
    "https_/static/js/miniapp.js",
    "https_/static/css/miniapp.css",
    "share_surface",
    "https_/static/js/share.js",
    "https_/static/css/share.css",
    "https_/panel/share",
}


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


def schema_diff(env_file: Path, root: Path, database: str | None = None) -> dict:
    """Read-only source-to-database delta; no application import or DDL."""
    from dotenv import dotenv_values
    from sqlalchemy import create_engine, inspect, text
    from sqlalchemy.engine import make_url
    environment = dict(dotenv_values(env_file, interpolate=False))
    url = environment.get("DATABASE_URL", "")
    if not url.startswith(("postgresql://", "postgresql+psycopg://")):
        raise ValueError("PostgreSQL configuration is required")
    if database is not None and not DATABASE_NAME_RE.fullmatch(database):
        raise ValueError("database name is invalid")
    if database:
        url = make_url(url).set(database=database)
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


def release_identity(root: Path) -> tuple[str, str]:
    """Return the reviewed release version and manifest digest without imports."""
    manifest_path = root / "release-manifest.json"
    data = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
    version = data.get("version") if isinstance(data, dict) else None
    if not isinstance(version, str) or not VERSION_RE.fullmatch(version):
        raise ValueError("release manifest version is invalid")
    return version, hashlib.sha256(manifest_path.read_bytes()).hexdigest()


def _parse_evidence_timestamp(value: object) -> datetime:
    if not isinstance(value, str):
        raise ValueError("timestamp is missing")
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("timestamp must include a timezone")
    return parsed.astimezone(timezone.utc)


def _freshness_reason(value: object, now: datetime) -> str:
    try:
        age = (now - _parse_evidence_timestamp(value)).total_seconds()
    except (TypeError, ValueError, OverflowError):
        return "timestamp is missing or invalid"
    if age < 0:
        return "timestamp is in the future"
    if age > EVIDENCE_MAX_AGE_SECONDS:
        return "evidence is older than 24 hours"
    return ""


def _valid_reference(value: object) -> bool:
    return isinstance(value, str) and bool(re.fullmatch(r"[A-Za-z0-9._:/-]{1,160}", value))


def human_scope_fingerprint(env: dict, *, staging_absent: bool, declared_scope: str = DEFAULT_HUMAN_SCOPE) -> str:
    """Return a secret-free fingerprint for the topology covered by attestations."""
    if not isinstance(declared_scope, str) or not re.fullmatch(r"[A-Za-z0-9._:-]{1,120}", declared_scope):
        raise ValueError("human evidence scope is invalid")
    hosts = sorted({item.strip().lower() for item in str(env.get("PANEL_TRUSTED_HOSTS", "")).split(",") if item.strip()})
    material = {
        "schema_version": HUMAN_SCOPE_SCHEMA,
        "declared_scope": declared_scope,
        "environment": str(env.get("BOT_ENVIRONMENT", "")),
        "staging": "absent" if staging_absent else "present",
        "app_origin": str(env.get("APP_BASE_URL", "")),
        "miniapp_origin": str(env.get("MINIAPP_BASE_URL", "")),
        "trusted_hosts": hosts,
    }
    return hashlib.sha256(json.dumps(material, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def _preserve_human_attestations(data: object) -> dict[str, dict[str, str]]:
    """Keep only the non-secret, structured human section during auto-refresh."""
    if not isinstance(data, dict) or data.get("schema_version") != EVIDENCE_SCHEMA:
        return {}
    raw = data.get("human_attestations")
    if not isinstance(raw, dict):
        return {}
    preserved: dict[str, dict[str, str]] = {}
    for name in HUMAN_EVIDENCE_CHECKS:
        item = raw.get(name)
        if not isinstance(item, dict):
            continue
        candidate = {}
        for key in ("status", "attested_at", "release_version", "approval_reference",
                    "scope_fingerprint", "scope_schema"):
            value = item.get(key)
            if isinstance(value, str) and value:
                candidate[key] = value
        if candidate:
            preserved[name] = candidate
    return preserved


def evidence(audit: Audit, path: Path | None, env: dict, *, expected_release: str | None = None,
             observed_release: str | None = None, profile: str = "initial-cutover",
             human_scope: str = DEFAULT_HUMAN_SCOPE, staging_absent: bool = False,
             release_scope: str = RELEASE_SCOPE_FULL, feature_module: str = ""):
    """Validate versioned auto evidence plus short-lived human attestations.

    The old boolean-only file is intentionally rejected.  Auto-refresh can
    update only the automated section; it cannot manufacture or extend a human
    attestation.
    """
    now = datetime.now(timezone.utc)
    try:
        data = json.loads(path.read_text(encoding="utf-8")) if path else {}
        if not isinstance(data, dict):
            raise ValueError("evidence root is not an object")
    except Exception:
        data = {}

    schema_ok = data.get("schema_version") == EVIDENCE_SCHEMA
    environment_ok = data.get("environment") == env.get("BOT_ENVIRONMENT")
    reviewed_release = data.get("reviewed_release")
    required_release = expected_release or reviewed_release
    release_ok = isinstance(reviewed_release, str) and bool(VERSION_RE.fullmatch(reviewed_release))
    if expected_release is not None and profile == "initial-cutover":
        release_ok = release_ok and reviewed_release == expected_release
    scope_fingerprint = human_scope_fingerprint(env, staging_absent=staging_absent, declared_scope=human_scope)
    stored_scope = data.get("attestation_scope") if isinstance(data.get("attestation_scope"), dict) else {}
    scope_ok = (stored_scope.get("schema_version") == HUMAN_SCOPE_SCHEMA
                and stored_scope.get("fingerprint") == scope_fingerprint
                and stored_scope.get("declared_scope") == human_scope)
    generated_reason = _freshness_reason(data.get("verified_at"), now)
    auto = data.get("automated") if isinstance(data.get("automated"), dict) else {}
    auto_reason = _freshness_reason(auto.get("checked_at"), now)
    auto_release_ok = isinstance(auto.get("observed_release"), str) and bool(VERSION_RE.fullmatch(auto.get("observed_release")))
    if observed_release is not None:
        auto_release_ok = auto_release_ok and auto.get("observed_release") == observed_release
    manifest_ok = bool(re.fullmatch(r"[0-9a-f]{64}", str(auto.get("manifest_sha256", ""))))
    raw_checks = auto.get("checks") if isinstance(auto.get("checks"), dict) else {}
    check_statuses = {
        name: isinstance(item, dict) and item.get("status") == "PASS"
        for name, item in raw_checks.items()
    }
    
    # For feature releases, adjust required automated checks
    required_auto_checks = AUTOMATED_EVIDENCE_REQUIRED
    if release_scope == RELEASE_SCOPE_FEATURE and feature_module:
        # Feature releases still need basic automated checks but can skip some
        pass
    
    missing = sorted(required_auto_checks - set(raw_checks))
    auto_ok = (schema_ok and environment_ok and release_ok and not generated_reason and not auto_reason
               and auto.get("result") == "PASS" and auto_release_ok and manifest_ok
               and not missing and all(check_statuses.values()))
    if not schema_ok:
        auto_message = "Evidence schema is missing or unsupported; legacy boolean-only evidence is not accepted."
    elif not environment_ok:
        auto_message = "Evidence environment does not match the deployment environment."
    elif not release_ok:
        auto_message = "Evidence release under review is missing or does not match this release."
    elif generated_reason:
        auto_message = f"Evidence generation timestamp check failed: {generated_reason}."
    elif auto_reason:
        auto_message = f"Automated evidence freshness check failed: {auto_reason}."
    elif not auto_release_ok:
        auto_message = "Automated evidence does not identify the observed release version."
    elif not manifest_ok:
        auto_message = "Automated evidence does not contain a valid release manifest digest."
    elif missing:
        auto_message = "Automated evidence is missing checks: " + ", ".join(missing) + "."
    elif auto.get("result") != "PASS" or not all(check_statuses.values()):
        auto_message = "One or more read-only automated evidence checks are not PASS."
    else:
        auto_message = "Fresh read-only automated evidence is present for the observed release."
    audit.check("automated_evidence", auto_ok, auto_message)

    required_human_checks = required_human_evidence_checks(release_scope, feature_module)
    
    human = data.get("human_attestations") if isinstance(data.get("human_attestations"), dict) else {}
    for name in HUMAN_EVIDENCE_CHECKS:
        item = human.get(name) if isinstance(human, dict) else None
        
        # Skip excluded checks for feature releases
        if release_scope == RELEASE_SCOPE_FEATURE and name not in required_human_checks:
            audit.check(name, True, f"Human attestation not required for {feature_module} feature release.")
            continue
            
        ok = (schema_ok and environment_ok and release_ok and isinstance(item, dict)
              and item.get("status") == "PASS"
              and isinstance(item.get("release_version"), str)
              and bool(VERSION_RE.fullmatch(item.get("release_version", "")))
              and (profile == "routine-release" or item.get("release_version") == required_release)
              and item.get("scope_fingerprint") == scope_fingerprint
              and item.get("scope_schema") == HUMAN_SCOPE_SCHEMA
              and _valid_reference(item.get("approval_reference"))
              and not _freshness_reason(item.get("attested_at"), now))
        if not schema_ok:
            message = "Human attestation requires the versioned evidence schema."
        elif not isinstance(item, dict):
            message = "Human attestation is missing; automated checks cannot replace it."
        elif item.get("status") != "PASS":
            message = "Human attestation is not approved."
        elif not isinstance(item.get("release_version"), str) or not VERSION_RE.fullmatch(item.get("release_version", "")):
            message = "Human attestation does not identify a valid release baseline."
        elif profile != "routine-release" and item.get("release_version") != required_release:
            message = "Human attestation targets a different release version."
        elif not scope_ok or item.get("scope_fingerprint") != scope_fingerprint or item.get("scope_schema") != HUMAN_SCOPE_SCHEMA:
            message = "Human attestation scope is missing or changed; fresh approval is required for this topology."
        elif not _valid_reference(item.get("approval_reference")):
            message = "Human attestation approval reference is missing or invalid."
        else:
            reason = _freshness_reason(item.get("attested_at"), now)
            message = f"Human attestation freshness check failed: {reason}." if reason else "Fresh human attestation is present."
        audit.check(name, ok, message)


def _evidence_payload(existing: object, audit: Audit, environment: str, reviewed_release: str,
                      observed_release: str, manifest_sha256: str, now: datetime,
                      *, human_scope: str = DEFAULT_HUMAN_SCOPE,
                      human_scope_fingerprint_value: str = "",
                      release_scope: str = RELEASE_SCOPE_FULL,
                      feature_module: str = "") -> dict:
    checks = {}
    checked_at = now.isoformat()
    for item in audit.checks:
        name = item.get("check")
        if isinstance(name, str):
            checks[name] = {"status": item.get("status"), "message": item.get("message"), "checked_at": checked_at}
    payload = {
        "schema_version": EVIDENCE_SCHEMA,
        "environment": environment,
        "reviewed_release": reviewed_release,
        "observed_release": observed_release,
        "verified_at": checked_at,
        "attestation_scope": {
            "schema_version": HUMAN_SCOPE_SCHEMA,
            "declared_scope": human_scope,
            "fingerprint": human_scope_fingerprint_value,
        },
        "automated": {
            "checked_at": checked_at,
            "observed_release": observed_release,
            "manifest_sha256": manifest_sha256,
            "result": "PASS" if not audit.blocked else "BLOCK",
            "checks": checks,
        },
        "human_attestations": _preserve_human_attestations(existing),
    }
    if release_scope == RELEASE_SCOPE_FEATURE:
        payload["release_scope"] = release_scope
        payload["feature_module"] = feature_module
    return payload


def write_evidence(path: Path, payload: dict) -> None:
    """Atomically write private evidence without following a target symlink."""
    if path.is_symlink():
        raise ValueError("evidence path must not be a symlink")
    if not path.parent.is_dir():
        raise ValueError("evidence directory is missing")
    try:
        mode = path.stat().st_mode & 0o660
        mode = mode or 0o640
    except FileNotFoundError:
        mode = 0o640
    descriptor, temporary = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        os.fchmod(descriptor, mode & ~0o007)
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            descriptor = -1
            json.dump(payload, stream, ensure_ascii=True, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if descriptor >= 0:
            os.close(descriptor)
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


SHARE_SURFACE_FILES = (
    "apps/web/share_routes.py",
    "apps/web/templates/share.html",
    "apps/web/templates/share_settings.html",
    "apps/web/static/js/share.js",
    "apps/web/static/css/share.css",
)


def share_surface_check(audit: Audit, root: Path) -> bool:
    """Verify the source contract without importing the web application."""
    present = [root / item for item in SHARE_SURFACE_FILES if (root / item).is_file()]
    if not present:
        audit.check("share_surface", True, "Share surface is not part of the observed release; candidate-specific checks are deferred.")
        return False
    missing = [item for item in SHARE_SURFACE_FILES if not (root / item).is_file()]
    markers = {
        "apps/web/share_routes.py": ("/share/{username}", "/panel/share"),
        "apps/web/templates/share.html": ("data-share", "/static/js/share.js"),
        "apps/web/templates/share_settings.html": ("share_description", "share_enabled"),
        "apps/web/static/js/share.js": ("navigator.share",),
        "apps/web/static/css/share.css": (".share",),
    }
    marker_missing = []
    for filename, required in markers.items():
        path = root / filename
        if not path.is_file():
            continue
        try:
            content = path.read_text(encoding="utf-8")
        except OSError:
            marker_missing.append(filename + ":unreadable")
            continue
        for marker in required:
            if marker not in content:
                marker_missing.append(filename + ":" + marker)
    ok = not missing and not marker_missing
    detail = "Share routes, assets and settings-input source contract is present."
    if missing:
        detail += " Missing files: " + ", ".join(missing) + "."
    if marker_missing:
        detail += " Missing markers: " + ", ".join(marker_missing) + "."
    audit.check("share_surface", ok, detail)
    return True


def http_checks(audit: Audit, env: dict, enabled: bool, *, share_expected: bool = False):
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
    share_routes = ((env.get("APP_BASE_URL", ""), "/static/js/share.js", "javascript", True),
                    (env.get("APP_BASE_URL", ""), "/static/css/share.css", "css", True),
                    (env.get("APP_BASE_URL", ""), "/panel/share", "route", False))
    for base, route, kind, requires_body in share_routes:
        if not share_expected:
            audit.check("https_" + route, True, "Share surface is absent from the observed release; candidate-specific HTTP verification is deferred.")
            continue
        ok = False
        if public_origin(base):
            try:
                with opener.open(Request(base.rstrip("/") + route, headers={"User-Agent": "Advisor24-readonly-preflight"}), timeout=8) as response:
                    body = response.read(1024 * 1024)
                    content_type = response.headers.get("Content-Type", "")
                    ok = response.status == 200 and (not requires_body or bool(body))
                    if kind != "route":
                        ok = ok and kind in content_type
            except HTTPError as response:
                # The authenticated panel may redirect to login or reject an
                # anonymous request; either still proves that the route exists.
                ok = kind == "route" and response.code in {301, 302, 303, 307, 308, 401, 403}
            except Exception:
                pass
        audit.check("https_" + route, ok, "Share route/assets must be reachable without a 404; assets require their expected content type.")


def collect_audit(args, *, include_evidence: bool) -> tuple[Audit, dict, str | None, str]:
    audit = Audit()
    env: dict = {}
    observed_release: str | None = None
    manifest_sha256 = ""
    try:
        try:
            observed_release, manifest_sha256 = release_identity(args.root)
            audit.check("release_manifest", True, "Release manifest identifies the observed release version.")
        except Exception:
            audit.check("release_manifest", False, "Release manifest is missing or invalid; evidence cannot identify a release version.")
        from dotenv import dotenv_values
        env = dict(dotenv_values(args.env_file, interpolate=False)) if args.env_file.is_file() else {}
        peer = dict(dotenv_values(args.peer_env_file, interpolate=False)) if args.peer_env_file and args.peer_env_file.is_file() else None
        configuration(audit, env, args.root, peer, args.peer_root, staging_exists=not args.staging_absent)
        fingerprints = database(audit, env, args.root)
        other_fingerprints = peer_fingerprints(peer) if peer else None
        audit.check("peer_bot_credentials", (fingerprints is not None and other_fingerprints is not None and fingerprints.isdisjoint(other_fingerprints)) if not args.staging_absent else fingerprints is not None and peer is None, "When staging exists, both PostgreSQL registries must have disjoint bot-token fingerprints.")
        share_expected = share_surface_check(audit, args.root)
        if include_evidence:
            evidence(audit, args.evidence, env, expected_release=args.reviewed_release,
                     observed_release=observed_release, profile=args.profile,
                     human_scope=args.human_scope, staging_absent=args.staging_absent,
                     release_scope=args.release_scope, feature_module=args.feature_module)
        http_checks(audit, env, args.http, share_expected=share_expected)
    except Exception:
        audit.check("preflight_execution", False, "Preflight could not finish; verify dependencies and configuration privately.")
    return audit, env, observed_release, manifest_sha256


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", type=Path)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--peer-env-file", type=Path)
    parser.add_argument("--peer-root", type=Path)
    parser.add_argument("--evidence", type=Path)
    parser.add_argument("--reviewed-release", help="Release version covered by the evidence file")
    parser.add_argument("--profile", choices=("initial-cutover", "routine-release"), default="initial-cutover")
    parser.add_argument("--human-scope", default=DEFAULT_HUMAN_SCOPE)
    parser.add_argument("--http", action="store_true", help="Only unauthenticated GETs; never sends Bale messages")
    parser.add_argument("--staging-absent", action="store_true", help="Operator configuration explicitly declares no staging environment")
    parser.add_argument("--self-test", action="store_true")
    parser.add_argument("--schema-diff", action="store_true", help="Read-only JSON source-to-PostgreSQL delta before migration")
    parser.add_argument("--database", help="Override the database name for --schema-diff while retaining configured credentials")
    parser.add_argument("--refresh-automated-evidence", action="store_true", help="Run read-only checks and atomically refresh only the automated evidence section")
    parser.add_argument("--machine-only", action="store_true", help="Run the read-only machine checks without reading or writing Evidence")
    parser.add_argument("--scope-fingerprint", action="store_true", help="Print the secret-free human-attestation scope fingerprint")
    parser.add_argument("--release-scope", choices=(RELEASE_SCOPE_FULL, RELEASE_SCOPE_FEATURE), default=RELEASE_SCOPE_FULL, help="Release scope: FULL_RELEASE or FEATURE_RELEASE")
    parser.add_argument("--feature-module", help="Feature module name for FEATURE_RELEASE scope (e.g., ai_chat)")
    parser.add_argument("--controller-policy-check", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.controller_policy_check:
        if tuple(required_human_evidence_checks(RELEASE_SCOPE_FULL)) != tuple(HUMAN_EVIDENCE_CHECKS):
            return 2
        modules = controller_policy.FEATURE_RELEASE_MODULES
        if not modules or any(not set(required_human_evidence_checks(RELEASE_SCOPE_FEATURE, name)) <= set(HUMAN_EVIDENCE_CHECKS)
                              for name in modules):
            return 2
        return 0
    if args.self_test:
        return self_test(args.root)
    if args.env_file is None:
        parser.error("--env-file is required; ambient environment and .env are not loaded implicitly")
    if args.release_scope == RELEASE_SCOPE_FEATURE and not args.feature_module:
        parser.error("--feature-module is required for FEATURE_RELEASE scope")
    if args.scope_fingerprint:
        try:
            from dotenv import dotenv_values
            env = dict(dotenv_values(args.env_file, interpolate=False)) if args.env_file.is_file() else {}
            fingerprint = human_scope_fingerprint(env, staging_absent=args.staging_absent, declared_scope=args.human_scope)
            print(json.dumps({"schema_version": HUMAN_SCOPE_SCHEMA, "declared_scope": args.human_scope,
                              "fingerprint": fingerprint}, sort_keys=True))
            return 0
        except Exception:
            print("SCOPE FINGERPRINT BLOCKED: environment/scope could not be evaluated", file=sys.stderr)
            return 2
    if args.refresh_automated_evidence:
        if args.evidence is None or not args.reviewed_release or not VERSION_RE.fullmatch(args.reviewed_release):
            parser.error("--refresh-automated-evidence requires --evidence and a valid --reviewed-release")
    if args.schema_diff:
        try:
            print(json.dumps(schema_diff(args.env_file, args.root, args.database), sort_keys=True))
            return 0
        except Exception:
            print("SCHEMA DIFF BLOCKED: read-only source/database comparison failed", file=sys.stderr)
            return 2
    audit, env, observed_release, manifest_sha256 = collect_audit(
        args, include_evidence=not args.refresh_automated_evidence and not args.machine_only)
    result = {"ready": not audit.blocked, "checks": audit.checks}
    result["profile"] = args.profile
    result["release_scope"] = args.release_scope
    if args.release_scope == RELEASE_SCOPE_FEATURE:
        result["feature_module"] = args.feature_module
    try:
        result["human_scope_fingerprint"] = human_scope_fingerprint(
            env, staging_absent=args.staging_absent, declared_scope=args.human_scope)
    except Exception:
        result["human_scope_fingerprint"] = None
    if args.machine_only:
        result["evidence_checked"] = False
    if args.refresh_automated_evidence:
        existing = {}
        try:
            if args.evidence.is_file():
                existing = json.loads(args.evidence.read_text(encoding="utf-8"))
        except Exception:
            existing = {}
        try:
            if observed_release is None:
                raise ValueError("observed release version is unavailable")
            payload = _evidence_payload(
                existing, audit, str(env.get("BOT_ENVIRONMENT", "")), args.reviewed_release,
                observed_release, manifest_sha256, datetime.now(timezone.utc),
                human_scope=args.human_scope,
                human_scope_fingerprint_value=human_scope_fingerprint(
                    env, staging_absent=args.staging_absent, declared_scope=args.human_scope),
                release_scope=args.release_scope,
                feature_module=args.feature_module,
            )
            write_evidence(args.evidence, payload)
            result["evidence_updated"] = True
        except Exception:
            audit.check("evidence_write", False, "Automated evidence could not be written atomically; deployment is blocked.")
            result["ready"] = False
            result["checks"] = audit.checks
    print(json.dumps(result, indent=2))
    return int(audit.blocked)


def self_test(root: Path = ROOT):
    ROOT = root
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
            self.assertEqual(len(audit.checks), 6)
            self.assertTrue(all(c["status"] == "BLOCK" for c in audit.checks))

        def test_legacy_boolean_evidence_is_rejected(self):
            with tempfile.TemporaryDirectory() as folder:
                path = Path(folder) / "evidence.json"
                path.write_text(json.dumps({
                    "environment": "production",
                    "verified_at": datetime.now(timezone.utc).isoformat(),
                    **{name: True for name in HUMAN_EVIDENCE_CHECKS},
                }), encoding="utf-8")
                audit = Audit()
                evidence(audit, path, {"BOT_ENVIRONMENT": "production"},
                         expected_release="advisor24-test", observed_release="advisor24-current")
                self.assertEqual(audit.checks[0]["check"], "automated_evidence")
                self.assertIn("legacy boolean-only", audit.checks[0]["message"])
                self.assertTrue(audit.blocked)

        def test_versioned_evidence_requires_human_and_auto_sections(self):
            now = datetime.now(timezone.utc).isoformat()
            reviewed, observed = "advisor24-reviewed", "advisor24-observed"
            env = {"BOT_ENVIRONMENT": "production"}
            scope = human_scope_fingerprint(env, staging_absent=False)
            checks = {name: {"status": "PASS", "message": "ok", "checked_at": now}
                      for name in AUTOMATED_EVIDENCE_REQUIRED}
            payload = {
                "schema_version": EVIDENCE_SCHEMA,
                "environment": "production",
                "reviewed_release": reviewed,
                "observed_release": observed,
                "verified_at": now,
                "attestation_scope": {"schema_version": HUMAN_SCOPE_SCHEMA,
                                      "declared_scope": DEFAULT_HUMAN_SCOPE,
                                      "fingerprint": scope},
                "automated": {"checked_at": now, "observed_release": observed,
                              "manifest_sha256": "a" * 64, "result": "PASS", "checks": checks},
                "human_attestations": {
                    name: {"status": "PASS", "attested_at": now, "release_version": reviewed,
                           "approval_reference": "ticket-123", "scope_schema": HUMAN_SCOPE_SCHEMA,
                           "scope_fingerprint": scope}
                    for name in HUMAN_EVIDENCE_CHECKS
                },
            }
            with tempfile.TemporaryDirectory() as folder:
                path = Path(folder) / "evidence.json"
                path.write_text(json.dumps(payload), encoding="utf-8")
                audit = Audit()
                evidence(audit, path, env,
                         expected_release=reviewed, observed_release=observed)
                self.assertFalse(audit.blocked)
                payload["human_attestations"]["bale_csp_verified"]["attested_at"] = "2020-01-01T00:00:00+00:00"
                path.write_text(json.dumps(payload), encoding="utf-8")
                expired = Audit()
                evidence(expired, path, env,
                         expected_release=reviewed, observed_release=observed)
                failed = {item["check"] for item in expired.checks if item["status"] == "BLOCK"}
                self.assertEqual(failed, {"bale_csp_verified"})

        def test_routine_release_reuses_same_scope_without_requiring_candidate_version(self):
            now = datetime.now(timezone.utc).isoformat()
            env = {"BOT_ENVIRONMENT": "production", "APP_BASE_URL": "https://advisor24.ir",
                   "MINIAPP_BASE_URL": "https://advisor24.ir", "PANEL_TRUSTED_HOSTS": "advisor24.ir"}
            scope = human_scope_fingerprint(env, staging_absent=True)
            checks = {name: {"status": "PASS", "message": "ok", "checked_at": now}
                      for name in AUTOMATED_EVIDENCE_REQUIRED}
            payload = {
                "schema_version": EVIDENCE_SCHEMA, "environment": "production",
                "reviewed_release": "advisor24-old", "observed_release": "advisor24-old",
                "verified_at": now,
                "attestation_scope": {"schema_version": HUMAN_SCOPE_SCHEMA,
                                      "declared_scope": DEFAULT_HUMAN_SCOPE, "fingerprint": scope},
                "automated": {"checked_at": now, "observed_release": "advisor24-old",
                              "manifest_sha256": "b" * 64, "result": "PASS", "checks": checks},
                "human_attestations": {
                    name: {"status": "PASS", "attested_at": now, "release_version": "advisor24-old",
                           "approval_reference": "change-123", "scope_schema": HUMAN_SCOPE_SCHEMA,
                           "scope_fingerprint": scope}
                    for name in HUMAN_EVIDENCE_CHECKS
                },
            }
            with tempfile.TemporaryDirectory() as folder:
                path = Path(folder) / "evidence.json"
                path.write_text(json.dumps(payload), encoding="utf-8")
                audit = Audit()
                evidence(audit, path, env, expected_release="advisor24-new",
                         observed_release="advisor24-old", profile="routine-release", staging_absent=True)
                self.assertFalse(audit.blocked)
                changed = dict(env, PANEL_TRUSTED_HOSTS="changed.advisor24.ir")
                changed_audit = Audit()
                evidence(changed_audit, path, changed, expected_release="advisor24-new",
                         observed_release="advisor24-old", profile="routine-release", staging_absent=True)
                self.assertIn("single_worker_and_scheduler",
                              {item["check"] for item in changed_audit.checks if item["status"] == "BLOCK"})

        def test_auto_refresh_does_not_copy_legacy_attestations(self):
            now = datetime.now(timezone.utc)
            audit = Audit()
            audit.check("release_manifest", True, "ok")
            payload = _evidence_payload({"single_worker_and_scheduler": True}, audit, "production",
                                        "advisor24-reviewed", "advisor24-observed", "a" * 64, now)
            self.assertEqual(payload["human_attestations"], {})
            payload = _evidence_payload({"schema_version": EVIDENCE_SCHEMA,
                                         "human_attestations": {"no_peer_pollers": {"status": "PASS"}}},
                                        audit, "production", "advisor24-reviewed", "advisor24-observed",
                                        "a" * 64, now)
            self.assertEqual(payload["human_attestations"]["no_peer_pollers"]["status"], "PASS")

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

        def test_share_surface_source_contract_is_read_only(self):
            audit = Audit()
            self.assertTrue(share_surface_check(audit, ROOT))
            self.assertEqual(audit.checks[-1]["check"], "share_surface")
            self.assertEqual(audit.checks[-1]["status"], "PASS")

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

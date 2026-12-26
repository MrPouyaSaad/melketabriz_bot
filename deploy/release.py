#!/usr/bin/env python3
"""Safe, versioned Advisor24 release entry point.

This tool intentionally does not import the application.  It validates a
release, preserves the existing operational storage, prepares an independent
virtualenv, performs an operator-approved migration policy, switches the
release atomically, and verifies the actual services and HTTPS routes.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from urllib.error import URLError, HTTPError
from urllib.request import Request, build_opener, HTTPRedirectHandler
import zipfile


PROTOCOL_VERSION = "advisor24-release-protocol-1"
VERSION_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,79}$")
JOB_ID_RE = VERSION_RE
ARCHIVE_RE = re.compile(r"^advisor24-[A-Za-z0-9._-]+\.zip$")
MAX_ARCHIVE_BYTES = 512 * 1024 * 1024
MAX_FILE_BYTES = 128 * 1024 * 1024
MAX_UNCOMPRESSED_BYTES = 1024 * 1024 * 1024
TRUE = {"1", "true", "yes", "on"}
HUMAN_SCOPE_SCHEMA = "advisor24-production-human-scope-1"
DEFAULT_HUMAN_SCOPE = "production-topology-v1"

RELEASE_SCOPE_FULL = "FULL_RELEASE"
RELEASE_SCOPE_FEATURE = "FEATURE_RELEASE"
VALID_SCOPES = {RELEASE_SCOPE_FULL, RELEASE_SCOPE_FEATURE}
# Units whose stop removes user-facing service.  A feature release stops these
# last, after the backup and the unit installation, so the stop->start window
# only covers the atomic switch and the web boot.
CRITICAL_STOP_UNITS = ("WEB_UNIT", "REPORTER_UNIT")

HUMAN_EVIDENCE_CHECKS = (
    "single_worker_and_scheduler",
    "no_peer_pollers",
    "separate_bot_credentials",
    "postgres_migration_rehearsed",
    "bale_csp_verified",
)
HUMAN_EVIDENCE_IMPACT_CHECKS = {
    "runtime_topology": {"single_worker_and_scheduler", "no_peer_pollers"},
    "bot_credentials": {"separate_bot_credentials"},
    "database_schema": {"postgres_migration_rehearsed"},
    "bale_csp": {"bale_csp_verified"},
}

FEATURE_RELEASE_MODULES = {
    "ai_chat": {
        "required_files": [
            "ai_chat/web/ai_chat_app.py",
            "ai_chat/web/ai_chat_routes.py",
            "ai_chat/web/pwa.py",
            "apps/web/main.py",
            "bot/share_api.py",
            "core/web_observability.py",
            "ai_chat/panels/pwa.js",
            "assets/images/web/media/ahmadi/story-frame.png",
            "assets/images/web/media/ahmadi/story-frame-fati.png",
            "ai_chat/web/static/icon-180.png",
            "ai_chat/web/static/icon-192.png",
            "ai_chat/web/static/icon-512.png",
            "ai_chat/core/story_photo/worker.py",
            "ai_chat/core/story_photo/m750.npz",
            "ai_chat/core/story_photo/m810.npz",
            "ai_chat/core/story_photo/model.npz",
            "ai_chat/web/templates/ai_chat.html",
            "ai_chat/web/static/css/ai-chat.css",
            "ai_chat/web/static/js/ai-chat.js",
            "assets/images/web/media/ahmadi/ahmadi.webp",
            "ai_chat/panels/sw.js",
            "ai_chat/core/ai_chat_provider.py",
            "ai_chat/core/ai_chat_store.py",
            "ai_chat/core/ai_chat_story_access.py",
            "ai_chat/core/ai_chat_story_links.py",
            "ai_chat/core/ai_chat_flow.py",
            "core/ai_provider.py",
            "requirements-ai-chat.txt",
            "deploy/advisor24-web@.service",
            "deploy/release.py",
            "requirements-ai-chat.txt",
            "scripts/deployment_preflight.py",
        ],
        "required_packages": ["httpx", "fastapi", "pydantic", "python-dotenv"],
        "affected_services": ["WEB_UNIT"],
        "unit_templates": {"advisor24-web@.service": "WEB_UNIT"},
        "requirements_file": "requirements-ai-chat.txt",
        "app_registration": "from ai_chat.web.ai_chat_routes import router as ai_chat_router\napp.include_router(ai_chat_router)",
        "sqlite_backup_env": "AI_CHAT_DB_PATH",
        "human_evidence_impacts": (),
        "excluded_checks": {
            "single_worker_and_scheduler",
            "no_peer_pollers",
            "separate_bot_credentials",
            "postgres_migration_rehearsed",
            "bale_csp_verified",
        },
    },
    "ai_chat_crm": {
        "required_files": [
            "ai_chat/__init__.py",
            "ai_chat/core/__init__.py",
            "ai_chat/core/ai_chat_advisors.py",
            "ai_chat/core/ai_chat_dashboard.py",
            "ai_chat/core/ai_chat_integrations.py",
            "ai_chat/core/ai_chat_manager.py",
            "ai_chat/core/ai_chat_prompt.py",
            "ai_chat/core/ai_chat_prompt_candidate.py",
            "ai_chat/core/ai_chat_provider.py",
            "ai_chat/core/ai_chat_reporting.py",
            "ai_chat/core/ai_chat_schema.py",
            "ai_chat/core/ai_chat_story_links.py",
            "ai_chat/core/ai_chat_migrations/001_crm.sql",
            "ai_chat/core/ai_chat_migrations/002_service_ownership.sql",
            "ai_chat/core/ai_chat_migrations/003_report_outbox.sql",
            "ai_chat/core/ai_chat_migrations/004_central_visit.sql",
            "ai_chat/core/ai_chat_migrations/005_central_visit_outbox.sql",
            "ai_chat/core/ai_chat_migrations/006_visit_worker_errors.sql",
            "ai_chat/core/ai_chat_migrations/007_dot_staging_visits.sql",
            "ai_chat/core/ai_chat_migrations/008_reporter_access.sql",
            "ai_chat/core/ai_chat_migrations/009_reporter_delivery_status.sql",
            "ai_chat/core/ai_chat_migrations/010_visit_report_routes.sql",
            "ai_chat/core/ai_chat_migrations/011_central_chat_contact.sql",
            "ai_chat/core/ai_chat_migrations/012_central_chat_state.sql",
            "ai_chat/core/ai_chat_migrations/013_central_visit_selection_groups.sql",
            "ai_chat/core/ai_chat_migrations/014_chat_history_title.sql",
            "ai_chat/core/ai_chat_migrations/015_chat_messages.sql",
            "ai_chat/core/ai_chat_migrations/016_chat_message_recovery.sql",
            "ai_chat/core/ai_chat_migrations/017_chat_messages_identity_fix.sql",
            "ai_chat/core/ai_chat_migrations/018_central_sale_requests.sql",
            "ai_chat/web/__init__.py",
            "ai_chat/web/ai_chat_app.py",
            "ai_chat/web/ai_chat_management.py",
            "ai_chat/web/templates/ai_chat_dashboard.html",
            "ai_chat/web/templates/ai_chat_management.html",
            "ai_chat/web/static/fonts/OFL.txt",
            "ai_chat/web/static/fonts/Vazirmatn.woff2",
            "ai_chat/web/static/js/html2canvas.min.js",
            "ai_chat/web/ai_chat_crm_auth_app.py",
            "ai_chat/web/ai_chat_tour_routes.py",
            "ai_chat/core/tour_jobs.py",
            "ai_chat/core/tour_stitch.py",
            "ai_chat/web/ai_chat_routes.py",
            "ai_chat/web/pwa.py",
            "ai_chat/panels/pwa.js",
            "assets/images/web/media/ahmadi/story-frame.png",
            "assets/images/web/media/ahmadi/story-frame-fati.png",
            "ai_chat/web/static/icon-180.png",
            "ai_chat/web/static/icon-192.png",
            "ai_chat/web/static/icon-512.png",
            "ai_chat/core/story_photo/worker.py",
            "ai_chat/core/story_photo/m750.npz",
            "ai_chat/core/story_photo/m810.npz",
            "ai_chat/core/story_photo/model.npz",
            "ai_chat/web/templates/campaign_public.html",
            "ai_chat/web/static/css/campaign-public.css",
            "ai_chat/web/static/js/campaign-public.js",
            "ai_chat/panels/campaigns/campaigns.css",
            "ai_chat/panels/campaigns/campaigns.js",
            "ai_chat/panels/advisor/activate.html",
            "assets/images/panels/advisor/icons/apple-touch-icon.png",
            "assets/images/panels/advisor/icons/favicon-32.png",
            "assets/images/panels/advisor/icons/icon-192.png",
            "assets/images/panels/advisor/icons/icon-512.png",
            "assets/images/panels/advisor/icons/icon-maskable-512.png",
            "assets/images/panels/advisor/logo.png",
            "ai_chat/panels/advisor/manifest.webmanifest",
            "ai_chat/panels/advisor/panel.css",
            "ai_chat/panels/advisor/panel.html",
            "ai_chat/panels/advisor/panel.js",
            "ai_chat/panels/fonts/YekanBakhFaNum-Bold.woff2",
            "ai_chat/panels/fonts/YekanBakhFaNum-ExtraBold.woff2",
            "ai_chat/panels/fonts/YekanBakhFaNum-Regular.woff2",
            "ai_chat/panels/fonts/YekanBakhFaNum-SemiBold.woff2",
            "ai_chat/panels/login.css",
            "ai_chat/panels/panel-feedback.css",
            "ai_chat/panels/panel-feedback.js",
            "ai_chat/panels/panel-base.css",
            "ai_chat/panels/panel-theme.css",
            "ai_chat/panels/lucide-icons.js",
            "ai_chat/panels/manager/SuperDesign-AI-Chat-CRM-reference.html",
            "ai_chat/panels/manager/advisors.html",
            "assets/images/panels/manager/icons/apple-touch-icon.png",
            "assets/images/panels/manager/icons/favicon-32.png",
            "assets/images/panels/manager/icons/icon-192.png",
            "assets/images/panels/manager/icons/icon-512.png",
            "assets/images/panels/manager/icons/icon-maskable-512.png",
            "assets/images/panels/manager/logo.png",
            "ai_chat/panels/manager/manifest.webmanifest",
            "ai_chat/panels/manager/panel.css",
            "ai_chat/panels/manager/panel.html",
            "ai_chat/panels/manager/panel.js",
            "ai_chat/panels/campaigns/campaigns.css",
            "ai_chat/panels/campaigns/campaigns.js",
            "assets/images/panels/superadmin/icons/apple-touch-icon.png",
            "assets/images/panels/superadmin/icons/favicon-32.png",
            "assets/images/panels/superadmin/icons/icon-192.png",
            "assets/images/panels/superadmin/icons/icon-512.png",
            "assets/images/panels/superadmin/icons/icon-maskable-512.png",
            "assets/images/panels/superadmin/logo.png",
            "ai_chat/panels/superadmin/manifest.webmanifest",
            "ai_chat/panels/superadmin/panel.css",
            "ai_chat/panels/superadmin/panel.html",
            "ai_chat/panels/superadmin/panel.js",
            "ai_chat/panels/campaigns/campaigns.css",
            "ai_chat/panels/campaigns/campaigns.js",
            "ai_chat/panels/sw.js",
            "apps/web/main.py",
            "apps/web/static/css/bot-pages.css",
            "apps/web/static/js/bot-pages.js",
            "apps/web/templates/admin_reporter.html",
            "apps/web/static/js/reporter-admin.js",
            "apps/web/static/js/reporter-recipients.js",
            "apps/web/static/css/reporter-recipients.css",
            "apps/web/static/fonts/YekanBakhFaNum-Bold.woff2",
            "apps/web/static/fonts/YekanBakhFaNum-Regular.woff2",
            "apps/web/static/fonts/YekanBakhFaNum-SemiBold.woff2",
            "core/reporter.py",
            "core/reporter_control.py",
            "reporter_worker.py",
            "deploy/migrations/20261216_0001_reporter_control.sql",
            "deploy/migrations/20261216_0002_ai_chat_crm_campaigns.sql",
            "deploy/migrations/20261216_0004_ai_chat_story_access.sql",
            "deploy/migrations/20261219_0001_ai_chat_crm_tours.sql",
            "deploy/migrations/20261223_0001_ai_chat_crm_campaign_menu.sql",
            "deploy/advisor24-web@.service",
            "deploy/advisor24-reporter@.service",
            "ai_chat/core/ai_chat_crm_auth.py",
            "ai_chat/core/ai_chat_crm_accounts.py",
            "ai_chat/core/ai_chat_crm_authorization.py",
            "ai_chat/core/ai_chat_crm_keycloak_admin.py",
            "ai_chat/core/ai_chat_crm_superadmin.py",
            "ai_chat/core/ai_chat_crm_advisors.py",
            "ai_chat/core/ai_chat_crm_advisor_work.py",
            "ai_chat/core/ai_chat_crm_tours.py",
            "ai_chat/core/ai_chat_crm_advisor_view.py",
            "ai_chat/core/ai_chat_crm_manager_view.py",
            "ai_chat/core/ai_chat_crm_superadmin_users.py",
            "ai_chat/core/ai_chat_crm_data.py",
            "ai_chat/core/ai_chat_crm_campaigns.py",
            "core/search_link_cache.py",
            "core/search_link_refresh.py",
            "ai_chat/core/ai_chat_crm_reporter.py",
            "ai_chat/core/ai_chat_story_access.py",
            "ai_chat/core/ai_chat_crm_bale.py",
            "ai_chat/core/ai_chat_crm_bale_link.py",
            "ai_chat/core/ai_chat_crm.py",
            "ai_chat/core/ai_chat_store.py",
            "ai_chat/core/ai_chat_flow.py",
            "core/central_customer.py",
            "ai_chat/core/ai_chat_visit_worker.py",
            "core/central_visit_worker.py",
            "core/org_reporting.py",
            "ai_chat/web/templates/ai_chat.html",
            "ai_chat/web/static/css/ai-chat.css",
            "ai_chat/web/static/js/ai-chat.js",
            "assets/images/web/media/atlas/01-apartment.webp",
            "assets/images/web/media/atlas/02-villa-courtyard.webp",
            "assets/images/web/media/atlas/03-shop.webp",
            "assets/images/web/media/atlas/04-golden-listings.webp",
            "assets/images/web/media/atlas/05-tabriz-header.webp",
            "assets/images/web/media/atlas/06-budget-card-motif.webp",
            "ai_chat/core/ai_chat_reporter_access.py",
            "core/security.py",
            "core/db.py",
            "core/models.py",
            "core/app_logging.py",
            "ai_chat_reporter_worker.py",
            "bot/reporter_handler.py",
            "deploy/run_ai_chat_crm_panel.py",
            "deploy/advisor24-ai-chat-crm@.service",
            "deploy/advisor24-ai-chat-reporter@.service",
            "deploy/advisor24-ai-chat-visit@.service",
            "deploy/release.py",
            "requirements-ai-chat.txt",
            "scripts/deployment_preflight.py",
            "deploy/keycloak/advisor24-ai-chat-crm-realm.json",
        ],
        "required_packages": ["fastapi", "uvicorn[standard]", "sqlalchemy", "cryptography", "requests", "argon2-cffi", "baleRobot"],
        "requirements_file": "requirements-ai-chat.txt",
        "affected_services": ["CRM_MANAGER_UNIT", "CRM_ADVISOR_UNIT", "CRM_SUPERADMIN_UNIT", "AI_CHAT_REPORTER_UNIT", "AI_CHAT_VISIT_UNIT", "WEB_UNIT", "REPORTER_UNIT"],
        "unit_templates": {
            "advisor24-ai-chat-crm@.service": "CRM_MANAGER_UNIT",
            "advisor24-ai-chat-reporter@.service": "AI_CHAT_REPORTER_UNIT",
            "advisor24-ai-chat-visit@.service": "AI_CHAT_VISIT_UNIT",
        },
        "sqlite_backup_env": "AI_CHAT_DB_PATH",
        "human_evidence_impacts": ("runtime_topology",),
    },
    "search_pagination": {
        "required_files": [
            "bot/api_client.py",
            "bot/areas.py",
            "bot/flows/search.py",
            "bot/share_links.py",
            "core/property_selection.py",
            "core/search_link_cache.py",
            "core/search_link_refresh.py",
            "deploy/advisor24-worker@.service",
            "deploy/advisor24-link-refresh.service",
            "deploy/advisor24-link-refresh.timer",
            "deploy/release.py",
            "scripts/deployment_preflight.py",
        ],
        "required_packages": [],
        "affected_services": ["WORKER_UNIT"],
        "unit_templates": {
            "advisor24-worker@.service": "WORKER_UNIT",
            "advisor24-link-refresh.service": "REFRESH_SERVICE",
            "advisor24-link-refresh.timer": "REFRESH_TIMER",
        },
        "human_evidence_impacts": ("runtime_topology",),
        "pause_link_refresh": True,
    },
}


class NoRedirect(HTTPRedirectHandler):
    """Make an HTTPS health check fail instead of hiding an HTTP redirect."""

    def redirect_request(self, request, response, code, msg, headers, newurl):
        return None


class ReleaseError(RuntimeError):
    pass


def required_human_evidence_checks(scope: str, feature_module: str = "") -> tuple[str, ...]:
    if scope == RELEASE_SCOPE_FULL:
        return HUMAN_EVIDENCE_CHECKS
    if scope != RELEASE_SCOPE_FEATURE:
        raise ReleaseError("release scope is invalid")

    module = FEATURE_RELEASE_MODULES.get(feature_module)
    if module is None:
        raise ReleaseError("unknown feature module")

    impacts = module.get("human_evidence_impacts")
    if impacts is None:
        raise ReleaseError("feature human evidence impacts are undeclared")
    if (not isinstance(impacts, (list, tuple, set, frozenset))
            or any(not isinstance(impact, str) or impact not in HUMAN_EVIDENCE_IMPACT_CHECKS
                   for impact in impacts)):
        raise ReleaseError("feature human evidence impacts are invalid")

    required = set().union(*(HUMAN_EVIDENCE_IMPACT_CHECKS[impact] for impact in impacts))
    return tuple(check for check in HUMAN_EVIDENCE_CHECKS if check in required)


def safe_text(value: object, limit: int = 300) -> str:
    text = str(value or "")
    text = re.sub(r"https?://[^\s]+", "[URL]", text, flags=re.I)
    text = re.sub(r"(?i)(password|secret|token|authorization|cookie|init_data|initData)[^\s=]*\s*=\s*[^\s]+", r"\1=[REDACTED]", text)
    return text[:limit]


def parse_kv_file(path: Path) -> dict[str, str]:
    result: dict[str, str] = {}
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        result[key.strip()] = value.strip().strip('"').strip("'")
    return result


def human_scope_fingerprint(config: dict[str, str]) -> str:
    """Calculate the non-secret attestation scope without importing the active app."""
    scope = config.get("HUMAN_EVIDENCE_SCOPE", DEFAULT_HUMAN_SCOPE)
    if not re.fullmatch(r"[A-Za-z0-9._:-]{1,120}", scope):
        raise ReleaseError("human evidence scope is invalid")
    env = parse_kv_file(Path(config["ENV_FILE"]))
    staging = config.get("STAGING_EXISTS", "").lower()
    if staging not in TRUE and staging not in {"0", "false", "no", "off"}:
        raise ReleaseError("STAGING_EXISTS must explicitly be 0 or 1")
    hosts = sorted({item.strip().lower() for item in env.get("PANEL_TRUSTED_HOSTS", "").split(",") if item.strip()})
    material = {
        "schema_version": HUMAN_SCOPE_SCHEMA,
        "declared_scope": scope,
        "environment": env.get("BOT_ENVIRONMENT", ""),
        "staging": "absent" if staging in {"0", "false", "no", "off"} else "present",
        "app_origin": env.get("APP_BASE_URL", ""),
        "miniapp_origin": env.get("MINIAPP_BASE_URL", ""),
        "trusted_hosts": hosts,
    }
    return hashlib.sha256(json.dumps(material, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def load_config(path: Path) -> dict[str, str]:
    if not path.is_file():
        raise ReleaseError(f"release configuration not found: {path}")
    defaults = {
        "APP_ROOT": "/opt/advisor24/production",
        "SERVICE_USER": "advisor24",
        "SERVICE_GROUP": "advisor24",
        "ENV_FILE": "/etc/advisor24/production.env",
        "RELEASES_DIR": "/opt/advisor24/production/releases",
        "CURRENT_LINK": "/opt/advisor24/production/current",
        "SHARED_DIR": "/opt/advisor24/production/shared",
        "RUNTIME_DATA_ROOT": "/opt/advisor24/runtime_data",
        "RECEIPT_STORAGE_ROOT": "/opt/advisor24/runtime_data",
        "BACKUP_DIR": "/var/backups/advisor24",
        "PGSERVICE": "advisor24-production",
        "HEALTH_URL": "https://advisor24.ir/health",
        "MINIAPP_URL": "https://advisor24.ir/miniapp/links",
        "STATIC_JS_URL": "https://advisor24.ir/static/js/miniapp.js",
        "STATIC_CSS_URL": "https://advisor24.ir/static/css/miniapp.css",
        "WEB_UNIT": "advisor24-web@production.service",
        "WORKER_UNIT": "advisor24-worker@production.service",
        "REPORTER_UNIT": "advisor24-reporter@production.service",
        "AI_CHAT_REPORTER_UNIT": "advisor24-ai-chat-reporter@production.service",
        "AI_CHAT_VISIT_UNIT": "advisor24-ai-chat-visit@production.service",
        "CRM_MANAGER_UNIT": "advisor24-ai-chat-crm@manager.service",
        "CRM_ADVISOR_UNIT": "advisor24-ai-chat-crm@advisor.service",
        "CRM_SUPERADMIN_UNIT": "advisor24-ai-chat-crm@superadmin.service",
        "REFRESH_TIMER": "advisor24-link-refresh.timer",
        "REPORTER_REQUIRED": "1",
        "ENABLE_LINK_REFRESH": "1",
        "PREFLIGHT_EVIDENCE": "/etc/advisor24/production-evidence.json",
        "PREFLIGHT_PROFILE": "routine-release",
        "HUMAN_EVIDENCE_SCOPE": "production-topology-v1",
        "STAGING_EXISTS": "1",
        "PEER_ENV_FILE": "/etc/advisor24/staging.env",
        "PEER_ROOT": "/opt/advisor24/staging/current",
        "REFRESH_SERVICE": "advisor24-link-refresh.service",
        "SYSTEMD_UNIT_DIR": "/etc/systemd/system",
        "LOG_FILE": "/var/log/advisor24/release.log",
        "LEGACY_UNITS": "advisor24-web.service,advisor24-worker.service,advisor24-reporter.service,advisor24-analytics.service",
        "RELEASE_SCOPE": RELEASE_SCOPE_FULL,
        "FEATURE_MODULE": "",
    }
    defaults.update(parse_kv_file(path))
    return defaults


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def verify_checksum(archive: Path, checksum_file: Path) -> str:
    if not ARCHIVE_RE.fullmatch(archive.name):
        raise ReleaseError("archive filename does not match the release naming policy")
    if not archive.is_file() or archive.stat().st_size > MAX_ARCHIVE_BYTES:
        raise ReleaseError("archive is missing or exceeds the safety size limit")
    expected = checksum_file.read_text(encoding="utf-8").strip().split()[0].lower()
    if not re.fullmatch(r"[0-9a-f]{64}", expected):
        raise ReleaseError("checksum file is not a SHA-256 record")
    actual = sha256(archive)
    if actual != expected:
        raise ReleaseError("archive checksum mismatch; nothing was extracted")
    return actual


def _zip_name(info: zipfile.ZipInfo) -> str:
    name = info.filename.replace("\\", "/")
    parsed = PurePosixPath(name)
    if not name or parsed.is_absolute() or ":" in name or any(part in {"", ".", ".."} for part in parsed.parts):
        raise ReleaseError("archive contains an unsafe path")
    mode = (info.external_attr >> 16) & 0xFFFF
    if stat.S_ISLNK(mode):
        raise ReleaseError("archive symlinks are not accepted")
    return "/".join(parsed.parts)


def safe_extract(archive: Path, destination: Path) -> None:
    total = 0
    seen: set[str] = set()
    with zipfile.ZipFile(archive) as bundle:
        for info in bundle.infolist():
            name = _zip_name(info)
            if name in seen:
                raise ReleaseError("archive contains duplicate paths")
            seen.add(name)
            if info.file_size > MAX_FILE_BYTES:
                raise ReleaseError("archive contains an oversized file")
            total += info.file_size
            if total > MAX_UNCOMPRESSED_BYTES:
                raise ReleaseError("archive exceeds the uncompressed size limit")
            target = destination / Path(*PurePosixPath(name).parts)
            resolved_parent = target.parent.resolve()
            if destination.resolve() not in (resolved_parent, *resolved_parent.parents):
                raise ReleaseError("archive path escapes extraction directory")
            if info.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with bundle.open(info) as source, target.open("wb") as output:
                shutil.copyfileobj(source, output, length=1024 * 1024)


def _validate_manifest_data(manifest: object, expected_sha256: str) -> dict:
    if not isinstance(manifest, dict):
        raise ReleaseError("release manifest is invalid")
    version = str(manifest.get("version") or "")
    if manifest.get("protocol") != PROTOCOL_VERSION or not VERSION_RE.fullmatch(version):
        raise ReleaseError("release manifest protocol or version is invalid")
    if manifest.get("archive_sha256") not in {None, expected_sha256}:
        raise ReleaseError("release manifest checksum does not match the uploaded archive")
    return manifest


def validate_manifest(root: Path, expected_sha256: str, scope: str = RELEASE_SCOPE_FULL, feature_module: str = "") -> dict:
    if scope == RELEASE_SCOPE_FULL:
        required = ("requirements.txt", "web_server.py", "worker.py", "reporter_worker.py", "core", "apps", "bot", "deploy/release.py")
        for item in required:
            if not (root / item).exists():
                raise ReleaseError(f"release item missing: {item}")
    elif scope == RELEASE_SCOPE_FEATURE:
        if not feature_module or feature_module not in FEATURE_RELEASE_MODULES:
            raise ReleaseError(f"invalid or missing feature module for scoped release: {feature_module}")
        module_info = FEATURE_RELEASE_MODULES[feature_module]
        for item in module_info["required_files"]:
            if not (root / item).exists():
                raise ReleaseError(f"feature release item missing: {item}")
        if not (root / "deploy/release.py").exists():
            raise ReleaseError("release item missing: deploy/release.py")
    else:
        raise ReleaseError(f"invalid release scope: {scope}")

    manifest_path = root / "release-manifest.json"
    if not manifest_path.is_file():
        raise ReleaseError("release-manifest.json is missing")
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        raise ReleaseError("release manifest is invalid") from None
    manifest["scope"] = scope
    if scope == RELEASE_SCOPE_FEATURE:
        manifest["feature_module"] = feature_module
    return _validate_manifest_data(manifest, expected_sha256)


def validate_archive(archive: Path, checksum_file: Path, scope: str = RELEASE_SCOPE_FULL, feature_module: str = "") -> dict:
    """Validate uploaded bytes and manifest without extracting or changing state."""
    digest = verify_checksum(archive, checksum_file)
    if scope == RELEASE_SCOPE_FULL:
        required_files = {"release-manifest.json", "requirements.txt", "web_server.py", "worker.py",
                          "reporter_worker.py", "deploy/release.py"}
        required_prefixes = ("core/", "apps/", "bot/")
    elif scope == RELEASE_SCOPE_FEATURE:
        if not feature_module or feature_module not in FEATURE_RELEASE_MODULES:
            raise ReleaseError(f"invalid or missing feature module for scoped release: {feature_module}")
        module_info = FEATURE_RELEASE_MODULES[feature_module]
        required_files = {"release-manifest.json", "deploy/release.py"}
        required_files.update(module_info["required_files"])
        required_prefixes = tuple(sorted({f.split("/")[0] + "/" for f in module_info["required_files"] if "/" in f}))
    else:
        raise ReleaseError(f"invalid release scope: {scope}")
    try:
        with zipfile.ZipFile(archive) as bundle:
            total = 0
            names: set[str] = set()
            for info in bundle.infolist():
                name = _zip_name(info)
                if name in names:
                    raise ReleaseError("archive contains duplicate paths")
                names.add(name)
                if info.file_size > MAX_FILE_BYTES:
                    raise ReleaseError("archive contains an oversized file")
                total += info.file_size
                if total > MAX_UNCOMPRESSED_BYTES:
                    raise ReleaseError("archive exceeds the uncompressed size limit")
            if not required_files.issubset(names) or any(not any(name.startswith(prefix) for name in names)
                                                         for prefix in required_prefixes):
                raise ReleaseError("release package is incomplete")
            if scope == RELEASE_SCOPE_FEATURE and names != required_files:
                raise ReleaseError("feature archive contains paths outside the approved allowlist")
            raw_manifest = bundle.read("release-manifest.json").decode("utf-8-sig")
            manifest = json.loads(raw_manifest)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, zipfile.BadZipFile):
        raise ReleaseError("release archive or manifest is invalid") from None
    manifest["scope"] = scope
    if scope == RELEASE_SCOPE_FEATURE:
        manifest["feature_module"] = feature_module
    return _validate_manifest_data(manifest, digest)


def _write_log(config: dict[str, str], message: str) -> None:
    try:
        path = Path(config["LOG_FILE"])
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as stream:
            record = {
                "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                "event": "advisor24_release",
                "message": safe_text(message),
            }
            stream.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n")
    except OSError:
        pass


def run_command(config: dict[str, str], label: str, args: list[str], *, env: dict[str, str] | None = None) -> None:
    _write_log(config, f"command={label}")
    try:
        result = subprocess.run(args, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, check=False)
    except OSError as exc:
        raise ReleaseError(f"{label} could not start: {type(exc).__name__}") from None
    if result.returncode != 0:
        detail = _preflight_blocker_summary(result.stdout) if label == "read-only-preflight" else ""
        if detail:
            _write_log(config, f"command={label} {detail}")
        _write_log(config, f"command={label} exit={result.returncode} output={result.stdout[-1000:]}")
        suffix = f"; {detail}" if detail else ""
        raise ReleaseError(f"{label} failed with exit code {result.returncode}{suffix}")


def _preflight_blocker_summary(output: str) -> str:
    """Return a bounded, secret-free summary of blocked preflight checks."""
    try:
        payload = json.loads(output)
    except (TypeError, json.JSONDecodeError):
        return ""
    checks = payload.get("checks") if isinstance(payload, dict) else None
    if not isinstance(checks, list):
        return ""
    blocked: list[tuple[str, str]] = []
    for item in checks:
        if not isinstance(item, dict) or item.get("status") != "BLOCK":
            continue
        name = item.get("check")
        if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9_.\\/-]{1,100}", name):
            continue
        message = safe_text(item.get("message", ""))
        blocked.append((name, message))
    if not blocked:
        return ""
    names = ", ".join(name for name, _ in blocked[:32])
    if len(blocked) > 32:
        names += f", +{len(blocked) - 32} more"
    reasons = " | ".join(f"{name}: {message}" for name, message in blocked[:8] if message)
    return f"blocked checks: {names}" + (f"; reasons: {reasons}" if reasons else "")


def command_output(config: dict[str, str], label: str, args: list[str], *, env: dict[str, str] | None = None) -> str:
    _write_log(config, f"command={label}")
    try:
        result = subprocess.run(args, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, check=False)
    except OSError as exc:
        raise ReleaseError(f"{label} could not start: {type(exc).__name__}") from None
    if result.returncode != 0:
        _write_log(config, f"command={label} exit={result.returncode} output={result.stdout[-1000:]}")
        raise ReleaseError(f"{label} failed with exit code {result.returncode}")
    return result.stdout


def require_root() -> None:
    if hasattr(os, "geteuid") and os.geteuid() != 0:
        raise ReleaseError("this server operation must run as root")


def path_value(config: dict[str, str], key: str) -> Path:
    return Path(config[key]).resolve()


def link_path(config: dict[str, str]) -> Path:
    """Absolute name of current, never the release it presently points at."""
    return Path(os.path.abspath(config["CURRENT_LINK"]))


def stable_paths(config: dict[str, str]) -> dict[str, Path]:
    shared = path_value(config, "SHARED_DIR")
    return {
        "runtime_data": path_value(config, "RUNTIME_DATA_ROOT"),
        # Existing receipts may already live under runtime_data. Never replace
        # that directory with a new empty shared directory during cutover.
        "receipts": path_value(config, "RECEIPT_STORAGE_ROOT") if config.get("RECEIPT_STORAGE_ROOT") else path_value(config, "RUNTIME_DATA_ROOT"),
        "private_catalogs": shared / "private_catalogs",
        "private_media": shared / "private_media",
        "private_backups": shared / "private_backups",
        "stories": shared / "stories",
        "downloaded_images": shared / "downloaded_images",
        "cache": shared / "cache",
        "locks": shared / "locks",
        "logs": shared / "logs",
    }


def init_storage(config: dict[str, str]) -> None:
    require_root()
    for path in stable_paths(config).values():
        path.mkdir(parents=True, exist_ok=True, mode=0o750)
        try:
            shutil.chown(path, user=config["SERVICE_USER"], group=config["SERVICE_GROUP"])
        except LookupError as exc:
            raise ReleaseError(f"service account is unavailable: {safe_text(exc)}") from None
    print("STORAGE INITIALIZED")


def validate_storage(config: dict[str, str]) -> None:
    environment = parse_kv_file(Path(config["ENV_FILE"]))
    for env_key, stable_name in (("RECEIPT_STORAGE_ROOT", "receipts"),
                                 ("CATALOG_STORAGE_ROOT", "private_catalogs"),
                                 ("REPORTER_BACKUP_DIR", "private_backups")):
        configured = environment.get(env_key, "").strip()
        if configured and Path(configured).resolve() != stable_paths(config)[stable_name]:
            raise ReleaseError(f"storage policy differs from the existing production environment: {env_key}")
    missing = [str(path) for path in stable_paths(config).values() if not path.is_dir()]
    if missing:
        raise ReleaseError("stable storage is incomplete; run the one-time init-storage command")
    for name, path in stable_paths(config).items():
        result = subprocess.run(
            ["runuser", "-u", config["SERVICE_USER"], "--", "test", "-w", str(path)],
            check=False,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        if result.returncode != 0:
            raise ReleaseError(f"service account cannot write stable storage: {name}")


def validate_feature_environment(config, feature_module: str = "ai_chat"):
    if feature_module != "ai_chat":
        return
    env = parse_kv_file(Path(config["ENV_FILE"]))
    if not env.get("FREE_AI_API_KEY", "").strip():
        raise ReleaseError("AI Chat requires server-side FREE_AI_API_KEY in the protected environment")
    configured = env.get("AI_CHAT_DB_PATH", "").strip()
    if configured:
        db_path = Path(configured).resolve()
        root = stable_paths(config)["runtime_data"].resolve()
        if root not in db_path.parents:
            raise ReleaseError("AI Chat database must be within persistent runtime_data")


@contextmanager
def deployment_lock(config: dict[str, str]):
    """Serialize deploy and rollback without adding a second service lock."""
    lock_path = stable_paths(config)["locks"] / "release.lock"
    if not lock_path.parent.is_dir():
        raise ReleaseError("release lock storage is missing; run the one-time init-storage command")
    try:
        import fcntl
    except ImportError:
        raise ReleaseError("global release locking requires Linux fcntl") from None
    try:
        handle = lock_path.open("a+", encoding="utf-8")
    except OSError:
        raise ReleaseError("release lock cannot be opened") from None
    try:
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ReleaseError("another release operation is already running") from None
        try:
            yield
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    finally:
        handle.close()


def _required_service_units(config: dict[str, str]) -> list[str]:
    scope = config.get("RELEASE_SCOPE", RELEASE_SCOPE_FULL)
    if scope == RELEASE_SCOPE_FEATURE:
        feature_module = config.get("FEATURE_MODULE", "")
        if feature_module in FEATURE_RELEASE_MODULES:
            return [config[key] for key in FEATURE_RELEASE_MODULES[feature_module]["affected_services"]]
    units = [config["WEB_UNIT"], config["WORKER_UNIT"]]
    if config.get("REPORTER_REQUIRED", "1").lower() in TRUE:
        units.append(config["REPORTER_UNIT"])
    if config.get("AI_CHAT_REPORTER_REQUIRED", "1").lower() in TRUE:
        units.extend([config["AI_CHAT_REPORTER_UNIT"], config["AI_CHAT_VISIT_UNIT"]])
    return units


def _service_units(config: dict[str, str]) -> list[str]:
    scope = config.get("RELEASE_SCOPE", RELEASE_SCOPE_FULL)
    if scope == RELEASE_SCOPE_FEATURE:
        feature_module = config.get("FEATURE_MODULE", "")
        if feature_module in FEATURE_RELEASE_MODULES:
            return [config[key] for key in FEATURE_RELEASE_MODULES[feature_module]["affected_services"]]
    return [config[key] for key in ("WEB_UNIT", "WORKER_UNIT", "REPORTER_UNIT",
                                    "AI_CHAT_REPORTER_UNIT", "AI_CHAT_VISIT_UNIT")]


def assert_legacy_units_stopped(config: dict[str, str]) -> None:
    for unit in (item.strip() for item in config.get("LEGACY_UNITS", "").split(",")):
        if not unit:
            continue
        result = subprocess.run(["systemctl", "is-active", "--quiet", unit], check=False)
        if result.returncode == 0:
            raise ReleaseError(f"legacy unit is active and would overlap: {unit}")


def assert_dropins_clear(config: dict[str, str]) -> None:
    units = _service_units(config) if config.get("RELEASE_SCOPE") == RELEASE_SCOPE_FEATURE else (
        config["REFRESH_SERVICE"], config["WEB_UNIT"], config["WORKER_UNIT"],
        config["REPORTER_UNIT"], config["AI_CHAT_REPORTER_UNIT"], config["AI_CHAT_VISIT_UNIT"])
    for unit in units:
        paths = _systemd_properties(config, unit).get("DropInPaths", "").split()
        approved = config.get("REVIEWED_WEB_DROPIN_SHA256", "")
        expected = Path(config.get("SYSTEMD_UNIT_DIR", "/etc/systemd/system")) / (config["WEB_UNIT"] + ".d") / "99-ai-chat-scripted.conf"
        if (paths == [str(expected)] and config.get("RELEASE_SCOPE") == RELEASE_SCOPE_FEATURE
                and config.get("FEATURE_MODULE") in {"ai_chat", "ai_chat_crm"} and unit == config["WEB_UNIT"]
                and re.fullmatch(r"[0-9a-f]{64}", approved) and expected.is_file()
                and not expected.is_symlink() and sha256(expected) == approved
                and expected.read_text().strip() == "[Service]\nEnvironment=AI_CHAT_SCRIPTED_FLOW_ENABLED=1"
                and getattr(expected.stat(), "st_uid", 0) == 0 and not expected.stat().st_mode & 0o022):
            continue  # Explicit owner review of these exact existing bytes only.
        if paths:
            raise ReleaseError(f"systemd unit has unreviewed drop-ins: {unit}")


def assert_units_backable(config: dict[str, str]) -> None:
    for name, unit in unit_templates(config).items():
        override = Path(config.get("SYSTEMD_UNIT_DIR", "/etc/systemd/system")) / name
        fragment = _systemd_properties(config, unit).get("FragmentPath", "")
        if not (override.is_file() or (fragment and Path(fragment).is_file())):
            if config.get("RELEASE_SCOPE") == RELEASE_SCOPE_FEATURE:
                continue  # New scoped unit: installed by this release and removed on rollback.
            raise ReleaseError(f"prior systemd unit cannot be backed up: {unit}")


def _non_critical_units(config: dict[str, str]) -> list[str]:
    """Affected units that can stop while the web service keeps serving."""
    critical = {config[key] for key in CRITICAL_STOP_UNITS if config.get(key)}
    return [unit for unit in _service_units(config) if unit not in critical]


def _critical_units(config: dict[str, str]) -> list[str]:
    """Affected units whose stop removes user-facing service (web first)."""
    affected = _service_units(config)
    return [config[key] for key in CRITICAL_STOP_UNITS if config.get(key) and config[key] in affected]


def stop_units(config: dict[str, str], units: list[str] | None = None) -> None:
    """Stop the affected units, or only the explicit ``units`` subset.

    A feature release calls this twice: first with the non-critical subset
    (workers/panels, no user impact) before installing units, then with the
    critical subset (web + reporter) right before the atomic switch.  The
    link-refresh timer handling belongs to the unfiltered (full) call only.
    """
    if units is None:
        units = _service_units(config)
        if config.get("RELEASE_SCOPE", RELEASE_SCOPE_FULL) == RELEASE_SCOPE_FULL:
            units = [config["REFRESH_TIMER"], config["REFRESH_SERVICE"], *units]
        elif FEATURE_RELEASE_MODULES.get(config.get("FEATURE_MODULE", ""), {}).get("pause_link_refresh"):
            units = [config["REFRESH_TIMER"], *units]
            run_command(config, "stop-link-refresh-timer", ["systemctl", "stop", config["REFRESH_TIMER"]])
            refresh_state = _systemd_properties(config, config["REFRESH_SERVICE"])
            if refresh_state.get("ActiveState") in {"active", "activating", "reloading"} or int(refresh_state.get("MainPID", "0")) != 0:
                raise ReleaseError("saved-link cache refresh is active; wait for it to finish before deploying")
    else:
        units = list(units)
    for unit in units:
        if unit == config.get("REFRESH_TIMER") and config.get("RELEASE_SCOPE") == RELEASE_SCOPE_FEATURE:
            continue
        if (config.get("RELEASE_SCOPE") == RELEASE_SCOPE_FEATURE
                and _systemd_properties(config, unit).get("LoadState") == "not-found"):
            continue  # New scoped unit installed later in this release.
        run_command(config, f"stop-{unit}", ["systemctl", "stop", unit])
    for unit in units:
        if (config.get("RELEASE_SCOPE") == RELEASE_SCOPE_FEATURE
                and _systemd_properties(config, unit).get("LoadState") == "not-found"):
            continue
        result = subprocess.run(["systemctl", "is-active", "--quiet", unit], check=False)
        if result.returncode == 0:
            raise ReleaseError(f"service did not stop cleanly: {unit}")
        properties = _systemd_properties(config, unit)
        if int(properties.get("MainPID", "0")) != 0 or properties.get("ActiveState") not in {"inactive", "failed"}:
            raise ReleaseError(f"service or its main process remains active: {unit}")
        group = properties.get("ControlGroup", "")
        if group:
            if not group.startswith("/system.slice/") or ".." in group:
                raise ReleaseError(f"unexpected service control group: {unit}")
            members = Path("/sys/fs/cgroup") / group.lstrip("/") / "cgroup.procs"
            if members.is_file() and members.read_text(encoding="ascii").strip():
                raise ReleaseError(f"service child processes remain active: {unit}")


def install_units(config: dict[str, str], release: Path) -> None:
    if config.get("RELEASE_SCOPE") == RELEASE_SCOPE_FEATURE and config.get("FEATURE_MODULE") == "ai_chat_crm":
        unit_root = Path(config.get("SYSTEMD_UNIT_DIR", "/etc/systemd/system"))
        for name in unit_templates(config):
            source = release / "deploy" / name
            if not source.is_file():
                raise ReleaseError(f"required systemd template missing: {name}")
            run_command(config, f"install-{name}", ["install", "-m", "0644", str(source), str(unit_root / name)])
        run_command(config, "systemd-daemon-reload", ["systemctl", "daemon-reload"])
        return
    if config.get("RELEASE_SCOPE") == RELEASE_SCOPE_FEATURE:
        # AI Chat reuses the installed web unit. Never replace its reviewed settings.
        for name, unit in unit_templates(config).items():
            if not (release / "deploy" / name).is_file():
                raise ReleaseError(f"required systemd template missing: {name}")
            fragment = _systemd_properties(config, unit).get("FragmentPath", "")
            if not fragment or not Path(fragment).is_file():
                raise ReleaseError(f"existing feature service unit unavailable: {unit}")
        return
    unit_root = Path(config.get("SYSTEMD_UNIT_DIR", "/etc/systemd/system"))
    units = {
        name: str(unit_root / name) for name in unit_templates(config)
    }
    for source_name, destination in units.items():
        source = release / "deploy" / source_name
        if not source.is_file():
            raise ReleaseError(f"required systemd template missing: {source_name}")
        run_command(config, f"install-{source_name}", ["install", "-m", "0644", str(source), destination])
    run_command(config, "systemd-daemon-reload", ["systemctl", "daemon-reload"])
    assert_dropins_clear(config)


def link_storage(release: Path, config: dict[str, str]) -> None:
    mappings = {
        "runtime_data": stable_paths(config)["runtime_data"],
        "private_receipts": stable_paths(config)["receipts"],
        "private_catalogs": stable_paths(config)["private_catalogs"],
        "downloaded_images": stable_paths(config)["downloaded_images"],
        "stories": stable_paths(config)["stories"],
        "private_backups": stable_paths(config)["private_backups"],
    }
    private_media = release / "apps" / "web" / "private_media"
    private_media.parent.mkdir(parents=True, exist_ok=True)
    mappings[str(Path("apps/web/private_media"))] = stable_paths(config)["private_media"]
    for relative, target in mappings.items():
        link = release / relative
        if link.exists() or link.is_symlink():
            raise ReleaseError(f"release path unexpectedly exists: {relative}")
        link.parent.mkdir(parents=True, exist_ok=True)
        link.symlink_to(target, target_is_directory=True)


def chown_tree(path: Path, config: dict[str, str]) -> None:
    # Import POSIX-only modules at point of use so local Windows CheckOnly and
    # fixture tests can import the release tool.
    import grp
    import pwd

    try:
        uid = pwd.getpwnam(config["SERVICE_USER"]).pw_uid
        gid = grp.getgrnam(config["SERVICE_GROUP"]).gr_gid
    except (KeyError, LookupError) as exc:
        raise ReleaseError(f"service account is unavailable: {safe_text(exc)}") from None
    for item in [path, *path.rglob("*")]:
        try:
            os.chown(item, uid, gid, follow_symlinks=False)
        except (OSError, LookupError) as exc:
            raise ReleaseError(f"release ownership setup failed: {type(exc).__name__}") from None


def seal_release(path: Path) -> None:
    """The app user reads code but can write only stable storage symlinks."""
    for base, dirs, files in os.walk(path, followlinks=False):
        Path(base).chmod(0o755)
        for name in dirs:
            item = Path(base) / name
            if not item.is_symlink():
                item.chmod(0o755)
                os.chown(item, 0, 0)
        for name in files:
            item = Path(base) / name
            if not item.is_symlink():
                item.chmod(0o644)
                os.chown(item, 0, 0)
    os.chown(path, 0, 0)


def prepare_release(config: dict[str, str], archive: Path, expected_sha256: str,
                    scope: str = RELEASE_SCOPE_FULL, feature_module: str = "") -> tuple[Path, dict, Path]:
    releases = path_value(config, "RELEASES_DIR")
    releases.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="advisor24-release-", dir=str(releases)) as temporary:
        extracted = Path(temporary) / "source"
        extracted.mkdir(mode=0o750)
        safe_extract(archive, extracted)
        manifest = validate_manifest(extracted, expected_sha256, scope, feature_module)
        version = manifest["version"]
        destination = releases / version
        if destination.exists() or destination.is_symlink():
            raise ReleaseError("release version already exists; use a new package version")
        if scope == RELEASE_SCOPE_FEATURE:
            baseline = Path(get_previous(config))
            manifest["baseline_release"] = baseline.name
            overlay = Path(temporary) / "merged"
            # Copy immutable code only; storage is linked separately below.
            excluded = {".venv", ".env", "__pycache__", ".git", "runtime_data", "private_receipts",
                        "private_catalogs", "private_backups", "private_media", "stories", "downloaded_images"}
            def ignore(folder, names):
                return [name for name in names if name in excluded or (Path(folder) / name).is_symlink()]
            shutil.copytree(baseline, overlay, ignore=ignore)
            for source in extracted.rglob("*"):
                if source.is_file():
                    target = overlay / source.relative_to(extracted)
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(source, target)
            main = overlay / "apps/web/main.py"
            code = main.read_text(encoding="utf-8")
            registration = FEATURE_RELEASE_MODULES[feature_module].get("app_registration")
            if registration and registration not in code:
                lines = code.splitlines(keepends=True)
                matches = [i for i, line in enumerate(lines) if re.match(r"^app = FastAPI\(", line)]
                if len(matches) != 1:
                    raise ReleaseError("baseline FastAPI integration point is ambiguous")
                lines.insert(matches[0] + 1, registration + "\n")
                main.write_text("".join(lines), encoding="utf-8")
            requirements_file = FEATURE_RELEASE_MODULES[feature_module].get("requirements_file")
            if requirements_file:
                requirements = overlay / "requirements.txt"
                original = requirements.read_text(encoding="utf-8")
                include_line = f"-r {requirements_file}"
                if include_line not in original:
                    requirements.write_text(original.rstrip() + f"\n{include_line}\n", encoding="utf-8")
            (overlay / "release-manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
            extracted = overlay
        link_storage(extracted, config)
        chown_tree(extracted, config)
        os.replace(extracted, destination)
    venv = destination / ".venv"
    run_command(config, "create-release-venv", ["runuser", "-u", config["SERVICE_USER"], "--", "python3", "-m", "venv", str(venv)])
    dependency_args = ["-r", str(destination / "requirements.txt")]
    if scope == RELEASE_SCOPE_FEATURE:
        module_info = FEATURE_RELEASE_MODULES[feature_module]
        packages = json.loads(command_output(config, "baseline-package-versions",
            [str(baseline / ".venv/bin/python"), "-m", "pip", "--disable-pip-version-check", "list", "--format=json"]))
        pins = []
        for package in packages:
            name, version = package["name"], package["version"]
            if not re.fullmatch(r"[A-Za-z0-9_.-]+", name) or not re.fullmatch(r"[A-Za-z0-9_.+!-]+", version):
                raise ReleaseError("baseline dependency identity is invalid")
            pins.append(name + "==" + version)
        lock = destination / "requirements-production.lock"
        lock.write_text("\n".join(sorted(pins)) + "\n", encoding="utf-8")
        dependency_args = ["-r", str(lock)]
        requirements_file = module_info.get("requirements_file")
        if requirements_file:
            dependency_args += ["-r", str(destination / requirements_file)]
    run_command(config, "install-release-dependencies", [str(venv / "bin/python"), "-m", "pip", "install", "--disable-pip-version-check", "--no-input", *dependency_args])
    run_command(config, "check-release-dependencies", [str(venv / "bin/python"), "-m", "pip", "check"])
    if scope == RELEASE_SCOPE_FULL:
        compile_targets = [str(destination / "core"), str(destination / "apps"), str(destination / "bot"), str(destination / "worker.py"), str(destination / "reporter_worker.py"), str(destination / "web_server.py")]
    else:
        module_info = FEATURE_RELEASE_MODULES.get(feature_module, {})
        compile_targets = [str(destination / f) for f in module_info.get("required_files", []) if f.endswith('.py') and (destination / f).exists()]
        compile_targets += [str(destination / "core"), str(destination / "apps")]
    run_command(config, "compile-release", [str(venv / "bin/python"), "-m", "compileall", "-q", *compile_targets])
    seal_release(destination)
    return destination, manifest, venv


def atomic_switch(config: dict[str, str], release: Path) -> None:
    current = link_path(config)
    if current.exists() and not current.is_symlink():
        raise ReleaseError("CURRENT_LINK exists but is not a symlink")
    next_link = current.with_name(current.name + ".next")
    if next_link.exists() or next_link.is_symlink():
        next_link.unlink()
    next_link.symlink_to(release, target_is_directory=True)
    os.replace(next_link, current)


def pg_env(config: dict[str, str]) -> dict[str, str]:
    service = config.get("PGSERVICE", "").strip()
    if not service:
        raise ReleaseError("PGSERVICE is required; database passwords must not be passed in process arguments")
    env = os.environ.copy()
    env["PGSERVICE"] = service
    return env


@contextmanager
def _temporary_rehearsal_pgpass():
    """Make an isolated rehearsal database match the existing pgpass entry.

    PostgreSQL .pgpass entries often name the production database explicitly.
    The temporary rehearsal database has a different name, so libpq otherwise
    prompts for a password. The temporary file is private, never appears in
    argv/logs, and is removed before the rehearsal returns.
    """
    source_name = os.environ.get("PGPASSFILE") or str(Path.home() / ".pgpass")
    source = Path(source_name)
    if not source.is_file():
        # Peer/trust deployments do not need a passfile; let their existing
        # authentication path continue and fail closed if it is unavailable.
        yield
        return
    try:
        lines = source.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        raise ReleaseError(f"rehearsal PostgreSQL credential file is unreadable: {type(exc).__name__}") from None
    wildcard_lines: list[str] = []
    for line in lines:
        if not line or line.lstrip().startswith("#"):
            wildcard_lines.append(line)
            continue
        fields = line.split(":", 4)
        if len(fields) == 5:
            fields[2] = "*"
            wildcard_lines.append(":".join(fields))
        else:
            wildcard_lines.append(line)
    if not any(line and not line.lstrip().startswith("#") for line in wildcard_lines):
        yield
        return
    with tempfile.TemporaryDirectory(prefix="advisor24-pgpass-") as folder:
        path = Path(folder) / ".pgpass"
        path.write_text("\n".join(wildcard_lines) + "\n", encoding="utf-8")
        os.chmod(path, stat.S_IRUSR | stat.S_IWUSR)
        old = os.environ.get("PGPASSFILE")
        os.environ["PGPASSFILE"] = str(path)
        try:
            yield
        finally:
            if old is None:
                os.environ.pop("PGPASSFILE", None)
            else:
                os.environ["PGPASSFILE"] = old


def backup(config: dict[str, str], previous: str, migration_state: dict | None) -> Path:
    stamp = time.strftime("%Y%m%d-%H%M%S", time.gmtime())
    target = path_value(config, "BACKUP_DIR") / stamp
    target.mkdir(parents=True, mode=0o700)
    (target / "release-scope.json").write_text(json.dumps({"RELEASE_SCOPE": config.get("RELEASE_SCOPE", RELEASE_SCOPE_FULL),
        "FEATURE_MODULE": config.get("FEATURE_MODULE", "")}), encoding="utf-8")
    env_path = Path(config["ENV_FILE"])
    if not env_path.is_file():
        raise ReleaseError("production environment file is missing")
    shutil.copy2(env_path, target / "production.env")
    (target / "production.env").chmod(0o600)
    if previous:
        (target / "previous_release").write_text(previous + "\n", encoding="utf-8")
    else:
        (target / "previous_release").write_text("\n", encoding="utf-8")
    if migration_state is not None:
        (target / "migration-state-before.json").write_text(json.dumps(migration_state, sort_keys=True), encoding="utf-8")
    units = target / "systemd-units"
    units.mkdir(mode=0o700)
    unit_state = {}
    for name, unit in unit_templates(config).items():
        override = Path(config.get("SYSTEMD_UNIT_DIR", "/etc/systemd/system")) / name
        fragment = _systemd_properties(config, unit).get("FragmentPath", "")
        original = override if override.is_file() else Path(fragment)
        if not original.is_file():
            if config.get("RELEASE_SCOPE") == RELEASE_SCOPE_FEATURE:
                unit_state[name] = {"had_etc": False, "new": True}
                continue
            raise ReleaseError(f"prior systemd unit fragment cannot be backed up: {unit}")
        shutil.copy2(original, units / name)
        (units / name).chmod(0o600)
        unit_state[name] = {"had_etc": override.is_file()}
    (units / "state.json").write_text(json.dumps(unit_state, sort_keys=True), encoding="utf-8")
    (units / "state.json").chmod(0o600)
    run_command(config, "postgres-backup", ["pg_dump", "--no-owner", "--format=custom", "--file", str(target / "postgresql.dump")], env=pg_env(config))
    (target / "postgresql.dump").chmod(0o600)
    (target / "migration-state-before.json").chmod(0o600) if (target / "migration-state-before.json").exists() else None
    return target


def backup_storage(config: dict[str, str], target: Path) -> None:
    """Back up mutable files only after all application writers are stopped."""
    runtime = path_value(config, "RUNTIME_DATA_ROOT")
    run_command(config, "runtime-backup", ["tar", "-czf", str(target / "runtime_data.tgz"), "-C", str(runtime.parent), runtime.name])
    shared = path_value(config, "SHARED_DIR")
    run_command(config, "shared-storage-backup", ["tar", "-czf", str(target / "shared.tgz"), "-C", str(shared.parent), shared.name])
    (target / "runtime_data.tgz").chmod(0o600)
    (target / "shared.tgz").chmod(0o600)


def restore_units(config: dict[str, str], backup_dir: Path) -> None:
    saved = backup_dir / "systemd-units"
    if not (saved / "state.json").is_file():
        raise ReleaseError("previous systemd unit snapshot is unavailable")
    state = json.loads((saved / "state.json").read_text(encoding="utf-8"))
    if set(state) != set(unit_templates(config)):
        raise ReleaseError("previous systemd unit snapshot is incomplete")
    for name in unit_templates(config):
        source = saved / name
        destination = Path(config.get("SYSTEMD_UNIT_DIR", "/etc/systemd/system")) / name
        if state[name].get("new"):
            if destination.is_file():
                destination.unlink()
            continue
        if not source.is_file():
            raise ReleaseError(f"previous systemd unit is missing: {name}")
        if state[name]["had_etc"]:
            run_command(config, f"restore-unit-{name}", ["install", "-m", "0644", str(source), str(destination)])
        elif destination.is_file():
            destination.unlink()
    run_command(config, "systemd-daemon-reload", ["systemctl", "daemon-reload"])


def unit_templates(config: dict[str, str]) -> dict[str, str]:
    if config.get("RELEASE_SCOPE") == RELEASE_SCOPE_FEATURE:
        module_info = FEATURE_RELEASE_MODULES.get(config.get("FEATURE_MODULE", ""))
        if not module_info:
            raise ReleaseError("unsupported feature unit scope")
        return {name: config[key] for name, key in module_info["unit_templates"].items()}
    return {"advisor24-web@.service": config["WEB_UNIT"],
            "advisor24-worker@.service": config["WORKER_UNIT"],
            "advisor24-reporter@.service": config["REPORTER_UNIT"],
            "advisor24-ai-chat-reporter@.service": config["AI_CHAT_REPORTER_UNIT"],
            "advisor24-ai-chat-visit@.service": config["AI_CHAT_VISIT_UNIT"],
            "advisor24-link-refresh.service": config["REFRESH_SERVICE"],
            "advisor24-link-refresh.timer": config["REFRESH_TIMER"]}


def runtime_snapshot(config):
    units = _service_units(config)
    if config.get("RELEASE_SCOPE", RELEASE_SCOPE_FULL) == RELEASE_SCOPE_FULL:
        units += [config["REFRESH_TIMER"]]
    elif FEATURE_RELEASE_MODULES.get(config.get("FEATURE_MODULE", ""), {}).get("pause_link_refresh"):
        units += [config["REFRESH_TIMER"]]
    return {unit: _systemd_properties(config, unit).get("ActiveState") == "active" for unit in units}


def restore_runtime(config, states, scope, feature_module):
    for unit, active in states.items():
        if (not active and scope == RELEASE_SCOPE_FEATURE
                and _systemd_properties(config, unit).get("LoadState") == "not-found"):
            continue
        run_command(config, "restore-runtime-" + unit, ["systemctl", "start" if active else "stop", unit])
    check_config = dict(config)
    if config.get("REFRESH_TIMER") in states and not states[config["REFRESH_TIMER"]]:
        check_config["ENABLE_LINK_REFRESH"] = "0"
    service_health(check_config, require_running=True, check_runtime=(scope == RELEASE_SCOPE_FULL),
                   scope=scope, feature_module=feature_module)
    for unit, expected in states.items():
        properties = _systemd_properties(config, unit)
        if (scope == RELEASE_SCOPE_FEATURE and not expected
                and properties.get("LoadState") == "not-found"):
            continue
        if (properties.get("ActiveState") == "active") != expected:
            raise ReleaseError(f"rollback runtime state differs: {unit}")


def get_previous(config: dict[str, str]) -> str:
    current = link_path(config)
    if current.is_symlink():
        target = current.resolve(strict=True)
        if not target.is_dir():
            raise ReleaseError("CURRENT_LINK does not point to a release directory")
        return str(target)
    return ""


def _preflight_args(config: dict[str, str], release: Path, *, python: Path | None = None,
                    tool_root: Path | None = None, include_policy_flags: bool = True,
                    scope: str = RELEASE_SCOPE_FULL, feature_module: str = "") -> tuple[list[str], Path]:
    evidence = Path(config["PREFLIGHT_EVIDENCE"])
    executable = python or release / ".venv/bin/python"
    args = [str(executable), "-B", str((tool_root or release) / "scripts/deployment_preflight.py"),
            "--root", str(release), "--env-file", config["ENV_FILE"], "--http"]
    if include_policy_flags:
        args += ["--profile", config.get("PREFLIGHT_PROFILE", "routine-release"),
                 "--human-scope", config.get("HUMAN_EVIDENCE_SCOPE", "production-topology-v1")]
        args += ["--release-scope", scope]
        if scope == RELEASE_SCOPE_FEATURE and feature_module:
            args += ["--feature-module", feature_module]
    staging = config.get("STAGING_EXISTS", "").lower()
    if staging in TRUE:
        peer_env, peer_root = Path(config["PEER_ENV_FILE"]), Path(config["PEER_ROOT"])
        if not peer_env.is_file() or not peer_root.is_dir():
            raise ReleaseError("staging is configured but peer environment or release root is missing")
        args += ["--peer-env-file", str(peer_env), "--peer-root", str(peer_root)]
    elif staging in {"0", "false", "no", "off"}:
        args += ["--staging-absent"]
    else:
        raise ReleaseError("STAGING_EXISTS must explicitly be 0 or 1")
    args += ["--evidence", str(evidence)]
    return args, evidence


def refresh_automated_evidence(config: dict[str, str], release: Path, reviewed_release: str, *,
                               python: Path | None = None, tool_root: Path | None = None,
                               scope: str = RELEASE_SCOPE_FULL, feature_module: str = "") -> None:
    """Refresh only read-only evidence; human attestations remain untouched."""
    args, _ = _preflight_args(config, release, python=python, tool_root=tool_root,
                              scope=scope, feature_module=feature_module)
    args += ["--reviewed-release", reviewed_release, "--refresh-automated-evidence"]
    run_command(config, "read-only-evidence-refresh", args)


def run_preflight(config: dict[str, str], release: Path, *, python: Path | None = None,
                  tool_root: Path | None = None, reviewed_release: str | None = None,
                  scope: str = RELEASE_SCOPE_FULL, feature_module: str = "") -> None:
    args, evidence = _preflight_args(config, release, python=python, tool_root=tool_root,
                                     scope=scope, feature_module=feature_module)
    if evidence.is_file():
        if reviewed_release:
            args += ["--reviewed-release", reviewed_release]
    else:
        raise ReleaseError("reviewed deployment evidence file is missing; no synthetic evidence is accepted")
    run_command(config, "read-only-preflight", args)


def _database_name(value: str) -> str:
    if not re.fullmatch(r"^[A-Za-z_][A-Za-z0-9_]{0,62}$", value):
        raise ReleaseError("temporary rehearsal database name is invalid")
    return value


def _database_conninfo(config: dict[str, str], database: str) -> str:
    _database_name(database)
    service = config.get("PGSERVICE", "").strip()
    if not service or not re.fullmatch(r"^[A-Za-z0-9_.-]{1,120}$", service):
        raise ReleaseError("PGSERVICE is invalid")
    passfile = os.environ.get("PGPASSFILE", "").strip()
    if passfile:
        # A service entry may contain its own passfile, which would otherwise
        # win over the environment variable for a temporary database name.
        # Make the private rehearsal passfile explicit in the conninfo without
        # ever putting a password in argv or logs.
        quoted = passfile.replace("\\", "\\\\").replace("'", "\\'")
        return f"service={service} dbname={database} passfile='{quoted}'"
    return f"service={service} dbname={database}"


def _rehearsal_database_name(rehearsal_id: str) -> str:
    digest = hashlib.sha256(rehearsal_id.encode("utf-8")).hexdigest()[:20]
    return _database_name("advisor24_rehearsal_" + digest)


def _database_owner(config: dict[str, str]) -> str:
    output = command_output(config, "rehearsal-database-owner", ["psql", "-X", "-v", "ON_ERROR_STOP=1", "-Atqc", "SELECT current_user"], env=pg_env(config))
    owner = output.strip().splitlines()[-1] if output.strip() else ""
    if not re.fullmatch(r"^[A-Za-z_][A-Za-z0-9_]{0,62}$", owner):
        raise ReleaseError("configured PostgreSQL service returned an invalid database owner")
    return owner


def migration_plan(config: dict[str, str], release: Path, *, database: str | None = None,
                   python: Path | None = None) -> dict:
    executable = python or release / ".venv/bin/python"
    arguments = [str(executable), str(release / "deploy/migrate.py"), "--env-file", config["ENV_FILE"], "--plan"]
    if database:
        arguments += ["--database", _database_name(database)]
    output = command_output(config, "migration-plan", arguments, env=pg_env(config))
    try:
        return json.loads(output.strip().splitlines()[-1])
    except (json.JSONDecodeError, IndexError):
        raise ReleaseError("migration runner returned an invalid plan") from None


def source_schema_delta(config: dict[str, str], release: Path, *, database: str | None = None,
                        python: Path | None = None) -> dict:
    executable = python or release / ".venv/bin/python"
    arguments = [str(executable), "-B", str(release / "scripts/deployment_preflight.py"), "--root", str(release), "--env-file", config["ENV_FILE"], "--schema-diff"]
    if database:
        arguments += ["--database", _database_name(database)]
    output = command_output(config, "source-schema-diff", arguments, env=pg_env(config))
    try:
        result = json.loads(output.strip().splitlines()[-1])
        if not isinstance(result.get("missing"), dict):
            raise ValueError
        return result
    except (json.JSONDecodeError, IndexError, ValueError, AttributeError):
        raise ReleaseError("source schema comparison returned invalid data") from None


def _write_private_json(path: Path, payload: dict[str, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    descriptor, temporary_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        os.fchmod(descriptor, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            descriptor = -1
            json.dump(payload, stream, ensure_ascii=True, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary_name, path)
    finally:
        if descriptor >= 0:
            os.close(descriptor)
        try:
            os.unlink(temporary_name)
        except FileNotFoundError:
            pass


def database_rehearsal(config: dict[str, str], release: Path, reviewed_version: str,
                       rehearsal_id: str, production_plan: dict) -> dict[str, object]:
    """Run the real database migration and schema gate in an isolated database.

    Only PostgreSQL client tools and the migration/schema runners are invoked.
    No systemd unit, application process, poller, scheduler or Bale endpoint is
    started by this pre-stop gate.
    """
    safe_id = re.sub(r"[^A-Za-z0-9_.-]", "_", rehearsal_id)[:80] or "release"
    rehearsal_dir = path_value(config, "BACKUP_DIR") / f"preflight-{safe_id}"
    report_path = rehearsal_dir / "report.json"
    if rehearsal_dir.exists() or report_path.exists():
        raise ReleaseError(f"pre-stop database rehearsal already exists: {report_path}")

    steps: list[dict[str, object]] = []
    database = _rehearsal_database_name(rehearsal_id)
    database_record: dict[str, object] = {"name": database, "dropped": False}
    report: dict[str, object] = {
        "schema_version": "advisor24-pre-stop-rehearsal-1",
        "job_id": rehearsal_id,
        "reviewed_release": reviewed_version,
        "started_at": datetime.now(timezone.utc).isoformat(),
        "status": "running",
        "production_services_touched": False,
        "application_processes_started": False,
        "database": database_record,
        "steps": steps,
        "production_plan": {
            "applied": production_plan.get("applied", {}),
            "pending": production_plan.get("pending", []),
            "changed": production_plan.get("changed", []),
        },
    }
    dump_path = rehearsal_dir / "postgresql.dump"
    database_created = False
    failure: Exception | None = None

    def step(name: str, operation):
        try:
            value = operation()
        except Exception as exc:
            steps.append({"name": name, "status": "BLOCK", "message": safe_text(exc)})
            raise
        steps.append({"name": name, "status": "PASS"})
        return value

    try:
        rehearsal_dir.mkdir(parents=True, mode=0o700)
        owner = step("database-owner", lambda: _database_owner(config))
        database_record["owner"] = owner
        step("postgres-backup", lambda: run_command(
            config,
            "preflight-postgres-backup",
            ["pg_dump", "--no-owner", "--format=custom", "--file", str(dump_path)],
            env=pg_env(config),
        ))
        dump_path.chmod(0o600)
        report["backup"] = {"path": str(dump_path), "size": dump_path.stat().st_size, "sha256": sha256(dump_path)}
        step("create-isolated-database", lambda: run_command(
            config,
            "rehearsal-create-database",
            ["runuser", "-u", "postgres", "--", "createdb", "--template=template0", "--owner", owner, database],
        ))
        database_created = True
        with _temporary_rehearsal_pgpass():
            target = _database_conninfo(config, database)
            step("restore-isolated-database", lambda: run_command(
                config,
                "rehearsal-restore",
                ["pg_restore", "--exit-on-error", "--no-owner", "--no-privileges", "--single-transaction", "--dbname", target, str(dump_path)],
                env=pg_env(config),
            ))
            python = release / ".venv/bin/python"
            before = step("migration-plan-before", lambda: migration_plan(config, release, database=database, python=python))
            if before.get("applied") != production_plan.get("applied"):
                raise ReleaseError("restored rehearsal ledger differs from the production migration plan")
            report["migration_plan_before"] = before
            step("apply-migrations-in-isolated-database", lambda: run_command(
                config,
                "rehearsal-apply-migrations",
                [str(python), str(release / "deploy/migrate.py"), "--env-file", config["ENV_FILE"],
                 "--database", database, "--apply", "--approval", f"rehearsal:{rehearsal_id}"],
                env=pg_env(config),
            ))
            after = step("migration-plan-after", lambda: migration_plan(config, release, database=database, python=python))
            if after.get("pending") or after.get("changed"):
                raise ReleaseError("isolated migration runner did not produce a clean ledger")
            report["migration_plan_after"] = after
            schema = step("schema-gate-after-migration", lambda: source_schema_delta(config, release, database=database, python=python))
            if schema.get("missing"):
                raise ReleaseError("isolated schema gate still reports missing tables or columns")
            report["schema_delta_after"] = schema
    except Exception as exc:
        failure = exc
    finally:
        if database_created:
            try:
                step("drop-isolated-database", lambda: run_command(
                    config,
                    "rehearsal-drop-database",
                    ["runuser", "-u", "postgres", "--", "dropdb", "--if-exists", database],
                ))
                database_record["dropped"] = True
            except Exception as exc:
                if failure is None:
                    failure = exc
        report["finished_at"] = datetime.now(timezone.utc).isoformat()
        report["status"] = "BLOCK" if failure is not None else "PASS"
        if failure is not None:
            report["failure"] = safe_text(failure)
        try:
            _write_private_json(report_path, report)
        except Exception as exc:
            if failure is None:
                failure = exc
                report["status"] = "BLOCK"
    if failure is not None:
        raise ReleaseError(f"pre-stop database rehearsal failed: {safe_text(failure)}; report={report_path}") from None
    return {"status": "PASS", "report": str(report_path), "database": database}


def _systemd_properties(config: dict[str, str], unit: str) -> dict[str, str]:
    output = command_output(config, f"systemd-properties-{unit}", ["systemctl", "show", unit, "-p", "MainPID", "-p", "NRestarts", "-p", "ActiveState", "-p", "LoadState", "-p", "ControlGroup", "-p", "DropInPaths", "-p", "FragmentPath"])
    properties: dict[str, str] = {}
    for line in output.splitlines():
        if "=" in line:
            key, value = line.split("=", 1)
            properties[key] = value
    return properties


def _restart_baseline(config: dict[str, str]) -> dict[str, int]:
    result: dict[str, int] = {}
    for unit in _required_service_units(config):
        try:
            result[unit] = int(_systemd_properties(config, unit).get("NRestarts", "0"))
        except (ValueError, ReleaseError):
            result[unit] = 0
    return result


def _runtime_not_ready(config: dict[str, str], worker_started_at: datetime | None = None) -> list[str]:
    """Return production central bots that claim to run but are not running.

    This deliberately reads plain columns plus the existing JSON config through
    psql and parses the JSON locally. It does not import application startup
    code, write the database, or assume that a missing desired_status is a
    request to start a bot.
    """
    query = "SELECT bot_id, config_json FROM tenants WHERE environment = 'production' AND execution_mode = 'central'"
    output = command_output(config, "health-runtime-query", ["psql", "-X", "-v", "ON_ERROR_STOP=1", "-AtF", "\t", "-c", query], env=pg_env(config))
    not_ready: list[str] = []
    worker_group = _systemd_properties(config, config["WORKER_UNIT"]).get("ControlGroup", "") if worker_started_at else ""
    for line in output.splitlines():
        bot_id, separator, config_json = line.partition("\t")
        if not separator:
            continue
        try:
            values = json.loads(config_json or "{}")
        except json.JSONDecodeError:
            raise ReleaseError("runtime readiness could not parse a tenant configuration") from None
        if values.get("desired_status") == "running":
            pid = values.get("runtime_pid")
            try:
                started = datetime.fromisoformat(str(values.get("startup_at", "")).replace("Z", "+00:00"))
                fresh = worker_started_at is None or (started.tzinfo is not None and started >= worker_started_at)
                live = isinstance(pid, int) and pid > 0 and (Path(f"/proc/{pid}/cmdline").is_file())
                group_file = Path(f"/proc/{pid}/cgroup") if live else None
                in_worker = bool(worker_group and group_file and group_file.is_file() and worker_group in group_file.read_text(encoding="utf-8")) if worker_started_at else True
            except (ValueError, OSError):
                fresh, live, in_worker = False, False, False
            if values.get("runtime_status") != "running" or not (fresh and live and in_worker):
                not_ready.append(bot_id[:120])
    return not_ready


def service_health(
    config: dict[str, str],
    *,
    require_running: bool = True,
    check_runtime: bool = False,
    restart_baseline: dict[str, int] | None = None,
    worker_started_at: datetime | None = None,
    scope: str = RELEASE_SCOPE_FULL,
    feature_module: str = "",
) -> None:
    if require_running:
        max_new_restarts = int(config.get("MAX_NEW_RESTARTS", "2"))
        for unit in _required_service_units(config):
            run_command(config, f"health-service-{unit}", ["systemctl", "is-active", "--quiet", unit])
            properties = _systemd_properties(config, unit)
            try:
                if int(properties.get("MainPID", "0")) <= 0:
                    raise ReleaseError(f"service has no live main process: {unit}")
                if restart_baseline is not None:
                    restarts = int(properties.get("NRestarts", "0"))
                    baseline = restart_baseline.get(unit, 0)
                    new_restarts = restarts - baseline if restarts >= baseline else restarts
                    if new_restarts > max_new_restarts:
                        raise ReleaseError(f"service restart loop detected: {unit}")
            except ValueError:
                raise ReleaseError(f"invalid systemd readiness status: {unit}") from None
        # Skip refresh timer check for feature releases
        if scope == RELEASE_SCOPE_FULL and config.get("ENABLE_LINK_REFRESH", "1").lower() in TRUE:
            run_command(config, "health-refresh-timer", ["systemctl", "is-active", "--quiet", config["REFRESH_TIMER"]])
    
    # HTTPS remains mandatory for both scopes, with feature-specific assets.
    if True:
        urls = [("HEALTH_URL", "json")]
        if scope == RELEASE_SCOPE_FULL:
            urls += [("MINIAPP_URL", "html"), ("STATIC_JS_URL", "javascript"), ("STATIC_CSS_URL", "css")]
        elif feature_module == "ai_chat" and require_running and not config.get("ROLLBACK_VERIFY"):
            base = config["HEALTH_URL"].rsplit("/", 1)[0]
            config = {**config, "CHAT_URL": base + "/ai-chat", "CHAT_JS": base + "/static/js/ai-chat.js", "CHAT_CSS": base + "/static/css/ai-chat.css"}
            urls += [("CHAT_URL", "html"), ("CHAT_JS", "javascript"), ("CHAT_CSS", "css")]
        for key, expected in urls:
            url = config[key]
            opener = build_opener(NoRedirect)
            try:
                with opener.open(Request(url, headers={"User-Agent": "Advisor24-release-health/1"}), timeout=10) as response:
                    body = response.read(1024 * 1024)
                    if response.status != 200 or not body:
                        raise ReleaseError(f"HTTP health check failed: {key}")
                    content_type = response.headers.get("Content-Type", "")
                    if expected == "json":
                        if json.loads(body).get("ok") is not True:
                            raise ReleaseError("HTTPS health JSON is not ready")
                    elif expected not in content_type.lower():
                        raise ReleaseError(f"asset content type is invalid: {key}")
            except (HTTPError, URLError, TimeoutError, OSError, json.JSONDecodeError, ReleaseError) as exc:
                if isinstance(exc, ReleaseError):
                    raise
                raise ReleaseError(f"HTTPS health request failed: {key}") from None
    if scope == RELEASE_SCOPE_FULL:
        env = pg_env(config)
        run_command(config, "health-database", ["psql", "-X", "-v", "ON_ERROR_STOP=1", "-Atqc", "BEGIN; SET TRANSACTION READ ONLY; SELECT 1; ROLLBACK;"], env=env)
    # Skip storage checks for feature releases
    if scope == RELEASE_SCOPE_FULL:
        for name, path in stable_paths(config).items():
            marker = path / f".advisor24-health-{os.getpid()}"
            command = f"touch -- {shlex_quote(str(marker))} && rm -f -- {shlex_quote(str(marker))}"
            run_command(config, f"health-storage-{name}", ["runuser", "-u", config["SERVICE_USER"], "--", "sh", "-c", command])
    if check_runtime:
        timeout = max(1, int(config.get("WORKER_READY_TIMEOUT", "60")))
        deadline = time.monotonic() + timeout
        while True:
            not_ready = _runtime_not_ready(config, worker_started_at)
            if not not_ready:
                break
            if time.monotonic() >= deadline:
                raise ReleaseError("worker runtime is not ready for: " + ", ".join(not_ready[:20]))
            time.sleep(2)


def shlex_quote(value: str) -> str:
    return "'" + value.replace("'", "'\\''") + "'"


def enable_units(config: dict[str, str]) -> None:
    if config.get("RELEASE_SCOPE") == RELEASE_SCOPE_FEATURE:
        return  # Preserve existing enablement policy.
    run_command(config, "enable-services", ["systemctl", "enable", *_required_service_units(config)])
    if config.get("ENABLE_LINK_REFRESH", "1").lower() in TRUE:
        run_command(config, "enable-refresh", ["systemctl", "enable", config["REFRESH_TIMER"]])


def start_and_verify(config: dict[str, str], scope: str = RELEASE_SCOPE_FULL,
                     feature_module: str = "", runtime_states: dict[str, bool] | None = None) -> None:
    config = {**config, "RELEASE_SCOPE": scope, "FEATURE_MODULE": feature_module}
    restart_baseline = _restart_baseline(config)
    worker_started_at = datetime.now(timezone.utc) if scope == RELEASE_SCOPE_FULL else None
    
    # Start affected services
    units = _required_service_units(config)
    if scope == RELEASE_SCOPE_FEATURE and config.get("WEB_UNIT") in units:
        # The web service defines the outage window: start it first so the
        # health wait below overlaps the remaining units instead of following them.
        units = [config["WEB_UNIT"], *[unit for unit in units if unit != config["WEB_UNIT"]]]
    for unit in units:
        unit_short = unit.split('@')[0].replace('advisor24-', '').replace('.service', '')
        run_command(config, f"start-{unit_short}", ["systemctl", "start", unit])
    
    # Wait for web to be healthy (always required)
    deadline = time.monotonic() + max(1, int(config.get("WEB_READY_TIMEOUT", "45")))
    while True:
        try:
            service_health(config, require_running=False, check_runtime=(scope == RELEASE_SCOPE_FULL),
                           scope=scope, feature_module=feature_module)
            break
        except ReleaseError:
            if time.monotonic() >= deadline:
                raise ReleaseError("web did not become healthy before startup timeout") from None
            time.sleep(2)
    
    if scope == RELEASE_SCOPE_FULL:
        time.sleep(max(0, int(config.get("STARTUP_SETTLE_SECONDS", "3"))))
        # Start refresh timer for full releases
        if config.get("ENABLE_LINK_REFRESH", "1").lower() in TRUE:
            run_command(config, "start-refresh-timer", ["systemctl", "start", config["REFRESH_TIMER"]])
        service_health(config, require_running=True, check_runtime=True, restart_baseline=restart_baseline, worker_started_at=worker_started_at,
                       scope=scope, feature_module=feature_module)
    else:
        # Feature releases verify only their affected units and shared health.
        service_health(config, require_running=True, check_runtime=False, restart_baseline=restart_baseline,
                       scope=scope, feature_module=feature_module)
        if FEATURE_RELEASE_MODULES.get(feature_module, {}).get("pause_link_refresh"):
            timer = config["REFRESH_TIMER"]
            if runtime_states and runtime_states.get(timer):
                run_command(config, "restore-link-refresh-timer", ["systemctl", "start", timer])
    
    enable_units(config)


def validate_rollback_schema(config: dict[str, str], backup_dir: Path, current: Path) -> None:
    state_file = backup_dir / "migration-state-before.json"
    if not state_file.is_file():
        raise ReleaseError("rollback compatibility state is missing; automatic rollback is refused")
    try:
        before = json.loads(state_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        raise ReleaseError("rollback compatibility state is invalid; automatic rollback is refused") from None
    if not current.is_dir():
        raise ReleaseError("current release is unavailable; automatic rollback is refused")
    current_plan = migration_plan(config, current)
    if current_plan.get("applied") != before.get("applied"):
        raise ReleaseError("database schema differs from the rollback release state; automatic rollback is refused")


def _deploy_locked(args: argparse.Namespace, config: dict[str, str]) -> int:
    scope = getattr(args, "release_scope", config.get("RELEASE_SCOPE", RELEASE_SCOPE_FULL))
    feature_module = getattr(args, "feature_module", config.get("FEATURE_MODULE", ""))
    config = {**config, "RELEASE_SCOPE": scope, "FEATURE_MODULE": feature_module}
    config["REVIEWED_WEB_DROPIN_SHA256"] = getattr(args, "reviewed_web_dropin_sha256", "")
    if scope == RELEASE_SCOPE_FEATURE:
        validate_archive(Path(args.archive), Path(args.sha256), scope, feature_module)
    
    validate_storage(config)
    if scope == RELEASE_SCOPE_FEATURE and feature_module == "ai_chat":
        validate_feature_environment(config, feature_module)
    assert_legacy_units_stopped(config)
    assert_dropins_clear(config)
    assert_units_backable(config)
    archive = Path(args.archive).resolve()
    checksum_file = Path(args.sha256).resolve()
    digest = verify_checksum(archive, checksum_file)
    release, manifest, _ = prepare_release(config, archive, digest, scope, feature_module)
    previous = get_previous(config)
    profile = config.get("PREFLIGHT_PROFILE", "")
    if profile not in {"initial-cutover", "routine-release"}:
        raise ReleaseError("PREFLIGHT_PROFILE must be initial-cutover or routine-release")
    if not previous:
        raise ReleaseError("release requires an existing current symlink for prechange validation and rollback")
    reviewed_version = manifest["version"]
    
    if scope == RELEASE_SCOPE_FULL:
        # Full release: run all preflight checks, migration checks, database rehearsal
        refresh_automated_evidence(config, Path(previous), reviewed_version,
                                   python=release / ".venv/bin/python", tool_root=release,
                                   scope=scope, feature_module=feature_module)
        run_preflight(config, Path(previous), python=release / ".venv/bin/python", tool_root=release,
                      reviewed_release=reviewed_version, scope=scope, feature_module=feature_module)
        plan = migration_plan(config, release)
        delta = source_schema_delta(config, release)
        if plan.get("changed"):
            raise ReleaseError("an applied migration checksum changed; migration review is required before release")
        if plan.get("pending") and not args.apply_migrations:
            raise ReleaseError("migration plan has pending reviewed migrations; rerun with explicit --apply-migrations and approval")
        if delta["missing"] and not plan.get("pending"):
            raise ReleaseError("new source schema requires migration but no reviewed migration is pending")
        if args.apply_migrations and not args.migration_approval:
            raise ReleaseError("--migration-approval is required for an automatic migration")
        if plan.get("pending") and profile == "initial-cutover":
            raise ReleaseError("initial cutover with pending migrations requires a separate reviewed schema transition")
        rehearsal_id = getattr(args, "job_id", "") or reviewed_version
        rehearsal = database_rehearsal(config, release, reviewed_version, rehearsal_id, plan)
        setattr(args, "pre_stop_rehearsal", rehearsal)
    else:
        # Feature release: only run relevant preflight checks
        if feature_module not in FEATURE_RELEASE_MODULES:
            raise ReleaseError(f"unknown feature module: {feature_module}")
        module_info = FEATURE_RELEASE_MODULES[feature_module]
        excluded_checks = module_info.get("excluded_checks", set())
        # Run preflight with machine-only mode to skip human attestations for excluded checks
        refresh_automated_evidence(config, Path(previous), reviewed_version,
                                   python=release / ".venv/bin/python", tool_root=release,
                                   scope=scope, feature_module=feature_module)
        run_preflight(config, Path(previous), python=release / ".venv/bin/python", tool_root=release,
                      reviewed_release=reviewed_version, scope=scope, feature_module=feature_module)
        # For feature releases, we don't run migration plan or database rehearsal
        plan = {"pending": [], "applied": {}, "changed": []}
        delta = {"missing": {}}
        rehearsal = {"status": "SKIPPED", "reason": f"feature release {feature_module} does not require database rehearsal"}
        setattr(args, "pre_stop_rehearsal", rehearsal)
    
    backup_dir: Path | None = None
    states = runtime_snapshot(config)
    services_touched = False
    units_changed = False
    try:
        if scope == RELEASE_SCOPE_FULL:
            # Full releases keep the original order: stop every writer first.
            services_touched = True
            stop_units(config)
        # Feature releases back up while the web service still serves: pg_dump
        # is a consistent transactional snapshot and the chat database backup
        # below uses sqlite3.backup, which is safe on a live database.
        backup_dir = backup(config, previous, plan)
        (backup_dir / "runtime-state.json").write_text(json.dumps(states), encoding="utf-8")
        if scope == RELEASE_SCOPE_FULL:
            backup_storage(config, backup_dir)
        elif FEATURE_RELEASE_MODULES.get(feature_module, {}).get("sqlite_backup_env"):
            # A consistent backup of chat data only; other writers keep running.
            import sqlite3
            env = parse_kv_file(Path(config["ENV_FILE"]))
            env_key = FEATURE_RELEASE_MODULES[feature_module]["sqlite_backup_env"]
            db_path = Path(env.get(env_key) or stable_paths(config)["runtime_data"] / "ai_chat.sqlite3")
            if db_path.is_file():
                with sqlite3.connect(str(db_path)) as source, sqlite3.connect(str(backup_dir / "ai_chat.sqlite3")) as target:
                    source.backup(target)
        if scope == RELEASE_SCOPE_FULL and plan.get("pending"):
            run_command(config, "apply-migrations", [str(release / ".venv/bin/python"), str(release / "deploy/migrate.py"), "--env-file", config["ENV_FILE"], "--apply", "--approval", args.migration_approval], env=pg_env(config))
        if scope == RELEASE_SCOPE_FEATURE:
            # Stop the units that serve no user traffic first; the web service
            # stays up while the new units are installed.
            non_critical = _non_critical_units(config)
            if non_critical:
                services_touched = True
                stop_units(config, units=non_critical)
        units_changed = True
        install_units(config, release)
        if scope == RELEASE_SCOPE_FEATURE:
            # The outage window starts here: web and reporter stop, the switch
            # is atomic and start_and_verify brings the web service up first.
            stop_units(config, units=_critical_units(config))
        atomic_switch(config, release)
        start_and_verify(config, scope=scope, feature_module=feature_module,
                         runtime_states=states)
        refresh_automated_evidence(config, release, reviewed_version,
                                   scope=scope, feature_module=feature_module)
        run_preflight(config, release, reviewed_release=reviewed_version,
                      scope=scope, feature_module=feature_module)
    except Exception as exc:
        if not services_touched and not units_changed:
            # Nothing was stopped or installed: the previous release is still
            # serving.  A backup/preparation failure must not create an outage.
            raise
        if not previous:
            raise ReleaseError(f"deployment failed without a prior release: {type(exc).__name__}; manual recovery required") from None
        if not units_changed and FEATURE_RELEASE_MODULES.get(feature_module, {}).get("pause_link_refresh"):
            try:
                restore_runtime({**config, "ROLLBACK_VERIFY": "1"}, states, scope, feature_module)
            except Exception as rollback_error:
                raise ReleaseError(f"pre-switch deployment: {safe_text(exc)}; runtime restore: {safe_text(rollback_error)}; prior release remains active") from None
            raise ReleaseError(f"pre-switch deployment: {safe_text(exc)}; prior release remains active") from None
        try:
            if units_changed or (scope == RELEASE_SCOPE_FULL and args.apply_migrations):
                if scope == RELEASE_SCOPE_FULL:
                    current_plan = migration_plan(config, release)
                    if current_plan.get("applied") != plan.get("applied"):
                        raise ReleaseError("schema migration changed the ledger; automatic rollback is unsafe")
            stop_units(config)
            if units_changed:
                if backup_dir is None:
                    raise ReleaseError("prior systemd snapshot is unavailable")
                restore_units(config, backup_dir)
                atomic_switch(config, Path(previous))
            # Rollback: use FULL_RELEASE scope since we're restoring the previous release
            restore_runtime({**config, "ROLLBACK_VERIFY": "1"}, states, scope, feature_module)
        except Exception as rollback_error:
            raise ReleaseError(f"deployment: {safe_text(exc)}; rollback: {safe_text(rollback_error)}; backup={backup_dir or 'none'}") from None
        raise ReleaseError(f"deployment: {safe_text(exc)}; prior release restored and health verified; backup={backup_dir or 'none'}") from None
    print(f"DEPLOY OK version={manifest['version']} backup={backup_dir} health=verified scope={scope}")
    return 0


def deploy(args: argparse.Namespace) -> int:
    require_root()
    config = load_config(args.config)
    with deployment_lock(config):
        return _deploy_locked(args, config)


def _job_path(config: dict[str, str], job_id: str) -> Path:
    if not JOB_ID_RE.fullmatch(job_id):
        raise ReleaseError("invalid deployment job id")
    return Path(config.get("JOB_DIR", "/var/lib/advisor24/release-jobs")) / f"{job_id}.json"


def _job_unit(job_id: str) -> str:
    if not JOB_ID_RE.fullmatch(job_id):
        raise ReleaseError("invalid deployment job id")
    return f"advisor24-release-{job_id}.service"


def _write_job_state(path: Path, state: dict[str, object], *, exclusive: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o750)
    payload = json.dumps(state, ensure_ascii=True, separators=(",", ":")) + "\n"
    if exclusive:
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        return
    descriptor, temporary_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary_name, path)
    finally:
        try:
            os.unlink(temporary_name)
        except FileNotFoundError:
            pass


def run_deploy_job(args: argparse.Namespace) -> int:
    """Persist a result around the existing locked deployment transaction."""
    require_root()
    config = load_config(args.config)
    path = _job_path(config, args.job_id)
    started = datetime.now(timezone.utc).isoformat()
    state: dict[str, object] = {
        "job_id": args.job_id,
        "unit": _job_unit(args.job_id),
        "status": "running",
        "exit_code": None,
        "health_verified": False,
        "started_at": started,
        "finished_at": None,
        "reason": None,
    }
    try:
        _write_job_state(path, state, exclusive=True)
    except FileExistsError:
        raise ReleaseError("deployment job id is already registered") from None
    code = 1
    try:
        deploy_args = argparse.Namespace(
            config=args.config, archive=args.archive, sha256=args.sha256,
            apply_migrations=args.apply_migrations,
            migration_approval=args.migration_approval,
            job_id=args.job_id,
            release_scope=getattr(args, "release_scope", RELEASE_SCOPE_FULL),
            reviewed_web_dropin_sha256=getattr(args, "reviewed_web_dropin_sha256", ""),
            feature_module=getattr(args, "feature_module", ""),
        )
        code = int(deploy(deploy_args))
        state.update(status="success" if code == 0 else "failed",
                     health_verified=(code == 0), reason=None if code == 0 else "deploy_nonzero_exit")
    except ReleaseError as exc:
        code = 2
        state.update(status="failed", reason=safe_text(exc, 1200))
        print(f"RELEASE JOB FAILED id={args.job_id}: {safe_text(exc, 1200)}", file=sys.stderr)
    except Exception as exc:
        code = 1
        state.update(status="failed", reason=type(exc).__name__)
        print(f"RELEASE JOB FAILED id={args.job_id}: {type(exc).__name__}", file=sys.stderr)
    if hasattr(deploy_args, "pre_stop_rehearsal"):
        state["pre_stop_rehearsal"] = deploy_args.pre_stop_rehearsal
    state.update(exit_code=code, finished_at=datetime.now(timezone.utc).isoformat())
    try:
        _write_job_state(path, state)
    except OSError as exc:
        print(f"RELEASE JOB RESULT WRITE FAILED id={args.job_id}: {type(exc).__name__}", file=sys.stderr)
        return 1
    return code


def read_job_status(config: dict[str, str], job_id: str) -> dict[str, object]:
    path = _job_path(config, job_id)
    try:
        persisted = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(persisted, dict) or persisted.get("job_id") != job_id:
            persisted = {}
    except (OSError, json.JSONDecodeError):
        persisted = {}
    try:
        result = subprocess.run(
            ["systemctl", "show", _job_unit(job_id), "-p", "LoadState", "-p", "ActiveState",
             "-p", "SubState", "-p", "Result", "-p", "ExecMainCode", "-p", "ExecMainStatus"],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, check=False,
        )
    except OSError:
        return {"job_id": job_id, "state": "status_unavailable", "reason": "systemd_unavailable"}
    properties = dict(line.split("=", 1) for line in result.stdout.splitlines() if "=" in line)
    if result.returncode != 0:
        return {"job_id": job_id, "state": "status_unavailable", "reason": "systemd_query_failed"}
    load_state = properties.get("LoadState", "unknown")
    active = properties.get("ActiveState", "unknown")
    sub = properties.get("SubState", "unknown")
    result_name = properties.get("Result", "unknown")
    try:
        exit_status = int(properties.get("ExecMainStatus", "-1"))
    except ValueError:
        exit_status = -1
    state_final = persisted.get("status") in {"success", "failed"}
    if load_state == "not-found":
        if state_final:
            final_state = "success" if persisted.get("status") == "success" and persisted.get("exit_code") == 0 and persisted.get("health_verified") is True else "failed"
            return {"job_id": job_id, "state": final_state, "exit_code": persisted.get("exit_code"),
                    "health_verified": persisted.get("health_verified") is True,
                    "finished_at": persisted.get("finished_at"), "reason": persisted.get("reason"),
                    "unit_state": "not-found"}
        return {"job_id": job_id, "state": "unknown", "reason": "job_not_found_or_interrupted", "unit_state": load_state}
    terminal = active == "failed" or (active == "active" and sub == "exited") or (active == "inactive" and result_name != "success")
    main_process_exited = properties.get("ExecMainCode") in {"1", "exited"}
    if terminal:
        # ExecMainStatus is the process exit code.  Some systemd versions can
        # retain Result=exit-code after a oneshot wrapper has exited 0; the
        # durable job record and the actual process status are the authority.
        succeeded = (active == "active" and sub == "exited"
                     and main_process_exited and exit_status == 0
                     and persisted.get("status") == "success" and persisted.get("exit_code") == 0
                     and persisted.get("health_verified") is True)
        if succeeded:
            result = {"job_id": job_id, "state": "success", "exit_code": 0, "health_verified": True,
                      "finished_at": persisted.get("finished_at"), "unit_state": sub}
            if result_name != "success":
                result["systemd_result_warning"] = result_name
            return result
        return {"job_id": job_id, "state": "failed", "exit_code": exit_status if exit_status >= 0 else persisted.get("exit_code"),
                "health_verified": False, "reason": persisted.get("reason") or "job_exit_or_health_unverified",
                "unit_state": f"{active}/{sub}", "result": result_name}
    return {"job_id": job_id, "state": "running", "health_verified": False,
            "unit_state": f"{active}/{sub}", "result": result_name}


def show_job_status(args: argparse.Namespace) -> int:
    config = load_config(args.config)
    print(json.dumps(read_job_status(config, args.job_id), separators=(",", ":")))
    return 0


def _preflight_report(config: dict[str, str], release: Path, scope: str = RELEASE_SCOPE_FULL, feature_module: str = "") -> dict[str, object]:
    """Run the selected release's read-only audit and retain its JSON on exit 1."""
    runner = release / ".venv/bin/python"
    arguments, evidence = _preflight_args(config, release, python=runner, tool_root=release,
                                          scope=scope, feature_module=feature_module)
    installed_preflight = (Path(config["APP_ROOT"]) / "tools" / "deployment_preflight.py"
                           if config.get("APP_ROOT") else None)
    if installed_preflight and installed_preflight.is_file():
        arguments[2] = str(installed_preflight)
    if not evidence.is_file():
        raise ReleaseError("reviewed deployment evidence file is missing; no synthetic evidence is accepted")
    _write_log(config, "command=evidence-plan")
    try:
        result = subprocess.run(arguments, env=pg_env(config), stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True, check=False)
    except OSError as exc:
        raise ReleaseError(f"evidence-plan could not start: {type(exc).__name__}") from None
    if result.returncode != 0 and re.search(r"unrecognized arguments:.*(--profile|--human-scope)", result.stdout):
        # The first bootstrap release may have a legacy active preflight. Keep
        # the evidence gate read-only while using its supported CLI contract.
        arguments, _ = _preflight_args(config, release, python=runner, tool_root=release,
                                       include_policy_flags=False, scope=scope, feature_module=feature_module)
        if installed_preflight and installed_preflight.is_file():
            arguments[2] = str(installed_preflight)
        result = subprocess.run(arguments, env=pg_env(config), stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True, check=False)
    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError:
        lines = [line.strip() for line in result.stdout.splitlines() if line.strip()]
        try:
            payload = json.loads(lines[-1])
        except (IndexError, json.JSONDecodeError):
            _write_log(config, f"command=evidence-plan exit={result.returncode} output={result.stdout[-1000:]}")
            raise ReleaseError("evidence-plan returned invalid JSON") from None
    if not isinstance(payload, dict) or not isinstance(payload.get("checks"), list):
        raise ReleaseError("evidence-plan returned an invalid check report")
    payload["controller_exit_code"] = result.returncode
    return payload


def evidence_plan(args: argparse.Namespace) -> int:
    """Show current production Evidence blockers without writing or deploying."""
    require_root()
    config = load_config(args.config)
    previous = get_previous(config)
    if not previous:
        raise ReleaseError("current release is unavailable for evidence planning")
    report = _preflight_report(config, Path(previous), args.release_scope, args.feature_module)
    print(json.dumps(report, ensure_ascii=True, sort_keys=True))
    return 0 if report.get("ready") is True else 1


def _scope_fingerprint(config: dict[str, str]) -> str:
    """Use controller-owned, secret-free inputs so bootstrap works with old code."""
    fingerprint = human_scope_fingerprint(config)
    if not re.fullmatch(r"[0-9a-f]{64}", fingerprint):
        raise ReleaseError("human attestation scope fingerprint is invalid")
    return fingerprint


def attest_human(args: argparse.Namespace) -> int:
    """Record only an explicit operator attestation; never refresh machine evidence."""
    require_root()
    config = load_config(args.config)
    current = get_previous(config)
    if not current:
        raise ReleaseError("current release is unavailable for human attestation")
    evidence_path = Path(config["PREFLIGHT_EVIDENCE"])
    if evidence_path.is_symlink() or not evidence_path.is_file():
        raise ReleaseError("versioned Evidence file is missing or is a symlink")
    try:
        data = json.loads(evidence_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        raise ReleaseError("versioned Evidence file is not valid JSON") from None
    if not isinstance(data, dict) or data.get("schema_version") != "advisor24-production-evidence-2":
        raise ReleaseError("versioned Evidence schema is unsupported; human approval cannot repair it")
    checks = list(dict.fromkeys(args.checks or []))
    allowed = {"single_worker_and_scheduler", "no_peer_pollers", "separate_bot_credentials",
               "postgres_migration_rehearsed", "bale_csp_verified"}
    if not checks or any(item not in allowed for item in checks):
        raise ReleaseError("human attestation check set is invalid")
    if not VERSION_RE.fullmatch(args.release_version):
        raise ReleaseError("human attestation release version is invalid")
    if not re.fullmatch(r"[A-Za-z0-9._:/-]{1,160}", args.approval_reference):
        raise ReleaseError("human attestation reference is invalid")
    scope = _scope_fingerprint(config)
    now = datetime.now(timezone.utc).isoformat()
    human = data.get("human_attestations") if isinstance(data.get("human_attestations"), dict) else {}
    human = dict(human)
    for name in checks:
        human[name] = {
            "status": "PASS",
            "attested_at": now,
            "release_version": args.release_version,
            "approval_reference": args.approval_reference,
            "scope_schema": HUMAN_SCOPE_SCHEMA,
            "scope_fingerprint": scope,
        }
    data["reviewed_release"] = args.release_version
    data["attestation_scope"] = {
        "schema_version": HUMAN_SCOPE_SCHEMA,
        "declared_scope": config.get("HUMAN_EVIDENCE_SCOPE", DEFAULT_HUMAN_SCOPE),
        "fingerprint": scope,
    }
    data["human_attestations"] = human
    _write_private_json(evidence_path, data)
    print(json.dumps({"evidence_updated": True, "checks": checks, "release_version": args.release_version}, sort_keys=True))
    return 0


def plan_release(args: argparse.Namespace) -> int:
    """Inspect a candidate archive and database plan without stopping services."""
    require_root()
    config = load_config(args.config)
    archive = Path(args.archive).resolve()
    checksum_file = Path(args.sha256).resolve()
    digest = verify_checksum(archive, checksum_file)
    previous = get_previous(config)
    if not previous:
        raise ReleaseError("release requires an existing current symlink for preflight planning")
    runner = Path(previous) / ".venv/bin/python"
    if not runner.is_file():
        raise ReleaseError("current release Python environment is unavailable for preflight planning")
    scope = getattr(args, "release_scope", RELEASE_SCOPE_FULL)
    feature_module = getattr(args, "feature_module", "")
    assert_dropins_clear({**config, "RELEASE_SCOPE": scope, "FEATURE_MODULE": feature_module,
                         "REVIEWED_WEB_DROPIN_SHA256": getattr(args, "reviewed_web_dropin_sha256", "")})
    with tempfile.TemporaryDirectory(prefix="advisor24-plan-") as folder:
        extracted = Path(folder) / "source"
        extracted.mkdir(mode=0o750)
        safe_extract(archive, extracted)
        manifest = validate_manifest(extracted, digest, scope=scope, feature_module=feature_module)
        if scope == RELEASE_SCOPE_FULL:
            plan = migration_plan(config, extracted, python=runner)
            delta = source_schema_delta(config, extracted, python=runner)
            if plan.get("changed"):
                raise ReleaseError("an applied migration checksum changed; migration review is required")
            if delta.get("missing") and not plan.get("pending"):
                raise ReleaseError("new source schema requires migration but no reviewed migration is pending")
            approval_material = {
                "version": manifest["version"],
                "pending": plan.get("pending", []),
                "checksums": {name: plan.get("available_checksums", {}).get(name) for name in plan.get("pending", [])},
                "missing": delta.get("missing", {}),
            }
            approval_fingerprint = hashlib.sha256(json.dumps(approval_material, sort_keys=True).encode("utf-8")).hexdigest()
            print(json.dumps({
                "version": manifest["version"],
                "archive_sha256": digest,
                "pending": plan.get("pending", []),
                "checksums": approval_material["checksums"],
                "missing": delta.get("missing", {}),
                "approval_fingerprint": approval_fingerprint,
                "approval_required": bool(plan.get("pending")),
            }, sort_keys=True))
        else:
            # Feature release: no migration plan needed
            validate_feature_environment(config)
            print(json.dumps({
                "version": manifest["version"],
                "archive_sha256": digest,
                "pending": [],
                "checksums": {},
                "missing": {},
                "approval_fingerprint": "",
                "approval_required": False,
            }, sort_keys=True))
    return 0


def _rollback_locked(args: argparse.Namespace, config: dict[str, str]) -> int:
    backup_dir = Path(args.backup).resolve()
    metadata = backup_dir / "release-scope.json"
    if metadata.is_file():
        config = {**config, **json.loads(metadata.read_text())}
    scope = config.get("RELEASE_SCOPE", RELEASE_SCOPE_FULL)
    feature_module = config.get("FEATURE_MODULE", "")
    previous_file = backup_dir / "previous_release"
    previous = previous_file.read_text(encoding="utf-8").strip() if previous_file.is_file() else ""
    if not previous or not Path(previous).is_dir():
        raise ReleaseError("previous release is unavailable; automatic rollback is refused")
    if args.restore_db:
        raise ReleaseError("database restore is intentionally not automatic; restore into an isolated PostgreSQL candidate first")
    current = link_path(config).resolve(strict=True)
    if scope == RELEASE_SCOPE_FULL:
        validate_rollback_schema(config, backup_dir, current)
    assert_legacy_units_stopped(config)
    stop_units(config)
    restore_units(config, backup_dir)
    atomic_switch(config, Path(previous))
    state_path = backup_dir / "runtime-state.json"
    if state_path.is_file():
        restore_runtime({**config, "ROLLBACK_VERIFY": "1"}, json.loads(state_path.read_text()), scope, feature_module)
    else:
        start_and_verify(config, scope=scope, feature_module=feature_module)
    print(f"ROLLBACK OK release={previous} health=verified")
    return 0


def rollback(args: argparse.Namespace) -> int:
    require_root()
    config = load_config(args.config)
    with deployment_lock(config):
        return _rollback_locked(args, config)


def _exchange_controller_directories(active: Path, staged: Path) -> None:
    """Linux renameat2 exchange: one namespace operation for the entire pair."""
    import ctypes
    library = ctypes.CDLL(None, use_errno=True)
    renameat2 = getattr(library, "renameat2", None)
    if renameat2 is None:
        raise ReleaseError("atomic directory exchange is unavailable on this host")
    renameat2.argtypes = (ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint)
    renameat2.restype = ctypes.c_int
    if renameat2(-100, os.fsencode(active), -100, os.fsencode(staged), 2) != 0:
        raise ReleaseError(f"atomic controller exchange failed (errno {ctypes.get_errno()})")


def _controller_hashes(directory: Path) -> dict[str, str | None]:
    return {name: sha256(directory / name) if (directory / name).is_file() else None
            for name in ("release.py", "deployment_preflight.py")}


def controller_upgrade(args: argparse.Namespace) -> int:
    """Bootstrap only the release controller and its matching preflight."""
    require_root()
    config = load_config(args.config)
    tools_dir = Path(config["APP_ROOT"]).resolve() / "tools"
    versions = tools_dir.parent / "controller-versions"
    names = ("release.py", "deployment_preflight.py")
    candidate = args.candidate.resolve(strict=True)
    if not candidate.is_dir() or candidate.is_symlink() or candidate == tools_dir:
        raise ReleaseError("controller candidate must be an independent directory")
    if not tools_dir.is_dir() or tools_dir.is_symlink():
        raise ReleaseError("controller tools directory is missing or unsafe")
    expected = (args.controller_sha256.lower(), args.preflight_sha256.lower())
    if any(not re.fullmatch(r"[0-9a-f]{64}", value) for value in expected):
        raise ReleaseError("both candidate SHA-256 values are required")
    with deployment_lock(config):
        for name, digest in zip(names, expected):
            source = candidate / name
            target = tools_dir / name
            if source.is_symlink() or not source.is_file() or source.stat().st_size > MAX_FILE_BYTES:
                raise ReleaseError(f"candidate {name} is missing or unsafe")
            if target.is_symlink() or (name == "release.py" and not target.is_file()):
                raise ReleaseError(f"installed {name} is missing or unsafe")
            if sha256(source) != digest:
                raise ReleaseError(f"candidate {name} checksum mismatch")
            compile(source.read_bytes(), str(source), "exec")
        old = _controller_hashes(tools_dir)
        new = dict(zip(names, expected))
        if old == new:
            print(json.dumps({"status": "UNCHANGED", "sha256": new}, sort_keys=True))
            return 0
        # Validate the staged pair in isolation, including its feature policy.
        probe = subprocess.run([sys.executable, "-B", str(candidate / "deployment_preflight.py"),
                                "--controller-policy-check"], capture_output=True, text=True, check=False)
        if probe.returncode != 0:
            raise ReleaseError("candidate controller/preflight policy validation failed")
        versions.mkdir(mode=0o700, exist_ok=True)
        if versions.is_symlink() or versions.stat().st_dev != tools_dir.stat().st_dev:
            raise ReleaseError("controller versions must be on the active filesystem")
        staged = Path(tempfile.mkdtemp(prefix="controller-", dir=versions))
        # Build a complete version of tools: every non-controller file is copied
        # unchanged, so the single directory exchange preserves tool paths.
        staged.rmdir()
        shutil.copytree(tools_dir, staged, symlinks=True)
        for name in names:
            shutil.copy2(candidate / name, staged / name)
        if _controller_hashes(staged) != new:
            raise ReleaseError("staged controller pair checksum mismatch")
        backup = staged
        record = {"old_sha256": old, "new_sha256": new, "status": "PREPARED",
                  "created_at": datetime.now(timezone.utc).isoformat()}
        (versions / (staged.name + ".json")).write_text(json.dumps(record, sort_keys=True), encoding="utf-8")
        _exchange_controller_directories(tools_dir, staged)
        # After exchange, staged is the complete previous version. The hashes,
        # not a mutable status flag, determine recovery after a process crash.
        if _controller_hashes(tools_dir) != new or _controller_hashes(backup) != old:
            _exchange_controller_directories(tools_dir, backup)
            raise ReleaseError("controller exchange verification failed; previous pair restored")
        print(json.dumps({"status": "ACTIVE", "backup": str(backup), "sha256": new}, sort_keys=True))
        return 0


def controller_rollback(args: argparse.Namespace) -> int:
    require_root()
    config = load_config(args.config)
    tools_dir = Path(config["APP_ROOT"]).resolve() / "tools"
    versions = tools_dir.parent / "controller-versions"
    backup = args.backup.resolve(strict=True)
    if backup.parent != versions.resolve() or backup.is_symlink():
        raise ReleaseError("controller backup path is outside the configured backup directory")
    with deployment_lock(config):
        record = json.loads((versions / (backup.name + ".json")).read_text(encoding="utf-8"))
        if _controller_hashes(tools_dir) == record["old_sha256"] and _controller_hashes(backup) == record["new_sha256"]:
            print(json.dumps({"status": "UNCHANGED", "sha256": record["old_sha256"]}, sort_keys=True))
            return 0
        if _controller_hashes(backup) != record["old_sha256"] or _controller_hashes(tools_dir) != record["new_sha256"]:
            raise ReleaseError("controller version changed since upgrade; rollback refused")
        _exchange_controller_directories(tools_dir, backup)
        print(json.dumps({"status": "ROLLED_BACK", "sha256": record["old_sha256"]}, sort_keys=True))
        return 0


def controller_self_test() -> int:
    """Local legacy-controller, failure-injection and idempotence rehearsal."""
    from contextlib import nullcontext
    from unittest.mock import patch

    def simulated_exchange(active: Path, staged: Path) -> None:
        temporary = active.parent / "exchange-test-intermediate"
        active.rename(temporary)
        staged.rename(active)
        temporary.rename(staged)

    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        tools = root / "tools"
        candidate = root / "candidate"
        tools.mkdir()
        candidate.mkdir()
        controller_file = Path(__file__).resolve()
        adjacent_preflight = controller_file.with_name("deployment_preflight.py")
        repository_preflight = controller_file.parents[1] / "scripts" / "deployment_preflight.py"
        preflight_file = next((path for path in (adjacent_preflight, repository_preflight)
                               if path.is_file()), None)
        if preflight_file is None:
            raise ReleaseError("controller self-test requires deployment_preflight.py beside release.py or in repository scripts/")
        sources = {"release.py": controller_file,
                   "deployment_preflight.py": preflight_file}
        for name, source in sources.items():
            shutil.copy2(source, candidate / name)
            (tools / name).write_text("legacy " + name, encoding="utf-8")
        config = {"APP_ROOT": str(root), "BACKUP_DIR": str(root / "backups")}
        args = argparse.Namespace(config=root / "release.conf", candidate=candidate,
                                  controller_sha256=sha256(candidate / "release.py"),
                                  preflight_sha256=sha256(candidate / "deployment_preflight.py"))
        old = _controller_hashes(tools)
        with patch.object(sys.modules[__name__], "load_config", return_value=config), \
             patch.object(sys.modules[__name__], "deployment_lock", return_value=nullcontext()):
            with patch.object(sys.modules[__name__], "_exchange_controller_directories",
                              side_effect=ReleaseError("injected exchange failure")):
                try:
                    controller_upgrade(args)
                except ReleaseError:
                    pass
                else:
                    raise AssertionError("injected failure was not observed")
            assert _controller_hashes(tools) == old
            with patch.object(sys.modules[__name__], "_exchange_controller_directories",
                              side_effect=simulated_exchange):
                assert controller_upgrade(args) == 0
                assert controller_upgrade(args) == 0
                versions = root / "controller-versions"
                backup = next(path for path in versions.iterdir()
                              if path.is_dir() and _controller_hashes(path) == old)
                rollback_args = argparse.Namespace(config=args.config, backup=backup)
                assert controller_rollback(rollback_args) == 0
                assert controller_rollback(rollback_args) == 0
                assert _controller_hashes(tools) == old
                (tools / "deployment_preflight.py").unlink()
                legacy_without_preflight = _controller_hashes(tools)
                assert legacy_without_preflight["deployment_preflight.py"] is None
                assert controller_upgrade(args) == 0
                backup = next(path for path in versions.iterdir()
                              if path.is_dir() and _controller_hashes(path) == legacy_without_preflight)
                assert controller_rollback(argparse.Namespace(config=args.config, backup=backup)) == 0
                assert _controller_hashes(tools) == legacy_without_preflight
    print("CONTROLLER SELF-TEST PASS")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("init-storage", "deploy", "rollback", "validate", "plan-release", "evidence-plan", "attest-human", "deploy-job", "job-status", "controller-upgrade", "controller-rollback", "controller-self-test"):
        command = sub.add_parser(name)
        if name not in {"validate", "controller-self-test"}:
            command.add_argument("--config", type=Path, required=True)
        if name in {"deploy", "validate", "plan-release", "deploy-job"}:
            command.add_argument("--archive", type=Path, required=True)
            command.add_argument("--sha256", type=Path, required=True)
        if name in {"deploy", "validate", "plan-release", "deploy-job"}:
            command.add_argument("--release-scope", choices=(RELEASE_SCOPE_FULL, RELEASE_SCOPE_FEATURE), default=RELEASE_SCOPE_FULL)
            command.add_argument("--feature-module", default="")
        if name in {"deploy", "plan-release", "deploy-job"}:
            command.add_argument("--reviewed-web-dropin-sha256", default="")
        if name == "evidence-plan":
            command.add_argument("--release-scope", choices=(RELEASE_SCOPE_FULL, RELEASE_SCOPE_FEATURE), default=RELEASE_SCOPE_FULL)
            command.add_argument("--feature-module", default="")
        if name == "deploy-job":
            command.add_argument("--job-id", required=True)
            command.add_argument("--apply-migrations", action="store_true")
            command.add_argument("--migration-approval", default="")
        elif name == "deploy":
            command.add_argument("--apply-migrations", action="store_true")
            command.add_argument("--migration-approval", default="")
        if name == "job-status":
            command.add_argument("--job-id", required=True)
        if name == "attest-human":
            command.add_argument("--check", dest="checks", action="append", required=True,
                                 choices=("single_worker_and_scheduler", "no_peer_pollers",
                                          "separate_bot_credentials", "postgres_migration_rehearsed",
                                          "bale_csp_verified"))
            command.add_argument("--release-version", required=True)
            command.add_argument("--approval-reference", required=True)
        if name == "rollback":
            command.add_argument("--backup", type=Path, required=True)
            command.add_argument("--restore-db", action="store_true")
        if name == "controller-upgrade":
            command.add_argument("--candidate", type=Path, required=True)
            command.add_argument("--controller-sha256", required=True)
            command.add_argument("--preflight-sha256", required=True)
        if name == "controller-rollback":
            command.add_argument("--backup", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "init-storage":
            return init_storage(load_config(args.config)) or 0
        if args.command == "deploy":
            return deploy(args)
        if args.command == "validate":
            manifest = validate_archive(args.archive, args.sha256, args.release_scope, args.feature_module)
            print(f"RELEASE VALID id={manifest['version']}")
            return 0
        if args.command == "plan-release":
            return plan_release(args)
        if args.command == "evidence-plan":
            return evidence_plan(args)
        if args.command == "attest-human":
            return attest_human(args)
        if args.command == "deploy-job":
            return run_deploy_job(args)
        if args.command == "job-status":
            return show_job_status(args)
        if args.command == "controller-upgrade":
            return controller_upgrade(args)
        if args.command == "controller-rollback":
            return controller_rollback(args)
        if args.command == "controller-self-test":
            return controller_self_test()
        return rollback(args)
    except ReleaseError as exc:
        print(f"RELEASE BLOCKED: {safe_text(exc, 1200)}", file=sys.stderr)
        return 2
    except Exception as exc:
        print(f"RELEASE FAILED: {type(exc).__name__}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

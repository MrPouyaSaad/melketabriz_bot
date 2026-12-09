from __future__ import annotations

import os
from pathlib import Path
from urllib.parse import urlsplit

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")

DATABASE_URL = os.getenv("DATABASE_URL", f"sqlite:///{(BASE_DIR / 'platform.local.db').as_posix()}")
APP_BASE_URL = os.getenv("APP_BASE_URL", "http://127.0.0.1:8080").rstrip("/")
# Mini App links may use a temporary public HTTPS tunnel during local testing
# without changing the panel's canonical URL or redirect behavior.
MINIAPP_BASE_URL = os.getenv("MINIAPP_BASE_URL", APP_BASE_URL).rstrip("/")
APP_SECRET_KEY = os.getenv("APP_SECRET_KEY", "local-development-secret-change-me")
TOKEN_ENCRYPTION_KEY = os.getenv("TOKEN_ENCRYPTION_KEY", "")
AI_CHAT_REPORTER_ENCRYPTION_KEY = os.getenv("AI_CHAT_REPORTER_ENCRYPTION_KEY", "")
AI_CHAT_CONTACT_ENCRYPTION_KEY = os.getenv("AI_CHAT_CONTACT_ENCRYPTION_KEY", "")
AI_CHAT_CONTACT_INDEX_KEY = os.getenv("AI_CHAT_CONTACT_INDEX_KEY", "")
PUBLISHING_DRY_RUN = os.getenv("ADVISOR24_PUBLISHING_DRY_RUN", "0").strip().lower() in {"1", "true", "yes", "on"}
_local_mock_requested = os.getenv("ADVISOR24_LOCAL_MINIAPP_MOCKS", "0").strip().lower() in {"1", "true", "yes", "on"}
_local_hosts = {"127.0.0.1", "localhost", "testserver"}
LOCAL_MINIAPP_MOCKS = (
    _local_mock_requested
    and os.getenv("BOT_ENVIRONMENT", "test").strip().lower() == "test"
    and (urlsplit(APP_BASE_URL).hostname or "") in _local_hosts
    and (urlsplit(MINIAPP_BASE_URL).hostname or "") in _local_hosts
)
SESSION_COOKIE = os.getenv("SESSION_COOKIE", "advisor24_session")
CSRF_COOKIE = os.getenv("CSRF_COOKIE", "advisor24_csrf")
SESSION_TTL_SECONDS = max(60, min(86400, int(os.getenv("SESSION_TTL_SECONDS", "28800"))))
REMEMBER_SESSION_TTL_SECONDS = max(SESSION_TTL_SECONDS + 1, min(30 * 86400, int(os.getenv("REMEMBER_SESSION_TTL_SECONDS", "1209600"))))
WEB_HOST = os.getenv("WEB_HOST", "127.0.0.1")
WEB_PORT = int(os.getenv("WEB_PORT", "8080"))
# Deployments validate schema explicitly; local development keeps its existing
# bootstrap behavior unless the operator disables it.
AUTO_SCHEMA = os.getenv("ADVISOR24_AUTO_SCHEMA", "1").strip().lower() in {"1", "true", "yes", "on"}

_configured_admin_login_path = os.getenv("ADMIN_LOGIN_PATH", "/login").strip()
if (
    not _configured_admin_login_path.startswith("/")
    or _configured_admin_login_path.startswith("//")
    or "?" in _configured_admin_login_path
    or "#" in _configured_admin_login_path
    or _configured_admin_login_path == "/"
):
    ADMIN_LOGIN_PATH = "/login"
else:
    ADMIN_LOGIN_PATH = _configured_admin_login_path.rstrip("/") or "/login"

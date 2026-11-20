from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")

DATABASE_URL = os.getenv("DATABASE_URL", f"sqlite:///{(BASE_DIR / 'platform.local.db').as_posix()}")
APP_BASE_URL = os.getenv("APP_BASE_URL", "http://127.0.0.1:8080").rstrip("/")
APP_SECRET_KEY = os.getenv("APP_SECRET_KEY", "local-development-secret-change-me")
TOKEN_ENCRYPTION_KEY = os.getenv("TOKEN_ENCRYPTION_KEY", "")
SESSION_COOKIE = os.getenv("SESSION_COOKIE", "advisor24_session")
CSRF_COOKIE = os.getenv("CSRF_COOKIE", "advisor24_csrf")
SESSION_TTL_SECONDS = int(os.getenv("SESSION_TTL_SECONDS", "28800"))
WEB_HOST = os.getenv("WEB_HOST", "127.0.0.1")
WEB_PORT = int(os.getenv("WEB_PORT", "8080"))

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

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time

from .settings import APP_SECRET_KEY, TOKEN_ENCRYPTION_KEY


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 240_000)
    return "pbkdf2_sha256$240000$%s$%s" % (
        base64.urlsafe_b64encode(salt).decode(),
        base64.urlsafe_b64encode(digest).decode(),
    )


def verify_password(password: str, encoded: str) -> bool:
    try:
        _, rounds, salt_b64, digest_b64 = encoded.split("$", 3)
        salt = base64.urlsafe_b64decode(salt_b64.encode())
        expected = base64.urlsafe_b64decode(digest_b64.encode())
        actual = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, int(rounds))
        return hmac.compare_digest(actual, expected)
    except (ValueError, TypeError):
        return False


def issue_session(owner_id: int, role: str, ttl: int) -> str:
    payload = {"owner_id": owner_id, "role": role, "exp": int(time.time()) + ttl}
    raw = base64.urlsafe_b64encode(json.dumps(payload, separators=(",", ":")).encode()).decode()
    signature = hmac.new(APP_SECRET_KEY.encode(), raw.encode(), hashlib.sha256).hexdigest()
    return f"{raw}.{signature}"


def read_session(value: str | None) -> dict | None:
    try:
        raw, signature = (value or "").rsplit(".", 1)
        expected = hmac.new(APP_SECRET_KEY.encode(), raw.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(signature, expected):
            return None
        payload = json.loads(base64.urlsafe_b64decode(raw.encode()))
        return payload if int(payload.get("exp", 0)) > int(time.time()) else None
    except (ValueError, TypeError, json.JSONDecodeError):
        return None


def issue_csrf() -> str:
    nonce = secrets.token_urlsafe(32)
    signature = hmac.new(APP_SECRET_KEY.encode(), nonce.encode(), hashlib.sha256).hexdigest()
    return f"{nonce}.{signature}"


def verify_csrf(value: str | None) -> bool:
    try:
        nonce, signature = (value or "").rsplit(".", 1)
        expected = hmac.new(APP_SECRET_KEY.encode(), nonce.encode(), hashlib.sha256).hexdigest()
        return bool(nonce) and hmac.compare_digest(signature, expected)
    except ValueError:
        return False


def _fernet():
    from cryptography.fernet import Fernet

    if not TOKEN_ENCRYPTION_KEY:
        raise RuntimeError("TOKEN_ENCRYPTION_KEY is not configured")
    return Fernet(TOKEN_ENCRYPTION_KEY.encode())


def encrypt_token(token: str) -> str:
    return _fernet().encrypt(token.encode()).decode()


def decrypt_token(ciphertext: str) -> str:
    return _fernet().decrypt(ciphertext.encode()).decode()

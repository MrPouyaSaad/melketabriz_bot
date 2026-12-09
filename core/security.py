from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time

from .settings import APP_SECRET_KEY, TOKEN_ENCRYPTION_KEY, AI_CHAT_REPORTER_ENCRYPTION_KEY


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


def _credential_fingerprint(value: str) -> str:
    return hmac.new(APP_SECRET_KEY.encode(), value.encode(), hashlib.sha256).hexdigest()


def issue_session(owner_id: int, role: str, ttl: int, *, persistent: bool = False, db=None) -> str:
    from datetime import datetime, timedelta, timezone
    from .db import session_scope
    from .models import Owner, PanelSession
    token = "ps1_" + secrets.token_urlsafe(32)
    def create(active_db):
        owner = active_db.get(Owner, owner_id)
        if owner is None or not owner.is_active:
            raise ValueError("account unavailable")
        active_db.add(PanelSession(token_hash=hashlib.sha256(token.encode()).hexdigest(), owner_id=owner_id,
            credential_fingerprint=_credential_fingerprint(owner.password_hash), persistent=persistent,
            expires_at=datetime.now(timezone.utc) + timedelta(seconds=max(1, min(ttl, 30 * 86400)))))
    if db is not None:
        create(db)
    else:
        with session_scope() as active_db:
            create(active_db)
    return token


def read_session(value: str | None) -> dict | None:
    from datetime import datetime, timezone
    from .db import session_scope
    from .models import Owner, PanelSession
    if not value or not value.startswith("ps1_") or len(value) > 100:
        return None
    with session_scope() as db:
        row = db.get(PanelSession, hashlib.sha256(value.encode()).hexdigest())
        if row is None or row.revoked_at:
            return None
        owner = db.get(Owner, row.owner_id)
        end = row.expires_at.replace(tzinfo=timezone.utc) if row.expires_at.tzinfo is None else row.expires_at
        if (end <= datetime.now(timezone.utc) or owner is None or not owner.is_active or
                not hmac.compare_digest(row.credential_fingerprint, _credential_fingerprint(owner.password_hash))):
            row.revoked_at = datetime.now(timezone.utc)
            return None
        return {"owner_id": owner.id, "role": owner.role, "exp": int(end.timestamp()), "persistent": row.persistent}


def revoke_session(value: str | None) -> None:
    from datetime import datetime, timezone
    from .db import session_scope
    from .models import PanelSession
    if value and value.startswith("ps1_") and len(value) <= 100:
        with session_scope() as db:
            row = db.get(PanelSession, hashlib.sha256(value.encode()).hexdigest())
            if row:
                row.revoked_at = datetime.now(timezone.utc)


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


def _ai_chat_reporter_fernet():
    from cryptography.fernet import Fernet
    key = AI_CHAT_REPORTER_ENCRYPTION_KEY.strip()
    if not key:
        # Keep the second reporter independently encrypted without requiring
        # the owner to edit .env: derive a dedicated Fernet key from the app
        # root key and a domain-separated label. The raw app key is never used
        # as the Fernet key and the derived value is never logged or returned.
        derived = hmac.new(
            APP_SECRET_KEY.encode(),
            b"advisor24/ai-chat-reporter-token/v1",
            hashlib.sha256,
        ).digest()
        key = base64.urlsafe_b64encode(derived).decode()
    return Fernet(key.encode())


def encrypt_ai_chat_reporter_token(token: str) -> str:
    return _ai_chat_reporter_fernet().encrypt(token.encode()).decode()


def decrypt_ai_chat_reporter_token(ciphertext: str) -> str:
    return _ai_chat_reporter_fernet().decrypt(ciphertext.encode()).decode()

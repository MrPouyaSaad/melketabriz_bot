"""Internal accounts for the AI Chat CRM panels.

The CRM login is fully owned by this backend: usernames and Argon2id
password hashes live in ``ai_chat_crm_accounts`` and server-side sessions
live in the existing ``ai_chat_crm_auth_sessions`` table. No external
identity provider and no second factor are involved. Bale linking is
handled separately by ``ai_chat.core.ai_chat_crm_bale_link`` and is never part of
the login flow.

Account ``subject`` is stable: ``crm:<id>``. Manager scoping is stored on
the advisor account row (``manager_subject``) so a manager only ever sees
and manages advisors created under that manager. The super-admin is not
scoped and sees every manager and advisor account.
"""
from __future__ import annotations

import hashlib
import re
import secrets
from typing import Any

from sqlalchemy import Column, Integer, MetaData, String, Table, and_, inspect, insert, select, update

from ai_chat.core.ai_chat_crm_auth import (
    EVENT_ACCOUNT_CREATED,
    EVENT_ACCOUNT_DISABLED,
    EVENT_LOGIN_FAILURE,
    EVENT_LOGIN_SUCCESS,
    EVENT_LOGOUT,
    EVENT_ROLE_CHANGED,
    EVENT_SESSION_REVOKED,
    PANELS,
    ROLE_ADVISOR,
    ROLE_MANAGER,
    ROLE_SUPER_ADMIN,
    AuthError,
    AuthRepository,
    _hash,
    _ip_hash,
)

PANEL_ROLE = {
    "manager": ROLE_MANAGER,
    "advisor": ROLE_ADVISOR,
    "superadmin": ROLE_SUPER_ADMIN,
}
ROLE_PANEL = {role: panel for panel, role in PANEL_ROLE.items()}

USERNAME_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{2,63}$")
MIN_PASSWORD_LEN = 10
MAX_PASSWORD_LEN = 128

_metadata = MetaData()
accounts_table = Table(
    "ai_chat_crm_accounts",
    _metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("username", String(64), nullable=False, unique=True, index=True),
    Column("password_hash", String(512), nullable=False, default=""),
    Column("role", String(64), nullable=False, index=True),
    Column("first_name", String(120), nullable=False, default=""),
    Column("last_name", String(120), nullable=False, default=""),
    Column("mobile", String(32), nullable=False, default=""),
    Column("enabled", Integer, nullable=False, default=1),
    Column("must_change_password", Integer, nullable=False, default=0),
    Column("manager_subject", String(255), nullable=False, default="", index=True),
    Column("advisor_id", Integer, index=True),
    Column("created_by_subject", String(255), nullable=False, default=""),
    Column("created_at", Integer, nullable=False),
    Column("updated_at", Integer, nullable=False),
    Column("last_login_at", Integer),
)
ACCOUNT_TABLES = (accounts_table,)

PUBLIC_ACCOUNT_FIELDS = (
    "id", "username", "role", "first_name", "last_name", "mobile", "enabled",
    "must_change_password", "manager_subject", "advisor_id", "created_by_subject",
    "created_at", "updated_at", "last_login_at",
)


def ensure_schema(engine) -> None:
    if engine is None:
        raise AuthError(503, "Service unavailable")
    if not inspect(engine).has_table(accounts_table.name):
        _metadata.create_all(engine, tables=list(ACCOUNT_TABLES), checkfirst=True)


def subject_for(account_id: int) -> str:
    return f"crm:{int(account_id)}"


# ---------------------------------------------------------------------------
# Password hashing (Argon2id)
# ---------------------------------------------------------------------------

def _argon2():
    from argon2 import PasswordHasher
    from argon2.low_level import Type

    return PasswordHasher(time_cost=3, memory_cost=65536, parallelism=2, hash_len=32, salt_len=16, type=Type.ID)


def hash_password(password: str) -> str:
    if not password or len(password) < MIN_PASSWORD_LEN:
        raise AuthError(400, "رمز عبور باید حداقل ۱۰ کاراکتر باشد")
    if len(password) > MAX_PASSWORD_LEN:
        raise AuthError(400, "رمز عبور بیش از حد طولانی است")
    return _argon2().hash(password)


def verify_password(password: str, stored: str) -> bool:
    if not password or not stored:
        return False
    try:
        return bool(_argon2().verify(stored, password))
    except Exception:  # noqa: BLE001 - malformed hash is simply a failed login
        return False


def needs_rehash(stored: str) -> bool:
    try:
        return bool(_argon2().check_needs_rehash(stored))
    except Exception:  # noqa: BLE001
        return False


# Dummy hash verified on unknown/inactive/disabled logins so response timing
# does not reveal whether an account exists.
_DUMMY_HASH: str | None = None


def _dummy_hash() -> str:
    global _DUMMY_HASH
    if _DUMMY_HASH is None:
        _DUMMY_HASH = _argon2().hash(secrets.token_urlsafe(32))
    return _DUMMY_HASH


def generate_password() -> str:
    """Random initial password: 20 chars, mixed classes, no ambiguous glyphs."""
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnpqrstuvwxyz23456789"
    while True:
        pwd = "".join(secrets.choice(alphabet) for _ in range(20))
        if (any(c.isupper() for c in pwd) and any(c.islower() for c in pwd)
                and any(c.isdigit() for c in pwd)):
            return pwd


def normalize_username(username: str) -> str:
    return (username or "").strip().lower()


def validate_username(username: str) -> str:
    user = normalize_username(username)
    if not USERNAME_RE.fullmatch(user):
        raise AuthError(400, "نام کاربری معتبر نیست")
    return user


# ---------------------------------------------------------------------------
# Repository
# ---------------------------------------------------------------------------

class AccountRepository:
    def __init__(self, engine, auth_repository: AuthRepository | None = None):
        self.engine = engine
        self.auth_repository = auth_repository or AuthRepository(engine)

    @staticmethod
    def _public(row) -> dict | None:
        if row is None:
            return None
        out = {k: row[k] for k in PUBLIC_ACCOUNT_FIELDS}
        out["enabled"] = bool(out["enabled"])
        out["must_change_password"] = bool(out["must_change_password"])
        out["roles"] = [out["role"]]
        out["subject"] = subject_for(int(out["id"]))
        return out

    # -- lookups ----------------------------------------------------------
    def get(self, account_id: int) -> dict | None:
        ensure_schema(self.engine)
        with self.engine.begin() as conn:
            row = conn.execute(select(accounts_table).where(
                accounts_table.c.id == int(account_id))).mappings().first()
        return self._public(row)

    def get_by_subject(self, subject: str) -> dict | None:
        ensure_schema(self.engine)
        text = str(subject or "")
        if not text.startswith("crm:"):
            return None
        try:
            account_id = int(text[4:])
        except ValueError:
            return None
        return self.get(account_id)

    def get_by_username(self, username: str) -> dict | None:
        ensure_schema(self.engine)
        with self.engine.begin() as conn:
            row = conn.execute(select(accounts_table).where(
                accounts_table.c.username == normalize_username(username))).mappings().first()
        return self._public(row)

    def get_by_username_auth(self, username: str) -> dict | None:
        """Full row incl. hash, for login verification only. Never returned."""
        ensure_schema(self.engine)
        with self.engine.begin() as conn:
            row = conn.execute(select(accounts_table).where(
                accounts_table.c.username == normalize_username(username))).mappings().first()
        return dict(row) if row else None

    def get_by_advisor_id(self, advisor_id: int) -> dict | None:
        ensure_schema(self.engine)
        with self.engine.begin() as conn:
            row = conn.execute(select(accounts_table).where(
                accounts_table.c.advisor_id == int(advisor_id))).mappings().first()
        return self._public(row)

    def username_exists(self, username: str) -> bool:
        return self.get_by_username(username) is not None

    # -- creation ---------------------------------------------------------
    def create(self, *, username: str, password_hash: str, role: str,
               first_name: str = "", last_name: str = "", mobile: str = "",
               manager_subject: str = "", advisor_id: int | None = None,
               created_by_subject: str = "", must_change_password: bool = False,
               now: int) -> dict:
        if role not in ROLE_PANEL:
            raise AuthError(400, "invalid role")
        ensure_schema(self.engine)
        with self.engine.begin() as conn:
            conn.execute(insert(accounts_table).values(
                username=normalize_username(username),
                password_hash=password_hash,
                role=role,
                first_name=str(first_name or "")[:120],
                last_name=str(last_name or "")[:120],
                mobile=str(mobile or "")[:32],
                enabled=1,
                must_change_password=1 if must_change_password else 0,
                manager_subject=str(manager_subject or ""),
                advisor_id=int(advisor_id) if advisor_id else None,
                created_by_subject=str(created_by_subject or ""),
                created_at=int(now),
                updated_at=int(now),
            ))
            row = conn.execute(select(accounts_table).where(
                accounts_table.c.username == normalize_username(username))).mappings().first()
        return self._public(row)  # type: ignore[return-value]

    def create_with_password(self, *, username: str, password: str, role: str,
                             now: int, **kw) -> tuple[dict, str]:
        plain = password or generate_password()
        account = self.create(username=username, password_hash=hash_password(plain),
                              role=role, now=now, **kw)
        return account, plain

    # -- updates ----------------------------------------------------------
    def update_profile(self, account_id: int, values: dict, now: int) -> dict | None:
        allowed = {"first_name", "last_name", "mobile", "username", "manager_subject"}
        clean = {k: v for k, v in values.items() if k in allowed}
        if "first_name" in clean:
            clean["first_name"] = str(clean["first_name"] or "")[:120]
        if "last_name" in clean:
            clean["last_name"] = str(clean["last_name"] or "")[:120]
        if "mobile" in clean:
            clean["mobile"] = str(clean["mobile"] or "")[:32]
        if "username" in clean:
            clean["username"] = validate_username(str(clean["username"]))
            clash = self.get_by_username(clean["username"])
            if clash and int(clash["id"]) != int(account_id):
                raise AuthError(409, "username already exists")
        if not clean:
            return self.get(account_id)
        ensure_schema(self.engine)
        clean["updated_at"] = int(now)
        with self.engine.begin() as conn:
            conn.execute(update(accounts_table).where(
                accounts_table.c.id == int(account_id)).values(**clean))
        return self.get(account_id)

    def set_enabled(self, account_id: int, enabled: bool, now: int,
                    reason: str = "account_disabled") -> dict | None:
        ensure_schema(self.engine)
        with self.engine.begin() as conn:
            conn.execute(update(accounts_table).where(
                accounts_table.c.id == int(account_id)).values(
                    enabled=1 if enabled else 0, updated_at=int(now)))
        if not enabled:
            self.auth_repository.revoke_subject_sessions(
                subject_for(int(account_id)), reason, int(now))
        return self.get(account_id)

    @staticmethod
    def sync_advisor_activation(conn, account_id: int, now: int) -> int:
        """Local sign-in replaces the legacy invitation only after password setup."""
        from .ai_chat_crm_advisors import advisors_table
        a = accounts_table.c
        eligible = select(a.advisor_id).where(
            a.id == account_id, a.enabled == 1, a.role == ROLE_ADVISOR,
            a.must_change_password == 0, a.last_login_at.is_not(None),
            a.advisor_id.is_not(None))
        if conn.scalar(eligible) is None:
            return 0
        result = conn.execute(update(advisors_table).where(
            advisors_table.c.id.in_(eligible),
            advisors_table.c.keycloak_subject == subject_for(account_id),
            advisors_table.c.status == "pending_activation",
        ).values(status="active", invite_token_hash="", invite_expires_at=0,
                 updated_at=int(now)))
        return result.rowcount

    def set_password(self, account_id: int, password: str, now: int, *,
                     must_change: bool = False) -> None:
        ensure_schema(self.engine)
        with self.engine.begin() as conn:
            conn.execute(update(accounts_table).where(
                accounts_table.c.id == int(account_id)).values(
                    password_hash=hash_password(password),
                    must_change_password=1 if must_change else 0,
                    updated_at=int(now)))
            if not must_change:
                self.sync_advisor_activation(conn, account_id, now)

    def set_role(self, account_id: int, role: str, now: int) -> dict | None:
        if role not in ROLE_PANEL:
            raise AuthError(400, "invalid role")
        ensure_schema(self.engine)
        with self.engine.begin() as conn:
            conn.execute(update(accounts_table).where(
                accounts_table.c.id == int(account_id)).values(
                    role=role, updated_at=int(now)))
        self.auth_repository.revoke_subject_sessions(
            subject_for(int(account_id)), "role_changed", int(now))
        return self.get(account_id)

    def set_advisor_link(self, account_id: int, advisor_id: int, now: int) -> None:
        ensure_schema(self.engine)
        with self.engine.begin() as conn:
            conn.execute(update(accounts_table).where(
                accounts_table.c.id == int(account_id)).values(
                    advisor_id=int(advisor_id), updated_at=int(now)))

    def touch_login(self, account_id: int, now: int) -> None:
        ensure_schema(self.engine)
        with self.engine.begin() as conn:
            conn.execute(update(accounts_table).where(
                accounts_table.c.id == int(account_id)).values(last_login_at=int(now)))
            self.sync_advisor_activation(conn, account_id, now)

    # -- listing (scoped) ---------------------------------------------------
    def list_accounts(self, *, role: str | None = None, manager_subject: str | None = None,
                      query: str = "") -> list[dict]:
        ensure_schema(self.engine)
        stmt = select(accounts_table).order_by(accounts_table.c.id.desc())
        if role:
            stmt = stmt.where(accounts_table.c.role == role)
        if manager_subject is not None:
            stmt = stmt.where(accounts_table.c.manager_subject == manager_subject)
        with self.engine.begin() as conn:
            rows = conn.execute(stmt).mappings().all()
        out = [self._public(r) for r in rows]
        q = (query or "").strip().lower()
        if q:
            out = [a for a in out if a and q in " ".join(
                str(a.get(k, "")) for k in ("first_name", "last_name", "username", "mobile")).lower()]
        return [a for a in out if a]


# ---------------------------------------------------------------------------
# Authentication service (username + password, this panel only)
# ---------------------------------------------------------------------------

class InternalAuthService:
    """Panel login service backed by internal accounts.

    ``allowed_origins`` drives the CSRF origin check. Sessions are stored
    server-side in ``ai_chat_crm_auth_sessions`` with hashed tokens only.
    """

    def __init__(self, panel: str, accounts: AccountRepository,
                 repository: AuthRepository, *,
                 allowed_origins: tuple[str, ...] = (),
                 clock=None, session_ttl: int | None = None,
                 idle_ttl: int | None = None):
        import time as _time

        self.panel = panel
        self.definition = PANELS[panel]
        self.accounts = accounts
        self.repository = repository
        self.allowed_origins = tuple(allowed_origins)
        self.clock = clock or _time.time
        from ai_chat.core.ai_chat_crm_auth import SESSION_TTL_SECONDS, SESSION_IDLE_SECONDS

        self.session_ttl = SESSION_TTL_SECONDS if session_ttl is None else int(session_ttl)
        self.idle_ttl = SESSION_IDLE_SECONDS if idle_ttl is None else int(idle_ttl)

    # -- audit --------------------------------------------------------------
    def audit(self, event: str, outcome: str, **kwargs: Any) -> None:
        try:
            kwargs.setdefault("panel", self.panel)
            self.repository.record_audit(event=event, outcome=outcome, **kwargs)
        except Exception:  # noqa: BLE001 - login must not fail on audit writes
            pass

    # -- login --------------------------------------------------------------
    def login(self, username: str, password: str, *, ip: str | None = None,
              correlation_id: str | None = None,
              existing_session_token: str | None = None) -> dict:
        now = int(self.clock())
        if self.repository.login_blocked(self.panel, ip, now=now):
            self.audit(EVENT_LOGIN_FAILURE, "blocked", ip=ip,
                       correlation_id=correlation_id, detail={"reason": "login_throttled"})
            raise AuthError(429, "تلاش‌های ورود بیش از حد مجاز است؛ کمی صبر کنید")
        user = normalize_username(username)
        row = self.accounts.get_by_username_auth(user)
        ok = False
        if row is not None and int(row.get("enabled") or 0) == 1 and row.get("role") == PANEL_ROLE[self.panel]:
            ok = verify_password(password or "", str(row.get("password_hash") or ""))
        else:
            verify_password(password or "", _dummy_hash())
        if not ok:
            self.repository.record_login_failure(self.panel, ip, now=now)
            self.audit(EVENT_LOGIN_FAILURE, "denied", username=user, ip=ip,
                       correlation_id=correlation_id, detail={"reason": "invalid_credentials"})
            raise AuthError(401, "نام کاربری یا رمز عبور نادرست است")
        subject = subject_for(int(row["id"]))
        if existing_session_token:
            old = self.repository.get_session(_hash(existing_session_token))
            if old and old["panel"] == self.panel and old["revoked_at"] is None:
                self.repository.revoke_session(old["session_hash"], "replaced_by_new_login", now)
        self.accounts.touch_login(int(row["id"]), now)
        if needs_rehash(str(row.get("password_hash") or "")):
            try:
                self.accounts.set_password(int(row["id"]), password, now,
                                           must_change=bool(row.get("must_change_password")))
            except Exception:  # noqa: BLE001 - rehash is best-effort
                pass
        raw_session = secrets.token_urlsafe(48)
        csrf_token = secrets.token_urlsafe(32)
        session_hash = _hash(raw_session)
        expires_at = now + self.session_ttl
        idle_expires_at = min(now + self.idle_ttl, expires_at)
        self.repository.create_session({
            "session_hash": session_hash,
            "panel": self.panel,
            "subject": subject,
            "username": user,
            "role": PANEL_ROLE[self.panel],
            "issuer": "internal",
            "client_id": f"ai-chat-crm-{self.panel}",
            "created_at": now,
            "last_seen_at": now,
            "idle_expires_at": idle_expires_at,
            "expires_at": expires_at,
            "revoked_at": None,
            "revoke_reason": None,
            "csrf_hash": _hash(csrf_token),
            "access_token_ciphertext": "",
            "refresh_token_ciphertext": "",
            "id_token_ciphertext": None,
        })
        self.repository.clear_login_failures(self.panel, ip)
        self.audit(EVENT_LOGIN_SUCCESS, "success", subject=subject, username=user,
                   role=PANEL_ROLE[self.panel], ip=ip,
                   correlation_id=correlation_id, detail={"panel": self.panel, "auth": "internal"})
        return {"session_token": raw_session, "csrf_token": csrf_token,
                "must_change_password": bool(row.get("must_change_password")),
                "username": user, "subject": subject}

    # -- session ------------------------------------------------------------
    def authenticate(self, session_token: str | None, *, ip: str | None = None,
                     correlation_id: str | None = None):
        from ai_chat.core.ai_chat_crm_auth import SessionContext

        if not session_token or len(session_token) > 200:
            return None
        now = int(self.clock())
        session_hash = _hash(session_token)
        row = self.repository.get_session(session_hash)
        if row is None:
            return None
        valid = (
            row["panel"] == self.panel
            and row["issuer"] == "internal"
            and row["client_id"] == f"ai-chat-crm-{self.panel}"
            and row["role"] == PANEL_ROLE[self.panel]
            and row["revoked_at"] is None
            and int(row["expires_at"]) > now
            and int(row["idle_expires_at"]) > now
        )
        if not valid:
            if row["revoked_at"] is None:
                self.repository.revoke_session(session_hash, "session_expired_or_mismatch", now)
            return None
        account = self.accounts.get_by_subject(str(row["subject"]))
        if account is None or not account["enabled"] or account["role"] != PANEL_ROLE[self.panel]:
            self.repository.revoke_session(session_hash, "account_inactive", now)
            return None
        idle_expires_at = min(now + self.idle_ttl, int(row["expires_at"]))
        self.repository.update_session(
            session_hash, {"last_seen_at": now, "idle_expires_at": idle_expires_at})
        return SessionContext(
            session_hash=session_hash, panel=self.panel, subject=str(row["subject"]),
            username=str(account["username"]), role=str(account["role"]),
            expires_at=int(row["expires_at"]), idle_expires_at=idle_expires_at)

    def verify_csrf(self, context, *, header_token: str | None, cookie_token: str | None,
                    origin: str | None = None, sec_fetch_site: str | None = None) -> None:
        if sec_fetch_site and sec_fetch_site.strip().lower() == "cross-site":
            raise AuthError(403, "invalid csrf token")
        if origin:
            normalized = origin.strip().rstrip("/")
            if normalized not in self.allowed_origins and not (
                normalized.startswith("http://localhost")
                or normalized.startswith("http://127.0.0.1")
            ):
                raise AuthError(403, "origin not allowed")
        if not header_token or not cookie_token or not secrets.compare_digest(header_token, cookie_token):
            raise AuthError(403, "invalid csrf token")
        row = self.repository.get_session(context.session_hash)
        if not row or row["revoked_at"] is not None:
            raise AuthError(401, "authentication required")
        if not secrets.compare_digest(_hash(header_token), row["csrf_hash"]):
            raise AuthError(403, "invalid csrf token")

    def logout(self, context, *, ip: str | None = None, correlation_id: str | None = None) -> None:
        now = int(self.clock())
        self.repository.revoke_session(context.session_hash, "logout", now)
        self.audit(EVENT_LOGOUT, "success", subject=context.subject,
                   username=context.username, role=context.role, ip=ip,
                   correlation_id=correlation_id, detail={"panel": self.panel})

    def revoke_subject_sessions(self, subject: str, *, reason: str,
                                actor_subject: str | None = None, ip: str | None = None,
                                correlation_id: str | None = None) -> int:
        now = int(self.clock())
        count = self.repository.revoke_subject_sessions(subject, reason, now)
        self.audit(EVENT_SESSION_REVOKED, "success", subject=subject,
                   actor_subject=actor_subject, ip=ip,
                   correlation_id=correlation_id, detail={"reason": reason, "revoked_count": count})
        return count

    def change_password(self, context, current_password: str, new_password: str, *,
                        ip: str | None = None, correlation_id: str | None = None) -> None:
        account_id = int(str(context.subject).split(":", 1)[1])
        row = self.accounts.get_by_username_auth(context.username)
        if row is None or int(row["id"]) != account_id:
            raise AuthError(401, "نام کاربری یا رمز عبور نادرست است")
        if not verify_password(current_password or "", str(row.get("password_hash") or "")):
            raise AuthError(401, "رمز عبور فعلی نادرست است")
        self.accounts.set_password(account_id, new_password, int(self.clock()),
                                   must_change=False)
        self.audit(EVENT_ROLE_CHANGED, "success", subject=context.subject,
                   username=context.username, role=context.role, ip=ip,
                   correlation_id=correlation_id, detail={"action": "password_changed"})


# ---------------------------------------------------------------------------
# Bootstrap of the initial super-admin (server-side script only)
# ---------------------------------------------------------------------------

def ensure_superadmin(engine, *, username: str, password: str, now: int) -> tuple[dict, bool]:
    """Create the initial CRM super-admin when no such account exists.

    Returns (account, created). Existing account is left untouched.
    """
    repo = AccountRepository(engine)
    ensure_schema(engine)
    existing = repo.get_by_username(username)
    if existing is not None:
        return existing, False
    account, _plain = repo.create_with_password(
        username=normalize_username(username), password=password,
        role=ROLE_SUPER_ADMIN, now=now, must_change_password=True)
    return account, True


def revoke_all_sessions(engine, now: int, reason: str = "auth_switch") -> int:
    auth = AuthRepository(engine)
    ensure_schema(engine)
    from ai_chat.core.ai_chat_crm_auth import sessions_table

    from sqlalchemy import update as _upd

    with engine.begin() as conn:
        result = conn.execute(_upd(sessions_table).where(
            sessions_table.c.revoked_at.is_(None)).values(
                revoked_at=int(now), revoke_reason=reason))
        return int(result.rowcount or 0)


__all__ = [
    "PANEL_ROLE", "ROLE_PANEL", "USERNAME_RE", "MIN_PASSWORD_LEN",
    "accounts_table", "ACCOUNT_TABLES", "PUBLIC_ACCOUNT_FIELDS",
    "ensure_schema", "subject_for", "hash_password", "verify_password",
    "needs_rehash", "generate_password", "normalize_username", "validate_username",
    "AccountRepository", "InternalAuthService", "ensure_superadmin",
    "revoke_all_sessions",
]

"""Fail-closed runtime policy and lifetime locks; no schema or token storage."""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import os
import re
import signal
import tempfile
import time
from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.pool import NullPool


class RuntimeGuardError(RuntimeError):
    pass


REGISTRY_UNAVAILABLE_GRACE_SECONDS = 300


def _monotonic() -> float:
    return time.monotonic()


def runtime_environment() -> str:
    value = os.getenv("BOT_ENVIRONMENT", "").strip().lower()
    if value not in {"production", "staging", "test"}:
        raise RuntimeGuardError("BOT_ENVIRONMENT must explicitly be production, staging or test")
    if value != "production" and os.getenv("ADVISOR24_PUBLISHING_DRY_RUN", "").strip().lower() not in {"1", "true", "yes", "on"}:
        raise RuntimeGuardError("staging/test requires ADVISOR24_PUBLISHING_DRY_RUN=true")
    return value


def check_bot_policy(bot_id: str, environment: str | None = None) -> None:
    deployment = runtime_environment()
    if not re.fullmatch(r"[A-Za-z0-9_-]+", bot_id):
        raise RuntimeGuardError("invalid runtime bot id")
    allowed = {item.strip() for item in os.getenv("BOT_RUNTIME_ALLOWED_IDS", "").split(",") if item.strip()}
    disabled = {item.strip() for item in os.getenv("BOT_RUNTIME_DISABLED_IDS", "").split(",") if item.strip()}
    if bot_id in disabled or (deployment != "production" and bot_id not in allowed) or (allowed and bot_id not in allowed):
        raise RuntimeGuardError("bot is not approved for this deployment")
    if environment is not None:
        expected = {"production"} if deployment == "production" else {"test", "staging"}
        if environment not in expected:
            raise RuntimeGuardError("tenant environment does not match deployment")


def validate_runtime_database() -> None:
    from . import db

    if runtime_environment() in {"production", "staging"} and db.AUTO_SCHEMA:
        raise RuntimeGuardError("deployed runtimes require ADVISOR24_AUTO_SCHEMA=0")
    db.init_db()


def validate_registered_poller(bot_id: str, token: str) -> None:
    """Bind a manual or supervised poller to its actual registry credentials.

    Caller environment labels cannot substitute for the persisted tenant
    environment. Neither credentials nor decrypt/DB exception details escape.
    The caller must validate schema before using this read-only registry check.
    """
    from sqlalchemy import select
    from .db import session_scope
    from .models import Tenant
    from .security import decrypt_token

    check_bot_policy(bot_id)
    try:
        with session_scope() as db:
            tenant = db.scalar(select(Tenant).where(Tenant.bot_id == bot_id))
            if tenant is None:
                raise RuntimeGuardError("runtime bot is not registered")
            check_bot_policy(tenant.bot_id, tenant.environment)
            claimed = os.getenv("BOT_TENANT_ENVIRONMENT", "").strip()
            if claimed and claimed != tenant.environment:
                raise RuntimeGuardError("runtime environment label differs from registered tenant")
            if not tenant.token_ciphertext:
                raise RuntimeGuardError("registered runtime token is unavailable")
            registered = decrypt_token(tenant.token_ciphertext)
            if not registered or not token or not hmac.compare_digest(registered.encode("utf-8"), token.encode("utf-8")):
                raise RuntimeGuardError("runtime token does not match registered tenant")
    except RuntimeGuardError:
        raise
    except Exception:
        raise RuntimeGuardError("runtime registry credential validation failed") from None


def token_fingerprint(token: str) -> str:
    if not token or not token.strip():
        raise RuntimeGuardError("bot token is required")
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class LifetimeLock:
    """Postgres session advisory lock or host-local OS lock for SQLite.

    The dedicated NullPool connection never reconnects or returns a locked
    session to a pool. All hosts must use the same PostgreSQL database (direct
    or session pooling, never PgBouncer transaction pooling).
    """

    def __init__(self, engine, resource: str):
        self.engine = engine
        self.resource = resource
        self.connection = None
        self.lock_engine = None
        self.handle = None
        self.key = int.from_bytes(hashlib.sha256(resource.encode()).digest()[:8], "big", signed=True)

    def acquire(self) -> bool:
        if self.connection is not None or self.handle is not None:
            raise RuntimeGuardError("lock already acquired")
        try:
            if self.engine.dialect.name == "postgresql":
                self.lock_engine = create_engine(self.engine.url, poolclass=NullPool)
                self.connection = self.lock_engine.raw_connection()
                cursor = self.connection.cursor()
                try:
                    cursor.execute("SELECT pg_try_advisory_lock(%s)", (self.key,))
                    acquired = bool(cursor.fetchone()[0])
                    self.connection.commit()
                finally:
                    cursor.close()
                if not acquired:
                    self.release()
                return acquired
            if self.engine.dialect.name != "sqlite":
                raise RuntimeGuardError("unsupported runtime lock database")
            if not self.engine.url.database or self.engine.url.database == ":memory:":
                raise RuntimeGuardError("runtime requires a persistent database")
            root = Path(os.getenv("BOT_RUNTIME_LOCK_DIR", str(Path(tempfile.gettempdir()) / "advisor24-runtime-locks")))
            root.mkdir(parents=True, exist_ok=True)
            digest = hashlib.sha256(self.resource.encode()).hexdigest()
            self.handle = (root / (digest + ".lock")).open("a+b")
            self.handle.seek(0, 2)
            if self.handle.tell() == 0:
                self.handle.write(b"0")
                self.handle.flush()
            self.handle.seek(0)
            try:
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(self.handle.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(self.handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                self.handle.close()
                self.handle = None
                return False
            return True
        except Exception:
            self.release()
            raise RuntimeGuardError("runtime ownership lock unavailable") from None

    def assert_owned(self) -> None:
        if self.handle is not None and not self.handle.closed:
            return
        if self.connection is None:
            raise RuntimeGuardError("runtime ownership lock lost")
        try:
            cursor = self.connection.cursor()
            try:
                cursor.execute("SELECT 1")
                cursor.fetchone()
                self.connection.commit()
            finally:
                cursor.close()
        except Exception:
            raise RuntimeGuardError("runtime ownership connection lost") from None

    def release(self) -> None:
        if self.connection is not None:
            # Closing a NullPool DBAPI session releases all advisory locks.
            try:
                self.connection.close()
            finally:
                self.connection = None
        if self.lock_engine is not None:
            self.lock_engine.dispose()
            self.lock_engine = None
        if self.handle is not None:
            self.handle.close()
            self.handle = None


def poller_lock(engine, token: str) -> LifetimeLock:
    # Deliberately exclude tenant/environment: aliases of one token must collide.
    return LifetimeLock(engine, "advisor24:poller:" + token_fingerprint(token))


def supervisor_lock(engine) -> LifetimeLock:
    resource = "advisor24:supervisor"
    if engine.dialect.name == "sqlite":
        resource += ":" + str(Path(engine.url.database or "").resolve())
    return LifetimeLock(engine, resource)


async def watch_ownership(lock: LifetimeLock) -> None:
    while True:
        lock.assert_owned()
        await asyncio.sleep(1)


async def watch_registered_credential(bot_id: str, token: str, interval: float = 30) -> None:
    """Stop a poller after its registry token changes; retry transient reads."""
    failures = 0
    unavailable_since = None
    while True:
        await asyncio.sleep(interval)
        try:
            await asyncio.to_thread(validate_registered_poller, bot_id, token)
            failures = 0
            unavailable_since = None
        except RuntimeGuardError as exc:
            # Database outages and temporary decrypt/read failures are not
            # evidence of rotation. Keep the current poller and retry with a
            # bounded backoff; explicit registry mismatch/state changes remain
            # terminal so the supervisor can relaunch from current credentials.
            if str(exc) != "runtime registry credential validation failed":
                raise
            if unavailable_since is None:
                unavailable_since = _monotonic()
            failures += 1
            if _monotonic() - unavailable_since >= REGISTRY_UNAVAILABLE_GRACE_SECONDS:
                raise RuntimeGuardError("runtime registry unavailable beyond grace period") from None
            await asyncio.sleep(min(60, 2 ** min(failures, 6)))


def install_stop_signals(stop: asyncio.Event):
    """Return a restorer, including the Windows signal.signal fallback."""
    loop = asyncio.get_running_loop()
    previous = {}
    for sig in (signal.SIGINT, signal.SIGTERM):
        previous[sig] = signal.getsignal(sig)
        try:
            loop.add_signal_handler(sig, stop.set)
        except NotImplementedError:
            signal.signal(sig, lambda *_: loop.call_soon_threadsafe(stop.set))

    def restore():
        for sig, handler in previous.items():
            try:
                loop.remove_signal_handler(sig)
            except NotImplementedError:
                pass
            signal.signal(sig, handler)
    return restore

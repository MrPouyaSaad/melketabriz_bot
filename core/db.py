from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from threading import RLock
import time

from sqlalchemy import create_engine, event, inspect
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from .settings import AUTO_SCHEMA, DATABASE_URL
from .latency_diagnostics import observe_db_session, stage as latency_stage


class Base(DeclarativeBase):
    pass


connect_args = {"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {}
engine = create_engine(DATABASE_URL, connect_args=connect_args, pool_pre_ping=True)
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)

_SQL_COUNTER: ContextVar[dict[str, float | int] | None] = ContextVar("advisor24_sql_counter", default=None)


@event.listens_for(engine, "before_cursor_execute")
def _count_sql_before_cursor_execute(_conn, _cursor, _statement, _parameters, context, _executemany):
    counter = _SQL_COUNTER.get()
    if counter is not None:
        counter["count"] += 1
        context._advisor24_sql_started = time.perf_counter()


@event.listens_for(engine, "after_cursor_execute")
def _count_sql_after_cursor_execute(_conn, _cursor, _statement, _parameters, context, _executemany):
    counter = _SQL_COUNTER.get()
    started = getattr(context, "_advisor24_sql_started", None)
    if counter is not None and started is not None:
        counter["elapsed_ms"] += (time.perf_counter() - started) * 1000

_SCHEMA_LOCK = RLock()
_VALIDATED_KEY: tuple[object, ...] | None = None


def _schema_key() -> tuple[object, ...]:
    """Identify the exact in-process engine/configuration being validated."""
    return (
        id(engine),
        engine.dialect.name,
        engine.url.render_as_string(hide_password=True),
        bool(AUTO_SCHEMA),
    )


def _init_db_unlocked() -> None:
    from . import models  # noqa: F401
    from . import golden_models  # noqa: F401

    if not AUTO_SCHEMA:
        validate_schema()
        return
    Base.metadata.create_all(engine)
    from .tenant_dimensions import ensure_tenant_columns

    ensure_tenant_columns()


def init_db() -> None:
    """Run the strict schema gate for startup, migrations and explicit tests.

    This function intentionally does not use the request fast path. A direct
    call is an explicit request to re-check the current database, so a prior
    successful request guard can never hide a newly invalid schema.
    """
    global _VALIDATED_KEY
    with _SCHEMA_LOCK:
        _VALIDATED_KEY = None
        _init_db_unlocked()
        _VALIDATED_KEY = _schema_key()


def ensure_db_ready() -> None:
    """Ensure this process/engine/config has passed the schema gate once.

    Ordinary request paths use this instead of ``init_db``. The first caller
    performs the same strict validation (or local bootstrap when explicitly
    enabled); later callers only acquire a cheap in-process read of the guard.
    ``init_db`` remains available for explicit revalidation after migrations or
    test-fixture DDL. A replaced engine or changed database/config key cannot
    reuse the old result.
    """
    global _VALIDATED_KEY
    with latency_stage("db.ensure_ready"):
        key = _schema_key()
        if _VALIDATED_KEY == key:
            return
        with _SCHEMA_LOCK:
            if _VALIDATED_KEY == key:
                return
            _init_db_unlocked()
            _VALIDATED_KEY = key


def reset_schema_validation() -> None:
    """Invalidate the request guard after externally-managed fixture/migration DDL."""
    global _VALIDATED_KEY
    with _SCHEMA_LOCK:
        _VALIDATED_KEY = None


def validate_schema() -> None:
    """Read-only deployment gate, never perform DDL during service startup."""
    inspector = inspect(engine)
    missing = []
    for table in Base.metadata.sorted_tables:
        if not inspector.has_table(table.name):
            missing.append(table.name)
            continue
        present = {column["name"] for column in inspector.get_columns(table.name)}
        missing.extend(f"{table.name}.{column.name}" for column in table.columns if column.name not in present)
    if missing:
        raise RuntimeError("Database migration required (no schema changes made): " + ", ".join(missing))


@contextmanager
def session_scope() -> Session:
    diagnostics = latency_stage_enabled()
    started = time.perf_counter() if diagnostics else 0.0
    cpu_started = time.process_time() if diagnostics else 0.0
    counter = {"count": 0, "elapsed_ms": 0.0} if diagnostics else None
    token = _SQL_COUNTER.set(counter) if counter is not None else None
    session = SessionLocal()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
        if token is not None:
            _SQL_COUNTER.reset(token)
        if diagnostics and counter is not None:
            observe_db_session(
                (time.perf_counter() - started) * 1000,
                sql_count=int(counter["count"]),
                sql_ms=float(counter["elapsed_ms"]),
                cpu_ms=(time.process_time() - cpu_started) * 1000,
            )


def latency_stage_enabled() -> bool:
    """Avoid SQL event bookkeeping unless diagnostics are explicitly enabled."""
    from .latency_diagnostics import enabled

    return enabled()

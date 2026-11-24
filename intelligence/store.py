"""Explicit analytics sessions and a strictly bounded, independent pool."""
from contextlib import contextmanager
from dataclasses import dataclass
import json
import hashlib

from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import sessionmaker

from .models import Base, Budget, Slot


def encode(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def digest(value):
    return hashlib.sha256(encode(value).encode()).hexdigest()


@dataclass(frozen=True)
class Limits:
    capacity: int = 1000
    slots: int = 2
    batch: int = 100
    per_tenant: int = 200
    deadline_seconds: float = 20
    lease_seconds: float = 35
    request_interval: float = 1
    max_payload_bytes: int = 524288
    max_snapshots_per_ad: int = 500
    max_ads_per_scope: int = 10000
    max_snapshots_per_scope: int = 100000
    memory_mb: int = 384

    def __post_init__(self):
        if not (1 <= self.capacity <= 10000 and 1 <= self.slots <= 4 and 1 <= self.batch <= 100
                and 1 <= self.per_tenant <= self.capacity and .1 <= self.deadline_seconds <= 120
                and self.lease_seconds > self.deadline_seconds + 2 and self.request_interval >= .001
                and 1024 <= self.max_payload_bytes <= 1048576 and 1 <= self.max_snapshots_per_ad <= 10000
                and 1 <= self.max_ads_per_scope <= 100000 and 1 <= self.max_snapshots_per_scope <= 1000000
                and 128 <= self.memory_mb <= 2048):
            raise ValueError("بودجه منابع تحلیل نامعتبر است")


class Store:
    def __init__(self, url, limits=None):
        self.limits = limits or Limits()
        sqlite = url.startswith("sqlite")
        self.engine = create_engine(url, pool_size=1, max_overflow=0, pool_timeout=2,
            pool_pre_ping=True, pool_recycle=300,
            connect_args={"check_same_thread":False, "timeout":2} if sqlite else
                         {"connect_timeout":3, "options":"-c statement_timeout=3000 -c lock_timeout=1500"})
        if sqlite:
            @event.listens_for(self.engine, "connect")
            def foreign_keys(connection, _):
                connection.execute("PRAGMA foreign_keys=ON")
        self.factory = sessionmaker(self.engine, expire_on_commit=False)

    @contextmanager
    def session(self):
        with self.factory() as db:
            with db.begin():
                yield db

    def migrate(self):
        Base.metadata.create_all(self.engine)
        # Run migration once before starting workers, not in bot/web startup.
        with self.session() as db:
            if db.get(Budget,1) is None:
                db.add(Budget(id=1,outstanding=0,capacity=self.limits.capacity))
            for identifier in range(1,self.limits.slots+1):
                if db.get(Slot,identifier) is None: db.add(Slot(id=identifier))

    def close(self):
        self.engine.dispose()

"""Offline regression tests for the per-process schema-readiness guard."""
from __future__ import annotations

import os
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
temporary = tempfile.TemporaryDirectory(prefix="advisor24-schema-guard-")
os.environ.update(
    DATABASE_URL=f"sqlite:///{(Path(temporary.name) / 'schema.sqlite').as_posix()}",
    ADVISOR24_AUTO_SCHEMA="0",
)

from sqlalchemy import create_engine, event, text

from core import db, golden_models, models  # noqa: F401


def main() -> None:
    db.Base.metadata.create_all(db.engine)
    db.reset_schema_validation()
    count = [0]

    def counted(*_args):
        count[0] += 1

    event.listen(db.engine, "before_cursor_execute", counted)
    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(lambda _: db.ensure_db_ready(), range(8)))
    assert count[0] == 110, count[0]

    count[0] = 0
    for _ in range(8):
        db.ensure_db_ready()
    assert count[0] == 0, count[0]

    old_engine = db.engine
    replacement = create_engine(old_engine.url, connect_args={"check_same_thread": False})
    db.engine = replacement
    replacement_count = [0]
    event.listen(replacement, "before_cursor_execute", lambda *_args: replacement_count.__setitem__(0, replacement_count[0] + 1))
    db.reset_schema_validation()
    db.ensure_db_ready()
    assert replacement_count[0] == 110, replacement_count[0]
    replacement.dispose()
    db.engine = old_engine

    with db.engine.begin() as connection:
        connection.execute(text("DROP TABLE platform_administrators"))
    try:
        db.init_db()
    except RuntimeError as exc:
        assert "platform_administrators" in str(exc)
    else:
        raise AssertionError("strict init_db must fail closed after schema DDL")

    print("SCHEMA_GUARD: PASS (single concurrent validation, zero repeated inspection, strict revalidation/fail-closed)")


if __name__ == "__main__":
    try:
        main()
    finally:
        db.engine.dispose()
        temporary.cleanup()

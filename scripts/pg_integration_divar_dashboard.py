"""PostgreSQL integration test for the Divar dashboard region aggregation.

SQLite cannot reproduce the PostgreSQL GroupingError (it permits a SELECT
COALESCE that differs from the GROUP BY expression). This test runs the real
query against an actual PostgreSQL server and asserts:

  * the fixed query (GROUP BY base column) works with multiple regions + NULLs,
  * an empty database yields no groups,
  * the old buggy form (GROUP BY a second COALESCE) is rejected by PostgreSQL.

It is guarded: set DIVAR_TEST_PG_URL to a disposable database URL, e.g.
  postgresql://user:pw@localhost:5432/divar_pg_test
When unset it prints SKIP and exits 0, so it never fails offline CI.

No production DB, no migrations on production, no live Divar requests.
"""
from __future__ import annotations

import inspect as _inspect  # noqa: F401  (cache stdlib inspect before path edits)
import os
from pathlib import Path
import sys
from uuid import uuid4

sys.path.append(str(Path(__file__).resolve().parents[1]))

URL = os.environ.get("DIVAR_TEST_PG_URL", "").strip()
if not URL:
    print("SKIP: set DIVAR_TEST_PG_URL to run the PostgreSQL integration test")
    raise SystemExit(0)

os.environ["DIVAR_COLLECTOR_DATABASE_URL"] = URL
os.environ.setdefault("APP_SECRET_KEY", "pg-integration-test-only")

from sqlalchemy import func, select  # noqa: E402
from sqlalchemy.exc import DBAPIError  # noqa: E402

from divar_collector.models import DivarPost, now  # noqa: E402
from divar_collector.store import Store  # noqa: E402

DISPLAY = "نامشخص"


def _fixed_query():
    return (select(func.coalesce(DivarPost.location_candidate, DISPLAY).label("region"),
                   func.count().label("n"))
            .group_by(DivarPost.location_candidate)
            .order_by(func.count().desc()).limit(8))


def _old_query():
    return (select(func.coalesce(DivarPost.location_candidate, DISPLAY).label("region"),
                   func.count().label("n"))
            .group_by(func.coalesce(DivarPost.location_candidate, DISPLAY))
            .order_by(func.count().desc()).limit(8))


def _add(store, region):
    with store.session() as db:
        ts = now()
        db.add(DivarPost(id=uuid4().hex, source_post_id=uuid4().hex,
                         canonical_url="https://divar.ir/v/example/" + uuid4().hex[:8],
                         parser_version="divar-parser-1", first_seen_at=ts,
                         last_seen_at=ts, location_candidate=region))


def _run(store, query):
    with store.session() as db:
        return {r.region: int(r.n) for r in db.execute(query).all()}


def main():
    store = Store(URL)
    store.migrate()
    try:
        with store.session() as db:
            for row in db.scalars(select(DivarPost)).all():
                db.delete(row)

        # Empty database -> no groups.
        assert _run(store, _fixed_query()) == {}, "empty DB should yield no region groups"

        for region in ["ولیعصر", "ولیعصر", "رشدیه", None, None]:
            _add(store, region)

        regions = _run(store, _fixed_query())
        assert regions.get("ولیعصر") == 2, regions
        assert regions.get("رشدیه") == 1, regions
        assert regions.get(DISPLAY) == 2, regions  # NULL -> display label
        assert sum(regions.values()) == 5, regions

        # The old form must be rejected by PostgreSQL (proves test sensitivity).
        rejected = False
        try:
            _run(store, _old_query())
        except DBAPIError:
            rejected = True
        assert rejected, "old GROUP BY COALESCE query unexpectedly succeeded on PostgreSQL"

        print("PG_INTEGRATION_PASS regions=%s" % regions)
        return 0
    finally:
        store.close()


if __name__ == "__main__":
    raise SystemExit(main())
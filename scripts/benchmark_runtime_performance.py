"""Offline micro-benchmarks for the performance report.

The script creates a disposable SQLite schema, measures read-only schema
validation, and does not contact Bale, the property source, or PostgreSQL.
It is intentionally a measurement harness, not a production health check.
"""
from __future__ import annotations

import json
import os
import statistics
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="advisor24-perf-") as root:
        database = Path(root) / "benchmark.sqlite"
        os.environ["DATABASE_URL"] = f"sqlite:///{database.as_posix()}"
        os.environ["ADVISOR24_AUTO_SCHEMA"] = "0"

        from sqlalchemy import event

        from core import db, golden_models, models  # noqa: F401

        db.Base.metadata.create_all(db.engine)
        statements = [0]

        def count(*_args):
            statements[0] += 1

        event.listen(db.engine, "before_cursor_execute", count)
        db.init_db()
        startup_sql = statements[0]
        baseline = []
        for _ in range(3):
            statements[0] = 0
            started = time.perf_counter()
            db.init_db()
            baseline.append({
                "elapsed_ms": round((time.perf_counter() - started) * 1000, 2),
                "sql_statements": statements[0],
            })
        optimized = []
        for _ in range(3):
            statements[0] = 0
            started = time.perf_counter()
            db.ensure_db_ready()
            optimized.append({
                "elapsed_ms": round((time.perf_counter() - started) * 1000, 2),
                "sql_statements": statements[0],
            })
        print(json.dumps({
            "database": "disposable SQLite",
            "startup_validation": {"sql_statements": startup_sql},
            "baseline_repeated_init_db": baseline,
            "optimized_repeated_ensure_db_ready": optimized,
            "baseline_total_sql": sum(item["sql_statements"] for item in baseline),
            "optimized_total_sql": sum(item["sql_statements"] for item in optimized),
            "baseline_median_ms": round(statistics.median(item["elapsed_ms"] for item in baseline), 2),
            "optimized_median_ms": round(statistics.median(item["elapsed_ms"] for item in optimized), 2),
            "note": "not a PostgreSQL or production latency measurement",
        }, indent=2))
        db.engine.dispose()


if __name__ == "__main__":
    main()

"""Isolated regression test for the local SQLite schema synchronizer."""
from __future__ import annotations

import json
from contextlib import closing
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]
MIGRATOR = ROOT / "scripts" / "migrate_local_sqlite.py"


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="advisor24-local-sqlite-") as folder:
        database = Path(folder) / "legacy.sqlite"
        backup = Path(folder) / "legacy.sqlite.bak"
        with closing(sqlite3.connect(database)) as connection:
            with connection:
                connection.executescript(
                    """
                CREATE TABLE app_logs (
                    id INTEGER PRIMARY KEY,
                    created_at DATETIME NOT NULL,
                    level VARCHAR(12) NOT NULL,
                    category VARCHAR(80) NOT NULL,
                    bot_id VARCHAR(80),
                    message VARCHAR(500) NOT NULL,
                    technical_detail TEXT,
                    correlation_id VARCHAR(120)
                );
                CREATE INDEX ix_app_logs_bot_created ON app_logs (bot_id, created_at);
                CREATE TABLE bot_search_links (
                    id INTEGER PRIMARY KEY,
                    bot_id VARCHAR(80) NOT NULL,
                    short_id VARCHAR(40) NOT NULL,
                    title VARCHAR(200) NOT NULL,
                    filters_json TEXT NOT NULL,
                    is_active BOOLEAN NOT NULL,
                    expires_at DATETIME,
                    created_by INTEGER,
                    created_at DATETIME NOT NULL,
                    updated_at DATETIME NOT NULL
                );
                INSERT INTO app_logs (created_at, level, category, bot_id, message)
                VALUES ('2026-11-25 10:00:00', 'ERROR', 'test', 'test_bot', 'legacy');
                INSERT INTO bot_search_links (bot_id, short_id, title, filters_json, is_active, created_at, updated_at)
                VALUES ('test_bot', 'abc123', 'legacy', '{}', 1, '2026-11-25 10:00:00', '2026-11-25 10:00:00');
                    """
                )
                with closing(sqlite3.connect(backup)) as backup_connection:
                    connection.backup(backup_connection)
        url = "sqlite:///" + database.as_posix()
        plan = subprocess.run(
            [sys.executable, str(MIGRATOR), "--database-url", url, "--plan"],
            cwd=ROOT, capture_output=True, text=True, check=True,
        )
        plan_data = json.loads(plan.stdout)
        assert len(plan_data["plan"]["columns"]) == 8
        assert len(plan_data["plan"]["indexes"]) == 4
        first = subprocess.run(
            [sys.executable, str(MIGRATOR), "--database-url", url, "--apply", "--backup", str(backup)],
            cwd=ROOT, capture_output=True, text=True, check=True,
        )
        assert json.loads(first.stdout)["after"] == {"columns": [], "indexes": []}
        second = subprocess.run(
            [sys.executable, str(MIGRATOR), "--database-url", url, "--apply", "--backup", str(backup)],
            cwd=ROOT, capture_output=True, text=True, check=True,
        )
        assert json.loads(second.stdout)["before"] == {"columns": [], "indexes": []}
        with closing(sqlite3.connect(database)) as connection:
            assert connection.execute("SELECT COUNT(*) FROM app_logs").fetchone()[0] == 1
            assert connection.execute("SELECT COUNT(*) FROM bot_search_links").fetchone()[0] == 1
            assert connection.execute("SELECT service, component, release_version FROM app_logs").fetchone() == (
                "unknown", "application", "unknown"
            )
            assert connection.execute("SELECT created_by_bale_id, content_version FROM bot_search_links").fetchone() == (
                "", 1
            )
            indexes = {row[1] for row in connection.execute("PRAGMA index_list('app_logs')")}
            assert {"ix_app_logs_service_created", "ix_app_logs_status_created", "ix_app_logs_component", "ix_app_logs_error_type"} <= indexes
    print("LOCAL_SQLITE_MIGRATION_SMOKE: PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

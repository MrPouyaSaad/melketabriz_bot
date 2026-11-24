"""Run the publishing album migration against an isolated legacy-shaped DB."""
from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path


def main() -> None:
    root = Path(__file__).resolve().parents[1]
    with tempfile.TemporaryDirectory(prefix="advisor24-album-migration-") as temp:
        database = Path(temp) / "legacy.sqlite"
        connection = sqlite3.connect(database)
        connection.executescript("""
            CREATE TABLE publishing_jobs (id INTEGER PRIMARY KEY, status VARCHAR(24));
            CREATE TABLE publishing_deliveries (id INTEGER PRIMARY KEY, status VARCHAR(20), bale_message_id VARCHAR(100));
            INSERT INTO publishing_jobs (id, status) VALUES (73, 'completed');
            INSERT INTO publishing_deliveries (id, status, bale_message_id) VALUES (91, 'sent', 'legacy-text-id');
        """)
        connection.commit()
        connection.close()
        environment = os.environ.copy()
        environment.update({
            "DATABASE_URL": f"sqlite:///{database.as_posix()}",
            "APP_SECRET_KEY": "isolated-migration-test",
            "TOKEN_ENCRYPTION_KEY": "",
        })
        completed = subprocess.run([sys.executable, str(root / "scripts" / "migrate_publishing_albums.py")],
                                   cwd=root, env=environment, capture_output=True, text=True, timeout=45)
        if completed.returncode:
            raise AssertionError(completed.stdout + completed.stderr)
        connection = sqlite3.connect(database)
        job_columns = {row[1] for row in connection.execute("PRAGMA table_info(publishing_jobs)")}
        delivery_columns = {row[1] for row in connection.execute("PRAGMA table_info(publishing_deliveries)")}
        assert {"interval_seconds", "delivery_format", "created_by_bale_id"} <= job_columns
        assert {"publication_id", "attempt_id", "attempt_history_json", "media_message_ids_json",
                "media_delivery_status", "caption_message_id", "text_delivery_status",
                "companion_text", "delivery_started_at", "delivery_completed_at", "error_type",
                "uncertain"} <= delivery_columns
        assert connection.execute("SELECT status FROM publishing_jobs WHERE id=73").fetchone()[0] == "completed"
        assert connection.execute("SELECT bale_message_id FROM publishing_deliveries WHERE id=91").fetchone()[0] == "legacy-text-id"
        connection.close()
        print("PUBLISHING_ALBUM_MIGRATION_SMOKE: PASS (additive upgrade; historical rows preserved)")


if __name__ == "__main__":
    main()

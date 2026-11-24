"""Add album-aware publishing ledger fields without rewriting history."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import inspect, text  # noqa: E402

from core.db import engine  # noqa: E402


ADDITIONS = {
    "publishing_jobs": {
        "interval_seconds": "INTEGER NOT NULL DEFAULT 0",
        "delivery_format": "INTEGER NOT NULL DEFAULT 1",
        "created_by_bale_id": "VARCHAR(100) NOT NULL DEFAULT ''",
    },
    "publishing_deliveries": {
        "publication_id": "VARCHAR(100)",
        "attempt_id": "VARCHAR(100)",
        "attempt_history_json": "TEXT NOT NULL DEFAULT '[]'",
        "bale_message_ids_json": "TEXT NOT NULL DEFAULT '[]'",
        "media_message_ids_json": "TEXT NOT NULL DEFAULT '[]'",
        "media_delivery_status": "VARCHAR(20) NOT NULL DEFAULT 'pending'",
        "caption_message_id": "VARCHAR(100)",
        "text_delivery_status": "VARCHAR(20) NOT NULL DEFAULT 'pending'",
        "companion_text": "TEXT NOT NULL DEFAULT ''",
        "delivery_started_at": "DATETIME",
        "delivery_completed_at": "DATETIME",
        "error_type": "VARCHAR(80)",
        "uncertain": "BOOLEAN NOT NULL DEFAULT FALSE",
    },
}


def main() -> None:
    with engine.begin() as connection:
        inspector = inspect(connection)
        for table, columns in ADDITIONS.items():
            if table not in inspector.get_table_names():
                raise RuntimeError(f"required existing table is missing: {table}")
            present = {column["name"] for column in inspector.get_columns(table)}
            for name, declaration in columns.items():
                if name not in present:
                    if engine.dialect.name == "postgresql":
                        declaration = declaration.replace("DATETIME", "TIMESTAMP WITH TIME ZONE")
                    connection.execute(text(f'ALTER TABLE "{table}" ADD COLUMN "{name}" {declaration}'))
    print("PUBLISHING_ALBUM_MIGRATION: PASS (additive columns present; history preserved)")


if __name__ == "__main__":
    main()

"""Persistence checks for story smart-link types and optional descriptions."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from sqlalchemy import create_engine, text

from ai_chat.core import ai_chat_story_links as links


class _RecordingConnection:
    def __init__(self):
        self.statements = []

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def execute(self, statement, params=None):
        self.statements.append(str(statement))
        return []


class _RecordingEngine:
    def __init__(self, url):
        self.url = url
        self.connection = _RecordingConnection()

    def begin(self):
        return self.connection


class _FakeInspector:
    def __init__(self, columns):
        self._columns = columns

    def get_columns(self, table):
        return [{"name": name} for name in self._columns]


class StoryLinkPersistenceTests(unittest.TestCase):
    def setUp(self):
        links._SCHEMA_READY.clear()
        self.tmp = tempfile.TemporaryDirectory(prefix="story-links-")
        self.engine = create_engine(
            "sqlite:///" + str(Path(self.tmp.name) / "story.sqlite3"))

    def tearDown(self):
        links._SCHEMA_READY.clear()
        self.engine.dispose()
        self.tmp.cleanup()

    def test_single_link_keeps_description_and_drops_similar_codes(self):
        links.ensure_schema(self.engine)
        link_id = links.create_link(
            self.engine, "bale-user", "1001", "single",
            ["1002", "1003"], "فقط همین فایل")
        row = links.get_link(self.engine, link_id)
        self.assertEqual(row["link_type"], "single")
        self.assertEqual(row["description"], "فقط همین فایل")
        self.assertEqual(row["primary_code"], "1001")
        self.assertTrue(row["status"] == "active")

    def test_empty_description_stays_empty(self):
        links.ensure_schema(self.engine)
        link_id = links.create_link(self.engine, "bale-user", "1002", "normal")
        self.assertEqual(links.get_link(self.engine, link_id)["description"], "")

    def test_legacy_table_gets_description_column(self):
        with self.engine.begin() as db:
            db.execute(text(
                """CREATE TABLE ai_chat_story_links (
                    link_id TEXT PRIMARY KEY,
                    creator_id TEXT NOT NULL,
                    primary_code TEXT NOT NULL,
                    link_type TEXT NOT NULL,
                    similar_codes TEXT NOT NULL DEFAULT '[]',
                    status TEXT NOT NULL DEFAULT 'active',
                    created_at REAL NOT NULL
                )"""))
            db.execute(text(
                "INSERT INTO ai_chat_story_links "
                "(link_id, creator_id, primary_code, link_type, similar_codes, status, created_at) "
                "VALUES ('old-link', 'bale-user', '1003', 'normal', '[]', 'active', 1)"))
        links.ensure_schema(self.engine)
        self.assertEqual(
            links.get_link(self.engine, "old-link")["description"], "")
        new_id = links.create_link(
            self.engine, "bale-user", "1004", "single", [], "توضیحات")
        self.assertEqual(
            links.get_link(self.engine, new_id)["description"], "توضیحات")

    def test_postgresql_style_introspection_adds_description_without_pragma(self):
        engine = _RecordingEngine("postgresql+psycopg://fake/story")
        inspector = _FakeInspector([
            "link_id", "creator_id", "primary_code", "link_type",
            "similar_codes", "status", "created_at",
        ])
        with patch.object(links, "inspect", return_value=inspector):
            links.ensure_schema(engine)
        statements = engine.connection.statements
        self.assertTrue(any(
            "CREATE TABLE IF NOT EXISTS" in statement.upper()
            for statement in statements))
        self.assertTrue(any(
            "ALTER TABLE" in statement.upper()
            and "DESCRIPTION" in statement.upper()
            for statement in statements))
        self.assertFalse(any(
            "PRAGMA" in statement.upper() for statement in statements))
        self.assertEqual(len(statements), 2)

    def test_postgresql_style_existing_description_skips_alter(self):
        engine = _RecordingEngine("postgresql+psycopg://fake/story")
        inspector = _FakeInspector([
            "link_id", "creator_id", "primary_code", "link_type",
            "similar_codes", "description", "status", "created_at",
        ])
        with patch.object(links, "inspect", return_value=inspector):
            links.ensure_schema(engine)
        statements = engine.connection.statements
        self.assertFalse(any(
            "ALTER TABLE" in statement.upper() for statement in statements))
        self.assertFalse(any(
            "PRAGMA" in statement.upper() for statement in statements))
        self.assertEqual(len(statements), 1)


if __name__ == "__main__":
    unittest.main()

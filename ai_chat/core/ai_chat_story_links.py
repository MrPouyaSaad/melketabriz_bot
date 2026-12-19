import json
import secrets
import threading
import time

from sqlalchemy import inspect, text

TABLE = "ai_chat_story_links"
_SCHEMA_READY = set()
_SCHEMA_LOCK = threading.Lock()


def _schema_key(engine):
    return (id(engine), str(getattr(engine, "url", "")))


def ensure_schema(engine):
    """Ensure the story-link table exists and has the description column.

    Column discovery must stay dialect-aware: production uses PostgreSQL,
    where SQLite's PRAGMA table_info is invalid. SQLAlchemy reflection uses
    information_schema on PostgreSQL and PRAGMA on SQLite.
    """
    if engine is None:
        return
    key = _schema_key(engine)
    if key in _SCHEMA_READY:
        return
    with _SCHEMA_LOCK:
        if key in _SCHEMA_READY:
            return
        with engine.begin() as db:
            db.execute(text(
                f"""CREATE TABLE IF NOT EXISTS {TABLE} (
                    link_id TEXT PRIMARY KEY,
                    creator_id TEXT NOT NULL,
                    primary_code TEXT NOT NULL,
                    link_type TEXT NOT NULL,
                    similar_codes TEXT NOT NULL DEFAULT '[]',
                    description TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'active',
                    created_at REAL NOT NULL
                )"""
            ))
            # Existing installs created this table before descriptions existed.
            columns = {column["name"] for column in inspect(db).get_columns(TABLE)}
            if "description" not in columns:
                db.execute(text(
                    f"ALTER TABLE {TABLE} ADD COLUMN description TEXT NOT NULL DEFAULT ''"
                ))
        _SCHEMA_READY.add(key)


def create_link(engine, creator_id, primary_code, link_type, similar_codes=None, description=""):
    ensure_schema(engine)
    link_id = secrets.token_urlsafe(16)
    codes = [str(x) for x in (similar_codes or [])]
    with engine.begin() as db:
        db.execute(text(
            f"INSERT INTO {TABLE} (link_id, creator_id, primary_code, link_type, similar_codes, description, status, created_at) "
            "VALUES (:lid, :cid, :pc, :lt, :sc, :desc, 'active', :ca)"
        ), {"lid": link_id, "cid": creator_id, "pc": str(primary_code), "lt": link_type,
            "sc": json.dumps(codes, ensure_ascii=False), "desc": str(description or ""),
            "ca": time.time()})
    return link_id


def get_link(engine, link_id):
    ensure_schema(engine)
    with engine.connect() as db:
        row = db.execute(text(
            f"SELECT link_id, creator_id, primary_code, link_type, similar_codes, description, status, created_at "
            f"FROM {TABLE} WHERE link_id=:lid"
        ), {"lid": link_id}).mappings().first()
    if not row:
        return None
    try:
        codes = json.loads(row["similar_codes"] or "[]")
    except Exception:
        codes = []
    return {
        "link_id": row["link_id"],
        "creator_id": row["creator_id"],
        "primary_code": row["primary_code"],
        "link_type": row["link_type"],
        "similar_codes": codes,
        "description": str(row["description"] or ""),
        "status": row["status"],
        "created_at": row["created_at"],
    }

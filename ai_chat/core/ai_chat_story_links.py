import json
import secrets
import time

TABLE = "ai_chat_story_links"


def ensure_schema(engine):
    with engine.begin() as db:
        db.execute(__import__("sqlalchemy").text(
            f"""CREATE TABLE IF NOT EXISTS {TABLE} (
                link_id TEXT PRIMARY KEY,
                creator_id TEXT NOT NULL,
                primary_code TEXT NOT NULL,
                link_type TEXT NOT NULL,
                similar_codes TEXT NOT NULL DEFAULT '[]',
                status TEXT NOT NULL DEFAULT 'active',
                created_at REAL NOT NULL
            )"""
        ))


def create_link(engine, creator_id, primary_code, link_type, similar_codes=None):
    ensure_schema(engine)
    link_id = secrets.token_urlsafe(16)
    codes = [str(x) for x in (similar_codes or [])]
    with engine.begin() as db:
        db.execute(__import__("sqlalchemy").text(
            f"INSERT INTO {TABLE} (link_id, creator_id, primary_code, link_type, similar_codes, status, created_at) "
            "VALUES (:lid, :cid, :pc, :lt, :sc, 'active', :ca)"
        ), {"lid": link_id, "cid": creator_id, "pc": str(primary_code), "lt": link_type,
            "sc": json.dumps(codes, ensure_ascii=False), "ca": time.time()})
    return link_id


def get_link(engine, link_id):
    ensure_schema(engine)
    with engine.connect() as db:
        row = db.execute(__import__("sqlalchemy").text(
            f"SELECT link_id, creator_id, primary_code, link_type, similar_codes, status, created_at "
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
        "status": row["status"],
        "created_at": row["created_at"],
    }

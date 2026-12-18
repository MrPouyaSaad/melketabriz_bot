"""Synthetic read-only customer-relations AI Chat view smoke test."""
import json
import sqlite3
import tempfile
import time
from cryptography.fernet import Fernet
from ai_chat.core.ai_chat_schema import MIGRATIONS, migrate
from ai_chat.core.ai_chat_store import ChatStore, CENTRAL_WORKSPACE
from ai_chat.core.ai_chat_manager import list_conversations, conversation_detail, demand_without_files

path = tempfile.mktemp(suffix=".sqlite3")
store = ChatStore(path)
migrate(path, target=len(MIGRATIONS))
db = sqlite3.connect(path)
now = time.time()
db.execute("INSERT INTO chat_services VALUES (?,?,?,?,?,?,?,?,?)", (CENTRAL_WORKSPACE, 1, "a", "b", 1, "c", 1, 1, now))
key = Fernet.generate_key()
for i in range(30):
    visitor, session, conversation, customer = f"v{i}", f"s{i}", f"c{i:02d}", f"u{i}"
    db.execute("INSERT INTO chat_visitors VALUES (?,?,?)", (visitor, f"vd{i}", now + i))
    db.execute("INSERT INTO sessions VALUES (?,?,?,?,?)", (session, now + 3600, json.dumps([{"role": "user", "content": f"سلام مشتری نمونه 09123456789 {i}"}]), None, 0))
    db.execute("INSERT INTO chat_customers VALUES (?,?,?)", (customer, CENTRAL_WORKSPACE, now + i))
    db.execute("INSERT INTO chat_conversations VALUES (?,?,?,?,?,?)", (conversation, visitor, session, CENTRAL_WORKSPACE, customer, now + i))
    db.execute("INSERT INTO chat_central_cases VALUES (?,?,?,?,?)", (conversation, json.dumps({"area_ids": [" رشدیه"], "property_type": "apartment", "budget_max": 40000000000}), "{}", None, now + i))
    if i == 0:
        db.execute("INSERT INTO chat_customer_intake VALUES (?,?,?,?,?,?)", (CENTRAL_WORKSPACE, customer, conversation, Fernet(key).encrypt("مشتری نمونه".encode()).decode(), "AI Chat", now))
        db.execute("INSERT INTO chat_identities VALUES (?,?,?,?,?,?)", (CENTRAL_WORKSPACE, customer, "mobile", "hash", Fernet(key).encrypt("09123456789".encode()).decode(), now))
    if i == 0:
        db.execute("INSERT INTO sessions VALUES (?,?,?,?,?)", ("sx0", now + 3600, "[]", None, 0))
        db.execute("INSERT INTO chat_conversations VALUES (?,?,?,?,?,?)", ("x0", visitor, "sx0", "other-org", None, now + i))
db.commit()
page = list_conversations(db, page=1, until=now + 100)
assert (page["total"], len(page["items"]), page["has_more"]) == (30, 25, True), page
detail = conversation_detail(db, page["items"][0]["conversation_id"])
assert detail and all("09123456789" not in m["content"] for m in detail["messages"])
stats = demand_without_files(db)
assert stats["unique_customers"] == 30 and stats["dimensions"]["property_type"]["apartment"] == 30
print("AI_CHAT_MANAGER_SMOKE: PASS (org scope, fixed pagination, redaction, unique demand counts, read-only views)")

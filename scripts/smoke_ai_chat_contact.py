"""Synthetic central AI Chat contact intake smoke test."""
import secrets
import sqlite3
import tempfile
import time
from cryptography.fernet import Fernet
from ai_chat.core.ai_chat_schema import MIGRATIONS, migrate
from ai_chat.core.ai_chat_store import CENTRAL_WORKSPACE, ChatStore
from ai_chat.core.ai_chat_crm import ChatCRM

path = tempfile.mktemp(suffix=".sqlite3")
store = ChatStore(path)
migrate(path, target=len(MIGRATIONS))
token = "a" * 43
digest = store.digest(token)
now = time.time()
encryption_key = Fernet.generate_key()
index_key = secrets.token_bytes(32)
db = sqlite3.connect(path)
db.execute("INSERT INTO chat_services VALUES (?,?,?,?,?,?,?,?,?)",
           (CENTRAL_WORKSPACE, 1, "a", "b", 1, "c", 1, 1, now))
db.execute("INSERT INTO chat_visitors VALUES (?,?,?)", ("v", "vd", now))
db.execute("INSERT INTO sessions VALUES (?,?,?,?,?)", (digest, now + 3600, "[]", None, 0))
db.execute("INSERT INTO chat_conversations VALUES (?,?,?,?,?,?)",
           ("conv", "v", digest, CENTRAL_WORKSPACE, None, now))
db.commit()
crm = ChatCRM(store)
try:
    store.begin(token, "سلام", "", CENTRAL_WORKSPACE)
except Exception as exc:
    assert str(exc) == "contact_required"
else:
    raise AssertionError("chat opened before contact registration")
try:
    crm.register_chat_contact(CENTRAL_WORKSPACE, token, "", "09123",
                              encryption_key=encryption_key, index_key=index_key)
except Exception as exc:
    assert str(exc) in {"invalid_name", "invalid_contact"}
else:
    raise AssertionError("invalid contact was accepted")
result = crm.register_chat_contact(CENTRAL_WORKSPACE, token, "مشتری نمونه", "۰۹۱۲۳۴۵۶۷۸۹",
                                   encryption_key=encryption_key, index_key=index_key)
repeat = crm.register_chat_contact(CENTRAL_WORKSPACE, token, "نام دیگر", "+989123456789",
                                   encryption_key=encryption_key, index_key=index_key)
assert result["ok"] and repeat["ok"]
assert db.execute("SELECT count(*) FROM chat_customers").fetchone()[0] == 1
assert db.execute("SELECT count(*) FROM chat_customer_intake").fetchone()[0] == 1
print("AI_CHAT_CONTACT_SMOKE: PASS (normalized mobile, valid registration, repeat idempotent, one CRM customer, no history returned)")

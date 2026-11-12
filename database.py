# database.py
import sqlite3
import os

DB_PATH = "data/bot.db"
os.makedirs("data", exist_ok=True)

def init_db():
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    # تنظیمات کلی (مثل کانال پیش‌فرض)
    c.execute("""CREATE TABLE IF NOT EXISTS settings (
        key TEXT PRIMARY KEY,
        value TEXT
    )""")
    # فیلترهای هر کاربر
    c.execute("""CREATE TABLE IF NOT EXISTS user_filters (
        chat_id INTEGER PRIMARY KEY,
        filters TEXT
    )""")
    # آگهی‌های قبلاً ارسال‌شده (برای جلوگیری از تکرار)
    c.execute("""CREATE TABLE IF NOT EXISTS sent_properties (
        code INTEGER PRIMARY KEY,
        sent_at TEXT
    )""")
    conn.commit()
    conn.close()

def get_setting(key, default=None):
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("SELECT value FROM settings WHERE key=?", (key,))
    row = c.fetchone()
    conn.close()
    return row[0] if row else default

def set_setting(key, value):
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", (key, value))
    conn.commit()
    conn.close()

def save_user_filters(chat_id, filters_json):
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("INSERT OR REPLACE INTO user_filters (chat_id, filters) VALUES (?, ?)",
              (chat_id, filters_json))
    conn.commit()
    conn.close()

def get_user_filters(chat_id):
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("SELECT filters FROM user_filters WHERE chat_id=?", (chat_id,))
    row = c.fetchone()
    conn.close()
    return row[0] if row else None

def is_property_sent(code):
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("SELECT code FROM sent_properties WHERE code=?", (code,))
    row = c.fetchone()
    conn.close()
    return row is not None

def mark_property_sent(code, sent_at):
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("INSERT OR IGNORE INTO sent_properties (code, sent_at) VALUES (?, ?)", (code, sent_at))
    conn.commit()
    conn.close()
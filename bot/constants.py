# bot/constants.py
"""
ثوابت سراسری ربات.
⚠️ BATCH_SIZE, PICKS, SEND_DELAY مقادیر fallback هستند و
   در config_loader.py از config.json بازنویسی می‌شوند.
"""

B = 10 ** 9
M = 10 ** 6

DIV = "┈┈┈┈┈┈┈┈┈┈┈┈┈┈┈"

SITE_BASE = "https://www.melketabriz.com"
SITE_PROP_PATH = "/p/"
SHARE_API = "https://arus-api.melketabriz.ir/api/apu/properties/share/by-code"

# ============ ثوابت پویا (fallback — از config.json override می‌شوند) ============
BATCH_SIZE = 10
SEND_DELAY = 0.8
PICKS = 3

# ============ ثوابت غیرقابل‌تغییر (فنی) ============
FETCH_LIMIT = 24
MAX_PAGES = 20
MAX_PROPERTY_PHOTOS = 10
# Compatibility for extensions importing the old name; never a separate cap.
MAX_PHOTOS = MAX_PROPERTY_PHOTOS
WIZARD_TOTAL = 6

import os

LEADS_FILE = "leads.jsonl"
RESTART_FLAG = os.getenv("BOT_RESTART_FLAG", "restart.flag")
SHARE_CACHE_FILE = os.getenv("BOT_SHARE_CACHE_FILE", "share_cache.json")

PHONE_RE_STR = r"0?9\d{9}"

GREETING_WORDS = (
    "سلام", "درود", "hi", "hello", "hey",
    "وقت بخیر", "صبح بخیر", "شب بخیر",
)

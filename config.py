# config.py
"""
تنظیمات حساس/ثابت — فقط از .env.
همه‌ی تنظیمات پویا در config.json هستند.
"""

import os
from dotenv import load_dotenv

load_dotenv()

# ==================== توکن‌ها و API ====================
BALE_TOKEN = os.getenv("BALE_TOKEN", "")
API_BASE_URL = os.getenv("API_BASE_URL", "https://arus-api.melketabriz.ir/api/apu")
IMAGE_PROXY = os.getenv("IMAGE_PROXY", "https://www.melketabriz.com/api/image-proxy")
CDN_BASE = os.getenv("CDN_BASE", "https://cdn.obizim.ir")
IMAGES_DIR = os.getenv("IMAGES_DIR", "downloaded_images")

# ==================== ادمین ====================
# ⚠️ تمام مقادیر ادمین از config.json خوانده می‌شوند.
# این فایل فقط fallback برای اولین اجرا (قبل از ساخت config.json) است.
# در تولید، config.json باید این‌ها را داشته باشد.
ADMIN_CHAT_IDS = []  # fallback خالی — از config.json پر می‌شود
ADMIN_PHONE_FALLBACK = ""  # fallback خالی
ADMIN_NAME_FALLBACK = ""  # fallback خالی
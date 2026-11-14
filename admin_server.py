# admin_server.py
"""
سرور پنل مدیریت ربات ملک تبریز
====================================
- ذخیره/بارگذاری تنظیمات در config.json
- خواندن leads.jsonl برای لیست مخاطبین
- ارسال پیام گروهی از طریق ربات بله
- ری‌استارت ربات

اجرا:
    pip install fastapi uvicorn python-multipart
    python admin_server.py

پنل در http://127.0.0.1:8000
"""

import asyncio
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException, UploadFile, File
from fastapi.responses import HTMLResponse, FileResponse, JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

import requests

# ==================== CONFIG ====================

BASE_DIR = Path(__file__).parent.resolve()
CONFIG_FILE = BASE_DIR / "config.json"
LEADS_FILE = BASE_DIR / "leads.jsonl"
PANEL_HTML = BASE_DIR / "admin_panel.html"
BOT_SCRIPT = BASE_DIR / "main_bale_v5.py"

BALE_TOKEN = os.getenv("BALE_TOKEN", "")
if not BALE_TOKEN:
    try:
        from config import BALE_TOKEN as _BT
        BALE_TOKEN = _BT
    except Exception:
        pass

ADMIN_PHONE = "09145797099"

app = FastAPI(title="پنل مدیریت ملک تبریز")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# ==================== DEFAULTS ====================

DEFAULT_CONFIG = {
    "advisor": "مشاور هوشمند ملک تبریز",
    "brand": "🏛 *ملک تبریز*",
    "picks": 3,
    "batch_size": 10,
    "admin_phone": ADMIN_PHONE,
    "send_delay": 0.8,
    "main_menu": [
        {"id": "m_cs", "title": "💬 مشاوره با مشاور", "type": "text", "action": "menu_cs"},
        {"id": "m_search", "title": "🔍 جستجوی دقیق", "type": "text", "action": "menu_search"},
        {"id": "m_search_code", "title": "🔢 جستجو با کد", "type": "text", "action": "menu_search_code"},
        {"id": "m_budget", "title": "💰 با بودجه‌ام چی بخرم؟", "type": "text", "action": "menu_budget"},
        {"id": "m_story", "title": "📸 ساخت استوری", "type": "text", "action": "menu_story"},
        {"id": "m_sale", "title": "🏷 ثبت فایل (فروش)", "type": "text", "action": "menu_sale"},
        {"id": "m_fav", "title": "⭐ علاقه‌مندی‌ها", "type": "text", "action": "menu_fav"},
        {"id": "m_support", "title": "📞 صحبت با مشاور", "type": "text", "action": "menu_support"},
    ],
    "pick_kb": [
        {"title": "❤️ خوشم اومد", "type": "callback", "action": "like_CODE"},
        {"title": "👎 نه", "type": "callback", "action": "dis_CODE"},
        {"title": "📅 درخواست بازدید", "type": "callback", "action": "visit_CODE"},
        {"title": "📸 ساخت استوری", "type": "callback", "action": "story_CODE"},
        {"title": "📞 تماس مشاور", "type": "callback", "action": "adv_CODE"},
    ],
    "trade_kb": [
        {"title": "🛒 خرید", "type": "text", "action": "buy"},
        {"title": "🔑 رهن/اجاره", "type": "text", "action": "rent"},
        {"title": "⬅️ برگشت به منو", "type": "text", "action": "menu"},
    ],
    "household_kb": [
        {"title": "🙋 تنها یا زوج", "type": "text", "action": "small"},
        {"title": "👥 ۳ تا ۴ نفر", "type": "text", "action": "mid"},
        {"title": "👪 ۵ نفر یا بیشتر", "type": "text", "action": "big"},
        {"title": "🤷 فرقی نداره", "type": "text", "action": "any"},
        {"title": "🏠 منوی اصلی", "type": "text", "action": "menu"},
    ],
    "texts": {
        "greet_morning": "صبح بخیر ☀️",
        "greet_noon": "ظهر بخیر 🌤",
        "greet_evening": "عصر بخیر 🌇",
        "greet_night": "شب بخیر 🌙",
        "welcome": "{BRAND}\n{DIV}\n{greet}{name} 👋\nمن *{ADVISOR}* هستم.\n\nفیلتر خشک نمی‌زنم؛ اول می‌شنوم دنبال چی هستی، بعد بین فایل‌ها فقط {PICKS} تا بهترین رو با دلیلش بهت نشون می‌دم. 🎯\n\n🔢 اگه کد آگهی داری، با «جستجو با کد» سریع پیداش کن.\n📸 و با «ساخت استوری» می‌تونی از هر آگهی یه استوری خوشگل برای اینستاگرام بسازی.\n📅 بعد از دیدن آگهی‌ها، با «درخواست بازدید» می‌تونی برای بازدید هماهنگ کنی.\n\n👈 «{M_CS}» رو بزن، یا همین‌جا آزاد بنویس.\n{DIV}",
        "search_intro": "چند تا سوال کوتاه می‌پرسم تا فایل‌های دقیق بهت معرفی کنم:\nحدود یک دقیقه وقتت رو می‌گیره ⏱\n\nاول بگو دنبال چی هستی: 👇",
        "search_space_min": "📐 *حداقل متراژ* چقدر باشه؟\nفقط عدد بنویس (مثلاً `80`) 👇",
        "search_space_max": "✅ حداقل ثبت شد.\n\n📐 *حداکثر متراژ* چقدر باشه؟\nعدد بنویس یا «مهم نیست» 👇",
        "search_price_min": "💰 *حداقل {label}* چقدر باشه؟\nدستی بنویس (مثلاً `3 میلیارد`). 👇",
        "search_price_max": "✅ حداقل ثبت شد.\n\n💰 *حداکثر {label}* چقدر باشه؟\nعدد بنویس یا «مهم نیست» 👇",
        "search_areas_groups": "📍 *مناطق زیر در دسترس است.*\n\nاول یک یا چند گروه را انتخاب کن، بعد «✅ تایید گروه‌ها» را بزن.",
        "search_areas": "📍 *مناطق گروه‌های انتخاب‌شده*\n\nهر تعداد منطقه‌ای که می‌خواهی انتخاب کن، بعد «✅ تایید مناطق» را بزن.",
        "search_summary": "🧾 *خلاصه جستجوی شما*\n{DIV}\n{summary}\n{DIV}\nاگه همه‌چی درسته، شروع کنم؟",
        "search_finalize": "🏁 *پایان ارسال*\n{DIV}\nاز بین این آگهی‌ها، کدوم رو پسندیدی؟",
        "cs_intro": "عالیه{name}! 😊\nچند تا سؤال کوتاه ازت می‌پرسم تا مثل یه مشاور واقعی راهنماییت کنم.",
        "cs_goal": "{DIV}\nاول بگو دنبال چی هستی؟ 🙂",
        "cs_household": "🏡 چند نفرید تو خونه؟",
        "cs_budget": "بودجه‌ی تقریبی‌ت چقدره؟ 💰",
        "cs_priority": "آخرین سؤال! ✨\nاگه مجبور باشی انتخاب کنی، کدوم برات مهم‌تره؟",
        "cs_tail": "با دکمه‌های ❤️ و 👎 بهم بگو چی می‌پسندی.",
        "visit_name": "📝 *نام و نام خانوادگی* خودت رو بنویس تا برای بازدید هماهنگ کنیم:",
        "visit_phone_confirm": "📞 از این شماره استفاده کنیم؟\n`{phone}`",
        "visit_note": "🗒 *توضیحات بازدید*\n{DIV}\nاگر توضیح یا زمان خاصی برای بازدید مدنظرت هست، بنویس و بفرست.",
        "visit_success": "✅ *درخواست بازدید شما ثبت شد{name}!*\n{DIV}\n📤 درخواستت به مشاور ارسال شد.",
        "error_generic": "دقیق متوجه نشدم 🤔",
        "error_money": "💡 *صفرها رو ننویس!*\n• `2 میلیارد`\n• `2.5 میلیارد`\n• `3 میلیارد و 200 میلیون`\n• `800 میلیون`",
        "error_code_not_found": "😕 آگهی با این کد پیدا نشد.",
    },
    "restart_timeout": 30,
}


# ==================== STORAGE ====================

def load_config() -> dict:
    if CONFIG_FILE.exists():
        try:
            with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                cfg = json.load(f)
            # merge with defaults
            merged = {**DEFAULT_CONFIG, **cfg}
            for k in ("texts",):
                if k in cfg:
                    merged[k] = {**DEFAULT_CONFIG[k], **cfg[k]}
            return merged
        except Exception as e:
            print(f"[CFG] load failed: {e}")
    return dict(DEFAULT_CONFIG)


def save_config(cfg: dict):
    with open(CONFIG_FILE, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)


def read_leads() -> list:
    if not LEADS_FILE.exists():
        return []
    leads = []
    try:
        with open(LEADS_FILE, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                    leads.append(obj)
                except Exception:
                    pass
    except Exception as e:
        print(f"[LEADS] read failed: {e}")
    return leads


# ==================== MODELS ====================

class ConfigUpdate(BaseModel):
    config: dict


class BroadcastRequest(BaseModel):
    message: str
    chat_ids: list[str]
    delay: float = 1.0


class RestartRequest(BaseModel):
    confirm: bool = False


# ==================== API ====================

@app.get("/", response_class=HTMLResponse)
async def root():
    if PANEL_HTML.exists():
        return HTMLResponse(PANEL_HTML.read_text(encoding="utf-8"))
    return HTMLResponse("<h1>admin_panel.html پیدا نشد</h1>")


@app.get("/api/config")
async def api_get_config():
    return JSONResponse(load_config())


@app.post("/api/config")
async def api_save_config(payload: ConfigUpdate):
    try:
        save_config(payload.config)
        return {"ok": True, "message": "ذخیره شد"}
    except Exception as e:
        raise HTTPException(500, str(e))


@app.get("/api/contacts")
async def api_contacts():
    leads = read_leads()
    contacts = {}
    for lead in leads:
        phone = lead.get("phone", "").strip()
        name = lead.get("name", "").strip()
        if not phone:
            continue
        if phone not in contacts:
            contacts[phone] = {
                "phone": phone,
                "name": name,
                "types": set(),
                "count": 0,
            }
        contacts[phone]["count"] += 1
        t = lead.get("type", "lead")
        contacts[phone]["types"].add(t)
    result = []
    for c in contacts.values():
        result.append({
            "phone": c["phone"],
            "name": c["name"],
            "types": list(c["types"]),
            "count": c["count"],
        })
    result.sort(key=lambda x: x["count"], reverse=True)
    return JSONResponse({"contacts": result, "total": len(result)})


@app.get("/api/leads")
async def api_leads():
    return JSONResponse({"leads": read_leads()})


@app.post("/api/broadcast")
async def api_broadcast(req: BroadcastRequest):
    if not BALE_TOKEN:
        raise HTTPException(500, "BALE_TOKEN تنظیم نشده")
    if not req.message.strip():
        raise HTTPException(400, "متن پیام خالی است")
    if not req.chat_ids:
        raise HTTPException(400, "گیرنده‌ای انتخاب نشده")

    base = f"https://tapi.bale.ai/bot{BALE_TOKEN}"
    results = []
    for cid in req.chat_ids:
        try:
            r = requests.post(
                f"{base}/sendMessage",
                json={"chat_id": cid, "text": req.message},
                timeout=15,
                proxies={"http": None, "https": None},
            )
            j = r.json()
            ok = bool(j.get("ok"))
            results.append({"chat_id": cid, "ok": ok, "error": None if ok else j})
        except Exception as e:
            results.append({"chat_id": cid, "ok": False, "error": str(e)})
        time.sleep(max(0.3, req.delay))

    ok_n = sum(1 for x in results if x["ok"])
    return JSONResponse({
        "ok": True,
        "sent": ok_n,
        "failed": len(results) - ok_n,
        "results": results,
    })


@app.post("/api/restart")
async def api_restart(req: RestartRequest):
    """ری‌استارت ربات — فقط پیام به ربات ادمین (اگر در حال اجراست)"""
    if not req.confirm:
        raise HTTPException(400, "confirm لازم است")
    # ارسال سیگنال به ربات: با نوشتن یک فایل touch، ربات در حلقه‌اش متوجه می‌شود
    flag = BASE_DIR / "restart.flag"
    flag.write_text(str(time.time()))
    return {"ok": True, "message": "سیگنال ری‌استارت ارسال شد"}


@app.get("/api/status")
async def api_status():
    restart_flag = (BASE_DIR / "restart.flag").exists()
    return {
        "config_exists": CONFIG_FILE.exists(),
        "leads_exists": LEADS_FILE.exists(),
        "leads_count": len(read_leads()),
        "bot_token_set": bool(BALE_TOKEN),
        "restart_pending": restart_flag,
        "admin_phone": ADMIN_PHONE,
    }


@app.get("/api/areas")
async def api_areas():
    """لیست گروه‌های مناطق (برای ویرایش در پنل)."""
    cfg = load_config()
    return JSONResponse({"areas_groups": cfg.get("areas_groups", {})})


# ==================== MAIN ====================

if __name__ == "__main__":
    import uvicorn
    print("\n" + "="*50)
    print("🏛  پنل مدیریت ربات ملک تبریز")
    print("="*50)
    print(f"📂 مسیر پیکربندی: {CONFIG_FILE}")
    print(f"📞 ادمین: {ADMIN_PHONE}")
    print(f"🌐 آدرس پنل: http://127.0.0.1:8000")
    print("="*50 + "\n")
    uvicorn.run(app, host="0.0.0.0", port=8000, log_level="info")
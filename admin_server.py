# admin_server.py
"""
سرور پنل مدیریت (فقط پنل — ربات جداگانه اجرا می‌شود)
"""

import asyncio
import json
import os
import platform
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

import requests

# ==================== CONFIG ====================

BASE_DIR = Path(__file__).parent.resolve()
CONFIG_FILE = BASE_DIR / "config.json"
CONFIG_EXAMPLE = BASE_DIR / "config.json.example"
LEADS_FILE = BASE_DIR / "leads.jsonl"
USERS_FILE = BASE_DIR / "users.jsonl"
MESSAGES_FILE = BASE_DIR / "messages.jsonl"
PANEL_HTML = BASE_DIR / "admin_panel.html"
BOT_SCRIPT = BASE_DIR / "main_bale_v5.py"
RESTART_FLAG = BASE_DIR / "restart.flag"

# ==================== BALE TOKEN ====================

BALE_TOKEN = os.getenv("BALE_TOKEN", "")
if not BALE_TOKEN:
    try:
        from config import BALE_TOKEN as _BT
        BALE_TOKEN = _BT or ""
    except Exception:
        pass

# ==================== FASTAPI ====================

app = FastAPI(title="پنل مدیریت ملک تبریز")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# ==================== BOT HELPERS ====================

def _is_bot_alive() -> bool:
    if platform.system() == "Linux":
        try:
            r = subprocess.run(
                ["systemctl", "is-active", "melketabriz-bot"],
                capture_output=True, text=True, timeout=5
            )
            return r.stdout.strip() == "active"
        except Exception:
            return False
    return False


def _restart_bot() -> dict:
    """
    سیگنال ری‌استارت به ربات:
    1. در لینوکس: systemctl restart melketabriz-bot
    2. fallback: نوشتن restart.flag (ربات خودش می‌بیند)
    """
    result = {"method": None, "ok": False, "message": ""}

    if platform.system() == "Linux":
        try:
            r = subprocess.run(
                ["sudo", "systemctl", "restart", "melketabriz-bot"],
                capture_output=True, text=True, timeout=30
            )
            if r.returncode == 0:
                result = {"method": "systemctl", "ok": True, "message": "ربات با systemctl ری‌استارت شد"}
                print("[RESTART] via systemctl: OK")
                return result
            else:
                result["message"] = f"systemctl failed: {r.stderr}"
                print(f"[RESTART] systemctl failed: {r.stderr}")
        except Exception as e:
            result["message"] = f"systemctl error: {e}"
            print(f"[RESTART] systemctl error: {e}")

    # fallback: نوشتن restart.flag
    try:
        (BASE_DIR / "restart.flag").write_text(str(time.time()))
        result = {"method": "flag", "ok": True, "message": "restart.flag نوشته شد"}
        print("[RESTART] flag written")
    except Exception as e:
        result = {"method": "flag", "ok": False, "message": f"flag write failed: {e}"}
        print(f"[RESTART] flag write failed: {e}")

    return result


# ==================== CONFIG HELPERS ====================

DEFAULT_CONFIG = {
    "advisor": "دستیار هوشمند ملک تبریز",
    "brand": "🏛 *ملک تبریز*",
    "picks": 3,
    "batch_size": 10,
    "send_delay": 0.8,
    "admins": [],
    "office": {
        "address": "",
        "phone": "",
        "latitude": 0.0,
        "longitude": 0.0,
        "hours": "",
    },
    "main_menu": [],
    "pick_kb": [],
    "trade_kb": [],
    "household_kb": [],
    "texts": {},
}


def _deep_merge(base: dict, override: dict) -> dict:
    result = dict(base)
    for k, v in override.items():
        if k in result and isinstance(result[k], dict) and isinstance(v, dict):
            result[k] = _deep_merge(result[k], v)
        else:
            result[k] = v
    return result


def load_config() -> dict:
    if not CONFIG_FILE.exists():
        if CONFIG_EXAMPLE.exists():
            try:
                import shutil
                shutil.copy(CONFIG_EXAMPLE, CONFIG_FILE)
                print("[CFG] created config.json from example")
            except Exception as e:
                print(f"[CFG] copy example failed: {e}")
        else:
            save_config(dict(DEFAULT_CONFIG))
    try:
        with open(CONFIG_FILE, "r", encoding="utf-8") as f:
            cfg = json.load(f)
        return _deep_merge(DEFAULT_CONFIG, cfg)
    except Exception as e:
        print(f"[CFG] load failed: {e}")
        return dict(DEFAULT_CONFIG)


def save_config(cfg: dict):
    with open(CONFIG_FILE, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)


def get_primary_admin(cfg: dict) -> Optional[dict]:
    admins = cfg.get("admins", [])
    for a in admins:
        if a.get("is_primary"):
            return a
    return admins[0] if admins else None


# ==================== LEADS ====================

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
                    leads.append(json.loads(line))
                except Exception:
                    pass
    except Exception as e:
        print(f"[LEADS] read failed: {e}")
    return leads


def read_users() -> list:
    if not USERS_FILE.exists():
        return []
    users = []
    try:
        with open(USERS_FILE, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    users.append(json.loads(line))
                except Exception:
                    pass
    except Exception as e:
        print(f"[USERS] read failed: {e}")
    return users


def read_messages() -> list:
    if not MESSAGES_FILE.exists():
        return []
    msgs = []
    try:
        with open(MESSAGES_FILE, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    msgs.append(json.loads(line))
                except Exception:
                    pass
    except Exception as e:
        print(f"[MESSAGES] read failed: {e}")
    return msgs


# ==================== MODELS ====================

class ConfigUpdate(BaseModel):
    config: dict


class BroadcastRequest(BaseModel):
    message: str
    chat_ids: list[str]
    delay: float = 1.0


# ==================== API: PANEL ====================

@app.get("/", response_class=HTMLResponse)
async def root():
    if PANEL_HTML.exists():
        return HTMLResponse(PANEL_HTML.read_text(encoding="utf-8"))
    return HTMLResponse("<h1>admin_panel.html پیدا نشد</h1>")


# ==================== API: CONFIG ====================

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


@app.post("/api/save-and-restart")
async def api_save_and_restart(payload: ConfigUpdate):
    try:
        save_config(payload.config)
    except Exception as e:
        raise HTTPException(500, f"ذخیره ناموفق: {e}")

    try:
        result = _restart_bot()
        return {
            "ok": True,
            "message": "ذخیره شد. " + result["message"],
            "restart": result,
        }
    except Exception as e:
        return {
            "ok": True,
            "message": f"ذخیره شد ولی ری‌استارت ناموفق: {e}",
            "restart": {"ok": False, "message": str(e)},
        }


# ==================== API: OFFICE ====================

@app.get("/api/office")
async def api_get_office():
    cfg = load_config()
    return JSONResponse(cfg.get("office", {}))


@app.post("/api/office")
async def api_save_office(payload: dict):
    cfg = load_config()
    cfg["office"] = payload
    save_config(cfg)
    _restart_bot()
    return {"ok": True, "message": "ذخیره شد و ری‌استارت شد"}


# ==================== API: ADMINS ====================

@app.get("/api/admins")
async def api_get_admins():
    cfg = load_config()
    return JSONResponse({"admins": cfg.get("admins", [])})


@app.post("/api/admins")
async def api_save_admins(payload: dict):
    cfg = load_config()
    admins = payload.get("admins", [])
    if not isinstance(admins, list):
        raise HTTPException(400, "admins باید لیست باشد")
    primaries = [a for a in admins if a.get("is_primary")]
    if len(primaries) > 1:
        raise HTTPException(400, "فقط یک ادمین می‌تواند اصلی باشد")
    for a in admins:
        if not a.get("chat_id"):
            raise HTTPException(400, "chat_id اجباری است")
        try:
            int(a["chat_id"])
        except (ValueError, TypeError):
            raise HTTPException(400, f"chat_id نامعتبر: {a.get('chat_id')}")
    cfg["admins"] = admins
    save_config(cfg)
    _restart_bot()
    return {"ok": True, "message": "ذخیره شد و ری‌استارت شد"}


# ==================== API: CONTACTS (جدید) ====================

@app.get("/api/contacts")
async def api_contacts():
    users = read_users()
    leads = read_leads()
    messages = read_messages()

    contacts = {}
    for u in users:
        cid = u.get("chat_id")
        if not cid:
            continue
        key = str(cid)
        if key not in contacts:
            contacts[key] = {
                "chat_id": cid,
                "user_id": u.get("user_id"),
                "name": f"{u.get('first_name', '')} {u.get('last_name', '')}".strip(),
                "username": u.get("username", "") or "",
                "phone": "",
                "types": set(),
                "leads_count": 0,
                "first_seen": u.get("ts", "") or "",
                "last_seen": u.get("ts", "") or "",
                "messages": 0,
            }
        else:
            ts = u.get("ts", "") or ""
            if ts and ts < contacts[key]["first_seen"]:
                contacts[key]["first_seen"] = ts
            if ts and ts > contacts[key]["last_seen"]:
                contacts[key]["last_seen"] = ts
            if u.get("first_name"):
                contacts[key]["name"] = f"{u.get('first_name', '')} {u.get('last_name', '')}".strip()
            if u.get("username"):
                contacts[key]["username"] = u.get("username", "")

    # شمارش پیام‌ها
    for m in messages:
        cid = str(m.get("chat_id", ""))
        if cid in contacts:
            contacts[cid]["messages"] += 1

    # نگاشت phone → chat_id
    phone_to_chat = {}
    for lead in leads:
        phone = str(lead.get("phone", "")).strip()
        cid = lead.get("chat_id") or lead.get("user_id")
        if phone and cid:
            phone_to_chat[phone] = str(cid)

    for lead in leads:
        phone = str(lead.get("phone", "")).strip()
        cid = lead.get("chat_id") or lead.get("user_id")
        if not cid and phone:
            cid = phone_to_chat.get(phone)
        if cid and str(cid) in contacts:
            contacts[str(cid)]["leads_count"] += 1
            contacts[str(cid)]["types"].add(lead.get("type", "lead"))
            if phone:
                contacts[str(cid)]["phone"] = phone

    result = []
    for c in contacts.values():
        result.append({
            "chat_id": c["chat_id"],
            "name": c["name"],
            "username": c["username"],
            "phone": c["phone"],
            "types": list(c["types"]),
            "leads_count": c["leads_count"],
            "messages": c["messages"],
            "first_seen": c["first_seen"],
            "last_seen": c["last_seen"],
        })

    result.sort(key=lambda x: x.get("last_seen", ""), reverse=True)
    return JSONResponse({"contacts": result, "total": len(result)})


@app.get("/api/leads")
async def api_leads():
    return JSONResponse({"leads": read_leads()})


# ==================== API: USERS ====================

@app.get("/api/users")
async def api_users():
    users = read_users()
    leads = read_leads()
    messages = read_messages()

    message_counts = {}
    for m in messages:
        cid = str(m.get("chat_id", ""))
        if cid:
            message_counts[cid] = message_counts.get(cid, 0) + 1

    user_stats = {}
    for u in users:
        uid = u.get("user_id")
        cid = u.get("chat_id")
        if not cid:
            continue
        key = str(cid)
        if key not in user_stats:
            user_stats[key] = {
                "user_id": uid,
                "chat_id": cid,
                "username": u.get("username", "") or "",
                "first_name": u.get("first_name", "") or "",
                "last_name": u.get("last_name", "") or "",
                "messages": 0,
                "leads": 0,
                "first_seen": u.get("ts", "") or "",
                "last_seen": u.get("ts", "") or "",
            }
        else:
            ts = u.get("ts", "") or ""
            if ts and ts < user_stats[key]["first_seen"]:
                user_stats[key]["first_seen"] = ts
            if ts and ts > user_stats[key]["last_seen"]:
                user_stats[key]["last_seen"] = ts
            if u.get("first_name"):
                user_stats[key]["first_name"] = u.get("first_name", "")
            if u.get("last_name"):
                user_stats[key]["last_name"] = u.get("last_name", "")
            if u.get("username"):
                user_stats[key]["username"] = u.get("username", "")

    for key, us in user_stats.items():
        if key in message_counts:
            us["messages"] = message_counts[key]
        else:
            count = sum(1 for u in users if str(u.get("chat_id")) == key)
            us["messages"] = count

    phone_to_chat = {}
    for lead in leads:
        phone = str(lead.get("phone", "")).strip()
        cid = lead.get("chat_id") or lead.get("user_id")
        if phone and cid:
            phone_to_chat[phone] = str(cid)

    for lead in leads:
        phone = str(lead.get("phone", "")).strip()
        cid = lead.get("chat_id") or lead.get("user_id")
        if not cid and phone:
            cid = phone_to_chat.get(phone)
        if cid and str(cid) in user_stats:
            user_stats[str(cid)]["leads"] += 1

    result = list(user_stats.values())
    result.sort(key=lambda x: x.get("last_seen", ""), reverse=True)

    total_users = len(result)
    total_messages = sum(u["messages"] for u in result)
    total_leads = sum(u["leads"] for u in result)

    return JSONResponse({
        "users": result,
        "total": total_users,
        "total_messages": total_messages,
        "total_leads": total_leads,
        "has_messages_file": MESSAGES_FILE.exists(),
    })


# ==================== API: BROADCAST ====================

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


# ==================== API: STATUS ====================

@app.get("/api/status")
async def api_status():
    cfg = load_config()
    return {
        "config_exists": CONFIG_FILE.exists(),
        "leads_exists": LEADS_FILE.exists(),
        "leads_count": len(read_leads()),
        "users_count": len(read_users()),
        "messages_count": len(read_messages()),
        "bot_token_set": bool(BALE_TOKEN),
        "bot_alive": _is_bot_alive(),
        "bot_pid": None,
        "bot_uptime": 0,
        "primary_admin": get_primary_admin(cfg),
        "batch_size": cfg.get("batch_size", 10),
        "send_delay": cfg.get("send_delay", 0.8),
    }


# ==================== API: BOT CONTROL ====================

@app.post("/api/bot/start")
async def api_bot_start():
    if platform.system() == "Linux":
        try:
            subprocess.run(["sudo", "systemctl", "start", "melketabriz-bot"],
                           timeout=30)
        except Exception:
            pass
    return {"ok": True, "message": "دستور ارسال شد"}


@app.post("/api/bot/stop")
async def api_bot_stop():
    if platform.system() == "Linux":
        try:
            subprocess.run(["sudo", "systemctl", "stop", "melketabriz-bot"],
                           timeout=30)
        except Exception:
            pass
    return {"ok": True, "message": "دستور ارسال شد"}


@app.post("/api/bot/restart")
async def api_bot_restart():
    result = _restart_bot()
    return {
        "ok": result["ok"],
        "message": result["message"],
        "bot_alive": _is_bot_alive(),
    }


# ==================== STARTUP / SHUTDOWN ====================

@app.on_event("startup")
async def on_startup():
    print("\n" + "=" * 60)
    print("🏛  پنل مدیریت ربات ملک تبریز")
    print("=" * 60)
    print(f"📂 config: {CONFIG_FILE}")
    print(f"🌐 پنل:    http://127.0.0.1:8000")
    print(f"🤖 ربات:   جداگانه اجرا می‌شود")
    print("=" * 60 + "\n")


# ==================== MAIN ====================

if __name__ == "__main__":
    import uvicorn
    host = os.getenv("PANEL_HOST", "0.0.0.0")
    port = int(os.getenv("PANEL_PORT", "8000"))
    uvicorn.run(app, host=host, port=port, log_level="info")
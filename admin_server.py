# admin_server.py
"""
سرور پنل مدیریت (فقط پنل — ربات جداگانه اجرا می‌شود)
==========================================
- پنل وب بصری برای کاربران غیرفنی
- ذخیره‌ی config.json
- خواندن leads.jsonl برای مخاطبین
- خواندن users.jsonl برای آمار کاربران
- ارسال پیام گروهی

اجرا:
    python admin_server.py

اجرای ربات (جداگانه):
    python main_bale_v5.py
    یا
    sudo systemctl start melketabriz-bot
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

# ==================== BOT PROCESS ====================
# ⚠️ بخش اجرای ربات کامنت شده است.
#    ربات را جداگانه اجرا کنید:
#      python main_bale_v5.py
#    یا با systemd:
#      sudo systemctl start melketabriz-bot
# ============================================================

# USE_SYSTEMD = platform.system() == "Linux"
#
# _bot_process: Optional[subprocess.Popen] = None
# _bot_started_at: float = 0.0
# _bot_lock = threading.Lock()
#
#
# def _is_bot_alive() -> bool:
#     global _bot_process
#     if USE_SYSTEMD:
#         try:
#             r = subprocess.run(
#                 ["systemctl", "is-active", "melketabriz-bot"],
#                 capture_output=True, text=True, timeout=5
#             )
#             return r.stdout.strip() == "active"
#         except Exception:
#             return False
#     if _bot_process is None:
#         return False
#     return _bot_process.poll() is None
#
#
# def _start_bot():
#     global _bot_process, _bot_started_at
#     with _bot_lock:
#         if USE_SYSTEMD:
#             try:
#                 r = subprocess.run(
#                     ["sudo", "systemctl", "start", "melketabriz-bot"],
#                     capture_output=True, text=True, timeout=30
#                 )
#                 if r.returncode == 0:
#                     print("[BOT] started via systemctl")
#                     return True
#                 print(f"[BOT] systemctl start failed: {r.stderr}")
#                 return False
#             except Exception as e:
#                 print(f"[BOT] systemctl failed: {e}")
#                 return False
#
#         if _bot_process is not None and _bot_process.poll() is None:
#             print(f"[START] bot already running (pid={_bot_process.pid})")
#             return True
#         if _bot_process is not None:
#             _bot_process = None
#
#         try:
#             env = os.environ.copy()
#             env["PYTHONUNBUFFERED"] = "1"
#             env["PYTHONIOENCODING"] = "utf-8"
#             env["PYTHONUTF8"] = "1"
#             kwargs = {}
#             if sys.platform == "win32":
#                 kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
#             else:
#                 kwargs["start_new_session"] = True
#
#             log_file = open(BASE_DIR / "bot_stdout.log", "a", encoding="utf-8")
#             _bot_process = subprocess.Popen(
#                 [sys.executable, str(BOT_SCRIPT)],
#                 cwd=str(BASE_DIR),
#                 env=env,
#                 stdout=log_file,
#                 stderr=subprocess.STDOUT,
#                 **kwargs,
#             )
#             _bot_started_at = time.time()
#             print(f"[START] started pid={_bot_process.pid}")
#             return True
#         except Exception as e:
#             print(f"[START] failed: {e}")
#             import traceback
#             traceback.print_exc()
#             _bot_process = None
#             return False
#
#
# def _stop_bot():
#     global _bot_process
#     with _bot_lock:
#         if USE_SYSTEMD:
#             try:
#                 subprocess.run(
#                     ["sudo", "systemctl", "stop", "melketabriz-bot"],
#                     capture_output=True, text=True, timeout=30
#                 )
#                 print("[BOT] stopped via systemctl")
#             except Exception as e:
#                 print(f"[BOT] systemctl stop failed: {e}")
#             return
#
#         if _bot_process is None or _bot_process.poll() is not None:
#             _bot_process = None
#             return
#         try:
#             print(f"[STOP] terminating pid={_bot_process.pid}")
#             if sys.platform == "win32":
#                 _bot_process.terminate()
#             else:
#                 _bot_process.send_signal(signal.SIGTERM)
#             try:
#                 _bot_process.wait(timeout=10)
#                 print("[STOP] stopped gracefully")
#             except subprocess.TimeoutExpired:
#                 print("[STOP] timeout, killing...")
#                 _bot_process.kill()
#                 _bot_process.wait(timeout=5)
#         except Exception as e:
#             print(f"[STOP] error: {e}")
#         finally:
#             _bot_process = None
#
#
# def _restart_bot():
#     if USE_SYSTEMD:
#         try:
#             r = subprocess.run(
#                 ["sudo", "systemctl", "restart", "melketabriz-bot"],
#                 capture_output=True, text=True, timeout=30
#             )
#             print(f"[RESTART] systemctl result: {r.returncode}")
#             return r.returncode == 0
#         except Exception as e:
#             print(f"[RESTART] systemctl failed: {e}")
#             return False
#
#     with _bot_lock:
#         pass
#     _stop_bot()
#     time.sleep(1)
#     return _start_bot()


# ==================== BOT HELPERS (بدون اجرا) ====================

def _is_bot_alive() -> bool:
    """
    چک می‌کند ربات زنده است یا نه — بدون اجرای آن.
    فقط در لینوکس با systemctl چک می‌کند.
    در ویندوز همیشه False برمی‌گرداند (چون ربات جداگانه اجرا می‌شود).
    """
    if platform.system() == "Linux":
        try:
            r = subprocess.run(
                ["systemctl", "is-active", "melketabriz-bot"],
                capture_output=True, text=True, timeout=5
            )
            return r.stdout.strip() == "active"
        except Exception:
            return False
    # ویندوز: ربات جداگانه اجرا می‌شود، ما نمی‌توانیم چک کنیم
    return False


def _restart_bot() -> bool:
    """
    سیگنال ری‌استارت به ربات می‌فرستد (با نوشتن restart.flag).
    ربات خودش با restart watcher این فایل را می‌بیند و exit می‌کند.
    ⚠️ در ویندوز، ربات جداگانه اجرا می‌شود — این فقط flag را می‌نویسد.
    """
    if platform.system() == "Linux":
        try:
            r = subprocess.run(
                ["sudo", "systemctl", "restart", "melketabriz-bot"],
                capture_output=True, text=True, timeout=30
            )
            print(f"[RESTART] systemctl result: {r.returncode}")
            return r.returncode == 0
        except Exception as e:
            print(f"[RESTART] systemctl failed: {e}")
            # fallback: نوشتن restart.flag
            try:
                (BASE_DIR / "restart.flag").write_text(str(time.time()))
                return True
            except Exception:
                return False

    # ویندوز: فقط flag را بنویس
    try:
        (BASE_DIR / "restart.flag").write_text(str(time.time()))
        print("[RESTART] restart.flag written")
        return True
    except Exception as e:
        print(f"[RESTART] flag write failed: {e}")
        return False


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
    """
    ذخیره‌ی تنظیمات + ارسال سیگنال ری‌استارت به ربات.
    ⚠️ ربات جداگانه اجرا می‌شود. این endpoint فقط restart.flag را می‌نویسد
    (یا systemctl restart می‌زند در لینوکس).
    """
    try:
        save_config(payload.config)
    except Exception as e:
        raise HTTPException(500, f"ذخیره ناموفق: {e}")

    try:
        ok = _restart_bot()
        return {
            "ok": True,
            "message": "ذخیره شد. سیگنال ری‌استارت به ربات ارسال شد" if ok else "ذخیره شد ولی سیگنال ری‌استارت ناموفق",
            "restart_sent": ok,
        }
    except Exception as e:
        return {
            "ok": True,
            "message": f"ذخیره شد ولی ری‌استارت ناموفق: {e}",
            "restart_sent": False,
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
    return {"ok": True, "message": "ذخیره شد و سیگنال ری‌استارت ارسال شد"}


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
    return {"ok": True, "message": "ذخیره شد و سیگنال ری‌استارت ارسال شد"}


# ==================== API: CONTACTS ====================

@app.get("/api/contacts")
async def api_contacts():
    leads = read_leads()
    contacts = {}
    for lead in leads:
        phone = str(lead.get("phone", "")).strip()
        name = str(lead.get("name", "")).strip()
        if not phone:
            continue
        if phone not in contacts:
            contacts[phone] = {
                "phone": phone,
                "name": name,
                "types": set(),
                "count": 0,
                "last_ts": "",
            }
        contacts[phone]["count"] += 1
        contacts[phone]["types"].add(lead.get("type", "lead"))
        ts = lead.get("ts", "")
        if ts and ts > contacts[phone]["last_ts"]:
            contacts[phone]["last_ts"] = ts

    users = read_users()
    users_by_name = {}
    for u in users:
        uname = (u.get("first_name", "") + " " + u.get("last_name", "")).strip()
        if uname:
            users_by_name[uname] = u.get("chat_id")

    result = []
    for c in contacts.values():
        chat_id = users_by_name.get(c["name"])
        result.append({
            "phone": c["phone"],
            "name": c["name"],
            "types": list(c["types"]),
            "count": c["count"],
            "last_ts": c["last_ts"],
            "chat_id": chat_id,
        })
    result.sort(key=lambda x: x["count"], reverse=True)
    return JSONResponse({"contacts": result, "total": len(result)})


@app.get("/api/leads")
async def api_leads():
    return JSONResponse({"leads": read_leads()})


# ==================== API: USERS ====================

@app.get("/api/users")
async def api_users():
    users = read_users()
    leads = read_leads()

    message_counts = {}
    if MESSAGES_FILE.exists():
        try:
            with open(MESSAGES_FILE, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        m = json.loads(line)
                        cid = str(m.get("chat_id", ""))
                        if cid:
                            message_counts[cid] = message_counts.get(cid, 0) + 1
                    except Exception:
                        pass
        except Exception as e:
            print(f"[MESSAGES] read failed: {e}")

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
    return {
        "config_exists": CONFIG_FILE.exists(),
        "leads_exists": LEADS_FILE.exists(),
        "leads_count": len(read_leads()),
        "users_count": len(read_users()),
        "bot_token_set": bool(BALE_TOKEN),
        "bot_alive": _is_bot_alive(),
        "bot_pid": None,  # ربات جداگانه اجرا می‌شود
        "bot_uptime": 0,
        "primary_admin": get_primary_admin(load_config()),
        "bot_managed_externally": True,  # ⚠️ ربات جداگانه اجرا می‌شود
    }


# ==================== API: BOT CONTROL ====================

@app.post("/api/bot/start")
async def api_bot_start():
    """
    ربات جداگانه اجرا می‌شود — این endpoint فقط راهنما برمی‌گرداند.
    """
    return {
        "ok": False,
        "message": "ربات جداگانه اجرا می‌شود. از terminal یا systemd استفاده کنید.",
        "hint": "python main_bale_v5.py  یا  sudo systemctl start melketabriz-bot",
    }


@app.post("/api/bot/stop")
async def api_bot_stop():
    return {
        "ok": False,
        "message": "ربات جداگانه اجرا می‌شود. برای توقف: Ctrl+C یا systemctl stop",
    }


@app.post("/api/bot/restart")
async def api_bot_restart():
    """
    فقط restart.flag را می‌نویسد. ربات خودش با watcher این را می‌بیند.
    """
    ok = _restart_bot()
    return {
        "ok": ok,
        "message": "سیگنال ری‌استارت ارسال شد" if ok else "ارسال سیگنال ناموفق",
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
    print(f"🤖 ربات:   جداگانه اجرا شود (این پنل ربات را اجرا نمی‌کند)")
    print(f"   → python main_bale_v5.py")
    print(f"   → یا sudo systemctl start melketabriz-bot")
    print("=" * 60 + "\n")
    # ⚠️ ربات اجرا نمی‌شود
    # _start_bot()


@app.on_event("shutdown")
async def on_shutdown():
    # ⚠️ ربات متوقف نمی‌شود
    # _stop_bot()
    print("[SHUTDOWN] panel stopped. Bot is still running separately.")


# ==================== MAIN ====================

if __name__ == "__main__":
    import uvicorn
    host = os.getenv("PANEL_HOST", "0.0.0.0")
    port = int(os.getenv("PANEL_PORT", "8000"))
    uvicorn.run(app, host=host, port=port, log_level="info")
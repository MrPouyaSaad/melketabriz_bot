# bot/main.py
"""
نقطه ورود ربات — بارگذاری config + شروع polling.
"""

import asyncio
import os
import signal
import sys
import time
from pathlib import Path
import json

from baleRobot import AsyncBaleClient

from . import config_loader
from .send import set_client
from .images import shutdown as shutdown_images
from .handler import handle_update
from .constants import RESTART_FLAG
from core.version import ADVISOR24_VERSION
from core.db import init_db
from core.app_logging import install_database_logging, record_log
# bot/main.py — بالای فایل، بعد از import ها

import sys

# ⚠️ روی ویندوز، stdout را UTF-8 کن (قبل از هر print)
if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

try:
    from config import BALE_TOKEN
except Exception:
    BALE_TOKEN = ""

BALE_TOKEN = os.getenv("BOT_RUNTIME_TOKEN", BALE_TOKEN)
BOT_CODE_VERSION = ADVISOR24_VERSION


def log(tag, msg):
    ts = time.strftime("%H:%M:%S")
    print(f"[{ts}] [{tag}] {msg}")
    record_log(level="ERROR" if tag.upper() in {"POLL", "ERROR", "NET"} and ("failed" in str(msg).lower() or "error" in str(msg).lower()) else "INFO", category=f"runtime.{tag.lower()}", bot_id=os.getenv("BOT_RUNTIME_ID") or "tenant_001", message=msg)


def _runtime_event(event: str, message: str = ""):
    path = os.getenv("BOT_RUNTIME_EVENT_FILE", "").strip()
    if not path:
        return
    try:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps({"event": event, "message": message, "at": time.time()}, ensure_ascii=False) + "\n")
    except Exception:
        pass

async def _restart_watcher():
    restart_path = Path(__file__).parent.parent / RESTART_FLAG
    while True:
        try:
            if restart_path.exists():
                print("[BOT] restart flag detected, exiting...")
                try:
                    restart_path.unlink()
                except Exception:
                    pass
                sys.exit(0)
        except Exception as e:
            print(f"[BOT] watcher error: {e}")
        await asyncio.sleep(2)


async def _check_network():
    import socket
    try:
        from config import API_BASE_URL
        from urllib.parse import urlparse
        host = urlparse(API_BASE_URL).hostname or "tapi.bale.ai"
        socket.gethostbyname(host)
        log("NET", f"DNS resolve OK: {host}")
        return True
    except Exception as e:
        log("NET", f"DNS resolve failed: {e}")
        return False


async def _restart_watcher():
    restart_path = Path(__file__).parent.parent / RESTART_FLAG
    while True:
        try:
            if restart_path.exists():
                log("BOT", "restart flag detected, exiting for restart")
                try:
                    restart_path.unlink()
                except Exception:
                    pass
                sys.exit(0)
        except Exception as e:
            log("BOT", f"restart watcher error: {e}")
        await asyncio.sleep(2)


async def _poll_loop(client: AsyncBaleClient):
    offset = 0
    error_count = 0
    active_reported = False
    while True:
        try:
            updates = await client.get_updates(offset=offset, timeout=30)
            error_count = 0
            if not active_reported:
                active_reported = True
                _runtime_event("polling_active")
            for upd in updates:
                offset = upd.update_id + 1
                try:
                    await handle_update(upd)
                except Exception as e:
                    log("POLL", f"handler error (update_id={upd.update_id}): {e}")
        except asyncio.CancelledError:
            raise
        except Exception as e:
            error_count += 1
            log("POLL", f"polling error #{error_count}: {e}")
            await asyncio.sleep(min(30, 3 * error_count))

LOCK_FILE = Path(os.getenv("BOT_LOCK_FILE", Path(__file__).parent.parent / "bot.lock"))
_lock_handle = None

def _acquire_lock():
    global _lock_handle
    if sys.platform == "win32":
        try:
            import msvcrt
            _lock_handle = open(LOCK_FILE, "w")
            try:
                msvcrt.locking(_lock_handle.fileno(), msvcrt.LK_NBLCK, 1)
                return True
            except (IOError, OSError):
                _lock_handle.close()
                _lock_handle = None
                return False
        except Exception as e:
            print(f"[BOT] lock error: {e}")
            return False
    else:
        try:
            import fcntl
            _lock_handle = open(LOCK_FILE, "w")
            try:
                fcntl.flock(_lock_handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                return True
            except (IOError, OSError):
                _lock_handle.close()
                _lock_handle = None
                return False
        except Exception as e:
            print(f"[BOT] lock error: {e}")
            return False

def _release_lock():
    global _lock_handle
    if _lock_handle is None:
        return
    try:
        if sys.platform == "win32":
            import msvcrt
            try:
                msvcrt.locking(_lock_handle.fileno(), msvcrt.LK_UNLCK, 1)
            except Exception:
                pass
        else:
            import fcntl
            try:
                fcntl.flock(_lock_handle.fileno(), fcntl.LOCK_UN)
            except Exception:
                pass
        _lock_handle.close()
    except Exception:
        pass
    _lock_handle = None

async def main():
    try:
        init_db()
        install_database_logging()
    except Exception:
        pass
    log("BOT", f"{BOT_CODE_VERSION} starting...")
    _runtime_event("started", BOT_CODE_VERSION)
    if not _acquire_lock():
            log("BOT", "❌ Another bot instance is already running. Exiting.")
            sys.exit(0)
            log("BOT", "v11 starting...")
    config_loader.load_config()

    client = AsyncBaleClient(BALE_TOKEN)
    set_client(client)

    await _check_network()

    try:
        me = await client.get_me()
        log("BOT", f"connected as @{me.username}")
        _runtime_event("connected")
    except Exception as e:
        log("BOT", f"get_me failed: {e}")
        _runtime_event("error", "اتصال اولیه به بله ناموفق بود")

    loop = asyncio.get_event_loop()
    stop = asyncio.Event()

    def _stop(*_):
        stop.set()

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, _stop)
        except NotImplementedError:
            pass

    watcher = asyncio.create_task(_restart_watcher())
    poller = asyncio.create_task(_poll_loop(client))
    await stop.wait()
    watcher.cancel()
    poller.cancel()
    for t in (watcher, poller):
        try:
            await t
        except asyncio.CancelledError:
            pass
    shutdown_images()
    _runtime_event("stopped")
    _release_lock()
    log("BOT", "stopped.")


if __name__ == "__main__":
    asyncio.run(main())

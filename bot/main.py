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
from core.db import engine
from core.runtime_guards import (
    RuntimeGuardError, check_bot_policy, install_stop_signals, poller_lock, watch_ownership,
    validate_runtime_database, validate_registered_poller, watch_registered_credential,
)
from core.app_logging import install_database_logging, record_log, redact_log_value
from core.latency_diagnostics import instrument_client, measure_dispatch, stage as latency_stage, update_queue_ms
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
    msg = redact_log_value(msg, 500)
    print(f"[{ts}] [{tag}] {msg}")
    message = str(msg).lower()
    if any(marker in message for marker in ("failed", "error", "crash", "exception")):
        record_log(level="ERROR", category=f"runtime.{tag.lower()}", component="bot.poller",
                   bot_id=os.getenv("BOT_RUNTIME_ID") or "tenant_001", message=msg, queued=True)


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


async def _restart_watcher(stop):
    restart_path = Path(__file__).parent.parent / RESTART_FLAG
    while True:
        try:
            if restart_path.exists():
                log("BOT", "restart flag detected, exiting for restart")
                try:
                    restart_path.unlink()
                except Exception:
                    pass
                stop.set()
                return
        except Exception as e:
            log("BOT", f"restart watcher error: {e}")
        await asyncio.sleep(2)


async def _poll_loop(client: AsyncBaleClient, ownership=None):
    offset = 0
    error_count = 0
    active_reported = False
    last_health = 0.0
    while True:
        try:
            if ownership is not None:
                ownership.assert_owned()
            updates = await client.get_updates(offset=offset, timeout=30)
            error_count = 0
            if not active_reported:
                active_reported = True
                _runtime_event("polling_active")
                last_health = time.monotonic()
            elif time.monotonic() - last_health >= 30:
                _runtime_event("polling_active")
                last_health = time.monotonic()
            for upd in updates:
                offset = upd.update_id + 1
                try:
                    await measure_dispatch(
                        lambda upd=upd: handle_update(upd),
                        queue_ms=update_queue_ms(upd),
                    )
                except Exception as e:
                    log("POLL", f"handler error (update_id={upd.update_id}): {type(e).__name__}")
        except (asyncio.CancelledError, RuntimeGuardError):
            raise
        except Exception as e:
            error_count += 1
            log("POLL", f"polling error #{error_count}: {type(e).__name__}")
            _runtime_event("error", "polling failed")
            await asyncio.sleep(min(30, 3 * error_count))

async def main():
    bot_id = os.getenv("BOT_RUNTIME_ID", "")
    check_bot_policy(bot_id)
    validate_runtime_database()
    validate_registered_poller(bot_id, BALE_TOKEN)
    ownership = poller_lock(engine, BALE_TOKEN)
    if not ownership.acquire():
        raise RuntimeGuardError("another poller owns this bot token")
    tasks = []
    client = None
    restore_signals = None
    try:
        install_database_logging("bot")
        log("BOT", f"{BOT_CODE_VERSION} starting...")
        _runtime_event("started", BOT_CODE_VERSION)
        with latency_stage("startup.settings_loading"):
            config_loader.load_config()
        # Management is an active first-update path.  Pay its one-time import
        # cost during startup so the first user message is not the cold-import
        # trigger.  The module remains imported through the same public path;
        # this does not alter routing or permissions.
        with latency_stage("startup.management_preload"):
            from .flows import management as _management
            _management.bind_runtime_credential(BALE_TOKEN)
        client = instrument_client(AsyncBaleClient(BALE_TOKEN, auto_retry=False, max_retries=0))
        set_client(client)
        stop = asyncio.Event()
        restore_signals = install_stop_signals(stop)
        tasks = [
            asyncio.create_task(_restart_watcher(stop)),
            asyncio.create_task(_poll_loop(client, ownership)),
            asyncio.create_task(watch_ownership(ownership)),
            asyncio.create_task(watch_registered_credential(bot_id, BALE_TOKEN)),
            asyncio.create_task(stop.wait()),
        ]
        # get_me is auxiliary and must not delay signal/ownership monitoring.
        async def identify():
            try:
                await client.get_me()
                _runtime_event("connected")
            except Exception as exc:
                log("BOT", f"get_me failed: {type(exc).__name__}")
                _runtime_event("error", "initial connection failed")
        identify_task = asyncio.create_task(identify())
        tasks.append(identify_task)
        done, _ = await asyncio.wait(tasks[:-1], return_when=asyncio.FIRST_COMPLETED)
        for task in done:
            task.result()
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        try:
            if client is not None:
                close = getattr(client, "aclose", None) or getattr(client, "close", None)
                if close is not None:
                    result = close()
                    if hasattr(result, "__await__"):
                        await asyncio.wait_for(result, timeout=5)
        finally:
            try:
                shutdown_images()
                _runtime_event("stopped")
                if restore_signals is not None:
                    restore_signals()
            finally:
                ownership.release()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except RuntimeGuardError as exc:
        raise SystemExit(str(exc)) from None

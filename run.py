# run.py
"""
اجرای همزمان ربات + پنل مدیریت
=====================================
اجرا:
    python run.py

این اسکریپت:
  ۱. پنل (admin_server.py) را در یک thread جداگانه اجرا می‌کند
  ۲. ربات (main_bale_v5.py) را در حلقه اجرا می‌کند
  ۳. اگر restart.flag نوشته شود، ربات را ری‌استارت می‌کند
  ۴. اگر ربات کرش کند، دوباره اجرا می‌کند

⚠️ پنل (admin_server.py) خودش ربات را اجرا نمی‌کند.
   این اسکریپت تنها مسئول اجرای ربات است.
"""

import os
import subprocess
import sys
import threading
import time
from pathlib import Path

BASE_DIR = Path(__file__).parent.resolve()
BOT_SCRIPT = BASE_DIR / "main_bale_v5.py"
SERVER_SCRIPT = BASE_DIR / "admin_server.py"
RESTART_FLAG = BASE_DIR / "restart.flag"


def log(tag: str, msg: str):
    ts = time.strftime("%H:%M:%S")
    try:
        print(f"[{ts}] [{tag}] {msg}")
    except UnicodeEncodeError:
        try:
            safe = str(msg).encode("ascii", "replace").decode("ascii")
            print(f"[{ts}] [{tag}] {safe}")
        except Exception:
            pass


def check_dependencies():
    try:
        import fastapi  # noqa: F401
        import uvicorn  # noqa: F401
        import requests  # noqa: F401
    except ImportError:
        log("RUN", "missing dependencies, installing...")
        subprocess.check_call([sys.executable, "-m", "pip", "install", "-q",
                               "fastapi", "uvicorn[standard]", "python-multipart",
                               "requests", "Pillow", "python-dotenv"])
        log("RUN", "dependencies installed")


def run_admin_server():
    """اجرای پنل در یک thread جداگانه (بدون بلاک شدن)."""
    def _run():
        time.sleep(1)
        os.chdir(BASE_DIR)
        try:
            env = os.environ.copy()
            env["PYTHONIOENCODING"] = "utf-8"
            env["PYTHONUTF8"] = "1"
            subprocess.call([sys.executable, str(SERVER_SCRIPT)], env=env)
        except Exception as e:
            log("SERVER", f"panel server failed: {e}")
    t = threading.Thread(target=_run, daemon=True)
    t.start()
    return t


def run_bot_loop():
    """
    اجرای ربات در حلقه.
    - اگر restart.flag نوشته شود → ربات را ری‌استارت می‌کند
    - اگر ربات کرش کند → دوباره اجرا می‌کند (تا ۵ بار پشت سر هم)
    """
    log("BOT", "bot is starting...")

    consecutive_failures = 0
    max_consecutive_failures = 5

    while True:
        try:
            env = os.environ.copy()
            env["PYTHONIOENCODING"] = "utf-8"
            env["PYTHONUTF8"] = "1"
            env["PYTHONUNBUFFERED"] = "1"

            ret = subprocess.call([sys.executable, str(BOT_SCRIPT)], env=env)

            # چک کن restart.flag نوشته شده؟
            if RESTART_FLAG.exists():
                try:
                    RESTART_FLAG.unlink()
                except Exception:
                    pass
                log("BOT", "restart flag detected, restarting...")
                consecutive_failures = 0
                time.sleep(1)
                continue

            # اگر کد خروج ۰ باشد → خروج نرمال (نادر)
            if ret == 0:
                log("BOT", "bot exited normally (code 0)")
                consecutive_failures = 0
                time.sleep(2)
                continue

            # اگر کد خروج غیر صفر باشد → خطا
            consecutive_failures += 1
            log("BOT", f"bot exited with code {ret} "
                       f"(failure {consecutive_failures}/{max_consecutive_failures})")

            if consecutive_failures >= max_consecutive_failures:
                log("BOT", f"❌ {max_consecutive_failures} consecutive failures — stopping.")
                log("BOT", "check bot_stdout.log for errors.")
                break

            # صبر کن قبل از اجرای مجدد (exponential backoff)
            wait_time = min(30, 2 ** consecutive_failures)
            log("BOT", f"waiting {wait_time}s before restart...")
            time.sleep(wait_time)

        except KeyboardInterrupt:
            log("BOT", "stopped by user")
            break
        except Exception as e:
            log("BOT", f"loop error: {e}")
            time.sleep(5)


def main():
    print("\n" + "=" * 60)
    print("  Melketabriz — Management System")
    print("=" * 60 + "\n")

    check_dependencies()

    if not BOT_SCRIPT.exists():
        log("RUN", f"missing file: {BOT_SCRIPT.name}")
        return
    if not SERVER_SCRIPT.exists():
        log("RUN", f"missing file: {SERVER_SCRIPT.name}")
        return

    log("RUN", "starting panel + bot...")

    # ۱. اجرای پنل در thread
    run_admin_server()
    time.sleep(2)

    # ۲. نمایش اطلاعات
    print("\n" + "-" * 60)
    log("PANEL", "http://127.0.0.1:8000  (open manually in your browser)")
    log("BOT", "running in this terminal")
    print("-" * 60)
    log("RUN", "press Ctrl+C to exit\n")

    # ۳. اجرای ربات در حلقه (بلاک می‌شود)
    try:
        run_bot_loop()
    except KeyboardInterrupt:
        log("RUN", "goodbye")


if __name__ == "__main__":
    main()
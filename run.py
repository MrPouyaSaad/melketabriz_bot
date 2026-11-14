# run.py
"""
Run bot + admin panel server together.
=====================================
Just run:
    python run.py

Auto-restart: if restart.flag is created in the project folder (from the panel),
the bot stops and starts again.

The browser does NOT open automatically — the panel URL is printed in the terminal.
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


def log(tag: str, msg: str):
    ts = time.strftime("%H:%M:%S")
    print(f"[{ts}] [{tag}] {msg}")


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
    """Run the panel server in a separate thread."""
    def _run():
        time.sleep(1)
        os.chdir(BASE_DIR)
        try:
            subprocess.call([sys.executable, str(SERVER_SCRIPT)])
        except Exception as e:
            log("SERVER", f"panel server failed: {e}")
    t = threading.Thread(target=_run, daemon=True)
    t.start()


def run_bot_loop():
    """Run the bot in a loop (restarts on restart flag)."""
    log("BOT", "bot is running...")
    while True:
        try:
            ret = subprocess.call([sys.executable, str(BOT_SCRIPT)])
            restart_flag = BASE_DIR / "restart.flag"
            if restart_flag.exists():
                try:
                    restart_flag.unlink()
                except Exception:
                    pass
                log("BOT", "restarting bot...")
                time.sleep(1)
                continue
            log("BOT", f"bot exited with code {ret}")
            break
        except KeyboardInterrupt:
            log("BOT", "stopped by user")
            break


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

    log("RUN", "starting...")

    run_admin_server()
    time.sleep(2)

    print("\n" + "-" * 60)
    log("PANEL", "http://127.0.0.1:8000  (open manually in your browser)")
    log("BOT", "running in this terminal")
    print("-" * 60)
    log("RUN", "press Ctrl+C to exit\n")

    try:
        run_bot_loop()
    except KeyboardInterrupt:
        log("RUN", "goodbye")


if __name__ == "__main__":
    main()
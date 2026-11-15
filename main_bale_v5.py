# main_bale_v5.py
"""
نقطه ورود ساده — از bot.main استفاده می‌کند.
"""

import asyncio
from bot.main import main
# main_bale_v5.py
import sys

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass




if __name__ == "__main__":
    asyncio.run(main())
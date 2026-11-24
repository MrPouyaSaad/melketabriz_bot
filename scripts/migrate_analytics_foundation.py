"""Explicit additive analytics-only migration. Does not initialize runtime data."""
import os
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))


def main():
    from intelligence.store import Store
    from core.settings import DATABASE_URL
    store=Store(os.getenv("ANALYTICS_DATABASE_URL",DATABASE_URL))
    try:
        store.migrate()
        print("ANALYTICS_MIGRATION: PASS (analytics metadata only; no runtime rows changed)")
    finally: store.close()


if __name__=="__main__": main()

"""Idempotent, additive migration; only six new radar tables are created.

Run against an explicitly selected non-production database during development.
No feature is enabled, no existing row or column is changed.
"""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core.db import engine
from core.golden_models import TABLES


def main():
    for model in TABLES:
        model.__table__.create(engine, checkfirst=True)
    print("GOLDEN_RADAR_MIGRATION: PASS (six additive tables; no existing data changed)")


if __name__ == "__main__":
    main()

"""Explicit additive migration; run with an operator-selected DATABASE_URL."""
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core.db import engine
from core.models import PanelSession

if __name__ == "__main__":
    PanelSession.__table__.create(engine, checkfirst=True)
    engine.dispose()
    print("PANEL_SESSIONS: additive migration complete")

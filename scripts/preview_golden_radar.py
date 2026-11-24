"""Disposable local radar UI fixture. Never connects to existing databases/APIs.

Run directly; open http://127.0.0.1:8098/login and use radar-admin /
radar-local-preview. These credentials exist ONLY in the disposable fixture.
"""
from pathlib import Path
import sys
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import smoke_golden_radar as fixture
from core.security import hash_password


def main():
    import uvicorn
    fixture.ServiceTests.setUpClass()
    with fixture.session_scope() as db:
        owner = db.get(fixture.Owner, fixture.ServiceTests.admin["owner_id"])
        owner.password_hash = hash_password("radar-local-preview")
    actor = fixture.ServiceTests.admin
    with patch.object(fixture.radar.selection, "select_codes", side_effect=fixture.selected):
        rows = fixture.radar.analyze("radar_a", actor, ["48003", "58629", "33445", "77788"])["items"]
        for index, row in enumerate(rows[:3]):
            assessment = fixture.complete()
            if index == 2:
                assessment["factors"]["visit"]["status"] = "impossible"
            fixture.radar.revise("radar_a", actor, row["id"], 1, action="draft", assessment=assessment)
            if index == 0:
                fixture.radar.revise("radar_a", actor, row["id"], 2, action="confirm", classification="confirmed_golden", reason="تأیید آزمایشی برای پیش‌نمایش محلی")
        print("ISOLATED RADAR PREVIEW http://127.0.0.1:8098/login", flush=True)
        uvicorn.run(fixture.web.app, host="127.0.0.1", port=8098, log_level="warning")


if __name__ == "__main__":
    try:
        main()
    finally:
        fixture.engine.dispose()
        fixture.TEMP.cleanup()

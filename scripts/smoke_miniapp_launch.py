"""No-network checks for Mini App button and local-browser launch contracts."""
from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

TEMP = tempfile.TemporaryDirectory(prefix="advisor24-miniapp-launch-")
ROOT = Path(__file__).resolve().parents[1]
os.environ.update(
    DATABASE_URL=f"sqlite:///{(Path(TEMP.name) / 'miniapp.sqlite').as_posix()}",
    TOKEN_ENCRYPTION_KEY="",
    APP_SECRET_KEY="miniapp-launch-test-secret",
    APP_BASE_URL="http://127.0.0.1:8080",
    MINIAPP_BASE_URL="http://127.0.0.1:8080",
    BOT_ENVIRONMENT="test",
)
sys.path.insert(0, str(ROOT))

from baleRobot import InlineKeyboardMarkup  # noqa: E402
from baleRobot._serializers import dump_params  # noqa: E402
from bot import keyboards  # noqa: E402
from bot.flows import management  # noqa: E402
from core import management_access as access  # noqa: E402


class Tenant:
    bot_id = "test_bot"


class FakeDB:
    pass


@contextmanager
def fake_scope():
    yield FakeDB()


def test_inline_web_app_payload() -> None:
    actor = access.Actor(bale_id="101")
    with patch.object(management, "_check_selected"), \
            patch.object(management, "session_scope", fake_scope), \
            patch.object(management.service, "tenant_for", return_value=Tenant()), \
            patch.object(management.access, "require"), \
            patch.object(management, "is_bale_web_app_url", return_value=True), \
            patch.object(management, "_runtime_fingerprint", return_value=b"synthetic-fingerprint"), \
            patch.object(management, "issue_launch", return_value="https://miniapp.example/miniapp/links?launch=SAFE"):
        button = management.miniapp_button(actor, "links")
    markup = keyboards.kb([[button]])
    assert isinstance(markup, InlineKeyboardMarkup)
    payload, _ = dump_params({"reply_markup": markup})
    serialized = payload["reply_markup"]["inline_keyboard"][0][0]
    assert serialized == {
        "text": "🚀 باز کردن لینک‌ساز",
        "web_app": {"url": "https://miniapp.example/miniapp/links?launch=SAFE"},
    }


def test_local_callback_issues_challenged_url() -> None:
    actor = access.Actor(bale_id="101")
    sent: list[str] = []

    async def capture(_chat, text, **_kwargs):
        sent.append(text)

    with patch.object(management, "_check_selected"), \
            patch.object(management, "source_bot_id", return_value="test_bot"), \
            patch.object(management, "bot_id", return_value="test_bot"), \
            patch.object(management, "session_scope", fake_scope), \
            patch.object(management.service, "tenant_for", return_value=Tenant()), \
            patch.object(management.access, "require"), \
            patch.object(management, "_runtime_fingerprint", return_value=b"synthetic-fingerprint"), \
            patch.object(management, "issue_launch", return_value="http://127.0.0.1:8080/miniapp/links?launch=SAFE"), \
            patch.object(management, "send_text", capture):
        asyncio.run(management.perform(101, actor, "miniapp.local", {"feature": "links"}))

    assert len(sent) == 1
    assert "launch=SAFE" in sent[0]
    assert "http://127.0.0.1:8080/miniapp/links\n" not in sent[0]


if __name__ == "__main__":
    test_inline_web_app_payload()
    test_local_callback_issues_challenged_url()
    print("MINIAPP_LAUNCH_SMOKE: PASS (web_app serialization and challenged local-browser fallback)")

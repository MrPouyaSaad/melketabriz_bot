"""Focused regression checks for the advisor-owner menu and authorization."""
from __future__ import annotations

import asyncio
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def labels(markup):
    return [getattr(button, "text", str(button)) for row in getattr(markup, "keyboard", []) for button in row]


def test_menu_scope():
    from bot import config_loader as cfg, owner_features
    from bot.keyboards import main_reply

    cfg.load_config()
    owner_features.verified_owner = lambda user_id=None: False
    assert len(labels(main_reply())) == 5
    owner_features.verified_owner = lambda user_id=None: True
    current = labels(main_reply())
    assert len(current) == 5
    assert "📊 آمار بات" not in current and "⚙️ تنظیمات من" not in current


def test_real_stats_are_scoped_files():
    from bot.owner_features import legacy_file_stats

    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        (root / "users.jsonl").write_text(
            '{"user_id":"1"}\n{"user_id":"1"}\n{"user_id":"2"}\n', encoding="utf-8"
        )
        (root / "messages.jsonl").write_text(
            '{"chat_id":"1"}\n{"chat_id":"2"}\n', encoding="utf-8"
        )
        assert legacy_file_stats(root) == (2, 2)


def test_owner_message_requires_authorization():
    import bot.handler as handler
    from bot.state import get_state

    sent = []
    old_send, old_auth = handler.send_text, handler.verified_owner
    old_save_user, old_save_message = handler._save_user, handler._save_message

    async def fake_send(_chat_id, text, **_kwargs):
        sent.append(text)

    try:
        handler.send_text = fake_send
        handler.verified_owner = lambda user_id=None: False
        handler._save_user = lambda **_kwargs: None
        handler._save_message = lambda _chat_id: None
        msg = SimpleNamespace(
            text="📊 آمار بات", chat_id=91, message_id=1,
            from_user=SimpleNamespace(id=91, first_name="کاربر", username="", last_name=""),
        )
        asyncio.run(handler.handle_message(msg, update_key="owner-denied"))
        assert sent and "تعداد کاربران یکتا" not in sent[-1]
        get_state(91).reset_forms()
    finally:
        handler.send_text, handler.verified_owner = old_send, old_auth
        handler._save_user, handler._save_message = old_save_user, old_save_message


if __name__ == "__main__":
    test_menu_scope()
    test_real_stats_are_scoped_files()
    test_owner_message_requires_authorization()
    print("PASS owner menu scope, real file stats, and unauthorized access")

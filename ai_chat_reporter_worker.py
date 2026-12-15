"""Standalone polling worker for the dedicated AI Chat reporter bot."""
from __future__ import annotations

import asyncio
import signal

from baleRobot import AsyncBaleClient
from sqlalchemy import select

from bot.reporter_handler import handle_update
from core.db import init_db, session_scope
from core.app_logging import install_database_logging, record_log
from core.models import ReporterBot
from core.security import decrypt_ai_chat_reporter_token


async def _credentials():
    with session_scope() as db:
        row = db.scalar(select(ReporterBot).where(ReporterBot.singleton_key == "ai_chat"))
        if (not row or row.status != "active" or row.connection_status != "verified"
                or not row.token_ciphertext or not row.bale_bot_id):
            return None
        return decrypt_ai_chat_reporter_token(row.token_ciphertext), row.token_ciphertext, str(row.bale_bot_id)


async def main():
    init_db()
    install_database_logging("ai_chat_reporter")
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop.set)
        except NotImplementedError:
            pass
    while not stop.is_set():
        client = None
        try:
            credentials = await _credentials()
            if credentials is None:
                await asyncio.wait_for(stop.wait(), timeout=5)
                continue
            token, ciphertext, reporter_id = credentials
            client = AsyncBaleClient(token)
            identity = await client.get_me()
            if str(identity.id) != reporter_id:
                raise RuntimeError("AI Chat reporter identity does not match registration")
            offset = 0
            while not stop.is_set():
                updates = await client.get_updates(offset=offset, timeout=30)
                with session_scope() as db:
                    current = db.scalar(select(ReporterBot).where(ReporterBot.singleton_key == "ai_chat"))
                    if (not current or current.status != "active" or current.token_ciphertext != ciphertext
                            or str(current.bale_bot_id or "") != reporter_id):
                        break
                for update in updates:
                    offset = update.update_id + 1
                    await handle_update(update, client, expected_reporter_id=reporter_id)
                try:
                    from core.reporter_control import heartbeat, maybe_send_scheduled_report
                    heartbeat("ai_chat")
                    await maybe_send_scheduled_report("ai_chat")
                except Exception:
                    pass
        except asyncio.TimeoutError:
            pass
        except Exception as exc:
            record_log(level="ERROR", category="ai_chat_reporter.worker", bot_id="__ai_chat_reporter__",
                       message=f"AI Chat reporter cycle failed: {type(exc).__name__}")
        finally:
            if client is not None:
                try:
                    await client.aclose()
                except Exception:
                    pass


if __name__ == "__main__":
    asyncio.run(main())

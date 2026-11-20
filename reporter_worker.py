"""Standalone polling intake for the platform-level reporter bot.

It only captures verified owners' private ``/start`` destinations. It is not a
tenant runtime and never handles customer/property menus.
"""
from __future__ import annotations

import asyncio
import signal

from baleRobot import AsyncBaleClient
from sqlalchemy import select

from bot.reporter_handler import handle_update
from core.db import init_db, session_scope
from core.app_logging import install_database_logging
from core.models import ReporterBot
from core.security import decrypt_token


async def main() -> None:
    init_db()
    install_database_logging()
    with session_scope() as db:
        reporter = db.scalar(select(ReporterBot).where(ReporterBot.singleton_key == "central"))
        if not reporter or reporter.status != "active" or not reporter.token_ciphertext:
            raise RuntimeError("central reporter is not active")
        token = decrypt_token(reporter.token_ciphertext)
        ciphertext = reporter.token_ciphertext
        registered_bot_id = str(reporter.bale_bot_id or "")
    client = AsyncBaleClient(token)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop.set)
        except NotImplementedError:
            pass
    offset = 0
    try:
        identity = await client.get_me()
        if str(identity.id) != registered_bot_id:
            raise RuntimeError("reporter identity does not match registration")
        while not stop.is_set():
            updates = await client.get_updates(offset=offset, timeout=30)
            with session_scope() as db:
                current = db.scalar(select(ReporterBot).where(ReporterBot.singleton_key == "central"))
                if not current or current.token_ciphertext != ciphertext:
                    break
            for update in updates:
                offset = update.update_id + 1
                try:
                    await handle_update(update, client, expected_reporter_id=registered_bot_id)
                except Exception as exc:
                    # One malformed update must not stop intake for other owners.
                    from core.app_logging import record_log
                    record_log(level="ERROR", category="reporter.update", bot_id="__reporter__", message="reporter update handling failed", technical_detail=exc)
                    continue
    finally:
        try:
            await client.aclose()
        except Exception:
            pass


if __name__ == "__main__":
    asyncio.run(main())

"""Standalone polling intake for the platform-level reporter bot."""
from __future__ import annotations

import asyncio
import signal

from baleRobot import AsyncBaleClient
from sqlalchemy import select

from bot.reporter_handler import handle_update
from core.db import init_db, session_scope
from core.app_logging import install_database_logging, record_log
from core.models import ReporterBot
from core.security import decrypt_token


async def _reporter_credentials() -> tuple[str, str, str] | None:
    with session_scope() as db:
        reporter = db.scalar(select(ReporterBot).where(ReporterBot.singleton_key == "central"))
        if (not reporter or reporter.status != "active"
                or reporter.connection_status != "verified"
                or not reporter.token_ciphertext or not reporter.bale_bot_id):
            return None
        ciphertext = reporter.token_ciphertext
        reporter_id = str(reporter.bale_bot_id)
    return decrypt_token(ciphertext), ciphertext, reporter_id


async def _poll_registered_reporter(client, stop: asyncio.Event,
                                    ciphertext: str, reporter_id: str) -> None:
    identity = await client.get_me()
    if str(identity.id) != reporter_id:
        raise RuntimeError("reporter identity does not match registration")
    offset = 0
    while not stop.is_set():
        updates = await client.get_updates(offset=offset, timeout=30)
        with session_scope() as db:
            current = db.scalar(select(ReporterBot).where(ReporterBot.singleton_key == "central"))
            if (not current or current.status != "active"
                    or current.connection_status != "verified"
                    or current.token_ciphertext != ciphertext
                    or str(current.bale_bot_id or "") != reporter_id):
                return
        for update in updates:
            offset = update.update_id + 1
            try:
                await handle_update(update, client, expected_reporter_id=reporter_id)
            except Exception as exc:
                record_log(
                    level="ERROR",
                    category="reporter.update",
                    bot_id="__reporter__",
                    message="reporter update handling failed",
                    technical_detail=exc,
                )
        try:
            from core.reporter_control import heartbeat, maybe_send_scheduled_report
            heartbeat("central")
            await maybe_send_scheduled_report("central")
        except Exception:
            pass


async def _wait_or_stop(stop: asyncio.Event, seconds: float = 5) -> None:
    try:
        await asyncio.wait_for(stop.wait(), timeout=seconds)
    except asyncio.TimeoutError:
        pass


async def main() -> None:
    init_db()
    install_database_logging("reporter")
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
            credentials = await _reporter_credentials()
            if credentials is None:
                await _wait_or_stop(stop)
                continue
            token, ciphertext, reporter_id = credentials
            client = AsyncBaleClient(token)
            await _poll_registered_reporter(client, stop, ciphertext, reporter_id)
        except Exception as exc:
            record_log(
                level="ERROR",
                category="reporter.worker",
                bot_id="__reporter__",
                message=f"reporter worker cycle failed: {type(exc).__name__}",
                technical_detail=exc,
            )
        finally:
            if client is not None:
                try:
                    await client.aclose()
                except Exception:
                    pass
        await _wait_or_stop(stop)


if __name__ == "__main__":
    asyncio.run(main())

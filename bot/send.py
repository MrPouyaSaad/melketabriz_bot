# bot/send.py
"""
ارسال متن و آگهی به بله.
"""

import asyncio
from pathlib import Path

from baleRobot import InputMediaPhoto

from .formatting import format_property_local, format_share_template
from .images import download_property_images_sync, cleanup_dir
from .share_api import fetch_share_template

_client = None


def set_client(client):
    global _client
    _client = client


def get_client():
    return _client


def _log(msg: str):
    import time
    ts = time.strftime("%H:%M:%S")
    print(f"[{ts}] [SEND] {msg}")


async def send_text(chat_id, text, **kwargs):
    if _client is None:
        return None
    try:
        return await _client.send_message(chat_id, text, **kwargs)
    except Exception as e:
        _log(f"send_text failed (chat={chat_id}): {e}")
        return None


async def typing(chat_id, delay=1.0):
    if _client is None:
        await asyncio.sleep(delay)
        return
    try:
        await _client.send_chat_action(chat_id, "typing")
    except Exception:
        pass
    await asyncio.sleep(delay)


async def send_property(prop, chat_id, header=None):
    """Send property with API template (formatted) or fallback."""
    if _client is None:
        return
    loop = asyncio.get_event_loop()
    code = str(prop.get("code", "?"))

    template = None
    try:
        template = await loop.run_in_executor(
            None, fetch_share_template, code)
    except Exception as e:
        _log(f"code {code}: share fetch failed: {e}")

    if template:
        text = format_share_template(template, code, prop)
    else:
        text = format_property_local(prop)

    if header:
        text = f"{header}\n{text}"

    # Template-only (no images available)
    if prop.get("template_only") or not prop.get("images"):
        await send_text(chat_id, text)
        return

    images, save_dir = [], ""
    sent_media = False
    try:
        images, save_dir = await loop.run_in_executor(
            None, download_property_images_sync, prop)
        if images:
            if len(images) > 1:
                try:
                    media = [InputMediaPhoto(Path(p), caption=text if i == 0 else None)
                             for i, p in enumerate(images)]
                    await _client.send_media_group(chat_id, media)
                    sent_media = True
                except Exception as e:
                    _log(f"code {code}: album failed: {e}")
            if not sent_media:
                for i, path in enumerate(images):
                    try:
                        with open(path, "rb") as f:
                            if i == 0:
                                await _client.send_photo(chat_id, f, caption=text)
                            else:
                                await _client.send_photo(chat_id, f)
                        sent_media = True
                        break
                    except Exception as e:
                        _log(f"code {code}: single photo {i+1} failed: {e}")
        if not sent_media:
            await send_text(chat_id, text)
    except Exception as e:
        _log(f"code {code}: property send failed: {e}")
        await send_text(chat_id, text)
    finally:
        cleanup_dir(save_dir)
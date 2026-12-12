"""Shared listing post, based on the existing Telegram publisher preview."""
import os
import re
from urllib.parse import urlsplit

import httpx

from property_mcp_impl.delivery import bale_call, message_ids


def prepare_post(code, telegram_preview, fetch_payload):
    if not re.fullmatch(r"[0-9]{3,32}", code):
        raise ValueError("invalid property code")
    preview = telegram_preview(code)
    payload = fetch_payload(code)
    prop = payload.get("property", {})
    photos = payload.get("images")
    caption = preview.get("caption")
    if (preview.get("dry_run") is not True or str(preview.get("code")) != code
            or str(payload.get("code")) != code or str(prop.get("code")) != code
            or prop.get("is_published") is not True
            or not isinstance(caption, str) or not caption.strip()
            or not isinstance(photos, list) or preview.get("image_count") != len(photos)):
        raise ValueError("Telegram preview or matching published payload unavailable")
    links = [line for line in caption.splitlines() if line in {
        f"https://melketabriz.com/p/{code}", f"https://www.melketabriz.com/p/{code}",
    }]
    if len(links) != 1:
        raise ValueError("no verified listing link in Telegram preview")
    for photo in photos:
        parsed = urlsplit(photo)
        if (parsed.scheme != "https" or parsed.hostname != "advisor24.ir"
                or parsed.username or parsed.password or parsed.port not in (None, 443)
                or not parsed.path.startswith(f"/property-media/{code}/") or parsed.query or parsed.fragment):
            raise ValueError("unexpected publisher media URL")
    # Preserve the existing public office contact; never forward unvetted
    # contacts that appear in source-supplied caption fragments.
    import unicodedata
    digits = "".join(str(unicodedata.decimal(c)) if c.isdecimal() else c for c in caption)
    for line in digits.splitlines():
        compact = re.sub(r"[\s()\-\u200c\u200e\u200f]", "", line)
        numbers = re.findall(r"(?<![0-9])(?:(?:\+98|0098)9[0-9]{9}|0[1-9][0-9]{9})(?![0-9])", compact)
        if numbers and (numbers != ["09143148717"] or line != "📞 شماره: 09143148717"):
            raise ValueError("unverified contact in Telegram caption")
    limitations = []
    source_count = prop.get("raw", {}).get("imageCount")
    if type(source_count) is not int or source_count != len(photos):
        limitations.append("source_gallery_completeness_unverified")
    if not photos or len(photos) > 10 or len(caption.encode("utf-16-le")) // 2 > 1024:
        limitations.append("bale_media_or_caption_limit")
    if len(photos) != 1:
        limitations.append("whatsapp_multi_photo_preview_unverified")
    return {
        "code": code, "title": prop.get("title"), "area": prop.get("area"),
        "public_url": links[0], "caption": caption, "photos": photos,
        "telegram": "existing_publisher", "bale": "preview", "whatsapp": "preview_ready",
        "limitations": limitations,
    }


def publisher_payload(code):
    try:
        response = httpx.get(f"https://advisor24.ir/property-publish/payload/{code}", timeout=20)
        response.raise_for_status()
        return response.json()
    except Exception:
        raise ValueError("existing publisher payload unavailable") from None


def public_target():
    if os.getenv("ADVISOR24_BALE_PUBLIC_SEND_ENABLED") != "1":
        return None
    token = os.getenv("ADVISOR24_BALE_PUBLIC_TOKEN", "").strip()
    chat = os.getenv("ADVISOR24_BALE_PUBLIC_CHANNEL_ID", "").strip()
    if not token or not re.fullmatch(r"-?[1-9][0-9]*", chat):
        return None
    try:
        channel = bale_call(token, "getChat", payload={"chat_id": chat})
        bot = bale_call(token, "getMe")
        member = bale_call(token, "getChatMember", payload={"chat_id": chat, "user_id": bot["id"]})
        if (str(channel.get("id")) == chat and channel.get("type") == "channel"
                and bot.get("is_bot") is True and str(member.get("user", {}).get("id")) == str(bot["id"])
                and (member.get("status") == "creator" or
                     member.get("status") == "administrator" and member.get("can_post_messages") is True)):
            return token, chat
    except Exception:
        pass
    return None


def deliver_public(post, ledger, target, call=bale_call):
    if target is None:
        return "destination_unverified"
    if any(issue in post["limitations"] for issue in
           ("bale_media_or_caption_limit", "source_gallery_completeness_unverified")):
        return "media_limit"
    token, chat = target
    photos, caption = post["photos"], post["caption"]

    def send():
        if len(photos) == 1:
            result = call(token, "sendPhoto", payload={"chat_id": chat, "photo": photos[0], "caption": caption})
        else:
            media = [{"type": "photo", "media": photo} for photo in photos]
            media[0]["caption"] = caption
            result = call(token, "sendMediaGroup", payload={"chat_id": chat, "media": media})
        return message_ids(result, len(photos))

    return ledger.deliver(post["code"], "bale_public", "post", [chat, caption, photos], send)

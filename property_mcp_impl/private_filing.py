"""Private delivery through the existing active central Bale reporter."""
import hashlib
import os

from property_mcp_impl.delivery import bale_call, message_ids
from property_mcp_impl.filing_report import render_report


def verified_target():
    if os.getenv("ADVISOR24_BALE_FILING_SEND_ENABLED") != "1":
        return None
    from sqlalchemy import select
    from core.db import session_scope
    from core.models import BaleOwnerIdentity, ReporterBot
    from core.org_core import ORG_ID, Organization
    from core.reporter import _valid_owner_identity
    from core.security import decrypt_token

    owner_id = os.getenv("ADVISOR24_FILING_HOSSEIN_OWNER_ID", "")
    if not owner_id.isdecimal():
        return None
    with session_scope() as db:
        org = db.get(Organization, ORG_ID)
        if not org or org.owner_id != int(owner_id):
            return None
        bot = db.scalar(select(ReporterBot).where(ReporterBot.singleton_key == "central"))
        if (not bot or bot.status != "active" or bot.connection_status != "verified"
                or not bot.verified_at or not bot.bale_bot_id or not bot.token_ciphertext):
            return None
        candidates = db.scalars(select(BaleOwnerIdentity).where(
            BaleOwnerIdentity.owner_id == int(owner_id), BaleOwnerIdentity.reporter_enabled.is_(True),
            BaleOwnerIdentity.reporter_bot_id == bot.bale_bot_id)).all()
        verified = [identity for identity in candidates
                    if identity.reporter_chat_id and _valid_owner_identity(db, identity, bot.bale_bot_id)]
        if len(verified) != 1:
            return None
        identity = verified[0]
        chat, user_id, bot_id = identity.reporter_chat_id, identity.bale_user_id, bot.bale_bot_id
        token = decrypt_token(bot.token_ciphertext)
    bot_info = bale_call(token, "getMe")
    chat_info = bale_call(token, "getChat", payload={"chat_id": chat})
    if (chat_info.get("type") != "private" or str(chat_info.get("id")) != chat or chat != user_id
            or str(bot_info.get("id")) != bot_id or bot_info.get("is_bot") is not True):
        return None
    return token, chat


def deliver_report(report, ledger, target, call=bale_call):
    if report is None or report["status"] != "complete":
        return {"status": "report_unavailable_or_incomplete"}
    if target is None:
        return {"status": "destination_unverified"}
    text, photo = render_report(report)
    token, chat = target
    report_id = report["report_id"]

    def send_text():
        return message_ids(call(token, "sendMessage", payload={"chat_id": chat, "text": text}), 1)

    def send_photo():
        return message_ids(call(token, "sendPhoto", payload={"chat_id": chat},
                                files={"photo": ("filing-report.png", photo, "image/png")}), 1)

    text_status = ledger.deliver(report_id, "bale_private_filing", "text", [chat, text], send_text)
    photo_status = ledger.deliver(report_id, "bale_private_filing", "photo",
                                  [chat, hashlib.sha256(photo).hexdigest()], send_photo)
    statuses = {"text": text_status, "photo": photo_status}
    return {"report_id": report_id, **statuses,
            "status": "sent" if all(value in {"sent", "already_sent"} for value in statuses.values())
            else "not_confirmed"}

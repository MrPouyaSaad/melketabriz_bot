"""Turn-aware Content Creator conversation using the existing bot transport."""
from __future__ import annotations

import asyncio
import json
import secrets

from core import content_creator as creator

FIELDS = [
    ("region", "منطقه"), ("area", "متراژ"), ("age", "سن بنا"),
    ("floor", "طبقه"), ("rooms", "تعداد اتاق"), ("price", "قیمت"),
    ("details", "امکانات و سایر توضیحات"),
]
WELCOME = "✍️ دستیار تولید محتوای ملک\n\nبرای تولید متن تبلیغاتی حرفه‌ای، مشخصات ملک را وارد کنید."
FAILURE = "متأسفانه تولید محتوا انجام نشد. اطلاعات شما محفوظ است؛ دوباره تلاش کنید."


def management():
    from . import management as module
    return module


def key(chat, actor):
    m = management()
    return (m.source_bot_id(), m.bot_id(), actor.bale_id, str(chat))


def new_session():
    return {"id": secrets.token_hex(8), "revision": 0, "step": "entry",
            "selected": {}, "raw": "", "analyzed_raw": "", "analysis_summary": "", "fields": {}, "other": "", "result": "",
            "busy": False, "lock": asyncio.Lock(), "keyboard_message_id": None,
            "correction": "", "copy": None, "field_index": 0, "message_ids": set(),
            "last_assistant_message_id": None, "last_user_message_id": None,
            "user_message_ids": set(), "assistant_turn_user_id": None}


def session(chat, actor):
    return management()._content_sessions.get(key(chat, actor))


def leave(chat, actor):
    """Explicit navigation out of this module ends its text routing."""
    m = management()
    ended = m._content_sessions.pop(key(chat, actor), None)
    draft_key = m._content_key(chat, actor)
    draft = m._inputs.get(draft_key)
    if draft and draft[1].startswith("content."):
        m._inputs.pop(draft_key, None)
    if ended:
        m._screen_messages.pop(draft_key, None)


def buttons(actor, sess, actions):
    m = management()
    rows, pair = [], []
    for label, operation, data, *wide in actions:
        payload = {**data, "_session": sess["id"], "_revision": sess["revision"]}
        button = (label, m.callback(actor, operation, payload))
        if wide and wide[0]:
            if pair:
                rows.append(pair)
                pair = []
            rows.append([button])
        else:
            pair.append(button)
            if len(pair) == 2:
                rows.append(pair)
                pair = []
    if pair:
        rows.append(pair)
    return m.kb(rows)


def edit_failure(exc):
    description = str(exc).lower()
    if "message is not modified" in description or "message not modified" in description:
        return "unchanged"
    if any(part in description for part in ("message to edit not found", "message can't be edited",
                                            "message can not be edited", "message_id_invalid")):
        return "missing"
    return "unknown"


async def say(chat, actor, sess, text, actions=(), *, append=False):
    """Edit only the assistant response belonging to the current user turn."""
    m = management()
    sess["revision"] += 1
    markup = buttons(actor, sess, actions)
    message_id = sess["last_assistant_message_id"]
    if message_id is not None and not append:
        try:
            return await m.get_client().edit_message_text(
                chat_id=chat, message_id=message_id, text=text, reply_markup=markup)
        except Exception as exc:
            failure = edit_failure(exc)
            if failure == "unchanged":
                sess["revision"] -= 1
                return
            m._lifecycle_log("management.content.edit_failed", level="WARNING",
                             error_type=type(exc).__name__, technical_detail=failure)
            if failure != "missing":
                # An uncertain transport failure may have applied the edit. A
                # blind send here would duplicate the assistant response.
                raise
    result = await m.send_text(chat, text, reply_markup=markup)
    # Do not let the management menu later overwrite a completed content message.
    sess["keyboard_message_id"] = getattr(result, "message_id", None)
    sess["last_assistant_message_id"] = sess["keyboard_message_id"]
    sess["assistant_turn_user_id"] = sess["last_user_message_id"]
    if sess["keyboard_message_id"] is not None:
        sess["message_ids"].add(sess["keyboard_message_id"])
    m._screen_messages.pop(m._content_key(chat, actor), None)
    return result


def exit_action():
    return ("خروج از محتواساز", "content.exit", {}, True)


async def entry(chat, actor, sess):
    sess["step"] = "entry"
    await say(chat, actor, sess, WELCOME, [
        ("توضیح یکجا", "content.combined", {}),
        ("ورود مرحله‌ای", "content.structured", {}),
        exit_action(),
    ])


async def advantages(chat, actor, sess, *, keyboard_only=False):
    m = management()
    sess["step"] = "advantages"
    actions = [(("✓ " if option_id in sess["selected"] else "▫️ ") + label,
                "content.advantage", {"id": option_id})
               for option_id, label in creator.ADVANTAGES]
    actions += [
        ("تأیید و تولید محتوا", "content.confirm", {}, True),
        ("پاک‌کردن انتخاب‌ها", "content.clear", {}),
        ("بازگشت", "content.property", {}),
        exit_action(),
    ]
    if keyboard_only and sess["keyboard_message_id"]:
        sess["revision"] += 1
        client = m.get_client()
        try:
            await client.edit_message_reply_markup(
                chat_id=chat, message_id=sess["keyboard_message_id"],
                reply_markup=buttons(actor, sess, actions))
            return
        except Exception as exc:
            if edit_failure(exc) == "unchanged":
                sess["revision"] -= 1
                return
            m._lifecycle_log("management.content.keyboard_fallback", level="WARNING",
                             error_type=type(exc).__name__)
    summary = sess.get('analysis_summary', '')
    prompt = (("برداشت من از توضیحات شما:\n" + summary +
               "\n\nمزیت‌های شناسایی‌شده علامت خورده‌اند. مشخصات و انتخاب‌ها را بررسی کنید؛ برای اصلاح مشخصات «بازگشت» را بزنید.")
              if summary else "مزیت‌های معماری ملک را انتخاب کنید.")
    chunks = creator.split_message(prompt)
    for index, chunk in enumerate(chunks):
        await say(chat, actor, sess, chunk,
                  actions if index == len(chunks) - 1 else (), append=index > 0)


async def ask_field(chat, actor, sess):
    index = sess["field_index"]
    _, label = FIELDS[index]
    sess["step"] = "field"
    management().input_step(chat, actor, "content.field")
    actions = [("رد کردن", "content.field.skip", {})]
    if index:
        actions.append(("فیلد قبل", "content.field.back", {}))
    actions += [("بازگشت", "content.property", {}), exit_action()]
    await say(chat, actor, sess, f"{label} را وارد کنید؛ اگر لازم نیست، «رد کردن» را بزنید.", actions)


def property_text(sess):
    if sess.get('analyzed_raw'):
        return sess['analyzed_raw']
    if sess["raw"]:
        return sess["raw"]
    return "\n".join(f"{label}: {sess['fields'][name]}" for name, label in FIELDS
                     if sess["fields"].get(name))


async def received(chat, actor, sess):
    if not property_text(sess).strip():
        sess["field_index"] = 0
        await say(chat, actor, sess, "حداقل یک مشخصه یا توضیح درباره ملک وارد کنید.",
                  [("توضیح یکجا", "content.combined", {}),
                   ("ورود مرحله‌ای", "content.structured", {}), exit_action()])
        return
    if sess['raw'] and not sess.get('analyzed_raw'):
        sess['busy'] = True
        sess['step'] = 'analyzing'
        try:
            await say(chat, actor, sess, "در حال بررسی مشخصات و شناسایی مزیت‌های ملک…")
            result = await creator.analyze(sess['raw'])
            if not management().can_manage(actor.bale_id):
                raise management().access.AccessDenied("دسترسی محتواساز تأیید نشد")
            if not result.get('ok'):
                sess['step'] = 'raw'
                management().input_step(chat, actor, 'content.raw')
                await say(chat, actor, sess,
                    creator.CONTENT_ERRORS.get(result.get('error_code'), FAILURE),
                    [("تحلیل دوباره", "content.analyze", {}),
                     ("ویرایش توضیحات", "content.combined", {}),
                     ("ورود مرحله‌ای", "content.structured", {}), exit_action()])
                return
            sess['analyzed_raw'] = result['raw']
            sess['analysis_summary'] = result['summary']
            sess['selected'] = result['selected']
            sess['other'] = ''
        except asyncio.CancelledError:
            sess['step'] = 'raw'
            raise
        finally:
            sess['busy'] = False
    await advantages(chat, actor, sess)


def result_actions():
    return [
        ("تولید مجدد", "content.regenerate", {}), ("اصلاح متن", "content.correct", {}),
        ("تغییر مزیت‌ها", "content.back.advantages", {}),
        ("تغییر مشخصات ملک", "content.property", {}),
        ("تأیید نهایی", "content.done", {}), ("خروج از محتواساز", "content.exit", {}),
    ]


async def generate(chat, actor, sess):
    m = management()
    if sess["busy"]:
        return
    if not property_text(sess).strip():
        await entry(chat, actor, sess)
        return
    sess["busy"] = True
    sess["step"] = "generating"
    try:
        await say(chat, actor, sess, "در حال تولید متن تبلیغاتی ملک هستم…")
        result = await creator.generate(property_text(sess),
            advantages=creator.advantages_text(sess["selected"], sess["other"]),
            previous=(json.dumps(sess['copy'],ensure_ascii=False,separators=(',',':'))
                      if sess.get('copy') else sess['result']) if sess['correction'] else '',
            correction=sess["correction"])
        # Permission revocation takes effect before exposing the generated text.
        if not m.can_manage(actor.bale_id):
            raise m.access.AccessDenied("دسترسی محتواساز تأیید نشد")
        if not isinstance(result, dict) or not result.get("ok") or not isinstance(result.get("text"), str) or not result["text"].strip():
            code = result.get("error_code", "invalid_response") if isinstance(result, dict) else "invalid_response"
            m._lifecycle_log("management.content.failed", level="WARNING", error_type=code)
            sess["step"] = "error"
            await say(chat, actor, sess, creator.CONTENT_ERRORS.get(code, FAILURE),
                      [("تلاش مجدد", "content.generate", {}), ("بازگشت", "content.back.advantages", {}),
                       exit_action()])
            return
        sess["result"] = result["text"].strip()
        sess['copy'] = result.get('copy')
        sess["correction"] = ""
        sess["step"] = "result"
        chunks = creator.split_message(sess["result"], limit=3500)
        for index, chunk in enumerate(chunks):
            await say(chat, actor, sess, chunk,
                      result_actions() if index == len(chunks) - 1 else (), append=index > 0)
        m._lifecycle_log("management.content.succeeded",
                         technical_detail="latency_ms=" + str(result.get("latency_ms", "unknown")))
    except m.access.AccessDenied:
        raise
    except asyncio.CancelledError:
        sess["step"] = "error"
        raise
    except Exception as exc:
        m._lifecycle_log("management.content.failed", level="ERROR", error_type=type(exc).__name__)
        sess["step"] = "error"
        await say(chat, actor, sess, FAILURE, [
            ("تلاش مجدد", "content.generate", {}), exit_action()])
    finally:
        sess["busy"] = False


async def dispatch(chat, actor, operation, data):
    m = management()
    if not m.can_manage(actor.bale_id):
        raise m.access.AccessDenied("دسترسی محتواساز تأیید نشد")
    current = session(chat, actor)
    if operation == "content":
        if current and current["step"] != "finished":
            return
        current = new_session()
        m._content_sessions[key(chat, actor)] = current
        m._inputs.pop(m._content_key(chat, actor), None)
        await entry(chat, actor, current)
        return
    if not current:
        await m.send_text(chat, "این نشست پایان یافته است؛ محتواساز را دوباره باز کنید.")
        return
    # Validate under the lock, so queued rapid clicks on an older revision do
    # not launch an additional request even when the poller dispatches serially.
    async with current["lock"]:
        if current["busy"]:
            return
        if data.get("_session") != current["id"] or data.get("_revision") != current["revision"]:
            return
        m._inputs.pop(m._content_key(chat, actor), None)
        if operation in {"content.exit", "content.back.menu", "content.done"}:
            final_text = "محتوا تأیید شد." if operation == "content.done" else "از محتواساز خارج شدید."
            if current["result"] and current["step"] == "result":
                final_text = creator.split_message(current["result"], limit=3500)[-1] + "\n\n" + final_text
            await say(chat, actor, current,
                      final_text,
                      [("محتوای جدید", "content.restart", {}), ("مدیریت و ابزارها", "menu", {})])
            current["step"] = "finished"
            # Leave completed copy untouched when management screen() resumes.
            m._screen_messages.pop(m._content_key(chat, actor), None)
            return
        if operation == "content.restart":
            current.update(id=secrets.token_hex(8), selected={}, raw="", fields={},
                           analyzed_raw="", analysis_summary="", other="", result="", correction="", copy=None, field_index=0)
            await entry(chat, actor, current)
        elif operation in {"content.property", "content.edit", "content.back.raw"}:
            await entry(chat, actor, current)
        elif operation == "content.combined":
            current["step"] = "raw"
            m.input_step(chat, actor, "content.raw")
            await say(chat, actor, current,
                "مشخصات ملک را یکجا بنویسید: منطقه، متراژ، سن بنا، طبقه، تعداد اتاق، قیمت و توضیحات. فقط موارد لازم را وارد کنید.",
                [("بازگشت", "content.property", {}), exit_action()])
        elif operation == "content.structured":
            current["field_index"] = 0
            current["raw"] = ""
            current['analyzed_raw'] = ''
            current['analysis_summary'] = ''
            current['selected'] = {}
            await ask_field(chat, actor, current)
        elif operation == 'content.analyze':
            await received(chat, actor, current)
        elif operation in {"content.field.skip", "content.field.back"}:
            if current["step"] != "field":
                return
            if operation.endswith("back"):
                current["field_index"] = max(0, current["field_index"] - 1)
            else:
                current["field_index"] += 1
            if current["field_index"] >= len(FIELDS):
                await received(chat, actor, current)
            else:
                await ask_field(chat, actor, current)
        elif operation in {"content.advantage", "content.clear"}:
            if current["step"] != "advantages":
                return
            if operation == "content.clear":
                current["selected"].clear()
            else:
                option = data.get("id")
                if option not in creator.ADVANTAGE_LABELS:
                    return
                if option in current["selected"]:
                    current["selected"].pop(option)
                else:
                    current["selected"][option] = True
            await advantages(chat, actor, current, keyboard_only=True)
        elif operation in {"content.back.advantages", "content.back.groups"}:
            await advantages(chat, actor, current)
        elif operation in {"content.confirm", "content.generate", "content.regenerate"}:
            if current["step"] not in {"advantages", "error", "result"}:
                return
            await generate(chat, actor, current)
        elif operation == "content.correct":
            if not current["result"]:
                return
            current["step"] = "correction"
            m.input_step(chat, actor, "content.correction")
            await say(chat, actor, current, "چه تغییری در متن می‌خواهید؟ مثلاً کوتاه‌تر، رسمی‌تر یا با شروع متفاوت.",
                      [("بازگشت به متن", "content.result", {}), exit_action()])
        elif operation == "content.result":
            current["step"] = "result"
            await say(chat, actor, current, current["result"], result_actions())


async def handle_text(chat, actor, step, text, *, user_message_id=None):
    m = management()
    if not m.can_manage(actor.bale_id):
        raise m.access.AccessDenied("دسترسی محتواساز تأیید نشد")
    sess = session(chat, actor)
    if not sess:
        await m.send_text(chat, "نشست محتواساز پایان یافته است؛ دوباره وارد شوید.")
        return
    async with sess["lock"]:
        if user_message_id is not None and user_message_id in sess["user_message_ids"]:
            return
        if user_message_id is not None:
            sess["user_message_ids"].add(user_message_id)
        sess["last_user_message_id"] = user_message_id
        # Freeze the completed assistant response before processing new input.
        sess["last_assistant_message_id"] = None
        sess["keyboard_message_id"] = None
        if sess["busy"]:
            return
        if not text.strip() or len(text) > 8000:
            m.input_step(chat, actor, step)
            await say(chat, actor, sess, "متن را بین ۱ تا ۸۰۰۰ نویسه وارد کنید.",
                      [("بازگشت", "content.property", {}), exit_action()])
            return
        if step == "content.raw" and sess["step"] == "raw":
            if sess["raw"] != text:
                # A correction draft must never carry facts from an older
                # property into the newly supplied property request.
                sess["result"] = ""
                sess['copy'] = None
                sess["correction"] = ""
            sess["raw"] = text
            sess['analyzed_raw'] = ''
            sess['analysis_summary'] = ''
            sess['selected'] = {}
            sess['other'] = ''
            sess["fields"] = {}
            await received(chat, actor, sess)
        elif step == "content.field" and sess["step"] == "field":
            name, _label = FIELDS[sess["field_index"]]
            if sess["fields"].get(name) != text:
                sess["result"] = ""
                sess['copy'] = None
                sess["correction"] = ""
            sess["fields"][name] = text
            sess["field_index"] += 1
            if sess["field_index"] == len(FIELDS):
                await received(chat, actor, sess)
            else:
                await ask_field(chat, actor, sess)
        elif step == "content.correction" and sess["step"] == "correction":
            sess["correction"] = text
            await generate(chat, actor, sess)
        elif step == "content.additional" and sess["step"] in {"advantages", "result", "error"}:
            sess["raw"] = (sess['raw'] or property_text(sess)) + "\n" + text
            sess['analyzed_raw'] = ''
            sess['analysis_summary'] = ''
            sess['result'] = ''
            sess['copy'] = None
            sess['correction'] = ''
            sess["fields"] = {}
            await received(chat, actor, sess)

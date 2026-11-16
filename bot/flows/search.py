# bot/flows/search.py
"""
جریان جستجوی دقیق — با PDF (HTML → PDF) و ارسال آگهی‌ها.
"""

import asyncio
import os
import time

from ..constants import WIZARD_TOTAL
from .. import constants as _const
from ..texts import txt, TEXTS
from ..money import parse_money, parse_int, to_fa, money_words, range_text
from ..state import get_state, display_name, is_rental, remember_property
from ..areas import (
    AREAS_GROUPS, ALL_AREAS, area_name,
    build_groups_menu_text, build_areas_menu_text,
)
from ..formatting import progress_text, summary_text
from ..send import send_text, typing, send_property, get_client
from ..keyboards import (
    trade_reply, ptype_reply, groups_selection_kb, groups_reply_keyboard,
    areas_of_groups_kb, areas_reply_keyboard, summary_reply,
    sending_reply, after_search_reply, continue_kb, pick_kb, rk, kb,
)
from ..api_client import fetch_properties, count_properties, parse_property
from ..images import get_executor
from ..formatting import build_search_summary
from ..state import UserState


def _log(tag: str, msg: str):
    ts = time.strftime("%H:%M:%S")
    print(f"[{ts}] [{tag}] {msg}")


# ============================================================
#  ساخت پارامترهای API
# ============================================================

def build_api_params(state: UserState) -> dict:
    params = {}
    if state.trade:
        mapping = {"خرید": "فروش", "رهن و اجاره": "رهن و اجاره"}
        params["tradeTypeName"] = mapping.get(state.trade, "فروش")

    if state.ptype and state.ptype != "any":
        ptype_config = {
            "آپارتمان": ("مسکونی", "آپارتمان"),
            "خانه": ("مسکونی", "خانه،حیاط،ویلایی"),
            "مغازه": ("تجاری-خدماتی", "مغازه"),
        }
        if state.ptype in ptype_config:
            btype, ptype_name = ptype_config[state.ptype]
            params["buildingTypeName"] = btype
            params["propertyTypeName"] = ptype_name
        else:
            params["buildingTypeName"] = "مسکونی"
            params["propertyTypeName"] = state.ptype

    if state.space_min is not None:
        params["inputs[space][gte]"] = state.space_min
    if state.space_max is not None:
        params["inputs[space][lte]"] = state.space_max
    price_key = "inputs[deposite_price]" if is_rental(state) else "inputs[totalPrice]"
    if state.price_min is not None:
        params[f"{price_key}[gte]"] = state.price_min
    if state.price_max is not None:
        params[f"{price_key}[lte]"] = state.price_max
    if state.area_ids:
        params["area"] = ",".join(state.area_ids)
    sort_key = "deposite_price" if is_rental(state) else "totalPrice"
    params["sort"] = f"-{sort_key}"
    return params


# ============================================================
#  پرسش‌ها
# ============================================================

async def ask_trade(chat_id, state):
    state.step = "trade"
    await send_text(
        chat_id,
        txt("search_intro"),
        reply_markup=rk([
            [TEXTS["search_trade_buy"]],
            [TEXTS["search_trade_back"]],
        ]),
    )


async def ask_ptype(chat_id, state):
    state.step = "ptype"
    await send_text(chat_id, txt("search_ptype_title"), reply_markup=ptype_reply())


async def ask_space(chat_id, state):
    state.step = "space_min"
    await send_text(
        chat_id,
        txt("search_space_min"),
        reply_markup=rk([[TEXTS["btn_back"]], [TEXTS["btn_menu"]]]),
    )


async def ask_space_max(chat_id, state):
    state.step = "space_max"
    await send_text(
        chat_id,
        f"✅ حداقل: *{to_fa(state.space_min)}* متر\n\n" + txt("search_space_max"),
        reply_markup=rk([
            [TEXTS["btn_any"]], [TEXTS["btn_back"]], [TEXTS["btn_menu"]]
        ]),
    )


async def ask_price(chat_id, state):
    state.step = "price_min"
    rental = is_rental(state)
    label = TEXTS["label_deposit"] if rental else TEXTS["label_price"]
    await send_text(
        chat_id,
        txt("search_price_min", label=label, HELP=TEXTS["error_money"]),
        reply_markup=rk([
            [TEXTS["btn_any"]], [TEXTS["btn_back"]], [TEXTS["btn_menu"]]
        ]),
    )


async def ask_price_max(chat_id, state):
    state.step = "price_max"
    rental = is_rental(state)
    label = TEXTS["label_deposit"] if rental else TEXTS["label_price"]
    await send_text(
        chat_id,
        f"💰 *حداکثر {label}* چقدر باشه؟\nعدد بنویس یا «مهم نیست» 👇",
        reply_markup=rk([
            [TEXTS["btn_any"]], [TEXTS["btn_back"]], [TEXTS["btn_menu"]]
        ]),
    )


async def send_groups_menu(chat_id, state):
    kb_rows = groups_selection_kb(state)
    await send_text(chat_id, build_groups_menu_text(state),
                    reply_markup=kb(kb_rows) if kb_rows else None)
    await send_text(
        chat_id,
        "👇 از کیبورد پایین استفاده کن:",
        reply_markup=rk([
            [TEXTS["btn_area_skip"]],
            [TEXTS["btn_groups_done"]],
            [TEXTS["btn_groups_clear"]],
            [TEXTS["btn_back"]],
            [TEXTS["btn_menu"]],
        ]),
    )


async def send_areas_menu(chat_id, state):
    kb_rows = areas_of_groups_kb(state)
    await send_text(chat_id, build_areas_menu_text(state),
                    reply_markup=kb(kb_rows) if kb_rows else None)
    await send_text(
        chat_id,
        "👇 از کیبورد پایین استفاده کن:",
        reply_markup=rk([
            [TEXTS["btn_back_groups"]],
            [TEXTS["btn_area_done"]],
            [TEXTS["btn_area_clear"]],
            [TEXTS["btn_menu"]],
        ]),
    )


async def ask_area(chat_id, state):
    state.step = "area_pick"
    state.area_step = "choose_groups"
    state.area_groups_selected = []
    state.area_ids = []
    await send_groups_menu(chat_id, state)


async def ask_summary(chat_id, state):
    state.step = "summary"
    await send_text(chat_id, summary_text(state), reply_markup=summary_reply())


# ============================================================
#  دریافت همه‌ی آگهی‌ها (pagination)
# ============================================================

async def _fetch_all_properties(state: UserState) -> list:
    """دریافت همه‌ی آگهی‌ها با pagination + جزئیات کامل."""
    from ..api_client import enrich_property

    loop = asyncio.get_event_loop()
    all_props = []
    page = 1
    total = state.send_total if state.send_total > 0 else 100

    while page <= 30:
        try:
            raw = await loop.run_in_executor(
                get_executor(),
                lambda p=page: fetch_properties(state.send_filters, p, 24))
        except Exception as e:
            _log("FETCH", f"page {page} failed: {e}")
            break

        if not raw.get("status"):
            break
        batch = [parse_property(p) for p in raw.get("list", [])]
        if not batch:
            break

        # ✅ دریافت جزئیات کامل برای هر آگهی
        for prop in batch:
            try:
                await loop.run_in_executor(
                    get_executor(),
                    enrich_property,
                    prop,
                )
            except Exception as e:
                _log("FETCH", f"enrich failed for {prop.get('code')}: {e}")

        all_props.extend(batch)
        _log("FETCH", f"page {page}: {len(batch)} items → total {len(all_props)}/{total}")

        if len(batch) < 24:
            break
        page += 1

    return all_props


# ============================================================
#  PDF — از همه‌ی آگهی‌ها
# ============================================================

async def _send_summary_pdf(properties: list, state: UserState, chat_id: int):
    """ساخت Word از همه‌ی آگهی‌ها و ارسال."""
    try:
        from ..word_export import create_properties_docx
    except ImportError as e:
        _log("DOCX", f"word_export not found: {e}")
        return

    if not properties:
        _log("DOCX", "no properties")
        return

    # اضافه کردن ptype
    for prop in properties:
        if not prop.get("ptype"):
            prop["ptype"] = state.ptype or ""

    _log("DOCX", f"building Word for {len(properties)} properties (ptype={state.ptype})...")

    loop = asyncio.get_event_loop()
    try:
        docx_path = await loop.run_in_executor(
            get_executor(),
            create_properties_docx,
            properties,
        )
    except Exception as e:
        _log("DOCX", f"create failed: {e}")
        return

    _log("DOCX", f"Word created: {docx_path}")

    cl = get_client()
    if not cl:
        return

    try:
        with open(docx_path, "rb") as f:
            await cl.send_document(
                chat_id,
                document=f,
                filename="properties.docx",
                caption=(
                    f"📄 *خلاصه‌ی آگهی‌های جستجو*\n"
                    f"تعداد: {to_fa(len(properties))} آگهی\n"
                    f"{'━' * 12}\n"
                    f"📤 حالا آگهی‌ها را یکی‌یکی می‌فرستم..."
                ),
            )
    except Exception as e:
        _log("DOCX", f"send_document failed: {e}")

    try:
        os.remove(docx_path)
    except Exception:
        pass
# ============================================================
#  ارسال نتایج
# ============================================================

async def _send_batch(state: UserState, chat_id: int):
    """ارسال یک batch از send_buffer."""
    if state.send_cancel:
        return 0, 0, True
    if not state.send_buffer:
        return 0, 0, False

    batch = state.send_buffer[:_const.BATCH_SIZE]
    state.send_buffer = state.send_buffer[_const.BATCH_SIZE:]

    sent = failed = 0
    for idx, prop in enumerate(batch):
        if state.send_cancel:
            state.send_buffer = batch[idx:] + state.send_buffer
            return sent, failed, True
        try:
            remember_property(state, prop)
            await send_property(prop, chat_id)
            state.visit_session_props.append(prop)
            sent += 1
            state.send_sent += 1
        except Exception as e:
            failed += 1
            state.send_failed += 1
            _log("SEND", f"batch item failed (code={prop.get('code')}): {e}")
        await asyncio.sleep(_const.SEND_DELAY)
    return sent, failed, False


async def run_send_session(user_id: int, chat_id: int):
    """ارسال آگهی‌ها یکی‌یکی (از send_buffer که قبلاً پر شده)."""
    state = get_state(user_id)
    state.send_active = True
    try:
        while not state.send_cancel:
            sent, failed, cancelled = await _send_batch(state, chat_id)
            if cancelled or state.send_cancel:
                break

            current = state.send_sent + state.send_failed
            remaining = max(0, state.send_total - current) if state.send_total > 0 else 0
            if remaining == 0 and not state.send_buffer:
                break
            if not state.send_buffer and remaining == 0:
                break

            try:
                cl = get_client()
                if cl:
                    await cl.send_message(
                        chat_id,
                        txt("search_batch_done",
                            n=to_fa(sent),
                            sent=to_fa(state.send_sent),
                            failed=to_fa(state.send_failed),
                            remaining=to_fa(remaining)),
                        reply_markup=continue_kb(),
                    )
            except Exception as e:
                _log("SEND", f"continue prompt failed: {e}")
            return

        await finalize_send(user_id, chat_id)
    except Exception as e:
        _log("SEND", f"session crashed: {e}")
        await finalize_send(user_id, chat_id, error=str(e))


async def finalize_send(user_id, chat_id, error=None):
    state = get_state(user_id)
    note = ""
    if state.send_cancel:
        note = TEXTS.get("search_final_cancel_note", "")
    if error:
        note = txt("search_final_error_note", error=error)
    cl = get_client()
    try:
        if cl:
            await cl.send_message(
                chat_id, txt("search_finalize") + note,
                reply_markup=after_search_reply(),
            )
    except Exception as e:
        _log("SEND", f"finalize failed: {e}")
    state.clear_send()


async def do_search(user_id, chat_id, state: UserState):
    """شروع جستجو: دریافت همه → PDF → ارسال یکی‌یکی."""
    if state.send_active:
        await send_text(chat_id, "⏳ ارسال قبلی در جریانه...")
        return

    state.clear_send()
    state.send_filters = build_api_params(state)
    state.send_page = 1
    state.send_buffer = []
    state.visit_session_props = []

    await send_text(chat_id, TEXTS["search_loading"], reply_markup=sending_reply())
    try:
        total = await asyncio.get_event_loop().run_in_executor(
            get_executor(), count_properties, state.send_filters)
        state.send_total = total
    except Exception as e:
        _log("SEARCH", f"count failed: {e}")
        state.send_total = -1

    if state.send_total <= 0:
        await send_text(chat_id, TEXTS["search_not_found"],
                        reply_markup=after_search_reply())
        return

    # 1. دریافت همه‌ی آگهی‌ها
    _log("SEARCH", f"fetching {state.send_total} properties...")
    all_props = await _fetch_all_properties(state)
    _log("SEARCH", f"fetched {len(all_props)} properties")

    if not all_props:
        await send_text(chat_id, TEXTS["search_not_found"],
                        reply_markup=after_search_reply())
        return

    # # 2. PDF از همه
    # try:
    #     await _send_summary_pdf(all_props, state, chat_id)
    # except Exception as e:
    #     _log("PDF", f"failed: {e}")

    # 3. شمارش و شروع ارسال
    await send_text(
        chat_id,
        txt("search_count_found",
            n=to_fa(state.send_total),
            batch=to_fa(_const.BATCH_SIZE),
            cancel=TEXTS["btn_cancel_send"]),
        reply_markup=sending_reply(),
    )

    # 4. پر کردن send_buffer با همه‌ی آگهی‌ها
    state.send_buffer = all_props[:]
    asyncio.create_task(run_send_session(user_id, chat_id))


# ============================================================
#  Wizard handler
# ============================================================

async def handle_area_pick(chat_id, state, text):
    if text == TEXTS["btn_back"]:
        if state.area_step == "choose_groups":
            await ask_price_max(chat_id, state)
            return
    if text == TEXTS["btn_area_skip"]:
        state.area_ids = []
        state.area_groups_selected = []
        await ask_summary(chat_id, state)
        return
    if text == TEXTS["btn_menu"]:
        state.reset_forms()
        from .start import _menu_back
        await _menu_back(chat_id)
        return
    if text == TEXTS["btn_back_groups"]:
        state.area_step = "choose_groups"
        await send_groups_menu(chat_id, state)
        return
    if text == TEXTS["btn_groups_done"]:
        if not state.area_groups_selected:
            await send_text(chat_id, "⚠️ هیچ گروهی انتخاب نکردی.",
                            reply_markup=rk([
                                [TEXTS["btn_area_skip"]],
                                [TEXTS["btn_groups_done"]],
                                [TEXTS["btn_groups_clear"]],
                                [TEXTS["btn_back"]],
                                [TEXTS["btn_menu"]],
                            ]))
            return
        state.area_step = "choose_areas"
        await send_areas_menu(chat_id, state)
        return
    if text == TEXTS["btn_groups_clear"]:
        state.area_groups_selected = []
        state.area_ids = []
        await send_groups_menu(chat_id, state)
        return
    if text == TEXTS["btn_area_done"]:
        if not state.area_ids:
            await send_text(chat_id, "⚠️ هیچ منطقه‌ای انتخاب نکردی.",
                            reply_markup=rk([
                                [TEXTS["btn_back_groups"]],
                                [TEXTS["btn_area_done"]],
                                [TEXTS["btn_area_clear"]],
                                [TEXTS["btn_menu"]],
                            ]))
            return
        await ask_summary(chat_id, state)
        return
    if text == TEXTS["btn_area_clear"]:
        state.area_ids = []
        await send_areas_menu(chat_id, state)
        return
    await send_text(chat_id, "از دکمه‌های روی پیام یا کیبورد پایین استفاده کن 👆")


async def handle_wizard(chat_id, user_id, state: UserState, text: str):
    step = state.step

    if step == "trade":
        if text == TEXTS["search_trade_back"]:
            state.step = "idle"
            from .start import _menu_back
            await _menu_back(chat_id)
            return
        mapping = {TEXTS["search_trade_buy"]: "خرید"}
        if text in mapping:
            state.trade = mapping[text]
            await ask_ptype(chat_id, state)
            return
        await send_text(chat_id, "از دکمه‌ها 👇", reply_markup=rk([
            [TEXTS["search_trade_buy"]],
            [TEXTS["search_trade_back"]],
        ]))
        return

    if step == "ptype":
        if text == TEXTS["btn_menu"]:
            state.reset_forms()
            from .start import _menu_back
            await _menu_back(chat_id)
            return
        if text == TEXTS["btn_back"]:
            state.trade = None
            await ask_trade(chat_id, state)
            return
        ptype_map = {
            TEXTS["search_ptype_apartment"]: "آپارتمان",
            TEXTS.get("search_ptype_house_shop", "🏠 خانه، حیاط، ویلایی"): "خانه",
            TEXTS.get("search_ptype_shop", "🏪 مغازه"): "مغازه",
        }
        if text in ptype_map:
            state.ptype = ptype_map[text]
            if state.ptype == "آپارتمان":
                await ask_space(chat_id, state)
            else:
                state.space_min = None
                state.space_max = None
                await ask_price(chat_id, state)
            return
        await send_text(chat_id, "از دکمه‌ها 👇", reply_markup=ptype_reply())
        return

    if step == "space_min":
        if text == TEXTS["btn_back"]:
            await ask_ptype(chat_id, state)
            return
        if text == TEXTS["btn_menu"]:
            state.reset_forms()
            from .start import _menu_back
            await _menu_back(chat_id)
            return
        n = parse_int(text)
        if n is None or n <= 0:
            await send_text(chat_id,
                            "⚠️ حداقل متراژ رو با عدد بفرست، مثلاً `80`",
                            reply_markup=rk([[TEXTS["btn_back"]], [TEXTS["btn_menu"]]]))
            return
        state.space_min = n
        await ask_space_max(chat_id, state)
        return

    if step == "space_max":
        if text == TEXTS["btn_back"]:
            await ask_space(chat_id, state)
            return
        if text == TEXTS["btn_menu"]:
            state.reset_forms()
            from .start import _menu_back
            await _menu_back(chat_id)
            return
        if text == TEXTS["btn_any"]:
            state.space_max = None
        else:
            n = parse_int(text)
            if n is None or n <= 0:
                await send_text(chat_id,
                                "⚠️ حداکثر با عدد یا «مهم نیست» 👇",
                                reply_markup=rk([
                                    [TEXTS["btn_any"]], [TEXTS["btn_back"]], [TEXTS["btn_menu"]]
                                ]))
                return
            if state.space_min and n < state.space_min:
                await send_text(chat_id,
                                f"⚠️ حداکثر نمی‌تونه از حداقل ({to_fa(state.space_min)}) کمتر باشه.",
                                reply_markup=rk([
                                    [TEXTS["btn_any"]], [TEXTS["btn_back"]], [TEXTS["btn_menu"]]
                                ]))
                return
            state.space_max = n
        await ask_price(chat_id, state)
        return

    if step == "price_min":
        rental = is_rental(state)
        if text == TEXTS["btn_back"]:
            if state.ptype == "آپارتمان":
                await ask_space_max(chat_id, state)
            else:
                await ask_ptype(chat_id, state)
            return
        if text == TEXTS["btn_menu"]:
            state.reset_forms()
            from .start import _menu_back
            await _menu_back(chat_id)
            return
        if text == TEXTS["btn_any"]:
            state.price_min = None
            got = ""
        else:
            n = parse_money(text, rental)
            if n is None:
                await send_text(chat_id, f"⚠️ متوجه نشدم 🤔\n\n{TEXTS['error_money']}",
                                reply_markup=rk([
                                    [TEXTS["btn_any"]], [TEXTS["btn_back"]], [TEXTS["btn_menu"]]
                                ]))
                return
            state.price_min = n
            got = f"✅ حداقل: *{money_words(n)}*\n\n"
        await ask_price_max(chat_id, state)
        return

    if step == "price_max":
        rental = is_rental(state)
        if text == TEXTS["btn_back"]:
            await ask_price(chat_id, state)
            return
        if text == TEXTS["btn_menu"]:
            state.reset_forms()
            from .start import _menu_back
            await _menu_back(chat_id)
            return
        if text == TEXTS["btn_any"]:
            state.price_max = None
        else:
            n = parse_money(text, rental)
            if n is None:
                await send_text(chat_id, f"⚠️ متوجه نشدم 🤔\n\n{TEXTS['error_money']}",
                                reply_markup=rk([
                                    [TEXTS["btn_any"]], [TEXTS["btn_back"]], [TEXTS["btn_menu"]]
                                ]))
                return
            if state.price_min and n < state.price_min:
                await send_text(chat_id,
                                f"⚠️ حداکثر ({money_words(n)}) از حداقل ({money_words(state.price_min)}) کمتره.",
                                reply_markup=rk([
                                    [TEXTS["btn_any"]], [TEXTS["btn_back"]], [TEXTS["btn_menu"]]
                                ]))
                return
            state.price_max = n
        label = TEXTS["label_deposit"] if rental else TEXTS["label_price"]
        await send_text(
            chat_id,
            txt("search_price_range_confirm",
                label=label,
                range=range_text(state.price_min, state.price_max)),
            reply_markup=rk([[TEXTS["btn_back"]], [TEXTS["btn_menu"]]]),
        )
        await ask_area(chat_id, state)
        return

    if step == "area_pick":
        await handle_area_pick(chat_id, state, text)
        return

    if step == "summary":
        if text == TEXTS["btn_back"]:
            await ask_area(chat_id, state)
            return
        if text == TEXTS["btn_restart_search"]:
            state.reset_forms()
            await ask_trade(chat_id, state)
            return
        if text == TEXTS["btn_start_search"]:
            await do_search(user_id, chat_id, state)
            return
        await send_text(chat_id, "از دکمه‌ها 👇", reply_markup=summary_reply())
        return
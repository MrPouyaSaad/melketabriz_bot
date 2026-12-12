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
    AREAS_GROUPS, AREA_GROUP_LABELS, ALL_AREAS, area_name,
    all_area_ids, area_ids_for_groups,
    build_groups_menu_text, build_areas_menu_text,
)
from ..formatting import progress_text, summary_text
from ..send import send_text, typing, send_property, get_client
from ..keyboards import (
    trade_reply, ptype_reply, groups_selection_kb, groups_reply_keyboard,
    areas_of_groups_kb, areas_reply_keyboard, summary_reply,
    sending_reply, after_search_reply, continue_kb, pick_kb, manual_search_kb,
    remove_reply_keyboard, rk, kb,
)
from ..api_client import fetch_properties, parse_property, _source_snapshot
from ..images import get_executor
from ..formatting import build_search_summary
from ..state import UserState
from ..leads import notify_admins
from core.app_logging import record_log, redact_log_value


def _log(tag: str, msg: str):
    ts = time.strftime("%H:%M:%S")
    safe_message = redact_log_value(msg, 500)
    print(f"[{ts}] [{tag}] {safe_message}")
    record_log(level="ERROR" if "error" in str(tag).lower() or "failed" in str(msg).lower() else "INFO", category=f"search.{tag.lower()}", bot_id=os.getenv("BOT_RUNTIME_ID") or "tenant_001", message=safe_message)


# ============================================================
#  ساخت پارامترهای API
# ============================================================

def build_api_params(state: UserState) -> dict:
    # Unified Property Engine path (Phase 6/13): identical provider params
    # for the supported categories; unknown free-text ptypes keep the exact
    # legacy mapping below so no existing Bale search changes behaviour.
    try:
        from core.property_engine import (
            PropertyQuery, TradeType, build_provider_params, engine_enabled,
            resolve_category_id,
        )
        if engine_enabled():
            legacy_ptype = state.ptype if state.ptype and state.ptype != "any" else None
            resolved = resolve_category_id(legacy_ptype) if legacy_ptype else None
            if legacy_ptype is None or resolved in {"apartment", "house_courtyard", "shop", "land_residential"}:
                rental = is_rental(state)
                query = PropertyQuery(
                    trade_type=(TradeType.RENT_AND_MORTGAGE if rental else TradeType.SALE) if state.trade else None,
                    property_types=[resolved] if resolved else [],
                    area_ids=list(state.area_ids or []),
                    price_min=None if rental else state.price_min,
                    price_max=None if rental else state.price_max,
                    deposit_min=state.price_min if rental else None,
                    deposit_max=state.price_max if rental else None,
                    space_min=state.space_min, space_max=state.space_max,
                    floor_min=state.floor_min, floor_max=state.floor_max,
                    rooms_min=state.rooms_min, rooms_max=state.rooms_max,
                    total_floors_min=state.total_floors_min,
                    total_floors_max=state.total_floors_max,
                    units_min=state.units_min, units_max=state.units_max,
                    construct_types=list(getattr(state, "construct_types", None) or []),
                    deed_types=list(getattr(state, "deed_types", None) or []),
                    elevator=getattr(state, "elevator", None),
                    parking=getattr(state, "parking", None),
                    warehouse=getattr(state, "warehouse", None),
                    installation=getattr(state, "installation", None),
                    luxury=getattr(state, "luxury", None),
                    ocasion=getattr(state, "ocasion", None),
                    urgent=getattr(state, "urgent", None),
                )
                params, _unsupported = build_provider_params(query)
                if rental and state.trade:
                    params["tradeTypeName"] = "رهن و اجاره"
                elif state.trade and not rental:
                    params["tradeTypeName"] = {"خرید": "فروش", "رهن و اجاره": "رهن و اجاره"}.get(state.trade, "فروش")
                return params
    except Exception:
        pass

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
    for attribute, api_key in (
        ("floor_min", "inputs[floor][gte]"),
        ("floor_max", "inputs[floor][lte]"),
        ("rooms_min", "inputs[room_whole][gte]"),
        ("rooms_max", "inputs[room_whole][lte]"),
        ("total_floors_min", "inputs[floor_whole][gte]"),
        ("total_floors_max", "inputs[floor_whole][lte]"),
        ("units_min", "inputs[unit][gte]"),
        ("units_max", "inputs[unit][lte]"),
    ):
        value = getattr(state, attribute, None)
        if value is not None:
            params[api_key] = value
    construct_types = [str(value).strip() for value in (getattr(state, "construct_types", None) or []) if str(value).strip()]
    if construct_types:
        params["inputs[construct_type]"] = ",".join(dict.fromkeys(construct_types))
    deed_types = [str(value).strip() for value in (getattr(state, "deed_types", None) or []) if str(value).strip()]
    if deed_types:
        params["inputs[sanad]"] = ",".join(dict.fromkeys(deed_types))
    for attribute, api_key in (
        ("elevator", "inputs[elevator]"),
        ("parking", "inputs[parking]"),
        ("warehouse", "inputs[warehouse]"),
        ("installation", "inputs[installation]"),
        ("luxury", "luxury"),
        ("ocasion", "ocasion"),
        ("urgent", "urgent"),
    ):
        if getattr(state, attribute, None) is True:
            params[api_key] = "true"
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
        reply_markup=trade_reply(),
    )


async def start_budget_search(chat_id, state):
    """Start the budget search with its existing purchase option selected.

    The trade field remains populated with the same value produced by the
    normal keyboard handler; only the temporary selection screen is skipped.
    """
    state.trade = "خرید"
    await ask_ptype(chat_id, state)


async def ask_ptype(chat_id, state):
    state.step = "ptype"
    await send_text(chat_id, txt("search_ptype_title"), reply_markup=ptype_reply())


async def ask_space(chat_id, state):
    state.step = "space_min"
    await _send_manual_prompt(chat_id, txt("search_space_min"), allow_any=False)


async def ask_space_max(chat_id, state):
    state.step = "space_max"
    await send_text(
        chat_id,
        f"✅ حداقل: *{to_fa(state.space_min)}* متر\n\n" + txt("search_space_max"),
        reply_markup=remove_reply_keyboard(),
    )
    await send_text(chat_id, "گزینه‌های کمکی:", reply_markup=manual_search_kb(allow_any=True))


async def ask_price(chat_id, state):
    state.step = "price_min"
    rental = is_rental(state)
    label = TEXTS["label_deposit"] if rental else TEXTS["label_price"]
    await _send_manual_prompt(
        chat_id,
        txt("search_price_min", label=label, HELP=TEXTS["error_money"]),
        allow_any=True,
    )


async def ask_price_max(chat_id, state):
    state.step = "price_max"
    rental = is_rental(state)
    label = TEXTS["label_deposit"] if rental else TEXTS["label_price"]
    await send_text(
        chat_id,
        f"💰 *حداکثر {label}* چقدر باشه؟\nعدد بنویس یا «مهم نیست» 👇",
        reply_markup=remove_reply_keyboard(),
    )
    await send_text(chat_id, "گزینه‌های کمکی:", reply_markup=manual_search_kb(allow_any=True))


async def _send_manual_prompt(chat_id, text, *, allow_any: bool):
    """Show the question without leaving a full reply keyboard on mobile."""
    await send_text(chat_id, text, reply_markup=remove_reply_keyboard())
    await send_text(chat_id, "گزینه‌های کمکی:", reply_markup=manual_search_kb(allow_any=allow_any))


async def send_groups_menu(chat_id, state):
    group_rows = groups_selection_kb(state)
    await send_text(chat_id, build_groups_menu_text(state),
                    reply_markup=kb(group_rows) if group_rows else None)
    await send_text(chat_id, "گزینه‌های کمکی:",
                    reply_markup=groups_reply_keyboard())


async def send_areas_menu(chat_id, state):
    # Legacy callers may still ask for the old neighbourhood screen.  Keep
    # the entry point, but never expose the obsolete second selection stage.
    state.area_step = "choose_groups"
    await send_groups_menu(chat_id, state)


async def ask_area(chat_id, state):
    state.step = "area_pick"
    state.area_step = "choose_groups"
    state.area_groups_selected = []
    state.area_ids = []
    state.area_all_selected = False
    await send_groups_menu(chat_id, state)


async def ask_summary(chat_id, state):
    state.step = "summary"
    await send_text(chat_id, summary_text(state), reply_markup=summary_reply())


# ============================================================
#  دریافت همه‌ی آگهی‌ها (pagination)
# ============================================================

async def _fetch_all_properties(state: UserState) -> list:
    """دریافت آگهی‌های منتشرشده با pagination و بدون enrich تکراری."""
    loop = asyncio.get_event_loop()
    all_props = []
    seen_codes = set()
    page = 1
    total = state.send_total if state.send_total > 0 else 100
    source_snapshot = _source_snapshot()

    while page <= _const.MAX_PAGES:
        try:
            raw = await loop.run_in_executor(
                get_executor(),
                lambda p=page: fetch_properties(state.send_filters, p, 24, source=source_snapshot))
        except Exception as e:
            _log("FETCH", f"page {page} failed: {e}")
            break

        if not raw.get("status"):
            if raw.get("source_unavailable"):
                state.send_source_unavailable = True
            break
        batch = []
        for raw_property in raw.get("list", []):
            prop = parse_property(raw_property)
            # Search-list rows already contain the data needed by the local
            # formatter.  Do not call the share endpoint again per property.
            prop["__source_operation"] = "search"
            code = str(prop.get("code") or "").strip()
            if code and code in seen_codes:
                continue
            if code:
                seen_codes.add(code)
            batch.append(prop)
        if not batch:
            break

        all_props.extend(batch)
        pagination = raw.get("pagination") if isinstance(raw.get("pagination"), dict) else {}
        source_has_more = pagination.get("has_more")
        if not isinstance(source_has_more, bool):
            # Compatibility for older source responses without pagination
            # metadata. Use the raw page size, not the deduplicated batch:
            # duplicate IDs must not make us stop before the source total.
            source_has_more = len(raw.get("list", [])) >= 24
        _log("FETCH", f"page {page}: {len(batch)} items → total {len(all_props)}/{total} (has_more={source_has_more})")

        if not source_has_more:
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
    prefetch_tasks = {}
    prefetch_slots = asyncio.Semaphore(2)

    async def prefetch(prop):
        """Prepare one later card without delaying the current card."""
        async with prefetch_slots:
            if prop.get("images"):
                return
            loop = asyncio.get_event_loop()
            try:
                from ..api_client import fetch_images_by_code
                gallery = await loop.run_in_executor(
                    get_executor(),
                    fetch_images_by_code,
                    str(prop.get("code") or ""),
                    True,
                    prop.get("__source_config"),
                )
                if gallery:
                    prop["images"] = gallery
                    # Only prefetch gallery references. The shared sender owns
                    # bounded image preparation and delivery admission.
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                _log(f"prefetch failed (code={prop.get('code')}): {type(exc).__name__}")

    # A small bounded look-ahead prepares later galleries in parallel while
    # preserving result order.  It is intentionally local to this batch.
    for index, prop in enumerate(batch[1:], start=1):
        prefetch_tasks[index] = asyncio.create_task(prefetch(prop))

    try:
        for idx, prop in enumerate(batch):
            if state.send_cancel:
                state.send_buffer = batch[idx:] + state.send_buffer
                return sent, failed, True
            pending = prefetch_tasks.get(idx)
            if pending is not None:
                await pending
            try:
                remember_property(state, prop)
                result = await send_property(prop, chat_id)
                if result is not None and not result.ok:
                    failed += 1
                    state.send_failed += 1
                    # In particular, never replay an uncertain album here.
                else:
                    state.visit_session_props.append(prop)
                    sent += 1
                    state.send_sent += 1
            except Exception as e:
                failed += 1
                state.send_failed += 1
                _log("SEND", f"batch item failed (code={prop.get('code')}): {type(e).__name__}")
            await asyncio.sleep(_const.SEND_DELAY)
        return sent, failed, False
    finally:
        for task in prefetch_tasks.values():
            if not task.done():
                task.cancel()
        if prefetch_tasks:
            await asyncio.gather(*prefetch_tasks.values(), return_exceptions=True)


async def run_send_session(user_id: int, chat_id: int):
    """ارسال آگهی‌ها یکی‌یکی (از send_buffer که قبلاً پر شده)."""
    state = get_state(user_id)
    state.send_active = True
    current_task = asyncio.current_task()
    state.send_task = current_task
    try:
        while not state.send_cancel:
            sent, failed, cancelled = await _send_batch(state, chat_id)
            if cancelled or state.send_cancel:
                break

            current = state.send_sent + state.send_failed
            remaining = max(0, state.send_total - current) if state.send_total > 0 else 0
            if not state.send_buffer and state.share_link and state.send_link_has_more:
                try:
                    cl = get_client()
                    if cl:
                        await cl.send_message(
                            chat_id,
                            "📦 این صفحه تمام شد. آگهی‌های بیشتری هم پیدا شده؛ ادامه بدهم؟",
                            reply_markup=continue_kb(),
                        )
                except Exception as e:
                    _log("SEND", f"link continue prompt failed: {type(e).__name__}")
                state.send_active = False
                state.send_task = None
                return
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
    except asyncio.CancelledError:
        # A new search owns the chat now; do not send the old final message.
        if state.send_task is current_task:
            state.send_active = False
            state.send_task = None
        raise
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


async def _legacy_do_search_incomplete(user_id, chat_id, state: UserState, prepared_properties: list | None = None):
    """شروع جستجو: دریافت همه → PDF → ارسال یکی‌یکی."""
    if state.send_active:
        # A fresh search replaces the old queue so two result series cannot
        # interleave in the same chat.
        old_task = state.send_task
        state.send_cancel = True
        if old_task and old_task is not asyncio.current_task() and not old_task.done():
            old_task.cancel()
            try:
                await old_task
            except asyncio.CancelledError:
                pass
        state.clear_send()


async def _legacy_load_next_link_page(user_id: int, chat_id: int, state: UserState) -> bool:
    """Load exactly one additional prepared/source page for a filter link."""
    if not state.share_link or not state.send_link_has_more or state.send_link_loading:
        return False
    state.send_link_loading = True
    next_page = int(state.send_page or 1) + 1
    if next_page > int(state.send_link_max_page or 1000):
        state.send_link_has_more = False
        state.send_link_loading = False
        return False
    await send_text(chat_id, "⏳ آگهی‌های صفحهٔ بعدی را آماده می‌کنم...")
    try:
        from ..share_links import get_prepared_link_results
        status, rows, _meta = await asyncio.to_thread(
            get_prepared_link_results, state.share_link, next_page,
        )
    except Exception as exc:
        _log("LINK", f"page {next_page} load failed: {type(exc).__name__}")
        await send_text(chat_id, "⚠️ دریافت صفحهٔ بعدی موقتاً ناموفق بود؛ دوباره تلاش کن.")
        state.send_link_loading = False
        return False
    if status not in {"ready", "ready_empty"}:
        state.send_link_loading = False
        await send_text(chat_id, "⚠️ منبع آگهی‌ها موقتاً در دسترس نیست؛ دوباره تلاش کن.")
        return False
    unique_rows = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        code = str(row.get("code") or "").strip()
        if code and code in state.send_link_seen_codes:
            continue
        if code:
            state.send_link_seen_codes.add(code)
        unique_rows.append(row)
    state.send_page = next_page
    state.send_buffer = unique_rows
    state.send_total = len(unique_rows)
    state.send_sent = 0
    state.send_failed = 0
    # With no upstream pagination metadata, a full page is the conservative
    # signal that another page may exist. An empty/short page terminates.
    state.send_link_has_more = bool(_meta.get(
        "has_more", len(rows) >= int(_meta.get("limit") or 0) > 0))
    if not unique_rows and not state.send_link_has_more:
        await send_text(chat_id, "✅ همهٔ آگهی‌های این لینک ارسال شد.", reply_markup=after_search_reply())
        return False
    state.send_link_loading = False
    return bool(unique_rows)

    state.clear_send()
    state.send_filters = build_api_params(state)
    state.send_page = 1
    state.send_buffer = []
    state.visit_session_props = []

    await send_text(chat_id, TEXTS["search_loading"], reply_markup=sending_reply())
    # یک بار pagination را انجام می‌دهیم؛ شمارش جداگانه قبلاً همان API را
    # دوباره صدا می‌زد و در زمان کندی منبع باعث «پیدا نشد» کاذب می‌شد.
    if prepared_properties is not None:
        # A saved link has already been prepared by the worker (or by the
        # single cold-request fallback).  Do not call the source again here.
        all_props = []
        for item in prepared_properties:
            if not isinstance(item, dict):
                continue
            prop = dict(item)
            prop["__source_operation"] = "search"
            all_props.append(prop)
        _log("SEARCH", f"using prepared link snapshot: {len(all_props)} properties")
    else:
        _log("SEARCH", "fetching published properties...")
        all_props = await _fetch_all_properties(state)
    state.send_total = len(all_props)
    _log("SEARCH", f"fetched {len(all_props)} properties")

    if all_props or state.send_source_unavailable:
        first_code = str(all_props[0].get("code", "")) if all_props else ""
        await notify_admins(
            "🔎 جستجوی ملک\n"
            f"نتیجه: {'موفق' if all_props else 'بدون نتیجه'}\n"
            f"تعداد: {state.send_total}\n"
            f"کد اول: {first_code or 'ثبت نشده'}\n"
            f"نام مشتری: {state.name or 'ثبت نشده'}\n"
            f"شماره مشتری: {state.phone or 'ثبت نشده'}\n"
            f"زمان: {time.strftime('%Y-%m-%d %H:%M')}",
            event_type="property.search",
            idempotency_key=f"search:{state.user_id}:{state.current_update_key}:{state.send_page}",
        )

    if not all_props:
        unavailable_text = TEXTS.get(
            "search_source_unavailable",
            "⚠️ منبع آگهی‌ها موقتاً در دسترس نیست. چند لحظه بعد دوباره تلاش کن.",
        )
        await send_text(chat_id, unavailable_text if state.send_source_unavailable else TEXTS["search_not_found"],
                        reply_markup=after_search_reply())
        return

    if state.share_link:
        from ..share_links import record_link_event
        record_link_event(
            state.share_link,
            "search_success",
            user_id,
            state.current_update_key or f"search:{user_id}:{state.send_filters}",
        )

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


async def load_next_link_page(user_id: int, chat_id: int, state: UserState) -> bool:
    """Load one additional page for a filter link, on explicit continuation."""
    if (
        not state.share_link
        or (state.share_link.get("filters") or {}).get("mode", "filters") == "codes"
        or not state.send_link_has_more
        or state.send_link_loading
    ):
        return False
    state.send_link_loading = True
    next_page = int(state.send_page or 1) + 1
    try:
        if next_page > int(state.send_link_max_page or 1000):
            state.send_link_has_more = False
            return False
        await send_text(chat_id, "در حال آماده‌سازی صفحهٔ بعدی آگهی‌ها...")
        from ..share_links import get_prepared_link_results
        status, rows, _meta = await asyncio.to_thread(
            get_prepared_link_results, state.share_link, next_page,
        )
        if status not in {"ready", "ready_empty"}:
            await send_text(chat_id, TEXTS.get("search_source_unavailable", "منبع آگهی‌ها موقتاً در دسترس نیست؛ دوباره تلاش کن."))
            return False
        unique_rows = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            code = str(row.get("code") or "").strip()
            if code and code in state.send_link_seen_codes:
                continue
            if code:
                state.send_link_seen_codes.add(code)
            unique_rows.append(row)
        state.send_page = next_page
        state.send_buffer = unique_rows
        state.send_total = len(unique_rows)
        state.send_sent = 0
        state.send_failed = 0
        state.send_link_has_more = bool(_meta.get(
            "has_more", len(rows) >= int(_meta.get("limit") or 0) > 0))
        if not unique_rows and not state.send_link_has_more:
            await send_text(chat_id, "همهٔ آگهی‌های این لینک ارسال شد.", reply_markup=after_search_reply())
            return False
        return bool(unique_rows)
    except Exception as exc:
        _log("LINK", f"page {next_page} load failed: {type(exc).__name__}")
        await send_text(chat_id, TEXTS.get("search_source_unavailable", "دریافت صفحهٔ بعدی موقتاً ناموفق بود؛ دوباره تلاش کن."))
        return False
    finally:
        state.send_link_loading = False


# ============================================================
#  Wizard handler
# ============================================================

async def handle_area_pick(chat_id, state, text):
    back_previous = TEXTS.get("btn_area_back_previous", "برگشت به مرحله قبل")
    area_confirm = TEXTS.get("btn_area_confirm", "تأیید مناطق")
    area_all = TEXTS.get("btn_area_all", "همه مناطق")
    clear_selection = TEXTS.get("btn_area_clear_selection", "پاک کردن انتخاب‌ها")
    legacy_skip = {"بدون فیلتر منطقه", "➡️ بدون فیلتر منطقه", TEXTS.get("btn_area_skip", "")}
    legacy_confirm = {TEXTS.get("btn_groups_done", ""), TEXTS.get("btn_area_done", "")}
    legacy_clear = {TEXTS.get("btn_groups_clear", ""), TEXTS.get("btn_area_clear", "")}
    legacy_back = {TEXTS.get("btn_back", ""), TEXTS.get("btn_back_groups", ""), "⬅️ تغییر گروه‌ها"}
    selected_group = next(
        (gid for gid, label in AREA_GROUP_LABELS.items() if text == label),
        None,
    )

    # A stale message from the old two-stage wizard is brought back to the
    # current group screen while retaining the already entered filters.
    if text in legacy_back or text == back_previous:
        state.area_step = "choose_groups"
        await ask_price_max(chat_id, state)
        return
    if text == TEXTS["btn_menu"]:
        state.reset_forms()
        from .start import _menu_back
        await _menu_back(chat_id)
        return
    if selected_group is not None:
        state.area_all_selected = False
        state.area_groups_selected = [selected_group]
        state.area_ids = area_ids_for_groups([selected_group])
        state.area_step = "choose_groups"
        await ask_summary(chat_id, state)
        return
    if text in legacy_skip or text == area_all:
        state.area_all_selected = True
        state.area_groups_selected = sorted(AREAS_GROUPS)
        state.area_ids = []
        await send_groups_menu(chat_id, state)
        return
    if text in legacy_clear or text == clear_selection:
        state.area_groups_selected = []
        state.area_ids = []
        state.area_all_selected = False
        await send_groups_menu(chat_id, state)
        return
    if text in legacy_confirm or text == area_confirm:
        if not state.area_all_selected and not state.area_groups_selected:
            await send_text(chat_id, "یک گروه یا «همه مناطق» را انتخاب کن.",
                            reply_markup=groups_reply_keyboard())
            return
        state.area_ids = all_area_ids() if state.area_all_selected else area_ids_for_groups(state.area_groups_selected)
        state.area_step = "choose_groups"
        await ask_summary(chat_id, state)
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
            await _send_manual_prompt(
                chat_id,
                "⚠️ حداقل متراژ رو با عدد بفرست، مثلاً `80`",
                allow_any=False,
            )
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
                await _send_manual_prompt(
                    chat_id,
                    "⚠️ حداکثر با عدد یا «مهم نیست» 👇",
                    allow_any=True,
                )
                return
            if state.space_min and n < state.space_min:
                await _send_manual_prompt(
                    chat_id,
                    f"⚠️ حداکثر نمی‌تونه از حداقل ({to_fa(state.space_min)}) کمتر باشه.",
                    allow_any=True,
                )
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
                await _send_manual_prompt(
                    chat_id,
                    f"⚠️ متوجه نشدم 🤔\n\n{TEXTS['error_money']}",
                    allow_any=True,
                )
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
                await _send_manual_prompt(
                    chat_id,
                    f"⚠️ متوجه نشدم 🤔\n\n{TEXTS['error_money']}",
                    allow_any=True,
                )
                return
            if state.price_min and n < state.price_min:
                await _send_manual_prompt(
                    chat_id,
                    f"⚠️ حداکثر ({money_words(n)}) از حداقل ({money_words(state.price_min)}) کمتره.",
                    allow_any=True,
                )
                return
            state.price_max = n
        label = TEXTS["label_deposit"] if rental else TEXTS["label_price"]
        await send_text(
            chat_id,
            txt("search_price_range_confirm",
                label=label,
                range=range_text(state.price_min, state.price_max)),
            reply_markup=remove_reply_keyboard(),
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


async def do_search(user_id, chat_id, state: UserState, prepared_properties: list | None = None):
    """Start one search; filter-link pages are loaded lazily by callbacks."""
    if state.send_active:
        old_task = state.send_task
        state.send_cancel = True
        if old_task and old_task is not asyncio.current_task() and not old_task.done():
            old_task.cancel()
            try:
                await old_task
            except asyncio.CancelledError:
                pass
        state.clear_send()
    state.clear_send()
    state.send_filters = build_api_params(state)
    state.send_page = 1
    state.send_buffer = []
    state.visit_session_props = []
    await send_text(chat_id, TEXTS["search_loading"], reply_markup=sending_reply())
    if prepared_properties is not None:
        all_props = []
        for item in prepared_properties:
            if isinstance(item, dict):
                prop = dict(item)
                prop["__source_operation"] = "search"
                all_props.append(prop)
    else:
        all_props = await _fetch_all_properties(state)
    state.send_total = len(all_props)
    is_filter_link = bool(
        prepared_properties is not None
        and (state.share_link or {}).get("filters", {}).get("mode", "filters") != "codes"
    )
    if is_filter_link:
        state.send_link_has_more = bool(state.send_link_has_more)
        state.send_link_seen_codes = {
            str(item.get("code") or "").strip()
            for item in all_props
            if str(item.get("code") or "").strip()
        }
    else:
        state.send_link_has_more = False
        state.send_link_seen_codes = set()
    if all_props or state.send_source_unavailable:
        first_code = str(all_props[0].get("code", "")) if all_props else ""
        await notify_admins(
            "🔎 جستجوی ملک\n"
            f"نتیجه: {'موفق' if all_props else 'بدون نتیجه'}\n"
            f"تعداد: {state.send_total}\n"
            f"کد اول: {first_code or 'ثبت نشده'}\n"
            f"نام مشتری: {state.name or 'ثبت نشده'}\n"
            f"شماره مشتری: {state.phone or 'ثبت نشده'}\n"
            f"زمان: {time.strftime('%Y-%m-%d %H:%M')}",
            event_type="property.search",
            idempotency_key=f"search:{state.user_id}:{state.current_update_key}:{state.send_page}",
        )
    if not all_props:
        unavailable = TEXTS.get("search_source_unavailable", TEXTS["search_not_found"])
        await send_text(chat_id, unavailable if state.send_source_unavailable else TEXTS["search_not_found"], reply_markup=after_search_reply())
        return
    if state.share_link:
        from ..share_links import record_link_event
        record_link_event(state.share_link, "search_success", user_id, state.current_update_key or f"search:{user_id}:{state.send_filters}")
    await send_text(chat_id, txt("search_count_found", n=to_fa(state.send_total), batch=to_fa(_const.BATCH_SIZE), cancel=TEXTS["btn_cancel_send"]), reply_markup=sending_reply())
    state.send_buffer = all_props[:]
    asyncio.create_task(run_send_session(user_id, chat_id))

"""Optional customer catalog flow, using the existing Bale client and worker."""
import asyncio

from core import property_catalog as service
from core.feature_flags import enabled_for_bot
from ..analytics import runtime_bot_id
from ..keyboards import kb, main_reply, rk
from ..send import get_client, send_text


def clear(state):
    state.catalog_step = "idle"
    state.catalog_draft_id = ""
    state.catalog_codes = []


async def allowed(chat_id, state):
    if enabled_for_bot(runtime_bot_id(), "property_pdf"):
        return True
    clear(state)
    await send_text(chat_id, "کاتالوگ PDF برای این بات غیرفعال است.", reply_markup=main_reply())
    return False


async def start(chat_id, state):
    if not await allowed(chat_id, state):
        return
    state.reset_forms()
    state.catalog_step = "codes"
    await send_text(chat_id,
        f"کد آگهی‌های کاتالوگ را با فاصله یا ویرگول بفرست؛ حداکثر {service.MAX_CUSTOMER_PROPERTIES} آگهی. کاتالوگ با برند مشاور همین بات ساخته می‌شود.",
        reply_markup=rk([["بازگشت به منوی اصلی"]]))


async def handle_text(chat_id, state, text):
    if not await allowed(chat_id, state):
        return
    if state.catalog_step == "generating":
        await send_text(chat_id, "در حال ساخت فایل هستم؛ کمی منتظر بمان.")
        return
    actor = f"bale:{state.user_id}"
    try:
        result = await asyncio.to_thread(service.select_properties, runtime_bot_id(), actor,
                                         codes=text, page_size=service.MAX_CUSTOMER_PROPERTIES)
        if any(issue["reason"] != "invalid_code" for issue in result["errors"]):
            raise service.CatalogError("منبع آگهی‌ها موقتاً در دسترس نیست؛ دوباره تلاش کن.")
        if not result["properties"]:
            raise service.CatalogError("آگهی موجودی پیدا نشد؛ کدها را بررسی کن.")
        state.catalog_draft_id = await asyncio.to_thread(service.create_draft, runtime_bot_id(), actor, result)
        state.catalog_codes = [prop["code"] for prop in result["properties"]]
        state.catalog_step = "confirm"
        missing = list(result["missing_codes"]) + list(result["invalid_codes"])
        preview = "\n".join(f"{prop['code']} — {str(prop['title'])[:70]}" for prop in result["properties"])
        warning = "\n\nناموجود یا نامعتبر (در فایل درج نمی‌شوند): " + "، ".join(missing) if missing else ""
        await send_text(chat_id, "آگهی‌های انتخابی به ترتیب:\n" + preview + warning +
                        "\n\nکاتالوگ فقط با آگهی‌های موجود ساخته شود؟",
                        reply_markup=kb([[('ساخت کاتالوگ', 'catalog_generate')],
                                         [('انتخاب دوباره', 'catalog_restart'), ('لغو', 'catalog_cancel')]]))
    except (ValueError, service.CatalogError) as exc:
        await send_text(chat_id, str(exc), reply_markup=rk([["بازگشت به منوی اصلی"]]))


async def handle_callback(chat_id, state, action):
    if not await allowed(chat_id, state):
        return
    if action == "cancel":
        clear(state)
        await send_text(chat_id, "ساخت کاتالوگ لغو شد.", reply_markup=main_reply())
        return
    if action == "restart":
        await start(chat_id, state)
        return
    if action != "generate" or state.catalog_step != "confirm" or not state.catalog_draft_id:
        await send_text(chat_id, "این درخواست دیگر معتبر نیست؛ از ابزارهای هوشمند دوباره شروع کن.")
        return
    state.catalog_step = "generating"
    await send_text(chat_id, "در حال ساخت PDF…")
    try:
        record = await asyncio.to_thread(service.generate, runtime_bot_id(), state.catalog_draft_id,
                      list(state.catalog_codes), f"bale:{state.user_id}", acknowledge_missing=True)
        if not await allowed(chat_id, state):
            return
        client = get_client()
        if not client:
            raise service.CatalogError("ارسال فایل فعلاً در دسترس نیست")
        with service.file_path(record.id).open("rb") as document:
            await client.send_document(chat_id, document=document, filename="advisor24-catalog.pdf",
                                       caption=f"کاتالوگ آگهی‌های منتخب — {record.page_count} صفحه")
        clear(state)
        await send_text(chat_id, "کاتالوگ آماده شد.", reply_markup=main_reply())
    except Exception:
        state.catalog_step = "confirm"
        await send_text(chat_id, "ساخت یا ارسال فایل ناموفق بود؛ کمی بعد دوباره تلاش کن.",
                        reply_markup=kb([[('تلاش دوباره', 'catalog_generate'), ('لغو', 'catalog_cancel')]]))

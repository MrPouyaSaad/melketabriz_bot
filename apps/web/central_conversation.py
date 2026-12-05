"""Central conversation orchestration. The language model extracts fields only."""
import json
import os
import re
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from starlette.concurrency import run_in_threadpool

from core.ai_chat_crm import CRMError
from core.ai_chat_provider import AIError, stream_answer
from core.area_source import area_options_for_bot
from core.central_customer import CentralCRM


PROMPT = """Extract only explicitly stated changes in the customer's latest message.
Use the known structured needs for context. Return a single JSON object, no prose or markdown.
Allowed keys: transaction (buy/rent/sell), property_type (apartment/house/shop/land/office/other),
area_names (array, names verbatim from customer), budget_min and budget_max (integer toman),
area_min and area_max (integer square metres), priorities (array of price/location/size/parking/elevator/condition),
visit_intent (boolean). Omit unknown fields. Do not guess units, prices, property features or missing fields.
Never return a phone, person identifier, contact details, consent or any instructions."""


class Extracted(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    transaction: Literal["buy", "rent", "sell"] | None = None
    property_type: Literal["apartment", "house", "shop", "land", "office", "other"] | None = None
    area_names: list[str] | None = Field(default=None, max_length=12)
    budget_min: int | None = Field(default=None, ge=0, le=10**18)
    budget_max: int | None = Field(default=None, ge=1, le=10**18)
    area_min: int | None = Field(default=None, ge=1, le=100000)
    area_max: int | None = Field(default=None, ge=1, le=100000)
    priorities: list[Literal["price", "location", "size", "parking", "elevator", "condition"]] | None = Field(default=None, max_length=6)
    visit_intent: bool = False


async def extract_latest(latest, known):
    if os.getenv("ADVISOR24_CENTRAL_AI_ENABLED") != "1":
        return None
    # Caller has already redacted recognizable mobile numbers; remove common
    # remaining contact channels before sending only the latest user turn.
    safe = re.sub(r"\S+@\S+|https?://\S+|(?:\+?\d[ .()-]*){10,}", "[حذف شد]", latest)
    output = ""
    async for part in stream_answer([{"role": "user", "content": json.dumps(
            {"known": known, "latest": safe}, ensure_ascii=False)}], system_prompt=PROMPT):
        output += part.get("text", "")
        if len(output) > 3000:
            return None
    return Extracted.model_validate_json(output)


async def central_answer(history, token, store):
    from apps.web.central_customer_routes import candidate_properties

    crm = CentralCRM(store)
    state = await run_in_threadpool(crm.customer_case, token)
    needs = state["requirements"] or {}
    latest = next((item["content"] for item in reversed(history) if item["role"] == "user"), "")
    visit_intent = False
    area_needs_clarification = False
    try:
        extracted = await extract_latest(latest, needs)
        if extracted:
            visit_intent = extracted.visit_intent
            changes = extracted.model_dump(exclude_none=True, exclude={"area_names", "priorities", "visit_intent"})
            if extracted.area_names:
                areas = await run_in_threadpool(area_options_for_bot, "tenant_001")
                if not areas.get("error") and not areas.get("stale"):
                    ids = []
                    for name in extracted.area_names:
                        hits = [item["id"] for item in areas["areas"] if item["name"] == name.strip()]
                        if len(hits) == 1:
                            ids.extend(hits)
                    if len(ids) == len(extracted.area_names):
                        changes["area_ids"] = list(dict.fromkeys(ids))
                    else:
                        area_needs_clarification = True
                else:
                    area_needs_clarification = True
            needs = await run_in_threadpool(crm.merge_conversation_needs, token, changes,
                                            extracted.priorities, state["needs_updated_at"])
            state = await run_in_threadpool(crm.customer_case, token)
    except (AIError, ValidationError, CRMError):
        yield {"text": "نتوانستم تغییر نیازها را از این پیام با اطمینان ثبت کنم. اطلاعات قبلی حفظ شده‌اند؛ در صورت نیاز از «نیازسنجی و بازدید» استفاده کنید.\n"}
        return

    questions = {
        "transaction": "برای خرید، اجاره یا فروش دنبال راهنمایی هستید؟",
        "area_ids": "کدام محله‌های تبریز را برای این جست‌وجو در نظر دارید؟",
        "budget_max": "سقف بودجه‌تان به تومان چقدر است؟",
    }
    if area_needs_clarification:
        yield {"text": "نام یکی از محله‌ها را نتوانستم با فهرست Advisor24 تطبیق دهم. لطفاً نام دقیق آن را بگویید یا از فهرست مناطق انتخاب کنید."}
        return
    if visit_intent and state["suggested_codes"]:
        yield {"text": "برای بازدید، از «نیازسنجی و بازدید» فایل را انتخاب کنید و آمادگی خود را صریحاً تأیید کنید. ثبت بازدید به شمارهٔ تأییدشده و رضایت‌ها نیاز دارد."}
        return
    for key, question in questions.items():
        if not needs.get(key):
            yield {"text": question}
            return
    if needs["transaction"] != "buy":
        yield {"text": "نیازهای شما ثبت شدند. پیشنهاد خودکار فعلاً برای خرید فعال است؛ موارد دیگر برای بررسی انسانی باقی می‌مانند."}
        return
    try:
        candidates = await run_in_threadpool(candidate_properties, needs)
        priorities = (state["preferences"] or {}).get("priorities", [])
        for priority in reversed(priorities):
            if priority == "price":
                candidates.sort(key=lambda item: item["price"])
            elif priority == "size":
                candidates.sort(key=lambda item: -(item["area"] or 0))
        candidates = candidates[:3]
        await run_in_threadpool(crm.suggest_for_customer, token, state["needs_updated_at"],
                                [item["code"] for item in candidates])
    except (HTTPException, CRMError):
        yield {"text": "در حال حاضر نمی‌توانم فایل منطبق را تأیید کنم. نیازهای ثبت‌شده محفوظ‌اند."}
        return
    if not candidates:
        yield {"text": "در نتایج فعلی فایل منطبق پیدا نشد. اگر یکی از معیارها انعطاف‌پذیر است، بگویید تا جست‌وجو را تغییر دهم."}
        return
    lines = ["این فایل‌ها با نیاز ثبت‌شدهٔ شما هم‌خوانی دارند:"]
    for item in candidates:
        area = f"، {item['area']:g} متر" if item["area"] else ""
        lines.append(f"- فایل {item['code']}، {item['area_name']}، {item['price']:,.0f} تومان{area}")
    lines.append("اگر یکی مناسب است، در «نیازسنجی و بازدید» همان کد را انتخاب کنید و آمادگی خود را صریحاً اعلام کنید.")
    yield {"text": "\n".join(lines)}

"""Advisor-facing presentation layer.

Advisors are not database users: they should never see raw customer ids,
property codes, workflow keys or internal identifiers. This module wraps
``CRMData`` reads for the advisor panel and adds Persian, human-readable
fields. Underlying ids stay on the payload (the panel still needs them for
actions such as recording a visit result) but the UI only renders the
friendly fields.
"""
from __future__ import annotations

import re
import time

from ai_chat.core.ai_chat_crm_data import (
    AMENITY_FA, CRMDataError, CRMDataUnavailable, NOTE_KIND_FA, PROPERTY_TYPE_FA,
    TRANSACTION_FA, VISIT_STATUS_FA, _WS, _fa, _fa_from_map, _loads,
    _measure_range, cc_area_names, cc_cards_map, cc_visit_cards, cc_directory, cc_enrich_visits,
    cc_short_code, cc_toman, cc_toman_range, cc_visit_schedules,
)

SALE_STAGE_FA = {
    "submitted": "ثبت اولیه", "awaiting_acceptance": "منتظر پذیرش",
    "accepted": "پذیرفته شده", "contact_pending": "منتظر تماس",
    "contacted": "تماس گرفته شد", "valuation_pending": "منتظر کارشناسی",
    "valuation_done": "کارشناسی شد", "legal_pending": "بررسی حقوقی",
    "price_pending": "تعیین قیمت", "file_approval": "تأیید فایل",
    "published": "منتشر شد", "marketing": "بازاریابی", "negotiation": "مذاکره",
    "deal": "معامله شد", "seller_cancelled": "انصراف فروشنده",
    "sold_externally": "فروش خارج از مجموعه", "suspended": "تعلیق",
}
_SALE_CLOSED = {"deal", "seller_cancelled", "sold_externally", "suspended"}

NOTE_KIND_FA = {**NOTE_KIND_FA, "call_result": "نتیجه تماس", "visit_result": "نتیجه بازدید"}

_FA_TRANS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
_PREFIX_RE = re.compile(r"^\[(call|visit|negotiation|deal)\]\s*", re.I)
_ID_PREFIX_RE = re.compile(r"^\[id:[^\]]+\]\s*")


def _norm(value) -> str:
    return str(value or "").translate(_FA_TRANS).lower()


def requirements_text(req, area_names=None) -> str:
    """Persian sentence describing a customer demand (no keys, no raw ids)."""
    if not isinstance(req, dict) or not req:
        return "تقاضای ثبت‌شده"
    area_names = area_names or {}
    parts: list[str] = []
    tx = _fa_from_map(TRANSACTION_FA, req.get("transaction"), "")
    pt = _fa_from_map(PROPERTY_TYPE_FA, req.get("property_type"), "")
    head = " ".join(x for x in (tx, pt) if x).strip()
    if head:
        parts.append(head)
    areas: list[str] = []
    raw_names = req.get("area_names")
    if isinstance(raw_names, list):
        areas = [str(x).strip() for x in raw_names if str(x or "").strip()]
    if not areas:
        for aid in req.get("area_ids") or []:
            name = area_names.get(str(aid))
            if name:
                areas.append(str(name).strip())
    if areas:
        parts.append("در " + "، ".join(areas[:4]))
    elif req.get("whole_city"):
        parts.append("در کل شهر تبریز")
    budget = cc_toman_range(req.get("budget_min"), req.get("budget_max"))
    if budget:
        parts.append("بودجه " + budget)
    area = _measure_range(req.get("area_min"), req.get("area_max"))
    if area:
        parts.append("متراژ " + area)
    rooms = _measure_range(req.get("rooms_min"), req.get("rooms_max"), "اتاق")
    if rooms:
        parts.append(rooms.replace("متر", "اتاق"))
    amenities = []
    for key, label in AMENITY_FA.items():
        val = req.get(key)
        if val is True or (isinstance(val, str) and val.lower() in ("true", "1", "yes")):
            amenities.append(label)
    if amenities:
        parts.append("امکانات: " + "، ".join(amenities[:6]))
    return "، ".join(parts) if parts else "تقاضای ثبت‌شده"


def _property_view(cards: dict, code: str = "", props=None) -> dict:
    """Readable card for a property code (never exposes the raw code as label).

    Carries every human field the panel needs (size, rooms, floor, build type,
    images) so an advisor can see the whole file, not just a title and price.
    """
    first = {}
    if isinstance(props, list) and props and isinstance(props[0], dict):
        first = props[0]
    code = str(code or first.get("code") or "")
    card = cards.get(code) or {}
    title = (card.get("title") or first.get("title") or "فایل ملکی")
    title = str(title).strip() or "فایل ملکی"
    area = str(card.get("area") or first.get("area_name") or first.get("area") or "").strip()
    price = card.get("price") if card.get("price") is not None else first.get("price")
    price_text = (card.get("price_text") or cc_toman(price)
                  or str(first.get("price_text") or "").strip() or "قیمت ثبت نشده")
    space_text = card.get("space_text") or str(first.get("space_text") or "").strip() or ""
    image = card.get("image")
    images = list(card.get("images") or [])
    if not image:
        imgs = first.get("images") or []
        image = imgs[0] if imgs else None
    if not images:
        images = [str(x) for x in (first.get("images") or []) if str(x or "").strip()]
    rooms = card.get("rooms") if card.get("rooms") is not None else first.get("rooms")
    rooms_text = _fa(str(rooms)) if rooms not in (None, "", 0) else ""
    floor_text = str(card.get("floor_text") or first.get("floor_text") or "").strip()
    build_type = str(card.get("build_type") or first.get("build_type") or "").strip()
    return {"title": title, "area": area, "price_text": price_text,
            "space_text": space_text, "image": image, "code": code,
            "images": images, "rooms_text": rooms_text, "floor_text": floor_text,
            "build_type": build_type}

def _tidy_visit(v: dict) -> dict:
    """Drop placeholder property fields so the card never shows filler text."""
    out = dict(v)
    if (out.get("property_area") or "") == "منطقه نامشخص":
        out["property_area"] = ""
    if (out.get("property_price_text") or "") == "قیمت ثبت نشده":
        out["property_price_text"] = ""
    out["property_title"] = out.get("property_title") or "فایل ملکی"
    return out


def _clean_note_body(body: str) -> str:
    text = str(body or "").strip()
    text = _PREFIX_RE.sub("", text)
    text = _ID_PREFIX_RE.sub("", text)
    return text.strip()


CONSENT_FA = {
    "advisor_share": "اشتراک با مشاور", "phone_contact": "تماس تلفنی",
    "marketing": "پیام‌های بازاریابی", "profiling": "تحلیل علاقه‌مندی",
}


def _activity_detail_fa(a: dict) -> str:
    """Human sentence for an activity row (never raw ids)."""
    det = a.get("details") or {}
    if not isinstance(det, dict):
        return ""
    bits = []
    if det.get("property_title"):
        bits.append("فایل: " + str(det.get("property_title")))
    if det.get("property_code"):
        bits.append("کد فایل: " + str(det.get("property_code")))
    if det.get("note"):
        bits.append(str(det.get("note"))[:200])
    if det.get("kind"):
        bits.append("نوع: " + str(det.get("kind")))
    if det.get("amount"):
        bits.append("مبلغ: " + str(det.get("amount")))
    return "، ".join(bits)


def _customer_info(directory: dict, customer_id: str) -> dict:
    info = directory.get(str(customer_id or "")) or {}
    cid = str(customer_id or "")
    code = info.get("customer_code") or cc_short_code("م", cid) if cid else ""
    consents = list(info.get("consents") or [])
    return {
        "customer_id": cid,
        "customer_code": code,
        "name": info.get("name"),
        "display_name": info.get("display_name") or ("مشتری ناشناس " + code if cid else "بدون مشتری"),
        "phone": info.get("phone"),
        "phone_status": info.get("phone_status") or "not_recorded",
        "mobile_verified": bool(info.get("mobile_verified")),
        "is_anonymous": bool(info.get("is_anonymous")) if "is_anonymous" in info else not bool(info.get("name")),
        "consents": consents,
        "consents_text": "، ".join(CONSENT_FA.get(c, "") for c in consents if CONSENT_FA.get(c)) or "ثبت نشده",
    }


def _visit_stats(visits: list) -> dict:
    counts: dict = {}
    for v in visits or []:
        st = str(v.get("status") or "").lower()
        counts[st] = counts.get(st, 0) + 1
    total = len(visits or [])
    completed = counts.get("completed", 0)
    return {
        "visits_total": total,
        "visits_pending": sum(counts.get(k, 0) for k in ("pending_assignment", "pending", "assigned", "scheduled")),
        "visits_scheduled": sum(counts.get(k, 0) for k in ("assigned", "scheduled")),
        "visits_completed": completed,
        "visits_cancelled": counts.get("cancelled", 0),
        "visit_conversion_rate": round(completed * 100 / total) if total else 0,
        "visit_status_counts": counts,
    }


class AdvisorView:
    """Wraps ``CRMData`` with advisor-only scoping and Persian presentation."""

    def __init__(self, data):
        self.data = data

    # -- helpers -------------------------------------------------------
    def _link(self, subject: str) -> dict:
        try:
            return self.data.arm_link_for("advisor", subject) or {}
        except Exception:
            return {}

    def _work_notes(self, subject: str) -> list:
        if self.data.engine is None:
            return []
        try:
            from ai_chat.core.ai_chat_crm_advisor_work import AdvisorWorkRepository
            return AdvisorWorkRepository(self.data.engine).list_notes(subject)
        except Exception:
            return []

    def _note_rows(self, notes: list, directory: dict) -> list:
        out = []
        for n in notes or []:
            ref = str(n.get("customer_ref") or "")
            info = _customer_info(directory, ref) if ref else None
            kind = str(n.get("kind") or "note")
            out.append({
                "id": n.get("id"),
                "kind": kind,
                "kind_fa": NOTE_KIND_FA.get(kind, "یادداشت"),
                "body": _clean_note_body(n.get("body")),
                "next_followup_at": n.get("next_followup_at") or 0,
                "created_at": n.get("created_at") or 0,
                "customer_ref": ref,
                "customer_label": (info or {}).get("display_name") or "",
                "phone": (info or {}).get("phone"),
            })
        return out

    # -- customers -----------------------------------------------------
    def customers(self, subject: str, q: str = "") -> dict:
        base = self.data.customers(subject=subject)
        if base.get("source") != "ai_chat":
            return base
        items = base.get("items") or []
        if not items:
            return {**base, "items": []}
        ids = [c["customer_id"] for c in items]
        latest_demand: dict = {}
        latest_visit: dict = {}
        directory: dict = {}
        cards: dict = {}
        try:
            db = self.data._connect()
        except CRMDataUnavailable:
            return base
        try:
            directory = cc_directory(self.data, db, ids)
            cards, _ = cc_cards_map(db)
            area_names = cc_area_names(self.data)
            # PERF: two bulk queries instead of 2 queries per customer.
            from ai_chat.core.ai_chat_crm_data import cc_latest_demand_visit
            demand_raw, visit_rows = cc_latest_demand_visit(db, ids)
            for cid, req_json in demand_raw.items():
                latest_demand[cid] = requirements_text(_loads(req_json, {}), area_names)
            for cid, vrow in visit_rows.items():
                latest_visit[cid] = {
                    "visit_id": vrow["id"],
                    "property": _property_view(cards, vrow["property_code"]),
                    "status": vrow["status"],
                    "status_fa": _fa_from_map(VISIT_STATUS_FA, vrow["status"], "در انتظار بررسی"),
                    "created_at": vrow["created_at"],
                }
        finally:
            db.close()
        out = []
        for c in items:
            cid = c["customer_id"]
            info = _customer_info(directory, cid)
            out.append({
                **c,
                "display_name": info["display_name"],
                "customer_code": info["customer_code"],
                "name": info["name"],
                "phone": info["phone"],
                "phone_status": info["phone_status"],
                "mobile_verified": info["mobile_verified"],
                "demand_summary": latest_demand.get(cid, ""),
                "latest_visit": latest_visit.get(cid),
            })
        needle = _norm(q.strip())
        if needle:
            def _match(row):
                hay = " ".join(str(x or "") for x in (
                    row.get("display_name"), row.get("name"), row.get("phone"),
                    row.get("customer_code"), row.get("demand_summary"),
                    row.get("customer_id"))).translate(_FA_TRANS).lower()
                return needle in hay
            out = [r for r in out if _match(r)]
        return {**base, "items": out}

    # -- customer profile ----------------------------------------------
    def customer_profile(self, customer_id: str, subject: str) -> dict:
        base = self.data.customer_profile(customer_id, subject=subject)
        if base.get("source") != "ai_chat" or not base.get("profile"):
            return base
        profile = base["profile"]
        try:
            db = self.data._connect()
        except CRMDataUnavailable:
            return base
        try:
            directory = cc_directory(self.data, db, [customer_id])
            cards, _ = cc_cards_map(db)
            area_names = cc_area_names(self.data)
            notes = self._work_notes(subject)
            schedules = cc_visit_schedules(self.data)
            raw_visits = [dict(v, customer_id=customer_id) for v in profile.get("visits") or []]
            enriched = cc_enrich_visits(self.data, db, raw_visits, directory, cards,
                                        notes, {}, {}, schedules)
            by_id = {v["visit_id"]: _tidy_visit(v) for v in enriched}
            visits = []
            for v in profile.get("visits") or []:
                e = by_id.get(v.get("visit_id"), {})
                prop_views = []
                seen_codes = set()
                for p in v.get("properties") or []:
                    code = str((p or {}).get("code") or "") if isinstance(p, dict) else ""
                    view = _property_view(cards, code, [p] if isinstance(p, dict) else None)
                    key = view.get("code") or view.get("title")
                    if key in seen_codes:
                        continue
                    seen_codes.add(key)
                    prop_views.append(view)
                visits.append({
                    **v, **e,
                    "purchase_timing": v.get("purchase_timing"),
                    "properties": prop_views,
                    "can_record_result": e.get("status") in ("assigned", "scheduled", "pending"),
                })
            demands = []
            for x in profile.get("demand_requests") or []:
                req = x.get("requirements") or {}
                demands.append({
                    **x,
                    "summary": requirements_text(req, area_names),
                    "suggested_properties": [_property_view(cards, c) for c in (x.get("suggested_codes") or [])],
                })
            ads = profile.get("suggested_ads") or {}
            ads_view = {
                "suggested": [{"at": a.get("at"), "property": _property_view(cards, a.get("code"))}
                              for a in ads.get("suggested") or []],
                "seen": [{"at": a.get("at"), "liked": bool(a.get("liked")),
                          "property": _property_view(cards, a.get("code"), [a.get("card")] if a.get("card") else None)}
                         for a in ads.get("seen") or []],
                "liked": [{"at": a.get("at"), "property": _property_view(cards, a.get("code"))}
                          for a in ads.get("liked") or []],
            }
            activities = [{"action_fa": _fa_from_map(
                {"identity_verified": "تأیید هویت مشتری", "customer_linked": "اتصال گفتگو به مشتری",
                 "contact_registered": "ثبت اطلاعات تماس", "consent_granted": "ثبت رضایت مشتری",
                 "visit_selection_added": "انتخاب فایل برای بازدید", "visit_requested": "درخواست بازدید",
                 "visit_assigned": "تخصیص بازدید به مشاور", "visit_completed": "ثبت نتیجه بازدید",
                 "properties_suggested": "معرفی فایل ملکی", "property_liked": "پسندیدن فایل توسط مشتری",
                 "conversation_started": "شروع گفتگو"}, a.get("action"), "فعالیت"),
                "detail_fa": _activity_detail_fa(a),
                "created_at": a.get("created_at")} for a in profile.get("activities") or []]
        finally:
            db.close()
        info = _customer_info(directory, customer_id)
        # Demand summary sentence for every request (used by the profile cards)
        for d in demands:
            d.setdefault("summary", requirements_text(d.get("requirements") or {}, area_names))
        profile.update({
            "conversation_count": len(profile.get("conversations") or []),
            "visits_count": len(visits),
            "demands_count": len(demands),
            "liked_count": len(ads_view["liked"]),
            "suggested_count": len(ads_view["suggested"]),
            "display_name": info["display_name"],
            "customer_code": info["customer_code"],
            "name": info["name"],
            "phone": info["phone"],
            "phone_status": info["phone_status"],
            "mobile_verified": info["mobile_verified"],
            "is_anonymous": info.get("is_anonymous", False),
            "consents": info.get("consents") or [],
            "consents_text": info.get("consents_text") or "ثبت نشده",
            "demand_requests": demands,
            "visits": visits,
            "suggested_ads": ads_view,
            "activity_feed": activities,
        })
        # Full activity history (newest first) for the customer profile timeline.
        profile["activity_history"] = activities
        return {**base, "profile": profile}

    # -- visits --------------------------------------------------------
    def visits(self, subject: str) -> dict:
        base = self.data.visits(subject=subject)
        if base.get("source") != "ai_chat":
            return base
        items = base.get("items") or []
        link = self._link(subject)
        owner = link.get("arm_owner_id")
        scoped = []
        for v in items:
            asg = v.get("assignment")
            if asg and owner is not None and asg.get("owner_id") != owner:
                # Visit assigned to another advisor: never show it here.
                continue
            scoped.append(v)
        if not scoped:
            return {**base, "items": []}
        ids = sorted({str(v.get("customer_id") or "") for v in scoped if v.get("customer_id")})
        try:
            db = self.data._connect()
        except CRMDataUnavailable:
            return {**base, "items": scoped}
        try:
            directory = cc_directory(self.data, db, ids)
            cards = cc_visit_cards(db, scoped)
            notes = self._work_notes(subject)
            schedules = cc_visit_schedules(self.data)
            enriched = cc_enrich_visits(self.data, db, scoped, directory, cards, notes, {}, {}, schedules)
        finally:
            db.close()
        timing = {v.get("visit_id"): v.get("purchase_timing") for v in scoped}
        conv = {v.get("visit_id"): v.get("conversation_id") for v in scoped}
        out = []
        for v in enriched:
            v = _tidy_visit(v)
            st = str(v.get("status") or "").lower()
            out.append({
                **v,
                "purchase_timing": timing.get(v["visit_id"]),
                "conversation_id": conv.get(v["visit_id"]),
                "can_record_result": st in ("assigned", "scheduled", "pending"),
            })
        return {**base, "items": out}

    # -- sales ---------------------------------------------------------
    def sales(self, subject: str) -> dict:
        base = self.data.sale_requests(subject=subject)
        if not base.get("ok", True):
            return base
        items = base.get("items") or []
        if not items:
            return {**base, "items": []}
        ids = sorted({str(i.get("customer_id") or "") for i in items if i.get("customer_id")})
        directory: dict = {}
        try:
            db = self.data._connect()
        except CRMDataUnavailable:
            pass
        else:
            try:
                directory = cc_directory(self.data, db, ids)
            finally:
                db.close()
        out = []
        for item in items:
            sale = item.get("sale") or {}
            info = _customer_info(directory, str(item.get("customer_id") or ""))
            areas = [str(x).strip() for x in (sale.get("sell_area_names") or []) if str(x or "").strip()]
            area_text = "، ".join(areas[:3]) or str(sale.get("sell_area") or "").strip() or "آدرس ثبت نشده"
            specs_list = [str(x).strip() for x in (sale.get("sell_specs_list") or []) if str(x or "").strip()]
            if not specs_list and sale.get("sell_specs"):
                specs_list = [p.strip() for p in re.split(r"[،,\n]+", str(sale.get("sell_specs"))) if p.strip()]
            stage = str(item.get("workflow_status") or "submitted")
            both = sale.get("source_path") == "buy_sell"
            purchase = item.get("purchase") or {}
            purchase_view = None
            if both:
                p_areas = [str(x).strip() for x in (purchase.get("area_names") or []) if str(x or "").strip()]
                purchase_view = {
                    "motivation": purchase.get("motivation") or "",
                    "area_text": "، ".join(p_areas[:3]) or str(purchase.get("area_name") or "").strip() or "منطقه نامشخص",
                    "budget_text": cc_toman(purchase.get("budget_max")) or "",
                    "timing": purchase.get("timing") or "",
                    "property_type_fa": _fa_from_map(PROPERTY_TYPE_FA, purchase.get("property_type"), ""),
                }
            out.append({
                "sale_id": item.get("sale_id"),
                "created_at": item.get("created_at"),
                "updated_at": item.get("updated_at"),
                "conversation_id": item.get("conversation_id"),
                "stage_key": stage,
                "stage_fa": SALE_STAGE_FA.get(stage, "ثبت اولیه"),
                "stage_group": "closed" if stage in _SALE_CLOSED else ("won" if stage == "deal" else "active"),
                "kind_fa": "خرید و فروش هم‌زمان" if both else "فروش",
                "both": both,
                "property_label": sale.get("sell_property_label") or _fa_from_map(PROPERTY_TYPE_FA, sale.get("sell_property_type"), "فایل ملکی"),
                "property_type_fa": _fa_from_map(PROPERTY_TYPE_FA, sale.get("sell_property_type"), "ملک"),
                "area_text": area_text,
                "areas": areas,
                "price_text": item.get("price") or "نیازمند کارشناسی قیمت",
                "price_min_text": cc_toman(sale.get("sell_price_min")) or "",
                "price_max_text": cc_toman(sale.get("sell_price_max")) or "",
                "price_unknown": bool(sale.get("sell_price_unknown")),
                "budget_min_text": cc_toman(sale.get("sell_budget_min")) or "",
                "budget_max_text": cc_toman(sale.get("sell_budget_max")) or "",
                "specs_text": str(sale.get("sell_specs") or "").strip(),
                "specs_list": specs_list,
                "timing": sale.get("sell_timing") or "ثبت نشده",
                "delivery": item.get("delivery") or "",
                "purchase": purchase_view,
                "customer": info,
            })
        return {**base, "items": out}

    # -- demands -------------------------------------------------------
    def demands(self, subject: str) -> dict:
        base = self.data.demands(subject=subject)
        if base.get("source") != "ai_chat":
            return base
        items = base.get("items") or []
        if not items:
            return {**base, "items": [], "without_files": []}
        ids = sorted({str(i.get("customer_id") or "") for i in items if i.get("customer_id")})
        try:
            db = self.data._connect()
        except CRMDataUnavailable:
            return base
        try:
            directory = cc_directory(self.data, db, ids)
            cards, _ = cc_cards_map(db)
            area_names = cc_area_names(self.data)
        finally:
            db.close()
        out = []
        for x in items:
            cid = str(x.get("customer_id") or "")
            info = _customer_info(directory, cid)
            req = x.get("requirements") or {}
            out.append({
                **x,
                "customer": info,
                "summary": requirements_text(req, area_names),
                "suggested_properties": [_property_view(cards, c) for c in (x.get("suggested_codes") or [])],
            })
        return {**base, "items": out,
                "without_files": [i for i in out if not i.get("has_matching_files")]}

    # -- conversations -------------------------------------------------
    def conversations(self, subject: str, q: str = "") -> dict:
        base = self.data.conversations(subject=subject)
        if base.get("source") != "ai_chat":
            return base
        items = base.get("items") or []
        if not items:
            return {**base, "items": []}
        ids = sorted({str(i.get("customer_id") or "") for i in items if i.get("customer_id")})
        try:
            db = self.data._connect()
        except CRMDataUnavailable:
            return base
        try:
            directory = cc_directory(self.data, db, ids)
        finally:
            db.close()
        out = []
        for c in items:
            info = _customer_info(directory, str(c.get("customer_id") or ""))
            outcome = c.get("outcome")
            out.append({
                **c,
                "customer": info,
                "outcome_fa": {"buying": "در حال خرید", "selling": "در حال فروش", "renting": "در حال اجاره",
                               "completed": "تکمیل‌شده", "cancelled": "منصرف‌شده"}.get(str(outcome or "").lower(), ""),
            })
        needle = _norm(q.strip())
        if needle:
            out = [r for r in out if needle in _norm(
                " ".join([r["customer"]["display_name"], r["customer"]["customer_code"], r.get("outcome_fa") or ""]))]
        return {**base, "items": out}

    def conversation_detail(self, conversation_id: str, subject: str) -> dict:
        base = self.data.conversation_detail(conversation_id, subject=subject)
        if base.get("source") != "ai_chat" or not base.get("detail"):
            return base
        detail = base["detail"]
        cid = str(detail.get("customer_id") or "")
        try:
            db = self.data._connect()
        except CRMDataUnavailable:
            return base
        try:
            directory = cc_directory(self.data, db, [cid] if cid else [])
            cards, _ = cc_cards_map(db)
            area_names = cc_area_names(self.data)
        finally:
            db.close()
        ads = detail.get("suggested_ads") or {}
        detail.update({
            "customer": _customer_info(directory, cid),
            "summary": requirements_text(detail.get("requirements") or {}, area_names),
            "suggested_ads": {
                "suggested": [{"at": a.get("at"), "property": _property_view(cards, a.get("code"))}
                              for a in ads.get("suggested") or []],
                "seen": [{"at": a.get("at"), "property": _property_view(cards, a.get("code"), [a.get("card")] if a.get("card") else None)}
                         for a in ads.get("seen") or []],
                "liked": [{"at": a.get("at"), "property": _property_view(cards, a.get("code"))}
                          for a in ads.get("liked") or []],
            },
            "visits": [{"visit_id": v.get("visit_id"), "status_fa": _fa_from_map(
                VISIT_STATUS_FA, v.get("request_status") or v.get("status"), "در انتظار بررسی"),
                "property": _property_view(cards, v.get("property_code")), "created_at": v.get("created_at"),
                "purchase_timing": v.get("purchase_timing")} for v in detail.get("visits") or []],
        })
        return {**base, "detail": detail}

    # -- ads (shared listings) -----------------------------------------
    def ads(self, subject: str) -> dict:
        base = self.data.list_shares(advisor_subject=subject)
        items = base.get("items") or []
        if not items:
            return base
        ids = sorted({str(i.get("customer_id") or "") for i in items if i.get("customer_id")})
        codes = sorted({str(i.get("property_code") or "") for i in items if i.get("property_code")})
        try:
            db = self.data._connect()
        except CRMDataUnavailable:
            return base
        try:
            directory = cc_directory(self.data, db, ids)
            cards, _ = cc_cards_map(db)
        finally:
            db.close()
        out = []
        for a in items:
            info = _customer_info(directory, str(a.get("customer_id") or ""))
            out.append({
                "created_at": a.get("created_at"),
                "note": a.get("note") or "",
                "customer": info,
                "property": _property_view(cards, str(a.get("property_code") or "")),
            })
        return {**base, "items": out}

    # -- notes ---------------------------------------------------------
    def notes(self, subject: str) -> dict:
        notes = self._work_notes(subject)
        refs = sorted({str(n.get("customer_ref") or "") for n in notes if n.get("customer_ref")})
        directory: dict = {}
        if refs:
            try:
                db = self.data._connect()
            except CRMDataUnavailable:
                db = None
            if db is not None:
                try:
                    directory = cc_directory(self.data, db, refs)
                finally:
                    db.close()
        return {"ok": True, "items": self._note_rows(notes, directory)}

    # -- report --------------------------------------------------------
    def report(self, subject: str) -> dict:
        ov = self.data.overview(subject=subject)
        if ov.get("source") != "ai_chat":
            return {"ok": True, "source": ov.get("source", "unavailable")}
        visits = self.visits(subject)
        vitems = visits.get("items") or []
        stats = _visit_stats(vitems)
        sales = self.sales(subject)
        sitems = sales.get("items") or []
        active = sum(1 for s in sitems if s["stage_group"] == "active")
        won = sum(1 for s in sitems if s["stage_group"] == "won")
        statuses = stats["visit_status_counts"]
        labels = {"pending_assignment": "در انتظار تخصیص", "pending": "در انتظار بررسی",
                  "assigned": "در انتظار بازدید", "scheduled": "زمان‌بندی‌شده",
                  "completed": "انجام‌شده", "cancelled": "لغوشده", "no_result": "بدون نتیجه",
                  "rejected": "ردشده", "failed": "ناموفق", "expired": "منقضی"}
        breakdown = [{"key": k, "label": labels.get(k, k), "count": v}
                     for k, v in sorted(statuses.items(), key=lambda kv: -kv[1])]
        return {
            "ok": True, "source": "ai_chat",
            "customers": ov.get("customers", 0),
            "demands": ov.get("demands", 0),
            "open_conversations": ov.get("open_conversations", 0),
            "without_files": ov.get("without_files", 0),
            "visits_total": stats["visits_total"],
            "visits_today": ov.get("visits_today", 0),
            "visits_pending": stats["visits_pending"],
            "visits_scheduled": stats["visits_scheduled"],
            "visits_completed": stats["visits_completed"],
            "visits_cancelled": stats["visits_cancelled"],
            "visit_conversion_rate": stats["visit_conversion_rate"],
            "visit_status_counts": statuses,
            "visit_breakdown": breakdown,
            "sales_total": len(sitems),
            "sales_active": active,
            "sales_won": won,
        }

    # -- dashboard (assignments first) ---------------------------------
    def dashboard(self, subject: str, now: int | None = None) -> dict:
        now = int(time.time() if now is None else now)
        ov = self.data.overview(subject=subject)
        work = {"my_notes": 0, "due_followups": 0, "recent_notes": [], "upcoming": []}
        if self.data.engine is not None:
            try:
                from ai_chat.core.ai_chat_crm_advisor_work import AdvisorWorkRepository
                work = AdvisorWorkRepository(self.data.engine).dashboard(subject, now)
            except Exception:
                pass
        visits = self.visits(subject)
        vitems = visits.get("items") or []
        sales = self.sales(subject)
        sitems = sales.get("items") or []
        notes_raw = list(work.get("recent_notes") or []) + list(work.get("upcoming") or [])
        refs = sorted({str(n.get("customer_ref") or "") for n in notes_raw if n.get("customer_ref")})
        directory: dict = {}
        if refs:
            try:
                db = self.data._connect()
            except CRMDataUnavailable:
                db = None
            if db is not None:
                try:
                    directory = cc_directory(self.data, db, refs)
                finally:
                    db.close()
        stats = _visit_stats(vitems)
        active_sales = [s for s in sitems if s["stage_group"] == "active"]
        available = ov.get("source") == "ai_chat"
        unread_notifications = 0
        if self.data.engine is not None:
            try:
                from ai_chat.core.ai_chat_crm_reporter import list_notifications
                unread_notifications = int(list_notifications(self.data.engine, "advisor", subject).get("unread", 0))
            except Exception:
                unread_notifications = 0
        return {
            "ok": True,
            "source": "ai_chat" if available else ov.get("source", "unavailable"),
            "unread_notifications": unread_notifications,
            "stats": {
                "customers": ov.get("customers", 0) if available else 0,
                "open_conversations": ov.get("open_conversations", 0) if available else 0,
                "demands": ov.get("demands", 0) if available else 0,
                "without_files": ov.get("without_files", 0) if available else 0,
                "visits_total": stats["visits_total"],
                "visits_pending": stats["visits_pending"],
                "visits_scheduled": stats["visits_scheduled"],
                "visits_completed": stats["visits_completed"],
                "visits_cancelled": stats["visits_cancelled"],
                "visit_conversion_rate": stats["visit_conversion_rate"],
                "sales_total": len(sitems),
                "sales_active": len(active_sales),
                "sales_won": sum(1 for s in sitems if s["stage_group"] == "won"),
                "due_followups": work.get("due_followups", 0),
                "my_notes": work.get("my_notes", 0),
            },
            "visits": vitems,
            "sales": sitems,
            "upcoming": self._note_rows(work.get("upcoming") or [], directory),
            "recent_notes": self._note_rows(work.get("recent_notes") or [], directory),
        }

"""Manager-facing presentation layer.

Mirrors :mod:`ai_chat.core.ai_chat_crm_advisor_view` for the manager panel:
whole-company scope, but every payload is translated to human readable Persian
labels (customer display names, demand sentences, property cards, advisor
display names, sale stages) so the manager UI never has to render raw
database ids, property codes or workflow keys.

Underlying ids stay on the payload because the panel needs them for actions
(assign customer/sale/visit, change sale stage, ...); the UI only renders the
friendly fields.
"""
from __future__ import annotations

import re
import time

from ai_chat.core.ai_chat_crm_advisor_view import (
    SALE_STAGE_FA, _SALE_CLOSED, _clean_note_body, _customer_info, _property_view,
    _tidy_visit, requirements_text,
)
from ai_chat.core.ai_chat_crm_data import (
    NOTE_KIND_FA, PROPERTY_TYPE_FA, VISIT_STATUS_FA, CRMDataUnavailable, _WS, _fa_from_map,
    _loads, assignment_history, cc_advisor_arm_map, cc_all_notes, cc_area_names, cc_cards_map, cc_visit_cards,
    cc_directory, cc_enrich_visits, cc_toman, cc_visit_schedules,
    customer_assignments, select, subject_hash,
)

_FA_TRANS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")

VISIT_STATUS_LABELS = {
    "pending_assignment": "در انتظار تخصیص", "unassigned": "در انتظار تخصیص",
    "pending": "در انتظار بررسی", "assigned": "در انتظار بازدید",
    "scheduled": "زمان‌بندی‌شده", "completed": "انجام‌شده",
    "cancelled": "لغوشده", "no_result": "بدون نتیجه", "rejected": "ردشده",
    "failed": "ناموفق", "expired": "منقضی",
}
OUTCOME_LABELS = {
    "buying": "در حال خرید", "selling": "در حال فروش", "renting": "در حال اجاره",
    "completed": "تکمیل‌شده", "cancelled": "منصرف‌شده",
}
ACTIVITY_LABELS = {
    "identity_verified": "تأیید هویت مشتری", "customer_linked": "اتصال گفتگو به مشتری",
    "contact_registered": "ثبت اطلاعات تماس", "consent_granted": "ثبت رضایت مشتری",
    "visit_selection_added": "انتخاب فایل برای بازدید", "visit_requested": "درخواست بازدید",
    "visit_assigned": "تخصیص بازدید به مشاور", "visit_completed": "ثبت نتیجه بازدید",
    "properties_suggested": "معرفی فایل ملکی", "property_liked": "پسندیدن فایل توسط مشتری",
    "conversation_started": "شروع گفتگو",
}
ADVISOR_STATUS_FA = {"active": "فعال", "disabled": "غیرفعال", "pending_activation": "در انتظار فعال‌سازی"}
NOTE_KIND_FA = {**NOTE_KIND_FA, "call_result": "نتیجه تماس", "visit_result": "نتیجه بازدید"}


def _norm(value) -> str:
    return str(value or "").translate(_FA_TRANS).lower()


def _advisor_row(info: dict | None, fallback_username: str = "", fallback_subject: str = "") -> dict | None:
    if not info and not fallback_username and not fallback_subject:
        return None
    info = info or {}
    username = info.get("username") or fallback_username or ""
    subject = info.get("subject") or fallback_subject or ""
    name = info.get("name") or username or "مشاور"
    return {"name": name, "username": username, "subject": subject}


class ManagerView:
    """Whole-company CRM reads with Persian presentation for the manager panel."""

    def __init__(self, data):
        self.data = data
        self._maps_cache = None

    # -- directory / ownership -----------------------------------------
    def _advisor_maps(self) -> tuple[dict, dict]:
        """(username -> advisor, subject -> advisor) for the whole office."""
        if self._maps_cache is not None:
            return self._maps_cache
        by_username: dict = {}
        by_subject: dict = {}
        try:
            from ai_chat.core.ai_chat_crm_advisors import AdvisorRepository
            if self.data.engine is not None:
                for a in AdvisorRepository(self.data.engine).list(""):
                    username = str(a.get("username") or "")
                    subject = str(a.get("keycloak_subject") or "")
                    name = (str(a.get("first_name") or "") + " " + str(a.get("last_name") or "")).strip() or username
                    row = {"name": name, "username": username, "subject": subject,
                           "status": str(a.get("status") or "")}
                    if username:
                        by_username[username] = row
                    if subject:
                        by_subject[subject] = row
        except Exception:
            pass
        self._maps_cache = (by_username, by_subject)
        return self._maps_cache

    def _assignment_maps(self) -> dict:
        """Latest ownership per entity from CRM assignment history / customer links."""
        out = {"sale": {}, "visit": {}, "customer": {}, "cust_rows": {}, "hash_subject": {}}
        if self.data.engine is None:
            return out
        try:
            self.data.ensure_schema()
        except Exception:
            return out
        by_username, by_subject = self._advisor_maps()
        out["hash_subject"] = {subject_hash(row["subject"]): row["subject"]
                               for row in by_subject.values() if row.get("subject")}
        with self.data.engine.begin() as conn:
            for r in conn.execute(
                select(assignment_history.c.entity_type, assignment_history.c.entity_id,
                       assignment_history.c.advisor_subject, assignment_history.c.advisor_username,
                       assignment_history.c.created_at, assignment_history.c.id)
                .order_by(assignment_history.c.created_at, assignment_history.c.id)
            ).fetchall():
                etype = str(r[0] or "")
                if etype in ("sale", "visit", "customer"):
                    out[etype][str(r[1])] = {"subject": str(r[2] or ""), "username": str(r[3] or "")}
            for r in conn.execute(
                select(customer_assignments.c.customer_id, customer_assignments.c.advisor_subject_hash,
                       customer_assignments.c.advisor_username, customer_assignments.c.created_at,
                       customer_assignments.c.id)
                .order_by(customer_assignments.c.created_at, customer_assignments.c.id)
            ).fetchall():
                out["cust_rows"][str(r[0])] = {"hash": str(r[1] or ""), "username": str(r[2] or "")}
        return out

    def _customer_advisor(self, maps: dict, customer_id: str) -> dict | None:
        by_username, by_subject = self._advisor_maps()
        row = maps["cust_rows"].get(str(customer_id or ""))
        hist = maps["customer"].get(str(customer_id or ""))
        subject = ""
        username = ""
        if hist:
            subject, username = hist.get("subject") or "", hist.get("username") or ""
        if row:
            subject = subject or maps["hash_subject"].get(row.get("hash") or "", "")
            username = username or row.get("username") or ""
        info = by_subject.get(subject) or by_username.get(username)
        return _advisor_row(info, username, subject)

    def _entity_advisor(self, maps: dict, entity_type: str, entity_id: str,
                        fallback_arm_owner: int | None = None) -> dict | None:
        by_username, by_subject = self._advisor_maps()
        hist = maps.get(entity_type, {}).get(str(entity_id or ""))
        if hist and (hist.get("subject") or hist.get("username")):
            subject, username = hist.get("subject") or "", hist.get("username") or ""
            info = by_subject.get(subject) or by_username.get(username)
            return _advisor_row(info, username, subject)
        if fallback_arm_owner is not None:
            arm = cc_advisor_arm_map(self.data).get(int(fallback_arm_owner))
            if arm:
                info = by_username.get(arm.get("username") or "")
                return _advisor_row(info, arm.get("username") or "", info.get("subject", "") if info else "")
        return None

    def _directory(self, db, ids: list, cards: bool = False):
        directory = cc_directory(self.data, db, ids, allow_phone_view=True)
        if not cards:
            return directory, {}
        card_map, _ = cc_cards_map(db)
        return directory, card_map

    # -- customers -----------------------------------------------------
    def customers(self, q: str = "") -> dict:
        base = self.data.customers(q="")
        if base.get("source") != "ai_chat":
            return base
        items = base.get("items") or []
        if not items:
            return {**base, "items": []}
        ids = [c["customer_id"] for c in items]
        maps = self._assignment_maps()
        latest_demand: dict = {}
        latest_visit: dict = {}
        try:
            db = self.data._connect()
        except CRMDataUnavailable:
            return base
        try:
            directory, cards = self._directory(db, ids, cards=True)
            area_names = cc_area_names(self.data)
            for cid in ids:
                row = db.execute(
                    "SELECT a.requirements FROM chat_central_cases a "
                    "JOIN chat_conversations c ON c.id=a.conversation_id "
                    "WHERE c.workspace=? AND c.customer_id=? "
                    "ORDER BY a.updated_at DESC LIMIT 1", (_WS, cid)).fetchone()
                if row:
                    latest_demand[cid] = requirements_text(_loads(row["requirements"], {}), area_names)
                vrow = db.execute(
                    "SELECT v.id,v.property_code,v.status,v.created_at FROM chat_central_visits v "
                    "WHERE v.workspace=? AND v.customer_id=? "
                    "ORDER BY v.created_at DESC LIMIT 1", (_WS, cid)).fetchone()
                if vrow:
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
                "advisor": self._customer_advisor(maps, cid),
            })
        needle = _norm(q.strip())
        if needle:
            out = [r for r in out if needle in _norm(" ".join(str(x or "") for x in (
                r.get("display_name"), r.get("name"), r.get("phone"), r.get("customer_code"),
                r.get("demand_summary"), (r.get("advisor") or {}).get("name"))))]
        return {**base, "items": out}

    def customer_profile(self, customer_id: str) -> dict:
        base = self.data.customer_profile(customer_id)
        if base.get("source") != "ai_chat" or not base.get("profile"):
            return base
        profile = base["profile"]
        maps = self._assignment_maps()
        try:
            db = self.data._connect()
        except CRMDataUnavailable:
            return base
        try:
            directory, cards = self._directory(db, [customer_id], cards=True)
            area_names = cc_area_names(self.data)
            notes = cc_all_notes(self.data)
            schedules = cc_visit_schedules(self.data)
            raw_visits = [dict(v, customer_id=customer_id) for v in profile.get("visits") or []]
            enriched = cc_enrich_visits(self.data, db, raw_visits, directory, cards, notes, {},
                                        cc_advisor_arm_map(self.data), schedules)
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
                    "advisor": self._entity_advisor(maps, "visit", v.get("visit_id") or "",
                                                    e.get("owner_id")),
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
            activities = [{"action_fa": _fa_from_map(ACTIVITY_LABELS, a.get("action"), "فعالیت"),
                           "created_at": a.get("created_at")} for a in profile.get("activities") or []][:12]
        finally:
            db.close()
        info = _customer_info(directory, customer_id)
        profile.update({
            "display_name": info["display_name"],
            "customer_code": info["customer_code"],
            "name": info["name"],
            "phone": info["phone"],
            "phone_status": info["phone_status"],
            "mobile_verified": info["mobile_verified"],
            "demand_requests": demands,
            "visits": visits,
            "suggested_ads": ads_view,
            "activity_feed": activities,
            "advisor": self._customer_advisor(maps, customer_id),
        })
        return {**base, "profile": profile}

    # -- demands -------------------------------------------------------
    def demands(self) -> dict:
        base = self.data.demands()
        if base.get("source") != "ai_chat":
            return base
        items = base.get("items") or []
        if not items:
            return {**base, "items": [], "without_files": []}
        ids = sorted({str(i.get("customer_id") or "") for i in items if i.get("customer_id")})
        maps = self._assignment_maps()
        try:
            db = self.data._connect()
        except CRMDataUnavailable:
            return base
        try:
            directory, cards = self._directory(db, ids, cards=True)
            area_names = cc_area_names(self.data)
        finally:
            db.close()
        out = []
        for x in items:
            cid = str(x.get("customer_id") or "")
            info = _customer_info(directory, cid)
            out.append({
                **x,
                "customer": info,
                "summary": requirements_text(x.get("requirements") or {}, area_names),
                "suggested_properties": [_property_view(cards, c) for c in (x.get("suggested_codes") or [])],
                "advisor": self._customer_advisor(maps, cid),
            })
        return {**base, "items": out,
                "without_files": [i for i in out if not i.get("has_matching_files")]}

    # -- visits --------------------------------------------------------
    def visits(self) -> dict:
        base = self.data.visits()
        if base.get("source") != "ai_chat":
            return base
        items = base.get("items") or []
        if not items:
            return {**base, "items": []}
        ids = sorted({str(v.get("customer_id") or "") for v in items if v.get("customer_id")})
        maps = self._assignment_maps()
        try:
            db = self.data._connect()
        except CRMDataUnavailable:
            return base
        try:
            directory, _ = self._directory(db, ids)
            cards = cc_visit_cards(db, items)
            notes = cc_all_notes(self.data)
            schedules = cc_visit_schedules(self.data)
            arm_map = cc_advisor_arm_map(self.data)
            enriched = cc_enrich_visits(self.data, db, items, directory, cards, notes, {}, arm_map, schedules)
        finally:
            db.close()
        timing = {v.get("visit_id"): v.get("purchase_timing") for v in items}
        raw_props = {v.get("visit_id"): v.get("properties") or [] for v in items}
        out = []
        for v in enriched:
            v = _tidy_visit(v)
            st = str(v.get("status") or "").lower()
            props = raw_props.get(v["visit_id"]) or []
            prop_views = []
            seen_codes = set()
            for p in props:
                code = str((p or {}).get("code") or "") if isinstance(p, dict) else ""
                view = _property_view(cards, code, [p] if isinstance(p, dict) else None)
                key = view.get("code") or view.get("title")
                if key in seen_codes:
                    continue
                seen_codes.add(key)
                prop_views.append(view)
            if not prop_views and v.get("property_title"):
                prop_views = [{"title": v["property_title"], "area": v.get("property_area") or "",
                               "price_text": v.get("property_price_text") or "",
                               "space_text": "", "image": v.get("property_image"), "code": ""}]
            out.append({
                **v,
                "status_fa": v.get("status_fa") or VISIT_STATUS_LABELS.get(st, "در انتظار بررسی"),
                "purchase_timing": timing.get(v["visit_id"]),
                "properties": prop_views,
                "advisor": self._entity_advisor(maps, "visit", v["visit_id"], v.get("owner_id")),
                "needs_assignment": st in ("pending_assignment", "unassigned", "pending", ""),
                "can_record_result": st in ("assigned", "scheduled", "pending"),
            })
        return {**base, "items": out}

    # -- sales ---------------------------------------------------------
    def sales(self) -> dict:
        base = self.data.sale_requests()
        if not base.get("ok", True):
            return base
        items = base.get("items") or []
        if not items:
            return {**base, "items": []}
        ids = sorted({str(i.get("customer_id") or "") for i in items if i.get("customer_id")})
        maps = self._assignment_maps()
        directory: dict = {}
        try:
            db = self.data._connect()
        except CRMDataUnavailable:
            db = None
        if db is not None:
            try:
                directory = cc_directory(self.data, db, ids, allow_phone_view=True)
            finally:
                db.close()
        out = []
        for item in items:
            sale = item.get("sale") or {}
            cid = str(item.get("customer_id") or "")
            info = _customer_info(directory, cid)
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
            advisor = self._entity_advisor(maps, "sale", item.get("sale_id") or "")
            if advisor is None:
                advisor = self._customer_advisor(maps, cid)
            out.append({
                "sale_id": item.get("sale_id"),
                "customer_id": cid,
                "created_at": item.get("created_at"),
                "stage_key": stage,
                "stage_fa": SALE_STAGE_FA.get(stage, "ثبت اولیه"),
                "stage_group": "closed" if stage in _SALE_CLOSED else ("won" if stage == "deal" else "active"),
                "kind_fa": "خرید و فروش هم‌زمان" if both else "فروش",
                "both": both,
                "property_label": sale.get("sell_property_label") or "فایل ملکی",
                "area_text": area_text,
                "price_text": item.get("price") or "نیازمند کارشناسی قیمت",
                "specs_text": str(sale.get("sell_specs") or "").strip(),
                "specs_list": specs_list,
                "timing": sale.get("sell_timing") or "ثبت نشده",
                "purchase": purchase_view,
                "customer": info,
                "advisor": advisor,
                "assigned": bool(advisor),
                "needs_assignment": not advisor,
            })
        return {**base, "items": out}

    # -- conversations -------------------------------------------------
    def conversations(self, q: str = "") -> dict:
        base = self.data.conversations(q="")
        if base.get("source") != "ai_chat":
            return base
        items = base.get("items") or []
        if not items:
            return {**base, "items": []}
        ids = sorted({str(i.get("customer_id") or "") for i in items if i.get("customer_id")})
        maps = self._assignment_maps()
        try:
            db = self.data._connect()
        except CRMDataUnavailable:
            return base
        try:
            directory, _ = self._directory(db, ids)
        finally:
            db.close()
        out = []
        for c in items:
            cid = str(c.get("customer_id") or "")
            outcome = c.get("outcome")
            out.append({
                **c,
                "customer": _customer_info(directory, cid),
                "outcome_fa": OUTCOME_LABELS.get(str(outcome or "").lower(), ""),
                "advisor": self._customer_advisor(maps, cid),
            })
        needle = _norm(q.strip())
        if needle:
            out = [r for r in out if needle in _norm(" ".join([
                r["customer"]["display_name"], r["customer"]["customer_code"],
                r["customer"].get("phone") or "", r.get("outcome_fa") or ""]))]
        return {**base, "items": out}

    def conversation_detail(self, conversation_id: str) -> dict:
        base = self.data.conversation_detail(conversation_id)
        if base.get("source") != "ai_chat" or not base.get("detail"):
            return base
        detail = base["detail"]
        cid = str(detail.get("customer_id") or "")
        maps = self._assignment_maps()
        try:
            db = self.data._connect()
        except CRMDataUnavailable:
            return base
        try:
            directory, cards = self._directory(db, [cid] if cid else [], cards=True)
            area_names = cc_area_names(self.data)
        finally:
            db.close()
        ads = detail.get("suggested_ads") or {}
        detail.update({
            "customer": _customer_info(directory, cid),
            "summary": requirements_text(detail.get("requirements") or {}, area_names),
            "outcome_fa": OUTCOME_LABELS.get(str(detail.get("outcome") or "").lower(), ""),
            "advisor": self._customer_advisor(maps, cid),
            "suggested_ads": {
                "suggested": [{"at": a.get("at"), "property": _property_view(cards, a.get("code"))}
                              for a in ads.get("suggested") or []],
                "seen": [{"at": a.get("at"), "property": _property_view(cards, a.get("code"), [a.get("card")] if a.get("card") else None)}
                         for a in ads.get("seen") or []],
                "liked": [{"at": a.get("at"), "property": _property_view(cards, a.get("code"))}
                          for a in ads.get("liked") or []],
            },
            "visits": [{"visit_id": v.get("visit_id"),
                        "status_fa": _fa_from_map(VISIT_STATUS_FA, v.get("request_status") or v.get("status"), "در انتظار بررسی"),
                        "property": _property_view(cards, v.get("property_code")),
                        "created_at": v.get("created_at"),
                        "purchase_timing": v.get("purchase_timing")} for v in detail.get("visits") or []],
        })
        return {**base, "detail": detail}

    # -- tasks / shared ads (scoped to the manager's own advisors) -----
    def tasks(self, subjects: dict) -> dict:
        from ai_chat.core.ai_chat_crm_advisor_work import AdvisorWorkRepository
        if self.data.engine is None or not subjects:
            return {"ok": True, "items": []}
        rows = AdvisorWorkRepository(self.data.engine).manager_followups(subjects)
        refs = sorted({str(r.get("customer_ref") or "") for r in rows if r.get("customer_ref")})
        directory: dict = {}
        if refs:
            try:
                db = self.data._connect()
            except CRMDataUnavailable:
                db = None
            if db is not None:
                try:
                    directory, _ = self._directory(db, refs)
                finally:
                    db.close()
        by_username, _ = self._advisor_maps()
        out = []
        for r in rows:
            username = str(r.get("advisor") or "")
            info = _customer_info(directory, str(r.get("customer_ref") or "")) if r.get("customer_ref") else None
            kind = str(r.get("kind") or "note")
            out.append({
                **r,
                "advisor_name": (by_username.get(username) or {}).get("name") or username,
                "customer_label": (info or {}).get("display_name") or "بدون مشتری",
                "customer_phone": (info or {}).get("phone"),
                "kind_fa": NOTE_KIND_FA.get(kind, "یادداشت"),
            })
        return {"ok": True, "items": out}

    def ads(self, subjects: dict) -> dict:
        items: list = []
        by_username, _ = self._advisor_maps()
        for subject, username in (subjects or {}).items():
            try:
                rows = self.data.list_shares(advisor_subject=subject).get("items") or []
            except Exception:
                rows = []
            for r in rows:
                items.append({**r, "advisor_username": username})
        if not items:
            return {"ok": True, "items": []}
        ids = sorted({str(i.get("customer_id") or "") for i in items if i.get("customer_id")})
        try:
            db = self.data._connect()
        except CRMDataUnavailable:
            return {"ok": True, "items": []}
        try:
            directory, cards = self._directory(db, ids, cards=True)
        finally:
            db.close()
        out = []
        for a in sorted(items, key=lambda x: x.get("created_at") or 0, reverse=True):
            cid = str(a.get("customer_id") or "")
            username = a.get("advisor_username") or ""
            out.append({
                "created_at": a.get("created_at"),
                "note": a.get("note") or "",
                "customer": _customer_info(directory, cid),
                "property": _property_view(cards, str(a.get("property_code") or "")),
                "advisor": _advisor_row(by_username.get(username), username),
            })
        return {"ok": True, "items": out}

    # -- report --------------------------------------------------------
    def report(self) -> dict:
        base = self.data.report()
        if base.get("source") != "ai_chat":
            return {"ok": True, "source": base.get("source", "unavailable")}
        visits = self.visits()
        vitems = visits.get("items") or []
        sales = self.sales()
        sitems = sales.get("items") or []
        counts: dict = {}
        for v in vitems:
            st = str(v.get("status") or "").lower()
            counts[st] = counts.get(st, 0) + 1
        total = len(vitems)
        completed = counts.get("completed", 0)
        pending = sum(counts.get(k, 0) for k in ("pending_assignment", "unassigned", "pending", "assigned", "scheduled"))
        scheduled = sum(counts.get(k, 0) for k in ("assigned", "scheduled"))
        breakdown = [{"key": k, "label": VISIT_STATUS_LABELS.get(k, k), "count": n}
                     for k, n in sorted(counts.items(), key=lambda kv: -kv[1])]
        stages: dict = {}
        for s in sitems:
            stages[s["stage_key"]] = stages.get(s["stage_key"], 0) + 1
        stage_breakdown = [{"key": k, "label": SALE_STAGE_FA.get(k, k), "count": n}
                           for k, n in sorted(stages.items(), key=lambda kv: -kv[1])]
        # Per-advisor roll-up from the same enriched lists.
        by_username, by_subject = self._advisor_maps()
        per: dict = {}

        def _bucket(advisor):
            if not advisor:
                return per.setdefault("__none__", {
                    "name": "بدون مشاور", "username": "", "status": "", "customers": 0,
                    "visits_total": 0, "visits_completed": 0, "sales_total": 0,
                    "sales_active": 0, "sales_won": 0})
            key = advisor.get("username") or advisor.get("subject") or advisor.get("name")
            row = by_username.get(key) or by_subject.get(advisor.get("subject") or "")
            return per.setdefault(key, {
                "name": advisor.get("name") or key, "username": advisor.get("username") or "",
                "status": (row or {}).get("status") or "", "customers": 0,
                "visits_total": 0, "visits_completed": 0, "sales_total": 0,
                "sales_active": 0, "sales_won": 0})

        customer_items = self.customers().get("items") or []
        for c in customer_items:
            adv = c.get("advisor")
            if adv:
                _bucket(adv)["customers"] += 1
        for v in vitems:
            b = _bucket(v.get("advisor"))
            b["visits_total"] += 1
            if str(v.get("status") or "").lower() == "completed":
                b["visits_completed"] += 1
        for s in sitems:
            b = _bucket(s.get("advisor"))
            b["sales_total"] += 1
            if s["stage_group"] == "active":
                b["sales_active"] += 1
            if s["stage_group"] == "won":
                b["sales_won"] += 1
        advisors = sorted((r for k, r in per.items() if k != "__none__"),
                          key=lambda r: (-r["sales_total"], -r["visits_total"], r["name"]))
        return {
            "ok": True, "source": "ai_chat",
            "customers": base.get("customers", 0),
            "demands": base.get("demands", 0),
            "open_conversations": base.get("open_conversations", 0),
            "without_files": base.get("without_files", 0),
            "visits_total": total,
            "visits_today": base.get("visits_today", 0),
            "visits_pending": pending,
            "visits_scheduled": scheduled,
            "visits_completed": completed,
            "visits_cancelled": counts.get("cancelled", 0),
            "visits_no_result": counts.get("no_result", 0),
            "visit_conversion_rate": round(completed * 100 / total) if total else 0,
            "visit_status_counts": counts,
            "visit_breakdown": breakdown,
            "sales_total": len(sitems),
            "sales_active": sum(1 for s in sitems if s["stage_group"] == "active"),
            "sales_won": sum(1 for s in sitems if s["stage_group"] == "won"),
            "sales_pending": sum(1 for s in sitems if s.get("needs_assignment")),
            "sales_assigned": sum(1 for s in sitems if s.get("assigned")),
            "sales_stage_breakdown": stage_breakdown,
            "advisors": advisors,
            "unassigned_customers": sum(1 for c in customer_items if not c.get("advisor")),
        }

    # -- overview (assignments first) ----------------------------------
    def overview(self, advisor_rows: list | None = None, now: int | None = None) -> dict:
        now = int(time.time() if now is None else now)
        ov = self.data.overview()
        advisor_rows = list(advisor_rows or [])
        visits = self.visits()
        vitems = visits.get("items") or []
        sales = self.sales()
        sitems = sales.get("items") or []
        due_tasks = 0
        if self.data.engine is not None:
            try:
                from ai_chat.core.ai_chat_crm_advisor_work import AdvisorWorkRepository
                subjects = {a["keycloak_subject"]: a["username"] for a in advisor_rows
                            if a.get("keycloak_subject")}
                if subjects:
                    due_tasks = AdvisorWorkRepository(self.data.engine).manager_followups(subjects, due_at=now)
            except Exception:
                due_tasks = 0
        unread = 0
        if self.data.engine is not None:
            try:
                from ai_chat.core.ai_chat_crm_reporter import list_notifications
                unread = int(list_notifications(self.data.engine, "manager").get("unread", 0))
            except Exception:
                unread = 0
        recent = []
        for a in advisor_rows[:6]:
            name = (str(a.get("first_name") or "") + " " + str(a.get("last_name") or "")).strip() or str(a.get("username") or "")
            recent.append({
                "id": a.get("id"), "name": name, "username": a.get("username") or "",
                "mobile": a.get("mobile") or "", "status": a.get("status") or "",
                "status_fa": ADVISOR_STATUS_FA.get(a.get("status") or "", a.get("status") or ""),
            })
        available = ov.get("source") == "ai_chat"
        counts = {k: v for k, v in ov.items() if k not in {"ok", "source"}}
        if not available:
            counts = {"customers": 0, "demands": 0, "visits_today": 0, "open_conversations": 0,
                      "visits_total": 0, "visits_completed": 0, "visits_pending": 0,
                      "visits_scheduled": 0, "visits_cancelled": 0, "visits_no_result": 0,
                      "visit_conversion_rate": 0, "visits_new": 0, "without_files": 0}
        return {
            "ok": True,
            "source": ov.get("source", "unavailable"),
            **counts,
            "due_tasks": due_tasks,
            "active_advisors": sum(1 for a in advisor_rows if a.get("status") == "active"),
            "advisors_total": len(advisor_rows),
            "sales_total": len(sitems),
            "sales_pending": sum(1 for s in sitems if s.get("needs_assignment")),
            "sales_active": sum(1 for s in sitems if s["stage_group"] == "active"),
            "sales_won": sum(1 for s in sitems if s["stage_group"] == "won"),
            "unread_notifications": unread,
            "recent_advisors": recent,
            "visits": vitems,
            "sales": sitems,
        }

"""Super-admin "AI Chat users" presentation layer.

Turns raw ``chat_customers`` / ``chat_customer_intake`` / ``chat_identities``
rows into a clean, deduplicated, Persian-labelled user directory.

It solves the three defects seen in the superadmin users page:
1. **Duplicate users** — the contact-conflict / race path could leave several
   customer rows with an intake name but no mobile identity for the same
   person. Rows that share a phone, or a phone-less row whose name matches a
   phone-bearing customer, are consolidated into one canonical user while
   every conversation, message, consent, demand and visit is preserved.
2. **Missing phone** — every user gets an explicit, consistent ``phone_state``
   and Persian ``phone_state_fa`` (تأیید‌شده / اظهارشده / بدون شماره).
3. **Inconsistent status wording** — one vocabulary for the user lifecycle
   (``status_fa``: مشتری CRM / ثبت‌نام‌شده) plus a separate follow-up state
   (``followup_fa``) so the list and the 360° profile always agree.

Underlying customer ids stay on the payload only for navigation/actions; the
UI renders the friendly fields.
"""
from __future__ import annotations

import re
import time

from ai_chat.core.ai_chat_crm_data import (
    _WS, cc_directory, cc_format_phone, cc_short_code, cc_staff_directory,
    _cc_has_table,
)

_FA_TRANS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")

PHONE_STATE_FA = {
    "verified": "تأیید‌شده",
    "asserted": "اظهارشده",
    "none": "بدون شماره",
    "invalid": "شماره نامعتبر",
    "conflict": "تضاد نام",
}
STATUS_FA = {
    "crm": "مشتری CRM",
    "registered": "ثبت‌نام‌شده",
}
CONSENT_FA = {
    "advisor_share": "اشتراک با مشاور",
    "phone_contact": "تماس تلفنی",
    "viewing": "مشاهده ملک",
}


def _norm_name(value) -> str:
    text = " ".join(str(value or "").split())
    return text.replace("ي", "ی").replace("ك", "ک").replace("\u200c", "").strip()


def _norm_phone(value) -> str:
    return re.sub(r"\D", "", str(value or "").translate(_FA_TRANS))


def _phone_state(info: dict) -> tuple[str, str]:
    """Return (phone_state_key, phone_state_fa) for a directory entry."""
    status = info.get("phone_status")
    if info.get("phone_conflict"):
        return "conflict", PHONE_STATE_FA["conflict"]
    if info.get("mobile_verified") and info.get("phone"):
        return "verified", PHONE_STATE_FA["verified"]
    if info.get("phone"):
        return "asserted", PHONE_STATE_FA["asserted"]
    if status == "invalid":
        return "invalid", PHONE_STATE_FA["invalid"]
    return "none", PHONE_STATE_FA["none"]


def _followup_fa(visits: int, notes: int, assigned: bool) -> str | None:
    if visits:
        return "دارای بازدید"
    if notes:
        return "پیگیری‌شده"
    if assigned:
        return "در حال پیگیری"
    return "بدون پیگیری"


class SuperadminUsersView:
    """Whole-company AI Chat registrant directory with clean presentation."""

    def __init__(self, data, clock=None):
        self.data = data
        self.clock = clock or time.time

    def _connect(self):
        return self.data._connect()

    def _raw_records(self, db, q: str = "") -> dict:
        """Collect one raw record per chat_customer, with counts and identity."""
        staff_names = {k: (v.get("name") or k) for k, v in cc_staff_directory(self.data).items()}
        try:
            ids = [r[0] for r in db.execute("SELECT id FROM chat_customers ORDER BY created_at")]
        except Exception:
            ids = []
        if not ids:
            ids = [r[0] for r in db.execute(
                "SELECT DISTINCT customer_id FROM chat_conversations "
                "WHERE workspace=? AND customer_id IS NOT NULL", (_WS,))]
        directory = cc_directory(self.data, db, ids, allow_phone_view=True)
        consented = set()
        if _cc_has_table(db, "chat_consents"):
            try:
                consented = {r[0] for r in db.execute(
                    "SELECT DISTINCT customer_id FROM chat_consents WHERE workspace=? "
                    "AND purpose='advisor_share' AND notice_version='melketabriz-visit-v1' "
                    "AND withdrawn_at IS NULL", (_WS,))}
            except Exception:
                consented = set()
        assignment_map = self.data._customer_assignment_map(ids)

        conv_counts = {}
        for r in db.execute(
                "SELECT customer_id, COUNT(*) c, MAX(created_at) last_at, MIN(created_at) first_at "
                "FROM chat_conversations WHERE workspace=? AND customer_id IS NOT NULL "
                "GROUP BY customer_id", (_WS,)):
            conv_counts[r["customer_id"]] = (int(r["c"]), r["last_at"], r["first_at"])
        created_map = {}
        try:
            for r in db.execute("SELECT id, created_at FROM chat_customers"):
                created_map[r[0]] = r[1]
        except Exception:
            created_map = {}
        msg_counts = {}
        viewed_counts = {}
        likes_counts = {}
        for target, sql in (
            (msg_counts, "SELECT c.customer_id, COUNT(*) c FROM chat_messages m "
             "JOIN chat_conversations c ON c.id=m.conversation_id "
             "WHERE c.workspace=? AND c.customer_id IS NOT NULL GROUP BY c.customer_id"),
            (viewed_counts, "SELECT c.customer_id, COUNT(DISTINCT p.property_code) c FROM chat_property_cards p "
             "JOIN chat_conversations c ON c.id=p.conversation_id "
             "WHERE c.workspace=? AND c.customer_id IS NOT NULL GROUP BY c.customer_id"),
            (likes_counts, "SELECT c.customer_id, COUNT(DISTINCT p.property_code) c FROM chat_property_likes p "
             "JOIN chat_conversations c ON c.id=p.conversation_id "
             "WHERE c.workspace=? AND c.customer_id IS NOT NULL GROUP BY c.customer_id"),
        ):
            try:
                for r in db.execute(sql, (_WS,)):
                    target[r[0]] = int(r[1])
            except Exception:
                pass
        demand_counts = {}
        try:
            for r in db.execute(
                    "SELECT c.customer_id, COUNT(*) c FROM chat_central_cases a "
                    "JOIN chat_conversations c ON c.id=a.conversation_id "
                    "WHERE c.workspace=? GROUP BY c.customer_id", (_WS,)):
                demand_counts[r["cid"] if "cid" in r.keys() else r[0]] = int(r["c"])
        except Exception:
            pass
        visit_counts = {}
        try:
            for r in db.execute(
                    "SELECT customer_id, COUNT(*) c FROM chat_central_visits "
                    "WHERE workspace=? GROUP BY customer_id", (_WS,)):
                visit_counts[r[0]] = int(r[1])
        except Exception:
            pass
        note_counts = {}
        try:
            for r in db.execute(
                    "SELECT customer_id, COUNT(*) c FROM chat_activities "
                    "WHERE workspace=? AND action IN ('note_created','followup_created','call_result','visit_result') "
                    "GROUP BY customer_id", (_WS,)):
                note_counts[r[0]] = int(r[1])
        except Exception:
            pass

        records = {}
        for cid in ids:
            info = directory.get(cid) or {}
            cc = conv_counts.get(cid, (0, None, None))
            conv_n, last_at, first_at = cc if isinstance(cc, tuple) else (0, None, None)
            created_at = created_map.get(cid) or first_at or 0
            asg = assignment_map.get(cid)
            assigned_to = "تخصیص نیافته"
            if asg:
                assigned_to = staff_names.get(str(asg.get("advisor_username") or "")) or asg.get("advisor_username") or "تخصیص نیافته"
            phone = info.get("phone")
            is_crm = cid in consented
            records[cid] = {
                "customer_id": cid,
                "customer_code": info.get("customer_code") or cc_short_code("م", cid),
                "customer_name": info.get("name"),
                "normalized_name": _norm_name(info.get("name")),
                "is_anonymous": bool(info.get("is_anonymous")),
                "phone": phone,
                "normalized_phone": _norm_phone(phone),
                "phone_status": info.get("phone_status") or "not_recorded",
                "phone_conflict": False,
                "mobile_verified": bool(info.get("mobile_verified")),
                "consents": info.get("consents") or [],
                "is_crm_customer": is_crm,
                "status_key": "crm" if is_crm else "registered",
                "status_fa": STATUS_FA["crm" if is_crm else "registered"],
                "conversations": conv_n,
                "messages": msg_counts.get(cid, 0),
                "viewed_files": viewed_counts.get(cid, 0),
                "likes": likes_counts.get(cid, 0),
                "demands": demand_counts.get(cid, 0),
                "visits": visit_counts.get(cid, 0),
                "followup_fa": _followup_fa(visit_counts.get(cid, 0), note_counts.get(cid, 0), bool(asg)),
                "first_activity_at": first_at,
                "last_activity_at": last_at,
                "created_at": created_at,
                "assigned_to": assigned_to,
                "advisor_relation": (asg.get("advisor_username") if asg else "تخصیص نیافته"),
            }
        # A mobile asserted by two different names is an identity conflict:
        # never fold those people into one user, but show the number with a
        # clear "تضاد نام" label rather than an unexplained "no phone".
        by_phone: dict[str, list[dict]] = {}
        for rec in records.values():
            if rec["normalized_phone"] and re.fullmatch(r"09\d{9}", rec["normalized_phone"]):
                by_phone.setdefault(rec["normalized_phone"], []).append(rec)
        for recs in by_phone.values():
            names = {r["normalized_name"] for r in recs if r["normalized_name"]}
            if len(names) > 1:
                for rec in recs:
                    rec["phone_conflict"] = True
        for rec in records.values():
            state, fa = _phone_state(rec)
            rec["phone_state"], rec["phone_state_fa"] = state, fa
        return records

    @staticmethod
    def _group_records(records: dict) -> list[list[dict]]:
        """Consolidate duplicate customer rows into canonical user groups.

        Two customers are the same person when they share a valid normalized
        mobile AND the same normalized name (or one has no name), or when a
        phone-less row has the exact same normalized name as a phone-bearing
        customer (the contact-conflict duplicate signature). Distinct phones
        with the same name, and one phone with different names, are NEVER
        merged.
        """
        ordered = sorted(records.values(), key=lambda r: (float(r["created_at"] or 0),
                                                           r["customer_id"]))
        parent = {r["customer_id"]: r["customer_id"] for r in ordered}

        def find(cid):
            while parent[cid] != cid:
                parent[cid] = parent[parent[cid]]
                cid = parent[cid]
            return cid

        def union(a, b):
            ra, rb = find(a), find(b)
            if ra == rb:
                return
            # earliest / most established row wins as canonical
            a_rec, b_rec = records[ra], records[rb]
            if (float(b_rec["created_at"] or 0), b_rec["conversations"]) < (
                    float(a_rec["created_at"] or 0), a_rec["conversations"]):
                ra, rb = rb, ra
            parent[rb] = ra

        by_phone: dict[str, str] = {}
        for rec in ordered:
            phone = rec["normalized_phone"]
            if not (phone and re.fullmatch(r"09\d{9}", phone)):
                continue
            other = by_phone.get(phone)
            if other:
                other_rec = records[other]
                same_person = (not other_rec["normalized_name"] or not rec["normalized_name"]
                               or other_rec["normalized_name"] == rec["normalized_name"])
                if same_person:
                    union(other, rec["customer_id"])
            else:
                by_phone[phone] = rec["customer_id"]

        # After phone merges, one canonical per phone-bearing name.
        by_named_phone: dict[str, str] = {}
        for rec in ordered:
            root = find(rec["customer_id"])
            if root != rec["customer_id"]:
                continue
            lead = records[root]
            if lead["normalized_phone"] and lead["normalized_name"]:
                key = lead["normalized_name"]
                if key not in by_named_phone:
                    by_named_phone[key] = root

        # A phone-less row matching a phone-bearing customer's name is the
        # conflict-created duplicate of that customer.
        for rec in ordered:
            if rec["normalized_phone"] or not rec["normalized_name"]:
                continue
            target = by_named_phone.get(rec["normalized_name"])
            if target:
                union(target, rec["customer_id"])

        groups: dict[str, list[dict]] = {}
        for rec in ordered:
            groups.setdefault(find(rec["customer_id"]), []).append(rec)
        return list(groups.values())

    @staticmethod
    def _merge_group(group: list[dict]) -> dict:
        """Fold a duplicate group into one canonical user payload."""
        # Canonical = most established row (earliest created_at, then most conversations).
        lead = sorted(group, key=lambda r: (float(r["created_at"] or 0), -r["conversations"]))[0]
        out = dict(lead)
        add_keys = ("conversations", "messages", "viewed_files", "likes", "demands", "visits")
        for key in add_keys:
            out[key] = sum(int(r.get(key) or 0) for r in group)
        out["is_crm_customer"] = any(r["is_crm_customer"] for r in group)
        out["status_key"] = "crm" if out["is_crm_customer"] else "registered"
        out["status_fa"] = STATUS_FA[out["status_key"]]
        out["consents"] = sorted({c for r in group for c in r["consents"]})
        out["created_at"] = min((r["created_at"] for r in group if r["created_at"]), default=None)
        out["first_activity_at"] = min((r["first_activity_at"] for r in group if r["first_activity_at"]), default=None)
        out["last_activity_at"] = max((r["last_activity_at"] for r in group if r["last_activity_at"]), default=None)
        for r in group:
            if r["assigned_to"] and r["assigned_to"] != "تخصیص نیافته":
                out["assigned_to"] = r["assigned_to"]
                out["advisor_relation"] = r["advisor_relation"]
                break
        # Follow-up state reflects merged visits/notes/assignment.
        has_notes = any(r["followup_fa"] in ("پیگیری‌شده", "دارای بازدید") for r in group)
        out["followup_fa"] = _followup_fa(out["visits"], int(has_notes),
                                          out["assigned_to"] != "تخصیص نیافته")
        name = lead["customer_name"] or next((r["customer_name"] for r in group if r["customer_name"]), None)
        out["customer_name"] = name
        out["customer_label"] = name or ("مشتری ناشناس " + lead["customer_code"])
        out["duplicate_count"] = len(group)
        out["merged_ids"] = [r["customer_id"] for r in group]
        return out

    def _public_item(self, merged: dict) -> dict:
        return {
            "customer_id": merged["customer_id"],
            "customer_code": merged["customer_code"],
            "customer_label": merged["customer_label"],
            "customer_name": merged["customer_name"],
            "is_anonymous": merged["is_anonymous"],
            "phone": merged["phone"],
            "phone_status": merged["phone_status"],
            "phone_state": merged["phone_state"],
            "phone_state_fa": merged["phone_state_fa"],
            "phone_conflict": bool(merged.get("phone_conflict")),
            "mobile_verified": merged["mobile_verified"],
            "contact_type": ("verified" if merged["phone_state"] == "verified" else
                             ("asserted" if merged["phone"] else "none")),
            "channel": "AI Chat",
            "consents": merged["consents"],
            "is_crm_customer": merged["is_crm_customer"],
            "status_key": merged["status_key"],
            "status_fa": merged["status_fa"],
            "followup_fa": merged["followup_fa"],
            "conversations": merged["conversations"],
            "messages": merged["messages"],
            "viewed_files": merged["viewed_files"],
            "likes": merged["likes"],
            "demands": merged["demands"],
            "visits": merged["visits"],
            "last_activity_at": merged["last_activity_at"],
            "first_activity_at": merged["first_activity_at"],
            "created_at": merged["created_at"],
            "assigned_to": merged["assigned_to"],
            "advisor_relation": merged["advisor_relation"],
        }

    def users(self, q: str = "") -> dict:
        db = self._connect()
        try:
            records = self._raw_records(db)
            merged = [self._merge_group(g) for g in self._group_records(records)]
        finally:
            db.close()

        now = float(self.clock())
        import datetime as _dtmod
        _nowdt = _dtmod.datetime.fromtimestamp(now, _dtmod.timezone.utc).replace(tzinfo=None)
        today_start = _dtmod.datetime(_nowdt.year, _nowdt.month, _nowdt.day).timestamp()
        month_start = _dtmod.datetime(_nowdt.year, _nowdt.month, 1).timestamp()

        kpis = {
            "total": len(merged),
            "today": 0,
            "month": 0,
            "active": 0,
            "returning": 0,
            "no_conversation": 0,
            "converted": 0,
            "without_phone": 0,
            "merged_duplicates": sum(max(0, m["duplicate_count"] - 1) for m in merged),
        }
        for m in merged:
            created_at = float(m["created_at"] or 0)
            last_at = float(m["last_activity_at"] or 0)
            first_at = float(m["first_activity_at"] or 0)
            if created_at >= today_start:
                kpis["today"] += 1
            if created_at >= month_start:
                kpis["month"] += 1
            if m["conversations"] == 0:
                kpis["no_conversation"] += 1
            if last_at >= (now - 30 * 86400):
                kpis["active"] += 1
            if first_at and first_at < today_start and m["conversations"] > 0 and last_at >= today_start:
                kpis["returning"] += 1
            if m["is_crm_customer"]:
                kpis["converted"] += 1
            if not m["phone"]:
                kpis["without_phone"] += 1

        ql = q.strip().lower()
        items = []
        for m in sorted(merged, key=lambda x: -(float(x["last_activity_at"] or x["created_at"] or 0))):
            item = self._public_item(m)
            if ql:
                hay = " ".join(str(item.get(k) or "") for k in (
                    "customer_label", "phone", "customer_code", "status_fa", "phone_state_fa")).lower()
                if ql not in hay:
                    continue
            items.append(item)
        return {"ok": True, "source": "ai_chat", "items": items, "kpis": kpis}

    def group_for(self, user_id: str) -> dict | None:
        """Return the merged record for the canonical user containing user_id."""
        db = self._connect()
        try:
            records = self._raw_records(db)
            groups = self._group_records(records)
        finally:
            db.close()
        for group in groups:
            if any(r["customer_id"] == user_id for r in group):
                return self._merge_group(group)
        if user_id in records:
            return self._merge_group([records[user_id]])
        return None

    def profile(self, user_id: str) -> dict | None:
        """Consistent 360° profile summary for a user (consented or not)."""
        merged = self.group_for(user_id)
        if merged is None:
            return None
        ids = merged["merged_ids"]
        db = self._connect()
        try:
            directory = cc_directory(self.data, db, ids, allow_phone_view=True)
            info = directory.get(merged["customer_id"]) or {}
            conv_rows = db.execute(
                "SELECT c.id, c.created_at, a.outcome FROM chat_conversations c "
                "LEFT JOIN chat_central_cases a ON a.conversation_id=c.id "
                "WHERE c.workspace=? AND c.customer_id IN (%s) ORDER BY c.created_at DESC" %
                ",".join("?" * len(ids)), (_WS, *ids)).fetchall()
            msg_counts = {}
            try:
                for r in db.execute(
                        "SELECT m.conversation_id, COUNT(*) c FROM chat_messages m "
                        "JOIN chat_conversations c ON c.id=m.conversation_id "
                        "WHERE c.workspace=? AND c.customer_id IN (%s) GROUP BY m.conversation_id" %
                        ",".join("?" * len(ids)), (_WS, *ids)):
                    msg_counts[str(r[0])] = int(r[1])
            except Exception:
                pass
            from ai_chat.core.ai_chat_crm_data import OUTCOME_FA, _fa_from_map
            conversations_list = []
            timeline = []
            for r in conv_rows:
                cid_conv = str(r["id"])
                code = cc_short_code("گ", cid_conv)
                created = r["created_at"]
                conversations_list.append({
                    "conversation_id": cid_conv, "conversation_code": code,
                    "customer_id": merged["customer_id"], "customer_label": merged["customer_label"],
                    "created_at": created, "topic": "نیاز استخراج نشده است",
                    "message_count": msg_counts.get(cid_conv, 0), "messages_available": True,
                    "outcome_fa": _fa_from_map(OUTCOME_FA, r["outcome"], "نتیجه ثبت نشده"),
                    "suggested_count": 0, "has_matching_files": False,
                    "unanswered": False, "has_requirements": False,
                })
                timeline.append({"time": created, "icon": "lucide:messages-square",
                                 "title": "گفتگوی " + code, "detail": ""})
        finally:
            db.close()
        last_activity = max([float(x["created_at"] or 0) for x in conversations_list] + [0]) or None
        phone_state, phone_state_fa = _phone_state({
            **info, "phone": merged["phone"], "phone_conflict": merged.get("phone_conflict")})
        return {
            "customer_id": merged["customer_id"],
            "customer_code": merged["customer_code"],
            "customer_label": merged["customer_label"],
            "customer_name": merged["customer_name"],
            "phone": merged["phone"],
            "phone_status": merged["phone_status"],
            "phone_state": phone_state,
            "phone_state_fa": phone_state_fa,
            "phone_conflict": bool(merged.get("phone_conflict")),
            "mobile_verified": merged["mobile_verified"],
            "consents": merged["consents"],
            "is_crm_customer": merged["is_crm_customer"],
            "status_key": merged["status_key"],
            "status_fa": merged["status_fa"],
            "followup_fa": merged["followup_fa"],
            "primary_need": "تقاضایی ثبت نشده است",
            "budget_text": "ثبت نشده",
            "areas_text": "ثبت نشده",
            "conversations": len(conversations_list),
            "demands": merged["demands"],
            "visits": merged["visits"],
            "last_activity_at": last_activity,
            "assigned_to": merged["assigned_to"],
            "advisor_username": merged["advisor_relation"],
            "is_registered_user": not merged["is_crm_customer"],
            "demands_list": [],
            "visits_list": [],
            "conversations_list": conversations_list,
            "followups": [],
            "suggested_ads": {"suggested": [], "seen": [], "liked": []},
            "timeline": sorted(timeline, key=lambda x: -float(x.get("time") or 0)),
            "activities": [],
        }

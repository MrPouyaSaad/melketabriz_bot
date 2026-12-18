"""Advisor work notes (Phase 07).

Additive table for an advisor's own notes, call results, visit results and
follow-up times. Every query is scoped to the logged-in advisor subject, so
an advisor can only ever read or write their own rows. Customer/conversation
data itself arrives in Phase 08; ``customer_ref`` is the future customer id.
"""
from __future__ import annotations

import re
import time

from sqlalchemy import Column, Integer, MetaData, String, Table, Text, and_, func, insert, select, update

_metadata = MetaData()
notes_table = Table(
    "ai_chat_crm_advisor_notes", _metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("advisor_subject", String(255), nullable=False, index=True),
    Column("customer_ref", String(255), nullable=False, default=""),
    Column("kind", String(32), nullable=False, default="note"),
    Column("body", Text, nullable=False, default=""),
    Column("next_followup_at", Integer, nullable=False, default=0),
    Column("created_at", Integer, nullable=False),
    Column("updated_at", Integer, nullable=False),
)
NOTE_TABLES = (notes_table,)
KINDS = ("note", "call_result", "visit_result", "followup")
_PUBLIC = ("id", "customer_ref", "kind", "body", "next_followup_at", "created_at", "updated_at")


class AdvisorWorkRepository:
    def __init__(self, engine):
        self.engine = engine
        self._ensured = False

    def ensure_schema(self) -> None:
        if not self._ensured:
            _metadata.create_all(self.engine, tables=list(NOTE_TABLES), checkfirst=True)
            self._ensured = True

    def manager_followups(self, subjects, *, due_at=None):
        """Read only scheduled follow-ups for the manager's own advisors."""
        if not subjects:
            return 0 if due_at is not None else []
        self.ensure_schema()
        t = notes_table.c
        scope = and_(t.advisor_subject.in_(list(subjects)), t.next_followup_at > 0)
        with self.engine.connect() as conn:
            if due_at is not None:
                return conn.scalar(select(func.count()).select_from(notes_table).where(
                    scope, t.next_followup_at <= due_at))
            rows = conn.execute(select(t.advisor_subject, t.next_followup_at, t.kind, t.customer_ref)
                                .where(scope).order_by(t.next_followup_at, t.id)).mappings()
            return [{"advisor": subjects[row["advisor_subject"]], "kind": row["kind"],
                     "customer_ref": row["customer_ref"], "next_followup_at": row["next_followup_at"]}
                    for row in rows]

    def list_notes(self, advisor_subject: str, customer_ref: str = "") -> list[dict]:
        self.ensure_schema()
        stmt = select(notes_table).where(
            notes_table.c.advisor_subject == advisor_subject
        ).order_by(notes_table.c.id.desc())
        if customer_ref:
            stmt = stmt.where(notes_table.c.customer_ref == customer_ref)
        with self.engine.begin() as conn:
            rows = conn.execute(stmt).mappings().all()
        return [{k: r[k] for k in _PUBLIC} for r in rows]

    def dashboard(self, advisor_subject: str, now: int) -> dict:
        """Fetch totals and the two five-row dashboard lists without loading every note."""
        self.ensure_schema()
        t = notes_table.c
        mine = t.advisor_subject == advisor_subject
        fields = [t[k] for k in _PUBLIC]
        with self.engine.connect() as conn:
            total = conn.scalar(select(func.count()).select_from(notes_table).where(mine))
            due = conn.scalar(select(func.count()).select_from(notes_table).where(
                mine, t.next_followup_at > 0, t.next_followup_at <= now))
            recent = conn.execute(select(*fields).where(mine).order_by(t.id.desc()).limit(5)).mappings().all()
            upcoming = conn.execute(select(*fields).where(mine, t.next_followup_at > now)
                                    .order_by(t.next_followup_at, t.id).limit(5)).mappings().all()
        return {"my_notes": total, "due_followups": due, "recent_notes": list(map(dict, recent)),
                "upcoming": list(map(dict, upcoming))}

    def upcoming_followups(self, advisor_subject: str, now: int | None = None) -> list[dict]:
        now = int(time.time() if now is None else now)
        self.ensure_schema()
        stmt = select(notes_table).where(and_(
            notes_table.c.advisor_subject == advisor_subject,
            notes_table.c.next_followup_at > now,
        )).order_by(notes_table.c.next_followup_at)
        with self.engine.begin() as conn:
            rows = conn.execute(stmt).mappings().all()
        return [{k: r[k] for k in _PUBLIC} for r in rows]

    def create_note(self, advisor_subject: str, values: dict, now: int) -> dict:
        self.ensure_schema()
        kind = str(values.get("kind") or "note").strip()
        if kind not in KINDS:
            raise ValueError("invalid note kind")
        body = str(values.get("body") or "").strip()
        customer_ref = str(values.get("customer_ref") or "").strip()[:255]
        if not body and kind != "followup":
            raise ValueError("body is required")
        if len(body) > 4000:
            raise ValueError("body is too long")
        try:
            nxt = int(values.get("next_followup_at") or 0)
        except (TypeError, ValueError):
            raise ValueError("invalid follow-up time") from None
        if kind == "followup" and nxt <= 0:
            raise ValueError("follow-up time is required")
        with self.engine.begin() as conn:
            result = conn.execute(insert(notes_table).values(
                advisor_subject=advisor_subject, customer_ref=customer_ref,
                kind=kind, body=body, next_followup_at=nxt,
                created_at=now, updated_at=now))
            row = conn.execute(select(notes_table).where(
                notes_table.c.id == result.inserted_primary_key[0])).mappings().first()
        return {k: row[k] for k in _PUBLIC}

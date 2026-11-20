from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import func, select

from .db import init_db, session_scope
from .models import BaleBotIdentity, BotUser, Event, Lead, Tenant
from .tenant_dimensions import normalize_tenant_dimensions


def _rows(path: Path) -> list[dict]:
    if not path.exists():
        return []
    result = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            try:
                result.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return result


def _key(value: dict) -> str:
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode()).hexdigest()


def preview(base_dir: Path) -> dict:
    users = _rows(base_dir / "users.jsonl")
    messages = _rows(base_dir / "messages.jsonl")
    leads = _rows(base_dir / "leads.jsonl")
    user_ids = [str(row.get("user_id", "")).strip() for row in users]
    valid_users = [value for value in user_ids if value]
    incomplete = sum(1 for row in users if not str(row.get("user_id", "")).strip() or not str(row.get("chat_id", "")).strip())
    result = {
        "tenant_id": "tenant_001",
        "users_source": len(users), "messages_source": len(messages), "leads_source": len(leads),
        "user_fields": sorted(users[0].keys()) if users else [],
        "users_valid": len(set(valid_users)), "users_incomplete": incomplete,
        "messages_fields": sorted(messages[0].keys()) if messages else [],
        "leads_fields": sorted(leads[0].keys()) if leads else [],
    }
    init_db()
    with session_scope() as db:
        tenant = db.scalar(select(Tenant).where(Tenant.bot_id == "tenant_001"))
        result["identity_verified"] = bool(tenant and db.scalar(select(BaleBotIdentity).where(BaleBotIdentity.tenant_id == tenant.id)))
        result["users_existing"] = db.scalar(select(func.count()).select_from(BotUser).where(BotUser.bot_id == "tenant_001")) if tenant else 0
        result["events_existing"] = db.scalar(select(func.count()).select_from(Event).where(Event.bot_id == "tenant_001")) if tenant else 0
    result["users_importable"] = max(result["users_valid"] - result["users_existing"], 0)
    result["source"] = "copy of users.jsonl/messages.jsonl/leads.jsonl; original files untouched"
    return result


def apply_migration(base_dir: Path) -> dict:
    init_db()
    dimensions = normalize_tenant_dimensions()
    users = _rows(base_dir / "users.jsonl")
    messages = _rows(base_dir / "messages.jsonl")
    leads = _rows(base_dir / "leads.jsonl")
    inserted = {"users": 0, "events": 0, "leads": 0}
    skipped = {"users": 0, "events": 0, "leads": 0}
    with session_scope() as db:
        tenant = db.scalar(select(Tenant).where(Tenant.bot_id == "tenant_001"))
        if tenant is None:
            tenant = Tenant(bot_id="tenant_001", display_name="ملک تبریز", status="active")
            db.add(tenant)
            db.flush()
        if db.scalar(select(BaleBotIdentity).where(BaleBotIdentity.tenant_id == tenant.id)) is None:
            return {"tenant_id": "tenant_001", "blocked": "tenant identity is not verified; no import performed", "inserted": inserted, "skipped": skipped}
        seen_users: set[str] = set()
        for row in users:
            bale_user_id = str(row.get("user_id", "")).strip()
            if not bale_user_id:
                skipped["users"] += 1
                continue
            seen_users.add(bale_user_id)
            item = db.scalar(select(BotUser).where(BotUser.bot_id == tenant.bot_id, BotUser.bale_user_id == bale_user_id))
            if item:
                legacy_phone = str(row.get("phone", "") or "").strip()
                if legacy_phone and not item.phone:
                    item.phone = legacy_phone
                    item.phone_source = "legacy_user_import"
                skipped["users"] += 1
                continue
            now = _parse_dt(row.get("ts"))
            legacy_phone = str(row.get("phone", "") or "").strip() or None
            db.add(BotUser(bot_id=tenant.bot_id, bale_user_id=bale_user_id, chat_id=str(row.get("chat_id", "")), username=row.get("username", "") or "", first_name=row.get("first_name", "") or "", last_name=row.get("last_name", "") or "", phone=legacy_phone, phone_source="legacy_user_import" if legacy_phone else None, first_seen_at=now, last_seen_at=now))
            db.flush()  # Later snapshots of the same user may supply a phone.
            inserted["users"] += 1
        seen_events: set[str] = set()
        for row in messages:
            event_key = f"legacy-message:{_key(row)}"
            if event_key in seen_events or db.scalar(select(Event).where(Event.dedupe_key == event_key)):
                skipped["events"] += 1
                continue
            seen_events.add(event_key)
            db.add(Event(bot_id=tenant.bot_id, bale_user_id=str(row.get("chat_id", "")), event_type="message.received", dedupe_key=event_key, payload_json=json.dumps({"source": "messages.jsonl"}), occurred_at=_parse_dt(row.get("ts"))))
            inserted["events"] += 1
        seen_leads: set[str] = set()
        for row in leads:
            source_key = f"legacy-lead:{_key(row)}"
            if source_key in seen_leads or db.scalar(select(Lead).where(Lead.bot_id == tenant.bot_id, Lead.source_key == source_key)):
                skipped["leads"] += 1
                continue
            seen_leads.add(source_key)
            legacy_phone = str(row.get("phone", "") or "").strip()
            legacy_user_id = str(row.get("user_id", "") or "").strip()
            if legacy_phone and legacy_user_id:
                user_row = db.scalar(select(BotUser).where(BotUser.bot_id == tenant.bot_id, BotUser.bale_user_id == legacy_user_id))
                if user_row is not None and not user_row.phone:
                    user_row.phone = legacy_phone
                    user_row.phone_source = "legacy_lead_import"
            db.add(Lead(bot_id=tenant.bot_id, bale_user_id=str(row.get("user_id", "")) or None, lead_type=str(row.get("type", "lead")), source_key=source_key, payload_json=json.dumps(row, ensure_ascii=False)))
            inserted["leads"] += 1
        db.flush()
        from .user_directory import backfill_users
        backfill_users(db)
    return {"tenant_id": "tenant_001", "dimensions": dimensions, "inserted": inserted, "skipped": skipped}


def _parse_dt(value: str | None) -> datetime:
    if value:
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)
        except ValueError:
            pass
    return datetime.now(timezone.utc)

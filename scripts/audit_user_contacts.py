"""Read-only contact inventory. Never print identities, phones or credentials."""
from __future__ import annotations
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from sqlalchemy import inspect, select
from core.db import engine
from core.models import BotUser, CentralUser, Lead, Order, SalesConversation, Tenant


def inventory():
    out = {"database_driver": engine.url.drivername, "database_name": engine.url.database,
           "files": [], "tables": {}}
    tables = set(inspect(engine).get_table_names())
    with engine.connect() as connection:
        for model in (BotUser, CentralUser, Lead, Order, SalesConversation, Tenant):
            if model.__tablename__ not in tables:
                continue
            rows = connection.execute(select(model.__table__)).mappings().all()
            details = {"rows": len(rows)}
            if model in (BotUser, CentralUser):
                details["with_phone"] = sum(bool(str(r["phone"] or "").strip()) for r in rows)
                details["with_chat_id"] = sum(bool(r["chat_id"]) for r in rows)
            if model is Lead:
                details["with_bale_user_id"] = sum(bool(r["bale_user_id"]) for r in rows)
                parsed = []
                for r in rows:
                    try:
                        parsed.append(json.loads(r["payload_json"] or "{}"))
                    except (ValueError, TypeError):
                        pass
                details["with_phone"] = sum(bool(r.get("phone")) for r in parsed)
                details["with_phone_and_user_id"] = sum(bool(r.get("phone") and r.get("user_id")) for r in parsed)
            if model in (Order, SalesConversation):
                field = "snapshot_json" if model is Order else "data_json"
                values = []
                for row in rows:
                    try:
                        value = json.loads(row[field] or "{}")
                        if isinstance(value, dict): values.append(value)
                    except (ValueError, TypeError):
                        pass
                details["with_phone"] = sum(bool(v.get("phone") or v.get("mobile")) for v in values)
                if model is Order:
                    members = set(connection.execute(select(BotUser.bot_id, BotUser.bale_user_id)).all())
                    tenants = {r.bot_id: (r.bot_type, r.environment) for r in connection.execute(select(Tenant.bot_id, Tenant.bot_type, Tenant.environment))}
                    details["with_phone_and_bale_user_id"] = sum(bool(v.get("phone") and v.get("bale_user_id")) for v in values)
                    details["same_bot_member_matches"] = sum(bool(json.loads(row["snapshot_json"] or "{}").get("phone")) and
                        (row["bot_id"], str(json.loads(row["snapshot_json"] or "{}").get("bale_user_id") or "")) in members for row in rows)
                    details["without_chat_id"] = sum(not v.get("chat_id") for v in values)
                    details["source_environment_not_confirmed"] = sum(json.loads(row["snapshot_json"] or "{}").get("environment") != tenants.get(row["bot_id"], (None,None))[1] for row in rows)
            out["tables"][model.__tablename__] = details
    roots = [ROOT]
    runtime = ROOT / "runtime_data"
    if runtime.exists():
        roots.extend(path for path in runtime.iterdir() if path.is_dir())
    for base in roots:
        for name in ("users.jsonl", "leads.jsonl"):
            path = base / name
            if not path.exists():
                continue
            rows, invalid = [], 0
            for line in path.read_text(encoding="utf-8-sig").splitlines():
                if not line.strip():
                    continue
                try:
                    row = json.loads(line)
                    if isinstance(row, dict): rows.append(row)
                except ValueError:
                    invalid += 1
            out["files"].append({"path": str(path.relative_to(ROOT)), "rows": len(rows), "invalid": invalid,
                                 "fields": sorted({key for row in rows for key in row}),
                                 "with_phone": sum(bool(row.get("phone")) for row in rows),
                                 "with_phone_and_user_id": sum(bool(row.get("phone") and row.get("user_id")) for row in rows)})
    return out


if __name__ == "__main__":
    try:
        print(json.dumps(inventory(), ensure_ascii=True, indent=2))
    finally:
        engine.dispose()

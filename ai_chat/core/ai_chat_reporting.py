"""AI Chat outbox dispatcher. Never uses Bale CRM or a model-generated destination."""
import asyncio
import json
from pathlib import Path

from sqlalchemy import select

from ai_chat.core.ai_chat_crm import ChatCRM, CRMError
from ai_chat.core.ai_chat_integrations import dedicated_assistants, owns_service
from ai_chat.core.ai_chat_store import ChatStore
from core.db import session_scope
from core.models import Tenant
from core.reporter import deliver_report


def staging_reporter_enabled() -> bool:
    """Read the dedicated staging switch without exposing reporter credentials."""
    import os
    return os.getenv("ADVISOR24_AI_CHAT_REPORTER_ENABLED") == "1"


def staging_reporter_source_id() -> str:
    """Return only the configured non-secret source identity for staging."""
    import os
    return os.getenv("ADVISOR24_AI_CHAT_REPORTER_SOURCE_BOT_ID", "").strip()


def verified_owner(report, *, platform_session_scope=session_scope):
    """Resolve immutable service identity against the live assistant directory."""
    with platform_session_scope() as db:
        identity = db.execute(dedicated_assistants().where(Tenant.id == report["assistant_id"])).one_or_none()
        if not identity or not owns_service(*identity, report):
            return False
        assistant = identity[0]
        return assistant.status == "active"


def format_lead_report(payload):
    """Only IDs and validated requirement fields; never a transcript or phone number."""
    requirements = json.dumps(payload["requirements"], ensure_ascii=False, sort_keys=True)
    return ("سرنخ گفت‌وگوی هوشمند Advisor24\n"
            f"سرویس: {payload['service_id']}\n"
            f"مشاور: {payload['owner_advisor_id']}\n"
            f"دستیار: {payload['assistant_bot_id']} / {payload['bale_bot_id']}\n"
            f"مشتری: {payload['customer_id']}\n"
            f"گفت‌وگو: {payload['conversation_id']}\n"
            f"سرنخ: {payload['lead_id']}\n"
            f"نیازمندی‌ها: {requirements}\n"
            "اطلاعات تماس فقط در پنل مجاز و با رضایت فعال قابل مشاهده است.")


async def process_due_reports(crm, *, limit=10, platform_session_scope=session_scope,
                              delivery=deliver_report, central_crm=None, central_source_bot_id=None):
    """Dispatch due rows with Reporter idempotency. Failed rows back off; no real sends in tests."""
    completed = 0
    for _ in range(max(0, min(limit, 100))):
        report = crm.claim_report()
        if report is None:
            break
        sent, error = False, "reporter_unavailable"
        try:
            payload = crm.report_payload(report["workspace"], report["lead_id"])
            if (payload["customer_id"], payload["conversation_id"]) != (
                    report["customer_id"], report["conversation_id"]):
                error = "report_reference_changed"
            elif not verified_owner(payload, platform_session_scope=platform_session_scope):
                error = "ownership_changed"
            else:
                sent = await delivery(
                    tenant_id=payload["assistant_id"], event_type="ai_chat.lead",
                    text=format_lead_report(payload), idempotency_key="ai-chat-lead:" + report["id"],
                    expected_owner_id=payload["owner_advisor_id"],
                )
        except CRMError as exc:
            error = exc.detail["code"]
        except Exception as exc:
            error = "delivery_exception:" + exc.__class__.__name__
        crm.finish_report(report["id"], report["lease_id"], sent=sent, error=error)
        completed += 1
    if central_crm is not None and central_source_bot_id:
        from core.central_visit_worker import process_visits

        completed += await process_visits(central_crm, source_bot_id=central_source_bot_id,
                                          sessions=platform_session_scope, delivery=delivery, limit=limit)
    return completed


def main():
    import argparse
    import os
    from core.central_customer import CentralCRM
    parser = argparse.ArgumentParser(description="Run one bounded AI Chat Reporter outbox batch")
    parser.add_argument("database", type=Path, help="existing, migrated AI Chat SQLite database")
    parser.add_argument("--limit", type=int, default=10)
    args = parser.parse_args()
    if not args.database.is_file():
        parser.error("AI Chat database must already exist")
    crm = ChatCRM(ChatStore(args.database))
    source = os.getenv("ADVISOR24_CENTRAL_REPORTER_SOURCE_BOT_ID")
    enabled = os.getenv("ADVISOR24_CENTRAL_REPORTER_ENABLED") == "1"
    print(asyncio.run(process_due_reports(crm, limit=args.limit,
                                         central_crm=CentralCRM(crm.store) if enabled else None,
                                         central_source_bot_id=source)))


if __name__ == "__main__":
    main()

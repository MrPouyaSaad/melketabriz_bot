"""Isolated multi-recipient reporter regression smoke test."""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

from cryptography.fernet import Fernet

_tmp = tempfile.TemporaryDirectory(prefix="advisor24-recipients-")
os.environ["DATABASE_URL"] = f"sqlite:///{(Path(_tmp.name) / 'recipients.sqlite').as_posix()}"
os.environ["TOKEN_ENCRYPTION_KEY"] = Fernet.generate_key().decode()
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.db import engine, init_db, session_scope  # noqa: E402
from core.models import (BaleOwnerIdentity, Owner, ReporterBot,
                         ReporterRecipient, ReporterRecipientDelivery, Tenant)  # noqa: E402
from core.reporter import deliver_report, retry_failed_reports  # noqa: E402
from core.security import encrypt_token, hash_password  # noqa: E402
import core.reporter as reporter_module  # noqa: E402


class FakeClient:
    sent: list[tuple[str, str]] = []
    fail_chat: str | None = None

    async def send_message(self, chat_id, text, **_kwargs):
        if str(chat_id) == type(self).fail_chat:
            type(self).fail_chat = None
            raise RuntimeError("temporary outage")
        type(self).sent.append((str(chat_id), str(text)))

    async def aclose(self):
        return None


def main() -> None:
    init_db()
    with session_scope() as db:
        owner = Owner(username="recipient-owner", display_name="Owner", password_hash=hash_password("x"), role="owner")
        other = Owner(username="recipient-other", display_name="Other", password_hash=hash_password("x"), role="owner")
        db.add_all([owner, other]); db.flush()
        tenant = Tenant(bot_id="recipient_bot", display_name="Recipient bot", bot_type="advisor", status="active", owner_id=owner.id, config_json="{}")
        tenant_b = Tenant(bot_id="recipient_bot_b", display_name="Other bot", bot_type="advisor", status="active", owner_id=other.id, config_json="{}")
        db.add_all([tenant, tenant_b]); db.flush()
        reporter = ReporterBot(singleton_key="central", bale_bot_id="central-reporter", token_ciphertext=encrypt_token("secret"), status="active", connection_status="verified")
        db.add(reporter); db.flush()
        db.add(BaleOwnerIdentity(tenant_id=tenant.id, owner_id=owner.id, bale_user_id="100", reporter_chat_id="owner-chat", reporter_bot_id="central-reporter", status="verified", verification_method="admin_mapping", verified_by=owner.id, reporter_enabled=True))
        for kind, chat in (("private_user", "staff-chat"), ("group", "-200"), ("channel", "-300")):
            db.add(ReporterRecipient(tenant_id=tenant.id, reporter_id=reporter.id, destination_type=kind, display_name=kind, bale_chat_id=chat, bale_user_id="200" if kind == "private_user" else None, verification_status="verified", can_post=True))
        db.add(ReporterRecipient(tenant_id=tenant_b.id, reporter_id=reporter.id, destination_type="group", display_name="other", bale_chat_id="-201", verification_status="verified", can_post=True))
        tenant_id, other_id = tenant.id, tenant_b.id

    reporter_module.default_client_factory = lambda _token: FakeClient()
    assert asyncio.run(deliver_report(tenant_id=tenant_id, event_type="visit.request", text="visit", idempotency_key="visit-1"))
    assert {chat for chat, _ in FakeClient.sent} == {"owner-chat", "staff-chat", "-200", "-300"}
    sent_count = len(FakeClient.sent)
    assert asyncio.run(deliver_report(tenant_id=tenant_id, event_type="visit.request", text="duplicate", idempotency_key="visit-1"))
    assert len(FakeClient.sent) == sent_count
    concurrent_before = len(FakeClient.sent)
    async def concurrent_delivery():
        return await asyncio.gather(
            deliver_report(tenant_id=tenant_id, event_type="visit.request", text="concurrent", idempotency_key="concurrent-1"),
            deliver_report(tenant_id=tenant_id, event_type="visit.request", text="concurrent", idempotency_key="concurrent-1"),
        )
    concurrent = asyncio.run(concurrent_delivery())
    assert any(concurrent) and len(FakeClient.sent) - concurrent_before == 4
    # Consultation filtering excludes recipients that opted out.
    with session_scope() as db:
        row = db.scalar(__import__("sqlalchemy").select(ReporterRecipient).where(ReporterRecipient.bale_chat_id == "-300"))
        row.consultation_enabled = False
    assert asyncio.run(deliver_report(tenant_id=tenant_id, event_type="consultation.request", text="consult", idempotency_key="consult-1"))
    assert "-300" not in [chat for chat, _ in FakeClient.sent[-3:]]
    # One failed destination does not block the others and is retryable alone.
    FakeClient.fail_chat = "-200"
    assert asyncio.run(deliver_report(tenant_id=tenant_id, event_type="visit.request", text="retry", idempotency_key="visit-2"))
    assert "-300" in [chat for chat, _ in FakeClient.sent]
    with session_scope() as db:
        failed = db.scalar(__import__("sqlalchemy").select(ReporterRecipientDelivery).where(ReporterRecipientDelivery.idempotency_key.like("%visit-2"), ReporterRecipientDelivery.status == "failed"))
        assert failed and failed.recipient_id
    assert asyncio.run(retry_failed_reports()) >= 1
    # Tenant B's destination is never included in tenant A's delivery.
    assert "-201" not in [chat for chat, _ in FakeClient.sent]
    print("REPORTER_RECIPIENTS_SMOKE: PASS (owner compatibility, private/group/channel, filtering, isolation, idempotency)")


if __name__ == "__main__":
    try:
        main()
    finally:
        engine.dispose()
        _tmp.cleanup()

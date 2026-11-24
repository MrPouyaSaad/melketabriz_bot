"""Isolated Phase 5 tests; no live Bale calls, workers or production data."""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from cryptography.fernet import Fernet

TEMP = tempfile.TemporaryDirectory(prefix="advisor24-publishing-")
ROOT = Path(__file__).resolve().parents[1]
os.environ.update(
    DATABASE_URL=f"sqlite:///{(Path(TEMP.name) / 'publishing.sqlite').as_posix()}",
    TOKEN_ENCRYPTION_KEY=Fernet.generate_key().decode(),
    APP_SECRET_KEY="publishing-test-only",
)
sys.path.insert(0, str(ROOT))

from core.db import engine, init_db, session_scope  # noqa: E402
from core.feature_flags import set_feature  # noqa: E402
from core.models import (Owner, BaleBotIdentity, PublishingDestinationProof, PublishingDestination, PublishingDelivery,
                         PublishingJob, Subscription, Tenant, TenantFeature,
                         utcnow)  # noqa: E402
from core.property_selection import SelectedProperty, SelectionIssue, SelectionResult  # noqa: E402
from core.publishing import (TIMEZONE, access_reason, calculate_next_run,
                             create_job, process_due_jobs, recover_stale_claims,
                             select_for_publishing, verify_destination)  # noqa: E402
from core.security import encrypt_token, hash_password  # noqa: E402
import core.publishing as publishing  # noqa: E402


class FakeClient:
    sent: list[tuple[str, str]] = []

    def __init__(self, _token):
        pass

    async def get_me(self):
        return SimpleNamespace(id=42, is_bot=True)

    async def get_chat(self, _chat_id):
        return SimpleNamespace(id=-100, type="channel", title="کانال تست", username="verified_channel")

    async def get_chat_member(self, _chat_id, user_id):
        return SimpleNamespace(user=SimpleNamespace(id=user_id,is_bot=user_id==42), status="creator", can_post_messages=True)

    async def send_message(self, chat_id, text, **_kwargs):
        type(self).sent.append((str(chat_id), str(text)))
        return SimpleNamespace(message_id=len(type(self).sent))

    async def aclose(self):
        return None


class FailingClient(FakeClient):
    async def send_message(self, _chat_id, _text, **_kwargs):
        raise RuntimeError("temporary test outage")


class VerifyClient:
    def __init__(self, _token):
        pass

    async def get_me(self):
        return SimpleNamespace(id=42)

    async def get_chat(self, _chat_id):
        return SimpleNamespace(type="channel", title="کانال تأیید", username="verified_channel")

    async def get_chat_member(self, _chat_id, _user_id):
        return SimpleNamespace(status="administrator", can_post_messages=True)

    async def aclose(self):
        return None


def selected(code: str) -> SelectedProperty:
    return SelectedProperty(code=code, title=f"ملک {code}", city="تبریز", area_name="ولیعصر",
        price=1000000, price_per_square_meter=10000, area=100, rooms=2,
        building_age=None, construction_year=1400, floor=2, amenities="پارکینگ",
        description="توضیح", primary_image=None, advertisement_url=f"https://example.invalid/p/{code}")


def fake_selection(_bot_id, _payload, **_kwargs):
    return SelectionResult("publish_bot", "codes", 1, 100, ("3", "missing", "1"),
        (selected("3"), selected("1")), ("missing",), (), (), False, True,
        "adapter_cache_or_source", {"source_id": "fixture"})


async def fake_album_send(client, _bot_id, code, _chat_id):
    CAMPAIGN_CODES.append(str(code))
    if isinstance(client, FailingClient):
        return SimpleNamespace(status="rejected", message_ids=(), media_message_ids=(),
                               text_message_ids=(), photo_count=0, text_complete=False,
                               error="mock definite rejection", content_text=f"property {code}")
    index = len(FakeClient.sent) + int(code)
    ids = tuple(f"album-{code}-{i}" for i in range(1, 3))
    return SimpleNamespace(status="sent", message_ids=ids, media_message_ids=ids,
                           text_message_ids=(), photo_count=2, text_complete=True,
                           error=None, content_text=f"property {code}")


CAMPAIGN_CODES: list[str] = []


def main() -> None:
    init_db()
    now = utcnow()
    with session_scope() as db:
        owner = Owner(username="publish-owner", display_name="مالک", password_hash=hash_password("x"), role="owner")
        other = Owner(username="publish-other", display_name="دیگری", password_hash=hash_password("x"), role="owner")
        db.add_all([owner, other]); db.flush()
        tenant = Tenant(bot_id="publish_bot", display_name="بات انتشار", bot_type="advisor", owner_id=owner.id,
                        status="active", token_ciphertext=encrypt_token("token"), config_json="{}")
        db.add(tenant); db.flush()
        set_feature(db, tenant, "scheduled_channel_publishing", True, owner.id)
        db.add(Subscription(bot_id=tenant.bot_id, status="active", starts_at=now - timedelta(days=1), ends_at=now + timedelta(days=1)))
        destination = PublishingDestination(tenant_id=tenant.id, destination_type="channel", bale_chat_id="-100", display_name="کانال تست", verification_status="verified", can_post=True, verified_by=owner.id)
        db.add(destination); db.flush()
        # New security boundary: migrated destinations need actual control proof.
        db.add(BaleBotIdentity(tenant_id=tenant.id,bale_bot_id="42",username="publish_bot"))
        db.add(PublishingDestinationProof(destination_id=destination.id,chat_key="-100",manager_bale_id="101",method="test_api_control",connected_by="test-owner",tenant_owner_id=owner.id))
        tenant_id, owner_id, destination_id = tenant.id, owner.id, destination.id

    with session_scope() as db:
        tenant = db.get(Tenant, tenant_id)
        assert access_reason(db, tenant, owner_id=owner_id) is None
        assert access_reason(db, tenant, owner_id=999) == "مالکیت بات تغییر کرده است"
        tenant_feature = db.scalar(__import__("sqlalchemy").select(TenantFeature).where(TenantFeature.tenant_id == tenant_id))
        tenant_feature.enabled = False
        assert "فعال نیست" in (access_reason(db, tenant) or "")
        tenant_feature.enabled = True

    with patch.object(publishing.property_selection, "select_codes", side_effect=fake_selection):
        selection = select_for_publishing("publish_bot", {"mode": "codes", "codes": "3, missing, 1"})
    assert [item["code"] for item in selection["properties"]] == ["3", "1"]
    assert selection["missing_codes"] == ["missing"]
    verified = asyncio.run(verify_destination("token", "-100", "channel", VerifyClient))
    assert verified["verification_method"].endswith("post_permission")

    with session_scope() as db:
        draft = create_job(db, db.get(Tenant, tenant_id), owner_id, {
            "status": "draft", "destination_ids": [destination_id], "intro_text": "draft",
        }, selection)
        assert draft.status == "draft" and draft.next_run_at is None

    local = (now + timedelta(hours=2)).astimezone(TIMEZONE).replace(tzinfo=None).isoformat(timespec="minutes")
    with session_scope() as db:
        tenant = db.get(Tenant, tenant_id)
        job = create_job(db, tenant, owner_id, {
            "selection": selection, "destination_ids": [destination_id], "intro_text": "شروع",
            "conclusion_text": "پایان", "schedule_type": "one_time", "scheduled_at": local,
        }, selection)
        job.next_run_at = now - timedelta(seconds=1)
        for delivery in db.query(PublishingDelivery).filter(PublishingDelivery.job_id == job.id).all():
            delivery.next_attempt_at = now - timedelta(seconds=1)
        job_id = job.id

    async def run_concurrently():
        return await asyncio.gather(
            process_due_jobs(now=now, client_factory=FakeClient),
            process_due_jobs(now=now, client_factory=FakeClient),
        )
    with patch.object(publishing, "_send_fresh_property", new=fake_album_send):
        asyncio.run(run_concurrently())
        asyncio.run(process_due_jobs(now=now + timedelta(seconds=3), client_factory=FakeClient))
        asyncio.run(process_due_jobs(now=now + timedelta(seconds=6), client_factory=FakeClient))
    with session_scope() as db:
        job = db.get(PublishingJob, job_id)
        rows = db.query(PublishingDelivery).filter(PublishingDelivery.job_id == job_id).all()
        assert job.status == "completed", (job.status,job.last_error,[(r.status,r.error) for r in rows])
        assert job.delivery_format == 2
        assert len(rows) == 4  # intro + two logical property publications + conclusion
        properties = [row for row in rows if row.message_kind == "property"]
        assert len(properties) == 2 and all(len(__import__("json").loads(row.media_message_ids_json)) == 2 for row in properties)
        assert all(row.publication_id and row.attempt_id and __import__("json").loads(row.attempt_history_json)[-1]["status"] == "sent" for row in properties)
        assert {row.status for row in rows} == {"sent"}

    # Multi-property campaign offsets remain spaced and ordered by the durable ledger.
    with session_scope() as db:
        tenant = db.get(Tenant, tenant_id)
        campaign = create_job(db, tenant, owner_id, {
            "destination_ids": [destination_id], "schedule_type": "one_time",
            "scheduled_at": local, "interval_seconds": 120,
        }, selection)
        campaign_id = campaign.id
        campaign_base = now + timedelta(seconds=5)
        campaign.next_run_at = campaign_base
        campaign_rows = db.query(PublishingDelivery).filter(PublishingDelivery.job_id == campaign_id).all()
        for item in campaign_rows:
            item.next_attempt_at = campaign_base + timedelta(seconds=(item.sequence - 1) * 120)
    CAMPAIGN_CODES.clear()
    with patch.object(publishing, "_send_fresh_property", new=fake_album_send):
        asyncio.run(process_due_jobs(now=campaign_base + timedelta(seconds=1), client_factory=FakeClient))
        assert CAMPAIGN_CODES == ["3"], CAMPAIGN_CODES
        asyncio.run(process_due_jobs(now=campaign_base + timedelta(seconds=121), client_factory=FakeClient))
    with session_scope() as db:
        campaign = db.get(PublishingJob, campaign_id)
        assert campaign.status == "completed"
        assert CAMPAIGN_CODES == ["3", "1"]

    # The scheduler delegates current properties to the ordinary sender and refreshes the gallery.
    from core.property_selection import SelectionResult
    selected_now = SelectionResult("publish_bot", "codes", 1, 1, ("3",), (selected("3"),), (), (), (), False,
                                   True, "fresh", {"source_id": "fixture"})
    mock_sender = AsyncMock(return_value=SimpleNamespace(status="sent"))
    with patch.object(publishing.property_selection, "select_codes", return_value=selected_now) as source_select, \
         patch.object(publishing.property_selection, "delivery_source", return_value={"source_id":"fixture"}), \
         patch("bot.send.send_property", new=mock_sender):
        asyncio.run(publishing._send_fresh_property(FakeClient("token"), "publish_bot", "3", "-100"))
    source_select.assert_called_once()
    assert source_select.call_args.kwargs["force_refresh"] is True
    assert mock_sender.call_args.kwargs["refresh_gallery"] is True
    assert mock_sender.call_args.kwargs["client"] is not None

    # Failures are retried at bounded backoff and then become partial_failure.
    with session_scope() as db:
        tenant = db.get(Tenant, tenant_id)
        failing = create_job(db, tenant, owner_id, {
            "destination_ids": [destination_id], "schedule_type": "one_time",
            "scheduled_at": local,
        }, selection)
        failing.next_run_at = now - timedelta(seconds=1)
        for delivery in db.query(PublishingDelivery).filter(PublishingDelivery.job_id == failing.id).all():
            delivery.next_attempt_at = now - timedelta(seconds=1)
        failing_id = failing.id
    with patch.object(publishing, "_send_fresh_property", new=fake_album_send):
        asyncio.run(process_due_jobs(now=now, client_factory=FailingClient))
        asyncio.run(process_due_jobs(now=now + timedelta(seconds=31), client_factory=FailingClient))
        asyncio.run(process_due_jobs(now=now + timedelta(seconds=152), client_factory=FailingClient))
    with session_scope() as db:
        assert db.get(PublishingJob, failing_id).status == "partial_failure"

    # A recurring run creates its next durable run in Tehran and remains scheduled.
    with session_scope() as db:
        tenant = db.get(Tenant, tenant_id)
        recurring = create_job(db, tenant, owner_id, {
            "destination_ids": [destination_id], "intro_text": "روزانه", "schedule_type": "daily",
            "local_time": "09:00", "weekdays": [],
        }, selection)
        recurring.next_run_at = now - timedelta(seconds=1)
        for delivery in db.query(PublishingDelivery).filter(PublishingDelivery.job_id == recurring.id).all():
            delivery.next_attempt_at = now - timedelta(seconds=1)
        recurring_id = recurring.id
    with patch.object(publishing, "_send_fresh_property", new=fake_album_send):
        asyncio.run(process_due_jobs(now=now, client_factory=FakeClient))
        asyncio.run(process_due_jobs(now=now + timedelta(seconds=3), client_factory=FakeClient))
        asyncio.run(process_due_jobs(now=now + timedelta(seconds=6), client_factory=FakeClient))
    with session_scope() as db:
        recurring = db.get(PublishingJob, recurring_id)
        assert recurring.status == "scheduled"
        assert recurring.run_count == 1
        next_run = recurring.next_run_at.replace(tzinfo=timezone.utc) if recurring.next_run_at and recurring.next_run_at.tzinfo is None else recurring.next_run_at
        assert next_run and next_run > now

    # Restart recovery never replays a message whose remote outcome is unknown.
    with session_scope() as db:
        job = db.get(PublishingJob, job_id)
        job.status, job.lease_token, job.lease_expires_at = "running", "stale", now - timedelta(seconds=1)
        row = db.query(PublishingDelivery).filter(PublishingDelivery.job_id == job_id).first()
        row.status, row.lease_token, row.lease_expires_at = "sending", "stale-delivery", now - timedelta(seconds=1)
    assert recover_stale_claims(now) == 1
    with session_scope() as db:
        row = db.query(PublishingDelivery).filter(PublishingDelivery.job_id == job_id).first()
        assert row.status == "uncertain"
        assert db.get(PublishingJob, job_id).status == "paused"

    # A structured album timeout pauses the whole campaign before any later
    # advertisement is sent, and an additional worker tick cannot replay it.
    with session_scope() as db:
        tenant = db.get(Tenant, tenant_id)
        uncertain_campaign = create_job(db, tenant, owner_id, {
            "destination_ids": [destination_id], "schedule_type": "one_time", "scheduled_at": local,
        }, selection)
        uncertain_campaign.next_run_at = now - timedelta(seconds=1)
        uncertain_id = uncertain_campaign.id
        for item in db.query(PublishingDelivery).filter(PublishingDelivery.job_id == uncertain_id).all():
            item.next_attempt_at = now - timedelta(seconds=1)
    CAMPAIGN_CODES.clear()
    async def uncertain_album_send(_client, _bot_id, code, _chat_id):
        CAMPAIGN_CODES.append(str(code))
        return SimpleNamespace(status="uncertain", message_ids=(f"maybe-{code}",),
            media_message_ids=(f"maybe-{code}",), text_message_ids=(), photo_count=2,
            text_complete=False, error="mock upload timeout", content_text=f"property {code}")
    with patch.object(publishing, "_send_fresh_property", new=uncertain_album_send):
        asyncio.run(process_due_jobs(now=now, client_factory=FakeClient))
        asyncio.run(process_due_jobs(now=now + timedelta(seconds=10), client_factory=FakeClient))
    with session_scope() as db:
        current = db.get(PublishingJob, uncertain_id)
        rows = db.query(PublishingDelivery).filter(PublishingDelivery.job_id == uncertain_id).all()
        assert current.status == "paused"
        assert CAMPAIGN_CODES == ["3"]
        assert any(item.status == "uncertain" and item.media_delivery_status == "sent" for item in rows)

    # Timezone boundary and weekly validation are deterministic and local-only.
    daily = calculate_next_run({"schedule_type": "daily", "local_time": "00:05", "weekdays": []}, now=now)
    assert daily.tzinfo == timezone.utc
    try:
        calculate_next_run({"schedule_type": "weekly", "local_time": "09:00", "weekdays": []}, now=now)
    except ValueError:
        pass
    else:
        raise AssertionError("empty weekly schedule accepted")
    print("PUBLISHING_SMOKE: PASS (selection order/missing, timezone, recurring, claim idempotency, restart recovery, ownership/flag gates)")


if __name__ == "__main__":
    try:
        main()
    finally:
        engine.dispose()
        TEMP.cleanup()

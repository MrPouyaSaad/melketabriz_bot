"""One-use AI Chat advisor invite acceptance and decline lifecycle tests."""
import unittest
from datetime import datetime, timedelta, timezone

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from ai_chat.core.ai_chat_advisors import (advisor_invite_preview, create_advisor_invite,
                                   decline_advisor_invite, redeem_advisor_invite)
from core.models import AIChatAdvisor, AIChatAdvisorInvite, Owner, Tenant


class AdvisorInviteTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite:///:memory:")
        for model in (Owner, Tenant, AIChatAdvisor, AIChatAdvisorInvite):
            model.__table__.create(self.engine, checkfirst=True)
        self.session = Session(self.engine)
        self.owner = Owner(username="invite-owner", password_hash="fixture", role="owner", is_active=True)
        self.session.add(self.owner); self.session.flush()

    def tearDown(self):
        self.session.close(); self.engine.dispose()

    def test_accept_is_one_use_and_waits_for_owner_approval(self):
        advisor, token = create_advisor_invite(self.session, owner_id=self.owner.id, display_name="Synthetic Advisor")
        self.assertEqual(advisor_invite_preview(self.session, raw_token=token).id, advisor.id)
        accepted = redeem_advisor_invite(self.session, raw_token=token, bale_user_id="user-1", bale_chat_id="chat-1")
        self.assertEqual(accepted.status, "pending_connection")
        self.assertEqual(accepted.bale_user_id, "user-1")
        with self.assertRaises(ValueError):
            redeem_advisor_invite(self.session, raw_token=token, bale_user_id="user-1", bale_chat_id="chat-1")

    def test_decline_consumes_invite_without_activation(self):
        advisor, token = create_advisor_invite(self.session, owner_id=self.owner.id, display_name="Declined Advisor")
        declined = decline_advisor_invite(self.session, raw_token=token)
        self.assertEqual(declined.status, "declined")
        self.assertIsNone(declined.bale_user_id)
        with self.assertRaises(ValueError):
            advisor_invite_preview(self.session, raw_token=token)

    def test_expired_invite_is_rejected(self):
        advisor, token = create_advisor_invite(self.session, owner_id=self.owner.id, display_name="Expired Advisor")
        invite = self.session.query(AIChatAdvisorInvite).filter_by(advisor_id=advisor.id).one()
        invite.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        with self.assertRaises(ValueError):
            advisor_invite_preview(self.session, raw_token=token)

    def test_manager_binds_active_owned_tenant_before_acceptance(self):
        tenant = Tenant(bot_id="invite-advisor", display_name="Invite Advisor", bot_type="advisor",
                        status="active", owner_id=self.owner.id)
        self.session.add(tenant); self.session.flush()
        advisor, token = create_advisor_invite(self.session, owner_id=self.owner.id,
                                               display_name="Bound Advisor", tenant_id=tenant.id)
        accepted = redeem_advisor_invite(self.session, raw_token=token, bale_user_id="advisor-user", bale_chat_id="advisor-chat")
        self.assertEqual(accepted.status, "verified")
        self.assertEqual(accepted.tenant_id, tenant.id)


if __name__ == "__main__":
    unittest.main()

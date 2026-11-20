"""Isolated visit-flow routing and reporter delivery regressions."""
from __future__ import annotations

import asyncio
import os
from pathlib import Path
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from cryptography.fernet import Fernet

ROOT = Path(__file__).resolve().parents[1]
TEMP = tempfile.TemporaryDirectory(prefix="advisor24-visit-workflows-")
DATA = Path(TEMP.name)
os.environ.update(
    DATABASE_URL=f"sqlite:///{(DATA / 'visit.sqlite').as_posix()}",
    BOT_RUNTIME_ID="visit-advisor",
    BOT_DATA_DIR=str(DATA),
    REPORTER_BACKUP_DIR=str(DATA / "backups"),
)
os.environ["TOKEN_ENCRYPTION_KEY"] = Fernet.generate_key().decode()
sys.path.insert(0, str(ROOT))

from sqlalchemy import delete, select

from bot import callbacks
from bot.flows import visit
from bot.state import UserState, user_state
from core.db import engine, init_db, session_scope
from core.models import (
    AdminAudit,
    BaleOwnerIdentity,
    BotUser,
    Event,
    Owner,
    ReporterBot,
    ReporterDeliveryLog,
    Tenant,
)
from core.security import encrypt_token
import core.reporter as reporter


PROPERTY = {
    "code": "58629",
    "title": "آپارتمان نزدیک پارک",
    "area": "ولیعصر",
    "space": 110,
    "price": 7_000_000_000,
    "full_link": "https://example.test/property/58629",
    "is_rental": False,
}


class MockReporter:
    sent: list[tuple[str, str]] = []

    async def send_message(self, chat_id, text, **_kwargs):
        type(self).sent.append((str(chat_id), str(text)))

    async def aclose(self):
        return None


class VisitWorkflows(unittest.TestCase):
    def setUp(self):
        self.assertEqual(engine.dialect.name, "sqlite")
        self.assertEqual(Path(engine.url.database).resolve(), (DATA / "visit.sqlite").resolve())
        init_db()
        with session_scope() as db:
            for model in (
                ReporterDeliveryLog, AdminAudit, BaleOwnerIdentity,
                Event, BotUser, Tenant, ReporterBot, Owner,
            ):
                db.execute(delete(model))
            admin = Owner(username="visit-admin", password_hash="unused", role="superadmin")
            owner = Owner(username="visit-owner", password_hash="unused", role="owner")
            db.add_all((admin, owner))
            db.flush()
            tenant = Tenant(
                bot_id="visit-advisor", display_name="مشاور آزمایشی",
                bot_type="advisor", status="active", owner_id=owner.id,
                config_json='{"bale_owner_id":"verified-manager"}',
            )
            db.add(tenant)
            db.flush()
            db.add(BaleOwnerIdentity(
                tenant_id=tenant.id,
                owner_id=owner.id,
                bale_user_id="verified-manager",
                status="verified",
                verification_method="superadmin_mapping",
                verified_by=admin.id,
                reporter_chat_id="manager-private-chat",
                reporter_bot_id="visit-reporter",
                reporter_enabled=True,
            ))
            db.add(BotUser(bot_id="visit-advisor", bale_user_id="verified-manager"))
            db.add(ReporterBot(
                singleton_key="central",
                bale_bot_id="visit-reporter",
                token_ciphertext=encrypt_token("isolated-visit-token"),
                connection_status="verified",
                status="active",
            ))
        MockReporter.sent.clear()
        reporter.default_client_factory = lambda _token: MockReporter()
        user_state.clear()
        self.saved_leads = []
        self.sent_user_messages = []

    async def _send_text(self, chat_id, text, **_kwargs):
        self.sent_user_messages.append((str(chat_id), str(text)))
        return None

    async def _typing(self, *_args, **_kwargs):
        return None

    def _save_lead(self, lead):
        self.saved_leads.append(dict(lead))
        return True

    def _patch_visit_io(self):
        return (
            patch.object(visit, "send_text", self._send_text),
            patch.object(visit, "typing", self._typing),
            patch.object(visit, "save_lead", self._save_lead),
            patch.object(visit, "record_log", lambda **_kwargs: None),
        )

    def test_direct_menu_requests_codes_and_keeps_original_report_contract(self):
        from bot import handler
        from bot.texts import TEXTS

        user_id = "visitor-direct"
        state = user_state.setdefault(user_id, UserState())
        state.shown[PROPERTY["code"]] = dict(PROPERTY)
        message = SimpleNamespace(
            text=TEXTS["menu_visit"], chat_id=500, message_id=101,
            from_user=SimpleNamespace(
                id=user_id, first_name="مشتری", last_name="", username="",
            ),
        )
        send_patch, typing_patch, lead_patch, log_patch = self._patch_visit_io()

        async def noop(*_args, **_kwargs):
            return None

        with patch.object(handler, "send_text", self._send_text), \
                patch.object(handler, "_save_user", lambda **_kwargs: None), \
                patch.object(handler, "_save_message", lambda *_args, **_kwargs: None), \
                patch.object(handler, "_log", lambda *_args, **_kwargs: None), \
                patch.object(handler, "record_interaction", lambda **_kwargs: None), \
                patch.object(handler, "notify_admins", self._typing), \
                send_patch, typing_patch, lead_patch, log_patch:
            asyncio.run(handler.handle_message(message, update_key=101))
            self.assertEqual(state.visit_step, "ask_codes")
            asyncio.run(visit.handle(500, state, PROPERTY["code"]))
            self.assertEqual(state.visit_step, "direct_confirm")
            self.assertEqual(state.visit_selected_codes, [PROPERTY["code"]])
            direct_confirm = SimpleNamespace(
                id="direct-confirm", data="v_direct_ok",
                from_user=SimpleNamespace(
                    id=user_id, first_name="مشتری", last_name="", username="",
                ),
                message=SimpleNamespace(
                    chat=SimpleNamespace(id=500), chat_id=500, message_id=102,
                ),
            )
            with patch.object(callbacks, "answer", noop), \
                    patch.object(callbacks, "set_markup", noop):
                asyncio.run(callbacks.handle_callback(direct_confirm))
            self.assertEqual(state.visit_step, "name_input")
            asyncio.run(visit.handle(500, state, "مشتری مستقیم"))
            self.assertEqual(state.visit_step, "phone_input")
            asyncio.run(visit.handle(500, state, "09140000000"))
            self.assertEqual(state.visit_step, "note")
            asyncio.run(visit.handle(500, state, "بعدازظهر"))
            self.assertEqual(state.visit_step, "confirm")
            asyncio.run(visit.handle(500, state, TEXTS["visit_confirm_yes"]))

        lead = self.saved_leads[-1]
        self.assertEqual(lead["type"], "visit_multi")
        self.assertNotIn("source", lead)
        self.assertEqual(lead["user_id"], user_id)
        self.assertEqual(lead["files"][0]["code"], PROPERTY["code"])
        self.assertEqual(lead["files"][0]["link"], PROPERTY["full_link"])
        self.assertEqual(MockReporter.sent[-1][0], "manager-private-chat")
        for expected in ("مشتری مستقیم", "۰۹۱۴۰۰۰۰۰۰۰", "بعدازظهر", PROPERTY["code"], PROPERTY["full_link"]):
            self.assertIn(expected, MockReporter.sent[-1][1])
        with session_scope() as db:
            delivery = db.scalar(select(ReporterDeliveryLog).where(
                ReporterDeliveryLog.event_type == "visit.request",
            ))
            self.assertIsNotNone(delivery)
            self.assertEqual(delivery.status, "delivered")

    def test_post_search_restores_multi_select_and_reports_all_properties(self):
        from bot import handler
        from bot.texts import TEXTS

        second_property = {
            **PROPERTY,
            "code": "58630",
            "title": "خانه نزدیک بازار",
            "full_link": "https://example.test/property/58630",
        }
        user_id = "visitor-search"
        state = user_state.setdefault(user_id, UserState())
        state.shown.update({
            PROPERTY["code"]: dict(PROPERTY),
            second_property["code"]: dict(second_property),
        })
        state.visit_session_props = [dict(PROPERTY), dict(second_property)]
        message = SimpleNamespace(
            text=TEXTS["btn_visit_start"], chat_id="visitor-private-chat",
            message_id=201,
            from_user=SimpleNamespace(
                id=user_id, first_name="مشتری", last_name="", username="",
            ),
        )
        send_patch, typing_patch, lead_patch, log_patch = self._patch_visit_io()

        async def noop(*_args, **_kwargs):
            return None

        with patch.object(handler, "send_text", self._send_text), \
                patch.object(handler, "_save_user", lambda **_kwargs: None), \
                patch.object(handler, "_save_message", lambda *_args, **_kwargs: None), \
                patch.object(handler, "_log", lambda *_args, **_kwargs: None), \
                patch.object(handler, "record_interaction", lambda **_kwargs: None), \
                patch.object(handler, "notify_admins", self._typing), \
                patch.object(callbacks, "answer", noop), \
                patch.object(callbacks, "edit_message", noop), \
                patch.object(callbacks, "set_markup", noop), \
                send_patch, typing_patch, lead_patch, log_patch:
            asyncio.run(handler.handle_message(message, update_key=201))
            self.assertEqual(state.visit_step, "choose_from_session")
            self.assertEqual(
                [prop["code"] for prop in state.visit_candidates],
                [PROPERTY["code"], second_property["code"]],
            )
            for index, code in enumerate((PROPERTY["code"], second_property["code"]), start=1):
                call = SimpleNamespace(
                    id=f"select-{index}", data=f"vm_{code}",
                    from_user=SimpleNamespace(id=user_id),
                    message=SimpleNamespace(
                        chat=SimpleNamespace(id="visitor-private-chat"),
                        chat_id="visitor-private-chat",
                        message_id=202,
                    ),
                )
                asyncio.run(callbacks.handle_callback(call))
            self.assertEqual(
                state.visit_selected_codes,
                [PROPERTY["code"], second_property["code"]],
            )
            done_call = SimpleNamespace(
                id="select-done", data="vm_done",
                from_user=SimpleNamespace(id=user_id),
                message=SimpleNamespace(
                    chat=SimpleNamespace(id="visitor-private-chat"),
                    chat_id="visitor-private-chat",
                    message_id=202,
                ),
            )
            asyncio.run(callbacks.handle_callback(done_call))
            self.assertEqual(state.visit_step, "name_input")
            asyncio.run(visit.handle("visitor-private-chat", state, "مشتری جستجو"))
            asyncio.run(visit.handle("visitor-private-chat", state, "09141112233"))
            asyncio.run(visit.handle("visitor-private-chat", state, "فایل‌ها را عصر ببینم"))
            self.assertEqual(state.visit_step, "confirm")
            asyncio.run(visit.handle(
                "visitor-private-chat", state, TEXTS["visit_confirm_yes"],
            ))

        lead = self.saved_leads[-1]
        self.assertEqual(lead["type"], "visit_multi")
        self.assertNotIn("source", lead)
        self.assertEqual(lead["user_id"], user_id)
        self.assertEqual(
            [prop["code"] for prop in lead["files"]],
            [PROPERTY["code"], second_property["code"]],
        )
        self.assertEqual(
            [prop["link"] for prop in lead["files"]],
            [PROPERTY["full_link"], second_property["full_link"]],
        )
        destination, report = MockReporter.sent[-1]
        self.assertEqual(destination, "manager-private-chat")
        for expected in (
            "مشتری جستجو", "۰۹۱۴۱۱۱۲۲۳۳", "فایل‌ها را عصر ببینم",
            PROPERTY["code"], PROPERTY["full_link"],
            second_property["code"], second_property["full_link"],
        ):
            self.assertIn(expected, report)
        with session_scope() as db:
            delivery = db.scalar(select(ReporterDeliveryLog).where(
                ReporterDeliveryLog.event_type == "visit.request",
            ))
            self.assertIsNotNone(delivery)
            self.assertEqual(delivery.status, "delivered")

    def test_main_and_post_search_visit_buttons_keep_the_same_label(self):
        from bot.keyboards import after_search_reply, main_reply
        from bot.texts import TEXTS

        def button_texts(markup):
            return {
                button.text
                for row in markup.keyboard
                for button in row
            }

        self.assertEqual(TEXTS["menu_visit"], TEXTS["btn_visit_start"])
        self.assertIn(TEXTS["menu_visit"], button_texts(main_reply()))
        self.assertIn(TEXTS["btn_visit_start"], button_texts(after_search_reply()))


if __name__ == "__main__":
    try:
        unittest.main(verbosity=2)
    finally:
        engine.dispose()
        TEMP.cleanup()

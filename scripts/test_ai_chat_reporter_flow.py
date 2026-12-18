"""Mocked Reporter Bot UI flow: manual assignment requires an explicit owner confirmation."""
import asyncio
import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from bot import reporter_handler
from ai_chat.core.ai_chat_crm import CRMError


class Messenger:
    def __init__(self): self.answers=[]; self.edits=[]; self.messages=[]
    async def answer_callback_query(self, callback_id, **kwargs): self.answers.append((callback_id,kwargs))
    async def edit_message_text(self, chat_id, message_id, text, **kwargs): self.edits.append((chat_id,message_id,text,kwargs))
    async def send_message(self, chat_id, text, **kwargs): self.messages.append((chat_id,text,kwargs))


def callback(data, sender="owner-user"):
    msg=SimpleNamespace(chat=SimpleNamespace(id="owner-private",type="private"),message_id=44)
    return SimpleNamespace(data=data,from_user=SimpleNamespace(id=sender),message=msg,id="callback")


class ReporterAssignmentTests(unittest.TestCase):
    def test_select_advisor_prompts_confirmation_then_assigns_manually(self):
        visit_id="a"*32
        messenger=Messenger(); assignments=[]; deliveries=[]
        temporary=tempfile.TemporaryDirectory()
        async def deliver(**kwargs): deliveries.append(kwargs); return True
        def assign(self, requested_visit, owner_id, advisor_id):
            assignments.append((requested_visit,owner_id,advisor_id))
            return {"id":requested_visit,"status":"assigned","advisor_tenant_id":advisor_id}
        with patch.object(reporter_handler,"_owner_context",return_value=(5,[(7,"Advisor Seven")])), \
             patch.dict(os.environ,{"AI_CHAT_DB_PATH":temporary.name+"/ai-chat.sqlite3"}), \
             patch("core.central_customer.CentralCRM.assign",assign), \
             patch("core.reporter.deliver_ai_chat_visit_to_advisor",deliver):
            preview=asyncio.run(reporter_handler._visit_callback(callback(f"ai_visit:{visit_id}:advisor:7"),messenger,
                expected_reporter_id="dedicated-reporter"))
            self.assertTrue(preview)
            self.assertEqual(assignments,[])
            self.assertEqual(deliveries,[])
            self.assertIn(f"ai_visit:{visit_id}:confirm:7",str(messenger.edits[-1][3]))
            confirmed=asyncio.run(reporter_handler._visit_callback(callback(f"ai_visit:{visit_id}:confirm:7"),messenger,
                expected_reporter_id="dedicated-reporter"))
        self.assertTrue(confirmed)
        self.assertEqual(assignments,[(visit_id,5,7)])
        self.assertEqual(len(deliveries),1)
        temporary.cleanup()


if __name__ == "__main__": unittest.main()

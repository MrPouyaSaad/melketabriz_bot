import json
import tempfile
import unittest
from pathlib import Path

from ai_chat.core.ai_chat_dashboard import owner_dashboard
from ai_chat.core.ai_chat_schema import migrate
from ai_chat.core.ai_chat_store import ChatStore


class DashboardTests(unittest.TestCase):
    def test_metrics_use_crm_and_do_not_double_count_visits(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "chat.sqlite3"
            store = ChatStore(path)
            migrate(path, target=6)
            with store.connect() as db:
                db.execute("INSERT INTO chat_visitors VALUES ('v', 'digest', 1)")
                db.execute("INSERT INTO chat_customers VALUES ('customer','org:melketabriz',1)")
                db.execute("INSERT INTO chat_conversations VALUES ('c','v',NULL,'org:melketabriz','customer',1)")
                db.execute("INSERT INTO chat_central_cases VALUES ('c','{}','{}',NULL,1)")
                db.execute("INSERT INTO chat_central_suggestions VALUES ('c','100',1,1)")
                db.execute("INSERT INTO chat_property_likes VALUES ('org:melketabriz','c','100',1)")
                db.execute("INSERT INTO chat_central_visits VALUES ('v1','org:melketabriz','c','customer','100','pending_assignment',NULL,1)")
                db.execute("INSERT INTO chat_central_visit_outbox(visit_id,requirements,status,attempts,next_attempt_at,updated_at) VALUES ('v1','{}','pending',0,1,1)")
                db.execute("INSERT INTO chat_central_suggestions VALUES ('c','101',1,1)")
                db.execute("INSERT INTO chat_central_visits VALUES ('v2','org:melketabriz','c','customer','101','pending_assignment',NULL,1)")
                stats = owner_dashboard(db, workspace="org:melketabriz", since=0, until=2)
            self.assertEqual(stats["customers"], 1)
            self.assertEqual(stats["conversations"], 1)
            self.assertEqual(stats["suggested"], 2)
            self.assertEqual(stats["liked"], 1)
            self.assertEqual(stats["visits"], 2)
            self.assertEqual(stats["conversion"]["numerator"], 2)


if __name__ == "__main__":
    unittest.main()

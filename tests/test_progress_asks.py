"""세부 할일 확인·결정"""
import unittest

from app.progress import PlanError, StaleError, answer_ask, cancel_ask, mark_delivered, open_ask, register_plan
from tests.support import temp_db
from tests.test_progress_plan import make_todo


class AsksTest(unittest.TestCase):
    def setUp(self):
        self.con = temp_db()
        out = register_plan(self.con, make_todo(self.con), [
            {"category": "plan", "title": "기획", "items": [{"key": "a", "title": "A"}]}])
        self.item = out["item_ids"]["a"]

    def tearDown(self):
        self.con.close()

    def ask_row(self, ask_id):
        return self.con.execute("SELECT * FROM item_asks WHERE id=?", (ask_id,)).fetchone()

    def test_answer_then_cancel_loses(self):
        ask = open_ask(self.con, self.item, "confirm", "확인?")
        answer_ask(self.con, ask, 0, text="좋아", via="dashboard")
        with self.assertRaises(StaleError):
            cancel_ask(self.con, ask, 0)
        self.assertEqual(self.ask_row(ask)["status"], "answered")

    def test_cancel_then_answer_loses(self):
        ask = open_ask(self.con, self.item, "confirm", "확인?")
        cancel_ask(self.con, ask, 0)
        with self.assertRaises(StaleError):
            answer_ask(self.con, ask, 0, text="좋아", via="dashboard")
        self.assertEqual(self.ask_row(ask)["status"], "cancelled")

    def test_second_open_ask_rejected(self):
        open_ask(self.con, self.item, "confirm", "확인?")
        with self.assertRaises(PlanError):
            open_ask(self.con, self.item, "decision", "결정?")

    def test_answer_with_option_records_choice(self):
        ask = open_ask(self.con, self.item, "decision", "어느 쪽?", options=[
            {"label": "A", "detail": "가", "recommended": True}, {"label": "B"}])
        options = self.con.execute("SELECT id, label, recommended FROM ask_options WHERE ask_id=? ORDER BY seq", (ask,)).fetchall()
        self.assertEqual([(r[1], r[2]) for r in options], [("A", 1), ("B", 0)])
        answer_ask(self.con, ask, 0, option_id=options[1][0], via="dashboard")
        row = self.ask_row(ask)
        self.assertEqual((row["status"], row["answer_option_id"], row["answered_via"]), ("answered", options[1][0], "dashboard"))
        self.assertIsNotNone(row["answered_at"])

    def test_answer_rejects_option_of_other_ask(self):
        ask = open_ask(self.con, self.item, "decision", "어느 쪽?", options=[{"label": "A"}])
        with self.assertRaises(PlanError):
            answer_ask(self.con, ask, 0, option_id=9999, via="dashboard")

    def test_answer_needs_option_or_text(self):
        ask = open_ask(self.con, self.item, "confirm", "확인?")
        with self.assertRaises(PlanError):
            answer_ask(self.con, ask, 0, via="dashboard")

    def test_mark_delivered(self):
        ask = open_ask(self.con, self.item, "confirm", "확인?")
        answer_ask(self.con, ask, 0, text="응", via="cli")
        mark_delivered(self.con, ask)
        self.assertIsNotNone(self.ask_row(ask)["delivered_at"])


if __name__ == "__main__":
    unittest.main()

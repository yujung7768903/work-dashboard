"""세부 할일 확인·결정"""
import unittest

from app.progress import (
    PlanError, StaleError, answer_ask, cancel_ask, mark_delivered, open_ask, register_plan, set_status,
)
from tests.support import temp_db
from tests.test_progress_plan import make_todo


class AsksTest(unittest.TestCase):
    def setUp(self):
        self.con = temp_db()
        self.todo = make_todo(self.con)
        out = register_plan(self.con, self.todo, [
            {"category": "plan", "title": "기획", "items": [{"key": "a", "title": "A"}]}])
        self.item = out["item_ids"]["a"]

    def tearDown(self):
        self.con.close()

    def ask_row(self, ask_id):
        return self.con.execute("SELECT * FROM todo_asks WHERE id=?", (ask_id,)).fetchone()

    def test_answer_then_cancel_loses(self):
        ask = open_ask(self.con, self.todo, "confirm", "확인?")
        answer_ask(self.con, ask, 0, text="좋아", via="dashboard")
        with self.assertRaises(StaleError):
            cancel_ask(self.con, ask, 0)
        self.assertEqual(self.ask_row(ask)["status"], "answered")

    def test_cancel_then_answer_loses(self):
        ask = open_ask(self.con, self.todo, "confirm", "확인?")
        cancel_ask(self.con, ask, 0)
        with self.assertRaises(StaleError):
            answer_ask(self.con, ask, 0, text="좋아", via="dashboard")
        self.assertEqual(self.ask_row(ask)["status"], "cancelled")

    def test_second_open_ask_rejected(self):
        open_ask(self.con, self.todo, "confirm", "확인?")
        with self.assertRaises(PlanError):
            open_ask(self.con, self.todo, "decision", "결정?")

    def test_answer_with_option_records_choice(self):
        ask = open_ask(self.con, self.todo, "decision", "어느 쪽?", options=[
            {"label": "A", "detail": "가", "recommended": True}, {"label": "B"}])
        options = self.con.execute("SELECT id, label, recommended FROM ask_options WHERE ask_id=? ORDER BY seq", (ask,)).fetchall()
        self.assertEqual([(r[1], r[2]) for r in options], [("A", 1), ("B", 0)])
        answer_ask(self.con, ask, 0, option_id=options[1][0], via="dashboard")
        row = self.ask_row(ask)
        self.assertEqual((row["status"], row["answer_option_id"], row["answered_via"]), ("answered", options[1][0], "dashboard"))
        self.assertIsNotNone(row["answered_at"])

    def test_answer_rejects_option_of_other_ask(self):
        ask = open_ask(self.con, self.todo, "decision", "어느 쪽?", options=[{"label": "A"}])
        with self.assertRaises(PlanError):
            answer_ask(self.con, ask, 0, option_id=9999, via="dashboard")

    def test_answer_needs_option_or_text(self):
        ask = open_ask(self.con, self.todo, "confirm", "확인?")
        with self.assertRaises(PlanError):
            answer_ask(self.con, ask, 0, via="dashboard")

    def test_mark_delivered(self):
        ask = open_ask(self.con, self.todo, "confirm", "확인?")
        answer_ask(self.con, ask, 0, text="응", via="cli")
        mark_delivered(self.con, ask)
        self.assertIsNotNone(self.ask_row(ask)["delivered_at"])

    def status(self):
        return self.con.execute("SELECT status, completed_at FROM todos WHERE id=?", (self.todo,)).fetchone()

    def test_open_sets_pending_and_answer_restores(self):
        set_status(self.con, self.todo, "doing")
        ask = open_ask(self.con, self.todo, "decision", "어느 쪽?", item_id=self.item)
        self.assertEqual(self.status()["status"], "pending_decision")
        answer_ask(self.con, ask, 0, text="A", via="dashboard")
        self.assertEqual(self.status()["status"], "doing")
        self.assertEqual(self.ask_row(ask)["answer"], "A")

    def test_answer_can_close_todo(self):
        ask = open_ask(self.con, self.todo, "confirm", "확인?")
        answer_ask(self.con, ask, 0, text="확인", via="dashboard", status="done")
        row = self.status()
        self.assertEqual(row["status"], "done")
        self.assertIsNotNone(row["completed_at"])

    def test_set_status_cancels_open_ask(self):
        ask = open_ask(self.con, self.todo, "confirm", "확인?")
        set_status(self.con, self.todo, "invalid")
        self.assertEqual((self.status()["status"], self.ask_row(ask)["status"]), ("invalid", "cancelled"))

    def test_set_status_refuses_pending(self):
        with self.assertRaises(PlanError):
            set_status(self.con, self.todo, "pending_confirm")

    def test_closed_todo_refuses_ask(self):
        set_status(self.con, self.todo, "done")
        with self.assertRaises(PlanError):
            open_ask(self.con, self.todo, "confirm", "확인?")


if __name__ == "__main__":
    unittest.main()

"""세부 할일 확인·결정"""
import unittest

from app.progress import (
    PlanError, StaleError, answer_ask, cancel_ask, edit_ask, mark_delivered, open_ask, record_answer, register_plan,
    revise_answer, set_status,
)
from tests.support import temp_db, temp_db_path
from tests.test_progress_plan import make_todo


AB = [{"label": "A"}, {"label": "B"}]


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
        ask = open_ask(self.con, self.todo, "decision", "어느 쪽?", options=AB)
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
        ask = open_ask(self.con, self.todo, "decision", "어느 쪽?", item_id=self.item, options=AB)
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

    def test_decision_among_open_asks_wins(self):
        set_status(self.con, self.todo, "doing")
        confirm = open_ask(self.con, self.todo, "confirm", "확인?")
        self.assertEqual(self.status()["status"], "pending_confirm")
        decision = open_ask(self.con, self.todo, "decision", "결정?", after="todo", options=AB)
        self.assertEqual(self.status()["status"], "pending_decision")
        self.assertEqual(self.ask_row(decision)["prev_status"], "doing", "가장 오래된 열린 질문의 값")
        answer_ask(self.con, decision, 0, text="A", via="dashboard", status="todo")
        self.assertEqual(self.status()["status"], "pending_confirm", "남은 질문이 있으면 status 인자는 미룸")
        cancel_ask(self.con, confirm, 0)
        self.assertEqual(self.status()["status"], "todo")

    def test_closing_answer_cancels_other_open_asks(self):
        first = open_ask(self.con, self.todo, "decision", "결정?", options=AB)
        second = open_ask(self.con, self.todo, "confirm", "확인?")
        answer_ask(self.con, second, 0, text="확인", via="dashboard", status="done")
        self.assertEqual((self.status()["status"], self.ask_row(first)["status"]), ("done", "cancelled"))

    def test_last_answer_takes_explicit_status(self):
        first = open_ask(self.con, self.todo, "confirm", "확인?")
        second = open_ask(self.con, self.todo, "action", "해 주세요")
        cancel_ask(self.con, first, 0)
        answer_ask(self.con, second, 0, text="했음", via="dashboard", status="doing")
        self.assertEqual(self.status()["status"], "doing")

    def test_set_status_cancels_all_open_asks(self):
        asks = [open_ask(self.con, self.todo, "confirm", "확인?"), open_ask(self.con, self.todo, "decision", "결정?", options=AB)]
        set_status(self.con, self.todo, "doing")
        self.assertEqual([self.ask_row(a)["status"] for a in asks], ["cancelled", "cancelled"])
        self.assertEqual(self.status()["status"], "doing")

    def test_reconnect_drops_one_open_index(self):
        path = temp_db_path()
        con = temp_db(path)
        con.execute("CREATE UNIQUE INDEX todo_asks_one_open ON todo_asks(todo_id) WHERE status = 'open'")
        con.commit()
        con.close()
        con = temp_db(path)
        self.addCleanup(con.close)
        self.assertIsNone(con.execute("SELECT 1 FROM sqlite_master WHERE name='todo_asks_one_open'").fetchone())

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

    def test_record_answer_keeps_status(self):
        set_status(self.con, self.todo, "doing")
        ask = record_answer(self.con, self.todo, "confirm", "진행 상황", "절반", via="ui:progress", session_id="s1")
        self.assertEqual((self.status()["status"], self.ask_row(ask)["status"]), ("doing", "answered"))

    def test_revise_answer_clears_delivery(self):
        ask = open_ask(self.con, self.todo, "decision", "어느 쪽?", options=AB)
        answer_ask(self.con, ask, 0, text="A", via="ui")
        mark_delivered(self.con, ask)
        revise_answer(self.con, ask, text="B", via="ui")
        row = self.ask_row(ask)
        self.assertEqual((row["answer"], row["delivered_at"]), ("B", None))

    def test_edit_open_ask_replaces_options(self):
        ask = open_ask(self.con, self.todo, "decision", "어느 쪽?", options=AB)
        edit_ask(self.con, ask, question="어느 쪽? (고침)", options=[{"label": "B"}, {"label": "C"}])
        labels = [r[0] for r in self.con.execute("SELECT label FROM ask_options WHERE ask_id=? ORDER BY seq", (ask,))]
        self.assertEqual((self.ask_row(ask)["question"], labels), ("어느 쪽? (고침)", ["B", "C"]))


if __name__ == "__main__":
    unittest.main()

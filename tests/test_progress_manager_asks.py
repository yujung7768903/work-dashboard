"""매니저·세션 질문 → todo_asks"""
import unittest

from app.progress import attach_ask, register_plan
from app.repositories import sessions as session_repo
from tests.support import temp_db
from tests.test_progress_plan import make_todo

T = "2026-12-20T00:00:00+00:00"
OPTIONS = [{"key": "A", "label": "가안", "desc": "빠름"}, {"key": "B", "label": "나안"}]


class AttachTest(unittest.TestCase):
    def setUp(self):
        self.con = temp_db()
        self.todo = make_todo(self.con)
        session_repo.register(self.con, "s1")
        session_repo.link_todo(self.con, "s1", self.todo)
        self.run = self.con.execute("SELECT id, item_id FROM stage_item_runs WHERE status='running'").fetchone()

    def tearDown(self):
        self.con.close()

    def ask(self, ask_id):
        return self.con.execute("SELECT * FROM todo_asks WHERE id=?", (ask_id,)).fetchone()

    def todo_count(self):
        return self.con.execute("SELECT COUNT(*) FROM todos").fetchone()[0]

    def test_ask_goes_on_session_todo_and_running_item(self):
        before = self.todo_count()
        todo_id, ask = attach_ask(self.con, "s1", "decision", "고를 것", OPTIONS, "B")
        row = self.ask(ask)
        self.assertEqual(todo_id, self.todo)
        self.assertEqual((row["todo_id"], row["item_id"], row["run_id"], row["kind"], row["session_id"]),
                         (self.todo, self.run["item_id"], self.run["id"], "decision", "s1"))
        options = [tuple(r) for r in self.con.execute(
            "SELECT label, detail, recommended FROM ask_options WHERE ask_id=? ORDER BY seq", (ask,))]
        self.assertEqual(options, [("가안", "빠름", 0), ("나안", None, 1)])
        status = self.con.execute("SELECT status FROM todos WHERE id=?", (self.todo,)).fetchone()[0]
        self.assertEqual(status, "pending_decision")
        self.assertEqual(self.todo_count(), before, "질문은 할일 행을 만들지 않는다")

    def test_same_question_returns_open_ask(self):
        first = attach_ask(self.con, "s1", "decision", "고를 것", OPTIONS)
        self.assertEqual(attach_ask(self.con, "s1", "decision", "고를 것", OPTIONS), first)

    def test_second_question_opens_on_same_todo(self):
        before = self.todo_count()
        _, first = attach_ask(self.con, "s1", "confirm", "첫 질문")
        todo_id, second = attach_ask(self.con, "s1", "decision", "둘째", OPTIONS)
        self.assertEqual((todo_id, self.todo_count()), (self.todo, before), "하위 할일을 만들지 않는다")
        self.assertEqual((self.ask(second)["item_id"], self.ask(second)["run_id"]), (self.run["item_id"], self.run["id"]))
        self.assertEqual(self.ask(second)["prev_status"], self.ask(first)["prev_status"])
        self.assertEqual(attach_ask(self.con, "s1", "confirm", "첫 질문\n\n고친 본문"), (self.todo, first))
        status = self.con.execute("SELECT status FROM todos WHERE id=?", (self.todo,)).fetchone()[0]
        self.assertEqual(status, "pending_decision")

    def test_session_without_todo_is_left_alone(self):
        session_repo.register(self.con, "lonely")
        self.assertIsNone(attach_ask(self.con, "lonely", "decision", "q", OPTIONS))

    def test_planned_session_run_is_used(self):
        session_repo.register(self.con, "s2")
        other = make_todo(self.con)
        out = register_plan(self.con, other, [{"category": "build", "title": "제작", "items": [
            {"key": "i", "title": "구현", "runs": [{"executor": "session"}]}]}],
            session_id=session_repo.find(self.con, "s2")["id"])
        todo_id, ask = attach_ask(self.con, "s2", "decision", "q", OPTIONS)
        self.assertEqual((todo_id, self.ask(ask)["item_id"]), (other, out["item_ids"]["i"]))

    def test_ended_session_does_not_claim_new_run(self):
        self.con.execute("UPDATE stage_item_runs SET status='done', completed_at=? WHERE id=?", (T, self.run["id"]))
        self.con.execute("UPDATE sessions SET ended_at=? WHERE claude_session_id='s1'", (T,))
        self.assertIsNone(attach_ask(self.con, "s1", "decision", "q", OPTIONS))
        self.assertEqual(self.con.execute("SELECT COUNT(*) FROM stage_item_runs WHERE status='running'").fetchone()[0], 0)


class ViewTest(unittest.TestCase):
    """뷰 manager_tasks 가 할일의 열린 질문, 없으면 마지막 질문을 싣는다"""

    def setUp(self):
        self.con = temp_db()
        self.todo = make_todo(self.con)
        session_repo.register(self.con, "s1")
        session_repo.link_todo(self.con, "s1", self.todo)

    def tearDown(self):
        self.con.close()

    def row(self):
        return self.con.execute("SELECT * FROM manager_tasks WHERE id=?", (self.todo,)).fetchone()

    def test_question_columns(self):
        from app.progress import answer_ask

        _, ask = attach_ask(self.con, "s1", "decision", "고를 것", OPTIONS, "B")
        row = self.row()
        self.assertEqual((row["status"], row["ask_kind"], row["ask_status"], row["detail"], row["recommend"],
                          row["ask_session_id"]), ("pending_decision", "decision", "open", "고를 것", "B", "s1"))
        self.assertEqual([o["label"] for o in __import__("json").loads(row["options"])], ["가안", "나안"])
        option = self.con.execute("SELECT id FROM ask_options WHERE ask_id=? AND seq=1", (ask,)).fetchone()[0]
        answer_ask(self.con, ask, 0, option_id=option, via="ui")
        row = self.row()
        self.assertEqual((row["ask_status"], row["answer"], row["answer_choice"], row["answer_via"]),
                         ("answered", "가안", "A", "ui"))
        self.assertIsNone(row["delivered_at"])

    def test_one_row_shows_decision_first(self):
        _, decision = attach_ask(self.con, "s1", "decision", "고를 것", OPTIONS)
        attach_ask(self.con, "s1", "confirm", "확인할 것")
        rows = self.con.execute("SELECT ask_id FROM manager_tasks WHERE id=?", (self.todo,)).fetchall()
        self.assertEqual([r[0] for r in rows], [decision])

    def test_new_open_ask_moves_updated_at(self):
        _, decision = attach_ask(self.con, "s1", "decision", "고를 것", OPTIONS)
        _, confirm = attach_ask(self.con, "s1", "confirm", "확인할 것")
        self.con.execute("UPDATE todos SET mgr_updated_at='2000-01-01T00:00:00' WHERE id=?", (self.todo,))
        self.con.execute("UPDATE todo_asks SET created_at='2001-01-01T00:00:00+00:00' WHERE id=?", (decision,))
        self.con.execute("UPDATE todo_asks SET created_at='2030-01-01T00:00:00+00:00' WHERE id=?", (confirm,))
        row = self.row()
        self.assertEqual(row["ask_id"], decision)
        self.assertGreater(row["updated_at"], "2029")

    def test_open_ask_wins_over_later_record(self):
        from app.progress import record_answer

        _, ask = attach_ask(self.con, "s1", "confirm", "로그인 해 주세요", None, None)
        record_answer(self.con, self.todo, "confirm", "진행 상황", "하는 중", via="ui:progress", session_id="s1")
        row = self.row()
        self.assertEqual((row["ask_id"], row["ask_status"]), (ask, "open"))


if __name__ == "__main__":
    unittest.main()

"""매니저 봉투 행 ↔ 세부 할일 질문"""
import unittest

from app.db import ROLE_ASK
from app.progress import attach_ask, ask_path, envelope_ids, register_plan
from app.repositories import sessions as session_repo
from tests.support import temp_db
from tests.test_progress_plan import make_todo

T = "2026-12-20T00:00:00+00:00"
OPTIONS = [{"key": "A", "label": "가안", "desc": "빠름"}, {"key": "B", "label": "나안"}]


def make_envelope(con, title="고를 것", kind="decision", status="open", session="s1"):
    return con.execute(
        "INSERT INTO todos(category_id, title, status, sort_order, created_at, updated_at, origin,"
        " mgr_kind, mgr_status, mgr_session_id) VALUES(1,?,'todo',1,?,?,'manager',?,?,?)",
        (title, T, T, kind, status, session),
    ).lastrowid


class AttachTest(unittest.TestCase):
    def setUp(self):
        self.con = temp_db()
        self.todo = make_todo(self.con)
        session_repo.register(self.con, "s1")
        session_repo.link_todo(self.con, "s1", self.todo)
        self.run = self.con.execute("SELECT id, item_id FROM stage_item_runs WHERE status='running'").fetchone()

    def tearDown(self):
        self.con.close()

    def test_ask_goes_on_running_item_and_hides_envelope(self):
        envelope = make_envelope(self.con)
        ask = attach_ask(self.con, envelope, "s1", "decision", "고를 것", OPTIONS, "B")
        row = self.con.execute("SELECT * FROM item_asks WHERE id=?", (ask,)).fetchone()
        self.assertEqual((row["item_id"], row["run_id"], row["kind"]), (self.run["item_id"], self.run["id"], "decision"))
        options = [tuple(r) for r in self.con.execute(
            "SELECT label, detail, recommended FROM ask_options WHERE ask_id=? ORDER BY seq", (ask,))]
        self.assertEqual(options, [("가안", "빠름", 0), ("나안", None, 1)])
        env = self.con.execute("SELECT role, mgr_ask_id, parent_id FROM todos WHERE id=?", (envelope,)).fetchone()
        self.assertEqual(tuple(env), (ROLE_ASK, ask, self.todo))

    def test_busy_item_gets_sibling_question_item(self):
        first = attach_ask(self.con, make_envelope(self.con, "첫 질문"), "s1", "decision", "첫 질문")
        second = attach_ask(self.con, make_envelope(self.con, "둘째"), "s1", "confirm", "둘째")
        items = self.con.execute(
            "SELECT i.title, i.stage_id FROM item_asks a JOIN stage_items i ON i.id = a.item_id WHERE a.id IN (?,?)"
            " ORDER BY a.id", (first, second)).fetchall()
        self.assertEqual(items[1]["title"], "둘째")
        self.assertEqual(items[0]["stage_id"], items[1]["stage_id"])

    def test_session_without_todo_is_left_alone(self):
        session_repo.register(self.con, "lonely")
        envelope = make_envelope(self.con, session="lonely")
        self.assertIsNone(attach_ask(self.con, envelope, "lonely", "decision", "q"))
        self.assertIsNone(self.con.execute("SELECT role FROM todos WHERE id=?", (envelope,)).fetchone()[0])

    def test_planned_session_run_is_used(self):
        session_repo.register(self.con, "s2")
        other = make_todo(self.con)
        out = register_plan(self.con, other, [{"category": "build", "title": "제작", "items": [
            {"key": "i", "title": "구현", "runs": [{"executor": "session"}]}]}], session_id=session_repo.find(self.con, "s2")["id"])
        ask = attach_ask(self.con, make_envelope(self.con, session="s2"), "s2", "decision", "q")
        item = self.con.execute("SELECT item_id FROM item_asks WHERE id=?", (ask,)).fetchone()[0]
        self.assertEqual(item, out["item_ids"]["i"])

    def test_ended_session_does_not_claim_new_run(self):
        self.con.execute("UPDATE stage_item_runs SET status='done', completed_at=? WHERE id=?", (T, self.run["id"]))
        self.con.execute("UPDATE sessions SET ended_at=? WHERE claude_session_id='s1'", (T,))
        envelope = make_envelope(self.con)
        self.assertIsNone(attach_ask(self.con, envelope, "s1", "decision", "q"))
        self.assertEqual(self.con.execute("SELECT COUNT(*) FROM stage_item_runs WHERE status='running'").fetchone()[0], 0)

    def test_path_and_envelopes_of_todo(self):
        envelope = make_envelope(self.con)
        attach_ask(self.con, envelope, "s1", "decision", "고를 것")
        path = ask_path(self.con, envelope)
        self.assertEqual((path["todo_id"], path["stage_title"], path["item_title"], path["question"]),
                         (self.todo, "계획", "계획 세우기", "고를 것"))
        self.assertEqual(envelope_ids(self.con, self.todo), [envelope])
        self.assertIsNone(ask_path(self.con, make_envelope(self.con, "그냥")))


class SyncTriggerTest(unittest.TestCase):
    def setUp(self):
        self.con = temp_db()
        todo = make_todo(self.con)
        session_repo.register(self.con, "s1")
        session_repo.link_todo(self.con, "s1", todo)

    def tearDown(self):
        self.con.close()

    def attached(self, kind="decision", status="open"):
        envelope = make_envelope(self.con, kind=kind, status=status)
        ask = attach_ask(self.con, envelope, "s1", "decision" if kind == "decision" else "confirm", "q")
        return envelope, ask

    def update(self, envelope, sql, *params):
        self.con.execute(f"UPDATE todos SET {sql} WHERE id=?", (*params, envelope))
        self.con.commit()

    def ask(self, ask_id):
        return self.con.execute("SELECT * FROM item_asks WHERE id=?", (ask_id,)).fetchone()

    def test_answer_closes_ask_and_delivery_follows(self):
        envelope, ask = self.attached()
        self.update(envelope, "mgr_answer='A', mgr_status='done', mgr_answer_via='ui'")
        row = self.ask(ask)
        self.assertEqual((row["status"], row["answer_text"], row["answered_via"]), ("answered", "A", "ui"))
        self.update(envelope, "mgr_delivered_at=?", T)
        self.assertEqual(self.ask(ask)["delivered_at"], T)

    def test_confirmed_report_is_answered_with_reason(self):
        envelope, ask = self.attached(kind="action")
        self.update(envelope, "mgr_status='confirm'")
        self.assertEqual(self.ask(ask)["status"], "open")
        self.update(envelope, "mgr_status='done', mgr_reason='사용자 확인: 좋음'")
        row = self.ask(ask)
        self.assertEqual((row["status"], row["answer_text"], row["answered_via"]), ("answered", "사용자 확인: 좋음", "manager"))

    def test_reopened_report_is_answered_with_fix(self):
        envelope, ask = self.attached(kind="action", status="confirm")
        self.update(envelope, "mgr_status='open', mgr_next_step='사용자 수정 요청: 색'")
        self.assertEqual(self.ask(ask)["answer_text"], "사용자 수정 요청: 색")

    def test_reopened_after_answer_gets_new_question(self):
        envelope, ask = self.attached()
        self.update(envelope, "mgr_answer='A', mgr_status='done'")
        self.update(envelope, "mgr_status='open'")
        new = self.con.execute("SELECT mgr_ask_id FROM todos WHERE id=?", (envelope,)).fetchone()[0]
        self.assertNotEqual(new, ask)
        row = self.ask(new)
        self.assertEqual((row["status"], row["kind"], row["item_id"], row["question"]),
                         ("open", "decision", self.ask(ask)["item_id"], "q"))
        self.assertEqual(self.ask(ask)["status"], "answered")
        self.update(envelope, "mgr_delivered_at=?", T)
        self.assertEqual(self.ask(new)["status"], "open")

    def test_report_after_fix_gets_new_question(self):
        envelope, ask = self.attached(kind="action", status="confirm")
        self.update(envelope, "mgr_status='open', mgr_next_step='고칠 것'")
        self.assertEqual(self.con.execute("SELECT mgr_ask_id FROM todos WHERE id=?", (envelope,)).fetchone()[0], ask)
        self.update(envelope, "mgr_status='confirm'")
        new = self.con.execute("SELECT mgr_ask_id FROM todos WHERE id=?", (envelope,)).fetchone()[0]
        self.assertEqual((self.ask(new)["status"], self.ask(new)["kind"]), ("open", "confirm"))

    def test_reopen_skips_item_with_other_open_question(self):
        envelope, ask = self.attached()
        self.update(envelope, "mgr_answer='A', mgr_status='done'")
        self.con.execute("INSERT INTO item_asks(item_id, kind, question, created_at) VALUES(?, 'confirm', '딴 질문', ?)",
                         (self.ask(ask)["item_id"], T))
        self.update(envelope, "mgr_status='open'")
        self.assertEqual(self.con.execute("SELECT mgr_ask_id FROM todos WHERE id=?", (envelope,)).fetchone()[0], ask)

    def test_deleted_question_frees_envelope(self):
        envelope, ask = self.attached()
        self.con.execute("DELETE FROM item_asks WHERE id=?", (ask,))
        row = self.con.execute("SELECT role, mgr_ask_id FROM todos WHERE id=?", (envelope,)).fetchone()
        self.assertEqual(tuple(row), (None, None))

    def test_invalid_without_answer_cancels(self):
        envelope, ask = self.attached()
        self.update(envelope, "mgr_status='invalid'")
        self.assertEqual(self.ask(ask)["status"], "cancelled")


if __name__ == "__main__":
    unittest.main()

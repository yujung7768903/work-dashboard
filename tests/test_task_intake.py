"""할일 접수 — 요청이 새 할일·이어받기·전달·안내·질문 중 어디로 가는지, planner 요청 왕복, 진행 중인 할일 표"""
import os
import unittest
from unittest import mock

import dash
from app import planner, progress
from app.constants import SESSION_ID_ENV, STATE_ENDED
from app.db import connect
from app.errors import Validation
from app.planner import requests
from app.progress import notes
from app.progress.view import map_payload
from app.repositories import sessions as session_repo
from app.repositories import todos as todo_repo
from app.tasks import active_tasks, intake
from app.tasks.intake import Outcome
from app.tracking import tracker
from tests.support import temp_db

OLD, NEW = "old-session", "new-session"


def agents(*session_ids, kind="interactive"):
    return lambda *_: [{"sessionId": sid, "pid": 1, "kind": kind, "id": sid[:3], "name": f"이름 {sid}"} for sid in session_ids]


def verdict(action, target=None, confidence=0.9):
    return lambda _facts: {"action": action, "target": target, "kind": "enhance", "confidence": confidence,
                           "reason": "이유", "similar": [], "similar_confidence": 0.0}


class IntakeCase(unittest.TestCase):
    def setUp(self):
        self.con = temp_db()
        self.addCleanup(self.con.close)
        self.todo = todo_repo.create(self.con, "표 만들기")["id"]
        for sid in (OLD, NEW):
            session_repo.register(self.con, sid, cwd="/tmp")
        session_repo.link_todo(self.con, OLD, self.todo)
        self.pushed = []

    def push(self, _con, session_row_id, text):
        self.pushed.append((session_row_id, text))
        return True

    def add(self, ask, live=(OLD, NEW), session=NEW, **kwargs):
        return intake.add(self.con, "제목", "사용자 말 그대로", session=session, ask=ask, agents_fn=agents(*live),
                          push=self.push, **kwargs)

    def count(self):
        return self.con.execute("SELECT COUNT(*) FROM todos").fetchone()[0]

    def row_id(self, sid):
        return session_repo.get(self.con, sid)["id"]


class Routing(IntakeCase):
    def test_question_and_unclear_are_not_registered(self):
        cases = [(verdict("chat"), Outcome.CHAT), (verdict("chat", confidence=0.4), Outcome.ASK),
                 (lambda _facts: {"action": None, "confidence": 0.0, "reason": "모델 호출 실패"}, Outcome.ASK),
                 (verdict("same", self.todo, 0.5), Outcome.ASK), (verdict("step", self.todo, 0.5), Outcome.ASK)]
        for ask, expected in cases:
            self.assertEqual(self.add(ask).outcome, expected)
        self.assertEqual(self.count(), 1)
        self.assertEqual(session_repo.linked_todo_ids(self.con, NEW), [])

    def test_unrelated_work_makes_this_session_planner(self):
        result = self.add(verdict("task"))
        self.assertEqual(result.outcome, Outcome.CREATED)
        self.assertEqual(result.todo["note"], "사용자 말 그대로")
        self.assertEqual(progress.live_planner(self.con, result.todo["id"]), self.row_id(NEW))

    def test_live_planner_gets_the_request_verbatim(self):
        for action in ("step", "task"):
            result = self.add(verdict(action, self.todo))
            self.assertEqual(result.outcome, Outcome.FORWARDED)
            self.assertTrue(result.request["delivered"])
        self.assertEqual(self.count(), 1)
        self.assertEqual(self.pushed[0][0], self.row_id(OLD))
        self.assertIn("사용자 말 그대로", self.pushed[0][1])
        self.assertEqual(session_repo.linked_todo_ids(self.con, NEW), [])

    def test_plain_continue_points_to_the_live_session(self):
        result = self.add(verdict("same", self.todo))
        self.assertEqual((result.outcome, result.planner["claude_session_id"]), (Outcome.ELSEWHERE, OLD))
        self.assertEqual(self.pushed, [])

    def test_dead_planner_is_replaced_even_if_db_says_working(self):
        for action in ("same", "step"):
            with self.subTest(action):
                result = self.add(verdict(action, self.todo), live=(NEW,))
                self.assertIn(result.outcome, (Outcome.JOINED, Outcome.OWN))
        self.assertEqual(session_repo.get(self.con, OLD)["state"], STATE_ENDED)
        self.assertEqual(progress.live_planner(self.con, self.todo), self.row_id(NEW))

    def test_dead_planner_and_separate_work_becomes_child(self):
        result = self.add(verdict("task", self.todo), live=(NEW,))
        self.assertEqual((result.outcome, result.todo["parent_id"]), (Outcome.CREATED, self.todo))

    def test_own_todo_is_left_to_this_planner(self):
        self.assertEqual(self.add(verdict("task", self.todo), session=OLD).outcome, Outcome.OWN)
        self.assertEqual(self.count(), 1)

    def test_closed_target_is_not_reopened(self):
        self.con.execute("UPDATE todos SET status='done' WHERE id=?", (self.todo,))
        self.assertEqual(self.add(verdict("step", self.todo)).outcome, Outcome.CREATED)

    def test_unreadable_agent_list_trusts_db(self):
        def broken():
            raise OSError("claude 없음")
        result = intake.add(self.con, "제목", "말", session=NEW, ask=verdict("step", self.todo), agents_fn=broken, push=self.push)
        self.assertEqual(result.outcome, Outcome.FORWARDED)


class Requests(IntakeCase):
    def setUp(self):
        super().setUp()
        self.items = progress.register_plan(self.con, self.todo, [{"category": "build", "title": "제작", "items": [
            {"key": "a", "title": "A"}, {"key": "b", "title": "B", "after": ["a"]}]}])["item_ids"]
        self.request = requests.send(self.con, self.todo, NEW, "컬럼 추가", push=self.push)["id"]

    def test_assign_starts_the_item_for_the_requester(self):
        requests.assign(self.con, self.request, self.items["a"])
        reply = requests.take_reply(self.con, self.request)
        self.assertEqual(reply["state"], requests.ASSIGNED)
        self.assertIn("작업자", reply["reply"])
        run = self.con.execute("SELECT session_id, status FROM stage_item_runs WHERE item_id=?", (self.items["a"],)).fetchall()
        self.assertEqual([tuple(row) for row in run], [(self.row_id(NEW), "running")])
        self.assertIsNone(requests.take_reply(self.con, self.request))

    def test_blocked_item_keeps_the_request_open(self):
        with self.assertRaises(Validation):
            requests.assign(self.con, self.request, self.items["b"])
        self.assertTrue(requests.has_open(self.con, self.todo))

    def test_separate_makes_child_with_requester_as_planner(self):
        child = requests.separate(self.con, self.request, "따로 할 일")
        self.assertEqual((child["parent_id"], child["note"]), (self.todo, "컬럼 추가"))
        self.assertEqual(progress.live_planner(self.con, child["id"]), self.row_id(NEW))
        self.assertEqual(progress.live_planner(self.con, self.todo), self.row_id(OLD))
        self.assertIn("planner(총괄)", requests.take_reply(self.con, self.request)["reply"])

    def test_say_keeps_open_until_a_final_reply(self):
        requests.say(self.con, self.request, "어느 표?")
        self.assertIn("어느 표?", requests.take_reply(self.con, self.request)["reply"])
        requests.follow_up(self.con, self.request, "진행 중인 할일 표", push=self.push)
        self.assertIn("진행 중인 할일 표", self.pushed[-1][1])
        requests.decline(self.con, self.request, "내가 할게")
        self.assertFalse(requests.has_open(self.con, self.todo))
        with self.assertRaises(Validation):
            requests.say(self.con, self.request, "또")

    def test_undelivered_request_waits_for_the_planner_hook(self):
        requests.send(self.con, self.todo, NEW, "두 번째", push=lambda *_: False)
        self.assertIn("두 번째", planner.pending_notes(self.con, OLD))
        self.assertEqual(notes.undelivered(self.con), [])

    def test_tracker_does_not_close_while_waiting(self):
        for key in ("a", "b"):
            run = self.con.execute("SELECT id FROM stage_item_runs WHERE item_id=?", (self.items[key],)).fetchone()[0]
            progress.start_run(self.con, run, session_id=self.row_id(OLD), executor="session")
            progress.finish_run(self.con, run, "done")
        self.assertEqual(tracker.track(self.con, gh=mock.Mock()), [])
        requests.decline(self.con, self.request, "이미 됨")
        self.assertEqual([row["todo_id"] for row in tracker.track(self.con, gh=mock.Mock())], [self.todo])


class Lifecycle(IntakeCase):
    def test_takeover_swaps_planner_and_tells_the_old_one(self):
        previous, told = intake.take_over(self.con, NEW, self.todo, push=self.push)
        self.assertEqual((previous["claude_session_id"], told), (OLD, True))
        self.assertEqual(progress.live_planner(self.con, self.todo), self.row_id(NEW))
        self.assertEqual(intake.take_over(self.con, NEW, self.todo, push=self.push), (None, False))

    def test_takeover_after_joining_as_participant(self):
        session_repo.link_todo(self.con, NEW, self.todo)
        intake.take_over(self.con, NEW, self.todo, push=self.push)
        self.assertEqual(progress.live_planner(self.con, self.todo), self.row_id(NEW))

    def test_reopened_session_becomes_planner_again_unless_replaced(self):
        session_repo.set_state(self.con, OLD, STATE_ENDED)
        session_repo.set_state(self.con, OLD, "working")
        self.assertEqual(progress.restore_planner(self.con, self.row_id(OLD)), [self.todo])
        session_repo.set_state(self.con, OLD, STATE_ENDED)
        session_repo.link_todo(self.con, NEW, self.todo)
        session_repo.set_state(self.con, OLD, "working")
        self.assertEqual(progress.restore_planner(self.con, self.row_id(OLD)), [])

    def test_dead_sessions_end_after_grace_only(self):
        self.con.execute("UPDATE sessions SET state='working', last_seen_at='2026-01-01T00:00:00+00:00' WHERE claude_session_id=?", (OLD,))
        self.con.commit()
        self.assertEqual(planner.end_dead_sessions(self.con, agents_fn=agents(OLD)), [])
        self.assertEqual(planner.end_dead_sessions(self.con, agents_fn=agents()), [OLD])

    def test_closed_worker_notes_planner_and_item_shows_interrupted(self):
        item = progress.register_plan(self.con, self.todo, [{"category": "build", "title": "제작", "items": [
            {"key": "a", "title": "A"}]}])["item_ids"]["a"]
        progress.start_item_run(self.con, item, self.row_id(NEW))
        session_repo.set_state(self.con, NEW, STATE_ENDED)
        self.assertEqual([note["kind"] for note in notes.undelivered(self.con)], ["worker_ended"])
        shown = map_payload(self.con, self.todo)["stages"][0]["cards"][0]["items"][0]
        self.assertEqual((shown["status"], shown["interrupted"]), ("todo", True))

    def test_closing_planner_makes_no_note_about_its_own_item(self):
        item = progress.register_plan(self.con, self.todo, [{"category": "build", "title": "제작", "items": [
            {"key": "a", "title": "A"}]}])["item_ids"]["a"]
        progress.start_item_run(self.con, item, self.row_id(OLD))
        session_repo.set_state(self.con, OLD, STATE_ENDED)
        self.assertEqual(notes.undelivered(self.con), [])

    def test_old_note_table_accepts_requests_after_migration(self):
        self.con.executescript(
            "DROP TABLE planner_notes; CREATE TABLE planner_notes(id INTEGER PRIMARY KEY, todo_id INTEGER NOT NULL"
            " REFERENCES todos(id) ON DELETE CASCADE, item_id INTEGER, run_id INTEGER, kind TEXT NOT NULL"
            " CHECK (kind IN ('run_finished','worker_ended','stalled','check_condition')), body TEXT NOT NULL,"
            " created_at TEXT NOT NULL, delivered_at TEXT, delivered_via TEXT);")
        self.con.execute("INSERT INTO planner_notes(todo_id, kind, body, created_at) VALUES(?, 'stalled', '옛 알림', 'x')", (self.todo,))
        self.con.commit()
        notes.migrate(self.con)
        notes.migrate(self.con)
        notes.add(self.con, self.todo, "request", "새 알림")
        self.assertEqual([n["body"] for n in notes.undelivered(self.con)], ["옛 알림", "새 알림"])


class ActiveTable(IntakeCase):
    def test_row_per_todo_with_running_items(self):
        plan = progress.register_plan(self.con, self.todo, [{"category": "build", "title": "제작", "items": [
            {"key": "a", "title": "A"}, {"key": "b", "title": "B"}]}])["item_ids"]
        progress.start_item_run(self.con, plan["a"], self.row_id(OLD))
        progress.start_item_run(self.con, plan["b"], self.row_id(NEW))
        rows = active_tasks(self.con, agents_fn=agents(OLD, NEW))
        self.assertEqual([(row["id"], row["items"], row["progress"]["total"]) for row in rows], [(self.todo, ["A", "B"], 2)])
        self.assertEqual(rows[0]["sessions"], [f"이름 {OLD}", f"이름 {NEW}"])

    def test_unplanned_dead_and_closed(self):
        self.assertEqual(active_tasks(self.con, agents_fn=agents(OLD))[0]["items"], [])
        self.assertEqual(active_tasks(self.con, agents_fn=agents(NEW)), [])
        self.con.execute("UPDATE todos SET status='done' WHERE id=?", (self.todo,))
        self.assertEqual(active_tasks(self.con, agents_fn=agents(OLD)), [])

    def test_order_by_priority(self):
        second = todo_repo.create(self.con, "급한 일")["id"]
        todo_repo.update(self.con, second, priority=3)
        session_repo.link_todo(self.con, NEW, second)
        rows = active_tasks(self.con, agents_fn=agents(OLD, NEW))
        self.assertEqual([(row["id"], row["priority_max"]) for row in rows], [(second, 3), (self.todo, 3)])


class Cli(IntakeCase):
    """종료 코드와 안내가 결과와 맞는지"""

    def run_cli(self, *argv):
        import io
        from contextlib import redirect_stderr, redirect_stdout
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = dash.main(list(argv))
        return code, out.getvalue() + err.getvalue()

    def test_link_refuses_when_another_session_leads(self):
        from tests.support import temp_db_path
        path = temp_db_path()
        env = {"WORK_DASHBOARD_DB": path, SESSION_ID_ENV: NEW}
        with mock.patch.dict(os.environ, env), \
                mock.patch("app.services.session_message.agent_rows", agents(OLD, NEW, kind="background")), \
                mock.patch("app.services.session_message.deliver", lambda *_: None):
            con = connect()
            todo_repo.create(con, "할일")
            for sid in (OLD, NEW):
                session_repo.register(con, sid, cwd="/tmp")
            session_repo.link_todo(con, OLD, 1)
            code, text = self.run_cli("task", "link", "1")
            self.assertNotEqual(code, 0)
            self.assertIn("claude attach old", text)
            with mock.patch("app.services.linker.ask", verdict("same", 1)):
                code, text = self.run_cli("task", "add", "--title", "이거 계속 진행해")
            self.assertEqual(code, 5)
            self.assertIn("claude attach old", text)
            with mock.patch("app.services.linker.ask", verdict("step", 1)):
                code, text = self.run_cli("task", "add", "--title", "컬럼 추가")
            self.assertEqual(code, 6)
            self.assertIn("planner wait 1", text)
            self.assertEqual(self.run_cli("planner", "wait", "1", "--seconds", "0")[0], 5)
            self.assertEqual(self.run_cli("planner", "reply", "1", "--decline", "내가 할게")[0], 0)
            code, text = self.run_cli("planner", "wait", "1", "--seconds", "0")
            self.assertEqual((code, "내가 할게" in text), (0, True))
            self.assertEqual(self.run_cli("task", "link", "1", "--takeover")[0], 0)
            con.close()


if __name__ == "__main__":
    unittest.main()

"""planner — 작업자 세션 띄우기, 별도 세션·조건 대기 항목"""
import tempfile
import unittest

from app import progress
from app.errors import Validation
from app.progress import PlanError, register_plan
from app.repositories import sessions as session_repo
from app.repositories import todos as todo_repo
from app.progress import notes
from app.services import planner
from tests.support import temp_db


class Recorder:
    def __init__(self, session_id="worker-sid"):
        self.calls = []
        self.session_id = session_id

    def __call__(self, prompt, cwd, name=""):
        self.calls.append({"prompt": prompt, "cwd": cwd, "name": name})
        return {"job_id": "job1", "session_id": self.session_id, "error": ""}


class PlannerCase(unittest.TestCase):
    def setUp(self):
        self.con = temp_db()
        self.todo = todo_repo.create(self.con, "할일")["id"]
        self.cwd = tempfile.mkdtemp()
        session_repo.register(self.con, "planner-sid", cwd=self.cwd)
        session_repo.link_todo(self.con, "planner-sid", self.todo)

    def tearDown(self):
        self.con.close()

    def plan(self, *items):
        return register_plan(self.con, self.todo, [{"category": "build", "title": "제작", "items": list(items)}])


class ItemFields(PlannerCase):
    def test_worker_and_wait_saved(self):
        out = self.plan({"key": "a", "title": "A", "worker": "session"}, {"key": "b", "title": "배포 확인", "wait": "로그 조회 1건 이상"})
        a, b = out["item_ids"]["a"], out["item_ids"]["b"]
        self.assertEqual(self.con.execute("SELECT worker FROM stage_items WHERE id=?", (a,)).fetchone()[0], "session")
        self.assertEqual(progress.item_status(self.con, b), "waiting")

    def test_bad_worker_rejected(self):
        with self.assertRaises(PlanError):
            self.plan({"title": "A", "worker": "robot"})


class Dispatch(PlannerCase):
    def test_launches_worker_and_starts_run(self):
        item = self.plan({"key": "a", "title": "A", "worker": "session"})["item_ids"]["a"]
        launcher = Recorder()
        out = planner.dispatch(self.con, item, launcher=launcher)
        prompt = launcher.calls[0]["prompt"]
        self.assertIn(f"plan done {out['run_id']}", prompt)
        self.assertIn("planner-s", prompt)
        self.assertEqual(launcher.calls[0]["cwd"], self.cwd)
        run = self.con.execute(
            "SELECT r.status, s.claude_session_id FROM stage_item_runs r JOIN sessions s ON s.id=r.session_id WHERE r.id=?",
            (out["run_id"],)).fetchone()
        self.assertEqual(tuple(run), ("running", "worker-sid"))

    def test_refused_when_predecessor_open(self):
        ids = self.plan({"key": "a", "title": "A"}, {"key": "b", "title": "B", "after": ["a"]})["item_ids"]
        launcher = Recorder()
        with self.assertRaises(Validation):
            planner.dispatch(self.con, ids["b"], launcher=launcher)
        self.assertEqual(launcher.calls, [])

    def test_refused_when_already_running(self):
        item = self.plan({"key": "a", "title": "A"})["item_ids"]["a"]
        planner.dispatch(self.con, item, launcher=Recorder())
        with self.assertRaises(Validation):
            planner.dispatch(self.con, item, launcher=Recorder("other"))


if __name__ == "__main__":
    unittest.main()


class Notes(PlannerCase):
    def worker_run(self, title="A"):
        item = self.plan({"key": "a", "title": title, "worker": "session"})["item_ids"]["a"]
        return item, planner.dispatch(self.con, item, launcher=Recorder())["run_id"]

    def test_worker_finish_notes_planner(self):
        _, run = self.worker_run()
        note = progress.finish_run(self.con, run, "done", result="PR #1")
        rows = notes.undelivered(self.con, self.todo)
        self.assertEqual([r["id"] for r in rows], [note])
        self.assertIn("PR #1", rows[0]["body"])

    def test_planner_own_run_makes_no_note(self):
        item = self.plan({"key": "a", "title": "A"})["item_ids"]["a"]
        planner_sid = progress.live_planner(self.con, self.todo)
        run = progress.start_item_run(self.con, item, planner_sid)
        self.assertIsNone(progress.finish_run(self.con, run, "done"))

    def test_prompt_hook_delivers_once_to_planner(self):
        _, run = self.worker_run()
        progress.finish_run(self.con, run, "done", result="끝")
        self.assertIn("planner 알림", planner.pending_notes(self.con, "planner-sid"))
        self.assertEqual(planner.pending_notes(self.con, "planner-sid"), "")
        self.assertEqual(planner.pending_notes(self.con, "worker-sid"), "")

    def test_worker_session_end_notes(self):
        _, run = self.worker_run()
        worker = session_repo.find(self.con, "worker-sid")["id"]
        self.assertEqual(len(notes.on_session_end(self.con, worker)), 1)

    def test_watch_stalled_once_and_condition_interval(self):
        _, run = self.worker_run()
        self.con.execute("UPDATE sessions SET last_seen_at='2026-01-01T00:00:00+00:00' WHERE claude_session_id='worker-sid'")
        self.con.commit()
        register_plan(self.con, self.todo, [{"category": "qa", "title": "확인", "items": [
            {"title": "배포 확인", "wait": "로그 조회 1건"}]}])
        first = notes.watch(self.con)
        self.assertEqual(sorted(notes.undelivered(self.con)[i]["kind"] for i in range(2)), ["check_condition", "stalled"])
        self.assertEqual(len(first), 2)
        self.assertEqual(notes.watch(self.con), [])

    def test_dead_planner_is_resumed_with_notes(self):
        _, run = self.worker_run()
        progress.finish_run(self.con, run, "done", result="끝")
        session_repo.set_state(self.con, "planner-sid", "ended")
        calls = []
        woken = planner.wake_dead_planners(self.con, resume=lambda sid, text, cwd: calls.append((sid, text)) or True)
        self.assertEqual(calls[0][0], "planner-sid")
        self.assertEqual(woken[0]["notes"], 1)
        self.assertEqual(notes.undelivered(self.con), [])

    def test_manager_gets_notes_after_grace(self):
        from datetime import datetime, timedelta, timezone
        _, run = self.worker_run()
        progress.finish_run(self.con, run, "done", result="끝")
        self.assertEqual(planner.manager_notes(self.con), [])
        later = datetime.now(timezone.utc) + timedelta(seconds=planner.MANAGER_GRACE_SEC + 5)
        out = planner.manager_notes(self.con, at=later)
        self.assertEqual(out[0]["planner_session_id"], "planner-sid")

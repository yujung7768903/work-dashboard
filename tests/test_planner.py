"""planner — 작업자 세션 띄우기, 별도 세션·조건 대기 항목"""
import tempfile
import unittest

from app import progress
from app.errors import Validation
from app.progress import PlanError, register_plan
from app.repositories import sessions as session_repo
from app.repositories import todos as todo_repo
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

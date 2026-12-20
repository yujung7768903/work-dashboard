"""GET /api/todos/<id>/progress-map"""
import unittest

import server
from app.errors import NotFound, UnknownEndpoint
from app.progress import register_plan, start_run
from tests.support import temp_db
from tests.test_progress_plan import make_session, make_todo


class ProgressMapApiTest(unittest.TestCase):
    def setUp(self):
        self.con = temp_db()
        self.todo = make_todo(self.con)

    def tearDown(self):
        self.con.close()

    def get(self, path):
        return server.route(self.con, "GET", path, {}, {})

    def test_empty_plan(self):
        out = self.get(f"/api/todos/{self.todo}/progress-map")
        self.assertEqual(out["stages"], [])
        self.assertEqual(out["progress"]["total"], 0)

    def test_cards_carry_session_key(self):
        session = make_session(self.con, "abcdef0123456789")
        plan = register_plan(self.con, self.todo, [
            {"category": "research", "title": "조사", "items": [{"title": "구글"}]},
        ])
        start_run(self.con, plan["run_ids"][0], executor="session", session_id=session)
        out = self.get(f"/api/todos/{self.todo}/progress-map")
        card = out["stages"][0]["cards"][0]
        self.assertEqual(card["claude_session_id"], "abcdef0123456789")
        self.assertEqual(card["items"][0]["status"], "running")

    def test_external_cards_split_by_provider(self):
        ext = lambda provider, model: [{"executor": "external", "provider": provider, "model": model}]
        register_plan(self.con, self.todo, [{"category": "qa", "title": "QA", "items": [
            {"title": "A", "runs": ext("codex", "gpt-5")},
            {"title": "B", "runs": ext("gemini", "2.5-pro")},
            {"title": "C", "runs": ext("codex", "gpt-5")},
        ]}])
        cards = self.get(f"/api/todos/{self.todo}/progress-map")["stages"][0]["cards"]
        self.assertEqual([(c["provider"], c["model"], len(c["items"])) for c in cards],
                         [("codex", "gpt-5", 2), ("gemini", "2.5-pro", 1)])

    def test_unknown_todo(self):
        with self.assertRaises(NotFound):
            self.get("/api/todos/9999/progress-map")

    def test_todo_detail_path_unchanged(self):
        self.assertEqual(self.get(f"/api/todos/{self.todo}")["todo"]["id"], self.todo)
        with self.assertRaises(UnknownEndpoint):
            self.get(f"/api/todos/{self.todo}/nope")


if __name__ == "__main__":
    unittest.main()

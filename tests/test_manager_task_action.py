"""매니저 할일 바로 처리 — 완료·삭제·우선순위가 DB 만 바꾸는 CLI 만 부르는지(task-ui·answer-ui 미호출),
닫힌 할일·잘못된 우선순위를 매니저 호출 전에 막는지, POST 를 이 PC 에서만 받는지"""
import os

import server
from app.errors import Validation
from app.services import manager_panel, manager_task_action
from tests.test_decision_answer import Fixture, task

FAKE_MANAGER = r'''
import json, os, sys
here = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(here, "calls.jsonl"), "a", encoding="utf-8") as handle:
    handle.write(json.dumps(sys.argv[1:], ensure_ascii=False) + "\n")
path = os.path.join(here, "tasks.json")
with open(path, encoding="utf-8") as handle:
    tasks = json.load(handle)
by_id = {row["id"]: row for row in tasks}
args = sys.argv[1:]
if args[:2] == ["task", "show"]:
    print(json.dumps(by_id.get(int(args[2])), ensure_ascii=False))
    sys.exit(0)
row = by_id[int(args[2])]
if args[1] in ("done", "confirm"):
    row["status"] = "done"
elif args[1] == "invalid":
    row["status"] = "invalid"
elif args[1] == "update":
    row["priority"] = int(args[args.index("--priority") + 1])
with open(path, "w", encoding="utf-8") as handle:
    json.dump(tasks, handle, ensure_ascii=False)
'''


class Base(Fixture):
    def setUp(self):
        super().setUp()
        with open(os.path.join(self.home, "manager.py"), "w", encoding="utf-8") as handle:
            handle.write(FAKE_MANAGER)
        original = manager_panel.task_item
        manager_panel.task_item = lambda task_id, **_: {"id": task_id, **self.row(task_id)}
        self.addCleanup(setattr, manager_panel, "task_item", original)
        self.tasks([
            task(1, title="열린 결정"),
            task(2, ask_kind=None, status="todo", title="직접 할 일"),
            task(3, ask_kind="confirm", status="pending_confirm", title="확인 대기"),
            task(4, status="done", title="끝난 할일"),
        ])

    def row(self, task_id):
        import json

        with open(os.path.join(self.home, "tasks.json"), encoding="utf-8") as handle:
            return next(row for row in json.load(handle) if row["id"] == task_id)

    def changes(self):
        return [call for call in self.calls() if call[:2] != ["task", "show"]]


class DoneTest(Base):
    def test_confirm_uses_task_confirm(self):
        result = manager_task_action.done(3, home=self.home)
        self.assertEqual(self.changes(), [["task", "confirm", "3", f"사용자: {manager_task_action.DONE_TEXT}"]])
        self.assertEqual(result["task"]["status"], "done")

    def test_open_tasks_close_by_user(self):
        manager_task_action.done(1, home=self.home)
        manager_task_action.done(2, "  -x  다 했어 ", home=self.home)
        self.assertEqual(self.changes(), [
            ["task", "done", "1", f"--by-user={manager_task_action.DONE_TEXT}"],
            ["task", "done", "2", "--by-user=-x 다 했어"],
        ])

    def test_never_wakes_manager(self):
        for task_id in (1, 2, 3):
            manager_task_action.done(task_id, home=self.home)
        self.assertFalse([call for call in self.calls() if call[0] in ("task-ui", "answer-ui")])

    def test_closed_is_refused_before_writing(self):
        for action in (lambda: manager_task_action.done(4, home=self.home),
                       lambda: manager_task_action.remove(4, home=self.home),
                       lambda: manager_task_action.set_priority(4, 3, home=self.home)):
            with self.assertRaises(Validation):
                action()
        self.assertEqual(self.changes(), [])


class RemoveAndPriorityTest(Base):
    def test_remove_marks_invalid(self):
        manager_task_action.remove(1, home=self.home)
        self.assertEqual(self.changes(), [["task", "invalid", "1", manager_task_action.REMOVE_TEXT]])
        self.assertEqual(self.row(1)["status"], "invalid")

    def test_priority(self):
        result = manager_task_action.set_priority(3, "4", home=self.home)
        self.assertEqual(self.changes(), [["task", "update", "3", "--priority", "4"]])
        self.assertEqual(result["task"]["priority"], 4)

    def test_bad_priority_refused_before_calling(self):
        for value in (None, "abc", 0, 10):
            with self.subTest(value=value):
                with self.assertRaises(Validation):
                    manager_task_action.set_priority(1, value, home=self.home)
        self.assertEqual(self.calls(), [])


class RouteTest(Base):
    def setUp(self):
        super().setUp()
        os.environ["WORK_DASHBOARD_MANAGER_HOME"] = self.home
        self.addCleanup(os.environ.pop, "WORK_DASHBOARD_MANAGER_HOME", None)

    def test_routes(self):
        route = lambda body: server.route(self.con, "POST", "/api/manager-task-action", {}, body)
        self.assertEqual(route({"id": 1, "action": "priority", "priority": 3})["task"]["priority"], 3)
        self.assertEqual(route({"id": 3, "action": "done"})["task"]["status"], "done")
        self.assertEqual(route({"id": 2, "action": "remove"})["task"]["status"], "invalid")
        for bad in ({"action": "done"}, {"id": 1, "action": "feedback"}):
            with self.subTest(body=bad):
                with self.assertRaises(Validation):
                    route(bad)

    def test_only_from_this_pc(self):
        with self.assertRaises(Validation):
            server.guard_origin("POST", "/api/manager-task-action", "192.168.0.7")
        server.guard_origin("POST", "/api/manager-task-action", "127.0.0.1")

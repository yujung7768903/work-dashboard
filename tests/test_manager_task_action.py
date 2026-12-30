"""할일 바로 처리 — 완료·삭제·우선순위가 매니저를 부르지 않고 대시보드 DB 만 바꾸는지,
닫힌 할일·잘못된 우선순위를 막는지, POST 를 이 PC 에서만 받는지"""
import server
from app.errors import Validation
from app.manager import manager_task_action
from app.tasks import manage
from tests.test_decision_answer import Fixture, task


class Base(Fixture):
    def setUp(self):
        super().setUp()
        self.tasks([
            task(1, title="열린 결정"),
            task(2, ask_kind=None, status="todo", title="직접 할 일"),
            task(3, ask_kind="confirm", status="pending_confirm", title="확인 대기"),
            task(4, status="done", title="끝난 할일"),
        ])
        self.addCleanup(lambda: self.assertEqual(self.calls(), []))


class DoneTest(Base):
    def test_every_open_task_closes_with_the_users_word(self):
        self.assertEqual(manager_task_action.done(self.con, 3)["task"]["id"], 3)
        manager_task_action.done(self.con, 1)
        manager_task_action.done(self.con, 2, "  -x  다 했어 ")
        self.assertEqual([self.status(i) for i in (1, 2, 3)], ["done"] * 3)
        self.assertEqual(manage.get(self.con, 2)["reason"], "사용자 확인: -x 다 했어")
        self.assertEqual(manage.get(self.con, 3)["answer"], manager_task_action.DONE_TEXT)

    def test_closed_is_refused(self):
        for action in (lambda: manager_task_action.done(self.con, 4),
                       lambda: manager_task_action.remove(self.con, 4),
                       lambda: manager_task_action.set_priority(self.con, 4, 3)):
            with self.assertRaises(Validation):
                action()
        self.assertEqual(manage.get(self.con, 4)["priority"], 1)


class RemoveAndPriorityTest(Base):
    def test_remove_marks_invalid_and_cancels_the_question(self):
        manager_task_action.remove(self.con, 1)
        row = manage.get(self.con, 1)
        self.assertEqual((row["status"], row["ask_status"], row["reason"]),
                         ("invalid", "cancelled", manager_task_action.REMOVE_TEXT))

    def test_priority(self):
        self.assertEqual(manager_task_action.set_priority(self.con, 3, "4")["task"]["priority"], 4)

    def test_bad_priority_refused(self):
        for value in (None, "abc", 0, 5):
            with self.subTest(value=value), self.assertRaises(Validation):
                manager_task_action.set_priority(self.con, 1, value)


class RouteTest(Base):
    def test_routes(self):
        route = lambda body: server.route(self.con, "POST", "/api/manager-task-action", {}, body)  # noqa: E731
        self.assertEqual(route({"id": 1, "action": "priority", "priority": 3})["task"]["priority"], 3)
        route({"id": 3, "action": "done"})
        route({"id": 2, "action": "remove"})
        self.assertEqual((self.status(3), self.status(2)), ("done", "invalid"))
        for bad in ({"action": "done"}, {"id": 1, "action": "feedback"}):
            with self.subTest(body=bad), self.assertRaises(Validation):
                route(bad)

    def test_only_from_this_pc(self):
        with self.assertRaises(Validation):
            server.guard_origin("POST", "/api/manager-task-action", "192.168.0.7")
        server.guard_origin("POST", "/api/manager-task-action", "127.0.0.1")

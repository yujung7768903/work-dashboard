"""직접 할 일·확인 대기 응답 — 매니저에는 전달(relay-state·task-ui)만 맡기는지, 할일에 붙은 것을 고르는 규칙,
task-ui 를 셸 없이 리스트 인자로 뒤에서 돌리는지, 고칠 수 있는 입력 오류를 먼저 막는지, POST 를 이 PC 에서만 받는지.
가짜 manager.py 는 결정 답하기 테스트의 것을 쓴다 — 받은 argv 를 그대로 적어 둔다"""
import os
import unittest
import tempfile

import server
from app.errors import Conflict, Validation
from app.manager import decision_answer, task_report
from app.tasks import manage
from tests.test_decision_answer import Fixture, task


def action(task_id, **fields):
    """사용자 조치를 기다리는 할일 — 확인 질문이 열려 있다"""
    fields = {"ask_kind": "confirm", "status": "pending_confirm", **fields}
    return task(task_id, title=f"직접 할 일 {task_id}", **fields)


class ForTodoTest(Fixture):
    def test_reports_ride_with_decisions_in_one_relay_call(self):
        self.tasks([
            task(1, session_id="mine"),
            action(2, session_id="mine", priority=1),
            action(3, session_id="mine", priority=3),
            action(4, session_id="mine", reason="끝냄"),
            # 질문 없는 할일은 올리지 않는다
            action(12, session_id="mine", status="todo", ask_kind=None),
            # 화면에서 알려 닫힌 것은 최근 순으로 뒤에
            action(5, session_id="mine", status="done", answer="했어", answer_via="ui:done",
                   answered_at="2026-11-17T10:00:00"),
            task(6, session_id="mine", status="done", answer="좋아", answer_via="ui:confirm",
                 answered_at="2026-11-17T11:00:00"),
            # 화면을 거치지 않고 닫힌 직접 할 일·무효는 올리지 않는다
            action(7, session_id="mine", status="done"),
            action(8, session_id="mine", status="invalid"),
            # 다른 할일로 옮겨 간 세션·연결 세션 없는 것은 이 할일 몫이 아니다
            action(9, session_id="moved"),
            action(10, session_id=""),
        ])
        found = decision_answer.for_todo(self.con, self.todo["id"], home=self.home)
        self.assertEqual([item["id"] for item in found["items"]], [1], "결정 칸은 그대로 — 화면에서 확인한 결정은 빠진다")
        self.assertEqual([item["id"] for item in found["reports"]], [3, 2, 4, 6, 5])
        kinds = {item["id"]: item["report_kind"] for item in found["reports"]}
        self.assertEqual(kinds, {3: "confirm", 2: "confirm", 4: "confirm", 6: "confirm", 5: "action"})
        self.assertNotIn("hold_until", found["reports"][0])
        [call] = self.calls()
        self.assertEqual((call[0], sorted(call[1:])), ("relay-state", ["1", "2", "3", "4", "5", "6"]))

    def test_reopened_by_fix_leaves_reports(self):
        self.tasks([action(11, session_id="mine", status="doing", answer="표 하나 더", answer_via="ui:fix")])
        self.assertEqual(decision_answer.for_todo(self.con, self.todo["id"], home=self.home)["reports"], [])

    def test_without_manager(self):
        found = decision_answer.for_todo(self.con, self.todo["id"], home=tempfile.mkdtemp())
        self.assertEqual(found["reports"], [])


class ManagerDownTest(Fixture):
    def test_done_needs_no_manager(self):
        self.tasks([action(1)])
        self.assertEqual(task_report.start(self.con, 1, done=True, home=tempfile.mkdtemp())["status"], "done")
        self.assertEqual(self.calls(), [])

    def test_questions_stay_visible_when_relay_state_fails(self):
        self.tasks([task(1, session_id="mine")])
        with open(os.path.join(self.home, "manager.py"), "w", encoding="utf-8") as handle:
            handle.write("raise SystemExit(2)")
        [item] = decision_answer.for_todo(self.con, self.todo["id"], home=self.home)["items"]
        self.assertEqual((item["id"], item["answer_state"]), (1, "unanswered"))


class StartTest(Fixture):
    def test_args_go_as_a_list_and_feedback_arrives_untouched(self):
        self.tasks([action(21), action(22)])
        feedback = "--done; $(touch /tmp/pwned-report) `id` && echo '끝'\n둘째 줄"
        started = task_report.start(self.con, 21, False, feedback, home=self.home)
        self.assertTrue(started["job"]["running"])
        self.assertEqual(started["report_kind"], "confirm")
        self.wait_job(21)
        self.assertEqual(self.calls()[-1], ["task-ui", "21", f"--feedback={feedback.strip()}"])
        self.assertFalse(os.path.exists("/tmp/pwned-report"))
        # 확인은 task-ui 없이 DB 만 → 매니저 안 깨움, 뒤에서 도는 job 없음
        closed = task_report.start(self.con, 22, True, "  ", home=self.home)
        self.assertIsNone(closed["job"])
        self.assertEqual(self.status(22), "done")
        task_report.start(self.con, 21, True, "다 했어", home=self.home)
        self.assertEqual(manage.get(self.con, 21)["reason"], "사용자 확인: 다 했어")
        self.assertEqual(len(self.relays()), 1)

    def test_parked_exit_is_not_an_error(self):
        self.tasks([action(23)])
        self.answer({"id": 23, "exit": 5, "answer_state": "parked"})
        task_report.start(self.con, 23, False, "진행 중", home=self.home)
        self.assertEqual((self.wait_job(23)["exit"], self.wait_job(23)["error"]), (5, None))
        self.answer({"id": 23, "exit": 2, "error": "할일 23 은 이미 닫혔다(done)"})
        task_report.start(self.con, 23, False, "진행 중", home=self.home)
        self.assertEqual(self.wait_job(23)["error"], "할일 23 은 이미 닫혔다(done)")
        self.assertEqual(task_report.show(self.con, 23, home=self.home)["job"]["exit"], 2)

    def test_input_errors_are_caught_before_running(self):
        self.tasks([action(31), task(32), action(33, status="done"), action(34, status="invalid"),
                    action(35, status="todo", ask_kind=None)])
        for task_id, done, feedback in ((31, False, "  "), (32, True, None), (33, True, None), (34, False, "글"), (35, False, "글")):
            with self.subTest(task_id=task_id):
                with self.assertRaises(Validation):
                    task_report.start(self.con, task_id, done, feedback, home=self.home)
        self.assertEqual([call for call in self.calls() if call[0] == "task-ui"], [])

    def test_second_report_while_delivering_conflicts(self):
        self.tasks([action(41)])

        class Slow:
            returncode = 0

            def communicate(self, timeout=None):
                import time
                time.sleep(0.3)
                return "{}", ""

        task_report.start(self.con, 41, False, "먼저", home=self.home, popen=lambda *args, **kwargs: Slow())
        with self.assertRaises(Conflict):
            task_report.start(self.con, 41, False, "또", home=self.home)
        self.wait_job(41)


class RouteTest(Fixture):
    def setUp(self):
        super().setUp()
        os.environ["WORK_DASHBOARD_MANAGER_HOME"] = self.home
        self.addCleanup(os.environ.pop, "WORK_DASHBOARD_MANAGER_HOME", None)

    def test_routes(self):
        self.tasks([action(51, session_id="mine")])
        found = server.route(self.con, "GET", "/api/decisions", {"todo_id": [str(self.todo["id"])]}, None)
        self.assertEqual([item["id"] for item in found["reports"]], [51])
        self.assertEqual(server.route(self.con, "GET", "/api/task-reports/51", {}, None)["id"], 51)
        with self.assertRaises(Validation):
            server.route(self.con, "GET", "/api/task-reports", {}, None)
        started = server.route(self.con, "POST", "/api/task-report", {}, {"id": 51, "feedback": "절반"})
        self.assertTrue(started["job"]["running"])
        self.wait_job(51)
        self.assertEqual(self.calls()[-1], ["task-ui", "51", "--feedback=절반"])
        with self.assertRaises(Validation):
            server.route(self.con, "POST", "/api/task-report", {}, {"done": True})

    def test_report_only_from_this_pc(self):
        # 완료·확인은 매니저 할일을 닫고 원 세션에 글을 넣는다 — --lan 화면에서 남이 하지 못하게
        with self.assertRaises(Validation):
            server.guard_origin("POST", "/api/task-report", "192.168.0.7")
        server.guard_origin("POST", "/api/task-report", "127.0.0.1")


class ReportKindTest(unittest.TestCase):
    def test_user_action_ask_answers_with_done_and_progress(self):
        row = {"status": "pending_confirm", "ask_kind": "action"}
        self.assertEqual(task_report.report_kind(row), task_report.KIND_ACTION)
        self.assertEqual(task_report.report_kind({**row, "ask_kind": "confirm"}), task_report.KIND_CONFIRM)

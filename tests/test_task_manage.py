"""할일 관리 명령 — 출처 있는 등록, 같은 일의 재요청 덧붙이기, 질문 남기기, 완료·확인·수정·답, 외부 조건, 상위 올리기.
CLI(dash.main)로 불러 저장된 줄(manager_tasks)을 본다"""
import contextlib
import io
import json
import os
import unittest
from unittest import mock

import dash
from app.db import connect
from app.errors import NotFound, Validation
from app.linking import linker
from app.ranking import background, contexts
from app.repositories import sessions as session_repo
from app.repositories import todos as todo_repo
from app.tasks import manage
from tests.support import temp_db_path

SID = "11111111-2222-3333-4444-555555555555"
REF = "https://teams.example/message/2"


def verdict(action, target=None, confidence=0.9):
    return {"action": action, "target": target, "kind": "none", "confidence": confidence, "reason": "같은 요청",
            "similar": [], "similar_confidence": 0.0}


class ManageCase(unittest.TestCase):
    def setUp(self):
        self.path = temp_db_path()
        self.con = connect(self.path)
        self.addCleanup(self.con.close)
        env = mock.patch.dict(os.environ, {"WORK_DASHBOARD_DB": self.path})
        env.start()
        self.addCleanup(env.stop)

    def cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = dash.main(["task", *map(str, argv)])
            except SystemExit as stop:
                code = stop.code
        return code, out.getvalue().strip(), err.getvalue().strip()

    def ok(self, *argv):
        code, out, err = self.cli(*argv)
        self.assertEqual(code, 0, err)
        return out

    def add(self, title, *flags):
        return json.loads(self.ok("add", "--title", title, "--no-link", "--json", *flags))["todo_id"]

    def row(self, todo_id):
        return manage.get(self.con, todo_id)

    def bodies(self, todo_id):
        return [line["body"] for line in contexts.for_todo(self.con, todo_id)]


class RegisterTest(ManageCase):
    def test_source_and_due_are_kept(self):
        todo_id = self.add("최종평가 입력", "--todo", "--source", "teams", "--ref", REF, "--due", "2026-12-30", "--due-unsure",
                           "--official", "official", "--detail", "평가 입력 요청", "--input", "https://example.com/guide")
        row = self.row(todo_id)
        self.assertEqual((row["source"], row["source_ref"], row["due_at"], row["due_unsure"], row["official"], row["origin"]),
                         ("teams", REF, "2026-12-30", "1", "official", "manager"))
        self.assertTrue(row["validated_at"])
        self.assertEqual(self.bodies(todo_id), ["평가 입력 요청"])
        self.assertEqual([r[0] for r in self.con.execute("SELECT dst_id FROM edges WHERE relation='evidence' AND src_id=?",
                                                         (str(todo_id),))], ["site:https://example.com/guide"])

    def test_bad_values_leave_nothing(self):
        for flags in (("--due", "내일"), ("--priority", "5"), ("--open", "/없는/경로"), ("--input", "mailto:a@b.c"),
                      ("--recommend", "A", "--ask", "decision")):
            with self.subTest(flags=flags):
                self.assertNotEqual(self.cli("add", "--title", "x", "--no-link", "--todo", *flags)[0], 0)
        self.assertEqual(self.con.execute("SELECT COUNT(*) FROM todos").fetchone()[0], 0)

    def test_ranks_in_background_unless_priority_given(self):
        with mock.patch.object(background, "start") as start:
            first = self.add("a", "--todo")
            self.add("b", "--todo", "--priority", "3")
            self.ok("update", first, "--title", "바뀐 제목")
            self.ok("update", first, "--official", "personal")
        self.assertEqual([call.args[1] for call in start.call_args_list], [first, first])


class UnattendedTest(ManageCase):
    def setUp(self):
        super().setUp()
        self.old = self.add("최종평가 입력", "--todo", "--source", "teams", "--ref", "https://teams.example/message/1",
                            "--due", "2026-12-26")

    def again(self, judged, ref=REF):
        with mock.patch.object(linker, "ask", return_value=judged):
            return json.loads(self.ok("add", "--title", "최종평가 오늘까지", "--detail", "오늘까지 입력해 주세요", "--no-link",
                                      "--unattended", "--json", "--source", "teams", "--ref", ref, "--due", "2026-12-28"))

    def count(self):
        return self.con.execute("SELECT COUNT(*) FROM todos").fetchone()[0]

    def test_sure_same_request_joins_the_open_todo(self):
        self.con.execute("UPDATE todos SET mgr_notified_at='2000-01-01T00:00:00', mgr_updated_at='2000-01-01T00:00:00'")
        self.con.commit()
        out = self.again(verdict("same", self.old))
        self.assertEqual((out["outcome"], out["todo_id"], self.count()), ("merged", self.old, 1))
        row = self.row(self.old)
        self.assertEqual((row["due_at"], row["title"]), ("2026-12-28", "최종평가 입력"))
        self.assertGreater(row["updated_at"], row["notified_at"])
        self.assertEqual(self.bodies(self.old), [f"다시 요청받음: 오늘까지 입력해 주세요 (출처: {REF})"])
        self.again(verdict("same", self.old))  # 같은 메시지를 다시 읽음
        self.assertEqual(len(self.bodies(self.old)), 1)

    def test_similar_ref_and_new_due_are_not_dropped(self):
        for ref, due in (("PFD-123", "2027-01-10"), ("PFD-1", "2027-01-03"), ("PFD-1", "2027-01-02")):
            manage.append_request(self.con, self.old, "빨리", {"source_ref": ref, "due_at": due})
            self.assertEqual(self.row(self.old)["due_at"], due)
        again = [body for body in self.bodies(self.old) if body.startswith(manage.AGAIN_PREFIX)]
        self.assertEqual(again, ["다시 요청받음: 빨리 (출처: PFD-123)", "다시 요청받음: 빨리 (출처: PFD-1)"])

    def test_doubt_registers_and_proposes_merge(self):
        out = self.again(verdict("same", self.old, 0.5))
        self.assertEqual((out["outcome"], self.count()), ("created", 2))
        self.assertEqual(out["applied"], [f"#{self.old} 와 합치기 제안"])

    def test_request_is_never_lost(self):
        manage.close(self.con, self.old, "done", "끝")
        failed = {"action": None, "confidence": 0.0, "reason": "모델 호출 실패"}
        for number, judged in enumerate((verdict("same", self.old), verdict("chat"), failed)):
            with self.subTest(judged=judged):
                self.assertEqual(self.again(judged, f"{REF}{number}")["outcome"], "created")


class AskTest(ManageCase):
    CHOICES = ("--option", "A|고친다", "--option", "B|둔다|이유", "--recommend", "b")

    def hold(self):
        todo_id = todo_repo.create(self.con, "맡은 일")["id"]
        session_repo.register(self.con, SID, cwd="/tmp")
        session_repo.link_todo(self.con, SID, todo_id)
        return todo_id

    def ask(self, title, *flags):
        return json.loads(self.ok("add", "--title", title, "--session", SID, "--json", *flags))["todo_id"]

    def test_no_model_call_and_question_goes_to_the_held_todo(self):
        held = self.hold()
        with mock.patch.object(linker, "ask", side_effect=AssertionError("판정하지 않음")):
            self.assertEqual(self.ask("락 방식", "--ask", "decision", "--detail", "배경", *self.CHOICES), held)
            self.assertEqual(self.ask("락 방식", "--ask", "decision", "--detail", "바뀜"), held)
        row = self.row(held)
        self.assertEqual((row["status"], row["recommend"], [o["label"] for o in row["options"]]),
                         ("pending_decision", "B", ["고친다", "둔다"]))
        self.assertIn("바뀜", row["detail"])
        self.assertEqual(self.con.execute("SELECT COUNT(*) FROM todo_asks").fetchone()[0], 1)

    def test_without_held_todo_the_question_is_its_own_row(self):
        todo_id = self.ask("그냥 결정", "--ask", "decision", *self.CHOICES)
        self.ok("answer", todo_id, "그렇게", "--choice", "A")
        row = self.row(todo_id)
        self.assertEqual((row["status"], row["answer"], row["answer_choice"]), ("done", "그렇게", "A"))
        self.ok("answer", todo_id, "다시", "--choice", "B")
        self.assertEqual((self.row(todo_id)["answer"], self.row(todo_id)["answer_choice"]), ("다시", "B"))

    def test_finished_held_todo_does_not_swallow_the_question(self):
        held = self.hold()
        manage.close(self.con, held, "done", "끝")
        self.assertNotEqual(self.ask("남은 결정", "--ask", "decision", *self.CHOICES), held)

    def test_edit_open_question(self):
        todo_id = self.ask("A냐 B냐", "--ask", "decision", *self.CHOICES)
        self.ok("update", todo_id, "--detail", "새 배경")
        row = self.row(todo_id)
        self.assertEqual((row["detail"], len(row["options"]), row["validated_at"]), ("새 배경", 2, None))

    def test_screen_wait_closes_without_user(self):
        todo_id = self.ask("로그인", "--ask", "action", "--blocked", "permission", "--await-screen", "목록이 보임",
                           "--await-until", "2099-01-01T00:00:00")
        self.ok("screen-ok", todo_id, "목록 보임")
        self.assertEqual((self.row(todo_id)["status"], self.row(todo_id)["await_result"]), ("done", "auto"))
        self.assertNotEqual(self.cli("screen-ok", todo_id)[0], 0)


class CloseTest(ManageCase):
    def test_report_waits_for_the_user_then_closes(self):
        todo_id = self.add("보고서", "--todo")
        self.con.execute("UPDATE todos SET mgr_notified_at='2000-01-01T00:00:00' WHERE id=?", (todo_id,))
        self.con.commit()
        self.ok("done", todo_id, "올림", "--open", "https://example.com/r")
        row = self.row(todo_id)
        self.assertEqual((row["status"], row["reason"], row["open_target"], row["notified_at"]),
                         ("pending_confirm", "올림", "https://example.com/r", None))
        self.ok("reopen", todo_id, "표 추가")
        self.assertEqual((self.row(todo_id)["status"], self.row(todo_id)["answer"]), ("doing", "사용자 수정 요청: 표 추가"))
        self.ok("done", todo_id, "표 넣음")
        self.ok("confirm", todo_id, "좋아")
        self.assertEqual((self.row(todo_id)["status"], self.row(todo_id)["reason"]), ("done", "표 넣음 / 사용자 확인: 좋아"))

    def test_words_that_look_like_flags(self):
        todo_id = self.add("일", "--todo")
        self.ok("done", todo_id, "--by-user=-x 다 했어")
        self.assertEqual(self.row(todo_id)["reason"], "사용자 확인: -x 다 했어")

    def test_needs_grounds(self):
        todo_id = self.add("일", "--todo")
        for argv in (("confirm", todo_id), ("reopen", todo_id), ("invalid", todo_id), ("done", todo_id, "--by-user="),
                     ("done", todo_id, "--verified"), ("answer", todo_id, "답")):
            with self.subTest(argv=argv):
                self.assertNotEqual(self.cli(*argv)[0], 0)
        self.assertEqual(self.row(todo_id)["status"], "todo")
        with self.assertRaises(NotFound):
            manage.get(self.con, 999)

    def test_last_child_raises_parent_for_confirmation(self):
        parent = self.add("상위", "--todo")
        children = [self.add(name, "--todo", "--parent", parent) for name in ("하나", "둘")]
        self.ok("done", children[0], "--by-user", "했어")
        self.assertEqual(self.row(parent)["status"], "todo")
        self.ok("invalid", children[1], "필요 없음")
        self.assertEqual((self.row(parent)["status"], self.row(parent)["reason"]), ("pending_confirm", "하위 2개 모두 완료"))
        self.assertEqual(json.loads(self.ok("rollup", "--apply", "--json")), [])

    def test_screen_report_counts_as_told(self):
        todo_id = self.ok("add", "--title", "로그인", "--no-link", "--ask", "action", "--json")
        todo_id = json.loads(todo_id)["todo_id"]
        self.ok("report", todo_id, "하는 중", "--via", "ui:progress")
        row = self.row(todo_id)
        self.assertEqual((row["status"], row["notified_at"]), ("pending_confirm", row["updated_at"]))
        self.ok("report", todo_id, "했어", "--via", "ui:done")
        self.assertEqual(self.row(todo_id)["status"], "done")


class ConditionTest(ManageCase):
    def test_prereq_and_unblock(self):
        todo_id = self.add("공지", "--todo", "--prereq", "배포 끝남")
        self.assertEqual((self.row(todo_id)["blocked"], self.bodies(todo_id)), ("external", ["[조건] 배포 끝남"]))
        self.assertIn("외부 조건 대기", self.ok("list", "--active"))
        self.ok("unblock", todo_id, "배포 확인")
        self.assertIsNone(self.row(todo_id)["blocked"])
        self.assertNotEqual(self.cli("unblock", todo_id)[0], 0)

    def test_plan_approval(self):
        todo_id = self.add("로그 정리", "--todo")
        self.ok("propose", todo_id, "크론으로 지움")
        self.assertEqual((self.row(todo_id)["plan"], self.row(todo_id)["plan_status"]), ("크론으로 지움", "proposed"))
        self.ok("reject", todo_id, "보관 필요")
        self.assertEqual((self.row(todo_id)["plan_status"], self.row(todo_id)["reason"]), ("rejected", "보관 필요"))
        self.ok("approve", todo_id)
        self.assertEqual(self.row(todo_id)["plan_status"], "approved")

    def test_quiet_and_owner_changes_do_not_renotify(self):
        todo_id = self.add("일", "--todo")
        self.con.execute("UPDATE todos SET mgr_updated_at='2000-01-01T00:00:00' WHERE id=?", (todo_id,))
        self.con.commit()
        self.ok("update", todo_id, "--session", SID)
        self.ok("update", todo_id, "--reason", "확인만", "--quiet")
        self.ok("update", todo_id, "--note", "메모")
        self.assertEqual(self.row(todo_id)["updated_at"], "2000-01-01T00:00:00")
        self.ok("update", todo_id, "--due", "2026-12-31")
        self.assertGreater(self.row(todo_id)["updated_at"], "2000-01-01T00:00:00")


class RejectedWritesNothingTest(ManageCase):
    def test_add(self):
        before = self.con.execute("SELECT COUNT(*) FROM todos").fetchone()[0]
        for flags in (("--no-link", "--prereq", " "), ("--session", "nosuch"), ("--no-link", "--due", "2027-02-31")):
            self.assertNotEqual(self.cli("add", "--todo", "--title", "x", *flags)[0], 0, flags)
        self.assertEqual(self.con.execute("SELECT COUNT(*) FROM todos").fetchone()[0], before)

    def test_update(self):
        todo_id = self.add("결정", "--ask", "decision", "--detail", "원래", "--option", "A|가", "--option", "B|나")
        before, note = self.row(todo_id), todo_repo.get(self.con, todo_id)["note"]
        for flags in (("--note", "X", "--priority", "9"), ("--detail", "바뀜", "--parent", todo_id),
                      ("--detail", "바뀜", "--parent", "999"), ("--note", "X", "--prereq", ""),
                      ("--detail", "바뀜", "--title", " "),
                      ("--note", "X", "--option", "A|하나뿐")):
            self.assertNotEqual(self.cli("update", todo_id, *flags)[0], 0, flags)
        self.assertEqual((self.row(todo_id), todo_repo.get(self.con, todo_id)["note"]), (before, note))

    def test_decision_state_needs_saved_choices(self):
        before = self.con.execute("SELECT COUNT(*) FROM todos").fetchone()[0]
        for flags in ((), ("--detail", "A) 가 B) 나"), ("--option", "A|가")):
            code, _, err = self.cli("add", "--title", "결정", "--no-link", "--ask", "decision", *flags)
            self.assertNotEqual(code, 0, flags)
            self.assertIn("2개 이상", err)
        self.assertEqual(self.con.execute("SELECT COUNT(*) FROM todos").fetchone()[0], before)

    def test_held_todo_keeps_its_state_when_choices_are_missing(self):
        session_repo.register(self.con, SID, cwd="/tmp")
        held = self.add("하던 일", "--todo")
        session_repo.link_todo(self.con, SID, held)
        before = self.row(held)["status"]
        self.assertNotEqual(self.cli("add", "--title", "결정", "--session", SID, "--ask", "decision")[0], 0)
        self.assertEqual(self.row(held)["status"], before)
        self.assertEqual(self.con.execute("SELECT COUNT(*) FROM todo_asks").fetchone()[0], 0)
        self.assertEqual(self.con.execute("SELECT COUNT(*) FROM todos").fetchone()[0], 1)

    def test_permission_state_only_when_the_user_can_unblock(self):
        for title, blocked in (("레포 404", None), ("403 원인 조사 중", None), ("콘솔 재로그인 필요", "permission"),
                               ("S3 403", "permission"), ("404, access denied", "permission")):
            asked = self.add(title, "--ask", "action", "--blocked", "permission")
            plain = self.add(title + " 할일", "--todo", "--blocked", "permission")
            moved = self.add(title + " 변경", "--todo")
            self.ok("update", moved, "--blocked", "permission")
            for todo_id in (asked, plain, moved):
                self.assertEqual(self.row(todo_id)["blocked"], blocked, title)

    def test_unknown_choice(self):
        todo_id = self.add("결정", "--ask", "decision", "--option", "A|가", "--option", "B|나")
        self.assertNotEqual(self.cli("answer", todo_id, "Z 로", "--choice", "Z")[0], 0)
        self.assertEqual(self.row(todo_id)["status"], "pending_decision")


if __name__ == "__main__":
    unittest.main()

"""할일 통합 뒤(meta unified_todos) — 매니저 탭·할일 상세가 대시보드 todos(뷰 manager_tasks)를 읽고,
세부 할일 질문을 할일 경로 제목으로 보이며, 후보 할일은 기다리는 할일을 빼고 고른다"""
import tempfile
import unittest
from datetime import datetime, timezone
from unittest import mock

from app.constants import EDGE_CONFIRMED, NODE_TODO, REL_PRECEDES
from app import progress
from app.db import UNIFIED_FLAG, meta_set
from app.repositories import graph as graph_repo
from app.repositories import sessions as session_repo
from app.repositories import todos as todo_repo
from app.manager import ask_titles, decision_answer, manager_links, manager_panel
from app.ranking import candidates
from tests.support import temp_db

NOW = datetime(2026, 11, 18, 12, 0, tzinfo=timezone.utc)
STAMP = "2026-11-18T10:00:00"


class Fixture(unittest.TestCase):
    def setUp(self):
        self.con = temp_db()
        meta_set(self.con, UNIFIED_FLAG)
        # 매니저 DB 가 없는 매니저 레포 — 통합 뒤에는 읽지 않아야 한다
        self.home = tempfile.mkdtemp()

    def todo(self, title, priority=None, status="todo", **mgr):
        row = todo_repo.create(self.con, title)
        sets = {"status": status, "priority": priority}
        for key, value in mgr.items():
            sets[key if key in ("role", "parent_id", "completed_at") else f"mgr_{key}"] = value
        if mgr:
            sets.setdefault("mgr_created_at", STAMP)
            sets.setdefault("mgr_updated_at", STAMP)
        assignments = ", ".join(f"{key}=?" for key in sets)
        self.con.execute(f"UPDATE todos SET {assignments} WHERE id=?", (*sets.values(), row["id"]))
        self.con.commit()
        return row["id"]

    def ask(self, task_id, title, kind="decision"):
        """할일 항목에 질문 → 할일 id"""
        item = progress.question_item(self.con, task_id, title)
        progress.open_ask(self.con, task_id, kind, title, item_id=item,
                          options=[{"label": "A"}, {"label": "B"}] if kind == "decision" else None)
        return task_id


class UnifiedPanelTest(Fixture):
    def test_manager_tab_reads_dashboard_view_not_manager_db(self):
        decision = self.ask(self.todo("락 방식", 3), "락 방식 고르기")
        blocked = self.ask(self.todo("로그인", 2, blocked="permission", session_id="s-perm"), "로그인해 주기", "confirm")
        confirm = self.ask(self.todo("확인 대기", 2), "결과 확인", "confirm")
        ids = lambda items: [item["id"] for item in items]  # noqa: E731
        self.assertEqual(ids(manager_panel.decisions(NOW, manager_home=self.home, con=self.con)), [decision])
        # 권한 대기 목록은 매니저(권한대기 --json)가 고른다 — 그 할일 줄은 통합 테이블에서 읽는다
        waits = lambda _home: [{"source": "task", "task_id": blocked, "session_id": "s-perm"}]  # noqa: E731
        self.assertEqual(ids(manager_panel.permissions(NOW, manager_home=self.home, con=self.con, waits_fn=waits)),
                         [blocked])
        self.assertEqual(ids(manager_panel.confirms(NOW, manager_home=self.home, con=self.con)), [confirm])
        self.assertEqual(manager_panel.task_item(decision, NOW, manager_home=self.home, con=self.con)["state"], "decision")
        self.assertEqual(manager_links.permission_sessions(self.home, self.con), frozenset({"s-perm"}))

    def test_external_decision_shows_with_its_own_state(self):
        task = self.ask(self.todo("배포 공지", 2, blocked="external"), "공지 문구")
        [item] = manager_panel.decisions(NOW, manager_home=self.home, con=self.con)
        self.assertEqual((item["id"], item["state"]), (task, "external"))

    def test_without_flag_keeps_legacy_manager_db(self):
        con = temp_db()
        with self.assertRaises(FileNotFoundError):
            manager_panel.decisions(NOW, manager_home=self.home, con=con)
        self.assertFalse(manager_links.unified(con))
        self.assertFalse(manager_links.unified(None))

    def test_ask_decision_shows_task_path_title(self):
        task = self.todo("KT 락", 3)
        self.ask(task, "방식 결정")
        [item] = manager_panel.decisions(NOW, manager_home=self.home, con=self.con)
        self.assertEqual((item["title"], item["task_id"]), ("KT 락 › 결정·확인 › 방식 결정", task))
        self.assertNotIn("steps", item)


class AskTitlesTest(Fixture):
    def test_titles_drop_helper_session_numbers(self):
        task = self.todo("통합DB 사진 노출 원인 분석 (11-16 보조2·5·1)")
        b = self.ask(task, "필터를 풀면 안 보이는 원인 (보조4)")
        names = [ask_titles.plain(name) for name in ("보조2 | 외신 사진 비교", "M365 인증이 보조3 세션에 반영 안 됨",
                                                    "보조 세션 허용 목록에 progress 추가")]
        self.assertEqual(names, ["외신 사진 비교", "M365 인증이 보조 세션에 반영 안 됨", "보조 세션 허용 목록에 progress 추가"])
        self.assertEqual(ask_titles.plain("11-16 보조5 가 팀즈로 결론을 냄 — 보조1 이 확인"),
                         "11-16 보조가 팀즈로 결론을 냄 — 보조가 확인")
        item = ask_titles.with_task(self.con, {"id": b, "title": "통합DB 사진 노출 원인 분석"})
        self.assertEqual(item["title"],
                         "통합DB 사진 노출 원인 분석 › 결정·확인 › 필터를 풀면 안 보이는 원인 (보조4) — 필터를 풀면 안 보이는 원인")

    def test_plain_row_title_unchanged(self):
        task = self.todo("일")
        self.assertEqual(ask_titles.with_task(self.con, {"id": task, "title": "일"})["title"], "일")

    def test_todo_detail_collects_its_own_ask(self):
        task = self.todo("KT 락", 3)
        ask = self.ask(task, "방식 결정")
        with mock.patch.object(decision_answer, "_script"), \
                mock.patch.object(decision_answer, "_call", return_value={str(ask): {"answer_state": "unanswered"}}):
            payload = decision_answer.for_todo(self.con, task)
        [item] = payload["items"]
        self.assertEqual((item["id"], item["title"]), (ask, "KT 락 › 결정·확인 › 방식 결정"))
        self.assertNotIn("steps", payload)


class CandidatesTest(Fixture):
    def test_lists_ready_tasks_in_queue_order_and_counts_waiting(self):
        low = self.todo("낮음", 1)
        none = self.todo("우선순위 없음")
        top = self.todo("높음", 5, status="doing")
        mid = self.todo("중간", 3)
        extra = self.todo("중간 둘째", 3)
        self.todo("끝남", 9, status="done")
        # 기다리는 할일 — 결정 대기·확인 대기·권한 대기·외부 조건 대기·선행 남음(대시보드 연결)·열린 질문
        decision = self.ask(self.todo("결정 대기", 9), "고를 것")
        self.ask(self.todo("확인 대기", 9), "확인", "confirm")
        self.todo("권한 대기", 9, blocked="permission")
        external = self.todo("외부 조건 대기", 9, blocked="external")
        before = self.todo("앞 할일 아직", 0)
        preceded = self.todo("뒤 할일", 9)
        graph_repo.add_edge(self.con, (NODE_TODO, str(before)), (NODE_TODO, str(preceded)), REL_PRECEDES,
                            state=EDGE_CONFIRMED)
        stepped = self.todo("질문 대기", 9)
        step = self.ask(stepped, "고르기")
        result = candidates.snapshot(self.con)
        self.assertEqual([item["id"] for item in result["items"]], [top, mid, extra, low, none, before])
        self.assertEqual([item["level"] for item in result["items"]], [5, 3, 3, 1, 0, 0])
        self.assertEqual(result["waiting"], 6)
        self.assertEqual(result["items"][0]["priority_max"], 9)
        self.assertNotIn("category_name", result["items"][0])
        # 질문을 기다리는 할일·외부 조건 대기는 후보가 아니다
        progress.set_status(self.con, decision, "done")
        result = candidates.snapshot(self.con)
        ids = [item["id"] for item in result["items"]]
        self.assertNotIn(external, ids)
        self.assertNotIn(step, ids)
        # 할일 아닌 행(보조 세션 피드백 기록 role=feedback)은 후보·대기 어디에도 없다
        feedback = self.todo("피드백 기록", 9, role="feedback", parent_id=stepped)
        again = candidates.snapshot(self.con)
        self.assertNotIn(feedback, [item["id"] for item in again["items"]])
        self.assertEqual(again["waiting"], result["waiting"])
        self.assertEqual(ids[-3:], [low, none, before])

    def test_level_follows_deadline_and_queue_position(self):
        first = self.todo("먼저 등록", 2)
        second = self.todo("줄 앞으로", 2)
        overdue = self.todo("마감 지남", 1, due_at="2020-01-01")
        self.con.execute("UPDATE todos SET queue_pos=0 WHERE id=?", (second,))
        items = candidates.snapshot(self.con)["items"]
        self.assertEqual([(item["id"], item["level"]) for item in items], [(overdue, 4), (second, 2), (first, 2)])

    def test_task_worked_by_live_session_is_not_a_candidate(self):
        busy = self.todo("일하는 중", 5)
        helper_task = self.todo("보조가 일하는 중", 4)
        free = self.todo("비어 있음", 1)
        session_repo.register(self.con, "live", cwd="/tmp")
        session_repo.link_todo(self.con, "live", busy)
        session_repo.register(self.con, "helper", cwd="/tmp")
        session_repo.link_todo(self.con, "helper", helper_task)
        self.assertEqual([item["id"] for item in candidates.snapshot(self.con)["items"]], [free])

    def test_snapshot_part_carries_waiting(self):
        self.todo("하나", 1)
        section = manager_panel.snapshot("candidates", now=NOW, con=self.con)["candidates"]
        self.assertEqual((len(section["items"]), section["waiting"], section["error"]), (1, 0, None))
        self.assertEqual(candidates.snapshot(None), {"items": [], "waiting": 0})


if __name__ == "__main__":
    unittest.main()

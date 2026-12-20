"""할일 통합 뒤(meta unified_todos) — 매니저 탭·할일 상세가 대시보드 todos(뷰 manager_tasks)를 읽고,
세부 할일 질문 봉투(role='ask')를 할일 경로 제목으로 보이며, 후보 할일은 기다리는 할일을 빼고 고른다"""
import tempfile
import unittest
from datetime import datetime, timezone
from unittest import mock

from app.constants import EDGE_CONFIRMED, NODE_TODO, REL_PRECEDES
from app import progress
from app.db import ROLE_ASK, UNIFIED_FLAG, meta_set
from app.repositories import categories as category_repo
from app.repositories import graph as graph_repo
from app.repositories import sessions as session_repo
from app.repositories import todos as todo_repo
from app.services import candidates, decision_answer, manager_links, manager_panel, ask_titles
from tests.support import temp_db

NOW = datetime(2026, 11, 18, 12, 0, tzinfo=timezone.utc)
STAMP = "2026-11-18T10:00:00"


class Fixture(unittest.TestCase):
    def setUp(self):
        self.con = temp_db()
        meta_set(self.con, UNIFIED_FLAG)
        self.category = category_repo.list_all(self.con)[0]
        # 매니저 DB 가 없는 매니저 레포 — 통합 뒤에는 읽지 않아야 한다
        self.home = tempfile.mkdtemp()

    def todo(self, title, priority=None, status="todo", **mgr):
        row = todo_repo.create(self.con, title, category_id=self.category["id"])
        sets = {"status": status, "priority": priority}
        for key, value in mgr.items():
            sets[key if key in ("role", "parent_id", "completed_at")
                 else f"mgr_{key}"] = value
        if mgr and "kind" in mgr:
            sets.setdefault("mgr_created_at", STAMP)
            sets.setdefault("mgr_updated_at", STAMP)
        assignments = ", ".join(f"{key}=?" for key in sets)
        self.con.execute(f"UPDATE todos SET {assignments} WHERE id=?", (*sets.values(), row["id"]))
        self.con.commit()
        return row["id"]

    def ask(self, task_id, title, kind="decision", status="open"):
        """할일 항목에 질문 + 매니저 봉투 → 봉투 id"""
        item = progress.question_item(self.con, task_id, title)
        ask_id = progress.open_ask(self.con, item, "decision" if kind == "decision" else "confirm", title)
        return self._envelope(title, kind, status, ask_id)

    def _envelope(self, title, kind, status, ask_id):
        envelope = self.todo(title, role=ROLE_ASK, kind=kind, ask_id=ask_id)
        self.con.execute("UPDATE todos SET mgr_status=? WHERE id=?", (status, envelope))
        self.con.commit()
        return envelope


class UnifiedPanelTest(Fixture):
    def test_manager_tab_reads_dashboard_view_not_manager_db(self):
        decision = self.todo("락 방식", 3, kind="decision")
        self.con.execute("UPDATE todos SET mgr_status='open' WHERE id=?", (decision,))
        blocked = self.todo("로그인", 2, kind="action", blocked="permission", session_id="s-perm")
        self.con.execute("UPDATE todos SET mgr_status='open' WHERE id=?", (blocked,))
        prereq = self.todo("선행 남음", 2, kind="action", after_ids=str(decision))
        self.con.execute("UPDATE todos SET mgr_status='open' WHERE id=?", (prereq,))
        confirm = self.todo("확인 대기", 2, kind="action")
        self.con.execute("UPDATE todos SET mgr_status='confirm' WHERE id=?", (confirm,))
        self.con.commit()
        ids = lambda items: [item["id"] for item in items]  # noqa: E731
        self.assertEqual(ids(manager_panel.decisions(NOW, manager_home=self.home, con=self.con)), [decision])
        # 권한 대기 목록은 매니저(권한대기 --json)가 고른다 — 그 할일 줄은 통합 테이블에서 읽는다
        waits = lambda _home: [{"source": "task", "task_id": blocked, "session_id": "s-perm"}]  # noqa: E731
        self.assertEqual(ids(manager_panel.permissions(NOW, manager_home=self.home, con=self.con, waits_fn=waits)),
                         [blocked])
        self.assertEqual(ids(manager_panel.waits(NOW, manager_home=self.home, con=self.con)), [prereq])
        self.assertEqual(ids(manager_panel.confirms(NOW, manager_home=self.home, con=self.con)), [confirm])
        item = manager_panel.task_item(prereq, NOW, manager_home=self.home, con=self.con)
        self.assertEqual(item["prereqs"], [{"id": decision, "title": "락 방식", "status": "open", "finished": False}])
        self.assertEqual(manager_links.permission_sessions(self.home, self.con), frozenset({"s-perm"}))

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
        b = self.ask(task, "필터를 풀면 안 보이는 원인")
        names = [ask_titles.plain(name) for name in ("보조2 | 외신 사진 비교", "M365 인증이 보조3 세션에 반영 안 됨",
                                                    "보조 세션 허용 목록에 progress 추가")]
        self.assertEqual(names, ["외신 사진 비교", "M365 인증이 보조 세션에 반영 안 됨", "보조 세션 허용 목록에 progress 추가"])
        self.assertEqual(ask_titles.plain("11-16 보조5 가 팀즈로 결론을 냄 — 보조1 이 확인"),
                         "11-16 보조가 팀즈로 결론을 냄 — 보조가 확인")
        item = ask_titles.with_task(self.con, {"id": b, "title": "필터를 풀면 안 보이는 원인 (보조4)"})
        self.assertEqual(item["title"], "통합DB 사진 노출 원인 분석 › 결정·확인 › 필터를 풀면 안 보이는 원인")
        other = ask_titles.with_task(self.con, {"id": b, "title": "다른 질문"})
        self.assertTrue(other["title"].endswith("필터를 풀면 안 보이는 원인 — 다른 질문"))

    def test_plain_row_title_unchanged(self):
        task = self.todo("일")
        self.assertEqual(ask_titles.with_task(self.con, {"id": task, "title": "일"})["title"], "일")

    def test_todo_detail_collects_ask_envelopes(self):
        task = self.todo("KT 락", 3)
        ask = self.ask(task, "방식 결정")
        rows = [{"id": ask, "title": "방식 결정", "kind": "decision", "status": "open", "session_id": "elsewhere",
                 "options": [], "priority": 2, "created_at": STAMP}]
        with mock.patch.object(decision_answer, "_call", return_value=rows):
            payload = decision_answer.for_todo(self.con, task)
        [item] = payload["items"]
        self.assertEqual((item["id"], item["title"]), (ask, "KT 락 › 결정·확인 › 방식 결정"))
        self.assertNotIn("steps", payload)


class CandidatesTest(Fixture):
    def test_picks_top_three_ready_tasks_and_counts_waiting(self):
        low = self.todo("낮음", 1)
        none = self.todo("우선순위 없음")
        top = self.todo("높음", 5, status="doing")
        mid = self.todo("중간", 3)
        extra = self.todo("중간 둘째", 3)
        self.todo("끝남", 9, status="done")
        # 기다리는 할일 — 결정 대기·확인 대기·권한 대기·선행 남음(매니저)·선행 남음(대시보드 연결)·열린 질문
        decision = self.todo("결정 대기", 9, kind="decision")
        confirm = self.todo("확인 대기", 9, kind="action")
        blocked = self.todo("권한 대기", 9, kind="action", blocked="permission")
        after = self.todo("선행 대기", 9, kind="action", after_ids=str(decision))
        self.con.execute("UPDATE todos SET mgr_status='open' WHERE id IN (?,?,?)", (decision, blocked, after))
        self.con.execute("UPDATE todos SET mgr_status='confirm' WHERE id=?", (confirm,))
        before = self.todo("앞 할일 아직", 0)
        preceded = self.todo("뒤 할일", 9)
        graph_repo.add_edge(self.con, (NODE_TODO, str(before)), (NODE_TODO, str(preceded)), REL_PRECEDES,
                            state=EDGE_CONFIRMED)
        stepped = self.todo("질문 대기", 9)
        step = self.ask(stepped, "고르기")
        result = candidates.snapshot(self.con)
        self.assertEqual([item["id"] for item in result["items"]], [top, mid, extra])
        self.assertEqual(result["waiting"], 6)
        self.assertEqual(result["items"][0]["priority_max"], 9)
        self.assertEqual(result["items"][0]["category_name"], self.category["name"])
        # 봉투는 후보가 아니고, 끝난 선행은 막지 않는다
        self.con.execute("UPDATE todos SET mgr_status='done' WHERE id=?", (decision,))
        self.con.commit()
        result = candidates.snapshot(self.con, limit=20)
        ids = [item["id"] for item in result["items"]]
        self.assertIn(after, ids)
        self.assertNotIn(step, ids)
        # 할일 아닌 행(보조 세션 피드백 기록 role=feedback)은 후보·대기 어디에도 없다
        feedback = self.todo("피드백 기록", 9, role="feedback", kind="feedback", parent_id=stepped)
        self.con.execute("UPDATE todos SET mgr_status='open' WHERE id=?", (feedback,))
        self.con.commit()
        again = candidates.snapshot(self.con, limit=20)
        self.assertNotIn(feedback, [item["id"] for item in again["items"]])
        self.assertEqual(again["waiting"], result["waiting"])
        self.assertNotIn(feedback, progress.envelope_ids(self.con, stepped))
        self.assertEqual(ids[-3:], [low, before, none])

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

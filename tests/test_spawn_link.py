"""매니저 spawn 이 띄운 세션 — 할일을 바로 만들어 수행으로 잇고, 원래 세션 할일을 상위(계기) 제안으로,
임시 자리에 만든 할일은 세션이 분류할 때 따라간다"""
import unittest

from app.constants import (
    BY_SPAWN,
    EDGE_PROPOSED,
    REL_PARENT,
    SPAWN_FALLBACK_CATEGORY,
    SPAWN_TODO_MARK,
    STATUS_DOING,
)
from app.repositories import categories as category_repo
from app.repositories import graph as graph_repo
from app.repositories import sessions as session_repo
from app.repositories import todos as todo_repo
from app.services import manager_links, spawn_link
from tests.support import temp_db


class SpawnLinkTest(unittest.TestCase):
    def setUp(self):
        self.con = temp_db()
        self.category = category_repo.list_all(self.con)[0]
        self.other = category_repo.list_all(self.con)[1]

    def _origin(self):
        todo = todo_repo.create(self.con, "사진 분석", category_id=self.other["id"])
        session_repo.register(self.con, "origin-1", cwd="/tmp")
        session_repo.link_todo(self.con, "origin-1", todo["id"])
        return todo

    def test_spawn_creates_todo_in_origin_category_with_proposed_parent(self):
        origin = self._origin()
        todo = spawn_link.on_spawn(self.con, "spawned-1", "보조4 | 필터 원인", "origin-1", 161, "자료ID 6674783")
        self.assertEqual(todo["title"], "필터 원인")
        self.assertEqual(todo["category_id"], self.other["id"])
        self.assertEqual(todo["status"], STATUS_DOING)
        self.assertTrue(todo["note"].startswith(SPAWN_TODO_MARK))
        self.assertIn("매니저 할일 161", todo["note"])
        self.assertEqual(session_repo.linked_todo_ids(self.con, "spawned-1"), [todo["id"]])
        edges = [e for e in graph_repo.list_edges(self.con, relations=(REL_PARENT,)) if e["created_by"] == BY_SPAWN]
        self.assertEqual(len(edges), 1)
        self.assertEqual((edges[0]["src_id"], edges[0]["dst_id"], edges[0]["state"]),
                         (str(origin["id"]), str(todo["id"]), EDGE_PROPOSED))

    def test_spawn_without_origin_goes_to_fallback_category(self):
        category_repo.create(self.con, SPAWN_FALLBACK_CATEGORY)
        todo = spawn_link.on_spawn(self.con, "spawned-2", "보조1 | 팀즈 문의 확인", None, 166, "한국일보 체크 시 미노출")
        fallback = category_repo.get_by_name(self.con, SPAWN_FALLBACK_CATEGORY)
        self.assertEqual(todo["category_id"], fallback["id"])
        self.assertIn(spawn_link.PROVISIONAL_LINE, todo["note"])

    def test_missing_fallback_uses_first_category(self):
        # 임시 카테고리가 지워졌으면 맨 앞 카테고리 — 할일은 카테고리 없이 만들 수 없다
        todo = spawn_link.on_spawn(self.con, "spawned-3", "보조2 | 로그 확인")
        self.assertEqual(todo["category_id"], self.category["id"])

    def test_session_that_already_holds_a_todo_gets_no_new_one(self):
        self._origin()
        mine = todo_repo.create(self.con, "이미 잡은 일", category_id=self.other["id"])
        session_repo.register(self.con, "spawned-4", cwd="/tmp")
        session_repo.link_todo(self.con, "spawned-4", mine["id"])
        before = self.con.execute("SELECT COUNT(*) FROM todos").fetchone()[0]
        todo = spawn_link.on_spawn(self.con, "spawned-4", "보조3 | 일", "origin-1", 1)
        self.assertEqual(todo["id"], mine["id"])
        self.assertEqual(self.con.execute("SELECT COUNT(*) FROM todos").fetchone()[0], before)
        # 출처는 남아 이미 잡은 할일에도 상위 제안이 붙는다
        self.assertTrue(any(e["created_by"] == BY_SPAWN for e in graph_repo.list_edges(self.con)))

    def test_manager_tab_strips_the_new_spawn_paragraph(self):
        self.assertIn("DASH_TODO", manager_links.SPAWN_SUFFIXES)


class UnifiedSpawnTest(unittest.TestCase):
    """할일 통합 뒤 — 매니저 할일에서 띄운 보조 세션은 그 할일의 수행 행으로 잇는다"""

    def setUp(self):
        from app.db import UNIFIED_FLAG, meta_set

        self.con = temp_db()
        meta_set(self.con, UNIFIED_FLAG)
        self.category = category_repo.list_all(self.con)[0]
        self.task = todo_repo.create(self.con, "KT 락 방식", category_id=self.category["id"])
        self.con.execute("UPDATE todos SET mgr_kind='decision', mgr_status='open' WHERE id=?", (self.task["id"],))
        self.con.commit()

    def _count(self):
        return self.con.execute("SELECT COUNT(*) FROM todos").fetchone()[0]

    def _runs(self, sid):
        return self.con.execute(
            "SELECT r.item_id, r.status, s.todo_id FROM stage_item_runs r JOIN sessions se ON se.id = r.session_id"
            " JOIN stage_items i ON i.id = r.item_id JOIN todo_stages s ON s.id = i.stage_id"
            " WHERE se.claude_session_id=?", (sid,)).fetchall()

    def test_spawn_with_manager_task_claims_that_task(self):
        before = self._count()
        todo = spawn_link.on_spawn(self.con, "helper-1", "보조2 | 락 구현", None, self.task["id"], "낙관적 락")
        self.assertEqual(self._count(), before)
        self.assertEqual(todo["id"], self.task["id"])
        self.assertEqual(todo["status"], STATUS_DOING)
        self.assertEqual([(r["status"], r["todo_id"]) for r in self._runs("helper-1")], [("running", self.task["id"])])

    def test_spawn_with_item_starts_its_planned_run(self):
        from app.progress import register_plan

        out = register_plan(self.con, self.task["id"], [{"category": "build", "title": "제작", "items": [
            {"key": "i", "title": "구현"}]}])
        spawn_link.on_spawn(self.con, "helper-1", "보조2 | 구현", None, self.task["id"], item_id=out["item_ids"]["i"])
        runs = [tuple(r) for r in self.con.execute("SELECT item_id, status FROM stage_item_runs")]
        self.assertEqual(runs, [(out["item_ids"]["i"], "running")])
        self.assertEqual(len(self._runs("helper-1")), 1)

    def test_spawn_with_item_without_plan_row_adds_running_run(self):
        from app.progress import register_plan

        out = register_plan(self.con, self.task["id"], [{"category": "build", "title": "제작", "items": [
            {"key": "i", "title": "구현", "runs": [{"executor": "external"}]}]}])
        spawn_link.on_spawn(self.con, "helper-1", "보조2 | 구현", item_id=out["item_ids"]["i"])
        statuses = sorted(r[0] for r in self.con.execute("SELECT status FROM stage_item_runs"))
        self.assertEqual(statuses, ["planned", "running"])

    def test_unknown_manager_task_falls_back_to_new_todo(self):
        todo = spawn_link.on_spawn(self.con, "helper-3", "보조1 | 다른 일", None, 99999)
        self.assertIsNone(todo["role"])

    def test_before_unification_keeps_creating_a_new_todo(self):
        con = temp_db()
        category = category_repo.list_all(con)[0]
        task = todo_repo.create(con, "매니저 할일 id 와 우연히 같은 할일", category_id=category["id"])
        todo = spawn_link.on_spawn(con, "helper-4", "보조1 | 일", None, task["id"])
        self.assertNotEqual(todo["id"], task["id"])
        self.assertIsNone(todo["role"])


if __name__ == "__main__":
    unittest.main()

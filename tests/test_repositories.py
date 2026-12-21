import unittest

from app import ordering
from app.constants import (
    STATUS_DOING,
    STATUS_DONE,
    STATUS_TODO,
    WORKSPACE_ACTIVE,
)
from app.errors import NotFound, Validation
from app.repositories import todos as todo_repo
from app.repositories import workspaces as workspace_repo
from tests.support import temp_db

STALE_STAMP = "2000-01-01T00:00:00+00:00"
MISSING_ID = 9999


class SchemaTest(unittest.TestCase):
    def test_creates_core_tables(self):
        con = temp_db()
        names = {
            row["name"]
            for row in con.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        self.assertTrue({"workspaces", "todos"} <= names)
        self.assertNotIn("categories", names)

    def test_wal_mode_enabled(self):
        con = temp_db()
        mode = con.execute("PRAGMA journal_mode").fetchone()[0]
        self.assertEqual(mode.lower(), "wal")


class OrderingTest(unittest.TestCase):
    def setUp(self):
        self.con = temp_db()
        self.con.execute("DELETE FROM labels")
        for order, name in enumerate(["a", "b", "c"], start=1):
            self.con.execute(
                "INSERT INTO labels(name, sort_order, created_at) VALUES(?,?,?)",
                (name, order, STALE_STAMP),
            )
        self.con.commit()

    def _orders(self):
        rows = self.con.execute(
            "SELECT name, sort_order FROM labels ORDER BY sort_order"
        ).fetchall()
        return [(row["name"], row["sort_order"]) for row in rows]

    def test_next_order_is_last_plus_one(self):
        self.assertEqual(ordering.next_order(self.con, "labels", "1=1", ()), 4)

    def test_next_order_on_empty_range_is_first(self):
        self.con.execute("DELETE FROM labels")
        self.con.commit()
        self.assertEqual(ordering.next_order(self.con, "labels", "1=1", ()), 1)

    def test_reorder_reassigns_one_to_n(self):
        ids = [
            row["id"]
            for row in self.con.execute("SELECT id FROM labels ORDER BY name DESC")
        ]
        ordering.reorder(self.con, "labels", ids, "1=1", ())
        self.assertEqual(self._orders(), [("c", 1), ("b", 2), ("a", 3)])

    def test_reorder_rejects_foreign_id(self):
        with self.assertRaises(Validation):
            ordering.reorder(self.con, "labels", [MISSING_ID], "1=1", ())

    def test_reorder_rejects_partial_id_set(self):
        one = self.con.execute("SELECT id FROM labels LIMIT 1").fetchone()["id"]
        with self.assertRaises(Validation):
            ordering.reorder(self.con, "labels", [one], "1=1", ())


class WorkspaceRepoTest(unittest.TestCase):
    def setUp(self):
        self.con = temp_db()

    def test_create_defaults_to_active(self):
        created = workspace_repo.create(self.con, "KT 동시성")
        self.assertEqual(created["status"], WORKSPACE_ACTIVE)
        self.assertEqual(created["sort_order"], 1)

    def test_create_stores_four_context_fields(self):
        created = workspace_repo.create(
            self.con,
            "KT 동시성",
            background="엑셀 동시 저장 충돌",
            purpose="서버사이드 차단",
            goal="락 재설계 완료",
            considerations="웹소켓 영향 확인",
        )
        self.assertEqual(created["background"], "엑셀 동시 저장 충돌")
        self.assertEqual(created["considerations"], "웹소켓 영향 확인")

    def test_rejects_bad_input(self):
        created = workspace_repo.create(self.con, "거부 검사용")
        for exc, why, call in (
            (Validation, "빈 이름",
             lambda: workspace_repo.create(self.con, "  ")),
            (Validation, "없는 상태",
             lambda: workspace_repo.update(self.con, created["id"], status="종료됨")),
            (Validation, "고칠 수 없는 필드",
             lambda: workspace_repo.update(self.con, created["id"], sort_order=5)),
        ):
            with self.subTest(why=why):
                with self.assertRaises(exc):
                    call()

    def test_sort_order_is_global(self):
        first = workspace_repo.create(self.con, "첫번째")
        second = workspace_repo.create(self.con, "두번째")
        self.assertEqual([first["sort_order"], second["sort_order"]], [1, 2])

    def test_update_touches_updated_at(self):
        created = workspace_repo.create(self.con, "KT")
        self.con.execute(
            "UPDATE workspaces SET updated_at=? WHERE id=?", (STALE_STAMP, created["id"])
        )
        self.con.commit()
        updated = workspace_repo.update(self.con, created["id"], goal="새 목표")
        self.assertNotEqual(updated["updated_at"], STALE_STAMP)

    def test_list_all_filters_by_status(self):
        active = workspace_repo.create(self.con, "진행중")
        inactive = workspace_repo.create(self.con, "보류")
        workspace_repo.update(self.con, inactive["id"], status="inactive")
        names = [
            item["name"]
            for item in workspace_repo.list_all(self.con, status=WORKSPACE_ACTIVE)
        ]
        self.assertEqual(names, [active["name"]])


class TodoRepoTest(unittest.TestCase):
    def setUp(self):
        self.con = temp_db()
        self.workspace = workspace_repo.create(self.con, "KT 동시성")

    def test_create_with_title_only_is_unassigned(self):
        created = todo_repo.create(self.con, "문의 회신")
        self.assertIsNone(created["workspace_id"])
        self.assertNotIn("category_id", created)

    def test_create_rejects_missing_workspace(self):
        with self.assertRaises(NotFound):
            todo_repo.create(self.con, "락", workspace_id=MISSING_ID)

    def test_assigning_and_clearing_workspace(self):
        created = todo_repo.create(self.con, "문의")
        moved = todo_repo.update(self.con, created["id"], workspace_id=self.workspace["id"])
        self.assertEqual(moved["workspace_id"], self.workspace["id"])
        cleared = todo_repo.update(self.con, created["id"], workspace_id=None)
        self.assertIsNone(cleared["workspace_id"])

    def test_done_stamps_completed_at(self):
        created = todo_repo.create(self.con, "락", workspace_id=self.workspace["id"])
        done = todo_repo.update(self.con, created["id"], status=STATUS_DONE)
        self.assertIsNotNone(done["completed_at"])

    def test_leaving_done_clears_completed_at(self):
        created = todo_repo.create(self.con, "락", workspace_id=self.workspace["id"])
        todo_repo.update(self.con, created["id"], status=STATUS_DONE)
        reopened = todo_repo.update(self.con, created["id"], status=STATUS_DOING)
        self.assertIsNone(reopened["completed_at"])

    def test_update_rejects_unknown_status(self):
        created = todo_repo.create(self.con, "락", workspace_id=self.workspace["id"])
        with self.assertRaises(Validation):
            todo_repo.update(self.con, created["id"], status="보류")

    def test_sort_order_is_per_group(self):
        first = todo_repo.create(self.con, "1", workspace_id=self.workspace["id"])
        second = todo_repo.create(self.con, "2", workspace_id=self.workspace["id"])
        unassigned = todo_repo.create(self.con, "3")
        self.assertEqual(
            [first["sort_order"], second["sort_order"], unassigned["sort_order"]],
            [1, 2, 1],
        )

    def test_demote_by_workspace_moves_to_unassigned(self):
        created = todo_repo.create(self.con, "락", workspace_id=self.workspace["id"])
        todo_repo.demote_by_workspace(self.con, self.workspace["id"])
        demoted = todo_repo.get(self.con, created["id"])
        self.assertIsNone(demoted["workspace_id"])

    def test_list_completed_on_filters_by_date(self):
        created = todo_repo.create(self.con, "락", workspace_id=self.workspace["id"])
        todo_repo.update(self.con, created["id"], status=STATUS_DONE)
        self.con.execute(
            "UPDATE todos SET completed_at=? WHERE id=?",
            ("2026-07-28T10:00:00+00:00", created["id"]),
        )
        self.con.commit()
        self.assertEqual(len(todo_repo.list_completed_on(self.con, "2026-07-28")), 1)
        self.assertEqual(len(todo_repo.list_completed_on(self.con, "2026-07-29")), 0)


class WorkspaceLifecycleTest(unittest.TestCase):
    def setUp(self):
        self.con = temp_db()
        self.workspace = workspace_repo.create(self.con, "KT 동시성")

    def test_delete_demotes_member_todos(self):
        todo = todo_repo.create(self.con, "락", workspace_id=self.workspace["id"])
        workspace_repo.delete(self.con, self.workspace["id"])
        demoted = todo_repo.get(self.con, todo["id"])
        self.assertIsNone(demoted["workspace_id"])

    def test_delete_removes_workspace(self):
        workspace_repo.delete(self.con, self.workspace["id"])
        with self.assertRaises(NotFound):
            workspace_repo.get(self.con, self.workspace["id"])

    def test_delete_missing_raises_not_found(self):
        with self.assertRaises(NotFound):
            workspace_repo.delete(self.con, MISSING_ID)

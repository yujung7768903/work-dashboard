"""선행 할일 칸(mgr_after_ids) 이관 — 외부 조건만 blocked=external·조건 맥락으로"""
import glob
import json
import unittest

from app import db
from tests.support import temp_db_path

STAMP = "2026-12-01T00:00:00+00:00"


def legacy_db(path):
    """mgr_after_ids 칸이 남은 DB → {이름: id}"""
    con = db.connect(path)
    con.execute("DROP VIEW manager_tasks")
    con.execute("ALTER TABLE todos ADD COLUMN mgr_after_ids TEXT")
    ids = {}

    def todo(name, status="todo", **cols):
        names = ["category_id", "title", "status", "sort_order", "created_at", "updated_at", *cols]
        cur = con.execute(f"INSERT INTO todos({', '.join(names)}) VALUES({', '.join('?' * len(names))})",
                          (1, name, status, 1, STAMP, STAMP, *cols.values()))
        ids[name] = cur.lastrowid
        return cur.lastrowid

    waiter = todo("배포 공지")
    todo("배포 확인", mgr_source="prereq", mgr_source_ref=f"task:{waiter}")
    con.execute("UPDATE todos SET mgr_after_ids=? WHERE id=?", (str(ids["배포 확인"]), waiter))
    done_waiter = todo("출근 뒤 할 일")
    todo("회사 출근 확인", "done", mgr_source="prereq", mgr_source_ref=f"task:{done_waiter}")
    con.execute("UPDATE todos SET mgr_after_ids=? WHERE id=?", (str(ids["회사 출근 확인"]), done_waiter))
    todo("남은 확인", mgr_source="prereq", mgr_source_ref="task:999")
    held = todo("권한 막힌 공지", mgr_blocked="permission")
    todo("로그인 확인", mgr_source="prereq", mgr_source_ref=f"task:{held}")
    con.execute("UPDATE todos SET mgr_after_ids=? WHERE id=?", (str(ids["로그인 확인"]), held))
    plain = todo("앞 할일")
    todo("뒤 할일", "pending_decision", mgr_after_ids=str(plain))
    todo("끝난 뒤 할일", "done", mgr_after_ids=str(plain))
    con.commit()
    con.close()
    db._MIGRATED.clear()
    return ids


class AfterCutoverTest(unittest.TestCase):
    def setUp(self):
        self.path = temp_db_path()
        self.ids = legacy_db(self.path)
        self.con = db.connect(self.path)

    def row(self, name):
        return self.con.execute("SELECT * FROM todos WHERE id=?", (self.ids[name],)).fetchone()

    def test_external_condition_moves_to_blocked_and_context(self):
        self.assertNotIn("mgr_after_ids", db._todo_columns(self.con))
        self.assertEqual(self.row("배포 공지")["mgr_blocked"], "external")
        bodies = [r[0] for r in self.con.execute("SELECT body FROM todo_contexts WHERE todo_id=? AND source='manager'",
                                                 (self.ids["배포 공지"],))]
        self.assertEqual(bodies, ["[조건] 배포"])
        self.assertEqual(self.row("배포 확인")["status"], "invalid")
        self.assertEqual(self.row("남은 확인")["status"], "invalid")
        # 권한 막힘은 그대로 두고 조건 맥락만
        self.assertEqual(self.row("권한 막힌 공지")["mgr_blocked"], "permission")
        self.assertEqual([r[0] for r in self.con.execute("SELECT body FROM todo_contexts WHERE todo_id=?",
                                                         (self.ids["권한 막힌 공지"],))], ["[조건] 로그인"])
        # 끝난 조건 확인·일반 선행은 버린다
        self.assertIsNone(self.row("출근 뒤 할 일")["mgr_blocked"])
        self.assertIsNone(self.row("뒤 할일")["mgr_blocked"])
        self.assertEqual(self.row("뒤 할일")["status"], "pending_decision")
        self.assertIn("ask_kind", self.con.execute("SELECT sql FROM sqlite_master WHERE name='manager_tasks'").fetchone()[0])

    def test_backup_and_dump_once(self):
        [backup] = glob.glob(self.path + ".bak-after-*[0-9]")
        with open(f"{backup}-after-ids.json", encoding="utf-8") as handle:
            dumped = {row["title"]: row["mgr_after_ids"] for row in json.load(handle)}
        self.assertEqual(set(dumped), {"배포 공지", "출근 뒤 할 일", "권한 막힌 공지", "뒤 할일", "끝난 뒤 할일"})
        self.con.close()
        db._MIGRATED.clear()
        db.connect(self.path).close()
        self.assertEqual(len(glob.glob(self.path + ".bak-after-*[0-9]")), 1)


    def test_detail_shows_external_conditions(self):
        from app.services import session_link

        todo = session_link.todo_detail(self.con, self.ids["배포 공지"])["todo"]
        self.assertEqual(todo["external_conditions"], ["배포"])
        self.assertEqual(session_link.todo_detail(self.con, self.ids["뒤 할일"])["todo"]["external_conditions"], [])


class EmptyAfterColumnTest(unittest.TestCase):
    def test_empty_column_is_dropped_without_backup(self):
        path = temp_db_path()
        con = db.connect(path)
        con.execute("DROP VIEW manager_tasks")
        con.execute("ALTER TABLE todos ADD COLUMN mgr_after_ids TEXT")
        con.commit()
        con.close()
        db._MIGRATED.clear()
        con = db.connect(path)
        self.assertNotIn("mgr_after_ids", db._todo_columns(con))
        self.assertEqual(glob.glob(path + ".bak-after-*"), [])


if __name__ == "__main__":
    unittest.main()

"""진행 지도 테이블 — CHECK·트리거·부분 UNIQUE"""
import sqlite3
import unittest

from tests.support import temp_db

T = "2026-12-20T00:00:00+00:00"


def make_todo(con, todo_id):
    con.execute(
        "INSERT OR IGNORE INTO todos(id, category_id, title, sort_order, created_at, updated_at)"
        " VALUES(?, 1, 't', 1, ?, ?)",
        (todo_id, T, T),
    )


def make_item(con, todo=1):
    """할일·단계·항목 하나씩 → 항목 id"""
    make_todo(con, todo)
    seq = con.execute("SELECT COUNT(*) FROM todo_stages WHERE todo_id=?", (todo,)).fetchone()[0] + 1
    stage = con.execute(
        "INSERT INTO todo_stages(todo_id, category_code, title, seq, created_at) VALUES(?, 'build', 's', ?, ?)",
        (todo, seq, T),
    ).lastrowid
    return con.execute(
        "INSERT INTO stage_items(stage_id, title, seq, created_at) VALUES(?, 'i', 1, ?)", (stage, T)
    ).lastrowid


class ProgressSchemaTest(unittest.TestCase):
    def setUp(self):
        self.con = temp_db()

    def tearDown(self):
        self.con.close()

    def test_categories_seeded(self):
        codes = [r[0] for r in self.con.execute("SELECT code FROM stage_categories ORDER BY rowid")]
        self.assertEqual(
            codes, ["plan", "research", "analysis", "architecture", "design", "build", "debug", "qa", "docs"]
        )

    def test_failed_run_needs_reason(self):
        item = make_item(self.con)
        with self.assertRaises(sqlite3.IntegrityError):
            self.con.execute(
                "INSERT INTO stage_item_runs(item_id, status, executor, created_at, started_at, completed_at)"
                " VALUES(?, 'failed', 'session', ?, ?, ?)",
                (item, T, T, T),
            )

    def test_dependency_across_todos_rejected(self):
        a, b = make_item(self.con, todo=1), make_item(self.con, todo=2)
        with self.assertRaises(sqlite3.IntegrityError):
            self.con.execute("INSERT INTO item_dependencies VALUES(?, ?)", (a, b))

    def test_dependency_within_todo_allowed(self):
        a, b = make_item(self.con), make_item(self.con)
        self.con.execute("INSERT INTO item_dependencies VALUES(?, ?)", (a, b))

    def test_one_open_ask_per_item(self):
        item = make_item(self.con)
        sql = "INSERT INTO item_asks(item_id, kind, question, created_at) VALUES(?, 'confirm', 'q', ?)"
        self.con.execute(sql, (item, T))
        with self.assertRaises(sqlite3.IntegrityError):
            self.con.execute(sql, (item, T))

    def test_planned_run_may_have_no_executor(self):
        item = make_item(self.con)
        self.con.execute("INSERT INTO stage_item_runs(item_id, created_at) VALUES(?, ?)", (item, T))
        with self.assertRaises(sqlite3.IntegrityError):
            self.con.execute(
                "INSERT INTO stage_item_runs(item_id, status, created_at, started_at) VALUES(?, 'running', ?, ?)",
                (item, T, T),
            )


if __name__ == "__main__":
    unittest.main()

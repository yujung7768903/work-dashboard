"""할일 분류·구글 태스크 제거 이전 — 옛 DB 도 새 DB 와 같은 스키마로, 데이터·참조는 그대로"""
import glob
import os
import sqlite3
import unittest
from unittest import mock

from app import db
from app.repositories import todos as todo_repo
from tests.support import temp_db_path

T = "2026-12-01T00:00:00+00:00"
# 분류를 쓰던 때의 스키마. 칸 순서·FK 는 옛 app/db.py 와 같고, google_* 는 그때처럼 끝에 붙어 있다
LEGACY = f"""
CREATE TABLE categories(id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL UNIQUE,
    sort_order INTEGER NOT NULL, color TEXT, created_at TEXT NOT NULL, google_list_id TEXT,
    gtasks_enabled INTEGER NOT NULL DEFAULT 0);
CREATE TABLE workspaces(id INTEGER PRIMARY KEY AUTOINCREMENT,
    category_id INTEGER NOT NULL REFERENCES categories(id), name TEXT NOT NULL,
    background TEXT, purpose TEXT, goal TEXT, considerations TEXT,
    status TEXT NOT NULL DEFAULT 'active', sort_order INTEGER NOT NULL, jira_id TEXT, cwd TEXT,
    created_at TEXT NOT NULL, updated_at TEXT NOT NULL, google_task_id TEXT);
CREATE TABLE todos(id INTEGER PRIMARY KEY AUTOINCREMENT,
    category_id INTEGER NOT NULL REFERENCES categories(id),
    workspace_id INTEGER REFERENCES workspaces(id), title TEXT NOT NULL, note TEXT, precondition TEXT,
    cwd TEXT, status TEXT NOT NULL DEFAULT 'todo', sort_order INTEGER NOT NULL, completed_at TEXT,
    created_at TEXT NOT NULL, updated_at TEXT NOT NULL, google_task_id TEXT, priority INTEGER,
    parent_id INTEGER REFERENCES todos(id));
CREATE INDEX todos_by_category ON todos(category_id);
CREATE INDEX todos_by_title ON todos(title);
CREATE TABLE sessions(id INTEGER PRIMARY KEY AUTOINCREMENT, claude_session_id TEXT NOT NULL UNIQUE,
    cwd TEXT, git_branch TEXT, state TEXT NOT NULL DEFAULT 'idle', last_prompt TEXT,
    started_at TEXT NOT NULL, last_seen_at TEXT NOT NULL, ended_at TEXT,
    category_id INTEGER REFERENCES categories(id));
CREATE TABLE graph_nodes(id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, ref TEXT,
    title TEXT NOT NULL, url TEXT, note TEXT, workspace_id INTEGER REFERENCES workspaces(id),
    category_id INTEGER REFERENCES categories(id), created_by TEXT NOT NULL,
    created_at TEXT NOT NULL, updated_at TEXT NOT NULL, UNIQUE(kind, ref));
CREATE TABLE labels(id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL UNIQUE,
    sort_order INTEGER NOT NULL, color TEXT, created_at TEXT NOT NULL);
CREATE TABLE todo_labels(todo_id INTEGER NOT NULL REFERENCES todos(id),
    label_id INTEGER NOT NULL REFERENCES labels(id), PRIMARY KEY(todo_id, label_id));
CREATE TABLE gtasks_state(id INTEGER PRIMARY KEY CHECK (id = 1), enabled INTEGER NOT NULL DEFAULT 0,
    last_sync_at TEXT, last_error TEXT, updated_at TEXT NOT NULL);
CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
INSERT INTO categories(name, sort_order, created_at) VALUES('개발', 1, '{T}'), ('운영', 2, '{T}');
INSERT INTO workspaces(category_id, name, sort_order, created_at, updated_at) VALUES(1, '옛 공간', 1, '{T}', '{T}');
INSERT INTO todos(category_id, workspace_id, title, sort_order, created_at, updated_at, google_task_id)
    VALUES(1, 1, '맨 위', 1, '{T}', '{T}', 'g-1');
INSERT INTO todos(category_id, title, sort_order, created_at, updated_at, parent_id)
    VALUES(2, '아래', 2, '{T}', '{T}', 1);
INSERT INTO todos(category_id, title, sort_order, created_at, updated_at) VALUES(2, '지운 것', 3, '{T}', '{T}');
DELETE FROM todos WHERE title='지운 것';
INSERT INTO sessions(claude_session_id, started_at, last_seen_at, category_id) VALUES('s-1', '{T}', '{T}', 1);
INSERT INTO graph_nodes(kind, title, category_id, created_by, created_at, updated_at)
    VALUES('context', '배경', 1, 'user', '{T}', '{T}');
INSERT INTO labels(name, sort_order, created_at) VALUES('긴급', 1, '{T}');
INSERT INTO todo_labels VALUES(2, 1);
INSERT INTO gtasks_state(id, enabled, updated_at) VALUES(1, 0, '{T}');
INSERT INTO meta VALUES('categories_seeded', '{T}'), ('gtasks_seen_ids', '[]'), ('language', 'ko');
"""
REBUILT = ("todos", "workspaces", "sessions", "graph_nodes")


def legacy_db():
    path = temp_db_path()
    con = sqlite3.connect(path)
    con.executescript(LEGACY)
    con.close()
    return path


def shape(con):
    """테이블·인덱스·트리거·뷰 이름과 다시 만든 테이블의 칸"""
    names = {kind: {row[0] for row in con.execute(
        "SELECT name FROM sqlite_master WHERE type=? AND name NOT LIKE 'sqlite_%'", (kind,))}
        for kind in ("table", "index", "trigger", "view")}
    columns = {table: {row[1] for row in con.execute(f"PRAGMA table_info({table})")} for table in REBUILT}
    return names, columns


def backups(path):
    return glob.glob(f"{path}.bak-drop-categories-*")


class DropCategoriesTest(unittest.TestCase):
    def setUp(self):
        db._MIGRATED.clear()

    def test_new_db_has_no_categories_and_needs_no_backup(self):
        path = temp_db_path()
        con = db.connect(path)
        names, columns = shape(con)
        self.assertFalse({"categories", "gtasks_state"} & names["table"])
        for table in REBUILT:
            self.assertFalse({"category_id", "google_task_id"} & columns[table], table)
        self.assertEqual(backups(path), [])

    def test_legacy_db_ends_with_the_new_db_schema(self):
        path = legacy_db()
        con = db.connect(path)
        names, columns = shape(con)
        fresh_names, fresh_columns = shape(db.connect(temp_db_path()))
        self.assertEqual(columns, fresh_columns)
        for kind in ("table", "trigger", "view"):
            self.assertEqual(names[kind], fresh_names[kind], kind)
        # 분류 칸을 쓰던 인덱스만 빠지고 나머지는 남음
        self.assertEqual(names["index"], fresh_names["index"] | {"todos_by_title"})
        self.assertIn("todos_queue_tail", names["trigger"])  # 매니저가 의존하는 트리거 이름 그대로

    def test_legacy_rows_references_and_sequence_survive(self):
        path = legacy_db()
        con = db.connect(path)
        rows = [tuple(row) for row in con.execute("SELECT id, title, parent_id, workspace_id FROM todos ORDER BY id")]
        self.assertEqual(rows, [(1, "맨 위", None, 1), (2, "아래", 1, None)])
        self.assertEqual([tuple(row) for row in con.execute("SELECT * FROM todo_labels")], [(2, 1)])
        self.assertEqual(con.execute("SELECT title FROM graph_nodes").fetchone()[0], "배경")
        self.assertEqual(con.execute("PRAGMA foreign_key_check").fetchall(), [])
        meta = {row[0] for row in con.execute("SELECT key FROM meta")}
        self.assertFalse({"categories_seeded", "gtasks_seen_ids"} & meta)
        self.assertIn("language", meta)
        # 지운 3번을 다시 쓰지 않음 — 매니저 옛 id 와 섞이지 않게
        self.assertEqual(todo_repo.create(con, "새 할일")["id"], 4)

    def test_backup_once_with_the_old_tables(self):
        path = legacy_db()
        db.connect(path).close()
        [backup] = backups(path)
        old = sqlite3.connect(backup)
        self.assertEqual(old.execute("SELECT COUNT(*) FROM categories").fetchone()[0], 2)
        old.close()
        db._MIGRATED.clear()  # 다시 뜬 서버 프로세스
        db.connect(path).close()
        self.assertEqual(len(backups(path)), 1)

    def test_failed_check_rolls_back_everything(self):
        path = legacy_db()
        with mock.patch.object(db, "_verify_drop_categories", side_effect=RuntimeError("검증 실패")):
            with self.assertRaises(RuntimeError):
                db.connect(path)
        con = sqlite3.connect(path)
        self.assertEqual(con.execute("SELECT COUNT(*) FROM categories").fetchone()[0], 2)
        self.assertIn("category_id", {row[1] for row in con.execute("PRAGMA table_info(todos)")})
        con.close()
        db._MIGRATED.clear()
        con = db.connect(path)
        self.assertEqual(con.execute("PRAGMA foreign_keys").fetchone()[0], 1)
        self.assertNotIn("category_id", {row[1] for row in con.execute("PRAGMA table_info(todos)")})


if __name__ == "__main__":
    unittest.main()

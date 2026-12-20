"""session_todos 를 수행 행 VIEW 로 전환"""
import glob
import sqlite3
import threading
import unittest
from datetime import datetime, timedelta, timezone

from app import db
from app.repositories import sessions as session_repo
from app.repositories import todos as todo_repo
from app.db import transaction
from app.services import release, todo_merge
from tests.support import temp_db, temp_db_path

T1 = "2026-11-01T00:00:00+00:00"
T2 = "2026-11-02T00:00:00+00:00"


def _ago(days):
    return (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(timespec="seconds")


def make_legacy_db(path):
    """옛 스키마 흉내 — session_todos 테이블에 연결 2건"""
    con = db.connect(path)
    con.execute("DROP VIEW graph_edges")
    con.execute("DROP VIEW session_todos")
    con.execute(
        "CREATE TABLE session_todos(session_id INTEGER NOT NULL REFERENCES sessions(id),"
        " todo_id INTEGER NOT NULL REFERENCES todos(id), created_at TEXT NOT NULL, PRIMARY KEY(session_id, todo_id))"
    )
    con.execute("DELETE FROM meta WHERE key=?", (db.PROGRESS_FLAG,))
    for name in ("a", "b"):
        con.execute("INSERT INTO sessions(claude_session_id, started_at, last_seen_at) VALUES(?,?,?)", (name, T1, T1))
    for title in ("x", "y"):
        con.execute(
            "INSERT INTO todos(category_id, title, sort_order, created_at, updated_at) VALUES(1,?,1,?,?)", (title, T1, T1)
        )
    con.execute("INSERT INTO session_todos VALUES(1, 1, ?)", (T1,))
    con.execute("INSERT INTO session_todos VALUES(2, 2, ?)", (T2,))
    con.commit()
    con.close()
    db._MIGRATED.clear()


class CutoverTest(unittest.TestCase):
    def setUp(self):
        self.path = temp_db_path()
        make_legacy_db(self.path)

    def test_cutover_moves_links_to_record_runs(self):
        con = db.connect(self.path)
        links = [tuple(r) for r in con.execute("SELECT session_id, todo_id, created_at FROM session_todos ORDER BY session_id")]
        self.assertEqual(links, [(1, 1, T1), (2, 2, T2)])
        self.assertEqual(con.execute("SELECT COUNT(*) FROM todo_stages WHERE is_record=1").fetchone()[0], 2)
        kind = con.execute("SELECT type FROM sqlite_master WHERE name='session_todos'").fetchone()[0]
        self.assertEqual(kind, "view")
        self.assertEqual(len(glob.glob(self.path + ".bak-progress-*")), 1)
        performs = con.execute("SELECT COUNT(*) FROM graph_edges WHERE relation='performs'").fetchone()[0]
        self.assertEqual(performs, 2)

    def test_cutover_runs_once(self):
        db.connect(self.path).close()
        db._MIGRATED.clear()
        con = db.connect(self.path)
        self.assertEqual(con.execute("SELECT COUNT(*) FROM stage_item_runs").fetchone()[0], 2)
        self.assertEqual(len(glob.glob(self.path + ".bak-progress-*")), 1)

    def test_backup_keeps_legacy_table(self):
        db.connect(self.path).close()
        backup = glob.glob(self.path + ".bak-progress-*")[0]
        raw = sqlite3.connect(backup)
        self.assertEqual(raw.execute("SELECT COUNT(*) FROM session_todos").fetchone()[0], 2)
        raw.close()


def raw_connect(path):
    """이전 없이 연결 — 다른 프로세스가 처음 여는 상황"""
    con = sqlite3.connect(path, factory=db.GatedConnection, check_same_thread=False, timeout=10)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys=ON")
    return con


class ConcurrentCutoverTest(unittest.TestCase):
    def test_two_connections_both_succeed_once(self):
        path = temp_db_path()
        make_legacy_db(path)
        cons = [raw_connect(path) for _ in range(2)]
        gate = threading.Barrier(2)
        errors = []

        def work(con):
            gate.wait()
            try:
                db._progress_cutover(con)
            except Exception as error:  # 동시 이관 충돌을 그대로 모은다
                errors.append(error)

        threads = [threading.Thread(target=work, args=(con,)) for con in cons]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(errors, [])
        self.assertEqual(cons[0].execute("SELECT COUNT(*) FROM stage_item_runs").fetchone()[0], 2)
        for con in cons:
            con.close()


class LinkByRunTest(unittest.TestCase):
    def setUp(self):
        self.con = temp_db()
        session_repo.register(self.con, "s1", cwd="/tmp")
        self.todo = todo_repo.create(self.con, "할일", category_id=1)["id"]

    def tearDown(self):
        self.con.close()

    def test_new_db_has_view(self):
        kind = self.con.execute("SELECT type FROM sqlite_master WHERE name='session_todos'").fetchone()[0]
        self.assertEqual(kind, "view")

    def test_link_todo_creates_running_run(self):
        session_repo.link_todo(self.con, "s1", self.todo)
        self.assertEqual(self.con.execute("SELECT COUNT(*) FROM session_todos").fetchone()[0], 1)
        self.assertEqual(self.con.execute("SELECT status FROM stage_item_runs").fetchone()[0], "running")
        self.assertEqual(todo_repo.get(self.con, self.todo)["status"], "doing")

    def test_retro_link_is_a_record(self):
        session_repo.link_todo(self.con, "s1", self.todo, claim=False)
        row = self.con.execute(
            "SELECT r.status, s.is_record FROM stage_item_runs r JOIN stage_items i ON i.id=r.item_id"
            " JOIN todo_stages s ON s.id=i.stage_id"
        ).fetchone()
        self.assertEqual(tuple(row), ("done", 1))
        self.assertEqual(todo_repo.get(self.con, self.todo)["status"], "todo")

    def test_sweep_keeps_sessions_with_runs(self):
        session_repo.register(self.con, "s2", cwd="/tmp")
        session_repo.link_todo(self.con, "s1", self.todo)
        old = _ago(8)
        self.con.execute("UPDATE sessions SET state='ended', ended_at=?, last_seen_at=?", (old, old))
        self.con.commit()
        session_repo.sweep(self.con)
        left = [r[0] for r in self.con.execute("SELECT claude_session_id FROM sessions")]
        self.assertEqual(left, ["s1"])

    def run_status(self):
        return self.con.execute("SELECT status FROM stage_item_runs").fetchone()[0]

    def test_ended_session_cancels_running_runs(self):
        session_repo.link_todo(self.con, "s1", self.todo)
        session_repo.set_state(self.con, "s1", "ended")
        self.assertEqual(self.run_status(), "cancelled")
        self.assertEqual(todo_repo.get(self.con, self.todo)["status"], "doing")

    def test_sweep_expiry_cancels_running_runs(self):
        session_repo.link_todo(self.con, "s1", self.todo)
        self.con.execute("UPDATE sessions SET state='idle', last_seen_at=?", (_ago(2),))
        self.con.commit()
        session_repo.sweep(self.con)
        self.assertEqual(self.run_status(), "cancelled")

    def test_todo_merge_moves_stages_after_keep(self):
        drop = todo_repo.create(self.con, "중복", category_id=1)["id"]
        session_repo.register(self.con, "s2", cwd="/tmp")
        session_repo.link_todo(self.con, "s1", self.todo)
        session_repo.link_todo(self.con, "s2", drop)
        with transaction(self.con):
            todo_merge.merge(self.con, self.todo, drop)
        linked = [r[0] for r in self.con.execute("SELECT todo_id FROM session_todos ORDER BY session_id")]
        self.assertEqual(linked, [self.todo, self.todo])
        seqs = [r[0] for r in self.con.execute("SELECT seq FROM todo_stages WHERE todo_id=? ORDER BY seq", (self.todo,))]
        self.assertEqual(seqs, [1, 2])

    def test_release_finishes_runs_not_todo(self):
        session_repo.link_todo(self.con, "s1", self.todo)
        result = release.finish(self.con, "s1")
        self.assertEqual(len(result["runs"]), 1)
        self.assertEqual(self.con.execute("SELECT status FROM stage_item_runs").fetchone()[0], "done")
        self.assertEqual(todo_repo.get(self.con, self.todo)["status"], "doing")


if __name__ == "__main__":
    unittest.main()

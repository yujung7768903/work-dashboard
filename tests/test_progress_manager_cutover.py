"""단계 행 → 질문 봉투·상위 할일 수행, 단계 칸 삭제"""
import glob
import json
import unittest

from app import db
from app.db import ROLE_ASK
from app.progress import record_past_run
from tests.support import temp_db_path

T = "2026-12-01T00:00:00+00:00"
OPTIONS = json.dumps([{"key": "A", "label": "가"}, {"key": "B", "label": "나", "desc": "느림"}], ensure_ascii=False)


def _todo(con, title, **cols):
    cols = {"category_id": 1, "title": title, "sort_order": 1, "created_at": T, "updated_at": T, **cols}
    return con.execute(
        f"INSERT INTO todos({', '.join(cols)}) VALUES({', '.join('?' * len(cols))})", tuple(cols.values())
    ).lastrowid


def _parent_edge(con, parent, child):
    con.execute(
        "INSERT INTO edges(src_kind, src_id, dst_kind, dst_id, relation, basis, state, created_by, created_at, updated_at)"
        " VALUES('todo', ?, 'todo', ?, 'parent', 'background', 'confirmed', 'manager', ?, ?)",
        (str(parent), str(child), T, T),
    )


def make_step_db(path):
    """옛 모양 — 단계 칸이 있고 할일 아래 단계 행 넷(열린 결정·확인 대기·끝난 결정·spawn 단계)"""
    con = db.connect(path)
    for column in db.LEGACY_TODO_COLUMNS:
        con.execute(f"ALTER TABLE todos ADD COLUMN {column} TEXT")
    con.execute("DELETE FROM meta WHERE key=?", (db.PROGRESS_MANAGER_FLAG,))
    ids = {"task": _todo(con, "KT 락", mgr_after_ids="9")}
    step = {"role": "step", "parent_id": ids["task"], "status": "doing"}
    ids["decision"] = _todo(con, "방식 고르기", mgr_kind="decision", mgr_status="open", mgr_options=OPTIONS,
                            mgr_recommend="b", mgr_session_id="s1", step_by="보조1", **step)
    ids["confirm"] = _todo(con, "보조 결과 확인", mgr_kind="action", mgr_status="confirm", **step)
    ids["closed"] = _todo(con, "끝난 결정", mgr_kind="decision", mgr_status="done", **{**step, "status": "done"})
    ids["spawned"] = _todo(con, "락 구현", **step)
    ids["child"] = _todo(con, "하위 할일", parent_id=ids["task"])
    for key in ("decision", "confirm", "closed", "spawned", "child"):
        _parent_edge(con, ids["task"], ids[key])
    con.execute("INSERT INTO sessions(claude_session_id, started_at, last_seen_at) VALUES('s1', ?, ?)", (T, T))
    record_past_run(con, 1, ids["spawned"], at=T)
    con.commit()
    con.close()
    db._MIGRATED.clear()
    return ids


class ManagerCutoverTest(unittest.TestCase):
    def setUp(self):
        self.path = temp_db_path()
        self.ids = make_step_db(self.path)
        self.con = db.connect(self.path)

    def tearDown(self):
        self.con.close()

    def row(self, todo_id):
        return self.con.execute("SELECT * FROM todos WHERE id=?", (todo_id,)).fetchone()

    def test_open_steps_become_envelopes_with_asks(self):
        for key, kind in (("decision", "decision"), ("confirm", "confirm")):
            env = self.row(self.ids[key])
            self.assertEqual((env["role"], env["parent_id"]), (ROLE_ASK, self.ids["task"]))
            ask = self.con.execute(
                "SELECT a.kind, a.status, a.question, s.todo_id, s.title FROM item_asks a"
                " JOIN stage_items i ON i.id = a.item_id JOIN todo_stages s ON s.id = i.stage_id WHERE a.id=?",
                (env["mgr_ask_id"],)).fetchone()
            self.assertEqual(tuple(ask), (kind, "open", env["title"], self.ids["task"], "결정·확인"))
        options = [tuple(r) for r in self.con.execute(
            "SELECT label, detail, recommended FROM ask_options WHERE ask_id=? ORDER BY seq",
            (self.row(self.ids["decision"])["mgr_ask_id"],))]
        self.assertEqual(options, [("가", None, 0), ("나", "느림", 1)])

    def test_closed_steps_and_their_edges_go_child_stays(self):
        self.assertIsNone(self.row(self.ids["closed"]))
        self.assertIsNone(self.row(self.ids["spawned"]))
        self.assertEqual(self.row(self.ids["child"])["parent_id"], self.ids["task"])
        edges = [int(r[0]) for r in self.con.execute("SELECT dst_id FROM edges WHERE relation='parent'")]
        self.assertEqual(edges, [self.ids["child"]])

    def test_step_session_history_moves_to_task(self):
        runs = self.con.execute(
            "SELECT s.todo_id, r.status FROM stage_item_runs r JOIN stage_items i ON i.id = r.item_id"
            " JOIN todo_stages s ON s.id = i.stage_id").fetchall()
        self.assertEqual([tuple(r) for r in runs], [(self.ids["task"], "done")])

    def test_step_columns_dropped_after_ids_kept(self):
        columns = {r["name"] for r in self.con.execute("PRAGMA table_info(todos)")}
        self.assertFalse(columns & set(db.LEGACY_TODO_COLUMNS))
        self.assertIn("role", columns)
        self.assertEqual(self.row(self.ids["task"])["mgr_after_ids"], "9")
        self.assertEqual(len(glob.glob(self.path + ".bak-progress-manager-*")), 1)

    def test_clean_db_is_left_alone(self):
        self.con.close()
        db._MIGRATED.clear()
        self.con = db.connect(self.path)
        self.assertEqual(self.con.execute("SELECT COUNT(*) FROM item_asks").fetchone()[0], 2)
        self.assertEqual(len(glob.glob(self.path + ".bak-progress-manager-*")), 1)

    def test_revived_step_rows_are_cleaned_again(self):
        step = _todo(self.con, "되살아난 단계", role="step", parent_id=self.ids["task"])
        self.con.commit()
        self.con.close()
        db._MIGRATED.clear()
        self.con = db.connect(self.path)
        self.assertIsNone(self.row(step))


class FreshDbTest(unittest.TestCase):
    def test_new_db_has_no_backup(self):
        path = temp_db_path()
        db.connect(path).close()
        self.assertEqual(glob.glob(path + ".bak-progress-manager-*"), [])


if __name__ == "__main__":
    unittest.main()

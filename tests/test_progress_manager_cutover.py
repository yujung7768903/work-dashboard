"""옛 매니저 칸·봉투·단계 행·item_asks → status 하나와 todo_asks"""
import glob
import json
import sqlite3
import unittest

from app import db
from tests.support import temp_db_path

T = "2026-12-01T00:00:00+00:00"
OPTIONS = json.dumps([{"key": "A", "label": "가"}, {"key": "B", "label": "나", "desc": "느림"}], ensure_ascii=False)
LEGACY_ASKS = """
DROP TABLE ask_options;
DROP TABLE todo_asks;
CREATE TABLE item_asks(
    id INTEGER PRIMARY KEY,
    item_id INTEGER NOT NULL REFERENCES stage_items(id) ON DELETE CASCADE,
    run_id INTEGER REFERENCES stage_item_runs(id),
    kind TEXT NOT NULL CHECK(kind IN ('decision','confirm')),
    question TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'open' CHECK(status IN ('open','answered','cancelled')),
    answer_option_id INTEGER REFERENCES ask_options(id),
    answer_text TEXT,
    answered_via TEXT,
    answered_at TEXT,
    delivered_at TEXT,
    version INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE TABLE ask_options(
    id INTEGER PRIMARY KEY,
    ask_id INTEGER NOT NULL REFERENCES item_asks(id) ON DELETE CASCADE,
    seq INTEGER NOT NULL,
    label TEXT NOT NULL,
    detail TEXT,
    recommended INTEGER NOT NULL DEFAULT 0 CHECK(recommended IN (0,1)),
    UNIQUE(ask_id, seq)
);
"""


def _todo(con, title, **cols):
    cols = {"category_id": 1, "title": title, "sort_order": 1, "created_at": T, "updated_at": T, **cols}
    return con.execute(
        f"INSERT INTO todos({', '.join(cols)}) VALUES({', '.join('?' * len(cols))})", tuple(cols.values())
    ).lastrowid


def _item(con, todo_id, title):
    stage = con.execute(
        "INSERT INTO todo_stages(todo_id, category_code, title, seq, created_at) VALUES(?, 'plan', '결정·확인',"
        " (SELECT COUNT(*) + 1 FROM todo_stages WHERE todo_id=?), ?)", (todo_id, todo_id, T)).lastrowid
    return con.execute("INSERT INTO stage_items(stage_id, title, seq, created_at) VALUES(?, ?, 1, ?)",
                       (stage, title, T)).lastrowid


def make_legacy_db(path):
    """옛 모양 — mgr_* 칸, 봉투(role='ask')·단계 행(role='step'), item_asks"""
    db.connect(path).close()
    db._MIGRATED.clear()
    con = sqlite3.connect(path)
    con.row_factory = sqlite3.Row
    con.executescript(LEGACY_ASKS)
    for column in db.LEGACY_TODO_COLUMNS:
        con.execute(f"ALTER TABLE todos ADD COLUMN {column} TEXT")
    ids = {
        "plain": _todo(con, "그냥 할일", note="맥락 글", mgr_next_step="다음에 할 것"),
        "decision": _todo(con, "방식 고르기", origin="manager", mgr_kind="decision", mgr_status="open",
                          mgr_detail="배경", mgr_options=OPTIONS, mgr_recommend="b", mgr_session_id="s1"),
        "action": _todo(con, "직접 할 일", origin="manager", mgr_kind="action", mgr_status="open"),
        "confirm": _todo(con, "끝냈다는 일", origin="manager", mgr_kind="action", mgr_status="confirm"),
        "invalid": _todo(con, "무효", origin="manager", mgr_kind="decision", mgr_status="invalid"),
        "review": _todo(con, "옛 확인 대기", status="review"),
        "closed_confirm": _todo(con, "대시보드에서 닫은 일", status="done", completed_at=T, origin="manager",
                                mgr_kind="action", mgr_status="confirm"),
        "task": _todo(con, "KT 락", status="doing"),
    }
    step = {"role": "step", "parent_id": ids["task"], "status": "doing"}
    ids["step"] = _todo(con, "보조 결과 확인", mgr_kind="action", mgr_status="confirm", **step)
    ids["spawned"] = _todo(con, "락 구현", **step)
    item = _item(con, ids["task"], "정렬 결정")
    first = con.execute("INSERT INTO item_asks(item_id, kind, question, created_at) VALUES(?, 'decision', '정렬?', ?)",
                        (item, T)).lastrowid
    con.execute("INSERT INTO ask_options(ask_id, seq, label) VALUES(?, 1, '이름순')", (first,))
    ids["envelope"] = _todo(con, "정렬?", role="ask", parent_id=ids["task"], mgr_kind="decision", mgr_status="open",
                            mgr_ask_id=first, mgr_session_id="s2", mgr_detail="정렬 배경")
    other = _item(con, ids["task"], "색 결정")
    second = con.execute("INSERT INTO item_asks(item_id, kind, question, created_at) VALUES(?, 'decision', '색?', ?)",
                         (other, T)).lastrowid
    ids["envelope2"] = _todo(con, "색?", role="ask", parent_id=ids["task"], mgr_kind="decision", mgr_status="open",
                             mgr_ask_id=second)
    ids["asks"] = (first, second)
    ids["finished"] = _todo(con, "끝낸 일", status="done")
    item = _item(con, ids["finished"], "끝난 확인")
    third = con.execute("INSERT INTO item_asks(item_id, kind, question, created_at) VALUES(?, 'confirm', '봤나?', ?)",
                        (item, T)).lastrowid
    _todo(con, "봤나?", role="ask", parent_id=ids["finished"], mgr_kind="action", mgr_status="confirm", mgr_ask_id=third)
    ids["carried"] = _todo(con, "연결된 일", status="doing")
    item = _item(con, ids["carried"], "결과 확인")
    fourth = con.execute("INSERT INTO item_asks(item_id, kind, question, created_at) VALUES(?, 'confirm', '결과?', ?)",
                         (item, T)).lastrowid
    _todo(con, "결과?", role="ask", parent_id=ids["carried"], mgr_kind="action", mgr_status="confirm", mgr_ask_id=fourth,
          mgr_notified_at="2026-12-02T10:00:00", mgr_updated_at="2026-12-02T09:00:00", mgr_open_target="https://x",
          mgr_reason="끝냄", mgr_handoff="1")
    ids["asks"] = (first, second, third, fourth)
    # 단계 행 아래 단계 행 — 상위 단계 행은 지워지므로 질문은 그 위 할일로
    outer = _todo(con, "배포 준비", role="step", parent_id=ids["finished"], status="done")
    ids["nested_closed"] = _todo(con, "정기 배포", role="step", parent_id=outer, mgr_kind="action", mgr_status="open")
    ids["nest_top"] = _todo(con, "중첩 단계 상위", status="doing")
    outer = _todo(con, "진행 중 단계", role="step", parent_id=ids["nest_top"], status="doing")
    _todo(con, "보조 확인", role="step", parent_id=outer, mgr_kind="action", mgr_status="confirm")
    con.commit()
    con.close()
    return ids


class StatusAsksCutoverTest(unittest.TestCase):
    def setUp(self):
        self.path = temp_db_path()
        self.ids = make_legacy_db(self.path)
        self.con = db.connect(self.path)

    def tearDown(self):
        self.con.close()

    def row(self, todo_id):
        return self.con.execute("SELECT * FROM todos WHERE id=?", (todo_id,)).fetchone()

    def open_ask(self, todo_id):
        return self.con.execute("SELECT * FROM todo_asks WHERE todo_id=? AND status='open'", (todo_id,)).fetchone()

    def test_statuses(self):
        expected = {"plain": "todo", "decision": "pending_decision", "action": "pending_confirm", "confirm": "pending_confirm",
                    "invalid": "invalid", "review": "doing", "task": "pending_confirm"}
        self.assertEqual({key: self.row(self.ids[key])["status"] for key in expected}, expected)

    def test_direct_decision_keeps_detail_and_options(self):
        ask = self.open_ask(self.ids["decision"])
        self.assertEqual((ask["kind"], ask["question"], ask["session_id"]), ("decision", "배경", "s1"))
        options = [tuple(r) for r in self.con.execute(
            "SELECT label, detail, recommended FROM ask_options WHERE ask_id=? ORDER BY seq", (ask["id"],))]
        self.assertEqual(options, [("가", None, 0), ("나", "느림", 1)])

    def test_step_takes_task_slot_and_item_asks_spill_to_child_todos(self):
        ask = self.open_ask(self.ids["task"])
        self.assertEqual((ask["kind"], ask["question"]), ("confirm", "보조 결과 확인"))
        first, second = self.ids["asks"][:2]
        for ask_id, envelope in ((first, "envelope"), (second, "envelope2")):
            moved = self.con.execute("SELECT * FROM todo_asks WHERE id=?", (ask_id,)).fetchone()
            self.assertEqual(moved["todo_id"], self.ids[envelope], "봉투 행이 하위 할일이 된다")
            child = self.row(self.ids[envelope])
            self.assertEqual((child["role"], child["parent_id"], child["status"]),
                             (None, self.ids["task"], "pending_decision"))
            self.assertEqual(moved["prev_status"], "done")
        moved = self.con.execute("SELECT * FROM todo_asks WHERE id=?", (first,)).fetchone()
        self.assertEqual((moved["question"], moved["session_id"]), ("정렬?\n\n정렬 배경", "s2"))
        self.assertEqual([r[0] for r in self.con.execute("SELECT label FROM ask_options WHERE ask_id=?", (first,))],
                         ["이름순"])

    def test_user_direct_action_opens_action_ask(self):
        self.assertEqual(self.open_ask(self.ids["action"])["kind"], "action")

    def test_finished_todo_stays_done_and_its_ask_is_cancelled(self):
        ask = self.con.execute("SELECT status FROM todo_asks WHERE id=?", (self.ids["asks"][2],)).fetchone()
        self.assertEqual((self.row(self.ids["finished"])["status"], ask["status"]), ("done", "cancelled"))

    def test_envelope_fields_carry_and_question_is_not_newer_than_notice(self):
        row = self.row(self.ids["carried"])
        self.assertEqual((row["mgr_notified_at"], row["mgr_open_target"], row["mgr_reason"], row["mgr_handoff"]),
                         ("2026-12-02T10:00:00", "https://x", "끝냄", "1"))
        view = self.con.execute("SELECT updated_at, notified_at FROM manager_tasks WHERE id=?",
                                (self.ids["carried"],)).fetchone()
        self.assertLessEqual(view["updated_at"], view["notified_at"], "이관만으로 '전한 뒤 바뀜'이 되지 않는다")

    def test_old_columns_tables_and_rows_go(self):
        columns = {r["name"] for r in self.con.execute("PRAGMA table_info(todos)")}
        self.assertFalse(columns & set(db.LEGACY_TODO_COLUMNS))
        tables = {r[0] for r in self.con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertNotIn("item_asks", tables)
        self.assertIsNone(self.row(self.ids["step"]))
        self.assertIsNone(self.row(self.ids["spawned"]))
        self.assertEqual(self.con.execute("SELECT COUNT(*) FROM todos WHERE role IS NOT NULL").fetchone()[0], 0)
        self.assertIn("todo_asks", self.con.execute(
            "SELECT sql FROM sqlite_master WHERE name='ask_options'").fetchone()[0])

    def test_backup_and_legacy_text_dump(self):
        [backup] = glob.glob(self.path + ".bak-status-asks-*[0-9]")
        with open(f"{backup}-legacy-text.json", encoding="utf-8") as handle:
            dumped = {row["id"]: row for row in json.load(handle)}
        plain = dumped[self.ids["plain"]]
        self.assertEqual((plain["note"], plain["mgr_next_step"]), ("맥락 글", "다음에 할 것"))
        self.assertEqual(dumped[self.ids["decision"]]["mgr_detail"], "배경")
        envelope = next(row for row in dumped.values() if row.get("role") == "ask" and row["parent_id"] == self.ids["carried"])
        self.assertEqual((envelope["mgr_notified_at"], envelope["mgr_open_target"]), ("2026-12-02T10:00:00", "https://x"))

    def test_nested_step_asks_move_to_nearest_remaining_todo(self):
        refs = self.con.execute("SELECT todo_id, status FROM todo_asks WHERE question IN ('정기 배포', '보조 확인')"
                                " ORDER BY question").fetchall()
        self.assertEqual([tuple(r) for r in refs], [(self.ids["nest_top"], "open"), (self.ids["finished"], "cancelled")])
        self.assertEqual(self.row(self.ids["nest_top"])["status"], "pending_confirm")
        self.assertEqual(self.con.execute("PRAGMA foreign_key_check(todo_asks)").fetchall(), [])

    def test_todo_closed_on_dashboard_stays_closed_without_ask(self):
        row = self.row(self.ids["closed_confirm"])
        self.assertEqual((row["status"], row["completed_at"]), ("done", T))
        self.assertIsNone(self.open_ask(self.ids["closed_confirm"]))

    def test_manager_todo_own_ask_closes_todo_when_answered(self):
        for key in ("confirm", "action", "decision"):
            self.assertEqual(self.open_ask(self.ids[key])["prev_status"], "done", key)
        self.assertNotEqual(self.open_ask(self.ids["task"])["prev_status"], "done", "단계 행에서 올라온 확인은 상위를 끝내지 않음")

    def test_runs_once(self):
        self.con.close()
        db._MIGRATED.clear()
        self.con = db.connect(self.path)
        self.assertEqual(len(glob.glob(self.path + ".bak-status-asks-*[0-9]")), 1)

    def test_manager_view_reads_new_columns(self):
        row = self.con.execute("SELECT * FROM manager_tasks WHERE id=?", (self.ids["decision"],)).fetchone()
        self.assertEqual((row["status"], row["ask_kind"], row["detail"], row["recommend"]),
                         ("pending_decision", "decision", "배경", "B"))


class FreshDbTest(unittest.TestCase):
    def test_new_db_has_no_backup(self):
        path = temp_db_path()
        db.connect(path).close()
        self.assertEqual(glob.glob(path + ".bak-*"), [])


if __name__ == "__main__":
    unittest.main()

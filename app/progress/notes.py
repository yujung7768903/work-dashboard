"""planner 알림 — 작업자 수행 끝남·비정상 종료·멈춤·조건 확인 시각을 planner 에 전할 거리로 남김

전달은 먼저 닿는 하나: 작업자 SendMessage → planner 입력 훅 → 꺼진 planner 되살리기 → 매니저. 받으면 delivered_at
"""
from datetime import datetime, timedelta, timezone

from app.db import now
from app.progress.plan import PLANNER_ITEM, PLANNER_STAGE, live_planner, planner_runs
from app.progress.tx import write

KINDS = ("run_finished", "worker_ended", "stalled", "check_condition", "request")
STALL_SEC = 2 * 3600  # 작업자 세션 마지막 활동 뒤 이만큼 조용하면 멈춤
WAIT_CHECK_SEC = 3600  # 조건 대기 항목 확인 알림 간격

SCHEMA = f"""
CREATE TABLE IF NOT EXISTS planner_notes(
  id INTEGER PRIMARY KEY,
  todo_id INTEGER NOT NULL REFERENCES todos(id) ON DELETE CASCADE,
  item_id INTEGER REFERENCES stage_items(id) ON DELETE CASCADE,
  run_id INTEGER REFERENCES stage_item_runs(id) ON DELETE CASCADE,
  kind TEXT NOT NULL CHECK (kind IN {KINDS}),
  body TEXT NOT NULL,
  created_at TEXT NOT NULL,
  delivered_at TEXT,
  delivered_via TEXT
);
CREATE INDEX IF NOT EXISTS planner_notes_undelivered ON planner_notes(todo_id, delivered_at);
"""
# planner 항목·이전 기록 단계(참여)를 빼는 조건 — 작업자가 맡는 세부 할일만
WORK_ITEM = "s.is_record=0 AND NOT (s.category_code=? AND s.title=? AND i.title=?)"


def migrate(con):
    con.executescript(SCHEMA)
    con.commit()
    _widen_kinds(con)


def _widen_kinds(con):
    """종류가 늘기 전에 만든 표는 CHECK 가 새 종류를 막는다 → 같은 행으로 다시 만듦"""
    old = con.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='planner_notes'").fetchone()[0]
    if all(f"'{kind}'" in old for kind in KINDS):
        return
    create, _, index = SCHEMA.strip().partition(";")
    columns = "id, todo_id, item_id, run_id, kind, body, created_at, delivered_at, delivered_via"
    with write(con):
        con.execute(create.replace("planner_notes(", "planner_notes_new(", 1))
        con.execute(f"INSERT INTO planner_notes_new({columns}) SELECT {columns} FROM planner_notes")
        con.execute("DROP TABLE planner_notes")
        con.execute("ALTER TABLE planner_notes_new RENAME TO planner_notes")
        con.execute(index)


def add(con, todo_id, kind, body, item_id=None, run_id=None):
    with write(con):
        return con.execute(
            "INSERT INTO planner_notes(todo_id, item_id, run_id, kind, body, created_at) VALUES(?,?,?,?,?,?)",
            (todo_id, item_id, run_id, kind, body, now()),
        ).lastrowid


def on_run_finished(con, run_id):
    """planner 가 아닌 세션·서브에이전트의 수행이 끝나면 알림 → 알림 id. planner 자신이 끝낸 것은 None"""
    row = _run(con, run_id)
    if not row or row["is_record"] or _is_planner_item(row):
        return None
    if row["executor"] == "session" and row["session_id"] == live_planner(con, row["todo_id"]):
        return None
    tail = row["result"] if row["status"] == "done" else row["fail_reason"]
    body = f"세부 할일 {row['item_id']} 「{row['title']}」 {row['status']}" + (f": {tail}" if tail else "")
    return add(con, row["todo_id"], "run_finished", body, row["item_id"], run_id)


def on_session_end(con, session_id):
    """작업자 세션이 running 수행을 남긴 채 끝남 → 알림 id 목록. 수행 상태를 바꾸기 전에 부른다"""
    rows = con.execute(
        "SELECT r.id FROM stage_item_runs r JOIN stage_items i ON i.id = r.item_id JOIN todo_stages s ON s.id = i.stage_id"
        f" WHERE r.session_id=? AND r.status='running' AND {WORK_ITEM}",
        (session_id, *PLANNER_STAGE, PLANNER_ITEM),
    ).fetchall()
    out = []
    for (run_id,) in rows:
        row = _run(con, run_id)
        if any(run["session_id"] == session_id for run in planner_runs(con, row["todo_id"])):
            continue  # planner 가 직접 하던 항목 — 알릴 상대가 자신이다
        out.append(add(con, row["todo_id"], "worker_ended",
                       f"세부 할일 {row['item_id']} 「{row['title']}」 작업자 세션이 수행 {run_id} 을 끝내지 않고 종료됨",
                       row["item_id"], run_id))
    return out


def watch(con, at=None):
    """tracker 점검 — 멈춘 작업자 수행·조건 확인 시각 → 새 알림 id 목록"""
    at = at or datetime.now(timezone.utc)
    stall_before = (at - timedelta(seconds=STALL_SEC)).isoformat(timespec="seconds")
    check_before = (at - timedelta(seconds=WAIT_CHECK_SEC)).isoformat(timespec="seconds")
    out = []
    for row in con.execute(
            "SELECT r.id FROM stage_item_runs r JOIN stage_items i ON i.id = r.item_id JOIN todo_stages s ON s.id = i.stage_id"
            " JOIN sessions x ON x.id = r.session_id JOIN todos t ON t.id = s.todo_id"
            f" WHERE r.status='running' AND r.executor='session' AND {WORK_ITEM} AND t.status <> 'done'"
            " AND x.last_seen_at < ? AND NOT EXISTS (SELECT 1 FROM planner_notes n WHERE n.run_id = r.id AND n.kind='stalled')",
            (*PLANNER_STAGE, PLANNER_ITEM, stall_before)).fetchall():
        run = _run(con, row[0])
        if run["session_id"] == live_planner(con, run["todo_id"]):
            continue  # planner 자신이 직접 하는 항목 — planner 가 안다
        out.append(add(con, run["todo_id"], "stalled",
                       f"세부 할일 {run['item_id']} 「{run['title']}」 수행 {run['id']} 이 {STALL_SEC // 3600}시간 넘게 진행 없음",
                       run["item_id"], run["id"]))
    for item in con.execute(
            "SELECT i.id, i.title, i.wait_check, s.todo_id FROM stage_items i JOIN todo_stages s ON s.id = i.stage_id"
            " JOIN todos t ON t.id = s.todo_id WHERE i.wait_check IS NOT NULL AND i.skip_reason IS NULL"
            " AND t.status <> 'done' AND NOT EXISTS (SELECT 1 FROM stage_item_runs r WHERE r.item_id = i.id"
            "   AND r.status IN ('running','done','failed'))"
            " AND NOT EXISTS (SELECT 1 FROM planner_notes n WHERE n.item_id = i.id AND n.kind='check_condition'"
            "   AND n.created_at >= ?)", (check_before,)).fetchall():
        out.append(add(con, item["todo_id"], "check_condition",
                       f"조건 대기 세부 할일 {item['id']} 「{item['title']}」 확인: {item['wait_check']}"
                       f" — 충족이면 수행을 시작·완료로 남김", item["id"]))
    return out


def undelivered(con, todo_id=None):
    """안 받은 알림 [{id, todo_id, kind, body, created_at}] (오래된 순)"""
    where, args = ("AND todo_id=?", (todo_id,)) if todo_id is not None else ("", ())
    return [dict(r) for r in con.execute(
        f"SELECT id, todo_id, item_id, run_id, kind, body, created_at FROM planner_notes WHERE delivered_at IS NULL {where}"
        " ORDER BY id", args)]


def mark_delivered(con, ids, via):
    with write(con):
        return con.execute(
            f"UPDATE planner_notes SET delivered_at=?, delivered_via=? WHERE delivered_at IS NULL AND id IN"
            f" ({','.join('?' * len(ids))})", (now(), via, *ids)).rowcount if ids else 0


def render(rows):
    """planner 에 넣을 글"""
    lines = ["# planner 알림"] + [f"- [알림 {r['id']}] {r['body']}" for r in rows]
    return "\n".join(lines)


def _run(con, run_id):
    row = con.execute(
        "SELECT r.*, i.title, s.todo_id, s.is_record, s.category_code, s.title AS stage_title"
        " FROM stage_item_runs r JOIN stage_items i ON i.id = r.item_id JOIN todo_stages s ON s.id = i.stage_id"
        " WHERE r.id=?", (run_id,)).fetchone()
    return dict(row) if row else None


def _is_planner_item(row):
    return (row["category_code"], row["stage_title"]) == PLANNER_STAGE and row["title"] == PLANNER_ITEM

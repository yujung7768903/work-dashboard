"""매니저 탭 '후보 할일' — 지금 일이 끝나면 다음에 무엇을 할지. 대기열(app/ranking/queue.py) 순서로 전부.

후보: 할일(role 이 NULL) 중 상태가 todo·doing 이고, 기다리는 것이 없고, 지금 살아 있는 세션이 잡고
있지 않은 것. 기다리는 할일은 후보에서 빼고 건수만 센다(머리의 '대기 중 N건').

기다림 — 그 할일 행이:
- 결정·확인 대기: status 가 pending_decision·pending_confirm (열린 질문)
- 권한·외부 조건 대기: mgr_blocked 가 permission·external
- 선행 대기(대시보드): 확정된 선행 연결(edges precedes, 앞 → 뒤)의 앞 할일이 아직 done 이 아님

일하는 중: 할일을 working·idle 세션이 잡고 있음(session_todos — todos.ids_claimed_by_others 와 같은 판정).
idle 은 STALE_IDLE_HOURS 가 지나면 sweep 이 ended 로 내리므로 오래 멈춘 세션은 저절로 빠진다
"""
from app.constants import EDGE_CONFIRMED, NODE_TODO, REL_PRECEDES
from app.ranking import queue
from app.repositories import todos as todo_repo

ACTIVE = ("todo", "doing")
PENDING = ("pending_decision", "pending_confirm")
WAIT_BLOCKS = ("permission", "external")  # 매니저 tasks.BLOCKED_PERMISSION·BLOCKED_EXTERNAL


def snapshot(con):
    """{"items": [{id, title, status, priority, priority_max, level}], "waiting": 기다리는 할일 수}.
    level 은 마감까지 반영한 우선순위 단계(미정 0) — 화면이 이 값으로 묶는다.
    priority_max 는 열린 할일(todo·doing) 중 최고 — 보드·결정 대기 줄과 같은 '2/3' 표시의 분모"""
    if con is None:
        return {"items": [], "waiting": 0}
    columns = {row["name"] for row in con.execute("PRAGMA table_info(todos)")}
    has_role = "role" in columns
    rows = [
        dict(row)
        for row in con.execute(
            "SELECT t.* FROM todos t"
            f" WHERE t.status IN (?, ?, ?, ?){' AND t.role IS NULL' if has_role else ''}",
            ACTIVE + PENDING,
        )
    ]
    for row in rows:
        row["level"] = queue.effective_priority(row["priority"], row.get("mgr_due_at"))
    rows.sort(key=_queue_order)
    preceded = _preceded(con)
    claimed = todo_repo.ids_claimed_by_others(con)
    items, waiting = [], 0
    for row in rows:
        if _waits(row) or row["id"] in preceded:
            waiting += 1
            continue
        if row["id"] in claimed:
            continue
        items.append(
            {
                "id": row["id"],
                "title": row["title"],
                "status": row["status"],
                "priority": row["priority"],
                "level": row["level"],
            }
        )
    top = max((row["priority"] for row in rows if row["priority"] is not None and row["status"] in ACTIVE), default=None)
    for item in items:
        item["priority_max"] = top
    return {"items": items, "waiting": waiting}


def _queue_order(row):
    pos = row.get("queue_pos")
    return -row["level"], pos is None, pos or 0, row["id"]


def _waits(row):
    return row["status"] in PENDING or row.get("mgr_blocked") in WAIT_BLOCKS


def _preceded(con):
    """확정된 선행 연결에서 앞 할일이 끝나지 않은 뒤 할일 id"""
    rows = con.execute(
        "SELECT e.dst_id FROM edges e JOIN todos a ON a.id = CAST(e.src_id AS INTEGER)"
        " WHERE e.relation=? AND e.state=? AND e.src_kind=? AND e.dst_kind=? AND a.status NOT IN ('done', 'invalid')",
        (REL_PRECEDES, EDGE_CONFIRMED, NODE_TODO, NODE_TODO),
    )
    return {int(row["dst_id"]) for row in rows if str(row["dst_id"]).isdigit()}

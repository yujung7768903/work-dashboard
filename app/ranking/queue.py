"""대기열 — 유효 우선순위 DESC, queue_pos, id"""
from datetime import date, timedelta

OPEN = "status NOT IN ('done','invalid')"
URGENT, CRITICAL = 3, 4
URGENT_BUSINESS_DAYS = 2  # 마감까지 이 영업일 안이면 최소 URGENT


def deadline_floor(due, today=None):
    """마감 하한: 지남 4, 영업일 2일 안 3, 그 밖 0. 영업일은 주말만 뺌"""
    try:
        due = date.fromisoformat(str(due)[:10])
    except ValueError:
        return 0
    today = today or date.today()
    if due < today:
        return CRITICAL
    days, cur = 0, today
    while cur < due and days <= URGENT_BUSINESS_DAYS:
        cur += timedelta(days=1)
        days += cur.weekday() < 5
    return URGENT if days <= URGENT_BUSINESS_DAYS else 0


def effective_priority(priority, due, today=None):
    """정렬용 단계 — 저장하지 않음. 미정(NULL)은 0"""
    return max(priority or 0, deadline_floor(due, today) if due else 0)


def register(con):
    """SQL 함수 eff_priority(priority, due_at)"""
    con.create_function("eff_priority", 2, effective_priority)


def level_rows(con, level, exclude=None):
    """그 단계의 열린 할일 줄 순서대로 — [(id, queue_pos)]"""
    rows = con.execute(
        f"SELECT id, priority, mgr_due_at, queue_pos FROM todos WHERE {OPEN} AND COALESCE(role, '') = '' AND id IS NOT ?",
        (exclude,),
    ).fetchall()
    same = [(r[0], r[3]) for r in rows if effective_priority(r[1], r[2]) == level]
    return sorted(same, key=lambda r: (r[1] is None, r[1] or 0, r[0]))


def tail_pos(con, level, todo_id):
    """그 단계 줄 맨 뒤 자리. 단계가 비었으면 None(그대로)"""
    rows = [pos for _, pos in level_rows(con, level, todo_id) if pos is not None]
    return max(rows) + 1 if rows else None


def before_pos(con, level, todo_id, before):
    """before 바로 앞 자리 — 앞 할일과의 중간값. before 가 그 단계에 없으면 맨 뒤. 틈이 없으면 그 단계를 다시 번호 매김"""
    ids = [r[0] for r in level_rows(con, level, todo_id)]
    if before not in ids:
        return tail_pos(con, level, todo_id)
    pos = _between(level_rows(con, level, todo_id), ids.index(before))
    if pos is None:
        renumber(con, level, todo_id)
        pos = _between(level_rows(con, level, todo_id), ids.index(before))
    return pos


def _between(rows, i):
    nxt = rows[i][1]
    prev = rows[i - 1][1] if i > 0 else (nxt - 2 if nxt is not None else None)
    if nxt is None or prev is None or prev >= nxt:
        return None
    mid = (prev + nxt) / 2
    return None if mid in (prev, nxt) else mid


def renumber(con, level, exclude=None):
    """그 단계 줄을 지금 순서대로 1,2,3…"""
    for n, (tid, _) in enumerate(level_rows(con, level, exclude), 1):
        con.execute("UPDATE todos SET queue_pos=? WHERE id=?", (n, tid))


def position(con, todo_id):
    """자기 단계 줄에서의 자리 → (단계, 몇 번째, 줄 길이, 바로 뒤 할일 id)"""
    row = con.execute("SELECT priority, mgr_due_at FROM todos WHERE id=?", (todo_id,)).fetchone()
    level = effective_priority(row[0], row[1])
    ids = [r[0] for r in level_rows(con, level)]
    if todo_id not in ids:
        return level, None, len(ids), None
    i = ids.index(todo_id)
    return level, i + 1, len(ids), ids[i + 1] if i + 1 < len(ids) else None


def defer(con, todo_id):
    """같은 단계 줄 맨 뒤로 → 새 queue_pos"""
    row = con.execute("SELECT priority, mgr_due_at FROM todos WHERE id=?", (todo_id,)).fetchone()
    if row is None:
        return None
    pos = tail_pos(con, effective_priority(row[0], row[1]), todo_id)
    if pos is not None:
        con.execute("UPDATE todos SET queue_pos=? WHERE id=?", (pos, todo_id))
        con.commit()
    return pos

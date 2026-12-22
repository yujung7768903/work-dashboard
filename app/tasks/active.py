"""진행 중인 할일 — 살아 있는 세션이 맡고 있는 할일마다 한 줄. 매니저 탭 표와 트리 탭 왼쪽 막대가 같이 쓴다

맡고 있다 = 그 세션에 running 수행이 있음(session_repo.link_todo 가 만든다). 생사는 sessions.state 가 아니라
`claude agents` 로 본다 — 종료 훅 없이 죽은 세션은 DB 에 working 으로 남는다
"""
from app import progress
from app.constants import CLOSED_STATUSES, STATUS_DOING, STATUS_TODO
from app.sessions import session_message


def active_tasks(con, agents_fn=None):
    """[{id, title, priority, priority_max, items, progress, started_at, sessions}] — 우선순위 높은 순, 같으면 최근 시작 순"""
    if con is None:
        return []
    alive = {row["sessionId"]: row for row in (agents_fn or session_message.agent_rows)() if session_message.is_alive(row)}
    if not alive:
        return []
    found = {}
    for row in _open_runs(con, list(alive)):
        todo = found.setdefault(row["todo_id"], {
            "id": row["todo_id"], "title": row["title"], "priority": row["priority"],
            "started_at": row["started_at"], "sessions": [],
        })
        todo["started_at"] = min(todo["started_at"], row["started_at"])
        name = alive[row["claude_session_id"]].get("name") or row["claude_session_id"][:8]
        if name not in todo["sessions"]:
            todo["sessions"].append(name)
    top = con.execute(
        "SELECT MAX(priority) FROM todos WHERE status IN (?,?)", (STATUS_TODO, STATUS_DOING)
    ).fetchone()[0]
    for todo in found.values():
        todo["priority_max"] = top
        todo.update(progress.work_summary(con, todo["id"]))
    recent = sorted(found.values(), key=lambda todo: todo["started_at"], reverse=True)
    return sorted(recent, key=lambda todo: -(todo["priority"] or 0))


def _open_runs(con, claude_session_ids):
    marks = ",".join("?" * len(claude_session_ids))
    closed = ",".join("?" * len(CLOSED_STATUSES))
    return con.execute(
        "SELECT x.claude_session_id, t.id AS todo_id, t.title, t.priority, r.started_at"
        " FROM stage_item_runs r JOIN sessions x ON x.id = r.session_id"
        " JOIN stage_items i ON i.id = r.item_id JOIN todo_stages s ON s.id = i.stage_id"
        " JOIN todos t ON t.id = s.todo_id"
        f" WHERE r.status='running' AND x.claude_session_id IN ({marks}) AND t.status NOT IN ({closed})"
        " ORDER BY r.started_at, r.id",
        (*claude_session_ids, *CLOSED_STATUSES),
    ).fetchall()

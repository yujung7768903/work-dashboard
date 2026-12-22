"""planner 알림 전달 — 입력 훅, 살아 있는 세션 소켓, 꺼진 planner 되살리기, 매니저 중 먼저 닿는 하나"""
import os

from app import progress
from app.db import meta_get, meta_set
from app.errors import Validation
from app.progress import notes
from app.progress.plan import PLANNER_ITEM, PLANNER_STAGE
from app.repositories import sessions as session_repo
from app.services import session_message

RESUME_KEY = "planner_resume:{todo}"  # meta — 꺼진 planner 를 마지막으로 되살리려 한 시각
RESUME_EVERY_SEC = 3600
MANAGER_GRACE_SEC = 300  # 작업자 SendMessage 가 먼저 닿을 틈. 그 뒤에도 안 받았으면 매니저 몫


def pending_notes(con, claude_session_id):
    """이 세션이 살아 있는 planner 인 할일의 안 받은 알림 글. 넣으면 받은 것으로 찍음"""
    session = session_repo.find(con, claude_session_id)
    if not session:
        return ""
    rows = [n for n in notes.undelivered(con) if progress.live_planner(con, n["todo_id"]) == session["id"]]
    if not rows:
        return ""
    notes.mark_delivered(con, [r["id"] for r in rows], "hook")
    return notes.render(rows)


def wake_dead_planners(con, resume=None, at=None):
    """안 받은 알림이 있는데 planner 가 꺼진 할일 → 마지막 planner 를 `claude --resume --bg` 로 되살려 전함.
    → [{todo_id, session_id, notes}]. 할일마다 RESUME_EVERY_SEC 에 한 번만 시도"""
    from datetime import datetime, timezone
    at = at or datetime.now(timezone.utc)
    resume = resume or _resume
    out = []
    by_todo = {}
    for row in notes.undelivered(con):
        by_todo.setdefault(row["todo_id"], []).append(row)
    for todo_id, rows in by_todo.items():
        if progress.live_planner(con, todo_id) is not None:
            continue
        key = RESUME_KEY.format(todo=todo_id)
        last = meta_get(con, key)
        if last and (at - datetime.fromisoformat(last)).total_seconds() < RESUME_EVERY_SEC:
            continue
        planner_row = last_planner(con, todo_id)
        if not planner_row:
            continue
        meta_set(con, key, at.isoformat(timespec="seconds"))
        con.commit()
        if resume(planner_row["claude_session_id"], notes.render(rows), planner_row["cwd"]):
            notes.mark_delivered(con, [r["id"] for r in rows], "resume")
            out.append({"todo_id": todo_id, "session_id": planner_row["claude_session_id"], "notes": len(rows)})
    return out


def manager_notes(con, at=None):
    """살아 있는 planner 가 아직 안 받은 알림(유예 지난 것) → 매니저가 SendMessage 로 넣을 거리
    [{todo_id, planner_session_id, note_ids, text}]"""
    from datetime import datetime, timedelta, timezone
    at = at or datetime.now(timezone.utc)
    cutoff = (at - timedelta(seconds=MANAGER_GRACE_SEC)).isoformat(timespec="seconds")
    by_todo = {}
    for row in notes.undelivered(con):
        if row["created_at"] <= cutoff:
            by_todo.setdefault(row["todo_id"], []).append(row)
    out = []
    for todo_id, rows in by_todo.items():
        live = progress.live_planner(con, todo_id)
        if live is None:
            continue
        sid = con.execute("SELECT claude_session_id FROM sessions WHERE id=?", (live,)).fetchone()[0]
        out.append({"todo_id": todo_id, "planner_session_id": sid, "note_ids": [r["id"] for r in rows],
                    "text": notes.render(rows)})
    return out


def push(con, session_row_id, text, send=None):
    """떠 있는 세션에 글을 바로 넣음 → 닿았으면 True. 꺼진 세션은 되살리지 않고, 열린 선택창도 닫지 않음"""
    try:
        (send or session_message.send)(con, session_row_id, text, priority=session_message.PRIORITY_NEXT, resume=_no_resume)
    except (Validation, OSError):
        return False
    return True


def push_notes(con, at=None, send=None):
    """유예가 지난 알림을 살아 있는 planner 에 넣음 → 전한 알림 수"""
    delivered = 0
    for row in manager_notes(con, at=at):
        planner_row = session_repo.find(con, row["planner_session_id"])
        if push(con, planner_row["id"], row["text"], send=send):
            delivered += notes.mark_delivered(con, row["note_ids"], "socket")
    return delivered


def _no_resume(*_):
    return {"error": "떠 있는 세션에만 전함"}


def last_planner(con, todo_id):
    row = con.execute(
        "SELECT x.claude_session_id, x.cwd FROM stage_item_runs r JOIN stage_items i ON i.id = r.item_id"
        " JOIN todo_stages s ON s.id = i.stage_id JOIN sessions x ON x.id = r.session_id"
        " WHERE s.todo_id=? AND s.category_code=? AND s.title=? AND i.title=? AND s.is_record=0"
        " ORDER BY r.started_at DESC, r.id DESC LIMIT 1",
        (todo_id, *PLANNER_STAGE, PLANNER_ITEM),
    ).fetchone()
    return dict(row) if row else None


def _resume(claude_session_id, text, cwd):
    """꺼진 세션을 같은 id 로 백그라운드에서 이어 감. 기동이 되면 True"""
    import subprocess
    from app.services import claude_jobs
    try:
        result = subprocess.run(
            [claude_jobs.CLAUDE_BIN, "--resume", claude_session_id, "--bg", text],
            cwd=cwd if cwd and os.path.isdir(cwd) else None, capture_output=True, text=True,
            timeout=claude_jobs.CLAUDE_LAUNCH_TIMEOUT_SEC,
        )
    except Exception:
        return False
    return result.returncode == 0

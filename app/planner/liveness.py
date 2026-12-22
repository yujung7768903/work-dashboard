"""세션 생사 — DB 상태를 실제로 떠 있는 세션에 맞춤. 종료 훅 없이 죽은 세션은 DB 에 working 으로 남는다"""
import subprocess
from datetime import datetime, timedelta, timezone

from app import progress
from app.constants import STATE_ENDED
from app.repositories import sessions as session_repo
from app.sessions import session_message

# `claude -p` 처럼 목록에 안 나오는 세션을 도는 중에 끝내지 않을 여유
DEAD_AFTER = timedelta(minutes=10)


def end_dead_sessions(con, agents_fn=None, at=None):
    """목록에 없고 한동안 조용한 세션을 ended 로 → 끝낸 claude_session_id 목록. 목록을 못 읽으면 아무것도 안 함"""
    alive = _alive(agents_fn)
    if alive is None:
        return []
    before = ((at or datetime.now(timezone.utc)) - DEAD_AFTER).isoformat(timespec="seconds")
    dead = [sid for (sid,) in con.execute(
        "SELECT claude_session_id FROM sessions WHERE state<>? AND last_seen_at<?", (STATE_ENDED, before)
    ) if sid not in alive]
    for sid in dead:
        session_repo.set_state(con, sid, STATE_ENDED)
    return dead


def live_planner(con, todo_id, agents_fn=None):
    """실제로 떠 있는 planner 세션 {id, claude_session_id, cwd, agent: claude agents 행|None}. 없으면 None.
    DB 에만 살아 있던 planner 는 끝난 것으로 정리"""
    row_id = progress.live_planner(con, todo_id)
    if row_id is None:
        return None
    session = session_repo.get_by_row_id(con, row_id)
    alive = _alive(agents_fn)
    if alive is not None and session["claude_session_id"] not in alive:
        session_repo.set_state(con, session["claude_session_id"], STATE_ENDED)
        return None
    return {**session, "agent": (alive or {}).get(session["claude_session_id"])}


def _alive(agents_fn):
    try:
        rows = (agents_fn or session_message.agent_rows)()
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    return {row["sessionId"]: row for row in rows if session_message.is_alive(row)}

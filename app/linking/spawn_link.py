"""매니저 spawn 이 띄운 보조 세션을 할일 그래프에 잇는다.

보조 세션이 스스로 분류·할일 연결을 하게 두면 조사·분석 일은 '단발 조회' 로 보고 할일을 만들지 않아
(11-11~16 비매니저 보조 99개 중 83개) 트리에서 그 일과 맥락이 통째로 사라졌다. 그래서 띄우는 쪽이:
1) 출처(원래 세션·매니저 할일)를 남기고 — 원래 세션이 잡고 있던 할일이 새 할일의 상위(계기) 제안이 된다
2) 수행 행으로 잇는다 — 세부 할일(item_id)을 주면 그 항목의 수행, 매니저 할일에서 띄웠으면 그 할일에 claim,
   둘 다 아니면 할일을 새로 만들어 claim
매니저는 이 모듈을 import 해 부른다(~/work/manager manager.py _launch)
"""
import re

from app.constants import (
    SPAWN_NOTE_CHARS,
    SPAWN_TODO_MARK,
)
from app import progress
from app.db import UNIFIED_FLAG, meta_get
from app.errors import Validation
from app.repositories import graph as graph_repo
from app.repositories import sessions as session_repo
from app.repositories import todos as todo_repo
from app import planner

HELPER_PREFIX = re.compile(r"^보조\d+\s*\|\s*")


def on_spawn(con, claude_session_id, title, origin_session_id=None, manager_task_id=None, detail=None, item_id=None,
             lookup=False):
    """출처를 남기고 수행 행으로 잇는다 → 그 세션의 할일. 이미 할일을 잡은 세션이면 새로 만들지 않는다.
    lookup(조회 보조)은 매니저 할일의 planner 가 되지 않고 참여로만 잇는다"""
    if not session_repo.find(con, claude_session_id):
        session_repo.register(con, claude_session_id)
    # 출처를 먼저 적어야 아래 연결(link_todo)이 원래 세션의 할일을 상위 제안으로 잇는다
    graph_repo.record_spawn(con, claude_session_id, origin_session_id, manager_task_id, title)
    if item_id is not None:
        return _spawn_item(con, claude_session_id, int(item_id))
    linked = session_repo.linked_todo_ids(con, claude_session_id)
    if linked:
        return todo_repo.get(con, linked[-1])
    task = _manager_task(con, manager_task_id)
    if task:
        session_repo.link_todo(con, claude_session_id, task["id"], as_planner=not lookup)
        if not lookup:
            # 매니저가 기동 프롬프트에 planner.guide 를 넣어 띄운다 — 첫 입력 훅이 또 넣지 않게
            planner.mark_guided(con, claude_session_id, task["id"])
        return todo_repo.get(con, task["id"])
    _, origins = graph_repo.origin_todos(con, claude_session_id)
    origin = todo_repo.get(con, origins[0]) if origins else None
    todo = todo_repo.create(
        con,
        clean_title(title),
        note=_note(origin, manager_task_id, detail),
    )
    session_repo.link_todo(con, claude_session_id, todo["id"])
    return todo_repo.get(con, todo["id"])


def _manager_task(con, manager_task_id):
    """할일 통합 뒤(meta unified_todos) 매니저 할일 id 는 대시보드 todos id 다 → 그 할일.
    통합 전이거나 그 행이 없으면 None — 새 할일을 만든다"""
    if not manager_task_id or not meta_get(con, UNIFIED_FLAG):
        return None
    try:
        row = con.execute("SELECT id FROM todos WHERE id=?", (int(manager_task_id),)).fetchone()
    except (TypeError, ValueError):
        return None
    return todo_repo.get(con, row["id"]) if row else None


def _spawn_item(con, claude_session_id, item_id):
    """세부 할일을 맡김 — 그 항목 수행 시작 뒤 할일 claim(같은 수행이라 늘지 않음)"""
    session = session_repo.get(con, claude_session_id)
    row = con.execute(
        "SELECT s.todo_id FROM stage_items i JOIN todo_stages s ON s.id = i.stage_id WHERE i.id=?", (item_id,)
    ).fetchone()
    if not row:
        raise Validation(f"없는 세부 할일: {item_id}")
    progress.start_item_run(con, item_id, session["id"], cwd=session["cwd"])
    session_repo.link_todo(con, claude_session_id, row["todo_id"])
    return todo_repo.get(con, row["todo_id"])


def clean_title(title):
    """세션 이름 '보조N | 제목' 의 번호는 그 세션의 것이지 할일 제목이 아니다"""
    return HELPER_PREFIX.sub("", (title or "").strip()) or (title or "").strip()


def _note(origin, manager_task_id, detail):
    lines = [f"{SPAWN_TODO_MARK} 매니저가 띄운 보조 세션의 일."]
    if origin:
        lines.append(f"자리: 원래 세션의 할일 #{origin['id']} 을 따름")
    if manager_task_id:
        lines.append(f"매니저 할일 {manager_task_id}")
    text = (detail or "").strip()
    if text:
        lines.append(text[:SPAWN_NOTE_CHARS] + ("…" if len(text) > SPAWN_NOTE_CHARS else ""))
    return "\n".join(lines)


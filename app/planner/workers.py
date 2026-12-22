"""작업자 — 세부 할일 하나만 맡는 세션. 새로 띄우거나(dispatch) 떠 있는 세션에 맡긴다(assign)"""
import os

from app import progress
from app.constants import DASH_CLI
from app.db import now
from app.errors import Validation
from app.progress.view import FINISHED_ITEM_STATUSES as FINISHED
from app.repositories import sessions as session_repo
from app.repositories import todos as todo_repo

WORKER_GUIDE = """# 작업자
너는 할일 {todo_id} 의 세부 할일 {item_id} 「{item_title}」 하나만 맡은 작업자다. 다른 세부 할일은 하지 않는다.
planner 세션: {planner}
파일은 자기 워크트리에서 고친다. 다른 세부 할일과 합치고 확인하는 것은 planner 가 한다.

끝나면 순서대로
1. `python3 {dash} plan done {run_id} --result "<한 줄 결과>"` (못 끝냈으면 `plan fail {run_id} --reason "<이유>"`)
2. 출력에 planner 알림 id 가 나오면 ListAgents 로 planner 세션을 찾아 SendMessage 로 결과 한 줄과 알림 id 를 보내고
   `python3 {dash} planner delivered <알림 id>` 로 전달을 찍는다. 못 찾으면 그대로 둔다 — tracker·매니저가 전한다
"""


def dispatch(con, item_id, launcher=None, cwd=None):
    """세부 할일을 별도 작업자 세션으로 띄움 → {session_id, run_id, name}. 선행이 안 끝났거나 이미 수행 중이면 Validation"""
    from app.sessions import claude_jobs
    from app.tasks import todo_start
    from app.tree import lineage

    row = startable(con, item_id)
    todo_id = row["todo_id"]
    todo = todo_repo.get(con, todo_id)
    planner_row = _planner_session(con, todo_id)
    cwd = cwd or (planner_row or {}).get("cwd") or todo_start.cwd_resolver(con)(todo)
    if not cwd or not os.path.isdir(cwd):
        raise Validation(todo_start.REASON_NO_CWD)
    name = f"#{todo_id}.{item_id} | {row['title']}"
    # 수행 id 를 지시문에 넣어야 해서 세션 id 를 알기 전에 planned 수행을 먼저 잡는다 — 기동이 실패해도 planned 로 남을 뿐
    run_id = _reserve_run(con, item_id)
    prompt = _guide(con, row, run_id) + "\n" + todo_start.build_prompt(todo, lineage.ancestor_todos(con, todo_id), cwd)
    launched = (launcher or claude_jobs.launch)(prompt=prompt, cwd=cwd, name=name)
    session_id = launched.get("session_id") or ""
    if not launched.get("job_id") or not session_id:
        raise Validation(launched.get("error") or todo_start.MSG_LAUNCH_FAILED)
    session = session_repo.register(con, session_id, cwd=cwd)
    progress.start_run(con, run_id, session_id=session["id"], executor="session", cwd=cwd)
    return {"session_id": session_id, "run_id": run_id, "name": name}


def assign(con, item_id, session):
    """세부 할일을 이미 떠 있는 세션에 맡김 → 그 세션에 보낼 작업자 안내"""
    row = startable(con, item_id)
    run_id = _reserve_run(con, item_id)
    progress.start_run(con, run_id, session_id=session["id"], executor="session", cwd=session["cwd"])
    return _guide(con, row, run_id)


def startable(con, item_id):
    """지금 시작할 수 있는 세부 할일 {id, title, todo_id}. 이미 수행 중이거나 선행이 안 끝났으면 Validation"""
    row = con.execute(
        "SELECT i.id, i.title, s.todo_id FROM stage_items i JOIN todo_stages s ON s.id = i.stage_id WHERE i.id=?",
        (item_id,),
    ).fetchone()
    if not row:
        raise Validation(f"없는 세부 할일: {item_id}")
    status = progress.item_status(con, item_id)
    if status != "todo":
        raise Validation(f"세부 할일 {item_id} 은 시작할 수 없는 상태: {status}")
    waiting = [after for (after,) in con.execute(
        "SELECT after_item_id FROM item_dependencies WHERE item_id=?", (item_id,))
        if progress.item_status(con, after) not in FINISHED]
    if waiting:
        raise Validation(f"세부 할일 {item_id} 의 선행이 안 끝남: {', '.join(map(str, waiting))}")
    return row


def _guide(con, row, run_id):
    return WORKER_GUIDE.format(
        todo_id=row["todo_id"], item_id=row["id"], item_title=row["title"], run_id=run_id, dash=DASH_CLI,
        planner=_planner_label(_planner_session(con, row["todo_id"])),
    )


def _reserve_run(con, item_id):
    """작업자 몫 planned 수행 id — 계획에 있던 것을 쓰고, 없으면 만든다. 세션은 기동 뒤 start_run 이 채움"""
    with progress.write(con):
        planned = con.execute(
            "SELECT id FROM stage_item_runs WHERE item_id=? AND status='planned' AND purpose='primary'"
            " AND COALESCE(executor, 'session')='session' ORDER BY id LIMIT 1", (item_id,),
        ).fetchone()
        if planned:
            # 계획 등록 때 planner 세션이 적혀 있을 수 있음 — 작업자 세션으로 채우도록 비움
            con.execute("UPDATE stage_item_runs SET session_id=NULL WHERE id=?", (planned[0],))
            return planned[0]
        return con.execute(
            "INSERT INTO stage_item_runs(item_id, status, executor, created_at) VALUES(?, 'planned', 'session', ?)",
            (item_id, now()),
        ).lastrowid


def _planner_session(con, todo_id):
    live = progress.live_planner(con, todo_id)
    if live is None:
        return None
    return dict(con.execute("SELECT * FROM sessions WHERE id=?", (live,)).fetchone())


def _planner_label(session):
    if not session:
        return "(없음 — 알림은 tracker·매니저가 전함)"
    return f"{session['claude_session_id'][:8]} (세션 id {session['claude_session_id']})"

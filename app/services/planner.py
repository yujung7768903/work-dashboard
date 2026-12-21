"""planner — 할일 하나의 총괄 세션. 시작 경로(화면·매니저 spawn --task·link-todo)가 모두 여기를 거친다

- 할일마다 살아 있는 planner 는 하나(app.progress.live_planner)
- 안내는 기동 프롬프트에 직접 넣는다 — 세션 시작 훅이 연결보다 먼저 돌아 안내를 못 받는 일을 막음
- 프롬프트로 넣지 못한 세션(link-todo)은 첫 입력 때 훅이 한 번 넣는다
"""
import os

from app import progress
from app.db import meta_get, meta_set, now
from app.errors import Validation
from app.progress import notes
from app.progress.plan import PLANNER_ITEM, PLANNER_STAGE
from app.progress.view import FINISHED_ITEM_STATUSES as FINISHED
from app.repositories import sessions as session_repo
from app.repositories import todos as todo_repo

GUIDED_KEY = "planner_guided:{session}:{todo}"  # meta — 그 세션에 planner 안내를 넣은 시각

GUIDE_NEW = (
    "# planner\n"
    "너는 할일 {todo_id} 의 planner(총괄)다. 첫 행동으로 work-dashboard:planner 스킬대로 계획을 세워 "
    "`dash.py plan add {todo_id}` 로 등록하고, 계획대로 직접 수행하거나 작업자(서브에이전트·별도 세션)에 맡긴다. "
    "작업자 결과를 받아 종합하고, 막힌 항목이 없는지 감독한다."
)
GUIDE_EXISTING = (
    "# planner\n"
    "너는 할일 {todo_id} 의 planner(총괄)다. 계획이 이미 있다 — 새로 세우지 말고 "
    "`dash.py plan show {todo_id}` 로 보고 이어서 총괄한다. 시작 가능한 항목(선행이 끝난 것)부터 "
    "직접 수행하거나 작업자에 맡기고, work-dashboard:planner 스킬의 기준을 따른다."
)


def has_plan(con, todo_id):
    """planner·이전 기록을 뺀 세부 할일이 하나라도 있으면 True"""
    return con.execute(
        "SELECT 1 FROM stage_items i JOIN todo_stages s ON s.id = i.stage_id"
        " WHERE s.todo_id=? AND s.is_record=0 AND NOT (s.category_code=? AND s.title=? AND i.title=?) LIMIT 1",
        (todo_id, *PLANNER_STAGE, PLANNER_ITEM),
    ).fetchone() is not None


def guide(con, todo_id):
    """planner 안내 — 계획 유무에 따라"""
    return (GUIDE_EXISTING if has_plan(con, todo_id) else GUIDE_NEW).format(todo_id=todo_id)


def check_start(con, todo_id):
    """할일을 새 planner 세션으로 시작해도 되나. 살아 있는 planner 가 있으면 Validation"""
    live = progress.live_planner(con, todo_id)
    if live is None:
        return
    row = con.execute("SELECT claude_session_id FROM sessions WHERE id=?", (live,)).fetchone()
    raise Validation(f"할일 {todo_id} 은 planner 세션 {row[0][:8]} 가 이미 맡고 있음")


def mark_guided(con, claude_session_id, todo_id):
    meta_set(con, GUIDED_KEY.format(session=claude_session_id, todo=todo_id), now())
    con.commit()


def pending_guide(con, claude_session_id):
    """이 세션이 planner 로 맡았는데 안내를 아직 안 받은 할일의 안내. 넣으면 받은 것으로 찍음. 없으면 빈 문자열"""
    rows = con.execute(
        "SELECT DISTINCT s.todo_id FROM stage_item_runs r JOIN stage_items i ON i.id = r.item_id"
        " JOIN todo_stages s ON s.id = i.stage_id JOIN sessions x ON x.id = r.session_id"
        " WHERE x.claude_session_id=? AND r.status='running'"
        " AND s.category_code=? AND s.title=? AND i.title=? AND s.is_record=0 ORDER BY s.todo_id",
        (claude_session_id, *PLANNER_STAGE, PLANNER_ITEM),
    ).fetchall()
    texts = []
    for (todo_id,) in rows:
        if meta_get(con, GUIDED_KEY.format(session=claude_session_id, todo=todo_id)):
            continue
        texts.append(guide(con, todo_id))
        mark_guided(con, claude_session_id, todo_id)
    return "\n\n".join(texts)


# --- 작업자 세션 -----------------------------------------------------------------------------------------------

DASH = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "dash.py")
WORKER_GUIDE = """# 작업자
너는 할일 {todo_id} 의 세부 할일 {item_id} 「{item_title}」 하나만 맡은 작업자다. 다른 세부 할일은 하지 않는다.
planner 세션: {planner}

끝나면 순서대로
1. `python3 {dash} plan done {run_id} --result "<한 줄 결과>"` (못 끝냈으면 `plan fail {run_id} --reason "<이유>"`)
2. 출력에 planner 알림 id 가 나오면 ListAgents 로 planner 세션을 찾아 SendMessage 로 결과 한 줄과 알림 id 를 보내고
   `python3 {dash} planner delivered <알림 id>` 로 전달을 찍는다. 못 찾으면 그대로 둔다 — tracker·매니저가 전한다
"""


def dispatch(con, item_id, launcher=None, cwd=None):
    """세부 할일을 별도 작업자 세션으로 띄움 → {session_id, run_id, name}. 선행이 안 끝났거나 이미 수행 중이면 Validation"""
    from app.services import claude_jobs, lineage, todo_start

    row = con.execute(
        "SELECT i.id, i.title, s.todo_id FROM stage_items i JOIN todo_stages s ON s.id = i.stage_id WHERE i.id=?",
        (item_id,),
    ).fetchone()
    if not row:
        raise Validation(f"없는 세부 할일: {item_id}")
    todo_id = row["todo_id"]
    status = progress.item_status(con, item_id)
    if status != "todo":
        raise Validation(f"세부 할일 {item_id} 은 시작할 수 없는 상태: {status}")
    waiting = [after for (after,) in con.execute(
        "SELECT after_item_id FROM item_dependencies WHERE item_id=?", (item_id,))
        if progress.item_status(con, after) not in FINISHED]
    if waiting:
        raise Validation(f"세부 할일 {item_id} 의 선행이 안 끝남: {', '.join(map(str, waiting))}")
    todo = todo_repo.get(con, todo_id)
    planner_row = _planner_session(con, todo_id)
    cwd = cwd or (planner_row or {}).get("cwd") or todo_start.cwd_resolver(con)(todo)
    if not cwd or not os.path.isdir(cwd):
        raise Validation(todo_start.REASON_NO_CWD)
    name = f"#{todo_id}.{item_id} | {row['title']}"
    # 수행 id 를 지시문에 넣어야 해서 세션 id 를 알기 전에 planned 수행을 먼저 잡는다 — 기동이 실패해도 planned 로 남을 뿐
    run_id = _reserve_run(con, item_id)
    guide = WORKER_GUIDE.format(
        todo_id=todo_id, item_id=item_id, item_title=row["title"], run_id=run_id, dash=DASH,
        planner=_planner_label(planner_row),
    )
    prompt = guide + "\n" + todo_start.build_prompt(todo, lineage.ancestor_todos(con, todo_id), cwd)
    launched = (launcher or claude_jobs.launch)(prompt=prompt, cwd=cwd, name=name)
    session_id = launched.get("session_id") or ""
    if not launched.get("job_id") or not session_id:
        raise Validation(launched.get("error") or todo_start.MSG_LAUNCH_FAILED)
    session = session_repo.register(con, session_id, cwd=cwd)
    progress.start_run(con, run_id, session_id=session["id"], executor="session", cwd=cwd)
    return {"session_id": session_id, "run_id": run_id, "name": name}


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


# --- 알림 전달 ---------------------------------------------------------------------------------------------------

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
        planner_row = _last_planner(con, todo_id)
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


def _last_planner(con, todo_id):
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

"""planner — 할일 하나의 총괄 세션. 시작 경로(화면·매니저 spawn --task·link-todo)가 모두 여기를 거친다

- 할일마다 살아 있는 planner 는 하나(app.progress.live_planner)
- 안내는 기동 프롬프트에 직접 넣는다 — 세션 시작 훅이 연결보다 먼저 돌아 안내를 못 받는 일을 막음
- 프롬프트로 넣지 못한 세션(link-todo)은 첫 입력 때 훅이 한 번 넣는다
"""
from app import progress
from app.db import meta_get, meta_set, now
from app.errors import Validation
from app.progress.plan import PLANNER_ITEM, PLANNER_STAGE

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

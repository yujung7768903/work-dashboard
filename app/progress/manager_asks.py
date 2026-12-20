"""매니저 봉투 행 ↔ 세부 할일 질문. 질문은 item_asks, 알림·전달 상태는 매니저 봉투(todos mgr_*)"""
import json

from app.db import ROLE_ASK
from app.progress.asks import open_ask
from app.progress.plan import _insert_item, _insert_stage, claim
from app.progress.tx import write

QUESTION_STAGE = ("plan", "결정·확인")


def attach_ask(con, envelope_id, claude_session_id, kind, question, options=None, recommend=None):
    """세션이 맡은 항목에 질문을 걸고 봉투를 그 할일 아래 숨김 → ask id. 세션에 할일이 없으면 None(봉투는 최상위 그대로)"""
    with write(con):
        session = con.execute("SELECT id FROM sessions WHERE claude_session_id=?", (claude_session_id,)).fetchone()
        run = _session_run(con, session["id"]) if session else None
        if run is None:
            return None
        item_id, run_id = run["item_id"], run["id"]
        if con.execute("SELECT 1 FROM item_asks WHERE item_id=? AND status='open'", (item_id,)).fetchone():
            item_id, run_id = _insert_item(con, run["stage_id"], question), None
        ask_id = open_ask(con, item_id, kind, question, run_id=run_id, options=ask_options(options, recommend))
        con.execute(
            "UPDATE todos SET role=?, mgr_ask_id=?, parent_id=(SELECT todo_id FROM todo_stages WHERE id=?) WHERE id=?",
            (ROLE_ASK, ask_id, run["stage_id"], envelope_id),
        )
    return ask_id


def question_item(con, todo_id, title):
    """할일의 결정·확인 단계에 질문 제목 항목 하나 더 → 항목 id"""
    with write(con):
        stage = con.execute(
            "SELECT id FROM todo_stages WHERE todo_id=? AND category_code=? AND title=? AND is_record=0",
            (todo_id, *QUESTION_STAGE),
        ).fetchone()
        return _insert_item(con, stage[0] if stage else _insert_stage(con, todo_id, *QUESTION_STAGE), title)


def ask_options(options, recommend=None):
    """매니저 선택지 [{key,label,desc}](JSON 글 가능) → open_ask 선택지"""
    if isinstance(options, str):
        options = json.loads(options or "[]")
    want = (recommend or "").strip().casefold()
    return [
        {"label": option["label"], "detail": option.get("desc"),
         "recommended": bool(want) and str(option.get("key", "")).casefold() == want}
        for option in options or []
    ]


def ask_path(con, envelope_id):
    """봉투 → {ask_id, todo_id, todo_title, stage_title, item_title, question}. 봉투가 아니면 None"""
    row = con.execute(
        "SELECT a.id AS ask_id, s.todo_id, t.title AS todo_title, s.title AS stage_title, i.title AS item_title,"
        " a.question FROM todos e JOIN item_asks a ON a.id = e.mgr_ask_id JOIN stage_items i ON i.id = a.item_id"
        " JOIN todo_stages s ON s.id = i.stage_id JOIN todos t ON t.id = s.todo_id WHERE e.id=?",
        (envelope_id,),
    ).fetchone()
    return dict(row) if row else None


def envelope_ids(con, todo_id):
    """할일 항목에 걸린 질문의 봉투 id"""
    return [
        row[0]
        for row in con.execute(
            "SELECT e.id FROM todos e JOIN item_asks a ON a.id = e.mgr_ask_id JOIN stage_items i ON i.id = a.item_id"
            " JOIN todo_stages s ON s.id = i.stage_id WHERE s.todo_id=? ORDER BY e.id",
            (todo_id,),
        )
    ]


def _session_run(con, session_id):
    """세션의 running 수행, 없으면 끝나지 않은 세션만 최근 연결 할일에 claim 한 수행 → {id, item_id, stage_id}"""
    running = _run(con, "r.session_id=? AND r.status='running' ORDER BY r.started_at DESC, r.id DESC", session_id)
    if running:
        return running
    if con.execute("SELECT ended_at FROM sessions WHERE id=?", (session_id,)).fetchone()[0]:
        return None
    linked = con.execute(
        "SELECT s.todo_id FROM stage_item_runs r JOIN stage_items i ON i.id = r.item_id"
        " JOIN todo_stages s ON s.id = i.stage_id WHERE r.session_id=? ORDER BY r.created_at DESC, r.id DESC LIMIT 1",
        (session_id,),
    ).fetchone()
    if not linked:
        return None
    return _run(con, "r.id=?", claim(con, session_id, linked[0]))


def _run(con, where, param):
    row = con.execute(
        f"SELECT r.id, r.item_id, i.stage_id FROM stage_item_runs r JOIN stage_items i ON i.id = r.item_id"
        f" WHERE {where} LIMIT 1",
        (param,),
    ).fetchone()
    return dict(row) if row else None

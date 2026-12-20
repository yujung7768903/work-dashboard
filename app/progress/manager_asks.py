"""매니저·세션 질문 → todo_asks. 세션이 맡은 할일에 걸고, 그 할일에 열린 질문이 있으면 하위 할일에"""
import json

from app.db import now
from app.progress.asks import edit_ask, open_ask
from app.progress.plan import _insert_item, _insert_stage, claim
from app.progress.tx import write

QUESTION_STAGE = ("plan", "결정·확인")
CHILD_ORIGIN = "manager"


def attach_ask(con, claude_session_id, kind, question, options=None, recommend=None, title=None):
    """세션이 맡은 할일에 질문 → (할일 id, ask id). 세션에 할일이 없으면 None
    - 그 할일에 첫 줄이 같은 질문이 열려 있으면 그 질문을 고침, 다른 질문이 열려 있으면 하위 할일(title)을 만들어 그쪽에"""
    with write(con):
        session = con.execute("SELECT id FROM sessions WHERE claude_session_id=?", (claude_session_id,)).fetchone()
        run = _session_run(con, session["id"]) if session else None
        if run is None:
            return None
        todo_id = run["todo_id"]
        current = con.execute(
            "SELECT id, question FROM todo_asks WHERE todo_id=? AND status='open'", (todo_id,)
        ).fetchone()
        choices = ask_options(options, recommend)
        if current and _head(current["question"]) == _head(question):
            edit_ask(con, current["id"], question=question, options=choices if options is not None else None)
            return todo_id, current["id"]
        if current:
            child = child_todo(con, todo_id, title or question, session_id=claude_session_id)
            return child, open_ask(con, child, kind, question, session_id=claude_session_id, options=choices,
                                   after="done")
        return todo_id, open_ask(con, todo_id, kind, question, item_id=run["item_id"], run_id=run["id"],
                                 session_id=claude_session_id, options=choices)


def _head(text):
    return (text or "").split("\n", 1)[0].strip()


def child_todo(con, parent_id, title, row_id=None, session_id=None):
    """열린 질문을 하나 더 둘 하위 할일 → id. row_id 를 주면 그 행을 일반 하위 할일로 바꿈. 트랜잭션은 부르는 쪽"""
    stamp = now()
    if row_id is None:
        row_id = con.execute(
            "INSERT INTO todos(category_id, workspace_id, title, status, sort_order, created_at, updated_at, parent_id,"
            " origin, mgr_session_id, priority) SELECT category_id, workspace_id, ?, 'todo',"
            " (SELECT COALESCE(MAX(sort_order), 0) + 1 FROM todos), ?, ?, id, ?, ?, priority FROM todos WHERE id=?",
            (title, stamp, stamp, CHILD_ORIGIN, session_id, parent_id),
        ).lastrowid
    else:
        con.execute("UPDATE todos SET role=NULL, status='todo', parent_id=? WHERE id=?", (parent_id, row_id))
    con.execute(
        "INSERT OR IGNORE INTO edges(src_kind, src_id, dst_kind, dst_id, relation, basis, evidence, state,"
        " created_by, created_at, updated_at) VALUES('todo', ?, 'todo', ?, 'parent', 'background',"
        " '열린 질문이 겹쳐 하위 할일로 둠', 'confirmed', 'manager', ?, ?)",
        (str(parent_id), str(row_id), stamp, stamp),
    )
    return row_id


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


def _session_run(con, session_id):
    """세션의 running 수행, 없으면 끝나지 않은 세션만 최근 연결 할일에 claim 한 수행 → {id, item_id, todo_id}"""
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
        "SELECT r.id, r.item_id, s.todo_id FROM stage_item_runs r JOIN stage_items i ON i.id = r.item_id"
        f" JOIN todo_stages s ON s.id = i.stage_id WHERE {where} LIMIT 1",
        (param,),
    ).fetchone()
    return dict(row) if row else None

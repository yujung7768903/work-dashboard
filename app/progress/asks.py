"""할일 결정·확인 질문과 할일 status. 답하기·취소는 version 으로 먼저 반영된 쪽만 이김"""
from contextlib import contextmanager

from app.db import now
from app.progress.errors import NoChoices, PlanError, StaleError
from app.progress.tx import write

ASK_KINDS = ("decision", "confirm", "action")  # action: 사용자가 직접 할 일(완료·진행 상황으로 답함)
PENDING = {"decision": "pending_decision", "confirm": "pending_confirm", "action": "pending_confirm"}
SETTABLE = ("todo", "doing", "done", "invalid")  # 질문 없이 정하는 status
CLOSED = ("done", "invalid")
MIN_CHOICES = 2


def open_ask(con, todo_id, kind, question, *, item_id=None, run_id=None, session_id=None, options=None, after=None):
    """열린 질문 하나 → ask id. 할일 status 는 열린 질문들로 정함(_pending)
    after: 질문이 모두 닫히면 돌아갈 status, 없으면 지금 status. 이미 열린 질문이 있으면 가장 오래된 것의 값"""
    if kind not in ASK_KINDS:
        raise PlanError(f"질문 종류는 {ASK_KINDS} 중 하나: {kind!r}")
    if not (question or "").strip():
        raise PlanError("질문이 비었음")
    if any(not (option.get("label") or "").strip() for option in options or []):
        raise PlanError("선택지 라벨이 비었음")
    with write(con):
        todo = con.execute("SELECT status FROM todos WHERE id=?", (todo_id,)).fetchone()
        if not todo:
            raise PlanError(f"없는 할일: {todo_id}")
        if todo["status"] in CLOSED:
            raise PlanError(f"끝난 할일에는 질문을 열 수 없음: {todo_id}")
        if item_id is not None and not con.execute(
            "SELECT 1 FROM stage_items i JOIN todo_stages s ON s.id = i.stage_id WHERE i.id=? AND s.todo_id=?",
            (item_id, todo_id),
        ).fetchone():
            raise PlanError(f"이 할일의 세부 할일이 아님: {item_id}")
        if run_id is not None and not con.execute(
            "SELECT 1 FROM stage_item_runs WHERE id=? AND item_id IS ?", (run_id, item_id)
        ).fetchone():
            raise PlanError(f"이 항목의 수행이 아님: {run_id}")
        if after is not None and after not in SETTABLE:
            raise PlanError(f"닫힌 뒤 status 는 {SETTABLE} 중 하나: {after!r}")
        oldest = con.execute(
            "SELECT prev_status FROM todo_asks WHERE todo_id=? AND status='open' ORDER BY id LIMIT 1", (todo_id,)
        ).fetchone()
        ask_id = con.execute(
            "INSERT INTO todo_asks(todo_id, item_id, run_id, session_id, kind, question, prev_status, created_at)"
            " VALUES(?,?,?,?,?,?,?,?)",
            (todo_id, item_id, run_id, session_id, kind, question,
             oldest["prev_status"] if oldest else after or todo["status"], now()),
        ).lastrowid
        _save_options(con, ask_id, options or [])
        _require_choices(con, ask_id)
        _change(con, todo_id, None)
    return ask_id


def _save_options(con, ask_id, options):
    con.executemany(
        "INSERT INTO ask_options(ask_id, seq, label, detail, recommended) VALUES(?,?,?,?,?)",
        [(ask_id, seq, option["label"], option.get("detail"), int(bool(option.get("recommended"))))
         for seq, option in enumerate(options, start=1)],
    )


def _require_choices(con, ask_id):
    """저장된 선택지가 모자란 결정 거절 → 질문·상태 변경까지 함께 되돌아감"""
    row = con.execute("SELECT kind, (SELECT COUNT(*) FROM ask_options WHERE ask_id=todo_asks.id) AS choices"
                      " FROM todo_asks WHERE id=?", (ask_id,)).fetchone()
    require_choices(row["kind"], row["choices"])


def require_choices(kind, count):
    if kind == "decision" and count < MIN_CHOICES:
        raise NoChoices(f"결정에는 선택지(--option)가 {MIN_CHOICES}개 이상 필요함. 고를 것이 없으면 결정이 아니라 직접 할 일(action)")


def answer_ask(con, ask_id, version, *, option_id=None, text=None, via, status=None):
    """열린 질문에 답 저장. 할일 status 는 _close. synchronous=FULL"""
    if option_id is None and not (text or "").strip():
        raise PlanError("선택지나 답 문장이 필요함")
    with _full_sync(con), write(con):
        answer = text
        if option_id is not None:
            option = con.execute("SELECT label FROM ask_options WHERE id=? AND ask_id=?", (option_id, ask_id)).fetchone()
            if not option:
                raise PlanError(f"이 질문의 선택지가 아님: {option_id}")
            answer = text if (text or "").strip() else option["label"]
        _close(con, ask_id, version, status, "status='answered', answer_option_id=?, answer=?,"
               " answered_via=?, answered_at=?", (option_id, answer, via, now()))


def cancel_ask(con, ask_id, version, *, status=None):
    """열린 질문 취소. 할일 status 는 _close"""
    with write(con):
        _close(con, ask_id, version, status, "status='cancelled'", ())


def set_status(con, todo_id, status):
    """질문 없이 할일 status 를 정함. 열린 질문은 모두 취소"""
    if status not in SETTABLE:
        raise PlanError(f"질문 없이 정하는 status 는 {SETTABLE} 중 하나: {status!r}")
    with write(con):
        if not con.execute("SELECT 1 FROM todos WHERE id=?", (todo_id,)).fetchone():
            raise PlanError(f"없는 할일: {todo_id}")
        if open_asks_of(con, todo_id):
            _change(con, todo_id, status, _CANCEL_OPEN, (todo_id,))
        else:
            _change(con, todo_id, status)


def mark_reopened(con, todo_id):
    """끝났다는 보고를 사용자가 되돌림 → 다시 연 시각. 닫힌 할일을 여는 것은 _change 가 남김"""
    with write(con):
        con.execute("UPDATE todos SET reopened_at=? WHERE id=?", (now(), todo_id))


def record_answer(con, todo_id, kind, question, answer, *, via, session_id=None):
    """열지 않고 바로 답한 질문 한 건 → ask id. 할일 status 는 그대로"""
    if kind not in ASK_KINDS:
        raise PlanError(f"질문 종류는 {ASK_KINDS} 중 하나: {kind!r}")
    if not (answer or "").strip():
        raise PlanError("답 문장이 비었음")
    with write(con):
        stamp = now()
        return con.execute(
            "INSERT INTO todo_asks(todo_id, session_id, kind, question, status, answer, answered_via, answered_at,"
            " created_at) VALUES(?,?,?,?,'answered',?,?,?,?)",
            (todo_id, session_id, kind, question, answer, via, stamp, stamp),
        ).lastrowid


def revise_answer(con, ask_id, *, option_id=None, text=None, via):
    """답한 질문의 답을 고침. 전달 시각은 지움 — 다시 전달"""
    if option_id is None and not (text or "").strip():
        raise PlanError("선택지나 답 문장이 필요함")
    with write(con):
        answer = text
        if option_id is not None:
            option = con.execute("SELECT label FROM ask_options WHERE id=? AND ask_id=?", (option_id, ask_id)).fetchone()
            if not option:
                raise PlanError(f"이 질문의 선택지가 아님: {option_id}")
            answer = text if (text or "").strip() else option["label"]
        cursor = con.execute(
            "UPDATE todo_asks SET answer_option_id=?, answer=?, answered_via=?, answered_at=?, delivered_at=NULL,"
            " version=version+1 WHERE id=? AND status='answered'",
            (option_id, answer, via, now(), ask_id),
        )
        if not cursor.rowcount:
            raise StaleError(f"답한 질문이 아님: {ask_id}")


def edit_ask(con, ask_id, *, question=None, options=None):
    """열린 질문의 본문·선택지 고침. 선택지는 통째로 바꿈"""
    with write(con):
        if not con.execute("SELECT 1 FROM todo_asks WHERE id=? AND status='open'", (ask_id,)).fetchone():
            raise StaleError(f"열린 질문이 아님: {ask_id}")
        if question is not None:
            if not question.strip():
                raise PlanError("질문이 비었음")
            con.execute("UPDATE todo_asks SET question=? WHERE id=?", (question, ask_id))
        if options is not None:
            if any(not (option.get("label") or "").strip() for option in options):
                raise PlanError("선택지 라벨이 비었음")
            con.execute("DELETE FROM ask_options WHERE ask_id=?", (ask_id,))
            _save_options(con, ask_id, options)
            _require_choices(con, ask_id)


def mark_delivered(con, ask_id):
    """답을 세션에 전달한 시각"""
    with write(con):
        con.execute("UPDATE todo_asks SET delivered_at=? WHERE id=?", (now(), ask_id))


def open_asks_of(con, todo_id):
    """할일의 열린 질문 행들, 오래된 것부터"""
    return con.execute("SELECT * FROM todo_asks WHERE todo_id=? AND status='open' ORDER BY id", (todo_id,)).fetchall()


_CANCEL_OPEN = "UPDATE todo_asks SET status='cancelled', version=version+1 WHERE todo_id=? AND status='open'"


def _close(con, ask_id, version, status, assignments, params):
    """할일 status — 다른 열린 질문이 남으면 그것들로(끝내는 status 면 남은 질문 취소, 그 밖 status 는 남은 질문이
    닫힌 뒤 돌아갈 값), 마지막이면 status, 없으면 질문 열기 전 값"""
    if status is not None and status not in SETTABLE:
        raise PlanError(f"답한 뒤 status 는 {SETTABLE} 중 하나: {status!r}")
    ask = con.execute("SELECT todo_id, prev_status FROM todo_asks WHERE id=?", (ask_id,)).fetchone()
    if not ask:
        raise PlanError(f"없는 질문: {ask_id}")
    if status in CLOSED:
        con.execute(_CANCEL_OPEN + " AND id<>?", (ask["todo_id"], ask_id))
    elif status:
        con.execute("UPDATE todo_asks SET prev_status=? WHERE todo_id=? AND status='open' AND id<>?",
                    (status, ask["todo_id"], ask_id))
    _change(
        con, ask["todo_id"], status or ask["prev_status"] or "todo",
        f"UPDATE todo_asks SET {assignments}, version=version+1 WHERE id=? AND status='open' AND version=?",
        (*params, ask_id, version),
    )


def _change(con, todo_id, status, ask_sql=None, params=()):
    """질문 행과 할일 status 를 함께 바꾸는 유일한 곳 → 질문 쓰기의 lastrowid. 트랜잭션은 부르는 쪽
    - 쓴 뒤 열린 질문이 남으면 status 대신 그 질문들의 대기 status"""
    ask_id = None
    if ask_sql:
        cursor = con.execute(ask_sql, params)
        if not cursor.rowcount:
            raise StaleError(f"이미 닫혔거나 바뀐 질문 (할일 {todo_id})")
        ask_id = cursor.lastrowid
    status = _pending(con, todo_id) or status
    _note_done_change(con, todo_id, status)
    stamp = now()
    con.execute(
        "UPDATE todos SET status=?, updated_at=?,"
        " completed_at=CASE WHEN ? THEN COALESCE(completed_at, ?) END,"
        " reopened_at=CASE WHEN status IN ('done','invalid') AND NOT ? THEN ? ELSE reopened_at END WHERE id=?",
        (status, stamp, status in CLOSED, stamp, status in CLOSED, stamp, todo_id),
    )
    return ask_id


def _note_done_change(con, todo_id, status):
    """done 여부가 바뀌면 연결에 기록 — 세션 이름은 커밋 뒤 CLI·서버가 맞춤. 기록 칸 없는 연결은 건너뜀"""
    changed = getattr(con, "done_changed", None)
    row = con.execute("SELECT status FROM todos WHERE id=?", (todo_id,)).fetchone()
    if changed is not None and row and (row["status"] == "done") != (status == "done"):
        changed.add(todo_id)


def _pending(con, todo_id):
    """열린 질문 중 결정이 있으면 pending_decision, 그 밖 열린 질문이 있으면 pending_confirm, 없으면 None"""
    kinds = {row["kind"] for row in open_asks_of(con, todo_id)}
    return PENDING["decision"] if "decision" in kinds else PENDING["confirm"] if kinds else None


@contextmanager
def _full_sync(con):
    """안쪽 트랜잭션이면 바깥이 정한 값 그대로"""
    if con.in_transaction:
        yield
        return
    previous = con.execute("PRAGMA synchronous").fetchone()[0]
    con.execute("PRAGMA synchronous=FULL")
    try:
        yield
    finally:
        con.execute(f"PRAGMA synchronous={int(previous)}")

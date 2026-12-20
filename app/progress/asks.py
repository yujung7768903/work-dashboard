"""할일 결정·확인 질문과 할일 status. 답하기·취소는 version 으로 먼저 반영된 쪽만 이김"""
import sqlite3
from contextlib import contextmanager

from app.db import now
from app.progress.errors import PlanError, StaleError
from app.progress.tx import write

ASK_KINDS = ("decision", "confirm")
PENDING = {"decision": "pending_decision", "confirm": "pending_confirm"}
SETTABLE = ("todo", "doing", "done", "invalid")  # 질문 없이 정하는 status
CLOSED = ("done", "invalid")


def open_ask(con, todo_id, kind, question, *, item_id=None, run_id=None, session_id=None, options=None, after=None):
    """열린 질문 하나 → ask id. 할일당 열린 질문은 하나, 할일 status 는 pending_<kind>.
    after: 질문이 닫히면 돌아갈 status, 없으면 지금 status"""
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
        try:
            ask_id = _change(
                con, todo_id, PENDING[kind],
                "INSERT INTO todo_asks(todo_id, item_id, run_id, session_id, kind, question, prev_status, created_at)"
                " VALUES(?,?,?,?,?,?,?,?)",
                (todo_id, item_id, run_id, session_id, kind, question, after or todo["status"], now()),
            )
        except sqlite3.IntegrityError as error:
            if "todo_asks.todo_id" in str(error):
                raise PlanError("이 할일에 열린 질문이 이미 있음") from error
            raise
        con.executemany(
            "INSERT INTO ask_options(ask_id, seq, label, detail, recommended) VALUES(?,?,?,?,?)",
            [
                (ask_id, seq, option["label"], option.get("detail"), int(bool(option.get("recommended"))))
                for seq, option in enumerate(options or [], start=1)
            ],
        )
    return ask_id


def answer_ask(con, ask_id, version, *, option_id=None, text=None, via, status=None):
    """열린 질문에 답 저장, 할일 status 는 status(없으면 질문 열기 전 값). synchronous=FULL"""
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
    """열린 질문 취소, 할일 status 는 status(없으면 질문 열기 전 값)"""
    with write(con):
        _close(con, ask_id, version, status, "status='cancelled'", ())


def set_status(con, todo_id, status):
    """질문 없이 할일 status 를 정함. 열린 질문이 있으면 취소"""
    if status not in SETTABLE:
        raise PlanError(f"질문 없이 정하는 status 는 {SETTABLE} 중 하나: {status!r}")
    with write(con):
        if not con.execute("SELECT 1 FROM todos WHERE id=?", (todo_id,)).fetchone():
            raise PlanError(f"없는 할일: {todo_id}")
        ask = con.execute("SELECT id FROM todo_asks WHERE todo_id=? AND status='open'", (todo_id,)).fetchone()
        if ask:
            _change(con, todo_id, status, "UPDATE todo_asks SET status='cancelled', version=version+1 WHERE id=?",
                    (ask["id"],))
        else:
            _change(con, todo_id, status)


def mark_delivered(con, ask_id):
    """답을 세션에 전달한 시각"""
    with write(con):
        con.execute("UPDATE todo_asks SET delivered_at=? WHERE id=?", (now(), ask_id))


def open_ask_of(con, todo_id):
    """할일의 열린 질문 행, 없으면 None"""
    return con.execute("SELECT * FROM todo_asks WHERE todo_id=? AND status='open'", (todo_id,)).fetchone()


def _close(con, ask_id, version, status, assignments, params):
    if status is not None and status not in SETTABLE:
        raise PlanError(f"답한 뒤 status 는 {SETTABLE} 중 하나: {status!r}")
    ask = con.execute("SELECT todo_id, prev_status FROM todo_asks WHERE id=?", (ask_id,)).fetchone()
    if not ask:
        raise PlanError(f"없는 질문: {ask_id}")
    _change(
        con, ask["todo_id"], status or ask["prev_status"] or "todo",
        f"UPDATE todo_asks SET {assignments}, version=version+1 WHERE id=? AND status='open' AND version=?",
        (*params, ask_id, version),
    )


def _change(con, todo_id, status, ask_sql=None, params=()):
    """질문 행과 할일 status 를 함께 바꾸는 유일한 곳 → 질문 쓰기의 lastrowid. 트랜잭션은 부르는 쪽"""
    ask_id = None
    if ask_sql:
        cursor = con.execute(ask_sql, params)
        if not cursor.rowcount:
            raise StaleError(f"이미 닫혔거나 바뀐 질문 (할일 {todo_id})")
        ask_id = cursor.lastrowid
    stamp = now()
    con.execute(
        "UPDATE todos SET status=?, updated_at=?,"
        " completed_at=CASE WHEN ? THEN COALESCE(completed_at, ?) END WHERE id=?",
        (status, stamp, status in CLOSED, stamp, todo_id),
    )
    return ask_id


@contextmanager
def _full_sync(con):
    previous = con.execute("PRAGMA synchronous").fetchone()[0]
    con.execute("PRAGMA synchronous=FULL")
    try:
        yield
    finally:
        con.execute(f"PRAGMA synchronous={int(previous)}")

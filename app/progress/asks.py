"""세부 할일 확인·결정. 답하기·취소는 version 으로 먼저 반영된 쪽만 이김"""
import sqlite3
from contextlib import contextmanager

from app.db import now
from app.progress.errors import PlanError, StaleError
from app.progress.tx import write

ASK_KINDS = ("decision", "confirm")


def open_ask(con, item_id, kind, question, *, run_id=None, options=None):
    """열린 질문 하나 → ask id. 항목당 열린 질문은 하나"""
    if kind not in ASK_KINDS:
        raise PlanError(f"질문 종류는 {ASK_KINDS} 중 하나: {kind!r}")
    if any(not (option.get("label") or "").strip() for option in options or []):
        raise PlanError("선택지 라벨이 비었음")
    with write(con):
        if not con.execute("SELECT 1 FROM stage_items WHERE id=?", (item_id,)).fetchone():
            raise PlanError(f"없는 세부 할일: {item_id}")
        if run_id is not None and not con.execute(
            "SELECT 1 FROM stage_item_runs WHERE id=? AND item_id=?", (run_id, item_id)
        ).fetchone():
            raise PlanError(f"이 항목의 수행이 아님: {run_id}")
        try:
            ask_id = con.execute(
                "INSERT INTO item_asks(item_id, run_id, kind, question, created_at) VALUES(?,?,?,?,?)",
                (item_id, run_id, kind, question, now()),
            ).lastrowid
        except sqlite3.IntegrityError as error:
            if "item_asks.item_id" in str(error):
                raise PlanError("이 항목에 열린 질문이 이미 있음") from error
            raise
        con.executemany(
            "INSERT INTO ask_options(ask_id, seq, label, detail, recommended) VALUES(?,?,?,?,?)",
            [
                (ask_id, seq, option["label"], option.get("detail"), int(bool(option.get("recommended"))))
                for seq, option in enumerate(options or [], start=1)
            ],
        )
    return ask_id


def answer_ask(con, ask_id, version, *, option_id=None, text=None, via):
    """열린 질문에 답 저장. synchronous=FULL"""
    if option_id is None and not (text or "").strip():
        raise PlanError("선택지나 답 문장이 필요함")
    with _full_sync(con), write(con):
        if option_id is not None and not con.execute(
            "SELECT 1 FROM ask_options WHERE id=? AND ask_id=?", (option_id, ask_id)
        ).fetchone():
            raise PlanError(f"이 질문의 선택지가 아님: {option_id}")
        _close(con, ask_id, version, "status='answered', answer_option_id=?, answer_text=?,"
               " answered_via=?, answered_at=?", (option_id, text, via, now()))


def cancel_ask(con, ask_id, version):
    """열린 질문 취소"""
    with write(con):
        _close(con, ask_id, version, "status='cancelled'", ())


def mark_delivered(con, ask_id):
    """답을 세션에 전달한 시각"""
    with write(con):
        con.execute("UPDATE item_asks SET delivered_at=? WHERE id=?", (now(), ask_id))


def _close(con, ask_id, version, assignments, params):
    changed = con.execute(
        f"UPDATE item_asks SET {assignments}, version=version+1 WHERE id=? AND status='open' AND version=?",
        (*params, ask_id, version),
    ).rowcount
    if not changed:
        raise StaleError(f"이미 닫혔거나 바뀐 질문: {ask_id}")


@contextmanager
def _full_sync(con):
    previous = con.execute("PRAGMA synchronous").fetchone()[0]
    con.execute("PRAGMA synchronous=FULL")
    try:
        yield
    finally:
        con.execute(f"PRAGMA synchronous={int(previous)}")

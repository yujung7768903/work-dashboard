"""할일 맥락 — 한 줄씩 쌓기만 함"""
from app.db import now
from app.errors import Validation

SOURCES = ("user", "manager", "linker")


def add(con, todo_id, source, body):
    body = (body or "").strip()
    if source not in SOURCES:
        raise Validation(f"source 는 {'·'.join(SOURCES)} 중 하나")
    if not body:
        raise Validation("맥락 글이 비었음")
    if not con.execute("SELECT 1 FROM todos WHERE id=?", (todo_id,)).fetchone():
        raise Validation(f"할일 {todo_id} 없음")
    cur = con.execute(
        "INSERT INTO todo_contexts(todo_id, body, source, created_at) VALUES (?, ?, ?, ?)",
        (todo_id, body, source, now()),
    )
    con.commit()
    return cur.lastrowid


def for_todo(con, todo_id):
    return [dict(r) for r in con.execute(
        "SELECT body, source, created_at FROM todo_contexts WHERE todo_id=? ORDER BY created_at, id", (todo_id,))]

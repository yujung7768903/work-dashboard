"""할일의 단계 행(role='step') — 결정·확인 항목이 어느 할일 것인지.

할일은 결과 하나로 끝나고, 그 과정의 파생 요청·결정·확인 질문은 그 할일 아래 단계 행으로 쌓인다(사용자 결정 11-18,
app/db.py ROLE_STEP).
"""
import re
import sqlite3

from app.db import ROLE_STEP, UNIFIED_FLAG, meta_get

SEPARATOR = " › "
# 단계 이름의 보조 세션 번호 — 사용자에게는 어느 보조가 했는지가 아니라 무엇을 했는지가 중요하다(사용자 지적 11-18).
# '보조2 | 조사' 접두어, '(보조4)'·'(11-16 보조2·5·1)' 괄호는 통째로 빼고, 문장 속 '보조3 세션' 은 '보조 세션' 으로
_HELPER_PREFIX = re.compile(r"^\s*보조\d+\s*[|:]\s*")
_HELPER_PAREN = re.compile(r"\s*\((?:[^()]*?\s)?보조\d+(?:\s*[·,/]\s*\d+)*\)")
_HELPER_NO = re.compile(r"보조\d+(?:\s*[·,/]\s*\d+)*")
_PARTICLE = {"가": "가", "이": "가", "는": "는", "은": "는", "를": "를", "을": "를", "의": "의", "에": "에", "도": "도"}
_HELPER_PARTICLE = re.compile(r"보조 (가|이|는|은|를|을|의|에|도)(?=\s)")


def available(con):
    """단계 행을 읽을 수 있나 — 할일 통합 뒤(meta unified_todos)이고 role 칸이 있을 때"""
    if con is None:
        return False
    try:
        if meta_get(con, UNIFIED_FLAG) is None:
            return False
        return any(row[1] == "role" for row in con.execute("PRAGMA table_info(todos)"))
    except sqlite3.Error:
        return False


def plain(text):
    """보조 세션 번호를 뺀 이름 — 무엇을 했는지만"""
    if not text:
        return text
    out = _HELPER_NO.sub("보조", _HELPER_PAREN.sub("", _HELPER_PREFIX.sub("", text)))
    # '보조5 가'·'보조1 이' 처럼 번호 뒤에 띄어 쓴 조사는 '보조' 에 붙여 맞춘다
    out = _HELPER_PARTICLE.sub(lambda m: "보조" + _PARTICLE[m.group(1)], out)
    return re.sub(r"\s{2,}", " ", out).strip() or text


def parent_task(con, step_id):
    """단계 행이면 그 할일 {id, title}, 아니면 None"""
    if not available(con):
        return None
    row = con.execute(
        "SELECT s.parent_id AS id, t.title AS title FROM todos s JOIN todos t ON t.id = s.parent_id"
        " WHERE s.id=? AND s.role=?",
        (step_id, ROLE_STEP),
    ).fetchone()
    return {"id": row["id"], "title": row["title"]} if row else None


def step_ids(con, task_id):
    if not available(con):
        return []
    return [row["id"] for row in con.execute("SELECT id FROM todos WHERE parent_id=? AND role=?", (task_id, ROLE_STEP))]


def with_task(con, item):
    """매니저 할일 한 건(결정·확인 대기 줄·카드)이 단계 행이면 제목을 '<할일> › <단계>' 로 바꾸고 할일 id 를 붙인다
    — 단계만 보면 무엇의 단계인지 모른다. 단계가 아니면 그대로"""
    if not item or item.get("id") is None:
        return item
    task = parent_task(con, item["id"])
    if not task:
        return item
    title = plain(item.get("title") or "")
    task_title = plain(task["title"])
    return {
        **item,
        "title": f"{task_title}{SEPARATOR}{title}" if task_title else title,
        "step_title": title,
        "task_id": task["id"],
        "task_title": task_title,
    }

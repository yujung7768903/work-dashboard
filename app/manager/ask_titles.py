"""매니저 결정·확인 줄 제목 — 질문이 걸린 세부 할일 경로"""
import re

from app.db import SHOWN_ASK

SEPARATOR = " › "
# 보조 세션 번호 — '보조2 | ' 접두어·'(보조4)' 괄호는 통째로, 문장 속 '보조3' 은 '보조' 로
_HELPER_PREFIX = re.compile(r"^\s*보조\d+\s*[|:]\s*")
_HELPER_PAREN = re.compile(r"\s*\((?:[^()]*?\s)?보조\d+(?:\s*[·,/]\s*\d+)*\)")
_HELPER_NO = re.compile(r"보조\d+(?:\s*[·,/]\s*\d+)*")
_PARTICLE = {"가": "가", "이": "가", "는": "는", "은": "는", "를": "를", "을": "를", "의": "의", "에": "에", "도": "도"}
_HELPER_PARTICLE = re.compile(r"보조 (가|이|는|은|를|을|의|에|도)(?=\s)")


def plain(text):
    """보조 세션 번호를 뺀 이름 — 무엇을 했는지만"""
    if not text:
        return text
    out = _HELPER_NO.sub("보조", _HELPER_PAREN.sub("", _HELPER_PREFIX.sub("", text)))
    out = _HELPER_PARTICLE.sub(lambda m: "보조" + _PARTICLE[m.group(1)], out)
    return re.sub(r"\s{2,}", " ", out).strip() or text


def with_task(con, item):
    """할일 → 제목 '<할일> › <단계> › <항목>[ — <질문>]'·할일 id. 마지막 질문이 세부 할일에 걸리지 않았으면 그대로"""
    if con is None or not item or item.get("id") is None:
        return item
    path = _ask_path(con, item["id"])
    if not path:
        return item
    question = plain(path["question"].split("\n", 1)[0])
    task_title = plain(path["todo_title"])
    title = SEPARATOR.join(part for part in (task_title, path["stage_title"], path["item_title"]) if part)
    if question and question != path["item_title"]:
        title = f"{title} — {question}"
    return {**item, "title": title, "question": question, "task_id": path["todo_id"], "task_title": task_title}


def _ask_path(con, todo_id):
    """할일 줄에 보이는 질문(SHOWN_ASK) → {todo_id, todo_title, stage_title, item_title, question}. 세부 할일에 안 걸렸으면 None"""
    row = con.execute(
        "SELECT t.id AS todo_id, t.title AS todo_title, s.title AS stage_title, i.title AS item_title, a.question"
        " FROM todo_asks a JOIN stage_items i ON i.id = a.item_id JOIN todo_stages s ON s.id = i.stage_id"
        f" JOIN todos t ON t.id = a.todo_id WHERE a.id = {SHOWN_ASK.format('?')}",
        (todo_id, todo_id),
    ).fetchone()
    return dict(row) if row else None

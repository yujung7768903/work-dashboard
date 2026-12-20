"""매니저 결정·확인 줄 제목 — 봉투가 걸린 할일 항목 경로"""
import re

from app import progress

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
    # '보조5 가'·'보조1 이' 처럼 번호 뒤에 띄어 쓴 조사는 '보조' 에 붙여 맞춘다
    out = _HELPER_PARTICLE.sub(lambda m: "보조" + _PARTICLE[m.group(1)], out)
    return re.sub(r"\s{2,}", " ", out).strip() or text


def with_task(con, item):
    """매니저 결정·확인 줄 한 건이 할일 항목의 질문 봉투면 제목을 '<할일> › <단계> › <항목>' 으로 바꾸고 할일 id 를 붙인다.
    질문이 항목 제목과 다르면 ' — <질문>' 을 덧붙인다. 봉투가 아니면 그대로"""
    if con is None or not item or item.get("id") is None:
        return item
    path = progress.ask_path(con, item["id"])
    if not path:
        return item
    question = plain(item.get("title") or path["question"])
    task_title = plain(path["todo_title"])
    title = SEPARATOR.join(part for part in (task_title, path["stage_title"], path["item_title"]) if part)
    if question and question != path["item_title"]:
        title = f"{title} — {question}"
    return {**item, "title": title, "question": question, "task_id": path["todo_id"], "task_title": task_title}

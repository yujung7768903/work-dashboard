"""ranker — 할일 한 건의 단계(1~4)와 줄 자리를 모델이 정함

- 입력: 제목·맥락·상위 할일(제목·단계·맥락)·관련 할일·마감·진행 중·막힌 일·열린 할일 줄
- 출력: {level, before, reason}. 모델 호출·읽기가 실패하면 아무것도 바꾸지 않음
"""
import json
import re

from app.db import now, transaction
from app.errors import Validation
from app.ranking import contexts, queue
from app.services import linker

LEVELS = (1, 2, 3, 4)
QUEUE_LIMIT = 60  # 프롬프트에 넣는 열린 할일 줄 수
JSON_OBJECT = re.compile(r"\{.*\}", re.S)


def facts(con, todo_id):
    row = _todo(con, todo_id)
    if row is None:
        raise Validation(f"할일 {todo_id} 없음")
    parents, seen, pid = [], {todo_id}, row["parent_id"]
    while pid and pid not in seen:
        seen.add(pid)
        parent = _todo(con, pid)
        if parent is None:
            break
        parents.append({"id": pid, "title": parent["title"], "priority": parent["priority"],
                        "contexts": [c["body"] for c in contexts.for_todo(con, pid)]})
        pid = parent["parent_id"]
    related = [dict(r) for r in con.execute(
        "SELECT t.id, t.title FROM edges e JOIN todos t ON t.id = CAST("
        " CASE WHEN e.src_id = ? THEN e.dst_id ELSE e.src_id END AS INTEGER)"
        " WHERE e.relation = 'related' AND e.state <> 'rejected' AND e.src_kind = 'todo' AND e.dst_kind = 'todo'"
        " AND ? IN (e.src_id, e.dst_id)", (str(todo_id), str(todo_id)))]
    running = [r[0] for r in con.execute(
        "SELECT DISTINCT t.title FROM stage_item_runs r JOIN stage_items i ON i.id = r.item_id"
        " JOIN todo_stages s ON s.id = i.stage_id JOIN todos t ON t.id = s.todo_id"
        f" WHERE r.status = 'running' AND t.id <> ? AND t.{queue.OPEN}", (todo_id,))]
    blocked = [r[0] for r in con.execute(
        f"SELECT title FROM todos WHERE {queue.OPEN} AND COALESCE(mgr_blocked, 'none') <> 'none' AND id <> ?",
        (todo_id,))]
    level, nth, size, after = queue.position(con, todo_id)
    return {
        "todo": {"id": todo_id, "title": row["title"], "priority": row["priority"], "due": row["mgr_due_at"],
                 "place": f"단계 {level or '미정'} 줄 {nth}/{size}번째" + (f", 바로 뒤 #{after}" if after else ", 맨 뒤")
                 if nth else "없음",
                 "contexts": [c["body"] for c in contexts.for_todo(con, todo_id)]},
        "parents": parents,
        "related": related,
        "running": running,
        "blocked": blocked,
        "queue": open_queue(con, todo_id)[:QUEUE_LIMIT],
    }


def open_queue(con, exclude=None):
    """열린 할일 줄 — [{id, level, title, reason}] 단계 높은 순, 같은 단계는 queue_pos 순"""
    rows = con.execute(
        f"SELECT t.id, t.title, t.priority, t.mgr_due_at, t.queue_pos,"
        " (SELECT reason FROM todo_rankings k WHERE k.todo_id = t.id ORDER BY k.created_at DESC, k.id DESC LIMIT 1)"
        f" AS reason FROM todos t WHERE {queue.OPEN} AND COALESCE(role, '') = '' AND id IS NOT ?", (exclude,)).fetchall()
    out = [{"id": r["id"], "level": queue.effective_priority(r["priority"], r["mgr_due_at"]), "title": r["title"],
            "reason": r["reason"], "pos": r["queue_pos"]} for r in rows]
    out.sort(key=lambda x: (-x["level"], x["pos"] is None, x["pos"] or 0, x["id"]))
    return out


def prompt(data, hint=None):
    todo = data["todo"]
    parents = "\n".join(
        f"  #{p['id']} (단계 {p['priority'] or '미정'}) {p['title']}"
        + "".join(f"\n    - {c}" for c in p["contexts"]) for p in data["parents"]) or "(없음)"
    lines = "\n".join(
        f"  #{q['id']} 단계 {q['level'] or '미정'} | {q['title'][:70]}" + (f" | 이유: {q['reason']}" if q["reason"] else "")
        for q in data["queue"]) or "(없음)"
    return PROMPT.format(
        title=todo["title"], due=todo["due"] or "(없음)", current=todo["priority"] or "미정", place=todo["place"],
        contexts="\n".join(f"- {c}" for c in todo["contexts"]) or "(없음)",
        hint=hint or "(없음)", parents=parents,
        related="\n".join(f"  #{r['id']} {r['title']}" for r in data["related"]) or "(없음)",
        running="\n".join(f"  {t}" for t in data["running"]) or "(없음)",
        blocked="\n".join(f"  {t}" for t in data["blocked"]) or "(없음)",
        queue=lines,
    )


def parse(text):
    """→ {level, before, reason} | None"""
    match = JSON_OBJECT.search(text or "")
    if not match:
        return None
    try:
        data = json.loads(match.group())
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    level, before = data.get("level"), data.get("before")
    reason = str(data.get("reason") or "").strip()
    if not _is_int(level) or level not in LEVELS or not reason:
        return None
    if isinstance(before, (bool, float)) or (before is not None and not isinstance(before, (int, str))):
        return None
    return {"level": level, "before": linker._int(before), "reason": reason}


def _is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def ask(text):
    try:
        return parse(linker.call_model(text))
    except Exception:  # 실행 파일 없음·시간 초과
        return None


def rank(con, todo_id, hint=None, ask_fn=None):
    """→ {todo_id, level, before, queue_pos, reason} | None(모델 실패, 바뀐 것 없음)"""
    if not con.execute(f"SELECT 1 FROM todos WHERE id=? AND {queue.OPEN}", (todo_id,)).fetchone():
        raise Validation(f"열린 할일 {todo_id} 없음")
    verdict = (ask_fn or ask)(prompt(facts(con, todo_id), hint))
    if verdict is None:
        return None
    with transaction(con):
        row = _todo(con, todo_id)
        level = queue.effective_priority(verdict["level"], row["mgr_due_at"])
        if verdict["before"]:
            pos = queue.before_pos(con, level, todo_id, verdict["before"])
        elif level == queue.effective_priority(row["priority"], row["mgr_due_at"]):
            pos = None  # 같은 단계·자리 지정 없음 → 그대로
        else:
            pos = queue.tail_pos(con, level, todo_id)
        con.execute("UPDATE todos SET priority=?, queue_pos=COALESCE(?, queue_pos) WHERE id=?",
                    (verdict["level"], pos, todo_id))
        con.execute("INSERT INTO todo_rankings(todo_id, priority, reason, created_at) VALUES (?, ?, ?, ?)",
                    (todo_id, verdict["level"], verdict["reason"], now()))
    return {"todo_id": todo_id, **verdict, "queue_pos": _todo(con, todo_id)["queue_pos"]}


def stale_ids(con):
    """다시 판정할 열린 할일 — 판정 기록이 없거나, 우선순위 미정이거나, 자기·상위 할일의 마지막 맥락 시각 > 자기 마지막 판정 시각"""
    ctx = dict(con.execute("SELECT todo_id, MAX(created_at) FROM todo_contexts GROUP BY todo_id").fetchall())
    ranked = dict(con.execute("SELECT todo_id, MAX(created_at) FROM todo_rankings GROUP BY todo_id").fetchall())
    parents = dict(con.execute("SELECT id, parent_id FROM todos WHERE parent_id IS NOT NULL").fetchall())
    out = []
    for todo_id, priority in con.execute(
            f"SELECT id, priority FROM todos WHERE {queue.OPEN} AND COALESCE(role, '') = '' ORDER BY id"):
        if priority is None or todo_id not in ranked:
            out.append(todo_id)
            continue
        last, seen, cur = "", set(), todo_id
        while cur is not None and cur not in seen:
            seen.add(cur)
            last = max(last, ctx.get(cur) or "")
            cur = parents.get(cur)
        if last > ranked[todo_id]:
            out.append(todo_id)
    return out


def _todo(con, todo_id):
    return con.execute(
        "SELECT id, title, priority, parent_id, mgr_due_at, queue_pos FROM todos WHERE id=?", (todo_id,)).fetchone()


PROMPT = """너는 한 사람의 할일 대기열을 관리한다. 아래 할일의 우선순위 단계와 줄 자리를 정하라.

## 할일
제목: {title}
마감: {due}
지금 단계: {current}
지금 자리: {place}
맥락(오래된 순):
{contexts}
이번 판정 요청 메모: {hint}

## 상위 할일(가까운 순)
{parents}

## 관련 할일
{related}

## 지금 진행 중인 일
{running}

## 막힌 일
{blocked}

## 열린 할일 줄(단계 높은 순, 같은 단계는 앞에서부터)
{queue}

## 기준
level: 1 낮음 · 2 보통 · 3 급함(마감 영업일 2일 안·장애·운영 영향) · 4 매우 급함(지금 장애). 1~4 밖은 없다.
마감 하한은 시스템이 따로 적용하니 마감만 보고 올리지 않아도 된다. 맥락에 근거가 없으면 2.
before: 정한 단계의 줄에서 이 할일을 바로 앞에 끼울 할일 id. 지금 단계를 유지하며 null 이면 지금 자리 그대로,
단계를 바꾸며 null 이면 그 단계 맨 뒤.
같은 단계 안에서 이 할일이 기존 할일보다 먼저 해야 할 근거(상위 목표·마감·다른 일을 막음)가 있을 때만 끼운다.
reason: 단계와 자리의 근거 한 줄.

JSON 하나만 출력한다:
{{"level": 2, "before": null, "reason": "한 줄"}}
"""

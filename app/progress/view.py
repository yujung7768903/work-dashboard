"""진행 지도 파생 값. 저장하지 않고 계산만"""
from collections import defaultdict
from itertools import combinations

from app.progress.asks import PENDING
from app.progress.plan import INTERRUPTED, PLANNER_ITEM, PLANNER_STAGE

FINISHED_ITEM_STATUSES = ("done", "failed", "skipped")
WAITING = "waiting"  # 조건 대기 — planner 가 확인해 done
ATTEMPT_PURPOSES = ("primary", "retry")
NOT_READY = object()  # 선행 항목이 아직 안 끝남
RUN_KEYS = ("id", "purpose", "status", "executor", "provider", "model", "session_id", "agent_ref",
            "result", "fail_reason", "done_count", "started_at", "completed_at")


def item_status(con, item_id):
    """skipped | pending_decision | pending_confirm | doing | done | failed | todo"""
    row = con.execute("SELECT skip_reason, wait_check FROM stage_items WHERE id=?", (item_id,)).fetchone()
    runs = [dict(r) for r in con.execute("SELECT * FROM stage_item_runs WHERE item_id=? ORDER BY id", (item_id,))]
    asks = [dict(r) for r in con.execute("SELECT kind, status FROM todo_asks WHERE item_id=? ORDER BY id", (item_id,))]
    return _status(row[0] if row else None, runs, asks, row[1] if row else None)


def has_open_runs(con, session_id):
    """세션에 planned·running 수행이 남았는지"""
    return bool(con.execute(
        "SELECT 1 FROM stage_item_runs WHERE session_id=? AND status IN ('planned','running') LIMIT 1",
        (session_id,),
    ).fetchone())


def progress(con, todo_id):
    """{"done", "total", "percent"} — 이전 기록 단계 제외, 항목 없으면 percent None"""
    snap = _load(con, todo_id)
    return _progress([snap.status[i] for i in snap.items])


def work_summary(con, todo_id):
    """{"items": [지금 수행 중인 세부 할일 제목], "progress": progress()} — 목록 한 줄용"""
    snap = _load(con, todo_id)
    return {
        "items": [item["title"] for item_id, item in snap.items.items()
                  if any(run["status"] == "running" for run in snap.runs[item_id])],
        "progress": _progress([snap.status[i] for i in snap.items]),
    }


def columns(con, todo_id):
    """항목 id → 열(선행 최장 경로, 0부터)"""
    return _columns(_load(con, todo_id))


def stage_times(con, stage_id):
    """(시작, 종료) — 최소 started_at, 모든 항목이 끝났을 때 최대 completed_at. 없는 단계면 None"""
    row = con.execute("SELECT todo_id FROM todo_stages WHERE id=?", (stage_id,)).fetchone()
    if not row:
        return None
    return _stage_times(_load(con, row[0], include_records=True), stage_id)


def map_payload(con, todo_id):
    """진행 지도 화면 데이터 — 단계 × 실행 주체 카드, 선행 화살표, 놓친 병렬"""
    snap = _load(con, todo_id)
    cols = _columns(snap)
    overall = _progress([snap.status[i] for i in snap.items])
    todo = con.execute("SELECT status FROM todos WHERE id=?", (todo_id,)).fetchone()
    stages = [_stage_payload(snap, stage, cols) for stage in snap.stages]
    _attach_session_keys(con, [card for stage in stages for card in stage["cards"]])
    return {
        "progress": overall,
        "stages": stages,
        "edges": [[before, after] for after, befores in sorted(snap.after.items()) for before in sorted(befores)],
        "missed_parallel": _missed_parallel(snap),
        "needs_close": bool(overall["total"]) and overall["done"] == overall["total"]
        and (todo is None or todo["status"] != "done"),
    }


class _Snapshot:
    """할일 하나의 단계·항목·수행·선행·질문"""

    def __init__(self):
        self.stages = []
        self.items = {}
        self.runs = defaultdict(list)
        self.after = defaultdict(set)
        self.asks = defaultdict(list)
        self.status = {}
        self.planner = None  # 이 할일 planner 세션(sessions.id) — 끝났어도 마지막 planner


def _load(con, todo_id, include_records=False):
    """planner 항목은 모든 할일에 공통이라 빼고 읽음 — 진행 지도·진행률·단계 시각 어디에도 안 잡힘"""
    snap = _Snapshot()
    record_filter = "" if include_records else " AND s.is_record=0"
    item_rows = con.execute(
        "SELECT i.* FROM stage_items i JOIN todo_stages s ON s.id = i.stage_id"
        f" WHERE s.todo_id=?{record_filter} AND NOT (s.category_code=? AND s.title=? AND i.title=?)"
        " ORDER BY s.seq, i.seq", (todo_id, *PLANNER_STAGE, PLANNER_ITEM))
    snap.items = {row["id"]: dict(row) for row in item_rows}
    used = {item["stage_id"] for item in snap.items.values()}
    snap.stages = [dict(r) for r in con.execute(
        f"SELECT s.* FROM todo_stages s WHERE s.todo_id=?{record_filter} ORDER BY s.seq", (todo_id,))
        if not (r["id"] not in used and (r["category_code"], r["title"]) == PLANNER_STAGE)]
    ids = tuple(snap.items)
    if ids:
        marks = ",".join("?" * len(ids))
        for row in con.execute(f"SELECT * FROM stage_item_runs WHERE item_id IN ({marks}) ORDER BY id", ids):
            snap.runs[row["item_id"]].append(dict(row))
        for row in con.execute(f"SELECT item_id, after_item_id FROM item_dependencies WHERE item_id IN ({marks})", ids):
            snap.after[row["item_id"]].add(row["after_item_id"])
        for row in con.execute(f"SELECT * FROM todo_asks WHERE item_id IN ({marks}) ORDER BY id", ids):
            snap.asks[row["item_id"]].append(_ask_payload(con, row))
    planner = con.execute(
        "SELECT r.session_id FROM stage_item_runs r JOIN stage_items i ON i.id = r.item_id"
        " JOIN todo_stages s ON s.id = i.stage_id WHERE s.todo_id=? AND s.category_code=? AND s.title=?"
        " AND i.title=? AND s.is_record=0 AND r.session_id IS NOT NULL ORDER BY r.started_at DESC, r.id DESC LIMIT 1",
        (todo_id, *PLANNER_STAGE, PLANNER_ITEM)).fetchone()
    snap.planner = planner[0] if planner else None
    for item_id, item in snap.items.items():
        snap.status[item_id] = _status(item["skip_reason"], snap.runs[item_id], snap.asks[item_id], item["wait_check"])
    return snap


ASK_ITEM_STATUS = {"answered": "done", "cancelled": "skipped"}  # 수행 없는 질문 항목의 마지막 질문 → 항목 status


def _status(skip_reason, runs, asks, wait_check=None):
    """asks: 항목에 걸린 질문(id 순, kind·status). 조건 대기 항목은 끝나기 전까지 waiting"""
    status = _base_status(skip_reason, runs, asks)
    return WAITING if wait_check and status == "todo" else status


def _base_status(skip_reason, runs, asks):
    if skip_reason:
        return "skipped"
    open_kinds = {ask["kind"] for ask in asks if ask["status"] == "open"}
    if open_kinds:
        return PENDING["decision" if "decision" in open_kinds else "confirm"]
    if any(run["status"] == "running" for run in runs):
        return "doing"
    tried = [run for run in runs if run["purpose"] in ATTEMPT_PURPOSES and run["status"] != "planned"]
    if tried and tried[-1]["status"] in ("done", "failed"):
        return tried[-1]["status"]
    if not tried and asks:
        return ASK_ITEM_STATUS.get(asks[-1]["status"], "todo")
    return "todo"


def _interrupted(status, runs):
    """대기로 돌아간 이유가 세션이 닫혀 끊긴 수행인가"""
    tried = [run for run in runs if run["purpose"] in ATTEMPT_PURPOSES and run["status"] != "planned"]
    return status == "todo" and bool(tried) and tried[-1]["status"] == INTERRUPTED


def _progress(statuses):
    total = len(statuses)
    done = sum(status in FINISHED_ITEM_STATUSES for status in statuses)
    return {"done": done, "total": total, "percent": round(done * 100 / total) if total else None}


def _columns(snap):
    cols = {}

    def col(item_id):
        if item_id not in cols:
            cols[item_id] = 1 + max((col(b) for b in snap.after[item_id] if b in snap.items), default=-1)
        return cols[item_id]

    for item_id in snap.items:
        col(item_id)
    return cols


def _stage_times(snap, stage_id):
    item_ids = [i for i, item in snap.items.items() if item["stage_id"] == stage_id]
    runs = [run for i in item_ids for run in snap.runs[i]]
    starts = [run["started_at"] for run in runs if run["started_at"]]
    ends = [run["completed_at"] for run in runs if run["completed_at"]]
    finished = item_ids and all(snap.status[i] in FINISHED_ITEM_STATUSES for i in item_ids)
    return (min(starts) if starts else None, max(ends) if finished and ends else None)


def _stage_payload(snap, stage, cols):
    item_ids = [i for i, item in snap.items.items() if item["stage_id"] == stage["id"]]
    cards = {}
    for item_id in item_ids:
        key = _executor_key(snap.runs[item_id], snap.items[item_id], snap.planner)
        cards.setdefault(key, []).append(_item_payload(snap, item_id, cols))
    started, completed = _stage_times(snap, stage["id"])
    return {
        "id": stage["id"],
        "category": stage["category_code"],
        "title": stage["title"],
        "progress": _progress([snap.status[i] for i in item_ids]),
        "started_at": started,
        "completed_at": completed,
        "cards": [
            {"executor": key[0], "session_id": key[1], "agent_ref": key[2], "provider": key[3],
             "worker": "session" if key[4] else None, "model": _card_model(snap, items), "items": items}
            for key, items in cards.items()
        ],
    }


def _attach_session_keys(con, cards):
    """카드 claude_session_id — 세션 라벨용"""
    ids = {card["session_id"] for card in cards if card["session_id"]}
    keys = {}
    if ids:
        marks = ",".join("?" * len(ids))
        keys = dict(con.execute(f"SELECT id, claude_session_id FROM sessions WHERE id IN ({marks})", tuple(ids)).fetchall())
    for card in cards:
        card["claude_session_id"] = keys.get(card["session_id"])


def _executor_key(runs, item, planner):
    """카드 구분 — 계획상 실행 단위. (executor, session_id, agent_ref, provider, 별도 세션 항목 id)
    실행 주체가 정해진 수행이 있으면 그 주체(외부 도구는 provider 까지).
    없으면 계획대로 — 별도 세션 항목은 항목마다 자기 카드(세션 하나가 항목 하나를 맡음),
    지정 없는 항목은 planner 가 하는 일이라 planner 카드. planner 를 모르면 미정"""
    attempts = [run for run in runs if run["purpose"] in ATTEMPT_PURPOSES and run["executor"]]
    if attempts:
        last = attempts[-1]
        provider = last["provider"] if last["executor"] == "external" else None
        return (last["executor"], last["session_id"], last["agent_ref"], provider, None)
    if item.get("worker") == "session":
        return (None, None, None, None, item["id"])
    if planner is not None:
        return ("session", planner, None, None, None)
    return (None, None, None, None, None)


def _card_model(snap, items):
    """카드 첫 항목 마지막 primary/retry 수행의 모델"""
    attempts = [run for run in snap.runs[items[0]["id"]] if run["purpose"] in ATTEMPT_PURPOSES]
    return attempts[-1]["model"] if attempts else None


def _item_payload(snap, item_id, cols):
    item, runs = snap.items[item_id], snap.runs[item_id]
    counted = [run["done_count"] for run in runs if run["done_count"] is not None]
    failed = [run["fail_reason"] for run in runs if run["status"] == "failed"]
    return {
        "id": item_id,
        "title": item["title"],
        "status": snap.status[item_id],
        "col": cols[item_id],
        "target_count": item["target_count"],
        "worker": item["worker"],
        "wait_check": item["wait_check"],
        "done_count": counted[-1] if counted else None,
        "reason": item["skip_reason"] or (failed[-1] if failed else None),
        "interrupted": _interrupted(snap.status[item_id], runs),
        "asks": snap.asks[item_id],
        "runs": [{key: run[key] for key in RUN_KEYS} for run in runs],
    }


def _ask_payload(con, row):
    ask = {key: row[key] for key in ("id", "kind", "question", "status", "version", "run_id",
                                     "answer_option_id", "answer", "answered_at")}
    ask["options"] = [dict(r) for r in con.execute(
        "SELECT id, seq, label, detail, recommended FROM ask_options WHERE ask_id=? ORDER BY seq", (row["id"],))]
    return ask


def _missed_parallel(snap):
    """같은 때 시작 가능했는데 수행 시간이 겹치지 않은 항목 쌍. 선행 미완료 항목 제외"""
    spans = {i: _span(snap.runs[i]) for i in snap.items}
    candidates = [i for i in sorted(snap.items) if spans[i]]
    ready = {i: _ready_at(snap, i) for i in candidates}
    ancestors = {i: _ancestors(snap, i) for i in candidates}
    pairs = []
    for a, b in combinations(candidates, 2):
        if ready[a] is NOT_READY or ready[a] != ready[b]:
            continue
        if a in ancestors[b] or b in ancestors[a]:
            continue
        if spans[a][1] <= spans[b][0] or spans[b][1] <= spans[a][0]:
            pairs.append([a, b])
    return pairs


def _span(runs):
    """primary/retry 수행 (최초 시작, 마지막 끝). 끝나지 않았으면 None"""
    attempts = [run for run in runs if run["purpose"] in ATTEMPT_PURPOSES and run["started_at"]]
    if not attempts or any(run["completed_at"] is None for run in attempts):
        return None
    return (min(run["started_at"] for run in attempts), max(run["completed_at"] for run in attempts))


def _ready_at(snap, item_id):
    """시작 가능 시각 — 선행 항목의 마지막 끝 시각, 선행 없으면 None, 선행이 안 끝났으면 NOT_READY"""
    befores = snap.after[item_id]
    if any(snap.status[before] not in FINISHED_ITEM_STATUSES for before in befores):
        return NOT_READY
    spans = [_span(snap.runs[before]) for before in befores]
    return max((span[1] for span in spans if span), default=None)


def _ancestors(snap, item_id):
    seen, stack = set(), list(snap.after[item_id])
    while stack:
        node = stack.pop()
        if node not in seen:
            seen.add(node)
            stack.extend(snap.after[node])
    return seen

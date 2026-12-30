"""할일 연관성 판정 — 할일을 만들기 전 판정(check)과 만든 뒤 반영(run).

흐름:
- 만들기 전: check 로 판정만. chat(할일 아님)이면 만들지 않고, 확신이 낮으면 사용자에게 묻는다
- 만든 뒤: run 에 그 판정을 넘겨 반영. 판정이 없으면 linker 를 다시 부른다
- 등록하는 쪽은 모두 dash.py task add(app/tasks)로 부른다. dash.py link-judge 는 판정만 다시 돌릴 때

반영 규칙:
- 상위 목표의 하위(step·task + target): 확신이 LINK_JUDGE_MIN_CONFIDENCE 이상이면 상위로 확정(parent_id 까지),
  밑이면 제안 — 트리에서 확인·거절
- 비슷한 옛 일(similar): 관련 연결. 같은 기준으로 확정·제안
- 할일 아님(chat): check 단계에서 걸러져 오지 않는 것이 정상. 오면 연결 없이 끝
- 같은 일(same + target): 합치기 제안(duplicate). 확신과 무관하게 사람이 확인한다 — 합치기는 단계·세션·연결을
  옮기는 일이라 틀리면 되돌리기가 번거롭다. 확인하면 todo_merge 가 합친다

판정 기록(link_judgments)이 있는 할일은 다시 묻지 않는다
"""
import json
from datetime import datetime, timedelta, timezone

from app.constants import (
    BY_LINKER,
    EDGE_CONFIRMED,
    EDGE_PROPOSED,
    EDGE_REJECTED,
    LINK_JUDGE_MIN_CONFIDENCE,
    LINK_JUDGE_PENDING_DAYS,
    NODE_TODO,
    REL_DUPLICATE,
    REL_PARENT,
    REL_RELATED,
)
from app.db import now, transaction
from app.errors import Validation
from app.repositories import graph as graph_repo
from app.repositories import todos as todo_repo
from app.linking import linker


CHECK_TASK = 0  # check 종료 코드 — 할일
CHECK_CHAT = 3  # 할일 아님, 확신 높음
CHECK_ASK = 4  # 할일 아님, 확신 낮음 — 사용자 확인


def check(con, title, detail=None, ask=None, cwd=None):
    """할일을 만들기 전 판정 → (판정, 종료 코드). cwd: 요청한 세션의 위치 — 같은 레포 신호로 쓴다"""
    verdict = (ask or linker.ask)(linker.facts(con, {"title": title, "body": detail or "", "cwd": cwd}))
    return verdict, check_code(verdict)


def check_code(verdict):
    if verdict.get("action") != linker.CHAT:
        return CHECK_TASK
    return CHECK_CHAT if (verdict.get("confidence") or 0.0) >= LINK_JUDGE_MIN_CONFIDENCE else CHECK_ASK


def run(con, todo_id, ask=None, dry_run=False, verdict=None):
    """{todo_id, skipped|verdict, applied: [한 줄]}. verdict 를 주면 linker 를 부르지 않음"""
    todo = todo_repo.get(con, todo_id)
    if reason := _skip_reason(con, todo):
        return {"todo_id": todo_id, "skipped": reason, "applied": []}
    if verdict is None:
        item = {"title": todo["title"], "body": todo.get("note") or ""}
        verdict = (ask or linker.ask)(linker.facts(con, item, exclude=[todo_id]))
    applied = [] if dry_run else apply(con, todo_id, verdict)
    if not dry_run:
        with transaction(con):
            con.execute("INSERT OR REPLACE INTO link_judgments(todo_id, judged_at, verdict) VALUES(?,?,?)",
                        (todo_id, now(), json.dumps(verdict, ensure_ascii=False)))
    return {"todo_id": todo_id, "verdict": verdict, "applied": applied}


def pending(con, days=LINK_JUDGE_PENDING_DAYS):
    """판정 기록도 상위도 없는 최근 열린 할일 id — 뒤에서 부른 판정이 실패했을 때 다시 훑는다"""
    since = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(timespec="seconds")
    rows = con.execute(
        "SELECT id FROM todos WHERE role IS NULL AND status NOT IN ('done', 'invalid') AND parent_id IS NULL AND created_at>=?"
        " AND id NOT IN (SELECT todo_id FROM link_judgments) ORDER BY id", (since,))
    return [row["id"] for row in rows if not _skip_reason(con, todo_repo.get(con, row["id"]))]


def apply(con, todo_id, verdict):
    applied = []
    target, confidence = verdict.get("target"), verdict.get("confidence") or 0.0
    sure = confidence >= LINK_JUDGE_MIN_CONFIDENCE
    note = f"자동 판정 {confidence:.2f} — {verdict.get('reason') or ''}".rstrip(" —")
    if verdict.get("action") == linker.CHAT:
        return []
    if target and target != todo_id and _exists(con, target):
        if verdict.get("action") == "same":
            _edge(con, target, todo_id, REL_DUPLICATE, None, f"같은 일로 보임 — {note}", EDGE_PROPOSED)
            applied.append(f"#{target} 와 합치기 제안")
        elif basis := linker.parent_basis(verdict):
            if sure and _set_parent(con, todo_id, target, basis, note):
                applied.append(f"#{target} 아래로 확정({basis})")
            elif _edge(con, target, todo_id, REL_PARENT, basis, note, EDGE_PROPOSED):
                applied.append(f"#{target} 아래로 제안({basis})")
    state = EDGE_CONFIRMED if (verdict.get("similar_confidence") or 0.0) >= LINK_JUDGE_MIN_CONFIDENCE else EDGE_PROPOSED
    for other in verdict.get("similar") or []:
        if other != todo_id and _exists(con, other) and _edge(
                con, todo_id, other, REL_RELATED, None, "비슷한 옛 일 — 결과물·방법 참고", state):
            applied.append(f"#{other} 비슷한 옛 일({'확정' if state == EDGE_CONFIRMED else '제안'})")
    return applied


def _skip_reason(con, todo):
    if todo.get("role"):
        return "단계"
    if todo.get("status") == "done":
        return "끝남"
    if todo.get("parent_id") or graph_repo.ancestors(con, (NODE_TODO, str(todo["id"]))):
        return "상위 있음"
    if con.execute("SELECT 1 FROM link_judgments WHERE todo_id=?", (todo["id"],)).fetchone():
        return "판정함"
    return None


def _set_parent(con, todo_id, parent_id, basis, note):
    """상위를 parent_id 로 확정하고, 그 짝 연결에 판정 기준·사유를 적는다. 순환이면 False"""
    try:
        todo_repo.update(con, todo_id, parent_id=parent_id)
    except Validation:
        return False
    edge = graph_repo._find(con, (NODE_TODO, str(parent_id)), (NODE_TODO, str(todo_id)), REL_PARENT)
    if edge:
        graph_repo.update_edge(con, edge["id"], basis=basis, evidence=note)
    return True


def _edge(con, src, dst, relation, basis, evidence, state):
    try:
        edge = graph_repo.add_edge(con, (NODE_TODO, str(src)), (NODE_TODO, str(dst)), relation, basis=basis,
                                   evidence=evidence, state=state, created_by=BY_LINKER)
    except Validation:  # 순환이면 남기지 않는다
        return None
    return edge if edge["state"] != EDGE_REJECTED else None  # 사람이 거절한 연결은 되살리지 않는다


def _exists(con, todo_id):
    return con.execute("SELECT 1 FROM todos WHERE id=?", (todo_id,)).fetchone() is not None

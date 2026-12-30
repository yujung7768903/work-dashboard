"""할일 접수 — 요청이 어디로 갈지만 정한다. 계획을 고치는 것은 planner 몫

| linker 판정                     | 살아 있는 다른 planner 있음 | 없음                      |
| ------------------------------- | --------------------------- | ------------------------- |
| 할일 아님                       | 등록 안 함                  | 등록 안 함                |
| 관련 할일 없음                  | —                           | 새 할일                   |
| 그대로 이어서(same)             | 그 세션으로 안내            | planner 를 이어받음       |
| 그 할일의 일부(step)            | planner 에 전달             | planner 를 이어받음       |
| 완료 조건이 따로 있는 일(task)  | planner 에 전달             | 하위 할일                 |
| 애매함                          | 사용자에게 물음             | 사용자에게 물음           |

물을 사용자가 없는 등록(unattended, 새 요청 훑기 등)은 확신 높은 same 만 기존 할일에 덧붙이고 그 밖은 새 할일 —
요청을 잃는 것보다 합치기 제안이 남는 쪽
"""
from dataclasses import dataclass, field
from enum import Enum

from app import planner, progress
from app.constants import CLOSED_STATUSES, LINK_JUDGE_MIN_CONFIDENCE
from app.repositories import sessions as session_repo
from app.repositories import todos as todo_repo
from app.linking import link_judge
from app.tasks import manage

SAME, STEP = "same", "step"


class Outcome(Enum):
    CHAT = "할일 아님"
    ASK = "사용자에게 물음"
    CREATED = "새 할일"
    JOINED = "기존 할일을 이어받음"
    OWN = "이 세션이 이미 총괄하는 할일"
    ELSEWHERE = "다른 세션이 하고 있음"
    FORWARDED = "planner 에 전달"
    MERGED = "기존 할일에 덧붙임"
    ASKED = "질문으로 남김"


@dataclass
class Intake:
    outcome: Outcome
    todo: dict = None
    reason: str = ""
    planner: dict = None  # ELSEWHERE·FORWARDED 는 지금 planner, JOINED 는 물러난 planner
    request: dict = None
    applied: list = field(default_factory=list)


def add(con, title, detail=None, session=None, parent_id=None, force=False, ask=None, agents_fn=None, push=None,
        values=None, unattended=False):
    """session 이 없으면 등록만 한다. force: 사용자가 할일이라고 확인한 것이라 판정하지 않음
    values: 출처·마감 등 할일 칸(app.tasks.manage). unattended: 되물을 사용자가 없는 등록"""
    if force:
        return _create(con, title, detail, session, parent_id, values=values)
    cwd = (session_repo.find(con, session) or {}).get("cwd") if session else None
    verdict, code = link_judge.check(con, title, detail, ask=ask, cwd=cwd)
    reason = verdict.get("reason") or ""
    if unattended:
        return _add_unattended(con, title, detail, parent_id, verdict, values)
    if code == link_judge.CHECK_CHAT:
        return Intake(Outcome.CHAT, reason=reason)
    # 판정 실패(action 없음)를 할일로 치면 질문이 등록된다
    if code == link_judge.CHECK_ASK or verdict.get("action") is None:
        return Intake(Outcome.ASK, reason=reason)
    action, target = verdict["action"], _open_target(con, verdict)
    sure = (verdict.get("confidence") or 0.0) >= LINK_JUDGE_MIN_CONFIDENCE
    if target and not sure and action in (SAME, STEP):
        return Intake(Outcome.ASK, todo=target, reason=reason)
    if target and sure and session:
        found = _route(con, action, target, detail or title, session, agents_fn, push)
        if found:
            found.reason = reason
            return found
    return _create(con, title, detail, session, parent_id, verdict, values)


def _add_unattended(con, title, detail, parent_id, verdict, values):
    target = _open_target(con, verdict)
    if target and verdict.get("action") == SAME and (verdict.get("confidence") or 0.0) >= LINK_JUDGE_MIN_CONFIDENCE:
        manage.append_request(con, target["id"], detail or title, values or {})
        return Intake(Outcome.MERGED, todo=todo_repo.get(con, target["id"]), reason=verdict.get("reason") or "")
    # 판정 실패(action 없음)는 판정 기록을 남기지 않음 → 뒤의 link-judge 가 다시 판정
    return _create(con, title, detail, None, parent_id, verdict if verdict.get("action") else None, values)


def _route(con, action, target, body, session, agents_fn, push):
    """관련 할일이 정해진 요청의 갈 곳. 새 할일로 만들 것이면 None"""
    live = planner.live_planner(con, target["id"], agents_fn=agents_fn)
    if live and live["claude_session_id"] == session:
        return Intake(Outcome.OWN, todo=target)
    if live and action == SAME:
        return Intake(Outcome.ELSEWHERE, todo=target, planner=live)
    if live:
        request = planner.requests.send(con, target["id"], session, body, push=push)
        return Intake(Outcome.FORWARDED, todo=target, planner=live, request=request)
    if action in (SAME, STEP):
        previous = planner.last_planner(con, target["id"])
        session_repo.link_todo(con, session, target["id"])
        return Intake(Outcome.JOINED, todo=todo_repo.get(con, target["id"]), planner=previous)
    return None


def take_over(con, session, todo_id, push=None):
    """사용자가 이 세션에서 하겠다고 함 → planner 교체. 물러난 세션에는 멈추고 정리하라고 알림
    → (물러난 세션 또는 None, 알림이 닿았는지)"""
    row = session_repo.get(con, session)
    _, previous_id = progress.transfer_planner(con, todo_id, row["id"], cwd=row["cwd"])
    session_repo.link_todo(con, session, todo_id)
    if previous_id is None:
        return None, False
    notice = (
        f"# planner 교체\n사용자가 할일 {todo_id} 을 세션 {session[:8]} 에서 이어가기로 했다. 새 작업을 시작하지 않는다. "
        "진행 중인 세부 할일은 plan done 또는 plan fail 로 닫고, 커밋 안 한 변경·실패한 시도·다음 할 일을 "
        f"task update {todo_id} --note 에 이어 적은 뒤 멈춘다"
    )
    return session_repo.get_by_row_id(con, previous_id), (push or planner.push)(con, previous_id, notice)


def _open_target(con, verdict):
    """관련 할일. 없거나 이미 끝났으면 None — 끝난 할일에 새 작업을 얹지 않는다"""
    target = verdict.get("target")
    if not target or not con.execute("SELECT 1 FROM todos WHERE id=?", (target,)).fetchone():
        return None
    todo = todo_repo.get(con, target)
    return todo if todo["status"] not in CLOSED_STATUSES else None


def _create(con, title, detail, session, parent_id, verdict=None, values=None):
    todo = todo_repo.create(con, title, note=detail, parent_id=parent_id)
    if values:
        manage.record_source(con, todo["id"], {**values, "detail": detail})
    applied = link_judge.run(con, todo["id"], verdict=verdict)["applied"] if verdict else []
    if session:
        session_repo.link_todo(con, session, todo["id"])
    return Intake(Outcome.CREATED, todo=todo_repo.get(con, todo["id"]), reason=(verdict or {}).get("reason") or "",
                  applied=applied)

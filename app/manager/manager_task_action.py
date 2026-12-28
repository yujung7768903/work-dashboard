"""할일 바로 처리 — 매니저 탭 케밥·할일 상세 하단 바의 완료·삭제·우선순위

- 매니저를 거치지 않음 → 원 세션에 넘길 글이 없는 일만. 피드백은 task_report·decision_answer 경로
- 완료: 사용자가 누른 것이 곧 확인, 바로 닫음
- 삭제: 무효로 닫음, 행은 남음
"""
from app.errors import Validation
from app.manager import manager_panel
from app.tasks import fields, manage

DONE_TEXT = "작업 대시보드에서 완료 처리를 눌렀다"
REMOVE_TEXT = "작업 대시보드에서 삭제를 눌렀다"


def done(con, task_id, note=None):
    """사용자 완료 → 처리 뒤 매니저 탭 줄 모양"""
    close_done(con, task_id, note)
    return _item(con, task_id)


def close_done(con, task_id, note=None):
    """사용자 완료. 할일 상세 완료·선행 완료 처리도 사용"""
    _check_open(con, task_id)
    manage.confirm(con, task_id, " ".join((note or "").split()) or DONE_TEXT)


def remove(con, task_id):
    """할일 제거 — 무효로 닫음"""
    _check_open(con, task_id)
    manage.close(con, task_id, "invalid", REMOVE_TEXT)
    return _item(con, task_id)


def set_priority(con, task_id, priority):
    """우선순위 지정, 클수록 먼저"""
    value = fields.priority(priority)
    _check_open(con, task_id)
    manage.update(con, task_id, {"priority": value})
    return _item(con, task_id)


def apply(con, task_id, action, body=None):
    """POST manager-task-action 진입점 — action: done·remove·priority"""
    body = body or {}
    if action == "done":
        return done(con, task_id, body.get("note"))
    if action == "remove":
        return remove(con, task_id)
    if action == "priority":
        return set_priority(con, task_id, body.get("priority"))
    raise Validation("action 은 done·remove·priority 중 하나여야 합니다")


def _check_open(con, task_id):
    if manage.get(con, task_id)["status"] in manage.CLOSED:
        raise Validation(f"이미 닫힌 할일입니다: #{task_id}")


def _item(con, task_id):
    """처리 뒤 매니저 탭 줄 모양, 닫힌 할일 포함"""
    return {"task": manager_panel.task_item(task_id, con=con)}

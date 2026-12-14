"""매니저 할일 바로 처리 — 매니저 탭 케밥·할일 상세 하단 바의 완료·삭제·우선순위

- 매니저를 깨우지 않음 → DB 만 바꾸는 매니저 CLI 명령만 호출
- 완료: 확인 대기 = task confirm, 열린 할일 = task done --by-user (task-ui --done 은 살아 있는 원 세션이면 매니저 inbox 신호 → 매니저 턴 소모)
- 삭제: task invalid (무효로 닫음, 행은 남음)
- 우선순위: task update --priority
- 피드백은 여기 없음 → 원 세션 전달 필요, task_report·decision_answer 경로
- 글은 리스트 인자 한 덩어리 → 셸·argparse 해석 차단
"""
import subprocess
import sys

from app.errors import Validation
from app.services import decision_answer, manager_panel

OPEN_STATUS = "open"
CONFIRM_STATUS = "confirm"
ACTIVE = (OPEN_STATUS, CONFIRM_STATUS)
DONE_TEXT = "작업 대시보드에서 완료 처리를 눌렀다"
REMOVE_TEXT = "작업 대시보드에서 삭제를 눌렀다"
PRIORITY_MIN = 1
PRIORITY_MAX = 9


def done(task_id, note=None, home=None, con=None, run=subprocess.run):
    """사용자 완료 + 처리 뒤 매니저 탭 줄 모양"""
    home = home or decision_answer.manager_home()
    close_done(task_id, note, home, run)
    return _item(task_id, home, con)


def close_done(task_id, note=None, home=None, run=subprocess.run):
    """사용자 완료 — 확인 대기는 확인, 열린 할일은 사용자 말 근거 완료. 할일 상세 완료·선행 완료 처리도 사용"""
    home = home or decision_answer.manager_home()
    row = _active(task_id, home)
    text = " ".join((note or "").split()) or DONE_TEXT
    if row["status"] == CONFIRM_STATUS:
        # 근거가 위치 인자 → '-' 시작 글이 옵션으로 읽히지 않게 접두어
        _run(["task", "confirm", str(task_id), f"사용자: {text}"], home, run)
    else:
        _run(["task", "done", str(task_id), f"--by-user={text}"], home, run)


def remove(task_id, home=None, con=None, run=subprocess.run):
    """할일 제거 — 무효로 닫음"""
    home = home or decision_answer.manager_home()
    _active(task_id, home)
    _run(["task", "invalid", str(task_id), REMOVE_TEXT], home, run)
    return _item(task_id, home, con)


def set_priority(task_id, priority, home=None, con=None, run=subprocess.run):
    """우선순위 지정, 클수록 먼저"""
    try:
        value = int(priority)
    except (TypeError, ValueError):
        raise Validation("우선순위는 숫자여야 합니다")
    if not PRIORITY_MIN <= value <= PRIORITY_MAX:
        raise Validation(f"우선순위는 {PRIORITY_MIN}~{PRIORITY_MAX} 사이여야 합니다")
    home = home or decision_answer.manager_home()
    _active(task_id, home)
    _run(["task", "update", str(task_id), "--priority", str(value)], home, run)
    return _item(task_id, home, con)


def apply(task_id, action, body=None, con=None):
    """POST manager-task-action 진입점 — action: done·remove·priority"""
    body = body or {}
    if action == "done":
        return done(task_id, body.get("note"), con=con)
    if action == "remove":
        return remove(task_id, con=con)
    if action == "priority":
        return set_priority(task_id, body.get("priority"), con=con)
    raise Validation("action 은 done·remove·priority 중 하나여야 합니다")


def _active(task_id, home):
    row = decision_answer._task(task_id, home)
    if row.get("status") not in ACTIVE:
        raise Validation(f"이미 닫힌 할일입니다: #{task_id}")
    return row


def _run(args, home, run):
    result = run(
        [sys.executable, decision_answer._script(home), *args],
        cwd=home, capture_output=True, text=True, timeout=decision_answer.MANAGER_TASK_TIMEOUT_SEC,
    )
    if result.returncode != 0:
        tail = (result.stderr or result.stdout).strip().splitlines()[-decision_answer.STDERR_TAIL_LINES:]
        raise RuntimeError(" ".join(tail) or f"manager.py {' '.join(args[:2])} exit {result.returncode}")


def _item(task_id, home, con):
    """처리 뒤 매니저 탭 줄 모양, 닫힌 할일 포함"""
    return {"task": manager_panel.task_item(task_id, manager_home=home, con=con)}

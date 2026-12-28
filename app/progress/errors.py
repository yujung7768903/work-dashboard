"""진행 지도 예외"""
from app.errors import Conflict, Validation


class PlanError(Validation, ValueError):
    """계획 규칙 위반 — 순환·없는 항목·잘못된 상태 값"""


class NoChoices(PlanError):
    """결정 질문에 고를 선택지가 없음"""


class StaleError(Conflict, RuntimeError):
    """다른 쓰기가 먼저 반영돼 기대한 상태가 아님"""

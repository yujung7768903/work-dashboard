"""할일 칸 입력 검사 — 마감·우선순위·선택지·산출물 위치"""
import os
import re
from datetime import date

from app.errors import Validation

KINDS = ("decision", "action")  # decision 결정 질문, action 사용자 조치 질문 또는 할일
OFFICIAL = ("official", "personal", "unknown")
BLOCKED_PERMISSION = "permission"
BLOCKED_EXTERNAL = "external"
BLOCKED_CHOICES = (BLOCKED_PERMISSION, "none")
PRIORITY_MIN, PRIORITY_MAX = 1, 4
PRIORITY_CLEAR = "-"
DUE = re.compile(r"\d{4}-\d{2}-\d{2}")
URL = re.compile(r"https?://\S+$", re.I)
FLAG_ON, FLAG_OFF = "1", "0"


def priority(value):
    """1~4 정수. '-' 는 우선순위 없앰(저장소가 해석)"""
    text = str(value).strip()
    if text == PRIORITY_CLEAR:
        return text
    if not text.isdigit() or not PRIORITY_MIN <= int(text) <= PRIORITY_MAX:
        raise Validation(f"우선순위는 {PRIORITY_MIN}~{PRIORITY_MAX} 정수로 입력해 주세요 (클수록 먼저)")
    return int(text)


def due(value):
    if not DUE.fullmatch(value or ""):
        raise Validation("마감은 YYYY-MM-DD")
    try:
        date.fromisoformat(value)
    except ValueError:
        raise Validation(f"없는 날짜: {value}")
    return value


def target(value):
    """산출물·자료 위치 → URL 그대로, 파일은 절대 경로. 여는 쪽 cwd 가 달라 상대 경로로 남기지 않음"""
    value = (value or "").strip()
    if URL.match(value):
        return value
    if not value or "://" in value or value.lower().startswith(("file:", "mailto:", "javascript:")):
        raise Validation(f"http(s) URL 이나 파일 경로만 됨: {value}")
    path = os.path.abspath(os.path.expanduser(value))
    if not os.path.exists(path):
        raise Validation(f"없는 경로: {path}")
    return path


def option(text):
    """'A|한 줄 라벨|설명' → {key, label, desc}. 설명은 생략 가능, 설명 안의 '|' 는 그대로"""
    parts = [part.strip() for part in (text or "").split("|", 2)]
    if len(parts) < 2 or not parts[0] or not parts[1]:
        raise Validation(f"선택지는 '키|한 줄 라벨|설명' (설명은 생략 가능): {text}")
    return {"key": parts[0], "label": parts[1], "desc": (parts[2] if len(parts) > 2 else "") or None}


def check_choices(options, recommend, kind):
    """선택지·추천 검사 → 선택지 표기에 맞춘 추천 키"""
    keys = [str(item.get("key") or "").strip() for item in options or []]
    if options:
        if kind != "decision":
            raise Validation("선택지(--option)는 결정(--kind decision)에만 붙임")
        if len({key.casefold() for key in keys}) != len(keys):
            raise Validation(f"선택지 키가 겹침: {', '.join(keys)}")
    if not recommend:
        return None
    if not options:
        raise Validation("추천(--recommend)은 선택지(--option)가 있을 때만")
    want = recommend.strip().casefold()
    found = next((key for key in keys if key.casefold() == want), None)
    if found is None:
        raise Validation(f"추천 키 {recommend} 가 선택지에 없음")
    return found

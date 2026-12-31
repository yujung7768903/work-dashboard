"""상위 할일에 붙여 띄운 조회 보조(spawn --lookup --task) — 매니저 DB helper_sessions 를 읽기만 함

- 그 보조의 단계는 상위 할일의 진행이 아님 → 계획 등록 거절, 끝남 근거에서 제외
- 상위 없이 띄운 조회 보조는 제 할일을 새로 받음 → 해당 없음
"""
import os

from app.constants import MANAGER_HOME_DEFAULT, MANAGER_HOME_ENV
from app.db import read_only


def task_lookup_sessions():
    """조회 보조의 claude_session_id 집합. 매니저가 없거나 기록 칸이 없으면 빈 집합, 읽기 실패는 sqlite3.Error"""
    path = os.path.join(os.environ.get(MANAGER_HOME_ENV) or MANAGER_HOME_DEFAULT, "state", "manager.db")
    if not os.path.isfile(path):
        return frozenset()
    con = read_only(path)
    try:
        columns = {row["name"] for row in con.execute("PRAGMA table_info(helper_sessions)")}
        if not {"lookup", "task_id"} <= columns:
            return frozenset()
        return frozenset(row["session_id"] for row in con.execute(
            "SELECT session_id FROM helper_sessions WHERE lookup=1 AND task_id IS NOT NULL"))
    finally:
        con.close()

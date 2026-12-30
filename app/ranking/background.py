"""우선순위 판정(dash.py rank)을 뒤에서 띄움. 실패한 할일은 rank --stale 이 다시 잡음"""
import os
import subprocess
import sys

from app.constants import DASH_CLI
from app.db import DB_PATH_ENV

SWITCH_ENV = "WORK_DASHBOARD_RANK"  # off → 띄우지 않음


def start(con, todo_id, popen=subprocess.Popen):
    """→ 띄웠으면 True. 결과는 기다리지 않음"""
    if os.environ.get(SWITCH_ENV) == "off":
        return False
    path = next(row[2] for row in con.execute("PRAGMA database_list") if row[1] == "main")
    try:
        popen([sys.executable, DASH_CLI, "rank", str(todo_id)], env={**os.environ, DB_PATH_ENV: path},
              stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    except OSError as error:
        print(f"할일 {todo_id} 우선순위 판정 띄우기 실패: {error}", file=sys.stderr)
        return False
    return True

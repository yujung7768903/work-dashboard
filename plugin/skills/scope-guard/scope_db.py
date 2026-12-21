#!/usr/bin/env python3
"""scope-guard: 이 세션이 잡은 작업 대시보드 할일을 작업 범위로 읽어 온다.

범위의 정본은 대시보드 할일이다 — 제목·note(컨텍스트)·착수 조건. 이 스크립트는
그것을 세션에 주입할 블록으로 렌더하는 일만 한다. 등록·수정은 dash.py 가 한다
(add-todo / edit-todo / set-status). 여기에 쓰기 명령을 다시 만들지 않는다.

세션 판별은 훅이 주는 session_id 로 한다. 브랜치에 Jira 가 없는 작업(work-dashboard,
스킬 작업 등)도 할일은 잡으므로 브랜치명으로는 못 찾는다.
"""
import argparse
import json
import os
import sys

# plugin/skills/scope-guard/ 의 네 단계 위 = 대시보드 저장소. 링크로 불려도 실제 경로 기준
DASHBOARD = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.realpath(__file__)))))
sys.path.insert(0, DASHBOARD)

from app.constants import SESSION_ID_ENV, STATUS_DONE  # noqa: E402
from app.db import connect  # noqa: E402
from app.repositories import sessions as session_repo  # noqa: E402
from app.repositories import todos as todo_repo  # noqa: E402
from app.repositories import workspaces as workspace_repo  # noqa: E402

# note 전문을 늘 넣으면 세션이 오염된다. 잘리면 show-note 로 넘긴다
NOTE_MAX_CHARS = 1500
GUIDE = (
    "지침: 이 세션의 작업 범위는 위 할일이다. 새 요청이 이 범위를 벗어나면 "
    "착수 전에 \"이건 할일 N 범위 밖입니다 — 새 할일로 만들어 진행할까요?\" 를 "
    "먼저 묻고 답을 받은 뒤 실행한다. 사용자가 직접 요청했다는 사실은 확인을 "
    "건너뛸 이유가 아니다 — 사용자도 매 순간 할일 경계를 의식하고 있지는 않다. "
    "범위 밖인 채로 진행하기로 했으면 완료 보고에 '이 할일과는 무관하지만 요청대로 "
    "작업했다' 를 적어 나중에 분류를 되돌릴 일을 만들지 않는다."
)
MIXED_WARNING = (
    "주의: 이 세션에 할일이 {count} 건 연결돼 있다. 서로 다른 작업이 한 세션에 "
    "섞였는지 확인하고, 섞였으면 사용자에게 알린다 — 병합은 연결된 할일을 전부 "
    "done 으로 닫는다."
)


def render(con, session_id):
    """할일을 잡은 세션이면 <scope-guard> 블록, 아니면 빈 문자열(훅 침묵)"""
    if not session_id or not session_repo.find(con, session_id):
        return ""
    todos = [
        todo_repo.get(con, todo_id)
        for todo_id in session_repo.linked_todo_ids(con, session_id)
    ]
    open_todos = [todo for todo in todos if todo["status"] != STATUS_DONE]
    if not open_todos:
        return ""  # 미연결이거나 다 끝난 세션 — 대시보드 훅이 이미 안내한다
    ids = ",".join(str(todo["id"]) for todo in open_todos)
    lines = [f'<scope-guard todos="{ids}">']
    for todo in open_todos:
        lines.extend(_todo_lines(con, todo))
    if len(open_todos) > 1:
        lines.append(MIXED_WARNING.format(count=len(open_todos)))
    lines.append(GUIDE)
    lines.append("</scope-guard>")
    return "\n".join(lines)


def _todo_lines(con, todo):
    where = ""
    if todo["workspace_id"]:
        workspace = workspace_repo.get(con, todo["workspace_id"])
        where = f" · 워크스페이스: {workspace['name']}"
    lines = [f"할일 {todo['id']}. {todo['title']} [{todo['status']}]{where}"]
    if todo["precondition"]:
        lines.append(f"착수 조건: {todo['precondition'].strip()}")
    lines.append(f"범위(note): {_clipped(todo['note'], todo['id'])}")
    return lines


def _clipped(note, todo_id):
    note = (note or "").strip()
    if not note:
        return "(없음 — 범위가 안 적혀 있다. 애매하면 사용자에게 묻는다)"
    if len(note) <= NOTE_MAX_CHARS:
        return note
    return f"{note[:NOTE_MAX_CHARS]}\n...(잘림. 전문은 dash.py show-note {todo_id})"


def cmd_hook(args):
    """SessionStart 훅. 훅 규약대로 stdin JSON 의 session_id 를 쓴다"""
    payload = json.loads(sys.stdin.read() or "{}")
    print(render(connect(), (payload.get("session_id") or "").strip()), end="")


def cmd_get(args):
    session_id = args.session or os.environ.get(SESSION_ID_ENV, "")
    text = render(connect(), session_id)
    print(text or f"이 세션({session_id or '미지정'})이 잡은 할일이 없다")


def selftest():
    """임시 DB 로 렌더를 확인. 실제 dash.db 는 안 건드림"""
    import tempfile

    from app.constants import DB_PATH_ENV

    os.environ[DB_PATH_ENV] = os.path.join(tempfile.mkdtemp(), "dash.db")
    from app.repositories import categories as category_repo

    con = connect()
    session = "test-session-1"
    session_repo.register(con, session, cwd="/tmp", git_branch="master")
    assert render(con, session) == "", "할일 미연결 세션은 침묵해야 한다"
    assert render(con, "없는세션") == ""

    category = category_repo.get_by_name(con, "개발")
    workspace = workspace_repo.create(con, category["id"], "테스트 워크스페이스")
    todo = todo_repo.create(
        con, "게이트 제약 확정", workspace_id=workspace["id"], note="외부 전송 불가"
    )
    session_repo.link_todo(con, session, todo["id"])

    block = render(con, session)
    assert f"할일 {todo['id']}. 게이트 제약 확정" in block, block
    assert "외부 전송 불가" in block, block
    assert "범위 밖" in block, block
    assert "테스트 워크스페이스" in block, block

    other = todo_repo.create(con, "딴 일", workspace_id=workspace["id"])
    session_repo.link_todo(con, session, other["id"])
    assert "2 건 연결" in render(con, session), render(con, session)

    todo_repo.update(con, todo["id"], status=STATUS_DONE)
    todo_repo.update(con, other["id"], status=STATUS_DONE)
    assert render(con, session) == "", "다 끝난 세션은 침묵해야 한다"

    long_note = "가" * (NOTE_MAX_CHARS + 10)
    third = todo_repo.create(
        con, "긴 노트", workspace_id=workspace["id"], note=long_note
    )
    session_repo.link_todo(con, session, third["id"])
    assert f"show-note {third['id']}" in render(con, session)
    print("selftest OK")


def main():
    parser = argparse.ArgumentParser(description="scope-guard (작업 대시보드 할일 범위)")
    parser.add_argument("--selftest", action="store_true", help="자가검사(임시 DB)")
    sub = parser.add_subparsers(dest="cmd")

    hook = sub.add_parser("hook", help="SessionStart 훅용. stdin JSON 에서 session_id")
    hook.set_defaults(func=cmd_hook)

    get = sub.add_parser("get", help="지금 세션의 범위 블록 출력")
    get.add_argument("session", nargs="?", default=None)
    get.set_defaults(func=cmd_get)

    args = parser.parse_args()
    if args.selftest:
        selftest()
        return
    if not getattr(args, "func", None):
        parser.print_help()
        sys.exit(1)
    args.func(args)


if __name__ == "__main__":
    main()

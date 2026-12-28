"""dash.py task 하위 명령 — 할일 등록·조회·수정·연결. 파싱·위임·출력만"""
import json
import os

from app import planner
from app.ranking import background
from app.constants import DASH_CLI, PRECONDITION_HINT, SESSION_ID_ENV, STATUS_DOING, STATUS_DONE
from app.errors import Validation
from app.repositories import sessions as session_repo
from app.repositories import todos as todo_repo
from app.linking import link_judge
from app.sessions import history, session_name
from app.tree import lineage
from app.tasks import intake, manage, manage_cli
from app.tasks.intake import Outcome

NONE_LITERAL = "none"
UNTITLED_TREE = "맥락"  # 맨 위가 할일이 아닌 트리(맥락 노드 아래)
TODO_FIELDS = ("note", "precondition")  # 할일 본문 칸 — 사용자에게 다시 알릴 변경이 아님
EXIT_ELSEWHERE = 5
EXIT_FORWARDED = 6
FORCE_HINT = "할일이 맞으면 같은 명령에 --todo 를 붙여 다시"


def register(sub):
    cmd = sub.add_parser("task", help="할일 — 등록·조회·수정·세션 연결")
    cmds = cmd.add_subparsers(dest="task_command", required=True)

    add = cmds.add_parser(
        "add", help="할일인지 linker 로 판정해 등록하고 이 세션에 연결",
        description=f"종료 코드 0 등록·연결 · {link_judge.CHECK_CHAT} 할일 아님 · {link_judge.CHECK_ASK} 애매(사용자 확인)"
                    f" · {EXIT_ELSEWHERE} 다른 세션이 하고 있음 · {EXIT_FORWARDED} planner 에 전달(답을 기다림)",
    )
    add.add_argument("--title", required=True)
    add.add_argument("--detail", help="사용자가 한 말 그대로. 판정 근거이자 할일 note")
    add.add_argument("--parent", type=int, help="상위 할일 id. 없으면 linker 가 정함")
    add.add_argument("--todo", action="store_true", help="판정 없이 등록 — 사용자가 할일이라고 확인했을 때")
    add.add_argument("--no-link", action="store_true", dest="no_link", help="등록만 하고 세션에 연결하지 않음(나중에 할 일)")
    add.add_argument("--ask", choices=manage_cli.ASK_KINDS,
                     help="사용자에게 물을 것 — decision 결정, action 직접 할 일. 판정 없이 세션이 맡은 할일에 질문으로 남긴다")
    add.add_argument("--unattended", action="store_true",
                     help="되물을 사용자가 없는 등록 — 확신 높은 같은 일은 기존 할일에 덧붙이고 그 밖은 등록")
    manage_cli.value_flags(add)
    _session_flag(add)
    _json_flag(add)
    add.set_defaults(handler=_add)

    listing = cmds.add_parser("list", help="전체 트리 (맨 위 할일별)")
    listing.add_argument("--active", action="store_true", help="끝나지 않은 할일만, 우선순위 높은 순")
    _json_flag(listing)
    listing.set_defaults(handler=_list)

    show = cmds.add_parser("show", help="할일 전문. id 를 생략하면 이 세션이 잡은 할일 목록")
    show.add_argument("todo_id", type=int, nargs="?")
    _session_flag(show)
    _json_flag(show)
    show.set_defaults(handler=_show)

    update = cmds.add_parser("update", help="제목·note·착수조건·우선순위·상위·상세·마감 등 수정")
    update.add_argument("todo_id", type=int)
    update.add_argument("--title")
    update.add_argument("--note", help="이 할일에만 필요한 컨텍스트")
    update.add_argument("--precondition", help=f"착수 가능 조건. {PRECONDITION_HINT}")
    update.add_argument("--detail", help="열린 질문이 있으면 그 본문을 고침, 없으면 맥락 한 줄")
    update.add_argument("--quiet", action="store_true", help="바뀐 할일로 다시 알리지 않음")
    manage_cli.value_flags(update)
    update.add_argument("--session", dest="session_id", help="맡은 세션 칸")
    update.add_argument("--parent", help=f"상위 할일 id. {NONE_LITERAL} 이면 트리 맨 위로")
    update.set_defaults(handler=_update)

    link = cmds.add_parser("link", help="있는 할일을 이 세션에 연결")
    link.add_argument("todo_id", type=int)
    _session_flag(link)
    link.add_argument("--status", choices=(STATUS_DOING, STATUS_DONE),
                      help="연결하며 넣을 상태. 기본은 doing. 이미 master 에 병합된 작업이면 done")
    link.add_argument("--past", action="store_true",
                      help="끝난 히스토리 세션. scan-history 가 찍은 앞머리로 지정할 수 있고, 없으면 ended 로 등록한다."
                           " 할일 상태는 바꾸지 않는다")
    link.add_argument("--takeover", action="store_true", help="다른 세션이 총괄 중이어도 이 세션으로 바꿈. 사용자가 그러라고 할 때만")
    link.set_defaults(handler=_link)
    manage_cli.register(cmds)


def _session_flag(parser):
    parser.add_argument("--session", dest="task_session", help=f"세션 id. 생략하면 {SESSION_ID_ENV} 가 가리키는 이 세션")


def _json_flag(parser):
    parser.add_argument("--json", action="store_true", dest="as_json", help="Claude 파싱용 JSON 출력")


def _session(args):
    session = args.task_session or os.environ.get(SESSION_ID_ENV)
    if not session:
        raise Validation(f"세션을 알 수 없음 ({SESSION_ID_ENV} 없음). --session 에 값을 적을 것")
    return session


def _add(con, args):
    # 무인 등록은 판정만 하고 세션에 연결하지 않음
    session = None if args.no_link or args.unattended else _session(args)
    # 판정·저장 전에 검사 → 잘못된 값이면 아무것도 남지 않게
    values = manage.checked({**manage_cli.values_of(args), "kind": args.ask})
    refs = manage.input_refs(args.inputs)
    conditions = [manage.condition_text(text) for text in args.prereqs or ()]
    if session and not args.ask:
        session_repo.get(con, session)
    if args.ask:
        todo_id = manage.ask(con, args.title, args.ask, {**values, "detail": args.detail, "session_id": session})
        result = intake.Intake(Outcome.ASKED, todo=todo_repo.get(con, todo_id))
    else:
        result = intake.add(con, args.title, args.detail, session=session, parent_id=args.parent, force=args.todo,
                            values=values, unattended=args.unattended)
    if result.outcome in REGISTERED:
        manage.add_inputs(con, result.todo["id"], refs)
    # 덧붙인 재요청의 조건으로 하던 일의 알림까지 멈추지 않게 MERGED 는 뺌
    if result.outcome in REGISTERED and result.outcome is not Outcome.MERGED:
        for condition in conditions:
            manage.block_external(con, result.todo["id"], condition)
    if result.outcome is Outcome.CREATED and "priority" not in values:
        background.start(con, result.todo["id"])
    show, code = REPORTS[result.outcome]
    if args.as_json:
        _emit({"outcome": result.outcome.name.lower(), "todo_id": (result.todo or {}).get("id"),
               "reason": result.reason, "applied": result.applied})
    else:
        print(show(result))
    if session and result.outcome in (Outcome.CREATED, Outcome.JOINED) and not args.as_json:
        _after_link(con, session, result.todo)
    return code


def _because(result):
    return f" — {result.reason}" if result.reason else ""


def _name(todo):
    return f"#{todo['id']} {todo['title']}"


def _show_chat(result):
    return f"할일 아님{_because(result)}. 답으로 끝낸다. {FORCE_HINT}"


def _show_ask(result):
    if result.todo:
        return (f"{_name(result.todo)} 의 일인지 애매{_because(result)}. 사용자에게 묻고, 맞으면 task link {result.todo['id']},"
                " 새 할일이면 --todo 를 붙여 다시")
    return f"할일인지 애매{_because(result)}. 사용자에게 묻고, {FORCE_HINT}"


def _show_created(result):
    return "\n".join([f"등록 {_name(result.todo)}{_because(result)}", *(f"  {line}" for line in result.applied)])


def _show_joined(result):
    text = f"이어받음 {_name(result.todo)}{_because(result)}"
    if result.planner:
        text += f"\n  앞 세션은 꺼져 있음. 그 대화가 필요하면 사용자가 claude --resume {result.planner['claude_session_id']}"
    return text


def _show_merged(result):
    return f"같은 일이라 {_name(result.todo)} 에 덧붙임{_because(result)}"


def _show_asked(result):
    return f"질문을 남김 — {_name(result.todo)}"


def _show_own(result):
    return (f"이 세션이 총괄하는 {_name(result.todo)} 의 일{_because(result)}. 완료 조건 안이면 plan add 로 계획에 넣고,"
            f" 완료 조건이 따로 있으면 task add --todo --parent {result.todo['id']}")


def _show_elsewhere(result):
    return (f"{_name(result.todo)} 은 다른 세션이 하고 있음{_because(result)}. 작업하지 않고 사용자에게 안내한다: "
            f"{_way_to(result.planner)}. 여기서 하겠다고 하면 task link {result.todo['id']} --takeover")


def _show_forwarded(result):
    request = result.request
    how = "바로 전달함" if request["delivered"] else "planner 의 다음 입력 때 전달됨"
    return (f"{_name(result.todo)} 의 planner 에 요청 {request['id']} 을 {how}{_because(result)}. 사용자에게 그렇게 알리고 "
            f"`python3 {DASH_CLI} planner wait {request['id']}` 를 백그라운드로 돌려 답을 받는다. "
            "답이 오기 전에는 파일을 고치지 않는다")


def _way_to(live):
    agent = live["agent"] or {}
    if agent.get("kind") == "background" and agent.get("id"):
        return f"claude attach {agent['id']}"
    return f"열려 있는 터미널의 '{agent.get('name') or live['claude_session_id'][:8]}' 세션"


# 접수 결과 → (안내 문구, 종료 코드)
REPORTS = {
    Outcome.CHAT: (_show_chat, link_judge.CHECK_CHAT),
    Outcome.ASK: (_show_ask, link_judge.CHECK_ASK),
    Outcome.CREATED: (_show_created, None),
    Outcome.JOINED: (_show_joined, None),
    Outcome.OWN: (_show_own, None),
    Outcome.ELSEWHERE: (_show_elsewhere, EXIT_ELSEWHERE),
    Outcome.FORWARDED: (_show_forwarded, EXIT_FORWARDED),
    Outcome.MERGED: (_show_merged, None),
    Outcome.ASKED: (_show_asked, None),
}
REGISTERED = (Outcome.CREATED, Outcome.JOINED, Outcome.MERGED, Outcome.ASKED)


def _list(con, args):
    """트리(맨 위 할일)별로 할일을 묶어 보인다 — 순서는 트리 화면과 같다(lineage.grouped_todos)"""
    if args.active:
        return manage_cli.show_active(con, args.as_json)
    todos = [dict(row) for row in con.execute("SELECT * FROM todos ORDER BY sort_order, id")]
    groups = [
        {
            "root_id": head["id"] if head else None,
            "name": head["title"] if head else UNTITLED_TREE,
            "done_count": sum(todo["status"] == STATUS_DONE for todo in members),
            "total_count": len(members),
            "todos": [{key: todo[key] for key in ("id", "title", "status", "priority")} for todo in members],
        }
        for _, head, members in lineage.grouped_todos(con, todos)
    ]
    if args.as_json:
        return _emit({"groups": groups})
    if not groups:
        print("할일이 없음")
    for group in groups:
        print(f"{group['name']}  {group['done_count']}/{group['total_count']}")
        for todo in group["todos"]:
            print(f"  [{todo['status']}] {todo['id']}. {todo['title']}")


def _show(con, args):
    if args.todo_id is None:
        return _show_held(con, args)
    todo = todo_repo.get(con, args.todo_id)
    if args.as_json:
        return _emit({"todo": todo, "task": manage.get(con, args.todo_id)})
    print(f"[{todo['status']}] {todo['id']}. {todo['title']}")
    if todo["precondition"]:
        print(_indented("착수 조건: ", todo["precondition"]))
    print(f"컨텍스트: {todo['note'] or '(없음)'}")
    manage_cli.show_task(manage.get(con, args.todo_id))


def _show_held(con, args):
    """그 세션이 잡은 할일. 매니저 컴팩션 인수인계·spawn 지시가 할일 id 를 찾을 때 쓴다"""
    todos = held_todos(con, _session(args))
    if args.as_json:
        return _emit(todos)
    if not todos:
        print("할일이 없음")
    for todo in todos:
        marker = " (컨텍스트)" if todo["note"] else ""
        rank = f" (우선순위 {todo['priority']})" if todo.get("priority") else ""
        print(f"{todo['id']}. [{todo['status']}] {todo['title']}{rank}{marker}")
        if todo["precondition"]:
            print(f"    조건: {_one_line(todo['precondition'])}")


def held_todos(con, claude_session_id):
    """연결된 할일. 안 끝난 것이 맨 앞 — 끝난 것을 앞세우면 지금 뭘 하는지가 가려진다"""
    todos = [todo_repo.get(con, todo_id) for todo_id in session_repo.linked_todo_ids(con, claude_session_id)]
    return sorted(todos, key=lambda todo: todo["status"] == STATUS_DONE)


def _update(con, args):
    plain = {key: getattr(args, key) for key in TODO_FIELDS if getattr(args, key) is not None}
    values = {**manage_cli.values_of(args), **{key: getattr(args, key) for key in ("title", "detail", "session_id")
                                              if getattr(args, key) is not None}}
    if args.parent is not None:
        values["parent_id"] = args.parent
    refs = manage.input_refs(args.inputs)
    if not (plain or values or refs or args.prereqs):
        raise Validation("--title·--note·--detail·--due 등 고칠 칸이 하나는 있어야 함")
    manage.checked_edit(con, args.todo_id, values)
    conditions = [manage.condition_text(text) for text in args.prereqs or ()]
    if plain:
        todo_repo.update(con, args.todo_id, **plain)
    if values and manage.update(con, args.todo_id, values, touch=not args.quiet) and "priority" not in values:
        background.start(con, args.todo_id)
    manage.add_inputs(con, args.todo_id, refs)
    for condition in conditions:
        manage.block_external(con, args.todo_id, condition)
    updated = todo_repo.get(con, args.todo_id)
    if "title" in values:
        session_name.sync_todo(con, updated)
    scope = ""
    if "parent_id" in values:
        scope = " → " + (f"#{updated['parent_id']}" if updated["parent_id"] else "트리 맨 위")
    print(f"{updated['id']}. {updated['title']}{scope}")


def _link(con, args):
    session = _session(args)
    if args.past:
        session_repo.link_todo(con, history.ensure_past_session(con, session), args.todo_id, claim=False, status=args.status)
        print(f"할일 {args.todo_id} 연결됨")
        return
    if args.takeover:
        previous, told = intake.take_over(con, session, args.todo_id)
        if previous and not told:
            print(f"앞 planner 세션 {previous['claude_session_id'][:8]} 에 알리지 못함 — 그 창에서 멈추라고 사용자에게 안내한다")
    else:
        live = planner.live_planner(con, args.todo_id)
        if live and live["claude_session_id"] != session and args.status != STATUS_DONE:
            raise Validation(f"할일 {args.todo_id} 은 다른 세션이 총괄 중 — {_way_to(live)}. 요청은 task add 로 넘기고,"
                             " 사용자가 여기서 하겠다고 하면 --takeover")
        session_repo.link_todo(con, session, args.todo_id, status=args.status)
    print(f"할일 {args.todo_id} 연결됨" + (f" ({args.status})" if args.status else ""))
    _after_link(con, session, todo_repo.get(con, args.todo_id))


def _after_link(con, session, todo):
    """세션 이름을 할일에 맞추고, 자기 세션을 연결한 것이면 planner 안내를 바로 보인다.
    남의 세션이면 안내를 쓰지 않고 둔다 — 그 세션의 다음 입력 훅이 넣는다"""
    session_name.sync_todo(con, todo)
    if session == os.environ.get(SESSION_ID_ENV):
        guide = planner.pending_guide(con, session)
        if guide:
            print(guide)


def _emit(payload):
    print(json.dumps(payload, ensure_ascii=False, indent=2))


def _indented(label, text):
    """여러 줄 조건의 둘째 줄부터도 라벨 폭만큼 들여씀. 안 그러면 계층이 깨져 보인다"""
    lines = (text or "").strip().splitlines()
    pad = " " * len(label)
    return "\n".join(f"{label if index == 0 else pad}{line}" for index, line in enumerate(lines))


def _one_line(text):
    """목록에서는 조건 첫 줄만. '확인:' 명령줄까지 늘어놓으면 목록이 안 읽힌다"""
    first = (text or "").strip().splitlines()
    return first[0] if first else ""

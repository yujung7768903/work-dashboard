"""dash.py task 관리 명령 — 완료·확인·답·선행 조건·수행 방식·상위 올리기. 파싱·위임·출력만"""
import json

from app.errors import Validation
from app.tasks import fields as rules
from app.tasks import manage

ASK_KINDS = rules.KINDS
UNDECIDED = "미정"


def value_flags(parser):
    """task add·update 가 같이 쓰는 할일 칸"""
    parser.add_argument("--source", help="출처(teams·mail·jira·manager 등)")
    parser.add_argument("--ref", dest="source_ref", help="출처 위치 — 메시지·이슈 주소나 키")
    parser.add_argument("--official", choices=rules.OFFICIAL, help="회사 일·개인 일")
    parser.add_argument("--priority", help=f"{rules.PRIORITY_MIN}~{rules.PRIORITY_MAX} 정수, 클수록 먼저. 사용자가 정했을 때만,"
                                           f" 안 주면 판정한다. '{rules.PRIORITY_CLEAR}' 는 없앰")
    parser.add_argument("--reason", help="완료·막힘 등 지금 상태의 근거")
    parser.add_argument("--open", dest="open_target", help="실제 산출물(PR·Confluence·작업 파일) 위치")
    parser.add_argument("--input", dest="inputs", action="append", metavar="URL|경로", help="읽고 참고할 자료 (여러 번)")
    parser.add_argument("--due", dest="due_at", help="마감 YYYY-MM-DD")
    unsure = parser.add_mutually_exclusive_group()
    unsure.add_argument("--due-unsure", dest="due_unsure", action="store_const", const=rules.FLAG_ON, help="마감을 확인해야 함")
    unsure.add_argument("--due-ok", dest="due_unsure", action="store_const", const=rules.FLAG_OFF, help="마감 확인됨")
    parser.add_argument("--blocked", choices=rules.BLOCKED_CHOICES, help="permission: 권한·인증 문제로 사용자 조치를 기다림")
    parser.add_argument("--prereq", dest="prereqs", action="append", metavar="'<외부 조건>'",
                        help="외부 조건 대기로 걸고 조건을 맥락에 남김 — 풀릴 때까지 알리지 않음 (여러 번)")
    parser.add_argument("--option", dest="options", action="append", metavar="'키|라벨|설명'", help="결정 선택지. 결정에는 2개 이상 (여러 번)")
    parser.add_argument("--recommend", metavar="키", help="추천 선택지 키")
    parser.add_argument("--handoff", action="store_const", const=rules.FLAG_ON, help="남긴 세션이 답을 따를 필요 없는 결정")
    parser.add_argument("--await-screen", metavar="확인 방법", help="사용자 화면 조치를 세션이 스스로 확인하며 기다림")
    parser.add_argument("--await-until", metavar="시각", help="화면 조치 기한 YYYY-MM-DDTHH:MM:SS")


def values_of(args):
    names = ("source", "source_ref", "official", "priority", "reason", "open_target", "due_at", "due_unsure", "blocked",
             "recommend", "handoff", "await_screen", "await_until")
    values = {name: getattr(args, name) for name in names if getattr(args, name) is not None}
    if "open_target" in values:
        values["open_target"] = rules.target(values["open_target"])
    if args.options:
        values["options"] = [rules.option(text) for text in args.options]
    args.inputs = [rules.target(text) for text in args.inputs or ()]
    return values


def register(cmds):
    done = _command(cmds, "done", _done, "끝냄 → 사용자 확인 대기. 최종 완료는 confirm 이나 --by-user", text="근거")
    done.add_argument("--open", dest="open_target", help="실제 산출물 위치 — 확인 받을 때 띄운다")
    done.add_argument("--by-user", metavar="사용자 말", help="사용자가 끝났다고 말함 — 그 말이 확인이라 바로 완료")
    done.add_argument("--verified", action="store_true", help="끝난 것을 코드가 직접 확인함 — 사용자 확인 없이 완료")
    _command(cmds, "confirm", _confirm, "사용자가 확인함 → 최종 완료", text="사용자 답")
    _command(cmds, "reopen", _reopen, "사용자가 고칠 것을 말함 → 진행 중", text="고칠 것")
    _command(cmds, "invalid", _invalid, "할 필요가 없어짐 → 무효로 닫음", text="이유")
    answer = _command(cmds, "answer", _answer, "질문에 대한 사용자 답 저장. 세션에 넘기는 것은 매니저 answer-send", text="답")
    answer.add_argument("--choice", metavar="키", help="고른 선택지")
    answer.add_argument("--via", default=manage.VIA_MANAGER, help="답을 받은 곳")
    report = _command(cmds, "report", _report, "화면에서 받은 완료·확인·고칠 것·진행 상황", text="글")
    report.add_argument("--via", required=True, choices=manage.REPORT_VIAS)
    _command(cmds, "screen-ok", _screen_ok, "세션이 사용자 화면 조치가 된 것을 직접 확인 → 닫음", text="무엇으로 확인했는지")
    _command(cmds, "unblock", _unblock, "외부 조건 대기를 풂 — 처음 알리는 건처럼 다시 나옴", text="풀린 근거")
    _command(cmds, "propose", _propose, "착수 전 수행 방식(안) — 승인 전에는 착수하지 않음", text="수행 방식")
    _command(cmds, "approve", _approve, "사용자가 수행 방식을 승인")
    _command(cmds, "reject", _reject, "사용자가 수행 방식을 반려", text="이유")
    rollup = cmds.add_parser("rollup", help="하위가 모두 끝난 상위 할일. --apply 면 사용자 확인 대기로 올림")
    rollup.add_argument("--apply", action="store_true")
    rollup.add_argument("--json", action="store_true", dest="as_json")
    rollup.set_defaults(handler=_rollup)
    runs = cmds.add_parser("finish-runs", help="세션의 도는 수행을 완료로. 할일은 닫지 않음")
    runs.add_argument("claude_session_id")
    runs.set_defaults(handler=_finish_runs)


def _command(cmds, name, handler, help_text, text=None):
    parser = cmds.add_parser(name, help=help_text)
    parser.add_argument("todo_id", type=int)
    if text:
        parser.add_argument("text", nargs="*", metavar=text)
    parser.set_defaults(handler=handler)
    return parser


def _text(args):
    return " ".join(args.text).strip()


def _done(con, args):
    if args.by_user is not None:
        manage.confirm(con, args.todo_id, args.by_user)
        print(f"할일 {args.todo_id} 완료 (사용자 말이 확인)")
        return
    if args.verified:
        if not _text(args):
            raise Validation("--verified 는 확인한 근거가 필요함")
        manage.close(con, args.todo_id, "done", _text(args))
        print(f"할일 {args.todo_id} 완료 (끝난 것을 확인함)")
        return
    manage.finish(con, args.todo_id, _text(args) or None, rules.target(args.open_target) if args.open_target else None)
    print(f"할일 {args.todo_id} 사용자 확인 대기 — 최종 완료는 task confirm")


def _confirm(con, args):
    manage.confirm(con, args.todo_id, _text(args))
    print(f"할일 {args.todo_id} 확인함")


def _reopen(con, args):
    manage.reopen(con, args.todo_id, _text(args))
    print(f"할일 {args.todo_id} 다시 진행 중")


def _invalid(con, args):
    if not _text(args):
        raise Validation("무효로 닫는 이유가 필요함")
    manage.close(con, args.todo_id, "invalid", _text(args))
    print(f"할일 {args.todo_id} 무효로 닫음")


def _answer(con, args):
    manage.answer(con, args.todo_id, _text(args), choice=args.choice, via=args.via)
    print(f"할일 {args.todo_id} 답 저장")


def _report(con, args):
    manage.report(con, args.todo_id, _text(args), args.via)
    print(f"할일 {args.todo_id} 응답 저장")


def _screen_ok(con, args):
    manage.screen_ok(con, args.todo_id, _text(args) or None)
    print(f"할일 {args.todo_id} 화면 조치 확인")


def _unblock(con, args):
    if not manage.unblock(con, args.todo_id, _text(args)):
        raise Validation(f"할일 {args.todo_id} 는 외부 조건 대기가 아님")
    print(f"할일 {args.todo_id} 외부 조건 대기 풀림")


def _propose(con, args):
    manage.propose(con, args.todo_id, _text(args))
    print(f"할일 {args.todo_id} 수행 방식 승인 대기")


def _approve(con, args):
    manage.decide_plan(con, args.todo_id, True)
    print(f"할일 {args.todo_id} 수행 방식 승인")


def _reject(con, args):
    manage.decide_plan(con, args.todo_id, False, _text(args) or None)
    print(f"할일 {args.todo_id} 수행 방식 반려")


def _rollup(con, args):
    targets = manage.roll_up_all(con) if args.apply else manage.rollup_targets(con)
    if args.as_json:
        print(json.dumps(targets))
        return
    for todo_id, count in targets:
        print(f"[{todo_id}] 하위 {count}개 모두 완료 — {manage.get(con, todo_id)['title']}")
    print(f"하위가 모두 끝난 상위 {len(targets)}건" + (" 확인 대기로 올림" if args.apply else " (올리려면 --apply)"))


def _finish_runs(con, args):
    print(json.dumps(manage.finish_runs(con, args.claude_session_id)))


def show_active(con, as_json):
    rows = manage.rows(con)
    if as_json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
        return
    for row in rows:
        marks = [f"마감 {row['due_at']}{'?' if row['due_unsure'] == rules.FLAG_ON else ''}"] if row["due_at"] else []
        if row["blocked"] == rules.BLOCKED_EXTERNAL:
            marks.append("외부 조건 대기")
        if row["blocked"] == rules.BLOCKED_PERMISSION:
            marks.append("권한 막힘")
        print(f"[{row['id']}] {row['status']:16} 우선순위 {row['priority'] or UNDECIDED} {row['title']}"
              + (f"  — {', '.join(marks)}" if marks else ""))


def show_task(row):
    """할일 전문에 덧붙이는 관리 칸 — 있는 것만"""
    lines = (
        ("질문", row["detail"] if row["ask_status"] == "open" else None),
        ("선택지", " / ".join(f"{item['key']}. {item['label']}" for item in row["options"]) or None),
        ("답", row["answer"]), ("근거", row["reason"]), ("산출물", row["open_target"]), ("마감", row["due_at"]),
        ("막힘", row["blocked"]), ("출처", " ".join(filter(None, (row["source"], row["source_ref"]))) or None),
    )
    for label, value in lines:
        if value:
            print(f"{label}: {value}")

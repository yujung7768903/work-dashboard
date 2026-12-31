"""dash.py plan 하위 명령. 파싱·위임·출력만"""
import json
import os
import sqlite3
import sys

from app import progress
from app.constants import SESSION_ID_ENV
from app.errors import Validation
from app.manager import lookups
from app.progress import PlanError
from app.progress.asks import ASK_KINDS
from app.repositories import sessions as session_repo
from app.repositories import todos as todo_repo

STATUS_LABELS = {
    "todo": "대기",
    "doing": "진행 중",
    "done": "완료",
    "failed": "실패",
    "skipped": "건너뜀",
    "pending_decision": "결정 대기",
    "pending_confirm": "확인 대기",
    "waiting": "조건 대기",
}
PURPOSE_LABELS = {"cross_check": "(교차)", "retry": "(재시도)"}
OPTION_SEP = "::"  # 선택지 라벨::설명


def register(sub):
    plan = sub.add_parser("plan", help="진행 지도 — 계획 등록·수행 기록")
    cmds = plan.add_subparsers(dest="plan_command", required=True)

    show = cmds.add_parser("show", help="지도 요약")
    show.add_argument("todo_id", type=int)
    show.set_defaults(handler=_show)

    add = cmds.add_parser("add", help="단계·항목·선행·계획 행 등록")
    add.add_argument("todo_id", type=int)
    add.add_argument("--json", dest="source", required=True, help="계획 JSON 파일, - 면 stdin")
    add.set_defaults(handler=_add)

    start = cmds.add_parser("start", help="수행 시작 (planned → running)")
    start.add_argument("run_id", type=int)
    start.add_argument("--agent-ref", help="서브에이전트 이름. 주면 실행 주체가 subagent")
    start.add_argument("--model")
    start.add_argument("--provider")
    start.add_argument("--cwd", default=os.getcwd())
    start.set_defaults(handler=_start)

    done = cmds.add_parser("done", help="수행 완료")
    done.add_argument("run_id", type=int)
    done.add_argument("--result")
    done.add_argument("--done-count", type=int)
    done.set_defaults(handler=_done)

    fail = cmds.add_parser("fail", help="수행 실패")
    fail.add_argument("run_id", type=int)
    fail.add_argument("--reason", required=True)
    fail.set_defaults(handler=_fail)

    skip = cmds.add_parser("skip", help="세부 할일 건너뜀")
    skip.add_argument("item_id", type=int)
    skip.add_argument("--reason", required=True)
    skip.set_defaults(handler=_skip)

    ask = cmds.add_parser("ask", help="세부 할일에 확인·결정 질문")
    ask.add_argument("item_id", type=int)
    ask.add_argument("--kind", choices=ASK_KINDS, required=True)
    ask.add_argument("--question", required=True)
    ask.add_argument("--option", action="append", default=[], help=f"선택지. 라벨{OPTION_SEP}설명")
    ask.add_argument("--recommend", type=int, help="추천 선택지 번호 (1부터)")
    ask.add_argument("--run", type=int, help="답을 받을 수행. 생략하면 그 항목의 진행 중 수행")
    ask.set_defaults(handler=_ask)


def _show(con, args):
    todo = todo_repo.get(con, args.todo_id)
    data = progress.map_payload(con, args.todo_id)
    overall = data["progress"]
    if not overall["total"]:
        print(f"#{todo['id']} {todo['title']} — 계획 없음")
        return
    names = dict(con.execute("SELECT code, name FROM stage_categories").fetchall())
    befores = {}
    for before, after in data["edges"]:
        befores.setdefault(after, []).append(before)
    print(f"#{todo['id']} {todo['title']} 진행 {_ratio(overall)}")
    for stage in data["stages"]:
        print(f"[{names.get(stage['category'], stage['category'])}] {stage['title']}"
              f" {stage['progress']['done']}/{stage['progress']['total']}")
        for card in stage["cards"]:
            for item in card["items"]:
                print("  " + _item_line(item, befores.get(item["id"])))
    if data["needs_close"]:
        print("세부 할일 모두 끝남 — 할일 완료 처리 필요")


def _add(con, args):
    todo_repo.get(con, args.todo_id)
    if _is_task_lookup():
        raise Validation(f"조회 보조(spawn --lookup)는 할일 {args.todo_id} 에 단계를 등록하지 않음"
                         " — 계획 없이 조회하고 결과만 보고")
    stages = _read_plan(args.source)
    result = progress.register_plan(con, args.todo_id, stages, session_id=_session_row(con))
    print(f"계획 등록: 단계 {len(result['stage_ids'])} · 항목 {len(result['item_ids'])}")
    runs = {}
    for run_id in result["run_ids"]:
        run = con.execute("SELECT id, item_id, purpose FROM stage_item_runs WHERE id=?", (run_id,)).fetchone()
        runs.setdefault(run["item_id"], []).append(run)
    for key, item_id in result["item_ids"].items():
        print(f"  {key} → 항목 {item_id} · 수행 {_run_labels(runs[item_id])}")


def _start(con, args):
    progress.start_run(
        con, args.run_id, session_id=_session_row(con), agent_ref=args.agent_ref,
        executor="subagent" if args.agent_ref else "session",
        cwd=args.cwd, model=args.model, provider=args.provider,
    )
    print(f"수행 {args.run_id} 시작")


def _done(con, args):
    note = progress.finish_run(con, args.run_id, "done", result=args.result, done_count=args.done_count)
    print(f"수행 {args.run_id} 완료" + _note_tail(note))


def _fail(con, args):
    note = progress.finish_run(con, args.run_id, "failed", fail_reason=args.reason)
    print(f"수행 {args.run_id} 실패: {args.reason}" + _note_tail(note))


def _note_tail(note_id):
    return f" · planner 알림 {note_id}" if note_id else ""


def _skip(con, args):
    progress.skip_item(con, args.item_id, args.reason)
    print(f"항목 {args.item_id} 건너뜀: {args.reason}")


def _ask(con, args):
    if args.recommend is not None and not 1 <= args.recommend <= len(args.option):
        raise PlanError(f"추천 번호는 1~{len(args.option)} 중 하나: {args.recommend}")
    options = []
    for seq, raw in enumerate(args.option, start=1):
        label, _, detail = raw.partition(OPTION_SEP)
        options.append({"label": label, "detail": detail or None, "recommended": seq == args.recommend})
    item = con.execute(
        "SELECT s.todo_id FROM stage_items i JOIN todo_stages s ON s.id = i.stage_id WHERE i.id=?", (args.item_id,)
    ).fetchone()
    if not item:
        raise PlanError(f"없는 세부 할일: {args.item_id}")
    run_id = args.run or _running_run(con, args.item_id)
    if run_id is None:
        raise PlanError(f"항목 {args.item_id} 에 진행 중 수행이 없음 — --run 으로 답 받을 수행을 지정")
    ask_id = progress.open_ask(con, item["todo_id"], args.kind, args.question, item_id=args.item_id, run_id=run_id,
                               session_id=os.environ.get(SESSION_ID_ENV), options=options)
    print(f"질문 {ask_id} 등록 (항목 {args.item_id})")


def _read_plan(source):
    try:
        if source == "-":
            data = json.load(sys.stdin)
        else:
            with open(source) as handle:
                data = json.load(handle)
    except (OSError, json.JSONDecodeError) as error:
        raise Validation(f"계획 JSON 을 읽지 못함: {error}") from error
    return data.get("stages") if isinstance(data, dict) else data


def _is_task_lookup():
    """부른 세션이 상위 할일에 붙은 조회 보조인가. 매니저 DB 를 못 읽으면 막지 않음 — 닫기는 tracker 가 거름"""
    try:
        return os.environ.get(SESSION_ID_ENV) in lookups.task_lookup_sessions()
    except sqlite3.Error:
        return False


def _session_row(con):
    """CLAUDE_CODE_SESSION_ID 의 sessions.id. 없으면 None"""
    claude_id = os.environ.get(SESSION_ID_ENV)
    session = session_repo.find(con, claude_id) if claude_id else None
    return session["id"] if session else None


def _running_run(con, item_id):
    row = con.execute(
        "SELECT id FROM stage_item_runs WHERE item_id=? AND status='running' ORDER BY id DESC LIMIT 1", (item_id,)
    ).fetchone()
    return row[0] if row else None


def _ratio(counts):
    return f"{counts['done']}/{counts['total']} ({counts['percent']}%)"


def _item_line(item, befores):
    status = STATUS_LABELS.get(item["status"], item["status"])
    if item["reason"] and item["status"] in ("failed", "skipped"):
        status += f"({item['reason']})"
    if item["interrupted"]:
        status += "(중단됨 — 세션 종료)"
    if item["target_count"]:
        status += f" {item['done_count'] or 0}/{item['target_count']}"
    parts = [f"항목 {item['id']} {status} {item['title']}"]
    if item.get("worker"):
        parts.append("별도 세션")
    if item.get("wait_check"):
        parts.append(f"확인: {item['wait_check']}")
    if befores:
        parts.append("선행 " + ",".join(map(str, sorted(befores))))
    if item["runs"]:
        parts.append("수행 " + _run_labels(item["runs"]))
    return " · ".join(parts)


def _run_labels(runs):
    """수행 id 목록. 주 수행 외에는 목적 표시"""
    return ",".join(f"{run['id']}{PURPOSE_LABELS.get(run['purpose'], '')}" for run in runs)

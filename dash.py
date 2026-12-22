#!/usr/bin/env python3
"""작업 대시보드 CLI. 파싱·위임·출력만 하고 도메인 로직은 갖지 않음"""
import argparse
import contextlib
import fcntl
import json
import os
import subprocess
import sys
from datetime import datetime

from app.constants import (
    BASIS_BACKGROUND,
    BASIS_ENHANCE,
    BASIS_FIX,
    BASIS_PORT,
    BASIS_PURPOSE,
    BASIS_TRIGGER,
    BASIS_VERIFY,
    EDGE_CONFIRMED,
    EDGE_PROPOSED,
    EDGE_REJECTED,
    NODE_CONTEXT,
    NODE_DOC,
    NODE_SESSION,
    NODE_TODO,
    REL_EVIDENCE,
    REL_PARENT,
    REL_PRECEDES,
    REL_RELATED,
    HISTORY_DAY_CHOICES,
    LANGUAGES,
    PRECONDITION_HINT,
    SECONDS_PER_MINUTE,
    SESSION_ID_ENV,
    STALE_JUDGE_BATCH,
    STATUS_DOING,
    STATUS_DONE,
)
from app import evidence as evidence_refs
from app.db import connect, resolve_path
from app import ranking, tracking
from app.errors import DomainError, Validation
from app.progress import cli as plan_cli
from app.progress import notes as planner_notes
from app import planner
from app.planner import cli as planner_cli
from app.tasks import cli as task_cli
from app.repositories import graph as graph_repo
from app.repositories import todos as todo_repo
from app.repositories import sessions as session_repo
from app.repositories import settings as settings_repo
from app import usage
from app.linking import link_judge, linker, session_link
from app.manager import cleanup
from app.sessions import history, session_name, session_results
from app.tracking import stale_judge
from app.tree import lineage
from app.worktree import merge, release

NONE_LITERAL = "none"
UNTITLED_TREE = "맥락"  # 맨 위가 할일이 아닌 트리(맥락 노드 아래)
# 조건은 참·거짓이 갈리는 문장으로. 그래야 읽는 쪽이 탐색 없이 착수 여부를 판정한다.
# 문구는 팝업과 공유한다 (app.constants.PRECONDITION_HINT)
PRECONDITION_HELP = f"착수 가능 조건. {PRECONDITION_HINT}"
EXIT_OK = 0
EXIT_ERROR = 1
# 세션 인자를 생략했다는 표시. 값이 아니라 자리표라 파싱 뒤 환경변수로 바뀐다
SELF_SESSION = object()
SESSION_ARG_HELP = (
    f"생략하면 {SESSION_ID_ENV} 가 가리키는 이 세션."
    " 터미널에서 직접 실행할 때는 값을 적는다"
)
# 사용률 막대와 다른 줄에 그리므로 폭은 넉넉하다. 한글은 두 칸을 먹으니 줄 폭의 절반쯤
STATUSLINE_TITLE_MAX = 40
USAGE_CLI_DAYS = 7
COMPACT_UNITS = ((1_000_000_000, "B"), (1_000_000, "M"), (1_000, "K"))
SECONDS_PER_HOUR = 3600


def main(argv=None):
    args = _build_parser().parse_args(argv)
    con = connect()
    try:
        if getattr(args, "session", None) is SELF_SESSION:
            args.session = _self_session()
        code = args.handler(con, args)
        session_name.sync_changed(con)
    except DomainError as error:
        print(str(error), file=sys.stderr)
        return EXIT_ERROR
    return code or EXIT_OK


def _build_parser():
    parser = argparse.ArgumentParser(description="작업 대시보드 CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    link = sub.add_parser(
        "link",
        help="관계 잇기. 상위: 앞이 상위·뒤가 하위 / 선행: 앞을 먼저 끝내야 뒤를 함 / 근거: 할일 → 문서 / 관련",
    )
    link.add_argument("relation", choices=sorted(LINK_RELATIONS), help="상위·선행·근거·관련 (parent·precedes·evidence·related)")
    link.add_argument("source", help=NODE_HELP)
    link.add_argument("target", help=NODE_HELP)
    link.add_argument("--basis", choices=sorted(LINK_BASES), help="상위일 때 기준: 계기·목적·배경·에러수정·고도화·확인·짝")
    link.add_argument("--evidence", default=None, help="근거 문장 — 왜 이 연결인지 원문 한 줄")
    link.add_argument("--proposed", action="store_true", help="확정이 아니라 제안으로 — 사람이 화면에서 확인·거절")
    link.set_defaults(handler=_cmd_link)

    edges = sub.add_parser("edges", help="그 노드에 닿은 관계 보기 (수행 포함)")
    edges.add_argument("node", help=NODE_HELP)
    edges.set_defaults(handler=_cmd_edges)

    edge_state = sub.add_parser("edge", help="연결 확인·거절·삭제")
    edge_state.add_argument("action", choices=("confirm", "reject", "rm"))
    edge_state.add_argument("edge_id", type=int)
    edge_state.set_defaults(handler=_cmd_edge)

    add_context = sub.add_parser("add-context", help="맥락(할일은 아니지만 배경이 되는 묶음) 추가 — 트리의 맨 위")
    add_context.add_argument("title")
    add_context.add_argument("--note", default=None)
    add_context.set_defaults(handler=_cmd_add_context)

    collect = sub.add_parser(
        "collect-results",
        help="세션 결과물(Confluence·Jira·PR·아티팩트·사이트·파일)을 transcript 에서 다시 뽑아 결과 관계로 잇기",
    )
    collect.add_argument("--session", default=None, help="이 세션만 (기본: 대시보드가 아는 세션 전부)")
    collect.add_argument("--dry-run", action="store_true", dest="dry_run", help="DB 를 안 바꾸고 뽑힌 것만 보기")
    collect.add_argument("--verbose", action="store_true", help="결과마다 한 줄")
    collect.set_defaults(handler=_cmd_collect_results)

    sessions = sub.add_parser("sessions", help="활성 세션 목록")
    _add_json_flag(sessions)
    sessions.set_defaults(handler=_cmd_sessions)

    merge_cmd = sub.add_parser(
        "merge", help="워크트리 브랜치를 master 로 병합 (상태 확인·테스트·해제까지 한 번에)"
    )
    _add_session_arg(merge_cmd)
    merge_cmd.add_argument("--worktree", default=None, help="기본값은 세션의 작업 위치")
    merge_cmd.add_argument(
        "--message", default=None, help="병합 커밋 제목. 기본값은 브랜치 첫 커밋 제목"
    )
    merge_cmd.add_argument(
        "--test",
        default=None,
        help=f"테스트 명령. 기본값은 {merge.DEFAULT_TEST_ENTRY} 가 있으면"
        f" '{merge.DEFAULT_TEST_COMMAND}'",
    )
    merge_cmd.add_argument(
        "--no-test", action="store_true", help="테스트를 돌리지 않고 병합"
    )
    merge_cmd.set_defaults(handler=_cmd_merge)

    finish = sub.add_parser("finish", help="리소스 해제 — 세션의 수행 행 종료·서버 종료 (할일 상태는 그대로)")
    _add_session_arg(finish)
    finish.add_argument("--worktree", default=None, help="기본값은 세션의 작업 위치")
    finish.set_defaults(handler=_cmd_finish)

    status_line = sub.add_parser(
        "statusline", help="상태줄 한 줄 (연결된 할일·상태·워크트리 서버 포트)"
    )
    _add_session_arg(status_line)
    status_line.add_argument(
        "--cwd", default=None, help="세션의 현재 위치. 상태줄이 넘겨주는 값이 가장 정확하다"
    )
    status_line.set_defaults(handler=_cmd_statusline)

    scan = sub.add_parser("scan-history", help="초기 설정용 히스토리 요약 (세션당 한 줄)")
    scan.add_argument("--days", type=int, default=HISTORY_DAY_CHOICES[0])
    _add_json_flag(scan)
    scan.set_defaults(handler=_cmd_scan_history)

    onboard = sub.add_parser("onboard", help="초기 설정 상태")
    onboard.add_argument("--skip", action="store_true", help="자동 분류 거절. 다시 묻지 않음")
    onboard.set_defaults(handler=_cmd_onboard)

    language_cmd = sub.add_parser("language", help="화면 언어 (인자 없으면 현재 값)")
    language_cmd.add_argument("code", nargs="?", choices=LANGUAGES)
    language_cmd.set_defaults(handler=_cmd_language)

    usage_cmd = sub.add_parser("usage", help="한도 사용률과 토큰 추이")
    _add_json_flag(usage_cmd)
    usage_cmd.set_defaults(handler=_cmd_usage)

    judge_stale = sub.add_parser(
        "judge-stale", help="방치된 doing 을 모델이 읽고 done·무효·대기로 정리 (일 1회 크론)"
    )
    judge_stale.add_argument(
        "--dry-run", action="store_true", dest="dry_run", help="판정만 보고 상태·기록은 안 바꿈"
    )
    judge_stale.add_argument(
        "--limit", type=int, default=STALE_JUDGE_BATCH, help="한 번에 묻는 할일 수"
    )
    _add_json_flag(judge_stale)
    judge_stale.set_defaults(handler=_cmd_judge_stale)

    judge_link = sub.add_parser(
        "link-judge", help="할일 연관성 판정 — 만들기 전 할일 여부(--check), 만든 뒤 상위·비슷한 옛 일 연결·합치기 제안"
    )
    judge_link.add_argument("todo_id", type=int, nargs="?", help="판정할 할일. 없으면 --pending")
    judge_link.add_argument(
        "--check", action="store_true",
        help="할일을 만들지 않고 판정만 JSON 으로. 종료 코드 0 할일 · 3 할일 아님 · 4 할일 아님(확신 낮음, 사용자 확인)",
    )
    judge_link.add_argument("--title", help="--check 의 요청 제목")
    judge_link.add_argument("--detail", help="--check 의 요청 본문")
    judge_link.add_argument("--verdict", help="--check 가 낸 판정 JSON. 주면 linker 를 다시 부르지 않고 반영")
    judge_link.add_argument("--pending", action="store_true", help="판정 기록·상위 없는 최근 열린 할일 전부")
    judge_link.add_argument("--dry-run", action="store_true", dest="dry_run", help="판정만 보고 연결·기록은 안 바꿈")
    _add_json_flag(judge_link)
    judge_link.set_defaults(handler=_cmd_link_judge)

    cleanup_build = sub.add_parser(
        "cleanup-build", help="매니저 탭 '청소' — 규칙·메모리 항목 취합과 이슈 판정 (하루 1회 크론)"
    )
    _add_json_flag(cleanup_build)
    cleanup_build.set_defaults(handler=_cmd_cleanup_build)

    context_cmd = sub.add_parser("context", help="할일 맥락(배경·목표·추가 요구) — 한 줄씩 쌓음")
    context_sub = context_cmd.add_subparsers(dest="context_op", required=True)
    context_add = context_sub.add_parser("add", help="맥락 한 줄 추가")
    context_add.add_argument("todo_id", type=int)
    context_add.add_argument("--source", required=True, choices=ranking.contexts.SOURCES)
    context_add.add_argument("--body", required=True)
    context_add.set_defaults(handler=_cmd_context_add)

    rank_cmd = sub.add_parser("rank", help="ranker — 할일 단계(1~4)·줄 자리를 모델이 정함. 실패하면 바꾸지 않고 종료 코드 1")
    rank_cmd.add_argument("todo_id", type=int, nargs="?")
    rank_cmd.add_argument("--stale", action="store_true", help="다시 판정할 열린 할일 전부를 차례로")
    rank_cmd.add_argument("--hint", help="이번 판정에 함께 넘길 메모(예: 사용자가 급하다고 함)")
    rank_cmd.set_defaults(handler=_cmd_rank)

    track_cmd = sub.add_parser(
        "track", help="tracker — 끝난 할일을 근거(병합·운영 배포·세부 할일 완료)로 닫고, 외부 조건이 맞으면 풀고, rank --stale 을 띄움")
    track_cmd.set_defaults(handler=_cmd_track)

    task_cli.register(sub)
    plan_cli.register(sub)
    planner_cli.register(sub)

    return parser


def _add_json_flag(parser):
    parser.add_argument(
        "--json", action="store_true", dest="as_json", help="Claude 파싱용 JSON 출력"
    )


def _add_session_arg(parser, required=True, note=""):
    """세션 인자. 생략하면 환경변수로 자기 세션을 찾는다.

    required 는 '이 명령에 세션이 꼭 필요한가'다. 필요 없는 쪽(--session)은 플래그를
    빼는 것이 '세션 범위 없음'이라 기존 뜻을 지키고, 값 없이 적었을 때만 이 세션으로 본다
    """
    if required:
        parser.add_argument(
            "session", nargs="?", default=SELF_SESSION, help=SESSION_ARG_HELP
        )
        return
    parser.add_argument(
        "--session", nargs="?", const=SELF_SESSION, default=None,
        help=f"{note} 값을 생략하면 이 세션 ({SESSION_ID_ENV})",
    )


def _self_session():
    session = os.environ.get(SESSION_ID_ENV)
    if not session:
        raise Validation(
            f"세션을 알 수 없음 ({SESSION_ID_ENV} 없음). session 인자에 값을 적을 것"
        )
    return session


# CLI 는 한국어·영어 관계 이름을 다 받는다. 저장은 영어 코드
LINK_RELATIONS = {
    "상위": REL_PARENT, "parent": REL_PARENT,
    "선행": REL_PRECEDES, "precedes": REL_PRECEDES,
    "근거": REL_EVIDENCE, "evidence": REL_EVIDENCE,
    "관련": REL_RELATED, "related": REL_RELATED,
}
LINK_BASES = {
    "계기": BASIS_TRIGGER, "trigger": BASIS_TRIGGER,
    "목적": BASIS_PURPOSE, "purpose": BASIS_PURPOSE,
    "배경": BASIS_BACKGROUND, "background": BASIS_BACKGROUND,
    "에러수정": BASIS_FIX, "fix": BASIS_FIX,
    "고도화": BASIS_ENHANCE, "enhance": BASIS_ENHANCE,
    "확인": BASIS_VERIFY, "verify": BASIS_VERIFY,
    "짝": BASIS_PORT, "port": BASIS_PORT,
}
NODE_HELP = (
    "할일 12 · 맥락 ctx:3 · 세션 session:<id> · 문서 jira:PFD-1 / confluence:123 / pr:<조직>/<레포>#4"
    " / artifact:<id> / site:<주소> / file:<절대경로>"
)
CONTEXT_PREFIX = "ctx:"
SESSION_PREFIX = "session:"
DOC_PREFIXES = evidence_refs.DOC_KINDS


def parse_node(text):
    """CLI 노드 표기 → (종류, id). 숫자(#12 도)는 할일"""
    value = (text or "").strip()
    if value.lstrip("#").isdigit():
        return (NODE_TODO, value.lstrip("#"))
    if value.startswith(CONTEXT_PREFIX):
        return (NODE_CONTEXT, value[len(CONTEXT_PREFIX):])
    if value.startswith(SESSION_PREFIX):
        return (NODE_SESSION, value[len(SESSION_PREFIX):])
    if value.partition(":")[0] in DOC_PREFIXES:
        return (NODE_DOC, value)
    raise Validation(f"노드 표기를 알 수 없습니다: {value} ({NODE_HELP})")


def _cmd_link(con, args):
    edge = graph_repo.add_edge(
        con,
        parse_node(args.source),
        parse_node(args.target),
        LINK_RELATIONS[args.relation],
        basis=LINK_BASES.get(args.basis) if args.basis else None,
        evidence=args.evidence,
        state=EDGE_PROPOSED if args.proposed else EDGE_CONFIRMED,
    )
    print(_edge_line(edge))


def _cmd_collect_results(con, args):
    """백필·재수집. 세션마다 지난번 읽은 곳 뒤만 읽으므로 다시 돌려도 겹치지 않는다"""
    sessions = [args.session] if args.session else None
    found = session_results.backfill(con, dry_run=args.dry_run, sessions=sessions)
    kinds, unique = {}, set()
    for claude_session_id, rows in found.items():
        for row in rows:
            unique.add((claude_session_id, row["ref"]))
            if args.verbose:
                print(f"{claude_session_id[:8]} {row['at']} {row['action']} {row['ref']} {row.get('title') or ''}")
    for _, ref in unique:
        kind = evidence_refs.kind_of(ref)
        kinds[kind] = kinds.get(kind, 0) + 1
    label = "뽑힘(DB 안 바꿈)" if args.dry_run else "이었음"
    print(f"세션 {len(found)}개에서 결과 {len(unique)}건 {label}")
    for kind in evidence_refs.DOC_KINDS:
        if kinds.get(kind):
            print(f"  {kind}: {kinds[kind]}")


def _cmd_edges(con, args):
    rows = graph_repo.edges_of(con, parse_node(args.node), include_performs=True)
    if not rows:
        print("연결 없음")
    for edge in rows:
        print(_edge_line(edge))


def _cmd_edge(con, args):
    if args.action == "rm":
        graph_repo.delete_edge(con, args.edge_id)
        print(f"연결 {args.edge_id} 삭제")
        return
    state = EDGE_CONFIRMED if args.action == "confirm" else EDGE_REJECTED
    print(_edge_line(graph_repo.set_state(con, args.edge_id, state)))


def _cmd_add_context(con, args):
    context = graph_repo.create_context(con, args.title, note=args.note)
    print(f"{CONTEXT_PREFIX}{context['id']} {context['title']}")


def _edge_line(edge):
    """한 줄 표기. 관계·기준은 한국어 이름으로"""
    relation = {value: key for key, value in LINK_RELATIONS.items() if not key.isascii()}
    relation["performs"] = "수행"
    relation["result"] = "결과"
    relation["duplicate"] = "중복"
    basis = {value: key for key, value in LINK_BASES.items() if not key.isascii()}
    head = f"[{edge['id']}]" if edge.get("id") else "[수행]"
    kind = relation.get(edge["relation"], edge["relation"])
    if edge.get("basis") in basis:
        kind += f"({basis[edge['basis']]})"
    text = (
        f"{head} {edge['src_kind']}:{edge['src_id']} -{kind}-> "
        f"{edge['dst_kind']}:{edge['dst_id']} [{edge['state']}·{edge['created_by']}]"
    )
    return f"{text} {edge['evidence']}" if edge.get("evidence") else text


def _cmd_sessions(con, args):
    payload = session_link.active_payload(con)
    if args.as_json:
        _emit_json(payload)
        return
    if not payload["sessions"]:
        print("돌고 있는 세션이 없음")
    for session in payload["sessions"]:
        scope = session.get("root_title") or "할일 없음"
        print(f"[{session['state']}] {scope} / {session['last_prompt'] or '(지시 없음)'}")


def _cmd_merge(con, args):
    """병합 파이프라인. 어디까지 갔는지 찍고, 중단 사유가 있으면 그것으로 실패한다"""
    result = merge.merge(
        con,
        args.session,
        worktree=args.worktree,
        message=args.message,
        test=args.test,
        no_test=args.no_test,
    )
    for label, detail in result["steps"]:
        # 중단 사유는 stderr 로 나간다 — 여기서 흘려보내지 않으면 사유가 단계보다 먼저 찍힌다
        print(f"{label}: {detail}", flush=True)
    if result["aborted"]:
        raise Validation("중단 — " + result["aborted"])
    _print_release(con, result["release"])


def _cmd_finish(con, args):
    """병합으로 끝난 작업의 뒷정리. 워크트리 제거는 ExitWorktree 몫이라 안내만 한다"""
    _print_release(con, release.finish(con, args.session, worktree=args.worktree))


def _print_release(con, result):
    """해제 결과. merge 와 finish 가 같은 형식으로 찍어야 읽는 쪽이 헷갈리지 않는다"""
    print("완료한 할일: " + (_finished_labels(con, result["todos"]) or "(없음)"))
    print(f"끝낸 수행: {len(result['runs'])}건")
    for pid, command in result["killed"]:
        print(f"종료한 프로세스: {pid} {command}")
    if not result["killed"]:
        print(f"종료한 프로세스: (없음) — {_why_nothing_killed(result)}")
    if result["worktree"]:
        print(f"남은 정리: ExitWorktree 로 워크트리 제거 — {result['worktree']}")


def _finished_labels(con, todo_ids):
    return ", ".join(f"{todo_id}. {todo_repo.get(con, todo_id)['title']}" for todo_id in todo_ids)


def _cmd_statusline(con, args):
    """상태줄용 한 줄. 보여줄 게 없으면 아무것도 찍지 않는다 — 빈 라벨이 폭만 잡아먹는다.

    등록되지 않은 세션(훅이 아직 안 돌았거나 다른 프로젝트)에서도 조용히 끝난다
    """
    session = session_repo.find(con, args.session)
    if not session:
        return
    todos = task_cli.held_todos(con, args.session)
    # 워크트리에서 작업 중이면 그 서버, 메인 체크아웃이면 거기서 도는 서버
    worktree = release.worktree_of(args.session, session["cwd"], worktree=args.cwd)
    port = release.serving_port(worktree or args.cwd or session["cwd"])
    marks = [
        todos[0]["status"] if todos else "",
        os.path.basename(worktree) if worktree else (session["git_branch"] or ""),
        f":{port}" if port else "",
    ]
    parts = [f"[{' | '.join(mark for mark in marks if mark)}]"] if any(marks) else []
    if todos:
        parts.append(_clipped(todos[0]["title"], STATUSLINE_TITLE_MAX))
    if len(todos) > 1:
        parts.append(f"+{len(todos) - 1}")
    if parts:
        print(" ".join(parts))


def _clipped(text, limit):
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _why_nothing_killed(result):
    """(없음) 만 찍고 넘기면 살아남은 서버를 아무도 모른다 — 어디를 봤는지 밝힌다"""
    if result["worktree"]:
        return f"{result['worktree']} 를 cwd 로 쓰는 서버가 없음"
    looked = ", ".join(result["looked"]) or "(없음)"
    return f"워크트리를 찾지 못함 — 본 경로: {looked} (--worktree 로 직접 지정 가능)"


def _cmd_scan_history(con, args):
    groups = history.scan(args.days)
    if args.as_json:
        _emit_json(groups)
        return
    print(history.render(groups, args.days))


def _cmd_onboard(con, args):
    if args.skip:
        session_link.decline(con)
        print("자동 분류를 하지 않습니다. 초기 설정 안내가 다시 뜨지 않습니다.")
        return
    print("초기 설정 필요" if session_link.needs_onboarding(con) else "초기 설정 완료 또는 거절됨")


def _cmd_language(con, args):
    """초기 설정 때 물어본 언어를 여기 적는다. 웹 설정 탭과 같은 값을 본다"""
    if args.code:
        settings_repo.set_language(con, args.code)
    print(settings_repo.language(con))


def _cmd_usage(con, args):
    """/usage 와 같은 창 + 최근 토큰. 낡은 값일 수 있다는 사실을 값과 같이 보여준다"""
    payload = usage.snapshot(con)
    if args.as_json:
        _emit_json(payload)
        return
    print(f"플랜: {payload['plan'] or '알 수 없음'}")
    if not payload["windows"]:
        print(f"한도 정보 없음 — {payload['limit_source']} 를 읽을 수 없음")
    for window in payload["windows"]:
        reset = _reset_text(window["resets_at"])
        print(f"{window['title']}: {window['used_percentage']}%  (초기화 {reset})")
    if payload["windows"] and payload["stale"]:
        print(f"※ {_age_text(payload['stale_seconds'])} 전 값 — statusline 이 그려질 때만 갱신됨")
    print(f"※ 사이드카에 없는 창: {', '.join(payload['missing_windows'])}")
    for day in payload["tokens"]["days"][-USAGE_CLI_DAYS:]:
        print(f"{day['date']}  {_compact(day['total'])} 토큰  ${day['cost_usd']}")


def _compact(value):
    for size, suffix in COMPACT_UNITS:
        if value >= size:
            return f"{value / size:.1f}{suffix}"
    return str(value)


def _reset_text(epoch_seconds):
    if not epoch_seconds:
        return "시각 미확인"
    return datetime.fromtimestamp(epoch_seconds).astimezone().strftime("%m/%d %H:%M")


def _age_text(seconds):
    if seconds is None:
        return "시각 미확인"
    if seconds < SECONDS_PER_MINUTE:
        return f"{seconds}초"
    if seconds < SECONDS_PER_HOUR:
        return f"{seconds // SECONDS_PER_MINUTE}분"
    return f"{seconds // SECONDS_PER_HOUR}시간"


def _cmd_cleanup_build(con, args):
    report = cleanup.build()
    if args.as_json:
        _emit_json(report)
        return
    print(f"{report['built_at']} 항목 {report['items']} · 이슈 {report['issues']}"
          f" · 이동 처리 {len(report['released'])}")
    for error in report["errors"]:
        print(f"모델 판정 실패: {error}")
    if report["rules"]:
        print(f"CLAUDE.md 반영: {report['rules'].get('note')}")


def _cmd_judge_stale(con, args):
    report = stale_judge.run(con, dry_run=args.dry_run, limit=args.limit)
    if args.as_json:
        _emit_json(report)
        return
    if not report["judged"]:
        print("판정할 방치 doing 없음")
        return
    for item in report["results"]:
        change = f"→ {item['status']}" if item["applied"] else "(유지)"
        print(
            f"{item['todo_id']}. {item['title']}: {item['verdict']}"
            f" {item['confidence']:.2f} {change} — {item['reason']}"
        )


def _cmd_context_add(con, args):
    print(ranking.contexts.add(con, args.todo_id, args.source, args.body))


def _single(name):
    """같은 DB 로 name 이 이미 돌면 None, 아니면 쥔 잠금 파일"""
    lock = open(f"{resolve_path()}.{name}.lock", "a")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        lock.close()
        return None
    return lock


def _cmd_track(con, args):
    lock = _single("track")
    if lock is None:
        print("track 이 이미 도는 중 — 건너뜀", file=sys.stderr)
        return
    with lock:
        ended = planner.end_dead_sessions(con)
        closed = tracking.track(con)
        unblocked = tracking.check_prereqs(con)
        noted = planner_notes.watch(con)
        pushed = planner.push_notes(con)
        woken = planner.wake_dead_planners(con)
        session_name.sync_recent_done(con)
    stale = ranking.stale_ids(con)
    if stale:
        subprocess.Popen([sys.executable, os.path.abspath(__file__), "rank", "--stale"],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    _emit_json({"closed": closed, "unblocked": unblocked, "rank_stale": len(stale),
                "planner_notes": len(noted), "planner_pushed": pushed, "planner_woken": woken,
                "sessions_ended": len(ended)})


def _cmd_rank(con, args):
    if (args.todo_id is None) == (not args.stale):
        raise Validation("할일 id 나 --stale 중 하나")
    lock = _single("rank-stale") if args.stale else contextlib.nullcontext()
    if lock is None:
        print("rank --stale 이 이미 도는 중 — 건너뜀", file=sys.stderr)
        return
    ids = ranking.stale_ids(con) if args.stale else [args.todo_id]
    results, failed = [], []
    with lock:
        for todo_id in ids:
            result = ranking.rank(con, todo_id, args.hint)
            if result is None:
                failed.append(todo_id)
                print(f"할일 {todo_id} 판정 실패 — 바꾸지 않음", file=sys.stderr)
            else:
                results.append(result)
    _emit_json(results if args.stale else (results[0] if results else None))
    return EXIT_ERROR if failed else None


def _cmd_link_judge(con, args):
    if args.check:
        if not args.title:
            raise Validation("--check 에는 --title 이 필요함")
        verdict, code = link_judge.check(con, args.title, args.detail)
        _emit_json(verdict)
        return code
    if args.todo_id is None and not args.pending:
        raise Validation("할일 id 나 --pending 을 주세요")
    if args.verdict and args.todo_id is None:
        raise Validation("--verdict 는 할일 id 와 함께")
    verdict = linker.parse(args.verdict) if args.verdict else None
    if verdict is not None and verdict["action"] is None:
        raise Validation(f"판정 JSON 오류: {verdict['reason']}")
    ids = [args.todo_id] if args.todo_id is not None else link_judge.pending(con)
    reports = [link_judge.run(con, todo_id, dry_run=args.dry_run, verdict=verdict) for todo_id in ids]
    if args.as_json:
        _emit_json(reports)
        return
    for report in reports:
        if report.get("skipped"):
            print(f"{report['todo_id']}. 건너뜀 — {report['skipped']}")
            continue
        v = report["verdict"]
        done = ", ".join(report["applied"]) or "연결 없음"
        print(f"{report['todo_id']}. {v['action']} #{v['target']} {v['kind']} {v['confidence']:.2f} → {done} — {v['reason']}")


def _emit_json(payload):
    print(json.dumps(payload, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    sys.exit(main())

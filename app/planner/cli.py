"""dash.py planner 하위 명령. 파싱·위임·출력만"""
import json
import os
import time

from app.planner import delivery, requests, workers
from app.progress import notes

WAIT_SEC = 300
POLL_SEC = 2
EXIT_NO_REPLY = 5


def register(sub):
    cmd = sub.add_parser("planner", help="planner — 작업자 세션 띄우기·다른 세션의 요청에 답하기·알림 전달")
    cmds = cmd.add_subparsers(dest="planner_command", required=True)

    dispatch = cmds.add_parser("dispatch", help="세부 할일을 별도 작업자 세션으로 띄움. 선행이 끝난 항목만")
    dispatch.add_argument("item_id", type=int)
    dispatch.add_argument("--cwd", help="작업 위치. 없으면 planner 세션 위치")
    dispatch.set_defaults(handler=_dispatch)

    reply = cmds.add_parser("reply", help="(planner) 다른 세션이 넘긴 요청에 답함")
    reply.add_argument("request_id", type=int)
    how = reply.add_mutually_exclusive_group(required=True)
    how.add_argument("--assign", type=int, metavar="세부할일", help="이 세부 할일을 그 세션에 맡김")
    how.add_argument("--separate", metavar="제목", help="하위 할일로 만들고 그 세션이 총괄하게 함")
    how.add_argument("--decline", metavar="말", help="직접 하거나 하지 않음")
    how.add_argument("--say", metavar="말", help="되묻거나 기다리게 함. 요청은 열린 채 남음")
    reply.set_defaults(handler=_reply)

    wait = cmds.add_parser("wait", help=f"(요청한 세션) planner 의 답을 기다림. {WAIT_SEC}초 안에 없으면 종료 코드 {EXIT_NO_REPLY}")
    wait.add_argument("request_id", type=int)
    wait.add_argument("--seconds", type=int, default=WAIT_SEC)
    wait.set_defaults(handler=_wait)

    answer = cmds.add_parser("answer", help="(요청한 세션) planner 가 되물은 것에 사용자 답을 보냄")
    answer.add_argument("request_id", type=int)
    answer.add_argument("text")
    answer.set_defaults(handler=_answer)

    delivered = cmds.add_parser("delivered", help="planner 알림을 전달한 것으로 찍음")
    delivered.add_argument("note_ids", type=int, nargs="+")
    delivered.add_argument("--via", default="sendmessage", help="전달 경로 (sendmessage·manager)")
    delivered.set_defaults(handler=_delivered)

    pending = cmds.add_parser("notes", help="살아 있는 planner 가 아직 안 받은 알림(JSON) — 매니저가 SendMessage 로 넣음")
    pending.set_defaults(handler=_notes)


def _dispatch(con, args):
    cwd = os.path.abspath(args.cwd) if args.cwd else None
    out = workers.dispatch(con, args.item_id, cwd=cwd)
    print(f"작업자 '{out['name']}' 띄움 — 세션 {out['session_id'][:8]}, 수행 {out['run_id']}")


def _reply(con, args):
    if args.assign is not None:
        requests.assign(con, args.request_id, args.assign)
    elif args.separate is not None:
        print(f"하위 할일 #{requests.separate(con, args.request_id, args.separate)['id']}")
    elif args.decline is not None:
        requests.decline(con, args.request_id, args.decline)
    else:
        requests.say(con, args.request_id, args.say)
    print(f"요청 {args.request_id} 에 답함")


def _wait(con, args):
    deadline = time.monotonic() + args.seconds
    while True:
        reply = requests.take_reply(con, args.request_id)
        if reply:
            print(reply["reply"])
            return None
        if time.monotonic() >= deadline:
            print(f"요청 {args.request_id} 에 아직 답이 없음 — 더 기다릴지, 이 세션이 이어받을지(task link <할일 id> --takeover)"
                  " 사용자에게 묻는다")
            return EXIT_NO_REPLY
        time.sleep(POLL_SEC)


def _answer(con, args):
    delivered = requests.follow_up(con, args.request_id, args.text)
    print(f"요청 {args.request_id} 에 이어 보냄" + ("" if delivered else " — planner 의 다음 입력 때 전해짐"))


def _delivered(con, args):
    changed = notes.mark_delivered(con, args.note_ids, args.via)
    print(f"알림 {changed}건 전달로 찍음")


def _notes(con, args):
    print(json.dumps(delivery.manager_notes(con), ensure_ascii=False))

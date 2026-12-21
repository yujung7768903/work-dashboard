"""dash.py planner 하위 명령. 파싱·위임·출력만"""
import json
import os

from app.progress import notes
from app.services import planner


def register(sub):
    cmd = sub.add_parser("planner", help="planner — 작업자 세션 띄우기·알림 전달")
    cmds = cmd.add_subparsers(dest="planner_command", required=True)

    dispatch = cmds.add_parser("dispatch", help="세부 할일을 별도 작업자 세션으로 띄움. 선행이 끝난 항목만")
    dispatch.add_argument("item_id", type=int)
    dispatch.add_argument("--cwd", help="작업 위치. 없으면 planner 세션 위치")
    dispatch.set_defaults(handler=_dispatch)

    delivered = cmds.add_parser("delivered", help="planner 알림을 전달한 것으로 찍음")
    delivered.add_argument("note_ids", type=int, nargs="+")
    delivered.add_argument("--via", default="sendmessage", help="전달 경로 (sendmessage·manager)")
    delivered.set_defaults(handler=_delivered)

    pending = cmds.add_parser("notes", help="살아 있는 planner 가 아직 안 받은 알림(JSON) — 매니저가 SendMessage 로 넣음")
    pending.set_defaults(handler=_notes)


def _dispatch(con, args):
    cwd = os.path.abspath(args.cwd) if args.cwd else None
    out = planner.dispatch(con, args.item_id, cwd=cwd)
    print(f"작업자 '{out['name']}' 띄움 — 세션 {out['session_id'][:8]}, 수행 {out['run_id']}")


def _delivered(con, args):
    changed = notes.mark_delivered(con, args.note_ids, args.via)
    print(f"알림 {changed}건 전달로 찍음")


def _notes(con, args):
    print(json.dumps(planner.manager_notes(con), ensure_ascii=False))

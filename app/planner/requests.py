"""planner 요청 — 다른 세션이 받은 사용자 요청을 planner 에 넘기고 답을 받음

흐름: send(요청) → planner 가 assign·separate·decline·say 중 하나로 답 → 요청한 세션이 take_reply 로 읽음.
say 는 되묻기·기다리라는 말이라 요청이 열린 채 남고, 사용자 답은 follow_up 으로 이어 보냄
"""
from app import progress
from app.constants import DASH_CLI, STATE_ENDED
from app.db import now
from app.errors import NotFound, Validation
from app.planner import delivery, guides, workers
from app.progress import notes
from app.progress.tx import write
from app.repositories import sessions as session_repo
from app.repositories import todos as todo_repo

OPEN, ASSIGNED, SEPARATED, DECLINED = STATES = ("open", "assigned", "separated", "declined")
NOTE_KIND = "request"

SCHEMA = f"""
CREATE TABLE IF NOT EXISTS planner_requests(
  id INTEGER PRIMARY KEY,
  todo_id INTEGER NOT NULL REFERENCES todos(id) ON DELETE CASCADE,
  session_id INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
  body TEXT NOT NULL,
  state TEXT NOT NULL DEFAULT '{OPEN}' CHECK (state IN {STATES}),
  reply TEXT,
  reply_unread INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  closed_at TEXT
);
CREATE INDEX IF NOT EXISTS planner_requests_open ON planner_requests(todo_id, state);
"""

REQUEST_NOTE = (
    "요청 {id} — 다른 세션이 사용자에게 받은 말(원문):\n{body}\n"
    "work-dashboard:planner 스킬의 '다른 세션의 요청' 기준으로 정해 하나로 답한다. 그 세션은 답을 기다리는 중이다.\n"
    "- 세부 할일로 맡김(필요하면 plan add 먼저): python3 {dash} planner reply {id} --assign <세부 할일 id>\n"
    "- 하위 할일로 분리: python3 {dash} planner reply {id} --separate \"<제목>\"\n"
    "- 직접 함·하지 않음: python3 {dash} planner reply {id} --decline \"<사용자에게 전할 말>\"\n"
    "- 되묻기·기다리게 함: python3 {dash} planner reply {id} --say \"<할 말>\""
)
FOLLOW_UP_NOTE = "요청 {id} 에 이어진 사용자 말(원문):\n{body}\n같은 방법(planner reply {id} …)으로 답한다"


def migrate(con):
    con.executescript(SCHEMA)
    con.commit()


def send(con, todo_id, claude_session_id, body, push=None):
    """요청을 남기고 planner 에 바로 전함 → {id, delivered}. 못 전하면 planner 의 다음 입력 훅·tracker 가 전함"""
    if not (body or "").strip():
        raise Validation("planner 에 전할 사용자 말이 비어 있음")
    session = session_repo.get(con, claude_session_id)
    with write(con):
        request_id = con.execute(
            "INSERT INTO planner_requests(todo_id, session_id, body, created_at) VALUES(?,?,?,?)",
            (todo_id, session["id"], body.strip(), now()),
        ).lastrowid
    text = REQUEST_NOTE.format(id=request_id, body=body.strip(), dash=DASH_CLI)
    return {"id": request_id, "delivered": _notify(con, todo_id, text, push)}


def follow_up(con, request_id, body, push=None):
    """planner 가 되물은 것에 대한 사용자 답을 이어 보냄 → 바로 전했으면 True"""
    request = _open(con, request_id)
    return _notify(con, request["todo_id"], FOLLOW_UP_NOTE.format(id=request_id, body=body), push)


def assign(con, request_id, item_id):
    request = _open(con, request_id)
    if workers.startable(con, item_id)["todo_id"] != request["todo_id"]:
        raise Validation(f"세부 할일 {item_id} 은 할일 {request['todo_id']} 의 것이 아님")
    with write(con):
        guide = workers.assign(con, item_id, session_repo.get_by_row_id(con, request["session_id"]))
        _reply(con, request_id, guide, ASSIGNED)


def separate(con, request_id, title):
    """하위 할일로 만들고 요청한 세션을 그 할일의 planner 로 → 할일"""
    request = _open(con, request_id)
    claude_session_id = session_repo.get_by_row_id(con, request["session_id"])["claude_session_id"]
    todo = todo_repo.create(con, title, note=request["body"], parent_id=request["todo_id"])
    session_repo.link_todo(con, claude_session_id, todo["id"])
    guides.mark_guided(con, claude_session_id, todo["id"])
    with write(con):
        _reply(con, request_id, guides.guide(con, todo["id"]), SEPARATED)
    return todo


def decline(con, request_id, text):
    _open(con, request_id)
    with write(con):
        _reply(con, request_id, f"planner 가 맡기지 않음 — 이 세션은 작업하지 않고 사용자에게 전한다: {text}", DECLINED)


def say(con, request_id, text):
    _open(con, request_id)
    with write(con):
        _reply(con, request_id, f"planner 의 말 — 물음이면 사용자에게 묻고, 답은 planner answer 로 보낸다: {text}", OPEN)


def take_reply(con, request_id):
    """안 읽은 답 {state, reply}, 없으면 None. 읽은 것으로 찍음"""
    with write(con):
        row = con.execute(
            "SELECT state, reply FROM planner_requests WHERE id=? AND reply_unread=1", (request_id,)).fetchone()
        if row:
            con.execute("UPDATE planner_requests SET reply_unread=0 WHERE id=?", (request_id,))
    return dict(row) if row else None


def has_open(con, todo_id):
    """답을 기다리는 요청이 있나. 요청한 세션이 끝났으면 기다리는 쪽이 없으므로 치지 않음"""
    return con.execute(
        "SELECT 1 FROM planner_requests q JOIN sessions x ON x.id = q.session_id"
        " WHERE q.todo_id=? AND q.state=? AND x.state<>? LIMIT 1", (todo_id, OPEN, STATE_ENDED)).fetchone() is not None


def _open(con, request_id):
    row = con.execute("SELECT * FROM planner_requests WHERE id=?", (request_id,)).fetchone()
    if not row:
        raise NotFound(f"없는 요청: {request_id}")
    if row["state"] != OPEN:
        raise Validation(f"이미 답한 요청: {request_id}")
    return row


def _reply(con, request_id, text, state):
    con.execute("UPDATE planner_requests SET reply=?, reply_unread=1, state=?, closed_at=? WHERE id=?",
                (text, state, None if state == OPEN else now(), request_id))


def _notify(con, todo_id, text, push):
    note_id = notes.add(con, todo_id, NOTE_KIND, text)
    planner_row = progress.live_planner(con, todo_id)
    delivered = planner_row is not None and (push or delivery.push)(con, planner_row, f"# planner 알림\n{text}")
    if delivered:
        notes.mark_delivered(con, [note_id], "socket")
    return delivered

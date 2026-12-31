"""할일 관리 — 등록(질문 포함)·수정·완료·확인·답·선행 조건·상위 올리기. 할일 행을 바꾸는 규칙의 정본

- 세션·에이전트의 완료 보고는 확인 질문만 염 → 최종 완료는 사용자 확인이나 코드가 확인한 끝남 근거(close)
- 알림 시각 칸(notified_at·remind_at·validated_at)은 매니저 몫, 여기서는 내용이 바뀌어 다시 알려야 할 때 비우기만
"""
import json
import sys
import time

from app import evidence, progress, tracking
from app.constants import BY_MANAGER, NODE_DOC, NODE_TODO, REL_EVIDENCE
from app.db import manager_task_columns, transaction
from app.errors import NotFound, Validation
from app.progress.manager_asks import ask_options
from app.ranking import contexts
from app.repositories import graph as graph_repo
from app.repositories import todos as todo_repo
from app.tasks import fields as rules

ORIGIN = "manager"
SOURCE = "manager"
CLOSED = ("done", "invalid")
PENDING = ("pending_decision", "pending_confirm")
USER_ASK_KINDS = ("confirm", "action")  # 결정이 아닌 사용자 질문
IMPROVE_PREFIX = "개선 후보"  # 하루 회고가 맡는 할일 — 세션 할일에 걸지 않음
CONDITION_PREFIX = "[조건]"
FIX_PREFIX = "사용자 수정 요청: "
AGAIN_PREFIX = "다시 요청받음:"
ROLLUP_REASON = "하위 {n}개 모두 완료"
ROLE_FEEDBACK = "feedback"
VIA_MANAGER = "manager"
VIA_AUTO = "auto"  # 세션이 스스로 확인
VIA_PROGRESS, VIA_DONE, VIA_CONFIRM, VIA_FIX = "ui:progress", "ui:done", "ui:confirm", "ui:fix"
REPORT_VIAS = (VIA_PROGRESS, VIA_DONE, VIA_CONFIRM, VIA_FIX)
PLAIN_FIELDS = (
    "source", "source_ref", "session_id", "official", "reason", "plan", "plan_status", "open_target", "due_at",
    "due_unsure", "snooze_until", "handoff", "blocked", "await_screen", "await_until",
)
LINK_FIELDS = {"session_id"}  # 맡은 세션 연결 — 사용자에게 다시 알릴 변경이 아님
VIEW_JSON = ("options",)


def local_now():
    """매니저 칸(mgr_*) 시각 형식"""
    return time.strftime("%Y-%m-%dT%H:%M:%S")


# ── 읽기 ─────────────────────────────────────────────────────────────────────

def find(con, todo_id):
    row = con.execute("SELECT * FROM manager_tasks WHERE id=?", (todo_id,)).fetchone()
    return _shaped(row) if row else None


def get(con, todo_id):
    row = find(con, todo_id)
    if not row:
        raise NotFound(f"할일 {todo_id} 없음")
    return row


def rows(con, include_closed=False):
    """피드백 행을 뺀 할일, 우선순위 높은 순 → 줄 자리 → id"""
    from app.ranking import queue

    where = "" if include_closed else " AND status NOT IN ('done', 'invalid')"
    found = [_shaped(row) for row in con.execute(
        f"SELECT * FROM manager_tasks WHERE COALESCE(role, '') <> ?{where}", (ROLE_FEEDBACK,))]
    return sorted(found, key=lambda row: (-(queue.effective_priority(row["priority"], row["due_at"]) or 0),
                                          row["queue_pos"] if row["queue_pos"] is not None else float("-inf"), row["id"]))


def asked_rows(con):
    """질문을 기다리거나 답을 받은 적 있는 할일 — 화면이 답·확인 칸을 그릴 재료"""
    return [_shaped(row) for row in con.execute(
        "SELECT * FROM manager_tasks WHERE status IN (?, ?) OR (ask_id IS NOT NULL AND answer IS NOT NULL)", PENDING)]


def _shaped(row):
    """질문 첫 줄이 할일 제목이면 detail 은 그 뒤만, kind 는 마지막 질문 종류, options 는 목록"""
    out = dict(row)
    detail, title = out["detail"], out["title"]
    if detail == title:
        out["detail"] = None
    elif detail and detail.startswith(f"{title}\n\n"):
        out["detail"] = detail[len(title) + 2:]
    out["kind"] = "decision" if out["ask_kind"] == "decision" else "action"
    for name in VIEW_JSON:
        out[name] = json.loads(out[name]) if out[name] else []
    return out


# ── 등록 ─────────────────────────────────────────────────────────────────────

def ask(con, title, kind, values):
    """사용자에게 물을 것 → 할일 id
    - 세션이 남긴 질문은 그 세션이 맡은 할일에 검, 첫 줄이 같은 열린 질문은 고침
    - 맡은 할일이 없으면 질문만 담은 새 할일(답하면 done)"""
    values = _without_false_permission(checked({**values, "kind": kind}), title, values.get("detail"))
    session = values.get("session_id")
    if session and not title.startswith(IMPROVE_PREFIX):
        todo_id = _same_ask(con, session, title, values) or _session_ask(con, title, values)
        if todo_id is not None:
            _write(con, todo_id, {**_plain(values), "validated_at": local_now()})
            return todo_id
    progress.require_choices(kind, len(values.get("options") or []))
    todo_id = todo_repo.create(con, title)["id"]
    _stamp_new(con, todo_id, values)
    _open_ask(con, todo_id, title, values)
    return todo_id


def record_source(con, todo_id, values):
    """방금 만든 할일에 출처·마감 등을 채우고 매니저 알림 목록 대상으로. 상세는 우선순위 판정이 읽는 맥락으로"""
    values = _without_false_permission(checked(values), get(con, todo_id)["title"], values.get("detail"))
    _stamp_new(con, todo_id, values)
    if (values.get("detail") or "").strip():
        contexts.add(con, todo_id, SOURCE, values["detail"])


def _stamp_new(con, todo_id, values):
    """남긴 쪽이 그 자리에서 본 사실 → 확인된 것으로"""
    stamp = local_now()
    _write(con, todo_id, {"official": "unknown", **_plain(values), "created_at": stamp, "updated_at": stamp,
                          "validated_at": stamp})
    with transaction(con):
        con.execute("UPDATE todos SET origin=?, priority=COALESCE(?, priority) WHERE id=?",
                    (ORIGIN, todo_repo.clean_priority(values.get("priority")), todo_id))


def append_request(con, todo_id, detail, values):
    """같은 일의 재요청 → 기존 할일에 요청 글을 맥락으로 쌓고 마감을 새 값으로. 바뀐 할일로 다시 알려지게 둠
    출처(source_ref)를 맥락에 함께 남김 → 글·출처·마감이 모두 같은 재수신은 건너뜀"""
    values = checked(values)
    ref = values.get("source_ref")
    body = f"{AGAIN_PREFIX} {detail.strip()}" + (f" (출처: {ref})" if ref else "")
    changed = {name: values[name] for name in ("due_at", "due_unsure") if values.get(name)}
    if changed.get("due_at"):
        changed.setdefault("due_unsure", rules.FLAG_OFF)
    known = any(line["body"] == body for line in contexts.for_todo(con, todo_id))
    if known and changed.get("due_at") in (None, get(con, todo_id)["due_at"]):
        return
    if not known:
        contexts.add(con, todo_id, SOURCE, body)
    _write(con, todo_id, {**changed, "updated_at": local_now()})


def add_inputs(con, todo_id, refs):
    """읽고 참고할 자료(input_refs 문서 키) → 근거 문서 연결"""
    for ref in refs:
        graph_repo.add_edge(con, (NODE_TODO, str(todo_id)), (NODE_DOC, ref), REL_EVIDENCE,
                            evidence="입력 자료 — task --input", created_by=BY_MANAGER)


def input_refs(targets):
    """URL·절대 경로 → 문서 키. 만들기 전에 불러 잘못된 자료면 아무것도 남기지 않게"""
    refs = []
    for target in targets or ():
        key = evidence.target_ref(target)
        if not key:
            raise Validation(f"--input 은 http(s) URL 이나 파일 경로: {target}")
        refs.append(key)
    return refs


# ── 수정 ─────────────────────────────────────────────────────────────────────

def update(con, todo_id, values, touch=True):
    """열린 질문이 있으면 detail·선택지는 그 질문을 고침, 없으면 detail 은 맥락으로
    touch=False → 바뀐 할일로 다시 알리지 않음
    → 제목·상위가 바뀌었는지(우선순위를 다시 판정할 변경)"""
    current = get(con, todo_id)
    values = checked_edit(con, todo_id, values)
    values = _without_false_permission(values, values.get("title") or current["title"],
                                       values.get("detail") or current["detail"], current["await_screen"])
    question = {name: values[name] for name in ("detail", "options", "recommend") if name in values}
    if question:
        _edit_ask(con, todo_id, current, question)
    board = {name: values[name] for name in ("priority", "parent_id") if name in values}
    plain = _plain(values)
    if values.get("title") is not None:
        # 매니저 제목이 따로 있는 행은 일감 제목을 그대로 둠
        if con.execute("SELECT mgr_title FROM todos WHERE id=?", (todo_id,)).fetchone()[0] is None:
            board["title"] = values["title"]
        else:
            with transaction(con):
                con.execute("UPDATE todos SET mgr_title=? WHERE id=?", (values["title"], todo_id))
    if board:
        todo_repo.update(con, todo_id, **board)
    if touch and (question or board or set(plain) - LINK_FIELDS or values.get("title")):
        plain["updated_at"] = local_now()
    _write(con, todo_id, plain)
    return _note_moves(con, todo_id, current, values)


def _note_moves(con, todo_id, before, values):
    """제목·상위 변경 경위 → 맥락 한 줄, 우선순위 판정의 재료"""
    lines = []
    if values.get("title") is not None and values["title"] != before["title"]:
        lines.append(f"제목 바뀜: {before['title']} → {values['title']}")
    if "parent_id" in values:
        after = get(con, todo_id)["parent_id"]
        if after != before["parent_id"]:
            lines.append(f"상위 할일 바뀜: {before['parent_id'] or '없음'} → {after or '없음'}")
    if lines:
        contexts.add(con, todo_id, SOURCE, " / ".join(lines))
    return bool(lines)


def condition_text(condition):
    condition = (condition or "").strip()
    if not condition:
        raise Validation("--prereq 에 외부 조건 한 줄이 필요함")
    return condition


def block_external(con, todo_id, condition):
    """외부 조건 대기 — 풀 때까지 알림·상기·후보에서 빠짐"""
    get(con, todo_id)
    condition = condition_text(condition)
    _write(con, todo_id, {"blocked": rules.BLOCKED_EXTERNAL})
    contexts.add(con, todo_id, SOURCE, f"{CONDITION_PREFIX} {condition}")


def unblock(con, todo_id, reason=None):
    """→ 풀었으면 True, 대기가 아니었으면 False"""
    get(con, todo_id)
    return tracking.unblock(con, todo_id, reason)


def propose(con, todo_id, text):
    """착수 전 수행 방식 보고(안)"""
    get(con, todo_id)
    if not (text or "").strip():
        raise Validation("수행 방식 글이 비었음")
    stamp = local_now()
    _write(con, todo_id, {"plan": text, "plan_status": "proposed", "plan_at": stamp, "updated_at": stamp})


# ── 완료·확인·답 ─────────────────────────────────────────────────────────────

def close(con, todo_id, status, reason=None):
    """사용자 확인 없이 닫음 — 무효이거나 코드가 끝남을 직접 확인한 것. 열린 질문은 취소"""
    if status not in CLOSED:
        raise Validation(f"닫는 상태는 {'·'.join(CLOSED)} 중 하나")
    get(con, todo_id)
    if reason:
        _write(con, todo_id, {"reason": reason})
    progress.set_status(con, todo_id, status)
    roll_up_parent(con, todo_id)


def finish_runs(con, claude_session_id):
    """세션의 도는 수행을 done 으로 → 끝낸 수행 id 목록. 할일은 닫지 않음"""
    row = con.execute("SELECT id FROM sessions WHERE claude_session_id=?", (claude_session_id,)).fetchone()
    return progress.finish_session_runs(con, row["id"]) if row else []


def decide_plan(con, todo_id, approved, reason=None):
    """수행 방식(안)에 대한 사용자 승인·반려"""
    update(con, todo_id, {"plan_status": "approved" if approved else "rejected", "reason": reason})


def finish(con, todo_id, reason=None, open_target=None):
    """끝냈다는 보고 → 확인 질문. 열린 확인 질문이 없으면 열린 질문은 모두 취소. 이미 닫힌 할일이면 reason 만"""
    row = get(con, todo_id)
    if row["status"] in CLOSED:
        if reason:
            _write(con, todo_id, {"reason": reason})
        return
    stamp = local_now()
    _write(con, todo_id, {
        "reason": reason or row["reason"], "open_target": open_target or row["open_target"],
        "notified_at": None, "remind_at": None, "validated_at": stamp, "updated_at": stamp,
    })
    asks = progress.open_asks_of(con, todo_id)
    if any(item["kind"] == "confirm" for item in asks):
        return
    for item in asks:
        progress.cancel_ask(con, item["id"], item["version"])
    _open_ask(con, todo_id, row["title"], {"kind": "confirm", "detail": reason, "session_id": row["session_id"]})


def confirm(con, todo_id, reason, via=VIA_MANAGER):
    """사용자가 확인·완료를 말함 → 열린 확인 질문에 답, 열린 확인 질문이 없으면 사용자 말이 근거라 바로 done"""
    row = get(con, todo_id)
    reason = _said(reason)
    _mark_await_user(con, row)
    note = f"사용자 확인: {reason}"
    _write(con, todo_id, {"reason": f"{row['reason']} / {note}" if row["reason"] else note})
    if not _answer_open(con, todo_id, reason, via, kinds=USER_ASK_KINDS):
        progress.set_status(con, todo_id, "done")
    roll_up_parent(con, todo_id)


def reopen(con, todo_id, fix, via=VIA_MANAGER):
    """사용자가 고칠 것을 말함 → 그 말로 질문에 답하고 진행 중으로"""
    get(con, todo_id)
    text = FIX_PREFIX + _said(fix)
    stamp = local_now()
    _write(con, todo_id, {"notified_at": None, "remind_at": None, "validated_at": stamp, "updated_at": stamp})
    if not _answer_open(con, todo_id, text, via, status="doing", kinds=USER_ASK_KINDS):
        _record(con, todo_id, text, via, "수정 요청")
        progress.set_status(con, todo_id, "doing")
    progress.mark_reopened(con, todo_id)


def answer(con, todo_id, text, choice=None, via=VIA_MANAGER):
    """사용자 답 저장. 열린 질문이 없으면 마지막 답을 고침 → 전달 시각이 지워져 다시 전달됨"""
    row = get(con, todo_id)
    text = _said(text)
    _mark_await_user(con, row)
    if not _answer_open(con, todo_id, text, via, choice=choice):
        last = con.execute("SELECT id, status FROM todo_asks WHERE todo_id=? ORDER BY id DESC LIMIT 1",
                           (todo_id,)).fetchone()
        if not last or last["status"] != "answered":
            raise Validation(f"할일 {todo_id} 에 답할 질문이 없음")
        progress.revise_answer(con, last["id"], option_id=_option_id(con, last["id"], choice), text=text, via=via)
    roll_up_parent(con, todo_id)


def report(con, todo_id, text, via):
    """화면에서 받은 완료·확인·고칠 것·진행 상황. 사용자가 방금 쓴 글 → 전한 것으로 찍어 되묻지 않게"""
    if via == VIA_PROGRESS:
        _mark_await_user(con, get(con, todo_id))
        _record(con, todo_id, _said(text), via, "진행 상황")
    elif via in (VIA_DONE, VIA_CONFIRM):
        confirm(con, todo_id, text, via)
    elif via == VIA_FIX:
        reopen(con, todo_id, text, via)
    else:
        raise Validation(f"화면 응답 종류는 {'·'.join(REPORT_VIAS)} 중 하나")
    stamp = local_now()
    _write(con, todo_id, {"notified_at": stamp, "updated_at": stamp})


def screen_ok(con, todo_id, note=None):
    """세션이 사용자 화면 조치가 된 것을 직접 확인 → 사용자 확인 없이 닫음"""
    row = get(con, todo_id)
    if not row["await_screen"]:
        raise Validation(f"할일 {todo_id} 는 화면 조치 대기(ask --await-screen) 건이 아님")
    if row["status"] not in PENDING:
        raise Validation(f"할일 {todo_id} 는 질문을 기다리지 않음({row['status']})")
    reason = f"보조 세션이 확인: {note}" if note else "보조 세션이 확인"
    _write(con, todo_id, {"await_result": VIA_AUTO, "reason": reason, "remind_at": None, "updated_at": local_now()})
    _answer_open(con, todo_id, reason, VIA_AUTO, kinds=USER_ASK_KINDS)


# ── 상위 올리기 ──────────────────────────────────────────────────────────────

def rollup_targets(con):
    """하위가 모두 끝났는데 끝나지도 확인 대기도 아닌 상위 → [(id, 하위 수)]"""
    return [tuple(row) for row in con.execute(
        "SELECT p.id, COUNT(c.id) FROM todos p JOIN todos c ON c.parent_id = p.id AND COALESCE(c.role, '') <> ?"
        " WHERE p.status IN ('todo', 'doing', 'pending_decision') AND COALESCE(p.role, '') <> ? GROUP BY p.id"
        " HAVING SUM(c.status NOT IN ('done', 'invalid')) = 0 ORDER BY p.id", (ROLE_FEEDBACK, ROLE_FEEDBACK))]


def roll_up_all(con):
    """→ 확인 대기로 올린 [(id, 하위 수)]"""
    targets = rollup_targets(con)
    for todo_id, count in targets:
        finish(con, todo_id, ROLLUP_REASON.format(n=count))
    return targets


def roll_up_parent(con, todo_id):
    """끝난 할일의 상위가 하위를 모두 끝냈으면 확인 대기로. done 은 사용자 확인 몫이라 한 단계만"""
    parent = get(con, todo_id)["parent_id"]
    count = dict(rollup_targets(con)).get(parent)
    if count:
        finish(con, parent, ROLLUP_REASON.format(n=count))


# ── 내부 ─────────────────────────────────────────────────────────────────────

def checked(values, current=None):
    """입력 검사 → 저장할 값. None 은 지정 안 함. 선택지·추천은 남아 있는 값과 합쳐 검사"""
    values = {name: value for name, value in values.items() if value is not None}
    if "priority" in values:
        values["priority"] = rules.priority(values["priority"])
    if values.get("due_at"):
        rules.due(values["due_at"])
    if values.get("official") and values["official"] not in rules.OFFICIAL:
        raise Validation(f"official 은 {'·'.join(rules.OFFICIAL)} 중 하나")
    if "options" in values or "recommend" in values:
        current = current or {}
        recommend = rules.check_choices(values.get("options", current.get("options")),
                                        values.get("recommend", current.get("recommend")),
                                        values.get("kind") or current.get("kind") or "action")
        if recommend:
            values["recommend"] = recommend
    return values


def checked_edit(con, todo_id, values):
    """고치기 전 검사 → 저장할 값. 칸마다 나눠 저장하므로 하나라도 틀리면 아무것도 쓰기 전에 거절"""
    if values.get("title") is not None and not values["title"].strip():
        raise Validation("제목이 비었음")
    if "parent_id" in values:
        todo_repo.check_parent(con, todo_id, values["parent_id"])
    current = get(con, todo_id)
    if values.get("options") is not None:
        progress.require_choices(current["kind"], len(values["options"]))
    return checked(values, current)


def _without_false_permission(values, title, detail, await_screen=None):
    """사용자가 허용·로그인해도 안 풀리는 글이면 권한 막힘으로 바꾸지 않음 — 나머지 값은 그대로 저장"""
    if values.get("blocked") != rules.BLOCKED_PERMISSION or values.get("await_screen") or await_screen:
        return values
    if rules.user_can_unblock(title, detail):
        return values
    print(f"권한 막힘으로 바꾸지 않음: {rules.NOT_PERMISSION}", file=sys.stderr)
    return {name: value for name, value in values.items() if name != "blocked"}


def _plain(values):
    return {name: value for name, value in values.items() if name in PLAIN_FIELDS}


def _said(text):
    if not (text or "").strip():
        raise Validation("근거(사용자가 한 말)가 필요함")
    return text.strip()


def _write(con, todo_id, values):
    """매니저 이름 칸 → todos 의 mgr_* 칸"""
    if not values:
        return
    columns = manager_task_columns()
    sets = ", ".join(f"{columns[name]}=?" for name in values)
    with transaction(con):
        con.execute(f"UPDATE todos SET {sets} WHERE id=?", (*values.values(), todo_id))


def _question(title, detail):
    return f"{title}\n\n{detail}" if detail and detail.strip() != title else title


def _ask_kind(kind):
    return kind if kind in ("decision", "confirm") else "action"


def _open_ask(con, todo_id, title, values):
    progress.open_ask(con, todo_id, _ask_kind(values.get("kind")), _question(title, values.get("detail")),
                      session_id=values.get("session_id"),
                      options=ask_options(values.get("options"), values.get("recommend")), after="done")


def _session_ask(con, title, values):
    try:
        found = progress.attach_ask(con, values["session_id"], _ask_kind(values.get("kind")),
                                    _question(title, values.get("detail")), values.get("options"),
                                    values.get("recommend"))
    except progress.NoChoices:
        raise
    except progress.PlanError:  # 맡은 할일이 이미 끝남 → 새 할일로
        return None
    return found[0] if found else None


def _same_ask(con, session, title, values):
    for item in con.execute("SELECT id, todo_id, question FROM todo_asks WHERE session_id=? AND status='open'",
                            (session,)).fetchall():
        if _head(item["question"]) == title.strip():
            options = values.get("options")
            progress.edit_ask(con, item["id"], question=_question(title, values.get("detail")),
                              options=ask_options(options, values.get("recommend")) if options is not None else None)
            return item["todo_id"]
    return None


def _head(text):
    return (text or "").split("\n", 1)[0].strip()


def _edit_ask(con, todo_id, current, values):
    shown = _shown_open_ask(con, todo_id)
    if not shown:
        if values.get("detail"):
            contexts.add(con, todo_id, SOURCE, values["detail"])
        return
    options = None
    if "options" in values or "recommend" in values:
        options = ask_options(values.get("options", current["options"]), values.get("recommend", current["recommend"]))
    question = _question(_head(shown["question"]) or current["title"], values["detail"]) if "detail" in values else None
    progress.edit_ask(con, shown["id"], question=question, options=options)
    _write(con, todo_id, {"validated_at": None})


def _shown_open_ask(con, todo_id, kinds=None):
    """그 종류의 가장 오래된 열린 질문. kinds 가 없으면 할일 줄에 보이는 질문"""
    asks = progress.open_asks_of(con, todo_id)
    if kinds:
        return next((item for item in asks if item["kind"] in kinds), None)
    shown = get(con, todo_id)["ask_id"]
    return next((item for item in asks if item["id"] == shown), None)


def _answer_open(con, todo_id, text, via, status=None, choice=None, kinds=None):
    """→ 답했으면 True, 열린 질문이 없으면 False"""
    shown = _shown_open_ask(con, todo_id, kinds)
    if not shown:
        return False
    progress.answer_ask(con, shown["id"], shown["version"], option_id=_option_id(con, shown["id"], choice), text=text,
                        via=via, status=status)
    return True


def _option_id(con, ask_id, key):
    """선택지 키 A·B·C… → ask_options id. 키를 안 주면 None"""
    key = (key or "").strip().upper()
    if not key:
        return None
    seq = ord(key) - ord("A") + 1 if len(key) == 1 else None
    row = con.execute("SELECT id FROM ask_options WHERE ask_id=? AND seq=?", (ask_id, seq)).fetchone()
    if not row:
        raise Validation(f"이 질문에 없는 선택지: {key}")
    return row["id"]


def _record(con, todo_id, text, via, question):
    progress.record_answer(con, todo_id, "confirm", question, text, via=via, session_id=get(con, todo_id)["session_id"])


def _mark_await_user(con, row):
    """화면 조치 대기가 사용자 말로 이어짐 — 세션이 먼저 확인한 비율 측정용"""
    if row["await_screen"] and not row["await_result"] and row["status"] in PENDING:
        _write(con, row["id"], {"await_result": "user"})

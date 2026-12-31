"""계획 등록과 수행 기록. 진행 지도의 쓰기는 이 모듈과 asks 에만 둔다"""
import sqlite3
from collections import defaultdict, deque

from app.constants import STATE_ENDED
from app.db import now
from app.progress.errors import PlanError, StaleError
from app.progress.tx import write

# planner — 할일을 맡은 세션이 계획을 세우는 역할. 그 수행이 걸리는 항목. 진행 지도에는 보이지 않음
PLANNER_STAGE = ("plan", "계획")
PLANNER_ITEM = "계획 세우기"
RECORD_STAGE = ("plan", "이전 기록")
RECORD_ITEM = "이전 기록"
JOIN_ITEM = "참여"  # planner 가 있는 할일에 연결된 다른 세션 — 이전 기록 단계에 둬 지도에 안 보임
FINISHED_STATUSES = ("done", "failed", "cancelled")
INTERRUPTED = "cancelled"  # 끝내지 못하고 세션이 닫힘
SESSION_END_STATUSES = ("done", INTERRUPTED)
EXECUTORS = ("session", "subagent", "external")
RUN_FIELDS = ("executor", "purpose", "provider", "model", "agent_ref")
PURPOSES = ("primary", "cross_check", "retry")
WORKER_SESSION = "session"  # 항목 worker — planner 가 별도 세션으로 띄움


def register_plan(con, todo_id, stages, session_id=None):
    """단계·항목·선행·계획 행을 한 번에 추가. 순환이면 전체 롤백 후 PlanError.
    key 없는 항목은 위치 key "<단계 순번>.<항목 순번>" (0부터)"""
    _validate_plan(stages)
    stage_ids, item_ids, run_ids = [], {}, []
    pending_after = []
    with write(con):
        for stage_no, stage in enumerate(stages):
            stage_id = _insert_stage(con, todo_id, stage["category"], stage["title"])
            stage_ids.append(stage_id)
            for item_no, item in enumerate(stage.get("items", [])):
                item_id = _insert_item(con, stage_id, item["title"], item.get("target_count"),
                                       worker=item.get("worker"), wait_check=_text(item.get("wait")) or None)
                item_ids[item.get("key") or f"{stage_no}.{item_no}"] = item_id
                pending_after.append((item_id, item.get("after", [])))
                for run in item.get("runs") or [{}]:
                    run_ids.append(_insert_planned_run(con, item_id, run, session_id))
        for item_id, after in pending_after:
            for ref in after:
                con.execute(
                    "INSERT OR IGNORE INTO item_dependencies(item_id, after_item_id) VALUES(?,?)",
                    (item_id, _resolve_item(con, todo_id, ref, item_ids)),
                )
        _reject_cycle(con, todo_id)
    return {"stage_ids": stage_ids, "item_ids": item_ids, "run_ids": run_ids}


def claim(con, session_id, todo_id, cwd=None, as_planner=True):
    """세션이 할일을 맡음 → 그 세션의 수행 id. 이미 맡았으면 기존 행.
    살아 있는 planner 가 없으면 planner 로, 있거나 as_planner=False(조회 보조)면 참여 기록으로 맡음"""
    with write(con):
        existing = con.execute(
            "SELECT r.id FROM stage_item_runs r JOIN stage_items i ON i.id = r.item_id"
            " JOIN todo_stages s ON s.id = i.stage_id"
            " WHERE s.todo_id=? AND r.session_id=? AND r.status IN ('planned','running')"
            " ORDER BY r.status = 'running' DESC, r.id LIMIT 1",
            (todo_id, session_id),
        ).fetchone()
        if existing:
            return existing[0]
        if as_planner and live_planner(con, todo_id) is None:
            _retire_planners(con, todo_id)
            item_id = _planner_item(con, todo_id)
        else:
            # planner 가 아님 — 세부 할일을 함부로 잡지 않고 지도에 안 보이는 참여 기록으로만 잇는다
            item_id = _find_or_create_item(con, todo_id, RECORD_STAGE, JOIN_ITEM, is_record=1)
        stamp = now()
        return con.execute(
            "INSERT INTO stage_item_runs(item_id, status, executor, session_id, cwd, created_at, started_at)"
            " VALUES(?, 'running', 'session', ?, ?, ?, ?)",
            (item_id, session_id, cwd, stamp, stamp),
        ).lastrowid


def live_planner(con, todo_id):
    """살아 있는 planner 의 sessions.id — planner 항목 running 수행 중 세션이 끝나지 않은 것. 없으면 None"""
    row = con.execute(
        "SELECT r.session_id FROM stage_item_runs r JOIN stage_items i ON i.id = r.item_id"
        " JOIN todo_stages s ON s.id = i.stage_id JOIN sessions x ON x.id = r.session_id"
        " WHERE s.todo_id=? AND s.category_code=? AND s.title=? AND i.title=? AND s.is_record=0"
        " AND r.status='running' AND x.state <> ? ORDER BY r.started_at DESC, r.id DESC LIMIT 1",
        (todo_id, *PLANNER_STAGE, PLANNER_ITEM, STATE_ENDED),
    ).fetchone()
    return row[0] if row else None


def transfer_planner(con, todo_id, session_id, cwd=None):
    """planner 를 이 세션으로 바꿈 → (수행 id, 물러난 세션 id 또는 None)"""
    with write(con):
        previous = live_planner(con, todo_id)
        if previous == session_id:
            previous = None
        else:
            _retire_planners(con, todo_id)
            con.execute(  # 참여 기록이 남아 있으면 claim 이 그것을 맡은 것으로 본다
                "UPDATE stage_item_runs SET status='done', completed_at=?, version=version+1"
                " WHERE session_id=? AND status='running' AND item_id IN (SELECT i.id FROM stage_items i"
                "   JOIN todo_stages s ON s.id = i.stage_id WHERE s.todo_id=? AND s.is_record=1)",
                (now(), session_id, todo_id))
        return claim(con, session_id, todo_id, cwd=cwd), previous


def restore_planner(con, session_id, cwd=None):
    """닫혔다 다시 열린 세션이 마지막 planner 였으면 되돌림 → 할일 id 목록. 그사이 다른 세션이 맡았으면 그대로"""
    rows = con.execute(
        "SELECT s.todo_id, r.session_id, r.status, MAX(r.id) FROM stage_item_runs r JOIN stage_items i ON i.id = r.item_id"
        " JOIN todo_stages s ON s.id = i.stage_id JOIN todos t ON t.id = s.todo_id"
        " WHERE s.category_code=? AND s.title=? AND i.title=? AND s.is_record=0 AND t.status NOT IN ('done','invalid')"
        " GROUP BY s.todo_id", (*PLANNER_STAGE, PLANNER_ITEM)).fetchall()
    mine = [row["todo_id"] for row in rows if row["session_id"] == session_id and row["status"] == INTERRUPTED]
    for todo_id in mine:
        claim(con, session_id, todo_id, cwd=cwd)
    return mine


def planner_runs(con, todo_id, status="running"):
    """planner 항목의 수행 행 목록 (최근 순)"""
    return [dict(r) for r in con.execute(
        "SELECT r.* FROM stage_item_runs r JOIN stage_items i ON i.id = r.item_id"
        " JOIN todo_stages s ON s.id = i.stage_id"
        " WHERE s.todo_id=? AND s.category_code=? AND s.title=? AND i.title=? AND s.is_record=0 AND r.status=?"
        " ORDER BY r.started_at DESC, r.id DESC",
        (todo_id, *PLANNER_STAGE, PLANNER_ITEM, status),
    )]


def _retire_planners(con, todo_id):
    """끝난 세션이 남긴 planner running 수행을 done 으로 — 맡은 기간이 끝났다는 기록. 트랜잭션은 부르는 쪽"""
    con.execute(
        "UPDATE stage_item_runs SET status='done', completed_at=?, version=version+1 WHERE status='running'"
        " AND item_id IN (SELECT i.id FROM stage_items i JOIN todo_stages s ON s.id = i.stage_id"
        "   WHERE s.todo_id=? AND s.category_code=? AND s.title=? AND i.title=? AND s.is_record=0)",
        (now(), todo_id, *PLANNER_STAGE, PLANNER_ITEM),
    )


def record_past_run(con, session_id, todo_id, at=None):
    """끝난 세션의 소급 연결 → 이전 기록 항목의 done 수행. 이미 있으면 그 id"""
    with write(con):
        item_id = _record_item(con, todo_id)
        existing = con.execute(
            "SELECT id FROM stage_item_runs WHERE item_id=? AND session_id=?", (item_id, session_id)
        ).fetchone()
        if existing:
            return existing[0]
        stamp = at or now()
        return con.execute(
            "INSERT INTO stage_item_runs(item_id, status, executor, session_id, created_at, started_at, completed_at)"
            " VALUES(?, 'done', 'session', ?, ?, ?, ?)",
            (item_id, session_id, stamp, stamp, stamp),
        ).lastrowid


def start_run(con, run_id, *, session_id=None, agent_ref=None, executor=None, cwd=None, model=None, provider=None):
    """planned → running. 빈 칸만 채움"""
    with write(con):
        row = con.execute("SELECT executor, agent_ref FROM stage_item_runs WHERE id=?", (run_id,)).fetchone()
        if row:
            _check_executor(row["executor"] or executor, row["agent_ref"] or agent_ref, required=True)
        changed = con.execute(
            "UPDATE stage_item_runs SET status='running', started_at=?, version=version+1,"
            " session_id=COALESCE(session_id, ?), agent_ref=COALESCE(agent_ref, ?),"
            " executor=COALESCE(executor, ?), cwd=COALESCE(cwd, ?), model=COALESCE(model, ?),"
            " provider=COALESCE(provider, ?)"
            " WHERE id=? AND status='planned'",
            (now(), session_id, agent_ref, executor, cwd, model, provider, run_id),
        ).rowcount
    if not changed:
        _require_run(con, run_id)
        raise StaleError(f"planned 가 아닌 수행: {run_id}")


def start_item_run(con, item_id, session_id, cwd=None):
    """항목을 세션이 맡음 → 수행 id. 실행 주체 미정·세션 planned 수행이 있으면 시작, 없으면 새 running"""
    with write(con):
        if not con.execute("SELECT 1 FROM stage_items WHERE id=?", (item_id,)).fetchone():
            raise PlanError(f"없는 세부 할일: {item_id}")
        planned = con.execute(
            "SELECT id FROM stage_item_runs WHERE item_id=? AND status='planned'"
            " AND COALESCE(executor, 'session')='session' AND COALESCE(session_id, ?)=?"
            " ORDER BY purpose <> 'primary', id LIMIT 1",
            (item_id, session_id, session_id),
        ).fetchone()
        if planned:
            start_run(con, planned[0], session_id=session_id, executor="session", cwd=cwd)
            return planned[0]
        stamp = now()
        try:
            return con.execute(
                "INSERT INTO stage_item_runs(item_id, status, executor, session_id, cwd, created_at, started_at)"
                " VALUES(?, 'running', 'session', ?, ?, ?, ?)",
                (item_id, session_id, cwd, stamp, stamp),
            ).lastrowid
        except sqlite3.IntegrityError as error:
            raise PlanError(f"이미 수행 중인 세부 할일: {item_id}") from error


def finish_run(con, run_id, status, *, result=None, fail_reason=None, done_count=None):
    """running → done|failed|cancelled. planner 에 남긴 알림 id(없으면 None)"""
    if status not in FINISHED_STATUSES:
        raise PlanError(f"끝 상태는 {FINISHED_STATUSES} 중 하나: {status!r}")
    if status == "failed" and not (fail_reason or "").strip():
        raise PlanError("실패에는 이유가 필요함")
    with write(con):
        changed = con.execute(
            "UPDATE stage_item_runs SET status=?, completed_at=?, result=?, fail_reason=?,"
            " done_count=?, version=version+1 WHERE id=? AND status='running'",
            (status, now(), result, fail_reason, done_count, run_id),
        ).rowcount
    if not changed:
        _require_run(con, run_id)
        raise StaleError(f"running 이 아닌 수행: {run_id}")
    from app.progress import notes  # notes 가 이 모듈을 import — 순환을 피해 여기서
    return notes.on_run_finished(con, run_id)


def finish_session_runs(con, session_id, status="done"):
    """세션의 running 수행을 done(작업 끝) 또는 cancelled(그냥 닫힘) 으로. 끝낸 id 목록"""
    if status not in SESSION_END_STATUSES:
        raise PlanError(f"세션 종료 상태는 {SESSION_END_STATUSES} 중 하나: {status!r}")
    from app.progress import notes  # notes 가 이 모듈을 import — 순환을 피해 여기서
    with write(con):
        if status == INTERRUPTED:
            notes.on_session_end(con, session_id)
        ids = [
            row[0]
            for row in con.execute(
                "SELECT id FROM stage_item_runs WHERE session_id=? AND status='running' ORDER BY id",
                (session_id,),
            )
        ]
        con.executemany(
            "UPDATE stage_item_runs SET status=?, completed_at=?, version=version+1 WHERE id=?",
            [(status, now(), run_id) for run_id in ids],
        )
    return ids


def skip_item(con, item_id, reason):
    """건너뛰기 결정. 이유 필수"""
    if not (reason or "").strip():
        raise PlanError("건너뛰는 이유가 비어 있음")
    with write(con):
        changed = con.execute(
            "UPDATE stage_items SET skip_reason=? WHERE id=?", (reason.strip(), item_id)
        ).rowcount
    if not changed:
        raise PlanError(f"없는 세부 할일: {item_id}")


def _validate_plan(stages):
    """계획 JSON 모양 검사 — 빈 계획·필수 칸·타입·목적·건수·key 중복·자기 선행"""
    if not isinstance(stages, list) or not stages:
        raise PlanError("계획이 비었거나 단계 목록이 아님")
    keys = set()
    for stage_no, stage in enumerate(stages):
        where = f"단계 {stage_no + 1}"
        if not isinstance(stage, dict):
            raise PlanError(f"{where}: 객체가 아님")
        for field in ("category", "title"):
            if not _text(stage.get(field)):
                raise PlanError(f"{where}: {field} 없음")
        items = stage.get("items")
        if not isinstance(items, list) or not items:
            raise PlanError(f"{where}: items 가 비었거나 목록이 아님")
        for item_no, item in enumerate(items):
            key = _validate_item(item, f"{where} 항목 {item_no + 1}", f"{stage_no}.{item_no}")
            if key in keys:
                raise PlanError(f"key 중복: {key!r}")
            keys.add(key)


def _validate_item(item, where, position):
    """항목 하나 검사 → 실제 key"""
    if not isinstance(item, dict):
        raise PlanError(f"{where}: 객체가 아님")
    if not _text(item.get("title")):
        raise PlanError(f"{where}: title 없음")
    key = item.get("key") or position
    if not isinstance(key, str):
        raise PlanError(f"{where}: key 는 문자열")
    count = item.get("target_count")
    if count is not None and (isinstance(count, bool) or not isinstance(count, int) or count <= 0):
        raise PlanError(f"{where}: target_count 는 1 이상 정수")
    after = item.get("after", [])
    if not isinstance(after, list) or not all(isinstance(ref, (str, int)) and not isinstance(ref, bool) for ref in after):
        raise PlanError(f"{where}: after 는 key·항목 id 목록")
    if key in after:
        raise PlanError(f"{where}: 자기 자신을 선행으로 걸 수 없음")
    if item.get("worker") not in (None, WORKER_SESSION):
        raise PlanError(f"{where}: worker 는 {WORKER_SESSION!r} 만 가능")
    if "wait" in item and not _text(item.get("wait")):
        raise PlanError(f"{where}: wait 는 확인 방법 글")
    runs = item.get("runs", [])
    if not isinstance(runs, list) or not all(isinstance(run, dict) for run in runs):
        raise PlanError(f"{where}: runs 는 객체 목록")
    for run in runs:
        if run.get("purpose") not in (None, *PURPOSES):
            raise PlanError(f"{where}: purpose 는 {PURPOSES} 중 하나: {run['purpose']!r}")
    return key


def _text(value):
    return isinstance(value, str) and value.strip()


def _require_run(con, run_id):
    if not con.execute("SELECT 1 FROM stage_item_runs WHERE id=?", (run_id,)).fetchone():
        raise PlanError(f"없는 수행: {run_id}")


def _insert_stage(con, todo_id, category, title, is_record=0):
    seq = con.execute(
        "SELECT COALESCE(MAX(seq), 0) + 1 FROM todo_stages WHERE todo_id=?", (todo_id,)
    ).fetchone()[0]
    if not con.execute("SELECT 1 FROM stage_categories WHERE code=?", (category,)).fetchone():
        raise PlanError(f"없는 단계 카테고리: {category!r}")
    return con.execute(
        "INSERT INTO todo_stages(todo_id, category_code, title, seq, is_record, created_at) VALUES(?,?,?,?,?,?)",
        (todo_id, category, title, seq, is_record, now()),
    ).lastrowid


def _insert_item(con, stage_id, title, target_count=None, worker=None, wait_check=None):
    seq = con.execute(
        "SELECT COALESCE(MAX(seq), 0) + 1 FROM stage_items WHERE stage_id=?", (stage_id,)
    ).fetchone()[0]
    return con.execute(
        "INSERT INTO stage_items(stage_id, title, seq, target_count, created_at, worker, wait_check)"
        " VALUES(?,?,?,?,?,?,?)",
        (stage_id, title, seq, target_count, now(), worker, wait_check),
    ).lastrowid


def _check_executor(executor, agent_ref, required):
    """실행 주체 규칙 — 정해진 값, 서브에이전트는 agent_ref 필수, running 부터는 필수"""
    if executor is None:
        if required:
            raise PlanError("실행 주체(executor)가 필요함")
        return
    if executor not in EXECUTORS:
        raise PlanError(f"실행 주체는 {EXECUTORS} 중 하나: {executor!r}")
    if executor == "subagent" and not agent_ref:
        raise PlanError("서브에이전트 수행에는 agent_ref 가 필요함")


def _insert_planned_run(con, item_id, run, session_id):
    fields = {key: run.get(key) for key in RUN_FIELDS}
    fields["purpose"] = fields["purpose"] or "primary"
    _check_executor(fields["executor"], fields["agent_ref"], required=False)
    owner = session_id if fields["executor"] == "session" else None
    return con.execute(
        "INSERT INTO stage_item_runs(item_id, purpose, executor, provider, model, agent_ref, session_id, created_at)"
        " VALUES(?,?,?,?,?,?,?,?)",
        (item_id, fields["purpose"], fields["executor"], fields["provider"], fields["model"],
         fields["agent_ref"], owner, now()),
    ).lastrowid


def _resolve_item(con, todo_id, ref, item_ids):
    """같은 호출의 key 또는 같은 할일의 기존 항목 id → 항목 id"""
    if isinstance(ref, str) and ref in item_ids:
        return item_ids[ref]
    if isinstance(ref, int) and con.execute(
        "SELECT 1 FROM stage_items i JOIN todo_stages s ON s.id = i.stage_id WHERE i.id=? AND s.todo_id=?",
        (ref, todo_id),
    ).fetchone():
        return ref
    raise PlanError(f"선행 항목을 찾을 수 없음: {ref!r}")


def _reject_cycle(con, todo_id):
    """할일 선행 그래프 위상 정렬, 남는 노드가 있으면 순환"""
    edges = con.execute(
        "SELECT d.after_item_id, d.item_id FROM item_dependencies d"
        " JOIN stage_items i ON i.id = d.item_id JOIN todo_stages s ON s.id = i.stage_id WHERE s.todo_id=?",
        (todo_id,),
    ).fetchall()
    successors, indegree = defaultdict(list), defaultdict(int)
    for before, after in edges:
        successors[before].append(after)
        indegree[after] += 1
        indegree.setdefault(before, 0)
    ready = deque(node for node, degree in indegree.items() if degree == 0)
    seen = 0
    while ready:
        node = ready.popleft()
        seen += 1
        for nxt in successors[node]:
            indegree[nxt] -= 1
            if indegree[nxt] == 0:
                ready.append(nxt)
    if seen < len(indegree):
        raise PlanError("선행 관계에 순환이 있음")


def _planner_item(con, todo_id):
    """planner 항목 — 할일마다 하나. 한 번에 살아 있는 planner 는 하나라 running 이 겹치지 않음"""
    return _find_or_create_item(con, todo_id, PLANNER_STAGE, PLANNER_ITEM, is_record=0)


def _record_item(con, todo_id):
    return _find_or_create_item(con, todo_id, RECORD_STAGE, RECORD_ITEM, is_record=1)


def _find_or_create_item(con, todo_id, stage, item_title, is_record):
    category, stage_title = stage
    row = con.execute(
        "SELECT i.id FROM stage_items i JOIN todo_stages s ON s.id = i.stage_id"
        " WHERE s.todo_id=? AND s.category_code=? AND s.is_record=? AND i.title=? ORDER BY i.id LIMIT 1",
        (todo_id, category, is_record, item_title),
    ).fetchone()
    if row:
        return row[0]
    stage_id = _insert_stage(con, todo_id, category, stage_title, is_record)
    return _insert_item(con, stage_id, item_title)

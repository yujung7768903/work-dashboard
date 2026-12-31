"""sqlite 연결과 스키마. 다른 모듈은 connect() 만 씀"""
import os
import re
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone

from app.constants import (
    BUSY_TIMEOUT_MS,
    COLOR_PATTERN,
    DB_PATH_ENV,
    DEFAULT_DB_PATH,
    LABEL_PALETTE,
    STAGE_CATEGORIES,
)
from app.errors import Validation

SCHEMA = """
-- 라벨은 한 할일에 여러 개 붙는다 (github 이슈 라벨과 같은 뜻) — 그래서 조인 테이블을 따로 둔다
CREATE TABLE IF NOT EXISTS labels(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    sort_order INTEGER NOT NULL,
    color TEXT,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS todo_labels(
    todo_id INTEGER NOT NULL REFERENCES todos(id),
    label_id INTEGER NOT NULL REFERENCES labels(id),
    PRIMARY KEY(todo_id, label_id)
);
CREATE TABLE IF NOT EXISTS workspaces(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    background TEXT, purpose TEXT, goal TEXT, considerations TEXT,
    status TEXT NOT NULL DEFAULT 'active',
    sort_order INTEGER NOT NULL,
    jira_id TEXT,
    cwd TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS todos(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    workspace_id INTEGER REFERENCES workspaces(id),
    title TEXT NOT NULL,
    note TEXT,
    precondition TEXT,
    cwd TEXT,
    status TEXT NOT NULL DEFAULT 'todo',
    sort_order INTEGER NOT NULL,
    completed_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS meta(
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    claude_session_id TEXT NOT NULL UNIQUE,
    cwd TEXT,
    git_branch TEXT,
    state TEXT NOT NULL DEFAULT 'idle',
    last_prompt TEXT,
    started_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL,
    ended_at TEXT
);
-- 한도 %는 어디에도 이력이 남지 않는다(사이드카는 매번 덮어씀). 추이를 그리려면
-- 우리가 스냅샷을 쌓아야 한다. source_ts 는 사이드카의 timestamp 라, 같은 스냅샷이
-- 두 번 들어오는 걸 PK 가 그대로 막아준다
CREATE TABLE IF NOT EXISTS usage_samples(
    source_ts INTEGER PRIMARY KEY,
    five_hour_pct REAL,
    five_hour_resets_at INTEGER,
    seven_day_pct REAL,
    seven_day_resets_at INTEGER,
    created_at TEXT NOT NULL
);
-- 워크트리 이력. 병합·삭제된 워크트리는 git 에 아무 자국이 없어(브랜치도 디렉터리도
-- 사라짐) 살아 있는 동안 본 것을 여기 적어 둔다. 병합 사실은 기준 브랜치 reflog 에서
-- 되짚어 채운다 — 그것도 지워지므로(기본 90일) 처음 본 때 해시까지 남긴다
CREATE TABLE IF NOT EXISTS worktrees(
    path TEXT PRIMARY KEY,
    repo TEXT NOT NULL,
    branch TEXT NOT NULL,
    created_at TEXT NOT NULL,
    merged_at TEXT,
    merge_hash TEXT,
    merge_from TEXT,
    deleted_at TEXT
);
-- 방치된 doing 판정 기록. 상태 변경은 todos 에, 판정 자체는 여기 남긴다 — keep 으로 본
-- 할일을 매일 다시 묻지 않으려면 마지막 판정 시각이 필요하고, 틀린 판정을 되짚으려면
-- 사유가 필요하다
CREATE TABLE IF NOT EXISTS stale_judgments(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    todo_id INTEGER NOT NULL REFERENCES todos(id),
    judged_at TEXT NOT NULL,
    verdict TEXT NOT NULL,
    confidence REAL,
    reason TEXT,
    applied INTEGER NOT NULL DEFAULT 0
);
-- 할일 연관성 판정 기록. 같은 할일을 두 번 묻지 않고, 틀린 연결을 되짚을 사유를 남긴다
CREATE TABLE IF NOT EXISTS link_judgments(
    todo_id INTEGER PRIMARY KEY REFERENCES todos(id),
    judged_at TEXT NOT NULL,
    verdict TEXT NOT NULL
);
-- 할일 관계 그래프(속성 그래프). 노드는 (종류, id) 쌍이다 — todo 는 todos.id, session 은
-- sessions.claude_session_id, context 는 graph_nodes.id, doc 은 graph_nodes.ref('jira:PFD-6350').
-- 그래프 DB 로 옮길 때는 graph_nodes·todos·sessions 를 노드로, graph_edges 뷰를 관계로 그대로 내보낸다
CREATE TABLE IF NOT EXISTS graph_nodes(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,
    ref TEXT,
    title TEXT NOT NULL,
    url TEXT,
    note TEXT,
    workspace_id INTEGER REFERENCES workspaces(id),
    created_by TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(kind, ref)
);
-- 관계 하나 = 행 하나. basis 는 상위 연결의 기준(constants.PARENT_BASES), evidence 는 근거 문장.
-- state 가 rejected 인 행은 지우지 않는다 — 자동 제안이 같은 연결을 되살리지 않게 막는 기록이다
CREATE TABLE IF NOT EXISTS edges(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    src_kind TEXT NOT NULL,
    src_id TEXT NOT NULL,
    dst_kind TEXT NOT NULL,
    dst_id TEXT NOT NULL,
    relation TEXT NOT NULL,
    basis TEXT,
    evidence TEXT,
    state TEXT NOT NULL DEFAULT 'confirmed',
    created_by TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(src_kind, src_id, dst_kind, dst_id, relation)
);
CREATE INDEX IF NOT EXISTS edges_by_dst ON edges(dst_kind, dst_id, relation);
CREATE INDEX IF NOT EXISTS edges_by_src ON edges(src_kind, src_id, relation);
-- 진행 지도: 할일 → 단계 → 세부 할일 → 수행. 상태·진행률·열은 저장하지 않고 계산
CREATE TABLE IF NOT EXISTS stage_categories(
    code TEXT PRIMARY KEY,
    name TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS todo_stages(
    id INTEGER PRIMARY KEY,
    todo_id INTEGER NOT NULL REFERENCES todos(id) ON DELETE CASCADE,
    category_code TEXT NOT NULL REFERENCES stage_categories(code),
    title TEXT NOT NULL,
    seq INTEGER NOT NULL,
    is_record INTEGER NOT NULL DEFAULT 0 CHECK(is_record IN (0,1)), -- 이전 기록 단계, 지도·진행률 제외
    created_at TEXT NOT NULL,
    UNIQUE(todo_id, seq)
);
CREATE TABLE IF NOT EXISTS stage_items(
    id INTEGER PRIMARY KEY,
    stage_id INTEGER NOT NULL REFERENCES todo_stages(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    seq INTEGER NOT NULL,
    target_count INTEGER CHECK(target_count IS NULL OR target_count > 0),
    skip_reason TEXT,
    created_at TEXT NOT NULL,
    worker TEXT CHECK(worker IS NULL OR worker = 'session'), -- session: planner 가 별도 세션으로 띄움
    wait_check TEXT, -- 조건 대기 항목의 확인 방법. planner 가 확인해 done
    UNIQUE(stage_id, seq)
);
CREATE TABLE IF NOT EXISTS item_dependencies(
    item_id INTEGER NOT NULL REFERENCES stage_items(id) ON DELETE CASCADE,
    after_item_id INTEGER NOT NULL REFERENCES stage_items(id) ON DELETE CASCADE,
    PRIMARY KEY(item_id, after_item_id),
    CHECK(item_id <> after_item_id)
);
CREATE TRIGGER IF NOT EXISTS item_dependencies_same_todo
BEFORE INSERT ON item_dependencies
WHEN (SELECT s.todo_id FROM stage_items i JOIN todo_stages s ON s.id = i.stage_id WHERE i.id = NEW.item_id)
  IS NOT (SELECT s.todo_id FROM stage_items i JOIN todo_stages s ON s.id = i.stage_id WHERE i.id = NEW.after_item_id)
BEGIN
    SELECT RAISE(ABORT, 'dependency across todos');
END;
CREATE TABLE IF NOT EXISTS stage_item_runs(
    id INTEGER PRIMARY KEY,
    item_id INTEGER NOT NULL REFERENCES stage_items(id) ON DELETE CASCADE,
    purpose TEXT NOT NULL DEFAULT 'primary' CHECK(purpose IN ('primary','cross_check','retry')),
    status TEXT NOT NULL DEFAULT 'planned'
        CHECK(status IN ('planned','running','done','failed','cancelled')),
    executor TEXT CHECK(executor IN ('session','subagent','external')), -- planned 에서만 NULL(미정)
    provider TEXT,
    model TEXT,
    session_id INTEGER REFERENCES sessions(id),
    agent_ref TEXT,
    cwd TEXT,
    result TEXT,
    fail_reason TEXT,
    done_count INTEGER CHECK(done_count IS NULL OR done_count >= 0),
    version INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    started_at TEXT,
    completed_at TEXT,
    CHECK(status <> 'failed' OR fail_reason IS NOT NULL),
    CHECK((status IN ('done','failed','cancelled')) = (completed_at IS NOT NULL)),
    CHECK(status = 'planned' OR started_at IS NOT NULL),
    CHECK(status = 'planned' OR executor IS NOT NULL),
    CHECK(executor IS NULL OR executor <> 'subagent' OR agent_ref IS NOT NULL)
);
CREATE UNIQUE INDEX IF NOT EXISTS one_running_primary
    ON stage_item_runs(item_id, purpose) WHERE status = 'running';
CREATE INDEX IF NOT EXISTS stage_item_runs_by_session ON stage_item_runs(session_id);
CREATE TABLE IF NOT EXISTS todo_asks(
    id INTEGER PRIMARY KEY,
    todo_id INTEGER NOT NULL REFERENCES todos(id) ON DELETE CASCADE,
    item_id INTEGER REFERENCES stage_items(id) ON DELETE SET NULL, -- 세부 할일에 걸렸을 때만
    run_id INTEGER REFERENCES stage_item_runs(id), -- 답을 돌려보낼 수행
    session_id TEXT, -- 물은 세션(claude_session_id), 답을 돌려보낼 곳
    kind TEXT NOT NULL CHECK(kind IN ('decision','confirm','action')),
    question TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'open' CHECK(status IN ('open','answered','cancelled')),
    prev_status TEXT, -- 질문 열기 전 할일 status, 닫으면 돌아갈 값
    answer_option_id INTEGER REFERENCES ask_options(id),
    answer TEXT,
    answered_via TEXT,
    answered_at TEXT,
    delivered_at TEXT,
    version INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    CHECK(status <> 'answered' OR answered_at IS NOT NULL)
);
DROP INDEX IF EXISTS todo_asks_one_open;
CREATE INDEX IF NOT EXISTS todo_asks_by_item ON todo_asks(item_id);
CREATE TABLE IF NOT EXISTS ask_options(
    id INTEGER PRIMARY KEY,
    ask_id INTEGER NOT NULL REFERENCES todo_asks(id) ON DELETE CASCADE,
    seq INTEGER NOT NULL,
    label TEXT NOT NULL,
    detail TEXT,
    recommended INTEGER NOT NULL DEFAULT 0 CHECK(recommended IN (0,1)),
    UNIQUE(ask_id, seq)
);
-- 매니저 spawn 이 띄운 세션이 어디서 왔는지. 띄우는 순간에는 그 세션의 할일이 아직 없을 수 있어
-- 출처만 적어 두고, 세션이 할일을 잡으면(link_todo) 출처 세션의 할일을 상위 제안으로 잇는다
CREATE TABLE IF NOT EXISTS session_origins(
    claude_session_id TEXT PRIMARY KEY,
    origin_session_id TEXT,
    manager_task_id INTEGER,
    title TEXT,
    created_at TEXT NOT NULL
);
-- 세션 결과물 수집이 transcript 를 어디까지 읽었는지. 훅은 턴마다 새로 붙은 꼬리만 읽는다 —
-- 수십 MB transcript 를 매 턴 처음부터 읽으면 훅 시간 제한을 넘는다. 서브에이전트 transcript 도
-- 파일마다 한 행이고 결과는 부모 세션(claude_session_id) 몫이다
CREATE TABLE IF NOT EXISTS transcript_scans(
    path TEXT PRIMARY KEY,
    claude_session_id TEXT NOT NULL,
    offset INTEGER NOT NULL DEFAULT 0,
    scanned_at TEXT NOT NULL
);
"""
# 세션 ↔ 할일 연결. 수행 행에서 계산, 세션·할일별 최초 시각
SESSION_TODOS_VIEW = """
CREATE VIEW IF NOT EXISTS session_todos AS
    SELECT r.session_id AS session_id, s.todo_id AS todo_id, MIN(r.created_at) AS created_at
    FROM stage_item_runs r
    JOIN stage_items i ON i.id = r.item_id
    JOIN todo_stages s ON s.id = i.stage_id
    WHERE r.session_id IS NOT NULL
    GROUP BY r.session_id, s.todo_id
"""
# 관계 그래프 = edges + 수행(session_todos). 그래프 DB 로 옮길 때 관계로 그대로 내보냄
GRAPH_EDGES_VIEW = """
CREATE VIEW IF NOT EXISTS graph_edges AS
    SELECT id, src_kind, src_id, dst_kind, dst_id, relation, basis, evidence, state,
           created_by, created_at, updated_at
    FROM edges
    UNION ALL
    SELECT NULL, 'session', s.claude_session_id, 'todo', CAST(st.todo_id AS TEXT), 'performs',
           NULL, NULL, 'confirmed', 'session', st.created_at, st.created_at
    FROM session_todos st JOIN sessions s ON s.id = st.session_id
"""
SCHEMA += SESSION_TODOS_VIEW + ";" + GRAPH_EDGES_VIEW + ";"

PROGRESS_FLAG = "progress_tables"
LEGACY_STEP_ROLE = "step"
LEGACY_ASK_ROLE = "ask"  # 옛 질문 봉투 행
LEGACY_ASK_TABLE = "item_asks"
LEGACY_TODO_COLUMNS = (
    "mgr_steps", "step_by", "step_result", "step_unblock",
    "mgr_status", "mgr_kind", "mgr_next_step", "mgr_ask_id",
    "mgr_detail", "mgr_options", "mgr_recommend",
    "mgr_answer", "mgr_answered_at", "mgr_answer_choice", "mgr_answer_feedback", "mgr_answer_via",
    "mgr_delivered_at", "mgr_delivery", "mgr_delivery_at",
)
LEGACY_TEXT_COLUMNS = ("mgr_detail", "note", "mgr_next_step")  # 이관 직전 덤프
# 봉투 → 질문 받은 할일, 비었을 때만(전한 시각은 늦은 쪽)
ENVELOPE_CARRY = (
    "mgr_open_target", "mgr_reason", "mgr_handoff", "mgr_notified_at", "mgr_after_ids", "mgr_blocked",
    "mgr_await_screen", "mgr_await_until", "mgr_remind_at", "mgr_hold_until", "mgr_hold_session", "mgr_snooze_until",
)
LEGACY_TRIGGERS = ("manager_ask_sync", "manager_ask_delete")
AFTER_COLUMN = "mgr_after_ids"  # 옛 선행 할일 칸
PREREQ_SOURCE = "prereq"  # 옛 '조건 확인' 할일의 출처
PREREQ_TITLE_SUFFIX = " 확인"
BLOCKED_EXTERNAL = "external"  # 외부 조건 대기
CONDITION_PREFIX = "[조건]"
CHECK_CLOSED_REASON = "외부 조건을 원래 할일의 blocked=external 로 옮김"


def now():
    """ISO8601 UTC 초 단위"""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def palette_color(sort_order):
    """라벨 기본 색. 팔레트를 다 쓰면 처음으로 돌아감"""
    return LABEL_PALETTE[(sort_order - 1) % len(LABEL_PALETTE)]


def clean_color(color):
    """#rrggbb 만 통과"""
    cleaned = (color or "").strip()
    if not re.match(COLOR_PATTERN, cleaned):
        raise Validation("색은 #rrggbb 형식으로 입력해 주세요")
    return cleaned.lower()


def resolve_path(path=None):
    """인자 > 환경변수 > 기본 경로 순"""
    return path or os.environ.get(DB_PATH_ENV) or DEFAULT_DB_PATH


# 관문 대상 = 행을 돌려주는 문장만. 쓰기는 행 없음, 관문 쥔 채 다른 프로세스 쓰기 잠금 대기 시 읽기까지 막힘
_ROW_STATEMENTS = ("SELECT", "WITH", "PRAGMA", "VALUES", "EXPLAIN")
# 프로세스 전역 읽기 관문
# sqlite3 는 행마다 GIL 을 놓았다 다시 잡음 → 요청 스레드 여럿이 동시에 많은 행을 읽으면 행마다 스레드 전환
# 5스레드 1,471행 읽기 4ms → 1.7초(WSL 실측), 한 스레드씩 다 꺼내면 0.02초
_READ_GATE = threading.Lock()


class GatedCursor(sqlite3.Cursor):
    """행 돌려주는 문장은 관문 안에서 실행 + 전부 꺼내 둠, 이후 순회·fetch 는 꺼내 둔 목록에서"""

    _rows = None

    def execute(self, sql, *args):
        if not _returns_rows(sql):
            self._rows = None
            return super().execute(sql, *args)
        with _READ_GATE:
            super().execute(sql, *args)
            self._rows = iter(super().fetchall())
        return self

    def __iter__(self):
        return self

    def __next__(self):
        if self._rows is None:
            return super().__next__()
        return next(self._rows)

    def fetchone(self):
        if self._rows is None:
            return super().fetchone()
        return next(self._rows, None)

    def fetchmany(self, size=None):
        count = self.arraysize if size is None else size
        if self._rows is None:
            return super().fetchmany(count)
        return [row for _, row in zip(range(count), self._rows)]

    def fetchall(self):
        if self._rows is None:
            return super().fetchall()
        return list(self._rows)


class GatedConnection(sqlite3.Connection):
    """cursor()·execute() 모두 GatedCursor — C 구현 execute 는 오버라이드한 cursor() 를 안 거침"""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.done_changed = set()  # 이 연결에서 done 이 되거나 done 에서 풀린 할일 id (session_name.sync_changed 가 비움)

    def cursor(self, factory=GatedCursor):
        return super().cursor(factory)

    def execute(self, sql, *args):
        return self.cursor().execute(sql, *args)


def _returns_rows(sql):
    head = sql.lstrip().split(None, 1)
    return bool(head) and head[0].upper() in _ROW_STATEMENTS


def read_only(path):
    """다른 DB(매니저 DB) 읽기 전용 연결, 같은 읽기 관문 사용"""
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True, factory=GatedConnection)
    con.row_factory = sqlite3.Row
    return con


# DB 파일 (장치, inode) → 이전을 끝낸 시점의 schema_version
# 요청마다 이전을 돌리면 동시 요청이 같은 ALTER 를 겹쳐 실행 → duplicate column 예외 → 응답 없이 연결 끊김
# schema_version 도 비교 → 파일 교체(inode 재사용)·다른 프로세스의 스키마 변경 시에만 다시 이전
_MIGRATED = {}
_MIGRATE_LOCK = threading.Lock()
_MIGRATE_SYNC = "NORMAL"
_DEFAULT_SYNC = "FULL"


def connect(path=None):
    """스키마 초기화와 시드까지 끝낸 연결 반환, 스키마 이전은 스키마가 바뀐 경우에만 잠금 안에서"""
    resolved = resolve_path(path)
    parent = os.path.dirname(resolved)
    if parent:
        os.makedirs(parent, exist_ok=True)
    con = sqlite3.connect(resolved, factory=GatedConnection)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys=ON")
    con.execute("PRAGMA journal_mode=WAL")
    con.execute(f"PRAGMA busy_timeout={BUSY_TIMEOUT_MS}")
    stat = os.stat(resolved)
    key = (stat.st_dev, stat.st_ino)
    if _MIGRATED.get(key) != _schema_version(con):
        with _MIGRATE_LOCK:
            if _MIGRATED.get(key) != _schema_version(con):
                _migrate_with_relaxed_sync(con)
                _MIGRATED[key] = _schema_version(con)
    # 매니저(다른 프로세스)가 옛 값을 계속 넣을 수 있음 → 매 연결 확인
    _normalize_step_basis(con)
    return con


def _migrate_with_relaxed_sync(con):
    """이전 동안만 synchronous=NORMAL — ALTER 문마다 따로 커밋 → 커밋마다 fsync, 새 DB 0.6초 → 0.08초
    WAL + NORMAL 은 손상 없음(전원 차단 시 마지막 커밋만 잃음), 끝나면 기본 FULL 복귀"""
    con.execute(f"PRAGMA synchronous={_MIGRATE_SYNC}")
    try:
        _migrate(con)
    finally:
        con.execute(f"PRAGMA synchronous={_DEFAULT_SYNC}")


def _schema_version(con):
    return con.execute("PRAGMA schema_version").fetchone()[0]


def _migrate(con):
    con.executescript(SCHEMA)
    con.commit()
    _add_manager_columns(con)
    _add_precondition_columns(con)
    _drop_autorun(con)
    _add_usage_account_column(con)
    _add_workspace_cwd_column(con)
    _add_todo_cwd_column(con)
    _add_todo_priority_column(con)
    _add_todo_parent_column(con)
    from app import ranking, tracking
    from app.planner import requests as planner_requests
    from app.progress import notes as planner_notes
    ranking.migrate(con)
    tracking.migrate(con)
    planner_notes.migrate(con)
    planner_requests.migrate(con)
    _rename_paused_status(con)
    _drop_session_workspace_column(con)
    _drop_subtasks_table(con)
    _migrate_parent_edges(con)
    _drop_categories_cutover(con)
    _seed_stage_categories(con)
    _progress_cutover(con)
    _status_asks_cutover(con)
    _after_cutover(con)
    _add_manager_task_columns(con)
    _add_stage_item_planner_columns(con)


@contextmanager
def transaction(con):
    """실패 시 롤백. 짧게 유지. 첫 문장 전에 BEGIN — 안쪽 progress.write 가 따로 커밋하지 않게"""
    if not con.in_transaction:
        con.execute("BEGIN")
    try:
        yield con
        con.commit()
    except Exception:
        con.rollback()
        raise


def meta_get(con, key):
    """내부 플래그. 없으면 None"""
    row = con.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    return row["value"] if row else None


def meta_set(con, key, value=None):
    """내부 플래그. 값을 안 주면 기록 시각을 값으로 쓴다 (플래그 용도)"""
    con.execute(
        "INSERT INTO meta(key, value) VALUES(?,?)"
        " ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, value if value is not None else now()),
    )
    con.commit()


def _seed_stage_categories(con):
    """진행 지도 단계 카테고리. 고정 목록이라 매번 빠진 것만 채움"""
    con.executemany("INSERT OR IGNORE INTO stage_categories(code, name) VALUES(?,?)", STAGE_CATEGORIES)
    con.commit()


def _progress_cutover(con):
    """session_todos 테이블 → 수행 행 VIEW. 옛 테이블이 있으면 백업 후 한 트랜잭션으로, 한 번만"""
    if meta_get(con, PROGRESS_FLAG):
        return
    if _is_legacy_links(con):
        _backup(con, "progress")
    from app.progress import record_past_run, write

    with write(con):
        if meta_get(con, PROGRESS_FLAG):
            return
        if _is_legacy_links(con):
            _move_links_to_runs(con, record_past_run)
        con.execute("INSERT OR REPLACE INTO meta(key, value) VALUES(?,?)", (PROGRESS_FLAG, now()))


def _status_asks_cutover(con):
    """옛 칸(mgr_status 등)·봉투 행·item_asks 가 남아 있으면 → status 하나와 todo_asks 로. 백업 → 덤프 → 잠금 → 옮기기 → 검증"""
    if not _has_legacy_asks(con):
        return
    con.commit()
    con.execute("PRAGMA foreign_keys=OFF")  # 테이블 재구성 중 ask_options 가 CASCADE 로 지워지지 않게
    try:
        con.execute("BEGIN IMMEDIATE")
        try:
            if _has_legacy_asks(con):
                backup = _backup(con, "status-asks")
                _dump_legacy_text(con, f"{backup}-legacy-text.json")
                counts = _move_status_asks(con)
                _verify_status_asks(con, counts)
            con.commit()
        except BaseException:
            con.rollback()
            raise
    finally:
        con.execute("PRAGMA foreign_keys=ON")


def _after_cutover(con):
    """선행 할일 칸(mgr_after_ids) → 외부 조건만 blocked=external·조건 맥락으로, 나머지는 칸과 함께 버림. 잠금 → 백업 → 덤프 → 옮기기.
    칸 값이 모두 비었으면 백업·덤프 없이 칸만 삭제"""
    if AFTER_COLUMN not in _todo_columns(con):
        return None
    con.commit()
    con.execute("BEGIN IMMEDIATE")
    try:
        counts = None
        if AFTER_COLUMN in _todo_columns(con) and not _has_after_values(con):
            _drop_after_column(con)
        elif AFTER_COLUMN in _todo_columns(con):
            backup = _backup(con, "after")
            _dump_after(con, f"{backup}-after-ids.json")
            counts = _move_after(con)
        con.commit()
        return counts
    except BaseException:
        con.rollback()
        raise


def _has_after_values(con):
    return bool(con.execute(f"SELECT 1 FROM todos WHERE COALESCE({AFTER_COLUMN}, '') <> '' LIMIT 1").fetchone())


def _drop_after_column(con):
    con.execute("DROP VIEW IF EXISTS manager_tasks")
    con.execute(f"ALTER TABLE todos DROP COLUMN {AFTER_COLUMN}")


def _dump_after(con, path):
    import json

    rows = [dict(row) for row in con.execute(
        f"SELECT id, title, status, {AFTER_COLUMN} FROM todos WHERE COALESCE({AFTER_COLUMN}, '') <> '' ORDER BY id")]
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(rows, handle, ensure_ascii=False, indent=1)


def _move_after(con):
    """→ {"open": 선행이 걸린 열린 할일 수, "external": blocked=external 로 옮긴 수, "closed": 닫은 조건 확인 할일 수(열린 채 남은 것 포함)}. 트랜잭션은 부르는 쪽"""
    stamp = now()
    rows = con.execute(
        f"SELECT id, {AFTER_COLUMN} AS after_ids, mgr_blocked FROM todos"
        f" WHERE COALESCE({AFTER_COLUMN}, '') <> '' AND status NOT IN ('done', 'invalid')"
    ).fetchall()
    moved, checks = 0, set()
    for row in rows:
        ids = [int(part) for part in row["after_ids"].split(",") if part.strip().isdigit()]
        conds = []
        for check in ids:
            found = con.execute(
                "SELECT id, title FROM todos WHERE id=? AND mgr_source=? AND mgr_source_ref=?"
                " AND status NOT IN ('done', 'invalid')",
                (check, PREREQ_SOURCE, f"task:{row['id']}"),
            ).fetchone()
            if found:
                conds.append(found["title"].removesuffix(PREREQ_TITLE_SUFFIX).strip() or found["title"])
                checks.add(found["id"])
        if not conds:
            continue
        moved += 1
        if not row["mgr_blocked"]:
            con.execute("UPDATE todos SET mgr_blocked=? WHERE id=?", (BLOCKED_EXTERNAL, row["id"]))
        for cond in conds:
            con.execute(
                "INSERT INTO todo_contexts(todo_id, body, source, created_at) VALUES (?, ?, 'manager', ?)",
                (row["id"], f"{CONDITION_PREFIX} {cond}", stamp),
            )
    checks |= {row["id"] for row in con.execute(
        "SELECT id FROM todos WHERE mgr_source=? AND status NOT IN ('done', 'invalid')", (PREREQ_SOURCE,))}
    for check in checks:
        con.execute("UPDATE todo_asks SET status='cancelled' WHERE todo_id=? AND status='open'", (check,))
        con.execute(
            "UPDATE todos SET status='invalid', mgr_reason=?, updated_at=? WHERE id=?",
            (CHECK_CLOSED_REASON, stamp, check),
        )
    _drop_after_column(con)
    return {"open": len(rows), "external": moved, "closed": len(checks)}


def _todo_columns(con):
    return {row["name"] for row in con.execute("PRAGMA table_info(todos)")}


def _has_table(con, name):
    return bool(con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone())


def _has_legacy_asks(con):
    columns = _todo_columns(con)
    if columns & set(LEGACY_TODO_COLUMNS) or _has_table(con, LEGACY_ASK_TABLE):
        return True
    return "role" in columns and bool(con.execute(
        "SELECT 1 FROM todos WHERE role IN (?,?) LIMIT 1", (LEGACY_ASK_ROLE, LEGACY_STEP_ROLE)).fetchone())


def _dump_legacy_text(con, path):
    """버리는 옛 글(mgr_detail·note·mgr_next_step)과 봉투 행의 옮기는 칸 → JSON 파일"""
    import json

    present = _todo_columns(con)
    columns = [c for c in LEGACY_TEXT_COLUMNS + ENVELOPE_CARRY if c in present]
    rows = []
    if columns:
        filled = " OR ".join(f"COALESCE({c}, '') <> ''" for c in columns if c in LEGACY_TEXT_COLUMNS)
        if "role" in present:
            filled = f"({filled or '0'}) OR role = '{LEGACY_ASK_ROLE}'"
        role = ", role, parent_id" if "role" in present else ""
        rows = [dict(row) for row in con.execute(
            f"SELECT id, title, status{role}, {', '.join(columns)} FROM todos WHERE {filled or '0'} ORDER BY id")]
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(rows, handle, ensure_ascii=False, indent=1)


def _move_status_asks(con):
    """옮긴 건수 → {"asks": todo_asks 행 수 기대값}. 트랜잭션은 부르는 쪽"""
    columns = _todo_columns(con)
    for name in LEGACY_TRIGGERS:
        con.execute(f"DROP TRIGGER IF EXISTS {name}")
    con.execute("DROP VIEW IF EXISTS manager_tasks")
    con.execute("DROP INDEX IF EXISTS todos_mgr_status")
    expected = con.execute("SELECT COUNT(*) FROM todo_asks").fetchone()[0]
    con.execute("UPDATE todos SET status=? WHERE status='review'", ("doing",))
    if {"mgr_status", "mgr_kind"} <= columns:
        _map_manager_status(con)
        expected += _direct_asks(con)
        expected += _step_asks(con)
    if _has_table(con, LEGACY_ASK_TABLE):
        expected += _copy_item_asks(con, "mgr_ask_id" in columns)
        con.execute(f"DROP TABLE {LEGACY_ASK_TABLE}")
    if "role" in columns:
        _drop_role_rows(con, LEGACY_ASK_ROLE)
        _drop_role_rows(con, LEGACY_STEP_ROLE)
    _point_options_at_todo_asks(con)
    con.execute(
        "UPDATE todo_asks SET prev_status=(SELECT status FROM todos WHERE id=todo_asks.todo_id)"
        " WHERE status='open' AND prev_status IS NULL"
    )
    con.execute(
        f"UPDATE todos SET status=(SELECT {PENDING_OF.format('a')} FROM todo_asks a WHERE a.todo_id=todos.id"
        " AND a.status='open') WHERE id IN (SELECT todo_id FROM todo_asks WHERE status='open')"
    )
    for column in _todo_columns(con) & set(LEGACY_TODO_COLUMNS):
        con.execute(f"ALTER TABLE todos DROP COLUMN {column}")
    return {"asks": expected}


PENDING_OF = "CASE {0}.kind WHEN 'decision' THEN 'pending_decision' ELSE 'pending_confirm' END"
_RUNNING = (
    "EXISTS (SELECT 1 FROM stage_item_runs r JOIN stage_items i ON i.id = r.item_id"
    " JOIN todo_stages s ON s.id = i.stage_id WHERE s.todo_id = todos.id AND r.status = 'running')"
)


def _map_manager_status(con):
    """mgr_status 가 있는 할일 → status. 열린 것은 진행 중 수행이 있으면 doing, 없으면 todo (질문은 뒤에서 pending_*)
    - 대시보드에서 이미 닫은 할일은 그대로 — 매니저 칸이 낡아 confirm·open 으로 남아 있어도 되살리지 않음"""
    stamp = now()
    con.execute(
        "UPDATE todos SET status=CASE WHEN status IN ('done','invalid') THEN status"
        " WHEN mgr_status IN ('done','invalid') THEN mgr_status"
        f" WHEN {_RUNNING} THEN 'doing' ELSE 'todo' END,"
        " completed_at=CASE WHEN status IN ('done','invalid') THEN completed_at"
        " WHEN mgr_status IN ('done','invalid') THEN COALESCE(completed_at, ?) END"
        " WHERE mgr_kind IS NOT NULL AND mgr_status IS NOT NULL AND COALESCE(role, '') NOT IN (?,?)",
        (stamp, LEGACY_ASK_ROLE, LEGACY_STEP_ROLE),
    )


def _direct_asks(con):
    """할일에 직접 걸린 열린 결정·확인·사용자 직접 할 일 → todo_asks(mgr_detail·mgr_options). 옮긴 수
    - 사용자 직접 할 일: 열린 action 중 막힘·화면 조치가 있거나 맡은 세션이 없는 것"""
    rows = con.execute(
        "SELECT * FROM todos WHERE COALESCE(role, '') NOT IN (?,?) AND status NOT IN ('done','invalid')"
        " AND (mgr_status='confirm' OR (mgr_status='open'"
        " AND (mgr_kind='decision' OR mgr_blocked IS NOT NULL OR mgr_await_screen IS NOT NULL OR mgr_session_id IS NULL)))"
        " ORDER BY id",
        (LEGACY_ASK_ROLE, LEGACY_STEP_ROLE),
    ).fetchall()
    for row in rows:
        kind = row["mgr_kind"] if row["mgr_status"] == "open" else "confirm"
        question = row["mgr_detail"] or row["mgr_title"] or row["title"]
        # 매니저 할일 자체의 질문(결정·직접 할 일·완료 보고 확인) → 답하면 끝남, 매니저가 새로 열 때도 after="done"
        # 단계 행에서 올라온 질문(_step_asks)은 상위 할일 진행 중 확인이라 그대로
        _insert_legacy_ask(con, row["id"], kind, question, row, session_id=row["mgr_session_id"], prev_status="done")
    return len(rows)


def _local_to_utc(stamp):
    """매니저 시각(로컬, 초) → 대시보드 시각(UTC ISO). 못 읽으면 None"""
    try:
        return datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%S").astimezone(timezone.utc).isoformat(timespec="seconds")
    except (TypeError, ValueError):
        return None


def _asked_at(row, fallback):
    """옮기는 질문의 created_at — 그 행의 mgr_updated_at(전한 뒤 바뀐 것으로 보이지 않게), 없으면 fallback"""
    keys = row.keys()
    return (_local_to_utc(row["mgr_updated_at"]) if "mgr_updated_at" in keys else None) or fallback


def _carry_envelope(con, src_id, dst_id):
    """봉투·단계 행의 알림 칸 → 질문을 받은 할일, 그쪽이 비었을 때만"""
    if src_id is None or src_id == dst_id:
        return
    columns = [c for c in ENVELOPE_CARRY if c in _todo_columns(con)]
    if columns:
        sets = ", ".join(
            f"{c}=NULLIF(MAX(COALESCE({c}, ''), COALESCE((SELECT {c} FROM todos WHERE id=?), '')), '')" if c == "mgr_notified_at"
            else f"{c}=COALESCE(NULLIF({c}, ''), (SELECT {c} FROM todos WHERE id=?))" for c in columns)
        con.execute(f"UPDATE todos SET {sets} WHERE id=?", (*[src_id] * len(columns), dst_id))


def _step_asks(con):
    """옛 단계 행의 열린 결정·확인 → 상위 할일 질문(결정·확인 단계 항목). 상위에 열린 질문이 있으면 단계 행을 하위 할일로. 옮긴 수"""
    from app.progress.manager_asks import question_item

    rows = con.execute(
        "SELECT * FROM todos WHERE role=? AND parent_id IS NOT NULL AND mgr_kind IS NOT NULL"
        " AND mgr_status IN ('open', 'confirm') ORDER BY id",
        (LEGACY_STEP_ROLE,),
    ).fetchall()
    for row in rows:
        question = row["mgr_title"] or row["title"]
        kind = "decision" if row["mgr_kind"] == "decision" and row["mgr_status"] == "open" else "confirm"
        if _closed(con, row["parent_id"]):
            _insert_legacy_ask(con, row["parent_id"], kind, question, row, session_id=row["mgr_session_id"],
                               status="cancelled")
            continue
        if _has_open_ask(con, row["parent_id"]):
            _spill(con, row["parent_id"], question, row["id"])
            _insert_legacy_ask(con, row["id"], kind, question, row, session_id=row["mgr_session_id"], prev_status="done")
            continue
        item = question_item(con, row["parent_id"], question)
        _insert_legacy_ask(con, row["parent_id"], kind, question, row, item_id=item, session_id=row["mgr_session_id"])
        _carry_envelope(con, row["id"], row["parent_id"])
    return len(rows)


def _insert_legacy_ask(con, todo_id, kind, question, row, item_id=None, session_id=None, prev_status=None,
                       status="open"):
    from app.progress.manager_asks import ask_options

    # 옛 item_asks id 는 그대로 옮기므로 그 뒤 번호부터
    taken = [f"SELECT MAX(id) FROM {table}" for table in ("todo_asks", LEGACY_ASK_TABLE) if _has_table(con, table)]
    ask_id = 1 + max(con.execute(sql).fetchone()[0] or 0 for sql in taken)
    con.execute(
        "INSERT INTO todo_asks(id, todo_id, item_id, session_id, kind, question, status, prev_status, created_at)"
        " VALUES(?,?,?,?,?,?,?,?,?)",
        (ask_id, todo_id, item_id, session_id, kind, question, status, prev_status, _asked_at(row, now())),
    )
    options = ask_options(row["mgr_options"], row["mgr_recommend"]) if kind == "decision" else []
    con.executemany(
        "INSERT INTO ask_options(ask_id, seq, label, detail, recommended) VALUES(?,?,?,?,?)",
        [(ask_id, seq, o["label"], o.get("detail"), int(o["recommended"])) for seq, o in enumerate(options, start=1)],
    )


def _copy_item_asks(con, has_envelopes):
    """item_asks → todo_asks, id 그대로. 할일에 열린 질문이 이미 있으면 봉투 행(없으면 새 행)을 하위 할일로 바꿔 그쪽에. 옮긴 수"""
    def envelope(column):
        if not has_envelopes:
            return "NULL"
        return f"(SELECT e.{column} FROM todos e WHERE e.mgr_ask_id = a.id ORDER BY e.id LIMIT 1)"

    rows = con.execute(
        f"SELECT a.*, s.todo_id, {envelope('id')} AS envelope_id, {envelope('mgr_session_id')} AS asker,"
        f" {envelope('mgr_detail')} AS body, {envelope('mgr_updated_at')} AS mgr_updated_at FROM {LEGACY_ASK_TABLE} a"
        " JOIN stage_items i ON i.id = a.item_id JOIN todo_stages s ON s.id = i.stage_id ORDER BY a.id"
    ).fetchall()
    for row in rows:
        todo_id, item_id, run_id, prev, status = row["todo_id"], row["item_id"], row["run_id"], None, row["status"]
        if status == "open" and _closed(con, todo_id):
            status = "cancelled"  # 끝낸 할일은 다시 열지 않음
        elif status == "open" and _has_open_ask(con, todo_id):
            todo_id, item_id, run_id, prev = _spill(con, todo_id, row["question"], row["envelope_id"]), None, None, "done"
        _carry_envelope(con, row["envelope_id"], todo_id)
        con.execute(
            "INSERT INTO todo_asks(id, todo_id, item_id, run_id, session_id, kind, question, status, prev_status,"
            " answer_option_id, answer, answered_via, answered_at, delivered_at, version, created_at)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (row["id"], todo_id, item_id, run_id, row["asker"], row["kind"],
             "\n\n".join(dict.fromkeys(text for text in (row["question"], row["body"]) if text)), status, prev,
             row["answer_option_id"], row["answer_text"], row["answered_via"], row["answered_at"], row["delivered_at"],
             row["version"], _asked_at(row, row["created_at"]) if status == "open" else row["created_at"]),
        )
    return len(rows)


def _closed(con, todo_id):
    return bool(con.execute("SELECT 1 FROM todos WHERE id=? AND status IN ('done','invalid')", (todo_id,)).fetchone())


def _has_open_ask(con, todo_id):
    return bool(con.execute("SELECT 1 FROM todo_asks WHERE todo_id=? AND status='open'", (todo_id,)).fetchone())


def _spill(con, parent_id, title, row_id=None):
    """열린 질문을 하나 더 둘 하위 할일 → id. 질문이 닫히면 done"""
    from app.progress.manager_asks import child_todo

    return child_todo(con, parent_id, title, row_id)


def _point_options_at_todo_asks(con):
    """ask_options 가 옛 item_asks 를 가리키면 todo_asks 를 가리키게 다시 만듦"""
    sql = con.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='ask_options'").fetchone()[0]
    if LEGACY_ASK_TABLE not in sql:
        return
    con.execute(sql.replace("CREATE TABLE ask_options", "CREATE TABLE ask_options_new").replace(LEGACY_ASK_TABLE, "todo_asks"))
    con.execute("INSERT INTO ask_options_new SELECT * FROM ask_options")
    con.execute("DROP TABLE ask_options")
    con.execute("ALTER TABLE ask_options_new RENAME TO ask_options")


def _verify_status_asks(con, counts):
    """옮긴 뒤 규칙 확인 — 어긋나면 예외(롤백)"""
    problems = []
    found = con.execute("SELECT COUNT(*) FROM todo_asks").fetchone()[0]
    if found != counts["asks"]:
        problems.append(f"질문 수 {found} ≠ {counts['asks']}")
    mismatch = con.execute(
        "SELECT COUNT(*) FROM todos t WHERE (t.status LIKE 'pending_%') <> EXISTS"
        f" (SELECT 1 FROM todo_asks a WHERE a.todo_id = t.id AND a.status = 'open' AND t.status = {PENDING_OF.format('a')})"
    ).fetchone()[0]
    if mismatch:
        problems.append(f"열린 질문과 status 가 어긋난 할일 {mismatch}건")
    bad = con.execute(
        "SELECT COUNT(*) FROM todos WHERE status NOT IN ('todo','doing','pending_decision','pending_confirm','done','invalid')"
    ).fetchone()[0]
    if bad:
        problems.append(f"모르는 status {bad}건")
    for table in ("todo_asks", "ask_options"):
        if con.execute(f"PRAGMA foreign_key_check({table})").fetchall():
            problems.append(f"{table} 참조 깨짐")
    left = _todo_columns(con) & set(LEGACY_TODO_COLUMNS)
    if left or _has_table(con, LEGACY_ASK_TABLE):
        problems.append(f"옛 칸·테이블 남음: {sorted(left)}")
    if problems:
        raise RuntimeError("status·todo_asks 이관 검증 실패: " + "; ".join(problems))


def _drop_role_rows(con, role):
    """봉투·단계 행 삭제. 진행 지도·결과·질문은 상위 할일로, 그 밖 참조는 함께 삭제
    - 단계 행 아래 단계 행 → 질문이 지워질 상위 단계 행에 걸림, 이관 중 FK 꺼짐 → CASCADE 없이 고아로 남음"""
    ids = [r["id"] for r in con.execute("SELECT id FROM todos WHERE role=?", (role,)).fetchall()]
    for step_id in ids:
        # 앞서 지운 상위 단계 행 → parent_id 가 바뀌었을 수 있음, 매번 다시 읽음
        row = con.execute("SELECT id, parent_id FROM todos WHERE id=?", (step_id,)).fetchone()
        _move_to_parent(con, row["id"], row["parent_id"])
        if row["parent_id"] is None:
            con.execute("DELETE FROM ask_options WHERE ask_id IN (SELECT id FROM todo_asks WHERE todo_id=?)", (row["id"],))
            con.execute("DELETE FROM todo_asks WHERE todo_id=?", (row["id"],))
        else:
            con.execute("UPDATE todo_asks SET todo_id=? WHERE todo_id=?", (row["parent_id"], row["id"]))
        con.execute("UPDATE todos SET parent_id=? WHERE parent_id=?", (row["parent_id"], row["id"]))
        for table in ("todo_labels", "stale_judgments", "link_judgments", "todo_contexts", "todo_rankings"):
            if _has_table(con, table):
                con.execute(f"DELETE FROM {table} WHERE todo_id=?", (row["id"],))
        con.execute("DELETE FROM todos WHERE id=?", (row["id"],))


def _move_to_parent(con, step_id, parent_id):
    """단계 행의 연결선 삭제, 단계(진행 지도)·옛 결과 테이블 행은 상위 할일 뒤로"""
    con.execute(
        "DELETE FROM edges WHERE (src_kind='todo' AND src_id=?) OR (dst_kind='todo' AND dst_id=?)",
        (str(step_id), str(step_id)),
    )
    if parent_id is None:
        return
    for stage in con.execute("SELECT id FROM todo_stages WHERE todo_id=? ORDER BY seq", (step_id,)).fetchall():
        con.execute(
            "UPDATE todo_stages SET todo_id=?, seq=(SELECT COALESCE(MAX(seq), 0) + 1 FROM todo_stages WHERE todo_id=?)"
            " WHERE id=?",
            (parent_id, parent_id, stage["id"]),
        )
    if con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='results'").fetchone():
        con.execute("UPDATE results SET todo_id=? WHERE todo_id=?", (parent_id, step_id))


def _is_legacy_links(con):
    row = con.execute("SELECT type FROM sqlite_master WHERE name='session_todos'").fetchone()
    return bool(row) and row["type"] == "table"


def _backup(con, label):
    """DB 파일 옆 <db>.bak-<label>-<YYYYMMDDHHMMSS> → 그 경로. 따로 연 연결로 커밋된 상태를 복사"""
    path = con.execute("PRAGMA database_list").fetchone()["file"]
    stamp = datetime.now().strftime("%Y%m%d%H%M%S")
    backup = f"{path}.bak-{label}-{stamp}"
    source, target = sqlite3.connect(path), sqlite3.connect(backup)
    try:
        source.backup(target)
    finally:
        source.close()
        target.close()
    return backup


def _move_links_to_runs(con, record_past_run):
    """연결마다 이전 기록 항목의 done 수행, 그 뒤 테이블을 VIEW 로 교체. 트랜잭션은 부르는 쪽"""
    links = con.execute("SELECT session_id, todo_id, created_at FROM session_todos ORDER BY created_at").fetchall()
    for link in links:
        record_past_run(con, link["session_id"], link["todo_id"], at=link["created_at"])
    con.execute("DROP VIEW IF EXISTS graph_edges")
    con.execute("DROP TABLE session_todos")
    con.execute(SESSION_TODOS_VIEW)
    con.execute(GRAPH_EDGES_VIEW)


# 할일 분류·구글 태스크 동기화 제거 — 옛 테이블·칸·meta 키
DROPPED_TABLES = ("categories", "gtasks_state")
DROPPED_COLUMNS = ("category_id", "google_task_id")
DROPPED_META = ("categories_seeded", "gtasks_seen_ids")
MANAGER_VIEW = "manager_tasks"  # 옛 정의는 버림, _add_manager_task_columns 가 다시 만듦


def _drop_categories_cutover(con):
    """분류 테이블·칸이 남아 있으면 → 걷어냄. 백업 → FK 끔 → 칸 가진 테이블 재생성 → 테이블·meta 삭제 → 검증, 한 트랜잭션
    - SQLite 는 FK 걸린 칸을 DROP COLUMN 못 함 → 테이블 재생성"""
    if not _has_categories(con):
        return
    con.commit()
    con.execute("PRAGMA foreign_keys=OFF")  # 재생성 중 DROP TABLE 이 CASCADE 로 다른 행을 지우지 않게
    try:
        con.execute("BEGIN IMMEDIATE")
        try:
            if _has_categories(con):
                _backup(con, "drop-categories")
                before = _fk_violations(con)
                _drop_categories(con)
                _verify_drop_categories(con, before)
            con.commit()
        except BaseException:
            con.rollback()
            raise
    finally:
        con.execute("PRAGMA foreign_keys=ON")


def _has_categories(con):
    return any(_has_table(con, name) for name in DROPPED_TABLES) or bool(_tables_with_dropped_columns(con))


def _tables_with_dropped_columns(con):
    tables = [row["name"] for row in con.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
    return [name for name in tables if name not in DROPPED_TABLES and set(DROPPED_COLUMNS) & _columns(con, name)]


def _columns(con, table):
    return {row["name"] for row in con.execute(f"PRAGMA table_info({table})")}


def _drop_categories(con):
    """트랜잭션은 부르는 쪽. 뷰·트리거는 재생성 동안 내렸다가 그대로 다시 만듦"""
    views = con.execute(
        "SELECT name, sql FROM sqlite_master WHERE type='view' AND name<>?", (MANAGER_VIEW,)).fetchall()
    triggers = con.execute("SELECT name, sql FROM sqlite_master WHERE type='trigger'").fetchall()
    con.execute(f"DROP VIEW IF EXISTS {MANAGER_VIEW}")
    for row in views:
        con.execute(f"DROP VIEW {row['name']}")
    for row in triggers:
        con.execute(f"DROP TRIGGER {row['name']}")
    for table in _tables_with_dropped_columns(con):
        _rebuild_without(con, table, DROPPED_COLUMNS)
    for name in DROPPED_TABLES:
        con.execute(f"DROP TABLE IF EXISTS {name}")
    con.executemany("DELETE FROM meta WHERE key=?", [(key,) for key in DROPPED_META])
    for row in triggers:
        con.execute(row["sql"])
    for row in views:
        con.execute(row["sql"])


def _rebuild_without(con, table, dropped):
    """칸을 뺀 새 테이블 → 행 복사 → 옛 테이블 교체 → 순번·인덱스 복원(뺀 칸을 쓰던 인덱스는 버림)"""
    names = [row["name"] for row in con.execute(f"PRAGMA table_info({table})")]
    keep = [name for name in names if name not in dropped]
    sql = con.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone()["sql"]
    indexes = [row for row in con.execute(
        "SELECT name, sql FROM sqlite_master WHERE type='index' AND tbl_name=? AND sql IS NOT NULL", (table,))
        if not {info["name"] for info in con.execute(f"PRAGMA index_info({row['name']})")} & set(dropped)]
    seq = con.execute("SELECT seq FROM sqlite_sequence WHERE name=?", (table,)).fetchone() if _has_table(
        con, "sqlite_sequence") else None
    temp = f"{table}__rebuild"
    con.execute(_table_sql_without(sql, temp, dropped))
    made = [row["name"] for row in con.execute(f"PRAGMA table_info({temp})")]
    if made != keep:
        raise RuntimeError(f"{table} 재생성 칸 불일치: {made} ≠ {keep}")
    columns = ", ".join(keep)
    con.execute(f"INSERT INTO {temp}({columns}) SELECT {columns} FROM {table}")
    con.execute(f"DROP TABLE {table}")
    con.execute(f"ALTER TABLE {temp} RENAME TO {table}")
    if seq:  # 지운 뒤 번호를 다시 쓰지 않게 AUTOINCREMENT 순번 유지
        con.execute("UPDATE sqlite_sequence SET seq=MAX(seq, ?) WHERE name=?", (seq["seq"], table))
    for row in indexes:
        con.execute(row["sql"])


def _table_sql_without(sql, name, dropped):
    """CREATE TABLE 문 → 이름을 바꾸고 dropped 칸 정의를 뺀 문. 괄호·따옴표 안 쉼표는 나누지 않음"""
    sql = re.sub(r"--[^\n]*", "", sql)
    start, end = sql.index("("), sql.rindex(")")
    parts, depth, quote, current = [], 0, None, ""
    for char in sql[start + 1:end]:
        if quote:
            quote = None if char == quote else quote
        elif char in "'\"`":
            quote = char
        elif char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
        elif char == "," and depth == 0:
            parts.append(current)
            current = ""
            continue
        current += char
    parts.append(current)
    kept = [part.strip() for part in parts if part.split()[0].strip("\"`[]") not in dropped]
    return f"CREATE TABLE {name}(\n    " + ",\n    ".join(kept) + "\n)"


def _fk_violations(con):
    """(테이블, rowid, 부모 테이블) 집합. 걷어낼 테이블을 가리키는 것은 뺌"""
    return {(row[0], row[1], row[2]) for row in con.execute("PRAGMA foreign_key_check")
            if row[2] not in DROPPED_TABLES}


def _verify_drop_categories(con, before):
    """걷어낸 뒤 규칙 확인 — 어긋나면 예외(롤백). 원래 있던 FK 위반은 이 이전 탓이 아니라 셈에서 뺌"""
    problems = []
    left = [name for name in DROPPED_TABLES if _has_table(con, name)]
    if left:
        problems.append(f"테이블 남음: {left}")
    columns = _tables_with_dropped_columns(con)
    if columns:
        problems.append(f"칸 남음: {columns}")
    new = _fk_violations(con) - before
    if new:
        problems.append(f"새 참조 깨짐 {len(new)}건: {sorted(new)[:5]}")
    if problems:
        raise RuntimeError("분류 제거 검증 실패: " + "; ".join(problems))


def _rename_paused_status(con):
    """워크스페이스의 보류 상태를 paused 에서 inactive 로 바꾼 자국.

    화면이 상태 값을 그대로 찍으므로 값 자체가 사용자에게 보이는 문구다.
    active 의 반대말이라는 것이 paused 로는 읽히지 않았다
    """
    con.execute("UPDATE workspaces SET status='inactive' WHERE status='paused'")
    con.commit()


def _drop_session_workspace_column(con):
    """세션의 워크스페이스 소속을 없애고 할일 연결에서 파생하도록 바꾼 자국.

    소속이 세션과 할일 두 군데 있어 서로를 모르는 것이 문제였다 — 세션을 워크스페이스로
    분류해도 보드는 todos.workspace_id 로만 그리므로 아무것도 나타나지 않았다.
    카테고리는 분류 때 워크스페이스에서 파생돼 이미 들어가 있으므로 잃는 정보가 없다
    """
    columns = {row["name"] for row in con.execute("PRAGMA table_info(sessions)")}
    if "workspace_id" in columns:
        con.execute("ALTER TABLE sessions DROP COLUMN workspace_id")
        con.commit()


def _drop_subtasks_table(con):
    """하위할일을 걷어낸 자국. 한 할일을 더 쪼개 관리하는 일이 실제로 없었고,
    구글 태스크에는 대응하는 개념이 없어 내보낼 수도 없었다. 남아 있던 행은 함께 사라진다"""
    con.execute("DROP TABLE IF EXISTS subtasks")
    con.commit()


def _add_precondition_columns(con):
    """착수 가능 조건 컬럼을 뒤늦게 붙임. 이미 쓰던 DB 도 그냥 열리게"""
    columns = {row["name"] for row in con.execute("PRAGMA table_info(todos)")}
    if "precondition" not in columns:
        con.execute("ALTER TABLE todos ADD COLUMN precondition TEXT")
    con.commit()



def _add_usage_account_column(con):
    """한도 샘플에 계정 uuid·플랜을 뒤늦게 붙임

    이 열을 받기 전에 쌓인 행은 NULL 로 남는다 — 어느 계정이었는지 되짚을 방법이 없다.
    주차를 트랙으로 묶는 쪽에서 초기화 시각으로 이어 붙인다.

    플랜은 계정마다 다르고 설정 파일에는 지금 로그인한 계정 것만 있다. 계정을 번갈아
    쓰는 동안 여기 쌓이면서 트랙별 플랜이 채워진다
    """
    columns = {row["name"] for row in con.execute("PRAGMA table_info(usage_samples)")}
    for column in ("account_uuid", "account_plan"):
        if column not in columns:
            con.execute(f"ALTER TABLE usage_samples ADD COLUMN {column} TEXT")
    con.commit()


def _drop_autorun(con):
    """없어진 자율 수행 기능의 테이블·컬럼 제거, 이미 지운 DB 는 그대로"""
    con.execute("DROP TABLE IF EXISTS autorun_runs")
    con.execute("DROP TABLE IF EXISTS autorun_state")
    columns = {row["name"] for row in con.execute("PRAGMA table_info(todos)")}
    if "autorun_order" in columns:
        con.execute("ALTER TABLE todos DROP COLUMN autorun_order")
    con.commit()


def _add_workspace_cwd_column(con):
    """사람이 지정한 작업 위치 컬럼을 뒤늦게 붙임.

    세션 이력으로 추론하는 것(todo_start.target_cwd)만으로는 그 워크스페이스에서 아직
    저장소에서 일해 본 적이 없으면 위치가 영영 안 잡힌다 — 사람이 한 번 지정하면
    그 뒤로는 물어볼 필요가 없게 여기 남긴다
    """
    columns = {row["name"] for row in con.execute("PRAGMA table_info(workspaces)")}
    if "cwd" not in columns:
        con.execute("ALTER TABLE workspaces ADD COLUMN cwd TEXT")
    con.commit()


def _add_todo_cwd_column(con):
    """워크스페이스가 없는 할일의 작업 위치.

    위치는 워크스페이스 단위 속성(workspaces.cwd)이지만, 소속 없는 할일은 적어 둘
    워크스페이스가 없어 할일 "시작" 의 작업 위치를 영영 정할 수 없었다 —
    그 할일에만 직접 남긴다
    """
    columns = {row["name"] for row in con.execute("PRAGMA table_info(todos)")}
    if "cwd" not in columns:
        con.execute("ALTER TABLE todos ADD COLUMN cwd TEXT")
    con.commit()


def _add_todo_priority_column(con):
    """할일 우선순위 숫자. 클수록 높고, NULL 은 '정하지 않음'.

    보드 순서(sort_order)는 한 워크스페이스 안의 줄 세우기라 워크스페이스끼리 견줄 수 없다 —
    워크스페이스를 열린 할일의 최고 우선순위로 세우려면 워크스페이스를 넘어 비교되는 값이 필요하다
    """
    columns = {row["name"] for row in con.execute("PRAGMA table_info(todos)")}
    if "priority" not in columns:
        con.execute("ALTER TABLE todos ADD COLUMN priority INTEGER")
    con.commit()


def _add_todo_parent_column(con):
    """할일 트리의 상위 할일. NULL 이면 워크스페이스 바로 아래다.

    워크스페이스 하나가 트리 하나(루트)이고, 깊이는 이 자기 참조로 제한 없이 내려간다.
    기존 행은 그대로 NULL 이라 옮길 데이터가 없다 — 보드·세션 연결·구글 태스크는
    지금처럼 workspace_id 만 보고 돌아간다. 같은 워크스페이스·순환 금지는
    app/repositories/todos.py 가 저장 전에 막는다
    """
    columns = {row["name"] for row in con.execute("PRAGMA table_info(todos)")}
    if "parent_id" not in columns:
        con.execute("ALTER TABLE todos ADD COLUMN parent_id INTEGER REFERENCES todos(id)")
    con.commit()


PARENT_EDGES_FLAG = "parent_edges_migrated"


def _migrate_parent_edges(con):
    """todos.parent_id 를 상위 연결(edges)로 한 번 옮긴다. 열은 지우지 않는다 — 이 코드를 되돌려도
    옛 트리가 그대로 열리게. 그 뒤로는 parent_id 를 바꾸는 쪽(todos 저장소)이 연결을 같이 맞춘다"""
    if meta_get(con, PARENT_EDGES_FLAG):
        return
    columns = {row["name"] for row in con.execute("PRAGMA table_info(todos)")}
    if "parent_id" not in columns:
        return
    stamp = now()
    with transaction(con):
        con.execute(
            "INSERT OR IGNORE INTO edges(src_kind, src_id, dst_kind, dst_id, relation, basis,"
            " evidence, state, created_by, created_at, updated_at)"
            " SELECT 'todo', CAST(parent_id AS TEXT), 'todo', CAST(id AS TEXT), 'parent',"
            " 'background', '기존 상위 할일(parent_id)에서 옮김', 'confirmed', 'parent_id', ?, ?"
            " FROM todos WHERE parent_id IS NOT NULL",
            (stamp, stamp),
        )
    meta_set(con, PARENT_EDGES_FLAG, stamp)


# 매니저가 단계 연결에 검증 없이 넣던 기준값, 단계 여부는 todos.role 이 정본 → 다른 단계 연결처럼 배경으로
LEGACY_STEP_BASIS = "manager"


def _normalize_step_basis(con):
    """옛 기준값 manager → background, 완료 표시 없이 매번 확인(재시작 전 매니저가 더 넣을 수 있음)"""
    # 읽기 먼저 → 고칠 행이 없으면 쓰기 잠금 안 잡음
    stale = con.execute(
        "SELECT 1 FROM edges WHERE relation='parent' AND basis=? LIMIT 1", (LEGACY_STEP_BASIS,)
    ).fetchone()
    if not stale:
        return
    with transaction(con):
        con.execute(
            "UPDATE edges SET basis='background' WHERE relation='parent' AND basis=?",
            (LEGACY_STEP_BASIS,),
        )


def _add_stage_item_planner_columns(con):
    """planner 가 정하는 항목 실행 방식 — 별도 세션(worker), 조건 대기(wait_check)"""
    columns = {row["name"] for row in con.execute("PRAGMA table_info(stage_items)")}
    if "worker" not in columns:
        con.execute("ALTER TABLE stage_items ADD COLUMN worker TEXT CHECK(worker IS NULL OR worker = 'session')")
    if "wait_check" not in columns:
        con.execute("ALTER TABLE stage_items ADD COLUMN wait_check TEXT")
    con.commit()


def _add_manager_columns(con):
    """매니저가 읽는 세션 대기 상태와 마지막 답변 요약을 뒤늦게 붙임"""
    columns = {row["name"] for row in con.execute("PRAGMA table_info(sessions)")}
    if "waiting" not in columns:
        con.execute("ALTER TABLE sessions ADD COLUMN waiting TEXT")
    if "last_reply" not in columns:
        con.execute("ALTER TABLE sessions ADD COLUMN last_reply TEXT")
    con.commit()


# 매니저 할일 칸(mgr_*)·뷰 manager_tasks — 매니저 코드는 연결마다 이 뷰를 TEMP VIEW tasks 로 덮어 SQL 을 그대로 씀
# - 할일 상태는 todos.status 하나, 매니저 할일·대시보드 할일을 구분하지 않음 → 뷰는 모든 할일
# - 질문 칸은 그 할일의 열린 질문, 없으면 마지막 질문(todo_asks), 읽기만 함. 질문 열기·답·취소는 app.progress.asks
MANAGER_TASK_PLAIN = (
    "source", "source_ref", "session_id", "official", "reason", "notified_at", "plan", "plan_status", "plan_at",
    "open_target", "due_at", "due_unsure", "snooze_until", "hold_until", "hold_session", "handoff", "remind_at",
    "validated_at", "blocked", "await_screen", "await_until", "await_result", "screen_url",
    "screen_chrome",
)
# 매니저 이름 → todos 칸. title·priority·status 는 대시보드 칸과 나눠 쓴다(아래 뷰 정의)
MANAGER_TASK_RENAMED = {"created_at": "mgr_created_at", "updated_at": "mgr_updated_at"}
UNIFIED_FLAG = "unified_todos"  # 이관(매니저 tasks → todos)이 끝났다 — 매니저가 이 표시를 보고 통합 테이블로 바꾼다
_LOCAL = "strftime('%Y-%m-%dT%H:%M:%S', {}, 'localtime')"  # 대시보드 UTC 시각 → 매니저 시각 형식
OPTION_KEY = "char(64 + {}.seq)"  # 선택지 키 A·B·C… (순번에서)


def manager_task_columns():
    """뷰 manager_tasks 의 칸 이름 → todos 칸 (title·priority·status 제외)"""
    columns = {name: f"mgr_{name}" for name in MANAGER_TASK_PLAIN}
    columns.update(MANAGER_TASK_RENAMED)
    return columns


# 할일 한 줄에 보일 질문 id — 열린 질문(결정 먼저, 최근 것), 없으면 마지막 질문
SHOWN_ASK = (
    "COALESCE((SELECT id FROM todo_asks WHERE todo_id = {0} AND status = 'open' ORDER BY kind = 'decision' DESC, id DESC"
    " LIMIT 1), (SELECT MAX(id) FROM todo_asks WHERE todo_id = {0}))"
)

ASKED_AT = "COALESCE((SELECT MAX(created_at) FROM todo_asks WHERE todo_id = t.id AND status = 'open'), a.created_at)"


def manager_tasks_view_sql():
    plain = ", ".join(f"t.mgr_{name} AS {name}" for name in MANAGER_TASK_PLAIN)
    options = (
        "NULLIF((SELECT json_group_array(json_object('key', " + OPTION_KEY.format("o") + ", 'label', o.label,"
        " 'desc', o.detail)) FROM (SELECT * FROM ask_options WHERE ask_id = a.id ORDER BY seq) o), '[]')"
    )
    return (
        "CREATE VIEW manager_tasks AS SELECT t.id, COALESCE(t.mgr_title, t.title) AS title, "
        f"t.priority, t.status, {plain}, "
        f"COALESCE(t.mgr_created_at, {_LOCAL.format('t.created_at')}) AS created_at, "
        f"MAX(COALESCE(t.mgr_updated_at, {_LOCAL.format('t.updated_at')}), COALESCE({_LOCAL.format(ASKED_AT)}, '')) "
        "AS updated_at, "
        "a.id AS ask_id, a.kind AS ask_kind, a.status AS ask_status, a.session_id AS ask_session_id, "
        "a.question AS detail, "
        f"{options} AS options, "
        f"(SELECT {OPTION_KEY.format('o')} FROM ask_options o WHERE o.ask_id = a.id AND o.recommended = 1 "
        "ORDER BY o.seq LIMIT 1) AS recommend, "
        "a.answer, a.answered_at, a.answered_via AS answer_via, a.delivered_at, "
        f"(SELECT {OPTION_KEY.format('o')} FROM ask_options o WHERE o.id = a.answer_option_id) AS answer_choice, "
        "t.id AS todo_id, t.origin, t.legacy_task_id, t.role, t.parent_id, t.queue_pos "
        f"FROM todos t LEFT JOIN todo_asks a ON a.id = {SHOWN_ASK.format('t.id')}"
    )


def _add_manager_task_columns(con):
    """매니저 할일 칸(mgr_*)·출처(origin)·옛 매니저 id(legacy_task_id)·행 종류(role)·다시 연 시각(reopened_at)과 뷰 manager_tasks.
    mgr_title 은 대시보드 일감과 합쳐진 행에서 매니저가 물은 제목이다(일감 제목 title 은 그대로 둔다)"""
    columns = {row["name"] for row in con.execute("PRAGMA table_info(todos)")}
    wanted = [*manager_task_columns().values(), "mgr_title", "origin", "legacy_task_id", "role", "reopened_at"]
    for name in wanted:
        if name not in columns:
            kind = "INTEGER" if name == "legacy_task_id" else "TEXT"
            con.execute(f"ALTER TABLE todos ADD COLUMN {name} {kind}")
    con.execute("CREATE INDEX IF NOT EXISTS todos_mgr_session ON todos(mgr_session_id)")
    view = con.execute("SELECT sql FROM sqlite_master WHERE type='view' AND name='manager_tasks'").fetchone()
    if view is None or view["sql"] != manager_tasks_view_sql():
        con.execute("DROP VIEW IF EXISTS manager_tasks")
        con.execute(manager_tasks_view_sql())
    con.commit()

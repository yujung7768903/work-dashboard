"""sqlite 연결과 스키마. 다른 모듈은 connect() 만 씀"""
import os
import re
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone

from app.constants import (
    BUSY_TIMEOUT_MS,
    CATEGORY_PALETTE,
    COLOR_PATTERN,
    DB_PATH_ENV,
    DEFAULT_DB_PATH,
    SEED_CATEGORIES,
    STAGE_CATEGORIES,
)
from app.errors import Validation

SCHEMA = """
CREATE TABLE IF NOT EXISTS categories(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    sort_order INTEGER NOT NULL,
    color TEXT,
    created_at TEXT NOT NULL
);
-- 라벨은 카테고리와 달리 한 할일에 여러 개 붙는다 (github 이슈 라벨과 같은 뜻).
-- 카테고리는 소속이라 하나, 라벨은 성격이라 여럿 — 그래서 조인 테이블을 따로 둔다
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
    category_id INTEGER NOT NULL REFERENCES categories(id),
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
    category_id INTEGER NOT NULL REFERENCES categories(id),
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
    category_id INTEGER REFERENCES categories(id),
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
CREATE TABLE IF NOT EXISTS item_asks(
    id INTEGER PRIMARY KEY,
    item_id INTEGER NOT NULL REFERENCES stage_items(id) ON DELETE CASCADE,
    run_id INTEGER REFERENCES stage_item_runs(id), -- 답을 돌려보낼 수행
    kind TEXT NOT NULL CHECK(kind IN ('decision','confirm')),
    question TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'open' CHECK(status IN ('open','answered','cancelled')),
    answer_option_id INTEGER REFERENCES ask_options(id),
    answer_text TEXT,
    answered_via TEXT,
    answered_at TEXT,
    delivered_at TEXT,
    version INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    CHECK(status <> 'answered' OR answered_at IS NOT NULL)
);
CREATE UNIQUE INDEX IF NOT EXISTS one_open_ask ON item_asks(item_id) WHERE status = 'open';
CREATE TABLE IF NOT EXISTS ask_options(
    id INTEGER PRIMARY KEY,
    ask_id INTEGER NOT NULL REFERENCES item_asks(id) ON DELETE CASCADE,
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
-- ⑤ 구글 태스크 연동. 설정 필드가 몇 개뿐이라 단일 행. 문제가 생겨도 enabled 를
-- 건드리지 않고 last_error 만 채운다 — 끄고 켜는 것은 사람의 판단이다
CREATE TABLE IF NOT EXISTS gtasks_state(
    id INTEGER PRIMARY KEY CHECK (id = 1),
    enabled INTEGER NOT NULL DEFAULT 0,
    last_sync_at TEXT,
    last_error TEXT,
    updated_at TEXT NOT NULL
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

SEEDED_FLAG = "categories_seeded"
PROGRESS_FLAG = "progress_tables"
PROGRESS_MANAGER_FLAG = "progress_manager"  # 단계 행 → 질문 봉투 이관
LEGACY_STEP_ROLE = "step"
LEGACY_TODO_COLUMNS = ("mgr_steps", "step_by", "step_result", "step_unblock")


def now():
    """ISO8601 UTC 초 단위"""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def palette_color(sort_order):
    """카테고리 기본 색. 팔레트를 다 쓰면 처음으로 돌아감"""
    return CATEGORY_PALETTE[(sort_order - 1) % len(CATEGORY_PALETTE)]


def clean_color(color):
    """#rrggbb 만 통과. 카테고리·라벨이 같은 규칙을 쓴다"""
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
    _add_category_style_columns(con)
    _add_manager_columns(con)
    _add_precondition_columns(con)
    _drop_autorun(con)
    _add_usage_account_column(con)
    _add_workspace_cwd_column(con)
    _add_todo_cwd_column(con)
    _add_todo_priority_column(con)
    _add_todo_parent_column(con)
    _add_manager_task_columns(con)
    _add_gtasks_columns(con)
    _rename_paused_status(con)
    _drop_session_workspace_column(con)
    _drop_subtasks_table(con)
    _migrate_parent_edges(con)
    _seed_categories(con)
    _seed_stage_categories(con)
    _progress_cutover(con)
    _progress_manager_cutover(con)
    _drop_session_category(con)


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


def _seed_categories(con):
    """최초 1회만 삽입. 사용자가 지운 카테고리가 되살아나면 안 되므로 meta 플래그로 판단"""
    if meta_get(con, SEEDED_FLAG):
        return
    stamp = now()
    for order, name in enumerate(SEED_CATEGORIES, start=1):
        con.execute(
            "INSERT INTO categories(name, sort_order, color, created_at)"
            " VALUES(?,?,?,?)",
            (name, order, palette_color(order), stamp),
        )
    meta_set(con, SEEDED_FLAG, stamp)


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


def _progress_manager_cutover(con):
    """단계 칸·단계 행이 남아 있으면 → 열린 결정·확인은 질문 봉투, 나머지는 삭제, 단계 칸 삭제. 쓰기 잠금 안에서 백업 후"""
    if not _has_legacy_steps(con):
        return
    from app.progress import write

    with write(con):
        if not _has_legacy_steps(con):
            return
        _backup(con, "progress-manager")
        _steps_to_asks(con)
        _drop_step_rows(con)
        for column in _todo_columns(con) & set(LEGACY_TODO_COLUMNS):
            con.execute(f"ALTER TABLE todos DROP COLUMN {column}")
        con.execute("INSERT OR REPLACE INTO meta(key, value) VALUES(?,?)", (PROGRESS_MANAGER_FLAG, now()))


def _todo_columns(con):
    return {row["name"] for row in con.execute("PRAGMA table_info(todos)")}


def _has_legacy_steps(con):
    return bool(_todo_columns(con) & set(LEGACY_TODO_COLUMNS)) or bool(
        con.execute("SELECT 1 FROM todos WHERE role=? LIMIT 1", (LEGACY_STEP_ROLE,)).fetchone()
    )


def _steps_to_asks(con):
    """열린 단계 행마다 상위 할일 결정·확인 단계에 질문 항목 + item_asks, 행은 봉투로"""
    from app.progress import open_ask, question_item
    from app.progress.manager_asks import ask_options

    rows = con.execute(
        "SELECT * FROM todos WHERE role=? AND parent_id IS NOT NULL AND mgr_kind IS NOT NULL"
        " AND mgr_status IN ('open', 'confirm') ORDER BY id",
        (LEGACY_STEP_ROLE,),
    ).fetchall()
    for row in rows:
        question = row["mgr_title"] or row["title"]
        kind = "decision" if row["mgr_kind"] == "decision" and row["mgr_status"] == "open" else "confirm"
        item = question_item(con, row["parent_id"], question)
        ask = open_ask(con, item, kind, question, options=ask_options(row["mgr_options"], row["mgr_recommend"]))
        con.execute("UPDATE todos SET role=?, mgr_ask_id=? WHERE id=?", (ROLE_ASK, ask, row["id"]))
        _move_to_parent(con, row["id"], row["parent_id"])


def _drop_step_rows(con):
    """남은 단계 행 삭제. 수행 기록·결과는 상위 할일로, 그 밖 참조는 함께 삭제"""
    rows = con.execute("SELECT id, parent_id FROM todos WHERE role=?", (LEGACY_STEP_ROLE,)).fetchall()
    for row in rows:
        _move_to_parent(con, row["id"], row["parent_id"])
        con.execute("UPDATE todos SET parent_id=? WHERE parent_id=?", (row["parent_id"], row["id"]))
        for table in ("todo_labels", "stale_judgments", "link_judgments"):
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
    """DB 파일 옆 <db>.bak-<label>-<YYYYMMDDHHMMSS>. 따로 연 연결로 커밋된 상태를 복사"""
    path = con.execute("PRAGMA database_list").fetchone()["file"]
    stamp = datetime.now().strftime("%Y%m%d%H%M%S")
    source, target = sqlite3.connect(path), sqlite3.connect(f"{path}.bak-{label}-{stamp}")
    try:
        source.backup(target)
    finally:
        source.close()
        target.close()


def _move_links_to_runs(con, record_past_run):
    """연결마다 이전 기록 항목의 done 수행, 그 뒤 테이블을 VIEW 로 교체. 트랜잭션은 부르는 쪽"""
    links = con.execute("SELECT session_id, todo_id, created_at FROM session_todos ORDER BY created_at").fetchall()
    for link in links:
        record_past_run(con, link["session_id"], link["todo_id"], at=link["created_at"])
    con.execute("DROP VIEW IF EXISTS graph_edges")
    con.execute("DROP TABLE session_todos")
    con.execute(SESSION_TODOS_VIEW)
    con.execute(GRAPH_EDGES_VIEW)


def _drop_session_category(con):
    """세션 카테고리 제거. 카테고리는 할일에만"""
    columns = {row["name"] for row in con.execute("PRAGMA table_info(sessions)")}
    if "category_id" in columns:
        con.execute("ALTER TABLE sessions DROP COLUMN category_id")
        con.commit()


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


def _add_gtasks_columns(con):
    """구글 태스크 연결 열을 뒤늦게 붙임. 연동을 안 쓰면 계속 NULL 로 남는다

    구글 목록 하나가 카테고리 하나, 그 안의 최상위 태스크가 워크스페이스,
    최상위에 딸린 하위 태스크가 그 워크스페이스의 할일이다 (구글은 1단계만 중첩된다)
    """
    pairs = (
        ("categories", "google_list_id"),
        ("workspaces", "google_task_id"),
        ("todos", "google_task_id"),
    )
    for table, column in pairs:
        columns = {row["name"] for row in con.execute(f"PRAGMA table_info({table})")}
        if column not in columns:
            con.execute(f"ALTER TABLE {table} ADD COLUMN {column} TEXT")
    # 카테고리별 연동 여부. 기본 0 — 목록을 맞추는 것과 할일을 주고받는 것은 다른 결정이다.
    # 켜진 채로 시작하면 첫 동기화가 전 카테고리의 할일을 한꺼번에 폰으로 올린다
    columns = {row["name"] for row in con.execute("PRAGMA table_info(categories)")}
    if "gtasks_enabled" not in columns:
        con.execute(
            "ALTER TABLE categories ADD COLUMN gtasks_enabled INTEGER NOT NULL DEFAULT 0"
        )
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


def _add_category_style_columns(con):
    """색 컬럼을 뒤늦게 붙이고 빈 값을 팔레트 색으로 채움"""
    columns = {row["name"] for row in con.execute("PRAGMA table_info(categories)")}
    if "color" not in columns:
        con.execute("ALTER TABLE categories ADD COLUMN color TEXT")
    rows = con.execute(
        "SELECT id, sort_order FROM categories WHERE color IS NULL OR color = ''"
    ).fetchall()
    for row in rows:
        con.execute(
            "UPDATE categories SET color=? WHERE id=?",
            (palette_color(row["sort_order"]), row["id"]),
        )
    con.commit()


def _add_manager_columns(con):
    """매니저가 읽는 세션 대기 상태와 마지막 답변 요약을 뒤늦게 붙임"""
    columns = {row["name"] for row in con.execute("PRAGMA table_info(sessions)")}
    if "waiting" not in columns:
        con.execute("ALTER TABLE sessions ADD COLUMN waiting TEXT")
    if "last_reply" not in columns:
        con.execute("ALTER TABLE sessions ADD COLUMN last_reply TEXT")
    con.commit()


# 매니저 할일(사용자 결정·직접 할 일)을 이 todos 하나로 합친다(사용자 지시 11-18). 매니저 쪽 칸은 mgr_ 를 붙여 두고
# 매니저가 쓰던 이름 그대로 보이는 뷰(manager_tasks)를 둔다 — 매니저 코드는 연결마다 이 뷰를 TEMP VIEW tasks 로
# 덮어 기존 SQL 을 그대로 쓴다. mgr_kind 가 있는 행만 매니저 할일이다(대시보드 일감 중 사용자 결정·조치를 기다리는 것).
# 상태는 둘이다: status(todo·doing·done)는 일의 진행, mgr_status(open·confirm·done·invalid)는 사용자 답의 상태 —
# 결정에 답했다고 일이 끝난 것이 아니라서 섞지 않는다. 매니저가 만든 행(origin=manager)만 답이 끝나면 일도 끝난다
MANAGER_TASK_PLAIN = (
    "kind", "detail", "next_step", "source", "source_ref", "session_id", "official", "reason", "answer",
    "answered_at", "delivered_at", "notified_at", "plan", "plan_status", "plan_at", "open_target", "due_at",
    "due_unsure", "snooze_until", "hold_until", "hold_session", "handoff", "remind_at", "validated_at", "blocked",
    "options", "recommend", "answer_choice", "answer_feedback", "answer_via", "delivery", "delivery_at",
    "after_ids", "await_screen", "await_until", "await_result", "screen_url", "screen_chrome", "ask_id",
)
# 매니저 이름 → todos 칸. title·priority 는 대시보드 칸과 나눠 쓴다(아래 뷰 정의)
MANAGER_TASK_RENAMED = {"status": "mgr_status", "created_at": "mgr_created_at", "updated_at": "mgr_updated_at"}
MANAGER_ORIGIN = "manager"  # 매니저가 만든 행 — 대시보드 일감과 합쳐진 행은 origin 이 NULL(대시보드)이다
MANAGER_DEFAULT_PRIORITY = 2
UNIFIED_FLAG = "unified_todos"  # 이관(매니저 tasks → todos)이 끝났다 — 매니저가 이 표시를 보고 통합 테이블로 바꾼다


def manager_task_columns():
    """뷰 manager_tasks 의 칸 이름 → todos 칸 (title·priority 제외)"""
    columns = {name: f"mgr_{name}" for name in MANAGER_TASK_PLAIN}
    columns.update(MANAGER_TASK_RENAMED)
    return columns


def manager_tasks_view_sql():
    mapped = ", ".join(f"{todo_col} AS {name}" for name, todo_col in manager_task_columns().items())
    return (
        "CREATE VIEW manager_tasks AS SELECT id, COALESCE(mgr_title, title) AS title, "
        f"COALESCE(priority, {MANAGER_DEFAULT_PRIORITY}) AS priority, {mapped}, "
        "id AS todo_id, status AS todo_status, origin, legacy_task_id, role, parent_id "
        "FROM todos WHERE mgr_kind IS NOT NULL"
    )


ROLE_ASK = "ask"  # 결정·확인 봉투 — 질문은 mgr_ask_id
# 봉투의 답·닫힘·전달 → item_asks, 닫힌 뒤 다시 열리면 같은 항목에 새 질문
MANAGER_ASK_SYNC = """CREATE TRIGGER manager_ask_sync AFTER UPDATE OF mgr_status, mgr_answer, mgr_delivered_at ON todos
WHEN NEW.mgr_ask_id IS NOT NULL BEGIN
  UPDATE item_asks SET
    status = CASE WHEN NEW.mgr_answer IS NULL AND NEW.mgr_status = 'invalid' THEN 'cancelled' ELSE 'answered' END,
    answer_text = COALESCE(NEW.mgr_answer, CASE WHEN NEW.mgr_status = 'open' THEN NEW.mgr_next_step ELSE NEW.mgr_reason END),
    answered_via = COALESCE(NEW.mgr_answer_via, 'manager'),
    answered_at = strftime('%Y-%m-%dT%H:%M:%S+00:00', 'now'),
    version = version + 1
  WHERE id = NEW.mgr_ask_id AND status = 'open'
    AND ((NEW.mgr_answer IS NOT NULL AND NEW.mgr_answer IS NOT OLD.mgr_answer) OR NEW.mgr_status IN ('done', 'invalid')
         OR (OLD.mgr_status = 'confirm' AND NEW.mgr_status = 'open'));
  UPDATE item_asks SET delivered_at = NEW.mgr_delivered_at
  WHERE id = NEW.mgr_ask_id AND NEW.mgr_delivered_at IS NOT OLD.mgr_delivered_at;
  UPDATE todos SET mgr_ask_id = (SELECT MAX(id) FROM item_asks) + 1
  WHERE id = NEW.id AND NEW.mgr_status IN ('open', 'confirm') AND NEW.mgr_status IS NOT OLD.mgr_status
    AND NOT (OLD.mgr_status = 'confirm' AND NEW.mgr_status = 'open')
    AND EXISTS (SELECT 1 FROM item_asks a WHERE a.id = NEW.mgr_ask_id AND a.status <> 'open'
                AND NOT EXISTS (SELECT 1 FROM item_asks o WHERE o.item_id = a.item_id AND o.status = 'open'));
  INSERT INTO item_asks(id, item_id, run_id, kind, question, created_at)
  SELECT t.mgr_ask_id, a.item_id, a.run_id,
         CASE WHEN NEW.mgr_kind = 'decision' AND NEW.mgr_status = 'open' THEN 'decision' ELSE 'confirm' END,
         a.question, strftime('%Y-%m-%dT%H:%M:%S+00:00', 'now')
  FROM todos t JOIN item_asks a ON a.id = NEW.mgr_ask_id
  WHERE t.id = NEW.id AND t.mgr_ask_id IS NOT NEW.mgr_ask_id;
END"""
# 질문이 지워지면 봉투를 일반 매니저 할일로
MANAGER_ASK_DELETE = """CREATE TRIGGER manager_ask_delete AFTER DELETE ON item_asks BEGIN
  UPDATE todos SET role = NULL, mgr_ask_id = NULL WHERE mgr_ask_id = OLD.id;
END"""
MANAGER_TRIGGERS = {"manager_ask_sync": MANAGER_ASK_SYNC, "manager_ask_delete": MANAGER_ASK_DELETE}


def _add_manager_task_columns(con):
    """매니저 할일 칸(mgr_*)·출처(origin)·옛 매니저 id(legacy_task_id)·행 종류(role)와 뷰 manager_tasks·봉투 트리거.
    mgr_title 은 대시보드 일감과 합쳐진 행에서 매니저가 물은 제목이다(일감 제목 title 은 그대로 둔다)"""
    columns = {row["name"] for row in con.execute("PRAGMA table_info(todos)")}
    wanted = [*manager_task_columns().values(), "mgr_title", "origin", "legacy_task_id", "role"]
    for name in wanted:
        if name not in columns:
            kind = "INTEGER" if name in ("legacy_task_id", "mgr_ask_id") else "TEXT"
            con.execute(f"ALTER TABLE todos ADD COLUMN {name} {kind}")
    con.execute("CREATE INDEX IF NOT EXISTS todos_mgr_status ON todos(mgr_status)")
    con.execute("CREATE INDEX IF NOT EXISTS todos_mgr_session ON todos(mgr_session_id)")
    view = con.execute("SELECT sql FROM sqlite_master WHERE type='view' AND name='manager_tasks'").fetchone()
    if view is None or view["sql"] != manager_tasks_view_sql():
        con.execute("DROP VIEW IF EXISTS manager_tasks")
        con.execute(manager_tasks_view_sql())
    for name, sql in MANAGER_TRIGGERS.items():
        trigger = con.execute("SELECT sql FROM sqlite_master WHERE type='trigger' AND name=?", (name,)).fetchone()
        if trigger is None or trigger["sql"] != sql:
            con.execute(f"DROP TRIGGER IF EXISTS {name}")
            con.execute(sql)
    con.commit()

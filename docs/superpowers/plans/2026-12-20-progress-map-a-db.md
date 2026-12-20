# 진행 지도 A — DB 기반 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 단계·세부 할일·선행·수행·확인 테이블과 그 쓰기·읽기 함수를 만들고, `session_todos` 를 수행 행에서 계산하는 VIEW 로 바꾼다.

**Architecture:** 스키마는 `app/db.py` 의 `SCHEMA` 와 1회성 이관 함수에 둔다. 쓰기는 `app/progress/plan.py`(계획·수행), `app/progress/asks.py`(확인·결정) 두 곳에만 두고 매니저도 이것을 import 한다. 파생 값(항목 상태·진행률·열·단계 시각·지도 데이터)은 `app/progress/view.py` 가 계산만 한다.

**Tech Stack:** Python 3 stdlib `sqlite3`, `unittest`(`python3 -m tests`), 기존 `app.db.connect/transaction/now/meta_get/meta_set`.

**Spec:** `docs/superpowers/specs/2026-12-20-progress-map-design.md`

이 계획은 4개 중 첫째다. 뒤 계획: B 매니저 전환(단계 행·`--step`·결정 칸 이관, spawn 이 수행 행 생성, 보조 종료 처리), C 진행 지도 화면, D linker "할일 아님"·계획 스킬·참고 파일. A 만 병합해도 기존 기능은 그대로 동작해야 한다.

## Global Constraints

- 진행 지도 코드는 한 패키지 `app/progress/` 에 모은다: `__init__.py`(공개 함수만 re-export), `errors.py`(`PlanError`, `StaleError`), `tx.py`(`write(con)` — BEGIN IMMEDIATE 컨텍스트), `plan.py`, `asks.py`, `view.py`. 다른 모듈은 `from app.progress import …` 로만 쓴다.
- 주석은 개조식(명사형 종결, 짧게). 예: `# 계획 행 — 실행 주체 미정`.
- 카테고리 9개 고정: `plan` 기획, `research` 조사, `analysis` 분석, `architecture` 설계, `design` 디자인, `build` 제작, `debug` 디버깅, `qa` QA, `docs` 문서작성.
- 계산할 수 있는 값(항목 상태, 단계 시작·종료, 진행률, 열, 세션↔할일 연결)은 저장하지 않는다.
- 쓰기는 `BEGIN IMMEDIATE` 트랜잭션. 계획 등록·수행 상태 변경·답 저장은 각각 한 트랜잭션.
- 답 저장은 `PRAGMA synchronous=FULL` 로 쓴다.
- 이관 전 DB 파일을 `<db>.bak-progress-<YYYYMMDDHHMMSS>` 로 복사한다. 이관은 meta 플래그 `progress_tables` 로 한 번만.
- 주석은 이름만 보고 목적을 모를 곳에 한 번, 짧게. 근거·할일 번호·날짜는 주석에 쓰지 않는다.
- 커밋 메시지 한국어 `feat:`/`refactor:`, 끝에 `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## Review Focus

1. 선행 관계에 순환(A→B→A)이 들어오면 등록 전체가 되돌아가고 `PlanError` 가 난다.
2. 다른 할일의 항목을 선행으로 걸면 트리거가 막는다.
3. 사용자가 답하는 순간 세션이 질문을 취소하면 둘 중 먼저 반영된 쪽만 이기고 나중 쪽은 `StaleError`.
4. 7일 지난 ended 세션 중 수행 행이 있는 세션은 sweep 이 지우지 않는다(FK 오류로 sweep 전체가 실패하지 않는다).
5. 같은 세션이 같은 할일을 두 번 잡아도(`claim` 중복) 수행 행이 늘지 않는다.

각 항목의 테스트는 해당 태스크에 들어 있다.

---

### Task 1: 새 테이블과 카테고리

**Files:**

- Modify: `app/db.py` (`SCHEMA` 에 테이블·인덱스·트리거 추가, `_seed_stage_categories(con)` 추가 후 `_migrate` 끝에서 호출)
- Test: `tests/test_progress_schema.py`

**Interfaces:**

- Produces: 테이블 `stage_categories, todo_stages, stage_items, item_dependencies, stage_item_runs, item_asks, ask_options` — 칸과 CHECK 는 스펙 "데이터 모델" SQL 그대로. 추가 칸 하나: `todo_stages.is_record INTEGER NOT NULL DEFAULT 0 CHECK(is_record IN (0,1))`("이전 기록" 단계, 지도·진행률 제외).
- 트리거 `item_dependencies_same_todo`(BEFORE INSERT): 두 항목의 `todo_stages.todo_id` 가 다르면 `RAISE(ABORT, 'dependency across todos')`.
- 상수(`app/constants.py`): `STAGE_CATEGORIES = (("plan","기획"),("research","조사"),("analysis","분석"),("architecture","설계"),("design","디자인"),("build","제작"),("debug","디버깅"),("qa","QA"),("docs","문서작성"))`.

- [ ] **Step 1: 실패하는 테스트**

```python
class ProgressSchemaTest(unittest.TestCase):
    def setUp(self): self.con = temp_db()
    def test_categories_seeded(self):
        codes = [r[0] for r in self.con.execute("SELECT code FROM stage_categories ORDER BY rowid")]
        self.assertEqual(codes, ["plan","research","analysis","architecture","design","build","debug","qa","docs"])
    def test_failed_run_needs_reason(self):  # CHECK
        item = make_item(self.con)
        with self.assertRaises(sqlite3.IntegrityError):
            self.con.execute("INSERT INTO stage_item_runs(item_id,status,executor,created_at,started_at,completed_at) VALUES(?, 'failed','session',?,?,?)", (item, T, T, T))
    def test_dependency_across_todos_rejected(self):  # Review Focus 2
        a, b = make_item(self.con, todo=1), make_item(self.con, todo=2)
        with self.assertRaises(sqlite3.IntegrityError):
            self.con.execute("INSERT INTO item_dependencies VALUES(?,?)", (a, b))
    def test_one_open_ask_per_item(self): ...   # 두 번째 open INSERT 가 IntegrityError
    def test_planned_run_may_have_no_executor(self): ...  # executor NULL + planned 는 통과, running 은 IntegrityError
```

`make_item(con, todo=1)` 은 이 테스트 파일 안의 도우미: 할일·단계·항목 한 개씩 INSERT 하고 항목 id 반환.

- [ ] **Step 2:** `python3 -m unittest tests.test_progress_schema -v` → FAIL(no such table)
- [ ] **Step 3:** `SCHEMA` 에 추가, `_seed_stage_categories` 는 `INSERT OR IGNORE`.
- [ ] **Step 4:** 같은 명령 → PASS. `python3 -m unittest tests.test_db_migrate_once` 도 PASS.
- [ ] **Step 5: Commit** `feat: 진행 지도 테이블과 단계 카테고리`

### Task 2: 계획 등록과 수행 기록

**Files:**

- Create: `app/progress/plan.py`
- Test: `tests/test_progress.plan.py`

**Interfaces:**

- Consumes: Task 1 테이블.
- Produces:
  - `class PlanError(ValueError)`, `class StaleError(RuntimeError)`
  - `register_plan(con, todo_id: int, stages: list[dict], session_id: int | None = None) -> dict` — `stages=[{"category": "research", "title": "조사", "items": [{"key": "g", "title": "구글 조사", "target_count": 30, "after": [], "runs": [{"executor": "session", "purpose": "primary", "model": None, "provider": None}]}]}]`. `after` 는 같은 호출 안의 `key` 또는 기존 항목 id. 기존 계획이 있으면 단계·항목을 **추가**한다(seq 는 이어서). `runs` 를 생략하면 계획 행 하나(`executor` NULL). `session_id` 를 주면 `executor="session"` 인 계획 행에 그 세션을 넣는다. 반환 `{"stage_ids": [...], "item_ids": {key: id}, "run_ids": [...]}`.
  - 순환 검사: 등록 후 같은 할일의 선행 그래프에 순환이 있으면 `PlanError("cycle")` 로 전체 롤백.
  - `claim(con, session_id: int, todo_id: int, cwd: str | None = None) -> int` — 그 할일에 이 세션의 planned/running 수행이 있으면 그 id 반환(새로 만들지 않음). 없고 계획도 없으면 `plan` 단계 "계획" · 항목 "계획 세우기" 를 만들고 running 수행(`executor="session"`) 하나를 만들어 id 반환. 계획은 있는데 이 세션 몫이 없으면 같은 "계획 세우기" 항목에 running 수행을 만든다.
  - `start_run(con, run_id, *, session_id=None, agent_ref=None, executor=None, cwd=None, model=None, provider=None) -> None` — planned → running, 빈 칸만 채운다. planned 가 아니면 `StaleError`.
  - `finish_run(con, run_id, status: str, *, result=None, fail_reason=None, done_count=None) -> None` — running → done|failed|cancelled. `completed_at=now()`.
  - `finish_session_runs(con, session_id: int) -> list[int]` — 그 세션의 running 수행을 done 으로. 끝낸 id 목록.
  - `skip_item(con, item_id, reason: str) -> None`
  - 모든 쓰기는 `con.execute("BEGIN IMMEDIATE")` 로 시작하는 `_write(con)` 컨텍스트 매니저 안에서.

- [ ] **Step 1: 실패하는 테스트**

```python
def test_register_creates_stages_items_and_planned_runs(self):
    out = register_plan(self.con, self.todo, [{"category": "research", "title": "조사", "items": [
        {"key": "g", "title": "구글 조사", "target_count": 30},
        {"key": "t", "title": "스레드 조사", "target_count": 30}]},
        {"category": "build", "title": "제작", "items": [{"key": "i", "title": "구현", "after": ["g", "t"]}]}])
    self.assertEqual(len(out["stage_ids"]), 2)
    self.assertEqual(count(self.con, "stage_item_runs WHERE status='planned'"), 3)
    self.assertEqual(count(self.con, "item_dependencies"), 2)
def test_cycle_rolls_back_everything(self):  # Review Focus 1
    with self.assertRaises(PlanError):
        register_plan(self.con, self.todo, [{"category": "build", "title": "제작", "items": [
            {"key": "a", "title": "A", "after": ["b"]}, {"key": "b", "title": "B", "after": ["a"]}]}])
    self.assertEqual(count(self.con, "todo_stages"), 0)
def test_claim_without_plan_creates_planning_item(self):
    run = claim(self.con, self.session, self.todo)
    row = self.con.execute("SELECT r.status, i.title, s.category_code FROM stage_item_runs r JOIN stage_items i ON i.id=r.item_id JOIN todo_stages s ON s.id=i.stage_id WHERE r.id=?", (run,)).fetchone()
    self.assertEqual(tuple(row), ("running", "계획 세우기", "plan"))
def test_claim_twice_is_idempotent(self):  # Review Focus 5
    self.assertEqual(claim(self.con, self.session, self.todo), claim(self.con, self.session, self.todo))
def test_start_run_twice_raises_stale(self): ...
def test_finish_session_runs_only_touches_that_session(self): ...
```

- [ ] **Step 2:** `python3 -m unittest tests.test_progress_plan -v` → FAIL(ImportError)
- [ ] **Step 3:** 구현. 순환 검사는 할일의 `item_dependencies` 전체를 읽어 Kahn 위상 정렬, 남는 노드가 있으면 순환.
- [ ] **Step 4:** PASS
- [ ] **Step 5: Commit** `feat: 계획 등록과 수행 기록`

### Task 3: 확인·결정

**Files:**

- Create: `app/progress/asks.py`
- Test: `tests/test_progress.asks.py`

**Interfaces:**

- Consumes: `progress.plan.StaleError`, `_write`.
- Produces:
  - `open_ask(con, item_id, kind: str, question: str, *, run_id=None, options: list[dict] | None = None) -> int` — `options=[{"label": "A", "detail": "...", "recommended": True}]`. 열린 질문이 이미 있으면 `PlanError("open ask exists")`.
  - `answer_ask(con, ask_id, version: int, *, option_id=None, text=None, via: str) -> None` — `UPDATE … WHERE id=? AND status='open' AND version=?`, 0행이면 `StaleError`. `synchronous=FULL` 로 바꿨다가 되돌린다.
  - `cancel_ask(con, ask_id, version: int) -> None` — 같은 방식.
  - `mark_delivered(con, ask_id) -> None`

- [ ] **Step 1: 실패하는 테스트** — `test_answer_then_cancel_loses`(Review Focus 3: 같은 version 으로 answer 후 cancel → `StaleError`, 상태는 answered), `test_second_open_ask_rejected`, `test_answer_with_option_records_choice`.
- [ ] **Step 2:** FAIL 확인 → **Step 3:** 구현 → **Step 4:** PASS
- [ ] **Step 5: Commit** `feat: 세부 할일 확인·결정`

### Task 4: 파생 값 계산

**Files:**

- Create: `app/progress/view.py`
- Test: `tests/test_progress.view.py`

**Interfaces:**

- Consumes: Task 1~3 테이블.
- Produces:
  - `item_status(con, item_id) -> str` — 스펙 표 그대로: `skipped` | `pending` | `running` | `done` | `failed`, 열린 질문이 있으면 `waiting_user`(running 보다 우선).
  - `progress(con, todo_id) -> dict` — `{"done": int, "total": int, "percent": int | None}`. `is_record=1` 단계 제외, 항목 0개면 `percent=None`. done 에는 done·failed·skipped 를 센다.
  - `columns(con, todo_id) -> dict[int, int]` — 항목 id → 열(선행 최장 경로, 0부터).
  - `stage_times(con, stage_id) -> tuple[str | None, str | None]`
  - `map_payload(con, todo_id) -> dict` — `{"progress": …, "stages": [{"id","category","title","cards": [{"executor","session_id","agent_ref","items": [{"id","title","status","col","target_count","done_count","reason","asks": [...] , "runs": [...]}]}]}], "edges": [[from_item, to_item], …], "missed_parallel": [[item_a, item_b], …], "needs_close": bool}`. 카드 = 단계 × (마지막 primary/retry 수행의 executor, session_id, agent_ref), 수행 없으면 "미정" 카드(셋 다 None). `missed_parallel` = 시작 가능 시각이 같던 두 항목인데 수행 시간이 겹치지 않음. `needs_close` = 모든 항목이 끝났는데 `todos.status != 'done'`.

- [ ] **Step 1: 실패하는 테스트**

```python
def test_progress_drops_when_item_added(self):
    # 2개 중 1개 done → 50, 항목 하나 추가 → 33
def test_record_stage_excluded(self): ...
def test_columns_follow_longest_path(self):  # a→c, b→c, c→d  ⇒ {a:0,b:0,c:1,d:2}
def test_cards_split_by_executor(self):     # 같은 조사 단계, 세션 A·B 가 하나씩 → 카드 2장
def test_missed_parallel_detected(self):    # 선행 없는 g,t 가 순서대로 수행됨 → [[g,t]]
def test_waiting_user_overrides_running(self): ...
```

- [ ] **Step 2~4:** FAIL → 구현 → PASS
- [ ] **Step 5: Commit** `feat: 진행 지도 파생 값 계산`

### Task 5: `session_todos` 를 VIEW 로 전환

**Files:**

- Modify: `app/db.py` — `_progress_cutover(con, path)`: meta `progress_tables` 없을 때만. (1) DB 파일 백업 (2) 한 트랜잭션에서 `session_todos` 179건 → 할일마다 `is_record=1` 단계 "이전 기록"(category `plan`)·항목 "이전 기록" 하나, 연결마다 done 수행(`executor='session'`, `started_at=completed_at=created_at=연결 시각`) (3) `DROP VIEW graph_edges; DROP TABLE session_todos; CREATE VIEW session_todos AS SELECT r.session_id AS session_id, s.todo_id AS todo_id, MIN(r.created_at) AS created_at FROM stage_item_runs r JOIN stage_items i ON i.id=r.item_id JOIN todo_stages s ON s.id=i.stage_id WHERE r.session_id IS NOT NULL GROUP BY r.session_id, s.todo_id` (4) `graph_edges` 재생성(정의 동일). `SCHEMA` 의 `session_todos` CREATE TABLE·graph_edges 는 새 DB 에서도 VIEW 가 되도록 옮긴다.
- Modify: `app/repositories/sessions.py` — `link_todo`: INSERT 대신 `progress.plan.claim(con, session["id"], todo_id)`; `claim=False`(소급 연결)는 `is_record=1` 단계에 done 수행을 만든다. `apply_origin` 은 "그 할일에 이 세션 수행이 처음 생겼을 때"로 판정. `sweep`: 조건을 `id NOT IN (SELECT session_id FROM stage_item_runs WHERE session_id IS NOT NULL)` 로.
- Modify: `app/services/todo_merge.py:21-22` — 두 줄을 `UPDATE todo_stages SET todo_id=? WHERE todo_id=?` 로(seq 충돌은 drop 쪽 seq 에 keep 의 최대 seq 를 더해 피함).
- Modify: `app/services/spawn_link.py` — `session_todos` INSERT 경로를 `progress.plan.claim` 으로.
- Modify: `app/services/release.py:93` — `_finish_todos` 는 `progress.plan.finish_session_runs(con, session_id)` 만 부른다(할일을 닫지 않는다). `finish_todo_ids`(워크트리 적용)는 그대로.
- Test: `tests/test_progress_cutover.py`; 기존 `tests/test_repositories.py`·`test_sessions.py`·`test_release.py` 의 session_todos 기대값 조정.

**Interfaces:**

- Consumes: `progress.plan.claim`, `finish_session_runs`.
- Produces: 읽기 전용 VIEW `session_todos(session_id, todo_id, created_at)` — 기존 읽는 코드는 바뀌지 않는다.

- [ ] **Step 1: 실패하는 테스트**

```python
def test_cutover_moves_links_to_record_runs(self):
    # 옛 스키마로 session_todos 2건 넣은 DB → connect → VIEW 가 같은 2건, is_record 단계 1개씩, 백업 파일 존재
def test_cutover_runs_once(self): ...          # 두 번 connect 해도 수행 행 수 그대로
def test_link_todo_creates_running_run(self):  # link_todo 후 VIEW 에 1건, todos.status == 'doing'
def test_sweep_keeps_sessions_with_runs(self):  # Review Focus 4: 8일 지난 ended 세션 2개 중 수행 있는 1개만 남고 예외 없음
def test_release_finishes_runs_not_todo(self): # 세션 종료 → 수행 done, 할일 status 그대로
```

- [ ] **Step 2:** FAIL → **Step 3:** 구현 → **Step 4:** `python3 -m tests` 전체. 기존 실패 8개(worktrees·merge·release 프로세스 탐지, session_results) 외 새 실패 없음.
- [ ] **Step 5: Commit** `refactor: session_todos 를 수행 행 VIEW 로`

### Task 6: 세션 카테고리와 세션 자동 분류 제거

**Files:**

- Modify: `app/db.py` — `_drop_session_category(con)`: `ALTER TABLE sessions DROP COLUMN category_id`(있을 때만).
- Modify: `hooks/dash_hook.py:64-72` — `_auto_classify` 호출과 함수 제거.
- Modify: `app/services/auto_classify.py` — `auto_classify_session` 과 세션 전용 코드 제거. `category_for_new_todo`(spawn 새 할일)는 유지.
- Modify: `app/repositories/sessions.py` — `_inherit_category` 제거. 세션 category 를 읽고 쓰는 조회 정리.
- Modify: `static/js/sessions.js:730-734, 793-805` — 할일 없는 세션의 카테고리 표시와 카테고리 선택지 제거(할일 선택만 남김). `static/js/usage.js:682` — 세션 줄 카테고리 표시 제거.
- Modify: `dash.py:326` — `auto-classify` 명령에서 세션 대상 제거.
- Test: `tests/test_auto_classify.py`·`test_hook.py`·`test_sessions.py` 조정, 관련 node 점검(`session_classify_notice_check.mjs` 등) 갱신 또는 삭제.

- [ ] **Step 1:** `test_session_has_no_category_column`, `test_hook_does_not_classify_session` 작성 → FAIL
- [ ] **Step 2:** 구현 → **Step 3:** `python3 -m tests` 전체(기존 8개 외 새 실패 없음)
- [ ] **Step 4: Commit** `refactor: 세션 카테고리·자동 분류 제거`

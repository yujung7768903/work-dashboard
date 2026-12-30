# 할일 진행 지도 — 단계·세부 할일·수행 재설계

## 왜

- 진행률이 "진행률 없음"으로 자주 뜬다. 진행률이 보조 세션의 자기 보고(`manager.py 상태 진행 <퍼센트>`)에만 기대고, 무엇 대비 몇 % 인지 기준(계획)이 없다.
- 예전 진행 단계(단계 행 `todos.role='step'`)는 계획이 아니라 매니저가 보조에게 보낸 요청 기록이라 읽기 어려웠다. 표시는 이미 걷어냈다(`f30be98`).
- 조사를 시키면 실패한 출처를 그냥 넘기거나 10건·제목만 보고 끝낸다.
- 병렬로 빨리 할 수 있는 일을 순서대로 하나씩 한다.

## 목표

- 할일을 시작하면 세션이 **첫 행동으로 계획을 등록**한다: 단계(카테고리로 분류) → 세부 할일 → 선행 관계 → 누가 수행할지(계획된 수행 행).
- 할일 상세 창 **개요 탭 맨 위**에 진행 지도를 그린다. 가로축은 시간, 컨테이너(단계 카드)와 화살표.
- 진행률 = 계획된 세부 할일 중 끝난 비율. 계획이 늘면 진행률이 떨어진다(의도된 동작, 사용자 결정).
- 세부 할일마다 사용자가 확인·결정을 할 수 있다.
- 단계별 지침을 계획 스킬의 카테고리별 참고 파일로 두고 다듬어 간다.

## 하지 않는 것

- 계획을 사용자 승인 뒤에 시작하지 않는다. 바로 시작하고, 사용자는 지도를 보고 수정 요청한다.
- 병렬 이유·대기(waiting) 상태는 저장하지 않는다. 필요해지면 추가한다.
- 단순 질문·논의는 할일로 등록하지 않는다. 애매하면 사용자에게 묻는다.

## 실패로 보는 것

- 지도가 저장된 상태와 어긋난다(끝났는데 진행 중, 답했는데 대기 등). 그래서 계산할 수 있는 것은 저장하지 않는다.
- 실패·건너뜀이 완료 속에 묻힌다.

## 용어

| 용어 | 뜻 |
| --- | --- |
| 단계 (`todo_stages`) | 할일 안의 작업 묶음. 카테고리 하나로 분류 |
| 카테고리 (`stage_categories`) | 기획·조사·분석·설계·디자인·제작·디버깅·QA·문서작성 (9개 고정) |
| 세부 할일 (`stage_items`) | 수행의 가장 작은 단위. 계획의 영역(무엇을) |
| 수행 (`stage_item_runs`) | 세부 할일을 실제로 한 번 돌린 것(누가·언제·어디서·어떤 모델). 계획 시점에 `planned` 로 미리 만든다 |
| 실행 주체 | Claude 세션(`session_id`) 또는 그 안의 서브에이전트(`session_id` + `agent_ref`) 또는 외부 도구(codex·ChatGPT) |
| 하위 할일 (`todos.parent_id`) | 독립된 할일. 자기 단계를 따로 가지고 상위 할일 지도에는 나오지 않는다 |

기획 = 무엇을·왜, 설계 = 어떻게. 반영·사용자 결정 대기는 단계가 아니라 상태다. "기존 세션/새 세션" 구분은 두지 않는다(기준이 상대적이라 깨진다).

## 데이터 모델

ERD: 대화에서 draw.io 로 확인한 재설계 ERD. 저장소 DB(`~/.claude/work-dashboard/dash.db`, SQLite)에 추가한다.

```sql
CREATE TABLE stage_categories(
  code TEXT PRIMARY KEY,          -- plan research analysis architecture design build debug qa docs
  name TEXT NOT NULL);

CREATE TABLE todo_stages(
  id INTEGER PRIMARY KEY,
  todo_id INTEGER NOT NULL REFERENCES todos(id) ON DELETE CASCADE,
  category_code TEXT NOT NULL REFERENCES stage_categories(code),
  title TEXT NOT NULL,
  seq INTEGER NOT NULL,
  created_at TEXT NOT NULL,
  UNIQUE(todo_id, seq));

CREATE TABLE stage_items(
  id INTEGER PRIMARY KEY,
  stage_id INTEGER NOT NULL REFERENCES todo_stages(id) ON DELETE CASCADE,
  title TEXT NOT NULL,
  seq INTEGER NOT NULL,
  target_count INTEGER CHECK(target_count IS NULL OR target_count > 0),
  skip_reason TEXT,               -- 건너뛰기로 한 계획 결정
  created_at TEXT NOT NULL,
  UNIQUE(stage_id, seq));

CREATE TABLE item_dependencies(
  item_id INTEGER NOT NULL REFERENCES stage_items(id) ON DELETE CASCADE,
  after_item_id INTEGER NOT NULL REFERENCES stage_items(id) ON DELETE CASCADE,
  PRIMARY KEY(item_id, after_item_id),
  CHECK(item_id <> after_item_id));
-- 트리거: 두 항목이 같은 할일 소속이어야 한다. 순환은 등록 함수가 같은 트랜잭션에서 검사.

CREATE TABLE stage_item_runs(
  id INTEGER PRIMARY KEY,
  item_id INTEGER NOT NULL REFERENCES stage_items(id) ON DELETE CASCADE,
  purpose TEXT NOT NULL DEFAULT 'primary' CHECK(purpose IN ('primary','cross_check','retry')),
  status TEXT NOT NULL DEFAULT 'planned' CHECK(status IN ('planned','running','done','failed','cancelled')),
  executor TEXT CHECK(executor IN ('session','subagent','external')),  -- planned 에서만 NULL 허용(실행 주체 미정)
  provider TEXT,                  -- anthropic, openai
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
  CHECK(executor IS NULL OR executor <> 'subagent' OR agent_ref IS NOT NULL));
CREATE UNIQUE INDEX one_running_primary ON stage_item_runs(item_id, purpose) WHERE status = 'running';

CREATE TABLE item_asks(
  id INTEGER PRIMARY KEY,
  item_id INTEGER NOT NULL REFERENCES stage_items(id) ON DELETE CASCADE,
  run_id INTEGER REFERENCES stage_item_runs(id),   -- 답을 돌려보낼 수행
  kind TEXT NOT NULL CHECK(kind IN ('decision','confirm')),
  question TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'open' CHECK(status IN ('open','answered','cancelled')),
  answer_option_id INTEGER REFERENCES ask_options(id),
  answer_text TEXT, answered_via TEXT, answered_at TEXT, delivered_at TEXT,
  version INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  CHECK(status <> 'answered' OR answered_at IS NOT NULL));
CREATE UNIQUE INDEX one_open_ask ON item_asks(item_id) WHERE status = 'open';

CREATE TABLE ask_options(
  id INTEGER PRIMARY KEY,
  ask_id INTEGER NOT NULL REFERENCES item_asks(id) ON DELETE CASCADE,
  seq INTEGER NOT NULL,
  label TEXT NOT NULL,
  detail TEXT,
  recommended INTEGER NOT NULL DEFAULT 0 CHECK(recommended IN (0,1)),
  UNIQUE(ask_id, seq));
```

### 저장하지 않고 계산하는 것

| 값 | 계산 |
| --- | --- |
| 세부 할일 상태 | `skip_reason` 있으면 건너뜀 · 수행 없음/전부 planned 면 대기 · running 있으면 진행 중 · 마지막 primary/retry 수행이 done/failed 면 그 값 |
| 사용자 결정 대기 | 열린 `item_asks` |
| 시작 가능 | 선행 항목이 모두 끝남(완료·건너뜀) |
| 단계 시작·종료 | 세부 할일 수행의 최소 `started_at` · 모두 끝났을 때 최대 `completed_at` |
| 진행률 | 끝난(완료·실패·건너뜀) 세부 할일 / 전체 세부 할일. 할일 단위와 단계 단위 둘 다 |
| 지도의 열(시간) | 카드끼리 선행 관계의 가장 긴 경로 길이 |
| 교차 검증 | 한 항목에 `cross_check` 수행이 있음. 결과가 다르면 `item_asks`(decision)를 만든다 |
| 조사 누락 | `done_count < target_count` 인데 done |

### ACID

- **원자성**: 계획 등록(단계·항목·선행·계획된 수행)·수행 상태 변경·답 저장과 재개는 각각 한 트랜잭션.
- **일관성**: FK(`PRAGMA foreign_keys=ON`, 이미 켜 있음)·CHECK·부분 UNIQUE·같은 할일 트리거. 파생 값은 저장하지 않는다.
- **격리성**: 대시보드와 매니저가 같은 DB 에 쓴다. 쓰기는 `BEGIN IMMEDIATE`. 답하기와 질문 취소가 겹치면 `UPDATE … WHERE id=? AND status='open' AND version=?` 로 먼저 반영된 쪽만 이긴다. 쓰기 함수는 대시보드 `app/` 한 곳에 두고 매니저는 그것을 import 한다(지금 `core/tasks.py` 가 `app.db` 를 import 하는 방식).
- **지속성**: WAL 유지. 답 저장처럼 잃으면 안 되는 쓰기는 `synchronous=FULL`.

## 지우는 것 (이관 뒤)

- `todos.role='step'` 단계 행과 `step_by/step_result/step_unblock` 칸.
- `todos` 의 결정용 `mgr_*` 칸(선택지·답·전달 관련). 단계 행이 아닌 최상위 할일의 결정 칸도 `item_asks` 로 옮길 수 있는지 구현 계획에서 확인한다 — 최상위 할일에 열린 결정이 있으면 그 할일에 "기획" 단계·항목 하나를 만들어 붙인다.
- `todos.mgr_after_ids`(선행 할일, 4건)·`mgr_steps`(예전 진행 단계 JSON): 이관 없이 삭제.
- `edges` 의 `relation='parent'` 92건(`parent_id` 사본). 원천은 `parent_id` 하나.
- `session_todos` 테이블 → 같은 이름의 **VIEW** 로 바꾼다(수행 행 ⋈ 세부 할일 ⋈ 단계에서 `session_id` 있는 것, 세션·할일별 최초 시각). 읽는 곳(약 40곳)은 그대로 두고 쓰는 곳(`sessions.link_todo`, `todo_merge`, `spawn_link`)만 고친다. `graph_edges` 의 performs 도 따라온다. 세 독립 검토가 같은 결론(12-20, 사용자 승인).
  - 조건 1: 세션이 할일을 맡는 순간(`todo_start`, `spawn`, `link-todo`) 같은 트랜잭션에서 수행 행을 만든다. 계획이 없으면 기획 단계 "계획 세우기" 항목을 만들어 붙인다. 계획을 세우는 세션은 자기 몫 계획 행에 자기 `session_id` 를 넣는다.
  - 조건 2: `sessions.sweep`(sessions.py:480)은 수행 행이 있는 세션을 지우지 않는다(FK 오류 방지).
  - 조건 3: 보조 종료 처리(매니저 `finish_session_todos`, 대시보드 `release._finish_todos`)는 할일이 아니라 그 세션의 수행 행만 끝낸다.
- `sessions.category_id` 와 세션 자동 분류(`auto_classify.auto_classify_session`, `dash_hook._auto_classify`). 카테고리는 할일에만 둔다. 할일 없는 세션은 분류하지 않는다.

## 이관

- 단계 행의 열린 결정·확인 21건(결정 6·확인 15) → 그 할일에 단계·항목을 만들고 `item_asks`(+`ask_options`)로 옮긴다.
- 끝난 단계 행 65건, `edges` parent 92건, `mgr_after_ids` 4건은 옮기지 않고 지운다(사용자 승인 12-20).
- 기존 `session_todos` 179건 → 할일마다 "이전 기록" 단계 하나·항목 하나, 세션마다 done 수행 행 하나(시각은 연결 시각). 이 단계는 지도·진행률에서 빼고 세션 탭·이력에만 쓴다(사용자 승인 12-20).
- 이관은 한 트랜잭션, 실행 전 DB 백업.

## 흐름

1. 요청이 오면 linker 가 판정한다: **할일 아님(질문·논의)** / 기존 할일의 일부 / 같은 할일 이어서 / 새 할일. 확신이 낮으면 사용자에게 묻는다.
2. 할일을 맡은 세션은 **첫 행동으로 계획을 등록**한다. 작은 일도 "제작 › 수정" 같은 한 단계·한 항목. 계획된 수행 행이 세션과 할일의 연결이 된다.
3. 매니저가 보조를 띄울 때는 그 항목의 수행 행을 함께 만든다. 계획 행이 있으면 그 행을 채워 running 으로 바꾸고, 없으면 새로 만든다. 실행 주체가 미정인 계획 행은 지도에서 "미정" 줄에 그린다.
4. 수행하면서 수행 행을 채운다(시작·끝·결과·실패 이유·확인 건수). 요청이 바뀌면 세부 할일을 추가한다.
5. 확인·결정은 항목에 `item_asks` 로 건다. 답은 `run_id` 의 세션으로 전달한다(기존 answer-send 경로를 새 테이블로).

등록·갱신 명령은 `dash.py plan …`(대시보드)으로 둔다. 매니저의 `--step`·단계 행 생성 코드는 지운다. 구체적인 명령 모양은 구현 계획에서 정한다.

## 화면 — 진행 지도

- 위치: 할일 상세 창 **개요 탭 맨 위**. 위에 진행률.
- 가로축 = 시간(선행 관계로 계산한 열). 같은 열에 선행 관계 없이 놓인 것은 병렬 가능. 열마다 위에서부터 채운다.
- 카드 = **단계 × 실행 주체**. 같은 단계라도 실행 주체가 다르면 카드가 나뉜다(외부 도구는 provider 가 다르면 다른 실행 주체). 카드 안에 세부 할일이 줄로 들어간다. 계획만 있고 실행 주체가 아직 없으면 계획된 수행 행 기준.
- 화살표 = **선행 관계**. 카드 안 항목 사이에 하나라도 있으면 카드끼리 화살표 하나. 지도 머리의 전환 버튼으로 항목 단위. 다른 카드를 거쳐 이미 이어진 카드 쌍에는 긋지 않는다. 화살표는 오른쪽으로만 간다 — 카드끼리 서로 기다리면 카드를 시간 순으로 나눈다. 열을 건너뛰는 화살표는 사이 카드 아래로 지나간다.
- 실행 주체 구분: 세션·서브에이전트·외부 도구를 색·라벨로. 세션끼리는 세션 id 앞 8자로(세션 이름은 `#id | 할일 제목` 이라 한 할일의 세션끼리 같다). 외부 도구는 provider·model.
- 항목 상태 표시: 대기·진행 중·완료·실패(이유)·건너뜀(이유)·결정 대기. 조사 항목은 `done_count/target_count`.
- 교차 검증은 한 항목에 수행 여러 개로 표시.
- 디자인 참고: 사용자가 보여 준 CI 파이프라인 그림(카테고리 컨테이너 + 항목 줄 + 곡선 화살표).

## 단계별 지침

- 계획 스킬 하나(`plan`)에 카테고리별 참고 파일 `references/<category>.md`. 세션은 계획할 때 해당 카테고리 파일만 읽는다.
- 첫 파일은 조사: 출처마다 세부 할일 하나, 목표 건수 필수, 실패는 실패로 남기고 넘어가지 않는다.
- 병렬 기준: 선행 관계가 없는 항목은 병렬로 둔다(기본). 순서대로 하려면 선행 관계를 건다.

## 접근 방식 (검토한 것)

| 안 | 내용 | 결과 |
| --- | --- | --- |
| 단계 행 = 카드 | 실행 주체마다 단계 행 | 기각. 계획 시점에 실행 주체를 모르고, 넘겨받을 때 행을 쪼개야 한다 |
| 실행 줄 테이블(`runs`/`todo_lanes`) | 할일별 실행 줄을 계획 | 기각. "기존/새 세션" 기준이 깨지고, 수행 행으로 충분 |
| 열 번호(`col`/`row`) | 위치를 숫자로 저장 | 기각. 화살표 근거가 없다 |
| **단계 = 계획 단위, 카드 = 계산, 수행 = 별도 행, 선행 = 별도 테이블** | | **채택** |

## 판단으로 정한 것 (빌더 검토 반영)

- `todos.status` 는 계속 저장한다(사용자가 남은 항목이 있어도 접을 수 있다). 세부 할일이 다 끝났는데 할일이 열려 있으면 지도에 "완료 처리 필요"를 표시한다.
- 최상위 매니저 할일(사용자가 직접 할 일·결정, 마감·미루기 칸)은 이번에 건드리지 않는다. 단계 행의 결정·확인만 옮긴다. (사용자 승인 12-20)
- 두 세션이 같은 할일을 잡는 것은 지금처럼 DB 로 막지 않는다. 항목 단위로만 running 수행 하나를 보장한다.

## 빌더 몫

- 지도 레이아웃 세부(간격·곡선·펼치기 방식), 색.
- `dash.py plan` 명령 인자 모양.
- linker 프롬프트의 "할일 아님" 판정 문구와 기준값.
- 최상위 할일의 결정 칸 이관 방식 세부.

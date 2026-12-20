# 진행 지도 B — 매니저 전환 Implementation Plan

**Goal:** 단계 행(`todos.role='step'`)을 없앤다. 결정·확인은 세부 할일의 `item_asks` 로, 보조 띄우기는 수행 행으로, 보조 종료는 수행 행만 끝낸다.

**Spec:** `docs/superpowers/specs/2026-12-20-progress-map-design.md` · 앞 계획: `2026-12-20-progress-map-a-db.md`

## 설계 결정

- **매니저 행 = 알림 봉투, `item_asks` = 질문 기록.** 매니저의 알림·상기·보류·재알림·전달 흐름(`tasks` 뷰 위 수십 곳)은 그대로 둔다. 세션이 할일을 맡은 상태에서 남긴 결정·확인은
  - 매니저 행(봉투): `role='ask'`(트리·후보에서 숨김, 기존 `role` 숨김 규칙 재사용), `mgr_ask_id` → `item_asks.id`. `parent_id` 는 질문이 걸린 할일(매니저 root_of·하위 롤업이 씀), `edges` 없음.
  - `item_asks`: 그 세션의 running 수행 항목(없으면 `claim` 항목)에 `open_ask(run_id=…)`. 항목에 이미 열린 질문이 있으면 같은 단계에 질문 제목의 항목을 하나 더 만든다.
  - 봉투의 답·닫힘·전달 → `item_asks` 반영은 대시보드 트리거 하나(`manager_ask_sync`)가 맡는다. 매니저의 모든 쓰기 경로(answer·confirm·reopen·close·auto_confirm·뷰 트리거)를 빠짐없이 덮는 유일한 지점.
- 최상위 매니저 할일(세션 할일 없음)은 그대로.
- `todos.role` 칸은 남긴다 — `role='feedback'`(매니저 보조 피드백 기록)이 쓴다.
- `todos.mgr_after_ids` 는 남긴다 — 매니저 `task defer`(미루기)·선행 대기가 쓰고, 사용자 결정 "최상위 할일 mgr_* 칸(마감·미루기) 유지"와 충돌.
- `edges relation='parent'` 는 단계 행에 닿는 것만 지운다(92건 중 86건). 나머지 6건은 트리 읽기(lineage·todo_tree·graph)의 정본이라 둔다.

## 파일

대시보드

| 파일 | 변경 |
| --- | --- |
| `app/progress/manager_asks.py` (새) | `attach_ask(con, envelope_id, claude_session_id, kind, question, options=None, recommend=None) -> int \| None`, `ask_path(con, envelope_id) -> dict \| None`, `envelope_ids(con, todo_id) -> list[int]`, `question_item(con, todo_id, title) -> int` |
| `app/db.py` | `MANAGER_TASK_PLAIN` 에서 `steps` 빼고 `ask_id` 추가, `STEP_COLUMNS`·`ROLE_STEP` 제거, `ROLE_ASK`, 트리거 `manager_ask_sync`, 1회 이관 `_progress_manager_cutover`(meta `progress_manager`, 직전 백업) |
| `app/services/spawn_link.py` | `_spawn_step` 제거, `on_spawn(..., item_id=None)` — 항목이면 planned 수행 `start_run`(없으면 새 running), 아니면 `link_todo`(claim) |
| `app/services/task_steps.py` → `app/services/ask_titles.py` | `with_task(con, item)` 가 봉투의 `ask_id` 로 "할일 › 단계 › 항목" 제목 |
| `decision_answer.py`·`task_report.py`·`manager_panel.py` | `task_steps` → `ask_titles`, 할일의 결정 = 봉투 `envelope_ids` |
| `candidates.py`·`lineage.py`·`planning.py`·`todo_tree.py`·`static/js/tree.js` | 단계 행 분기·주석 제거 |

매니저(`~/work/manager`, 브랜치 `progress-cutover`)

| 파일 | 변경 |
| --- | --- |
| `core/tasks.py` | `_place` → `attach_ask`, `ROLE_STEP`·`task_of`·뷰 트리거 `step_result`·`set_steps`·`steps_list`·`check_steps`·`parse_step`·`current_step`·`infer_steps` 제거, `finish_session_todos` → `finish_session_runs` |
| `manager.py` | `--step`·`--steps`·`backfill-steps` 제거, `spawn --item`, 보조 종료 출력 |
| `core/candidates.py` | `spawn_queue.item_id` |
| `core/stale_step.py`·`core/precheck.py` | `steps` 읽기 제거 |
| `sessions/reap.py` | `finish_session_runs` |

## 테스트

- 대시보드 `tests/test_progress_manager_asks.py`: attach(running 항목·claim 항목·열린 질문 충돌 시 새 항목·할일 없는 세션은 None), 트리거(답·확인·무효·다시 열기·전달), ask_path.
- `tests/test_progress_cutover.py` 추가: 열린 단계 행 → 봉투+item_asks(선택지·추천), 끝난 단계 행·단계 edges 삭제, 단계 행 수행 기록 → 상위 할일로, 칸 삭제, 두 번 돌려도 같음, 백업.
- `tests/test_spawn_link.py`: `item_id` 로 planned 수행 시작, 없으면 claim.
- 매니저 `tests/test_tasks.py`: ask 가 봉투+item_asks, 단계 행 없음, 보조 종료가 수행만 끝냄, `spawn --item` 이 대기열·_launch 로 전달.

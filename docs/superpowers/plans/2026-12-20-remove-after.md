# 선행 할일 삭제 · 외부 조건 blocked Implementation Plan

**Goal:** 선행 할일 관계(mgr_after_ids)를 없애고, 외부 조건(`--prereq`)을 원래 할일의 `blocked=external` 과 조건 맥락 한 줄로 바꾼다.

**Spec:** `docs/superpowers/specs/2026-12-20-linker-ranker-tracker-design.md` 의 선행 할일 삭제 절, 정한 것의 외부 조건 항목

## 설계 결정

- 외부 조건은 `blocked='external'`. 조건 글은 todo_contexts 에 `source=manager`, `[조건] <글>` 로 한 줄
- 거는 곳: `task add|update|ask --prereq '<조건>'`. 푸는 곳: `task unblock <id> [사유]`. 조건 확인은 tracker 몫
- 풀면 `blocked`·`notified_at` 을 비워 처음 알리는 건처럼 다시 나온다
- `blocked=external` 은 알림·상기·결정 대기·후보에서 빠진다(예전 선행 대기 자리). 주기 유효성 확인(sweep)에는 든다
- 화면: 매니저 탭 줄 상태 external, 트리 목록·지도의 "외부 조건 대기" 칩, 할일 상세의 외부 조건 칸(`[조건]` 맥락)
- `--prereq-at` 은 없앤다. 날짜가 조건이면 조건 글에 적는다
- 글 가드("끝나면·뒤")는 남기고 `--after` 안내만 뺀다. `--prereq` 또는 `--no-prereq` 를 받는다
- `task backfill-after` 는 선행 할일을 거는 명령이라 통째로 없앤다
- `task check-blocked` 의 id 목록은 `tasks.parse_ids` 로 읽는다(`parse_after` 이름만 바꿈)
- 대시보드 그래프의 선행 연결(edges precedes)은 이번 범위 밖. 남긴다

## 이관 (대시보드 `app/db.py`)

- 조건: `todos.mgr_after_ids` 칸이 있을 때 한 번
- 순서: 쓰기 잠금(BEGIN IMMEDIATE) → 백업(`<db>.bak-after-<시각>`) → 칸 값 덤프(`<백업>-after-ids.json`) → 옮기기 → 칸 삭제
- 열린 할일 중 아직 끝나지 않은 "조건 확인" 할일(`mgr_source='prereq'`) 뒤에 선 것 → `blocked=external` + `[조건] …` 맥락. 그 확인 할일은 invalid 로 닫음
- 원래 할일이 이미 permission 막힘이면 external 로 바꾸지 않고 조건 맥락만 남김
- 끝에 열린 채 남은 `mgr_source='prereq'` 할일도 invalid 로 닫음
- 칸 값이 모두 비었으면 백업·덤프 없이 칸만 삭제
- 나머지 관계는 칸과 함께 버림
- 매니저 `task_defers.expire_at` 은 매니저가 표를 열 때 칸이 있으면 지움

## 파일

대시보드

| 파일 | 변경 |
| --- | --- |
| `app/db.py` | `after_ids` 뷰 칸 삭제, 이관 함수 |
| `app/services/manager_panel.py` | 선행 대기 칸(waits)·`_prereqs` 삭제, external 상태 추가. `task_item` 은 줄 케밥이 써서 남김 |
| `app/services/candidates.py` | 선행 판정 대신 `mgr_blocked` external |
| `app/services/todo_merge.py` | after_ids 옮기기 삭제 |
| `app/services/prereq_action.py`·`static/js/prereq.js` | 삭제 |
| `server.py`·`static/js/{api,manager,sessions}.js`·`index.html`·`app.css`·`lang/*.json` | 선행 대기 화면·API 삭제 |
| 테스트 | 선행 대기 확인 삭제, 이관 확인 추가 |

매니저(`~/work/manager`, 브랜치 `no-after`)

| 파일 | 변경 |
| --- | --- |
| `core/tasks.py` | after 함수 삭제, `BLOCKED_EXTERNAL`·`block_external`·`unblock`, expire_at 삭제 |
| `manager.py` | `--after`·`--prereq-at`·`backfill-after` 삭제, `task unblock`, 선행 대기 표시 삭제 |
| `core/decision_gate.py`·`core/candidates.py`·`retro/memory_check.py` | 선행 대기 판정 → external |
| `core/defer_said.py`·`hooks/defer_guard.py` | `--after` 안내 삭제 |
| `CLAUDE.md`·`README.md` | 관련 문장만 |

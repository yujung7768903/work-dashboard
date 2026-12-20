# context · ranker · 대기열 Implementation Plan

**Goal:** 할일 맥락(todo_contexts)을 쌓고, ranker 가 단계 1~4 와 줄 자리를 정하고, 매니저가 유효 우선순위·queue_pos 순으로 줄 세운다.

**Spec:** `docs/superpowers/specs/2026-12-20-linker-ranker-tracker-design.md` 의 context·ranker·대기열 절

## 설계 결정

- 열린 할일 = `status NOT IN ('done','invalid')`. 상태 칸 통합 작업과 겹치지 않게 다른 상태 비교는 하지 않는다
- 새 할일의 `queue_pos` 는 INSERT 트리거가 맨 뒤(최댓값+1)로 채운다. 대시보드·매니저 어느 입구로 만들어도 같다
- 유효 우선순위는 매니저 연결에 SQL 함수 `eff_priority(priority, due_at)` 로 등록해 `PRIORITY_ORDER` 에서 쓴다
- 마감 하한의 영업일은 주말만 뺀다(공휴일 미반영)
- ranker 는 같은 단계만이 아니라 열린 할일 전체 줄(단계·제목·마지막 이유)을 넘긴다. 단계를 모르는 채로 한 번만 부르기 위함
- `before` 가 같은 단계의 열린 할일이 아니면 맨 뒤로 본다
- 재판정 대상: 판정 기록이 없거나, 우선순위 미정이거나, 자기·상위 할일의 맥락 시각 > 마지막 판정 시각. `dash.py rank --stale` 이 전부 차례로 판정
- 끼울 자리에 틈이 없으면(앞뒤 값이 같거나 중간값이 어느 한쪽과 같음) 그 단계를 1,2,3… 으로 다시 번호 매긴 뒤 끼움
- 같은 단계로 다시 판정되고 before 가 null 이면 자리를 그대로 둠
- 매니저는 `tasks.add` 한 곳에서 맥락을 남기고 rank 를 띄우고 기다리지 않음. 실패한 건은 `rank --stale` 이 다시 잡음
- note·mgr_detail → context 이관은 사용자 확인이 필요해 이번 범위에서 뺀다

## 파일

대시보드

| 파일 | 변경 |
| --- | --- |
| `app/ranking/schema.py` (새) | todo_contexts·todo_rankings·`todos.queue_pos`·INSERT 트리거, 기존 할일 queue_pos 채우기 |
| `app/ranking/contexts.py` (새) | `add(con, todo_id, source, body)`·`for_todo` |
| `app/ranking/queue.py` (새) | `deadline_floor`·`effective_priority`·`place`·`defer_pos` |
| `app/ranking/ranker.py` (새) | `facts`·`prompt`·`ask`·`parse`·`rank`·`stale_ids` |
| `app/db.py` | `_migrate` 에서 schema 호출, manager_tasks 뷰에 queue_pos, 뷰의 기본 우선순위 2 제거 |
| `dash.py` | `context add`·`rank` |

매니저(`~/work/manager`, 브랜치 `ranker`)

| 파일 | 변경 |
| --- | --- |
| `core/ranker.py` (새) | `dash.py rank`·`context add` 호출 |
| `core/tasks.py` | `PRIORITY_ORDER`, `eff_priority` 등록, `defer` 가 queue_pos 를 같은 단계 맨 뒤로, 기본값 2·개선 후보 1 제거 |
| `manager.py` | task add 뒤 rank, update 의 제목·상위 변경 시 context + rank |
| `intake/scan.py`·`intake/jira_done.py`·`core/candidates.py` | 고정 우선순위 대신 rank |
| `CLAUDE.md` | 사용자 할일 절에 context·rank 규칙 |

## 순서

1. 대시보드 schema·contexts·queue + 테스트
2. ranker + CLI + 테스트(모델 가짜)
3. 매니저 PRIORITY_ORDER·defer·rank 호출·고정값 제거 + 테스트
4. 사본 DB 로 실제 rank 한 번

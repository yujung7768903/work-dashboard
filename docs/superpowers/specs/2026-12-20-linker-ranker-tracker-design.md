# 할일 접수·우선순위·상태 갱신 설계 (linker · ranker · tracker)

## 왜

- 단순 질문·논의까지 할일로 등록됨. linker 판정이 할일을 만든 뒤에 돌거나 아예 안 돎
- 우선순위를 정하는 곳이 넷(매니저 세션·자동 수집 모델·코드 기본값·화면)이고 기준이 제각각. 열린 할일 49건 중 36건이 기본값 2
- 이미 병합·배포로 끝난 일을 계속 물음. 상태를 맞추는 조각(fresh_state·stale_step·jira_done)이 흩어져 증상만 막음
- "미뤄도 돼"가 선행 할일 칸(mgr_after_ids)에 기대고 있어, 선행 관계를 없애기로 한 결정과 충돌

## 목표 / 비목표

- 목표: 요청 → linker → ranker → 대기열의 한 흐름. 모든 입구(매니저 요청·자동 수집·Jira)가 이 흐름을 거침
- 목표: 끝난 일은 근거를 찾아 스스로 닫음
- 비목표: 세부 할일(stage_items) 단위 우선순위. 세부 할일 순서는 진행 지도의 계획이 정함

## 흐름

```text
요청 / 자동 수집 / Jira
  → linker   할일인가(아님·애매는 거절) → 기존 할일인가 새 할일인가 → 어디에 붙나
  → ranker   우선순위 1~4 와 이유
  → 대기열   우선순위 높은 순, 같은 우선순위는 들어온 순
tracker (근무 중 점검마다)
  → 사실 조회로 끝난 할일을 닫음 → 맥락이 바뀐 할일만 ranker 에 넘김
```

## linker (할일 생성 전 판정)

- 이미 구현됨: `dash.py link-judge --check`(종료 코드 0 할일·3 아님·4 애매), 매니저 `task add` 가 생성 전에 부름
- 아님·애매는 등록 거절. 애매하면 매니저가 사용자에게 묻고 `--todo` 로 다시 등록

## context (할일 맥락)

```sql
CREATE TABLE todo_contexts(
  id INTEGER PRIMARY KEY,
  todo_id INTEGER NOT NULL REFERENCES todos(id) ON DELETE CASCADE,
  body TEXT NOT NULL CHECK (length(trim(body)) > 0),
  source TEXT NOT NULL CHECK (source IN ('user', 'manager', 'linker')),
  created_at TEXT NOT NULL
);
CREATE INDEX todo_contexts_todo ON todo_contexts(todo_id, created_at);
```

- 할일별. 덮어쓰지 않고 한 줄씩 쌓음
- 대화에서 나온 배경·목표·추가 요구는 매니저가 한 줄로 남김
- "맥락이 바뀐 시각" = `MAX(created_at)`. 저장하지 않음
- 이관: 열린 할일의 메모(note)·상세(mgr_detail)에서 모델이 핵심만 한두 줄로 옮김. 옮길 목록을 사용자에게 한 번 보여준 뒤 반영
  - note 칸은 삭제
  - mgr_detail 도 삭제. 질문 본문은 todo_asks.question 으로 옮김

## ranker (우선순위)

```sql
CREATE TABLE todo_rankings(
  id INTEGER PRIMARY KEY,
  todo_id INTEGER NOT NULL REFERENCES todos(id) ON DELETE CASCADE,
  priority INTEGER NOT NULL CHECK (priority BETWEEN 1 AND 4),
  reason TEXT NOT NULL,
  created_at TEXT NOT NULL
);
```

- 입력: 제목, context 전체, 상위 목표(제목·우선순위·context), 관련 할일, 마감, 지금 진행 중·막힌 일
- 출력: 단계 1 낮음 · 2 보통 · 3 급함(마감 영업일 2일 안·장애·운영 영향) · 4 매우 급함(지금 장애) + 그 단계 안에서 끼울 자리(`before` 할일 id, 없으면 맨 뒤) + 이유 한 줄
  - 단계는 1~4 를 벗어나지 않음. 기존 할일과의 비교는 끼울 자리로 표현
  - 같은 단계 열린 할일 목록(제목·이유)을 함께 넘김
  - `todos.priority`·`queue_pos` 를 바꾸고 todo_rankings 에 한 줄 남김
- 도는 때(그 할일 한 건만)
  - 할일을 만들 때
  - 자기 또는 상위 목표의 맥락 시각 > 마지막 판정 시각 (tracker 가 골라 넘김)
  - 사용자가 숫자 없이 급함을 말할 때: 매니저가 user context 를 남기고 즉시 부름
- 사용자가 숫자·마감을 직접 말하면 매니저가 `task update --priority`·마감 옵션으로 즉시 반영. ranker 를 거치지 않음
- 사용자 값과 ranker 값을 구분하지 않음. 다음 판정 때 ranker 가 올리거나 내릴 수 있음
- 없앰: 코드 기본값(2·개선 후보 1·Jira 2), 자동 수집의 고정 우선순위(권한 막힘 3 포함), 매니저 세션의 임의 `--priority`
- 모델 호출이 실패하면 우선순위는 그대로 두고 다음 주기에 다시 시도

## 대기열

- 정렬: `유효 우선순위 DESC, queue_pos, id`
- 유효 우선순위 = max(priority, 마감 하한). 계산값이라 저장하지 않음
  - 마감까지 영업일 2일 이내 → 최소 3
  - 마감 지남 → 4
- `queue_pos` REAL: 줄 위치. 새 할일 기본은 맨 뒤(최댓값+1), ranker 가 끼울 자리를 주면 앞뒤 값의 중간
- "미뤄도 돼"(`task defer`): queue_pos 를 같은 단계 최댓값+1 → 같은 단계 줄의 맨 뒤
- 권한 막힘이 맨 앞, 확인만인 건 한 단계 위로 치는 기존 규칙은 유지

## tracker (상태 갱신)

- 근무 중 점검마다(9분) 돎. 순서: 끝남 판정 → 맥락 바뀐 할일 ranker 호출
- 끝남 근거
  - 운영 배포가 있는 저장소의 일: 운영 배포 완료
  - 그 밖의 일: PR 병합
  - 보조 완료 보고, Jira 완료, 진행 지도의 모든 세부 할일 완료
- 근거를 찾으면 바로 닫고 다음 답에 "N건 닫음"과 근거를 한 줄씩 알림
- fresh_state·stale_step·jira_done 의 끝남 판정은 tracker 로 모음

## 상태 칸 하나로

- 할일 상태는 할일마다 하나. 매니저 할일·대시보드 할일을 구분하지 않음. 대시보드는 보여주기만 하고, 관리는 사용자와 매니저가 함
- `status`: todo · doing · pending_decision · pending_confirm · done · invalid
- `mgr_status`·`mgr_kind` 삭제. 매니저는 `status` 를 읽고 씀
- 이관: mgr_status 가 있으면 그 값을 우선
  - decision + open → pending_decision, confirm → pending_confirm, invalid → invalid, done → done
  - action + open → 진행 중 수행이 있으면 doing, 없으면 todo
- 세부 할일 상태(계산값)도 같은 말로: todo · doing · pending_decision · pending_confirm · done · failed · skipped

## 질문 한 테이블로 (todo_asks)

- `item_asks` 를 `todo_asks` 로 넓힘: `todo_id` 필수, `item_id` 는 세부 할일에 걸렸을 때만
  - kind decision · confirm, question, status open · answered · cancelled, answer, answered_via, answered_at, delivered_at, version
  - 선택지·추천은 `ask_options` 그대로
- 할일에 열린 질문은 하나. 열리면 할일 status 가 pending_decision·pending_confirm, 답하거나 취소하면 이전 status 로 돌아감
  - status 와 질문을 함께 바꾸는 곳은 app.progress.asks 의 함수 하나뿐
- 지움: todos 의 질문 칸(mgr_detail 중 질문 본문, mgr_options, mgr_recommend, mgr_answer*, mgr_delivered_at, mgr_delivery*, mgr_ask_id), 봉투 행(role='ask'), 트리거 manager_ask_sync·manager_ask_delete
- 매니저의 알림·상기·재알림·전달은 todo_asks 를 읽음

## 선행 할일 삭제

- `mgr_after_ids`, after_list·set_after·released_at, `--after`, "끝나면·뒤" 글 가드의 after 부분 삭제
- 대시보드 매니저 탭의 "선행 대기" 화면·메뉴(prereq_action·prereq.js·/api/prereq-action)도 정리
- task_defers 의 expire_at 삭제. 미룬 횟수 3회 넘으면 닫을지 묻는 동작은 유지

## 정한 것 (판단)

- tracker 의 할일 ↔ PR·배포 연결: 할일의 수행 기록 → 세션 cwd·브랜치 → PR. 산출물 주소(PR 링크)가 있으면 그것도 봄
- 구현 단계: ① 상태 하나로 + todo_asks ② context + ranker + 대기열 ③ tracker ④ 선행 할일 삭제. 단계마다 리뷰·병합
- `mgr_next_step` 삭제. 다음 단계 = 진행 지도에서 끝나지 않은 첫 세부 할일. 남은 값은 핵심만 context 로 옮김

- 외부 조건(`--prereq`)은 선행 할일 대신 `blocked` 값과 조건 글로 붙잡아 둠. tracker 가 조건을 확인해 풀림
- 운영 배포 여부는 저장소에 prd 배포 워크플로가 있는지로 가름
- 이력 테이블 두 개(todo_contexts·todo_rankings)는 쌓기만 하고 고치지 않음

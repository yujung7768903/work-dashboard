# 상태 칸 하나로 + 질문 한 테이블(todo_asks)

**Goal:** 할일 상태를 `todos.status` 하나로, 결정·확인 질문을 `todo_asks` 하나로 모은다. 매니저도 이 둘을 읽고 쓴다.

**Spec:** `docs/superpowers/specs/2026-12-20-linker-ranker-tracker-design.md` ("상태 칸 하나로", "질문 한 테이블로", "정한 것"의 `mgr_next_step` 삭제)

## 제약

- ② context·ranker·대기열(todo_contexts·todo_rankings·queue_pos·ranker 모듈)은 건드리지 않는다.
- `note` 칸은 지우지 않는다(②가 context 로 옮긴 뒤 지움).
- 실제 DB 에 연결하지 않는다. 시험은 `WORK_DASHBOARD_DB` 를 scratchpad 로 두고, 실데이터는 읽기 전용 `.backup` 사본만.

## 태스크

1. **스키마** — `todos.status`: todo · doing · pending_decision · pending_confirm · done · invalid. `item_asks` → `todo_asks`(`todo_id` 필수, `item_id` NULL 허용, `prev_status`), 열린 질문은 할일당 하나(partial unique index). `ask_options` 는 `todo_asks` 를 가리킨다.
2. **asks** — `app.progress.asks` 의 `_change` 하나만 질문 행과 할일 status 를 함께 바꾼다. 공개 함수: `open_ask`·`answer_ask`·`cancel_ask`·`set_status`·`mark_delivered`.
3. **이관** — 조건: `item_asks` 테이블·옛 칸(mgr_status 등)·봉투/단계 행이 남아 있음. 백업 → 옛 글 덤프(`dash.db.bak-*-legacy-text.json`) → BEGIN IMMEDIATE → 옮기기 → 검증.
   - status: mgr_status 우선(decision+open → pending_decision, confirm → pending_confirm, invalid·done 그대로, action+open → 진행 중 수행이 있으면 doing 아니면 todo)
   - 할일에 직접 걸린 결정·확인은 mgr_detail(없으면 제목)·mgr_options 를 todo_asks·ask_options 로
   - item_asks 는 id 그대로 todo_asks 로. 한 할일에 열린 질문이 둘 이상이면 뒤의 것은 봉투 행을 일반 하위 할일로 바꿔 그쪽에 둔다
   - 나머지 봉투 행·트리거·옛 칸 삭제
4. **세부 할일 상태 이름** — pending → todo, running → doing, waiting_user → pending_decision·pending_confirm. 진행 지도 JS·i18n 4개 언어.
5. **대시보드 사용처** — 뷰 manager_tasks(새 칸), 트리·후보·결정 답·할일 병합·spawn 연결·linker.
6. **매니저** — `kind`·`next_step` 칸 없이 `status` 로 판정. 질문 열기·답·취소·전달은 대시보드 `app.progress` 함수로. 알림·상기·재알림은 pending_* 할일만.
7. **문서** — 매니저 CLAUDE.md·README 의 바뀐 문장만.

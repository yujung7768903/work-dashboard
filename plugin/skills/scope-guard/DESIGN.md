# scope-guard 설계

## 목적
작업이 원래 목표에서 벗어나 곁가지에 삼켜지는 **스코프 크립**을 막는다.

범위 판정의 단위는 **이 세션이 잡은 작업 대시보드 할일**이다. 그 할일의 목적·목표 맥락에서 벗어난 일이면 — 사용자가 직접 요청했든, 작업 중 내가 발견했든 — 착수 전에 알리고 확인받는다.

## 구성요소
```
~/.claude/skills/work-dashboard/skills/scope-guard/
  SKILL.md            # 스킬 지침 (평소 범위체크 + 범위 세우기)
  scope_db.py         # 렌더 전용. 대시보드 리포지토리를 읽어 <scope-guard> 블록 생성
  session-inject.sh   # SessionStart 훅: stdin JSON → scope_db.py hook
  DESIGN.md           # 이 문서
```
- 저장소는 대시보드의 dash.db 하나뿐이다(`~/work/work-dashboard`).
- 훅 등록: `~/.claude/settings.json` 의 `hooks.SessionStart` — `bash .../session-inject.sh`.
- 쓰기는 이 스킬이 하지 않는다. 할일 생성·수정·상태변경은 전부 `dash.py`.

## 데이터
자체 스키마 없음. 대시보드 것을 읽기만 한다.

| 테이블 | 쓰는 컬럼 | 용도 |
| --- | --- | --- |
| `session_todos` | `session_id`, `todo_id` | 이 세션이 잡은 할일 |
| `todos` | `id`, `title`, `note`, `precondition`, `status`, `workspace_id` | 범위 본문 |
| `workspaces` | `name` | 블록에 표시할 소속 |

## 동작

| 단계 | 하는 일 |
| --- | --- |
| 자동 주입 | 세션 시작 → 훅이 stdin JSON 의 `session_id` 로 연결된 할일 조회 → 진행 중인 것만 `<scope-guard>` 블록으로 주입 |
| 런타임 | 새 요청·발견마다 범위 판정 — 안이면 진행 / 밖이면 안내·확인 / 애매하면 안내·확인 |
| 범위 세우기 | `/scope-guard` → 현재 범위 확인 → 없으면 `dash.py add-todo --note` + `link-todo`, 있으면 `dash.py edit-todo --note` |

## 침묵 조건 (무출력 exit 0)
- 세션이 대시보드에 등록 안 됨
- 잡은 할일이 없음 (그 안내는 대시보드 훅의 `<work-dashboard>` 블록이 이미 한다)
- 잡은 할일이 전부 done (해제된 세션)

## 한계

| 한계 | 조치 |
| --- | --- |
| note 를 1500자에서 자른다 — 매 세션 주입되므로 무제한이면 컨텍스트가 오염된다 | 전문이 필요하면 `dash.py show-note <id>` |
| 할일이 2건 이상 연결된 세션에서 무엇이 본 작업인지 못 고른다 | 경고만 띄우고 사람에게 확인받는다 |

## 검증
`python3 scope_db.py --selftest` — 임시 DB(`WORK_DASHBOARD_DB`)로 미연결 침묵 / 렌더 내용 / 다건 경고 / done 침묵 / note 잘림을 assert.

## 의도적 단순화 (ponytail)
- 쓰기 명령 없음. 대시보드 CLI 로 넘긴다.
- 훅은 plain stdout 주입 전제. JSON(hookSpecificOutput.additionalContext) 전용 버전이면 python 래핑으로 전환.
- 여러 할일이 붙었을 때 우선순위 판정 로직 없음 — 전부 보여주고 사람이 고른다.

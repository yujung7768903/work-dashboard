---
name: scope-guard
description: 이 세션이 잡은 작업 대시보드 할일을 작업 범위로 지킨다. 세션 시작 시 연결된 할일의 제목·note·착수 조건이 자동 주입되므로, 평소엔 그 범위만 지키면 된다. 범위 밖 요청이 오면 — 사용자가 직접 요청했더라도 — 착수 전에 알리고 확인받는다. `/scope-guard`로 현재 범위를 확인하거나 범위를 세운다. (개인용)
---

# scope-guard

작업 범위는 **작업 대시보드의 할일** 하나다. 지금 이 세션이 잡은(link-todo 한) 할일의 목적·목표 맥락을 벗어나는 일에 손대지 않는 것이 목적이다. 스코프 크립(원래 목표가 곁가지에 삼켜지는 것)을 막는다.

- 범위의 정본: 대시보드 할일의 **제목 · note(컨텍스트) · 착수 조건**. `~/work/work-dashboard` 의 dash.db.
- 자동 주입: `session-inject.sh` (SessionStart 훅) → `<scope-guard>` 블록.
- 읽기 헬퍼: `scope_db.py` (렌더 전용). **쓰기는 전부 `dash.py`** — 여기에 쓰기 명령을 만들지 않는다.

세션은 세션 ID 로 찾는다 — 브랜치에 Jira 가 없는 작업(work-dashboard 자체, 스킬 작업 등)도 할일은 잡기 때문에 브랜치명으로는 못 찾는다.

## 흐름 A — 평소 작업 (범위 체크)

세션 시작 시 훅이 연결된 할일을 `<scope-guard>` 블록으로 이미 주입했다. 새 요청을 받을 때마다:

| 판정 | 행동 |
| --- | --- |
| 범위 안 | 바로 진행 |
| 범위 밖 | **착수 전에** "이건 할일 N 범위 밖입니다 — 새 할일로 만들어 진행할까요?" 안내·확인 |
| 애매함 | 안내·확인 |

- **사용자가 직접 요청했다는 사실은 확인을 건너뛸 이유가 아니다.** 사용자도 매 순간 할일 경계를 의식하고 있지는 않다. 경계를 지키는 것은 이쪽 역할이다.
- 판정 대상은 사용자 요청만이 아니다. **작업 중 내가 발견한 개선·의심 지점**(딴 데 있는 버그, 하고 싶은 리팩토링)도 같은 판정을 받는다 — 이 할일의 목적·목표에 필요하지 않으면 범위 밖이다. 손대지 말고 알린 뒤 확인받거나 후속 할일로 만들어 둔다. 예외: 지금 손대는 코드의 correctness·보안·데이터 손실 위험은 이 할일을 끝내는 데 필요한 일이므로 범위 안이다.
- 범위 밖인 채로 진행하기로 했으면 완료 보고에 "이 할일과는 무관하지만 요청대로 작업했다" 를 적는다. 나중에 분류를 되돌릴 일을 만들지 않기 위함.
- 블록이 안 뜨는 경우 = 할일을 안 잡았거나 다 끝난 세션. 그때는 대시보드 훅(`<work-dashboard>`)의 안내를 따라 할일을 만들고 `dash.py link-todo` 로 잡는다.
- 블록에 할일이 2건 이상이면 서로 다른 작업이 한 세션에 섞였는지 확인한다 — `dash.py merge` 는 연결된 할일을 **전부** done 으로 닫는다.

진행 상황이 바뀌면 상태를 갱신한다: `python3 dash.py set-status todo <id> <todo|doing|done>`

## 흐름 B — 범위 세우기·고치기 (`/scope-guard` 명시 호출)

1. `python3 ~/.claude/skills/work-dashboard/skills/scope-guard/scope_db.py get` 으로 현재 범위를 확인한다.
2. **할일이 있으면**: 제목·note·조건을 보여주고 고칠지 묻는다. 고치면 `dash.py edit-todo <id> --note "..."` (제목은 `--title`, 조건은 `--precondition`).
3. **할일이 없으면**: 이번 작업의 할일을 만들지 확인한다.
   - `python3 dash.py add-todo "<제목>" --session --note "<범위>"`
   - `python3 dash.py link-todo <todo-id>`
4. note 에 적을 것 = **이 할일에서만 필요한 것**. 확정된 수치·기준, 제외하기로 한 범위, 실패한 명령과 오류 문구, 참고 경로·주소. 매 세션 값어치가 있는 배경·목적·목표는 할일이 아니라 워크스페이스에 적는다(`dash.py add-workspace` / 웹 UI).
5. 하위단계로 쪼개야 할 만큼 크면 별개 할일로 만들고, **착수하는 것 하나만** 연결한다. 후속 할일은 만들어만 둔다 — 연결하면 병합 때 착수하지도 않은 채 done 으로 닫힌다.

## 명령 요약

```
python3 scope_db.py get [<session-id>]   # 지금 세션의 범위 블록 (인자 없으면 CLAUDE_CODE_SESSION_ID)
python3 scope_db.py hook                 # SessionStart 훅용. stdin JSON 의 session_id 사용
python3 scope_db.py --selftest           # 자가검사 (임시 DB, 실제 dash.db 안 건드림)
```

쓰기는 대시보드 CLI 로:
```
python3 dash.py add-todo "<제목>" --session --note "<범위>"   # 만들고
python3 dash.py link-todo <id>                              # 이 세션이 잡는다
python3 dash.py edit-todo <id> --note "..."                 # 범위 수정
python3 dash.py show-note <id>                              # note 전문 (주입 블록은 1500자에서 잘림)
python3 dash.py set-status todo <id> <todo|doing|done>
```

## 훅 등록

`~/.claude/settings.json` 의 `hooks.SessionStart`:
```
bash ~/.claude/skills/work-dashboard/skills/scope-guard/session-inject.sh
```
할일을 안 잡았거나 다 끝난 세션이면 아무것도 출력하지 않는다(무출력 exit 0).

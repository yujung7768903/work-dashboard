---
name: run
description: 작업 대시보드를 브랜치별로 겹치지 않는 포트에 띄운다. "run", "run <브랜치>", "대시보드 띄워줘", "이 워크트리 서버 띄워줘", "9080 다시 띄워줘", "브랜치 화면 보여줘" 같은 요청에 사용. (개인용)
---

# work-dashboard:run

```bash
python3 ~/.claude/skills/work-dashboard/skills/run/run.py [브랜치]
```

인자는 브랜치명(`feat/precondition`) 또는 워크트리 디렉터리명(`precondition`) 하나. 없으면 메인 체크아웃(master).

| 인자 | 실행 위치 | 포트 |
|---|---|---|
| 없음 / `master` | `~/work/work-dashboard` | 9080 고정 |
| 워크트리가 있는 브랜치 | 그 워크트리 | 9081~9139 중 빈 첫 포트 |
| 워크트리가 없는 기존 브랜치 | `.claude/worktrees/<브랜치-slug>` 를 새로 만들어서 | 위와 같음 |
| 브랜치도 워크트리도 아님 | 실행하지 않고 현재 워크트리 목록을 알림 | - |

동작 규칙:

- 이미 그 디렉터리를 서비스하는 프로세스가 있으면 **재기동하지 않고** 그 포트만 알린다. 다른 세션이 그 화면을 보고 있을 수 있음
- 서버는 `start_new_session` 으로 띄우므로 이 세션이 끝나도 남는다. 내리는 건 사용자 몫 (`kill <pid>`)
- 포트가 열릴 때까지 최대 10초 기다리고, 안 열리면 로그 경로를 알린다
- 로그: `~/.claude/work-dashboard/logs/<워크트리이름>-<포트>.log`

출력 마지막 줄은 `url: http://127.0.0.1:<포트>/` 형식이다. **그 줄을 그대로 응답에 옮긴다** — 워크트리를 고친 세션은 Stop 훅(`hooks/worktree_serve.py`)이 이 형식을 요구한다.

DB(`~/.claude/work-dashboard/dash.db`)는 모든 포트가 공유한다. 포트가 갈리는 건 코드·화면뿐이고 데이터는 하나다 — 브랜치별로 데이터가 따로 보일 거라고 설명하지 않는다.

로직을 고쳤으면 `run.py --self-check` 로 확인한다.

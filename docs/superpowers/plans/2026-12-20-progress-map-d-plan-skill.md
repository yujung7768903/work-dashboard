# 진행 지도 D — 계획 CLI·할일 아님 판정·계획 스킬

**Goal:** 세션이 할일을 맡으면 `dash.py plan` 으로 계획을 등록·갱신하고, linker 가 단순 질문·논의를 할일로 만들지 않게 한다.

**Spec:** `docs/superpowers/specs/2026-12-20-progress-map-design.md` ("흐름", "단계별 지침"), 기준 후보 `2026-12-20-plan-criteria-candidates.md`

## 제약

- B(매니저 전환)·C(화면) 파일은 건드리지 않는다. `dash.py` 는 `plan` 하위 명령 등록만.
- `~/.claude/skills` 는 수정만 하고 커밋하지 않는다(skill-sync 가 처리).
- 실제 DB 에 연결하는 명령은 돌리지 않는다. 테스트는 임시 DB.

## 태스크

1. **`dash.py plan` CLI** — `app/progress/cli.py` 에 하위 명령 등록·처리. `dash.py` 는 `register(sub)` 한 줄.
   - `show <todo>` 지도 요약(진행률·단계·항목 상태·수행 id), `add <todo> --json <file|->`, `start <run>`, `done <run>`, `fail <run> --reason`, `skip <item> --reason`, `ask <item> --kind --question --option label::detail --recommend N`.
   - 세션은 `CLAUDE_CODE_SESSION_ID` → `sessions.id`. 없으면 비움.
   - 테스트: `tests/test_plan_cli.py`.
2. **linker 할일 아님** — action `chat` 추가(프롬프트·parse). `link_judge.apply` 는 `chat` 이면 연결을 만들지 않는다. `linker_eval.score` 는 정답 target 이 비면 target 없음이 정답.
3. **세션 분류 흔적 정리** — `session_link` 의 "카테고리 분류" 문구·카테고리 목록 줄 제거, 연결된 세션에 계획 등록 안내 한 줄. 플러그인 `classify` 스킬 삭제, `references/dash.md` 의 `classify` 줄 삭제.
4. **계획 스킬** — `~/.claude/skills/plan/SKILL.md` + `references/{common,research,analysis,debug,architecture,build,qa,docs}.md`. 분석·디버깅은 후보가 하나로 묶여 있어 같은 내용을 두 파일에 둔다.
5. **research-pipeline** — researcher 출처별 병렬, 막힌 출처는 claude-in-chrome 대체 경로 뒤 "미조사"로 남김, 지목 출처는 출처마다 세부 할일·목표 건수·본문 읽기 기준.

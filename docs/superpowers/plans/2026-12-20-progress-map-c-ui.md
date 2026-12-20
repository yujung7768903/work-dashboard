# 진행 지도 C — 화면 Implementation Plan

**Goal:** 할일 상세 창 개요 탭 맨 위에 진행률과 진행 지도(단계 × 실행 주체 카드, 선행 곡선 화살표)를 그린다.

**Spec:** `docs/superpowers/specs/2026-12-20-progress-map-design.md` 의 "화면 — 진행 지도". 데이터는 A 의 `map_payload`.

## 구성

| 파일 | 책임 |
| --- | --- |
| `server.py` | `GET /api/todos/<id>/progress-map` → `map_payload` |
| `app/progress/view.py` | 카드에 `claude_session_id` 추가(세션 라벨용) |
| `static/js/progress-map-layout.js` | 순수 함수. 카드 목록·레인·좌표·화살표 계산 |
| `static/js/progress-map.js` | DOM·SVG 그리기, 항목/카드 화살표 전환 |
| `static/css/progress-map.css` | 카드·항목 줄·배지·점 격자 |
| `static/js/sessions.js` | 개요 탭 할일 블록 맨 위에 지도 칸 |
| `static/lang/*.json` | 문구 |

## 레이아웃 규칙

- 카드 열 = 카드 안 항목 `col` 의 최솟값. 화면 열 = 서로 다른 카드 열의 순위.
- 레인 = 실행 주체(executor·session_id·agent_ref). 가장 이른 열에 나온 레인이 위.
- 같은 레인·같은 화면 열에 카드가 둘이면 그 레인 안 아래 줄로.
- 카드 크기는 고정 치수(머리 높이 + 항목 줄 높이 × 수)로 계산 — DOM 측정 없이 좌표가 정해진다.
- 화살표: 기본은 카드 단위(카드 사이 선행이 하나라도 있으면 하나), 전환 버튼으로 항목 단위.
- 계획 없음(`stages` 비어 있음) → 지도 칸을 그리지 않는다.

## 테스트

- `tests/test_progress_map_api.py`: 라우팅, 없는 할일·계획 없는 할일 응답, 카드 세션 id.
- `tests/progress_map_check.mjs`(+ `tests/test_progress_map_ui.py` 가 부름): 레인·열·충돌 줄·카드 화살표 중복 제거·상태 배지·놓친 병렬·완료 처리 필요 표시.
- `tests/test_css_tokens.py` 대상에 `progress-map.css` 추가, `test_language` 통과.

## 화면 확인

scratchpad DB 복사본에 예시 계획(조사 구글·스레드 병렬 → 제작 → QA 2개, 교차 검증 1, 실패 1, 결정 대기 1)을 넣고 워크트리 서버를 빈 포트로 띄워 스크린샷.

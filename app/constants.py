"""프로젝트 전역 상수. 매직넘버는 전부 여기로 모음"""
import os

# 세션 안내문에 적는 명령 경로. 세션은 어느 폴더에서든 부른다
DASH_CLI = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "dash.py")

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 9080
BUSY_TIMEOUT_MS = 5000

# start.sh·stop.sh·restart.sh 를 실제로 실행해 검사하는 테스트가 쓰는 대역.
# 이 대역을 듣는 서버는 화면(워크트리 탭·상태줄)에 그리지 않는다
TEST_SERVER_PORTS = range(9900, 10000)

DEFAULT_DB_PATH = os.path.expanduser("~/.claude/work-dashboard/dash.db")
DB_PATH_ENV = "WORK_DASHBOARD_DB"

UNASSIGNED_LABEL = "미분류"
# 진행 지도 단계 카테고리 (코드, 이름). 고정 목록
STAGE_CATEGORIES = (
    ("plan", "기획"), ("research", "조사"), ("analysis", "분석"),
    ("architecture", "설계"), ("design", "디자인"), ("prep", "준비"), ("build", "제작"),
    ("debug", "디버깅"), ("qa", "QA"), ("docs", "문서작성"),
)

# 화면 언어. 문구는 코드가 아니라 static/lang/<코드>.json 에 키-값으로 모여 있고,
# 네 파일이 서로 같은 자격이다. 코드 목록이 화면과 갈라지거나 번역이 빠지면
# tests/test_language.py 가 잡는다.
# 기본값·폴백은 영어다 — 이 대시보드를 공개로 열 것이므로, 설정을 못 읽거나 번역이
# 빠졌을 때 처음 보는 사람이 읽을 수 있는 쪽으로 떨어져야 한다.
# CLI 출력·훅 주입 블록은 아직 한국어 고정 — 읽는 쪽이 Claude 라 옮길 이유가 없다
LANGUAGES = ("en", "ko", "ja", "zh")
DEFAULT_LANGUAGE = LANGUAGES[0]
LANGUAGE_KEY = "language"  # meta 테이블 키

# 라벨 색은 sort_order 로 팔레트에서 자동 배정하고 이후 사용자가 바꿀 수 있음
LABEL_PALETTE = (
    "#7c6cf0", "#2aa77a", "#e0574a", "#2d8bdf",
    "#e08a2d", "#c85fb0", "#4aa3a3", "#8a9a2d",
)
COLOR_PATTERN = r"^#[0-9a-fA-F]{6}$"

# 할일 상태 하나. pending_* 는 열린 질문(todo_asks)이 있을 때만 — app.progress.asks 가 함께 바꿈
TODO_STATUSES = ("todo", "doing", "pending_decision", "pending_confirm", "done", "invalid")
WORKSPACE_STATUSES = ("active", "inactive", "done")
STATUS_TODO, STATUS_DOING, STATUS_PENDING_DECISION, STATUS_PENDING_CONFIRM, STATUS_DONE, STATUS_INVALID = TODO_STATUSES
CLOSED_STATUSES = (STATUS_DONE, STATUS_INVALID)
# 손을 대야 하는(착수할 수 있는) 상태
WORKABLE_STATUSES = (STATUS_TODO, STATUS_DOING)
WORKSPACE_ACTIVE = WORKSPACE_STATUSES[0]

ALLOWED_STATIC_SUFFIXES = (".html", ".css", ".js", ".json")  # .json 은 화면 문구 사전
FIRST_SORT_ORDER = 1

# 여러 자리에서 같은 말을 해야 하는 사용자용 문구. 화면에는 alert 로, CLI 에는
# 그대로 찍히므로 설명이 아니라 사용자에게 보내는 문장으로 쓴다
# 분류 대상 누락: 할일 생성
PRIORITY_INVALID_MSG = "우선순위는 1 이상 정수로 입력해 주세요"
# 트리(상위 할일). 화면 alert 와 CLI 가 같은 문장을 쓴다
PARENT_CYCLE_MSG = "자기 자신이나 하위 할일을 상위로 지정할 수 없습니다"
PARENT_INVALID_MSG = "상위 할일은 할일 번호로 지정해 주세요"

# 세션이 띄운 하위 프로세스에 실려오는 자기 세션 id. 훅 stdin 의 session_id 와 같은 값이라
# CLI 가 이걸로 자기 세션을 안다 — 모델이 주입 블록의 UUID 를 옮겨 적지 않아도 된다
SESSION_ID_ENV = "CLAUDE_CODE_SESSION_ID"
SESSION_STATES = ("working", "idle", "ended")
STATE_WORKING, STATE_IDLE, STATE_ENDED = SESSION_STATES
STALE_IDLE_HOURS = 24
ENDED_RETENTION_DAYS = 7
LAST_PROMPT_MAX_CHARS = 120
JIRA_PATTERN = r"[A-Za-z]+-[0-9]+"

# 세션 팝업의 최근 대화. 원문은 DB 가 아니라 Claude Code 의 transcript jsonl 에만 있다
TRANSCRIPT_ROOT = os.path.expanduser("~/.claude/projects")
TRANSCRIPT_TAIL_BYTES = 512 * 1024
TRANSCRIPT_MAX_TAIL_BYTES = 8 * 1024 * 1024  # 발화가 안 잡히면 여기까지 넓혀가며 다시 읽음
TRANSCRIPT_MAX_MESSAGES = 10
TRANSCRIPT_MAX_CHARS = 400

# 초기 설정(온보딩). 히스토리 전문은 수백 MB 라 세션에 넣을 수 없으므로 CLI 가 먼저 압축한다.
# 세션이 무엇에 관한 것인지는 첫 지시에 거의 다 들어 있어 앞 조각만 읽으면 된다
HISTORY_HEAD_BYTES = 64 * 1024
HISTORY_FIRST_PROMPT_CHARS = 200
HISTORY_DAY_CHOICES = (7, 14)
ONBOARDING_DECLINED_FLAG = "onboarding_declined"

# 착수 조건 작성 안내. CLI(--precondition 도움말)와 추가 팝업이 같은 문구를 쓴다 —
# 두 곳에서 다르게 설명하면 어느 쪽 규약이 맞는지 알 수 없다.
# 세션에는 첫 줄만 주입되므로(session_link) 판정 문장이 첫 줄에 와야 한다
PRECONDITION_HINT = (
    "참/거짓이 갈리는 한 문장을 한 줄에 하나씩 쓴다."
    " 다른 할일이 조건이면 #id 로 적고, 명령으로 확인되면 다음 줄에 '확인: <명령>'."
    " #id 조건은 그 할일이 done 이 되면 저절로 풀린다."
)

# 요약은 뒷일로 돌리므로 할일이 만들어지는 순간의 제목은 늘 지시 첫 문장이다. 그 사실을
# note 한 줄로 남기고, 요약이 붙으면 그 줄을 지운다 — 남아 있으면 '손봐야 할 제목' 표시가 된다.
# 컬럼을 늘리지 않고 보드·팝업이 같은 판단(todos.needs_title)을 쓰게 하려고 note 에 둔다
AUTO_TODO_NOTE_RAW_TITLE = "제목: 요약이 붙지 않아 지시 첫 문장을 그대로 씀"

# 사용량. 한도 %는 statusline 페이로드에만 실려오는 값이라 파일에서 주워온다
# (훅 페이로드에는 rate_limits 가 없다). token-optimizer statusline 이 떨어뜨리는 사이드카.
RATE_LIMITS_PATH = os.path.expanduser("~/.claude/token-optimizer/rate-limits.json")
# 같은 값이 Claude Code 가 캐시하는 이 파일에도 있고, 그쪽에는 계정 uuid 가 붙어 온다.
# 계정을 초기화 시각으로 추론하는 대신 못박기 위해 같이 읽는다. 이 파일에는 계정 설정
# 전부가 들어 있으므로 사용량 키 하나만 꺼내고 다른 내용은 읽지도 반환하지도 않는다
CLAUDE_CONFIG_PATH = os.path.expanduser("~/.claude.json")
USAGE_CACHE_KEY = "cachedUsageUtilization"
# 플랜 이름도 이 파일의 계정 블록에서 온다. 예전에는 .credentials.json 에 있었는데
# 로그인 방식에 따라 그 키가 사라져(키체인으로 옮겨감) 양쪽을 다 본다
CONFIG_ACCOUNT_KEY = "oauthAccount"
CONFIG_TIER_KEY = "userRateLimitTier"  # 한도를 정하는 티어. seatTier 는 좌석 등급이라 다름
# 두 소스의 초기화 시각은 1초 어긋난다 — 한쪽은 :59.66 을 그대로, 다른 쪽은 정시로
# 반올림한 값을 준다. 같은 창인지 보려면 초 단위 오차를 허용해야 한다
RESET_MATCH_SECONDS = 5
CREDENTIALS_PATH = os.path.expanduser("~/.claude/.credentials.json")
COST_LOG_PATH = os.path.expanduser("~/.claude/metrics/costs.jsonl")
CREDENTIALS_TIER_PREFIX = "default_claude_"
# statusline 은 세션이 돌 때만 다시 그려진다. 조용한 동안 값이 낡는 건 정상이므로
# 15분을 넘으면 "지금 값"으로 읽히지 않게 낡음 표시만 한다
USAGE_STALE_SECONDS = 900
USAGE_SAMPLE_MIN_GAP_MS = 60_000  # % 추이 해상도 1분. 더 촘촘한 statusline 갱신은 버린다
# 주차 비교가 거슬러 볼 수 있는 과거는 이 보존 기간이 정한다 — 90일이면 12주차까지.
# 1분 해상도라 하루 최대 1440줄, 90일에 13만 줄로 sqlite 에 부담이 되는 크기가 아니다
USAGE_SAMPLE_RETENTION_DAYS = 90
USAGE_SAMPLE_WINDOW_HOURS = 24  # % 추이로 내려보내는 구간
USAGE_SAMPLE_BUCKET_MS = 300_000  # 5분 버킷. 폴링마다 원본 수천 줄을 실어보내지 않기 위함
USAGE_TREND_DAYS = 14
# 주간 창 하나의 길이. 같은 계정의 다음 창은 정확히 이만큼 뒤에 열리므로, 이 값으로
# 나눈 나머지가 계정을 가르는 열쇠가 된다 (계정이 둘이면 주간 창도 둘이 동시에 돈다)
WEEK_SECONDS = 604_800
USAGE_WEEK_LIMIT = 12  # 주차 비교에 세우는 막대 수. 보존 기간(90일)이 실질 상한
# 이보다 적게 잡힌 트랙은 계정으로 보지 않는다. 사이드카에는 정시가 아닌 초기화 시각이
# 한두 줄 섞여 들어오는데, 그걸 계정으로 세우면 주차 비교에 한 칸짜리 유령 트랙이 생긴다
USAGE_TRACK_MIN_SAMPLES = 3
USAGE_WARN_PCT = 70
USAGE_CRITICAL_PCT = 90
# /usage 가 보여주는 창 중 사이드카에 남는 두 개. 나머지는 MISSING_WINDOW_LABELS 로 알린다
USAGE_WINDOWS = (("five_hour", "현재 세션 (5시간)"), ("seven_day", "이번 주 (전체 모델)"))
MISSING_WINDOW_LABELS = ("이번 주 (Sonnet 전용)", "모델별 주간 창")
SECONDS_PER_MINUTE = 60

TOKEN_FIELDS = ("input_tokens", "output_tokens", "cache_write_tokens", "cache_read_tokens")
COST_FIELD = "estimated_cost_usd"
MODEL_FAMILIES = (("opus", "Opus"), ("sonnet", "Sonnet"), ("haiku", "Haiku"), ("fable", "Fable"))
MODEL_FAMILY_OTHER = "Other"  # 화면이 이 이름만 사전에서 꺼내 옮긴다 (usage.modelOther)

# 할일 케밥의 "시작" 이 띄우는 `claude --bg` 잡과, 세션 메시지·이름·판정이 부르는 claude 실행 파일
START_MODEL = "claude-sonnet-5"  # 모델은 상수. 성공률 학습·자동 선택은 하지 않는다
CLAUDE_JOBS_ROOT = os.path.expanduser("~/.claude/jobs")
CLAUDE_BIN = os.path.expanduser("~/.local/bin/claude")
CLAUDE_LAUNCH_TIMEOUT_SEC = 180  # --bg 는 띄우자마자 돌아오므로 기동 시간만 덮는다
# 병합 전 테스트 상한. 실측 486초(916건, load 2.2)·499초(1015건), load 4.5 에서 600초 초과 2회 → 최악 실측의 약 2배
# 걸린 테스트를 끊는 용도라 느린 테스트로 병합이 막히면 안 됨. Bash 도구 상한(600초)보다 길어 merge 는 백그라운드 실행
MERGE_TEST_TIMEOUT_SEC = 1200

# ⑥ 방치된 doing 판정. 오래 손대지 않은 doing 을 모델이 근거(note·세션·트랜스크립트·
# 워크트리 병합 여부)로 읽고 끝났는지·무효인지·대기로 돌릴지 정한다. 규칙으로 판정하지
# 않는 이유 — "끝났다"는 흔적이 커밋·문서·대화 중 어디에 남는지가 할일마다 달라서다.
# 실측(2026-11-05): doing 84건 중 62건이 14일 이상 방치, 평균 40일
STALE_JUDGE_IDLE_DAYS = 14  # 이보다 오래 updated_at 이 안 움직인 doing 만 본다
STALE_JUDGE_REPEAT_DAYS = 14  # 한 번 keep 으로 본 할일은 이만큼 지나야 다시 본다
STALE_JUDGE_BATCH = 10  # 하루 한 번 도는 크론이라 모델 호출 수를 이만큼으로 막는다
STALE_JUDGE_MODEL = "claude-sonnet-5"
STALE_JUDGE_TIMEOUT_SEC = 180
# 이 값 밑이면 상태를 안 바꾸고 keep 으로 기록만 한다 — 틀리면 끝난 척하는 할일이 남는다
STALE_JUDGE_MIN_CONFIDENCE = 0.7
STALE_JUDGE_VERDICTS = ("done", "invalid", "todo", "keep")
# 할일 연관성 판정(사용자 결정 12-12 A안). 이 값 이상이면 상위·비슷한 옛 일 연결을 확정, 밑이면 제안.
# 11-26 정답셋 58건 재현에서 확신 0.8 이상 14/14 정답. 중복 합치기는 확신과 무관하게 언제나 제안 — 사람이 확인한다
LINK_JUDGE_MIN_CONFIDENCE = 0.8
LINK_JUDGE_PENDING_DAYS = 7  # --pending 이 다시 훑는 범위(판정 기록 없는 최근 할일)
(
    VERDICT_DONE,
    VERDICT_INVALID,
    VERDICT_TODO,
    VERDICT_KEEP,
) = STALE_JUDGE_VERDICTS
# note 에 남기는 머리말. 사람이 보드에서 왜 바뀌었는지 읽고, 틀렸으면 되돌릴 수 있어야 한다
STALE_JUDGE_NOTE_MARK = "[자동 판정"
STALE_JUDGE_LABELS = {
    VERDICT_DONE: "완료로 닫음",
    VERDICT_INVALID: "무효로 닫음",
    VERDICT_TODO: "대기로 되돌림",
}
STALE_JUDGE_SESSION_LIMIT = 3  # 근거에 넣는 세션 수. 최근 것부터
STALE_JUDGE_TRANSCRIPT_MESSAGES = 8
STALE_JUDGE_TEXT_CHARS = 400  # 발화·note 한 조각의 길이 상한. 프롬프트를 수천 자로 막는다
STALE_JUDGE_NOTE_CHARS = 1500
STALE_JUDGE_FAIL_CHARS = 200  # 호출 실패 시 로그에 남길 모델 출력 길이
STALE_JUDGE_SIBLING_LIMIT = 15  # 같은 워크스페이스의 다른 할일. 대체·중복 판단 근거

# 매니저 탭. 매니저 레포 위치 — 권한 대기(manager.py 권한대기 --json)·결정 대기(state/manager.db,
# 읽기 전용)·주기 점검 훅 상수를 여기서 읽는다
MANAGER_HOME_ENV = "WORK_DASHBOARD_MANAGER_HOME"
MANAGER_HOME_DEFAULT = os.path.expanduser("~/work/manager")
# manager.py 권한대기 는 claude agents --json 을 부른다(수 초). 그보다 넉넉히
MANAGER_JSON_TIMEOUT_SEC = 45
# 결정에 화면에서 답하기(app/services/decision_answer.py). task list·show 는 DB 만 읽어 1초 안에 끝난다
MANAGER_TASK_TIMEOUT_SEC = 15
# answer-ui 는 죽은 원 세션을 되살려 도착을 기다리느라 최대 90초 걸린다(매니저 answer-ui --help). 그보다 넉넉히
MANAGER_ANSWER_TIMEOUT_SEC = 180
# 권한 요청에 화면에서 답하기(app/services/permission_answer.py). 매니저 permission_gate 가 결정 파일을 기다리는
# 시간(MANAGER_GATE_TIMEOUT 기본 540초)과, 그 훅을 Claude Code 가 끊는 시간(settings.json 훅 timeout 600초).
# 요청 파일이 끊는 시간보다 오래 남아 있으면 기다리던 훅은 이미 없다 — 답해도 받을 쪽이 없다
MANAGER_GATE_WAIT_SEC = 540
MANAGER_GATE_HOOK_TIMEOUT_SEC = 600
# 매니저 탭 '청소'(app/services/cleanup.py) — 취합 결과·답 기록은 대시보드 DB 옆 폴더
CLEANUP_DIR_ENV = "WORK_DASHBOARD_CLEANUP_DIR"
CLEANUP_GLOBAL_RULES_ENV = "WORK_DASHBOARD_GLOBAL_RULES"
CLEANUP_GLOBAL_RULES_DEFAULT = os.path.expanduser("~/.claude/AGENTS.md")
CLEANUP_MEMORY_DB_ENV = "MEMORY_DB"
CLEANUP_MEMORY_DB_DEFAULT = os.path.expanduser("~/work/manager/state/memory/memory.db")
CLEANUP_MIN_CHARS = 15  # 기억 구조 적재 MIN_RULE_CHARS 와 같게, 더 짧은 줄은 기준 아님
CLEANUP_STALE_LOG_DAYS = 14  # 발화 기록이 이만큼 쌓이기 전엔 '오래 안 씀' 판정 없음
CLEANUP_STALE_AGE_DAYS = 30  # 최근에 넣거나 고친 문장은 안 쓰였어도 제외
CLEANUP_RECHECK_DAYS = 180  # 유지 답 항목의 이슈 목록 제외 기간, 월간 정리 RECHECK_DAYS 와 같게
# 중복·충돌 후보쌍 — 기억 구조 임베딩(bge-m3) 코사인, 12-10 실측 0.8 이상 35쌍에 재진술 섞임·0.78 근처에도 같은 장치 중복
# 경로 나열(HK/KT) 같은 비중복은 모델 판정이 거름
CLEANUP_PAIR_MIN_SIM = 0.78
CLEANUP_PAIR_LIMIT = 40
CLEANUP_JUDGE_BATCH = 60  # 모델 호출 한 번의 항목 수
CLEANUP_JUDGE_MODEL = "sonnet"
CLEANUP_JUDGE_TIMEOUT_SEC = 600
CLEANUP_MANAGER_TIMEOUT_SEC = 300  # memory-check apply 는 보조를 띄움(spawn 상한 180초)

# 매니저 탭 도구 목록. claude mcp list 는 stdio 서버(디스코드 봇 포함)를 실제로 띄워 보므로 한 시간에 한 번만
TOOLS_CACHE_SEC = 3600
TOOLS_MCP_TIMEOUT_SEC = 90
TOOLS_CLI_TIMEOUT_SEC = 15

# ── 할일 관계 그래프 ─────────────────────────────────────────────────────
# 노드는 (종류, id) 쌍. 할일·세션은 제 테이블이 있고, 맥락·근거 문서는 graph_nodes 에 있다.
# id 는 모두 글자로 다룬다 — 세션 id 는 UUID, 문서 id 는 'jira:PFD-6350' 같은 정규화 키라서다.
# 관계는 edges 한 곳에 둔다. 수행만 예외 — 수행 행(stage_item_runs)에서 계산한 session_todos 뷰를 graph_edges 뷰로 합친다
# (두 곳에 적으면 세션 연결·해제 경로마다 맞춰야 하고, 어긋나면 어느 쪽이 맞는지 모른다)
NODE_TODO, NODE_CONTEXT, NODE_DOC, NODE_SESSION = "todo", "context", "doc", "session"
# 상위(parent)는 왜, 선행(precedes)은 언제. 근거(evidence)는 할일 → 문서, 수행(performs)은 세션 → 할일,
# 관련(related)은 위 어느 것도 아니지만 같은 질문을 다루는 둘 — 방향이 없어 작은 쪽을 출발로 둔다.
# 결과(result)는 세션 → 문서 — 그 세션이 만들거나 고친 것. 근거와 같은 문서 노드를 가리킬 수 있다
# 중복(duplicate)은 남길 할일 → 합칠 할일. 제안을 확인하면 합칠 쪽의 단계·세션·연결을 남길 쪽으로 옮기고 닫는다
REL_PARENT, REL_PRECEDES, REL_EVIDENCE, REL_PERFORMS, REL_RELATED, REL_RESULT, REL_DUPLICATE = (
    "parent", "precedes", "evidence", "performs", "related", "result", "duplicate",
)
# 순환을 막는 관계. 상위가 고리면 루트에서 닿지 않는 가지가 생기고, 선행이 고리면 아무것도 먼저 못 한다
ACYCLIC_RELATIONS = (REL_PARENT, REL_PRECEDES)
# 관계마다 허용하는 (출발, 도착) 종류. 맥락은 워크스페이스 아래 루트라 누구의 하위도 아니다.
# 수행은 수행 행(stage_item_runs)이 정본이라 여기 없다 — edges 에 직접 쓰지 않는다
RELATION_KINDS = {
    REL_PARENT: ((NODE_TODO, NODE_CONTEXT), (NODE_TODO,)),
    REL_PRECEDES: ((NODE_TODO,), (NODE_TODO,)),
    REL_EVIDENCE: ((NODE_TODO, NODE_CONTEXT), (NODE_DOC,)),
    REL_RELATED: ((NODE_TODO, NODE_CONTEXT), (NODE_TODO, NODE_CONTEXT)),
    REL_RESULT: ((NODE_SESSION,), (NODE_DOC,)),
    REL_DUPLICATE: ((NODE_TODO,), (NODE_TODO,)),
}
# 상위의 기준. 계기 = A 가 없었다면 B 를 이 시점에 시작했을까, 목적 = B 가 끝나면 A 완료에 직접
# 기여하나, 배경 = B 를 설명하려면 A 를 알아야 하나(가장 가까운 하나에만).
# fix·enhance·verify·port = A 결과물의 에러 수정·고도화·반영 확인/감시·다른 쪽(HK↔KT)에 같은 변경
# 종류를 relation 아닌 기준에 둠 → 트리·계보 코드는 parent 하나만 따라감
# 중복은 상위가 아니라 합치기(duplicate 연결) → 기준 없음
BASIS_TRIGGER, BASIS_PURPOSE, BASIS_BACKGROUND = "trigger", "purpose", "background"
BASIS_FIX, BASIS_ENHANCE, BASIS_VERIFY, BASIS_PORT = "fix", "enhance", "verify", "port"
PARENT_BASES = (
    BASIS_TRIGGER, BASIS_PURPOSE, BASIS_BACKGROUND, BASIS_FIX, BASIS_ENHANCE, BASIS_VERIFY, BASIS_PORT,
)
# rejected 는 지우지 않고 남긴다 — 자동 제안이 같은 연결을 다시 만들지 않게 하려는 것이다
EDGE_CONFIRMED, EDGE_PROPOSED, EDGE_REJECTED = "confirmed", "proposed", "rejected"
EDGE_STATES = (EDGE_CONFIRMED, EDGE_PROPOSED, EDGE_REJECTED)
# 만든 주체. 자동 추출은 출처별로 나눠 둔다 — note 에서 키가 빠지면 note 출처 연결만 걷어낸다
BY_USER = "user"
BY_PARENT_COLUMN = "parent_id"  # todos.parent_id 와 짝을 이루는 연결. 이 열을 바꾸면 따라 바뀐다
# parent_id 와 짝인 연결을 만든 다른 주체 — 매니저 할일 이관(unify)과 매니저가 만든 단계(manager). parent_id 를 바꾸면
# 이것들도 parent_id 짝처럼 따라 바뀐다(옛 상위 연결이 남아 할일이 두 상위 아래 그려지지 않게)
BY_UNIFY = "unify"
BY_MANAGER = "manager"
PARENT_COLUMN_CREATORS = (BY_PARENT_COLUMN, BY_UNIFY, BY_MANAGER)
BY_NOTE = "auto:note"
BY_SHARED_DOC = "auto:shared-doc"
BY_SPAWN = "spawn"
BY_LINKER = "auto:linker"  # 할일 연관성 판정(link_judge)이 남긴 상위·관련·중복
BY_TRANSCRIPT = "auto:transcript"  # 세션 transcript 의 쓰기 호출·완료 보고에서 뽑은 결과
EDGE_CYCLE_MSG = "이 연결을 저장하면 순환이 생깁니다"
EDGE_KIND_MSG = "이 관계로 이을 수 없는 종류입니다"
EDGE_SELF_MSG = "자기 자신과는 이을 수 없습니다"
EDGE_BASIS_MSG = "상위 연결은 기준(계기·목적·배경·에러 수정·고도화·확인·짝)을 골라야 합니다"
EDGE_RELATION_MSG = "관계는 상위·선행·근거·관련·결과·중복 중 하나여야 합니다"
EDGE_STATE_MSG = "연결 상태는 확정·제안·거절 중 하나여야 합니다"
CONTEXT_TITLE_MSG = "맥락 제목을 입력해 주세요"
# 관련 자동 연결은 같은 문서를 공유하는 할일 쌍마다 만든다. 이보다 많은 할일이 같은 문서를 가리키면
# 그 문서는 묶음(에픽·정기배포 페이지)이라 쌍을 다 만들면 선만 늘어난다 — 문서 노드로만 잇는다
SHARED_DOC_MAX_TODOS = 6

# 매니저 spawn 이 띄운 보조 세션의 할일. 보조 세션이 스스로 할일을 만들게 두었더니 11-11~16 비매니저 보조
# 99개 중 83개가 할일 없이 끝나 트리에서 맥락이 사라졌다 — 띄우는 쪽이 바로 만들어 수행으로 잇는다(결정 #180).
SPAWN_TODO_MARK = "(매니저 spawn)"
SPAWN_NOTE_CHARS = 600

# 근거 문서 키 추출. Jira 키는 모양만 보면 'UTF-8'·'KT-7' 같은 오탐이 많아 이 회사에서 쓰는
# 프로젝트 접두사만 받는다(11-16 Jira 조회로 확인: PFD 플랫폼개발부문 · YAIW 미디어전략부문 · KT 코리아타임스).
# 브라우즈 URL 로 적힌 키는 접두사와 관계없이 받는다
ATLASSIAN_BASE = "https://hankookilbo.atlassian.net"
JIRA_PROJECTS = ("PFD", "YAIW", "KT")
GITHUB_BASE = "https://github.com"
# 'muni PR #69' 처럼 레포 이름만 적은 PR. 조직이 빠져 있어 여기 있는 레포만 받는다.
# 'HK #35' 같은 축약은 레포를 확정할 수 없어 자동으로 잇지 않는다
KNOWN_REPOS = {
    "hk-herb-server": "hkilbo",
    "kt-cms-server": "hkilbo",
    "muni": "hkilbo",
    "hk-vms-server": "hkilbo",
    "hk-library-server": "hkilbo",
    "hk-herb-engine": "hkilbo",
    "hk-techblog-client": "hkilbo",
    "herb-library-client": "hkilbo",
    "hk-appshell-client": "hkilbo",
    "hk-article-client": "hkilbo",
    "kt-herb-client": "hkilbo",
}

# ── 세션 결과물 ──────────────────────────────────────────────────────────
# 세션이 만들거나 고친 것을 세션 transcript 의 쓰기 호출과 완료 보고(--open)에서 뽑아 결과 관계로 잇는다.
# 읽기만 한 문서는 결과가 아니다 — 아래 도구 이름은 쓰기 호출만 담는다.
# MCP 서버 이름이 연결 방식마다 달라(Atlassian_Rovo·Atlassian_MCP·Atlassian) 도구 이름 끝부분으로 고른다
RESULT_CONFLUENCE_CREATE = ("createConfluencePage", "createConfluenceContent")
RESULT_CONFLUENCE_UPDATE = ("updateConfluencePage", "updateConfluenceContent")
# 읽기 — 결과가 아니라 카드 제목만 채운다('보고' 로만 남은 페이지는 제목을 모른다)
RESULT_CONFLUENCE_READ = ("getConfluencePage", "getConfluenceContent")
# 도구 결과에서 페이지 제목을 찾는 JSON 깊이·파일로 빠진 큰 결과에서 읽는 앞부분 글자 수(제목은 앞쪽 메타에 있다)
CONFLUENCE_TITLE_DEPTH = 8
CONFLUENCE_TITLE_SCAN_CHARS = 64 * 1024
RESULT_JIRA_CREATE = ("createJiraIssue",)
RESULT_JIRA_EDIT = ("editJiraIssue", "transitionJiraIssue")
RESULT_JIRA_COMMENT = ("addCommentToJiraIssue", "addOrEditJiraIssueComment")
# 결과 하나에 붙는 동작 이름. 같은 세션이 같은 문서를 여러 번 고치면 한 관계에 모아 적는다
RESULT_ACTIONS = ("생성", "수정", "댓글", "발행", "보고")
# Write 로 새로 만든 파일 중 결과가 아닌 자리 — 에이전트의 작업 폴더·메모리·설정과 임시 폴더.
# 숨김 폴더(.config·.claude 등)가 낀 경로도 설정이라 뺀다. 레포 안 파일은 커밋·PR 로 보이므로 뺀다
RESULT_FILE_SKIP_DIRS = (os.path.expanduser("~/.claude"), "/tmp")
# 경로 중간에 끼면 결과가 아닌 폴더 이름 — Windows 앱 데이터(도구 설치 스크립트가 여기 생긴다)
RESULT_FILE_SKIP_PARTS = ("AppData", "node_modules", "__pycache__")
# 로컬 미리보기 주소는 배포된 사이트가 아니다 — 서버를 내리면 열리지 않는다
RESULT_LOCAL_HOSTS = ("localhost", "127.0.0.1", "0.0.0.0", "[::1]")
# 훅(Stop·SessionEnd) 한 번에 transcript 하나에서 읽을 최대 바이트. 훅 시간 제한(2초) 안에 끝나야 한다 —
# 못 다 읽은 나머지는 다음 턴 훅이 이어 읽는다. 백필은 제한 없이 읽는다
RESULT_HOOK_MAX_BYTES = 4 * 1024 * 1024
# 결과를 아직 못 받은 쓰기 호출이 이만큼 안쪽(파일 끝 기준)에 있으면 그 줄부터 다시 읽도록 오프셋을 멈춘다.
# 더 멀리 있는 것은 중단된 호출로 보고 버린다 — 멈춘 오프셋이 매 턴 같은 구간을 다시 읽게 하면 안 된다
RESULT_PENDING_HOLD_BYTES = 256 * 1024


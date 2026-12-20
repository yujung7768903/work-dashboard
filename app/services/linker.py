"""할일 자리 판정 — 새 요청이 기존 할일의 단계인지, 같은 할일을 이어서 하는 것인지, 새 할일인지 정하고
새 할일이면 어느 트리에 어떤 관계로 붙는지 찾는다. 단순 질문·논의는 할일 아님(chat)으로 가른다.

규칙·키워드로 나누지 않는 이유(사용자 11-26): 단계와 새 할일의 경계는 말이 아니라 의미로 갈린다.
'같은 Confluence 페이지 스타일 수정'·'엄지공주 머리 잔수정' 은 단계인데, 제목만 보면 새 일처럼 보인다.
그래서 근거를 모아 모델이 판정하고, 확신이 낮으면 반영하지 않고 사람에게 묻는다(stale_judge 와 같은 틀).

근거는 세 축이다 — 어느 하나만으로 정하지 않고 모델에게 같이 보여준다:
1) 의미: 요청 글과 후보 할일(제목·최근 단계)
2) 문맥 공생: 같은 문서(Confluence·PR·Jira·아티팩트)·같은 레포·띄운 쪽(출처 세션)의 할일
   — 11-26 실측: 확정 연결 187쌍 중 같은 레포 92%(무작위 쌍 9%), 같은 문서 60%
3) 관계 구조: 후보가 속한 트리의 맨 위. 같은 트리 안의 어느 할일에 붙일지까지 고른다
끝난 지 오래된 할일은 상위 후보가 아니라 '비슷한 옛 일'(관련 연결) 후보로만, 글자가 겹치는 순으로 몇 건 보여준다

as_of 를 주면 그 시각 이전에 있던 할일·연결·결과물만 본다 — 정답셋을 그 할일이 생기던 순간 기준으로
다시 풀어 보는 재현(linker_eval)이 미래 정보를 엿보지 않게. DB 는 읽기만 한다
"""
import json
import re
import subprocess
import tempfile
from collections import defaultdict
from datetime import datetime, timedelta, timezone

from app import evidence as evidence_refs
from app.constants import (
    CLAUDE_BIN,
    BASIS_BACKGROUND,
    BASIS_ENHANCE,
    BASIS_FIX,
    BASIS_PORT,
    BASIS_PURPOSE,
    BASIS_TRIGGER,
    BASIS_VERIFY,
    STALE_JUDGE_MODEL,
)

ACTIONS = ("chat", "same", "step", "task")
CHAT = "chat"  # 할일 아님 — 단순 질문·논의
KINDS = ("derived", "fix", "enhance", "verify", "counterpart", "part", "none")
# 판정 kind → 상위 연결 기준(create_edge parent basis), none 은 기준 미정 → 배경
KIND_BASIS = {
    "derived": BASIS_TRIGGER,
    "fix": BASIS_FIX,
    "enhance": BASIS_ENHANCE,
    "verify": BASIS_VERIFY,
    "counterpart": BASIS_PORT,
    "part": BASIS_PURPOSE,
}
DONE_LOOKBACK_DAYS = 14  # 끝난 지 이만큼 안 된 할일은 후보에 남긴다(배포 뒤 확인·버그 수정이 붙는다)
PAST_LIMIT = 8  # 그보다 오래 끝난 할일 중 '비슷한 옛 일' 후보로 보여줄 수
RECENT_STEPS = 3
BODY_CHARS = 1500
TIMEOUT_SEC = 240
JSON_OBJECT = re.compile(r"\{.*\}", re.S)
WORKTREE_MARK = "/.claude/worktrees/"
# 매니저 spawn 지시문 꼬리의 공통 안내. 모든 요청에 같은 말이라 판정을 흐린다
BOILERPLATE_MARKERS = ("\n\n큰 단계가 바뀔 때마다", "\n\n일의 실제 산출물", "\n\n사용자 결정이 필요하면")
SPAWN_HEAD = re.compile(r"^\(매니저 spawn\)[^\n]*\n(?:자리:[^\n]*\n)?")


def clean_body(text):
    text = SPAWN_HEAD.sub("", (text or "").strip())
    for marker in BOILERPLATE_MARKERS:
        cut = text.find(marker)
        if cut > 0:
            text = text[:cut]
    return text[:BODY_CHARS]


def repo_of(cwd):
    return (cwd or "").split(WORKTREE_MARK)[0].rstrip("/") or None


def facts(con, item, as_of=None, exclude=()):
    """판정 근거. item: {title, body, cwd, origin_todo_id}. exclude: 후보에서 뺄 할일 id(재현 때 자기 자신·하위)"""
    # 실시간 판정은 시점 제한 없이 전부 본다(지금 막 생긴 연결이 같은 초라 빠지지 않게). 끝난 할일 기준만 지금에서 잰다
    cutoff = _shift(as_of or datetime.now(timezone.utc).isoformat(timespec="seconds"), -DONE_LOOKBACK_DAYS)
    as_of = as_of or "9999"
    exclude = {int(x) for x in exclude}
    todos = {row["id"]: dict(row) for row in con.execute(
        "SELECT id, title, status, role, parent_id, created_at, completed_at FROM todos WHERE created_at < ?", (as_of,))}
    parents = _parent_map(con, as_of)
    steps = defaultdict(list)
    for row in todos.values():
        if row["role"] == "step" and row["parent_id"]:
            steps[row["parent_id"]].append(row)
    docs, repos, last = _context(con, as_of, todos)
    text = f"{item.get('title', '')}\n{item.get('body', '')}"
    # 아티팩트는 근거 추출(extract)이 아니라 결과물 키로만 만들어지므로 따로 뽑는다 — 도감 같은 시각 일은 이게 유일한 공통 문서다
    item_refs = set(evidence_refs.extract(text)) | {
        f"{evidence_refs.ARTIFACT}:{key}" for key in evidence_refs.ARTIFACT_URL.findall(text)}
    item_repo = repo_of(item.get("cwd"))
    origin_task = _task_of(todos, item.get("origin_todo_id"))
    candidates, past = [], []
    for todo_id, row in todos.items():
        if row["role"] is not None or todo_id in exclude or _under(parents, todo_id, exclude):
            continue
        if row["status"] == "done" and row["completed_at"] and row["completed_at"] < cutoff:
            past.append(row)
            continue
        family = [todo_id] + [s["id"] for s in steps.get(todo_id, [])]
        shared = sorted(item_refs & set().union(*(docs[x] for x in family)))
        signals = []
        if shared:
            signals.append("같은 문서 " + ", ".join(shared[:3]))
        if item_repo and item_repo in set().union(*(repos[x] for x in family)):
            signals.append("같은 레포")
        if origin_task == todo_id:
            signals.append("이 요청을 띄운 세션이 잡고 있던 할일")
        recent = sorted(steps.get(todo_id, []), key=lambda s: s["created_at"])[-RECENT_STEPS:]
        top = _top(parents, todo_id)
        candidates.append({
            "id": todo_id,
            "title": row["title"],
            "status": _status_at(row, as_of),
            "top": top if top != todo_id else None,
            "last": max([row["created_at"]] + [last.get(x, "") for x in family])[:10],
            "steps": [s["title"] for s in recent],
            "signals": signals,
        })
    tops = {c["top"] for c in candidates if c["top"]}
    # ponytail: 글자 2-gram 겹침으로 추림 — 놓치는 옛 일이 많으면 임베딩(bge-m3) 검색으로 바꾼다
    grams = _bigrams(text)
    scored = sorted(((len(grams & _bigrams(r["title"])), r) for r in past), key=lambda x: (-x[0], -x[1]["id"]))
    return {
        "item": {"title": item.get("title", ""), "body": clean_body(item.get("body")), "repo": item_repo,
                 "refs": sorted(item_refs)},
        "candidates": candidates,
        "past": [{"id": r["id"], "title": r["title"], "done": (r["completed_at"] or "")[:10]}
                 for score, r in scored[:PAST_LIMIT] if score >= 2],
        "top_titles": {t: todos[t]["title"] for t in tops if t in todos},
    }


def prompt(data):
    groups = defaultdict(list)
    for cand in data["candidates"]:
        groups[cand["top"] or cand["id"]].append(cand)
    lines = []
    order = sorted(groups, key=lambda t: max(c["last"] for c in groups[t]), reverse=True)
    for top in order:
        # 맨 위가 후보가 아닐 수 있다(그 시점 뒤에 생겼거나 오래전에 끝남) — 그때는 무리에서 가장 오래된 할일 제목
        title = data["top_titles"].get(top) or next(
            (c["title"] for c in groups[top] if c["id"] == top), min(groups[top], key=lambda c: c["id"])["title"])
        lines.append(f"[트리 #{top}] {title}")
        for cand in sorted(groups[top], key=lambda c: c["last"], reverse=True):
            extra = ""
            if cand["steps"]:
                extra += " | 최근 단계: " + "; ".join(s[:40] for s in cand["steps"])
            if cand["signals"]:
                extra += " | 신호: " + "; ".join(cand["signals"])
            lines.append(f"  #{cand['id']} ({cand['status']}, 최근 {cand['last'][5:]}) {cand['title'][:70]}{extra}")
    item = data["item"]
    past = [f"  #{p['id']} (끝남 {p['done']}) {p['title'][:70]}" for p in data.get("past", [])]
    return PROMPT.format(
        title=item["title"], body=item["body"] or "(없음)", repo=item["repo"] or "(모름)",
        refs=", ".join(item["refs"]) or "(없음)", candidates="\n".join(lines) or "(후보 없음)",
        past="\n".join(past) or "(없음)",
    )


def ask(data, claude_bin=CLAUDE_BIN, model=STALE_JUDGE_MODEL):
    """`claude -p` 한 번. 실패·파싱 불가는 확신 0 — 반영 쪽에서 아무것도 하지 않게"""
    text = prompt(data)  # 프롬프트 조립 오류는 모델 실패로 덮지 않고 그대로 드러낸다
    try:
        # 사용자 설정(훅)을 읽지 않고 중립 폴더에서 부른다 — 11-26 재현 때 워크트리에서 그냥 부르니 호출마다
        # 세션 시작 훅이 대시보드에 세션을 등록하고(112건) 그 워크트리의 할일 맥락을 주입해 판정까지 오염시켰다
        result = subprocess.run(
            [claude_bin, "-p", "--strict-mcp-config", "--setting-sources", "local", "--no-session-persistence",
             "--model", model, text],
            capture_output=True, text=True, timeout=TIMEOUT_SEC, cwd=tempfile.gettempdir(),
        )
    except Exception as error:  # 실행 파일 없음·시간 초과
        return _unknown(f"모델 호출 실패: {error}")
    return parse(result.stdout)


def parse(text):
    match = JSON_OBJECT.search(text or "")
    if not match:
        return _unknown("모델 출력에서 판정을 읽지 못함")
    try:
        data = json.loads(match.group())
    except json.JSONDecodeError:
        return _unknown("모델 출력 JSON 오류")
    action = str(data.get("action", "")).strip().lower()
    if action not in ACTIONS:
        return _unknown(f"모르는 action: {action}")
    kind = str(data.get("kind") or "none").strip().lower()
    confidence = _unit(data.get("confidence"))
    if action == CHAT:
        return {**_unknown(str(data.get("reason", "")).strip()), "action": CHAT, "confidence": confidence}
    return {
        "action": action,
        "target": _int(data.get("target")),
        "kind": kind if kind in KINDS else "none",
        "alternatives": [x for x in (_int(a) for a in data.get("alternatives") or []) if x][:2],
        "confidence": confidence,
        "reason": str(data.get("reason", "")).strip(),
        "similar": [x for x in (_int(a) for a in data.get("similar") or []) if x][:3],
        "similar_confidence": _unit(data.get("similar_confidence")),
    }


def parent_basis(verdict):
    """판정 → 상위 연결 기준, 연결이 없으면 None
    same = 기존 할일 이어서(중복 포함) → 연결 아닌 합치기, step = 단계 → 다른 단계 연결과 같은 배경"""
    action, target = verdict.get("action"), verdict.get("target")
    if action == "step" and target:
        return BASIS_BACKGROUND
    if action == "task" and target:
        return KIND_BASIS.get(verdict.get("kind"), BASIS_BACKGROUND)
    return None


def _unknown(reason):
    return {"action": None, "target": None, "kind": "none", "alternatives": [], "confidence": 0.0, "reason": reason,
            "similar": [], "similar_confidence": 0.0}


def _unit(value):
    try:
        return max(0.0, min(1.0, float(value or 0)))
    except (TypeError, ValueError):
        return 0.0


def _bigrams(text):
    text = re.sub(r"\s+", "", text or "").lower()
    return {text[i:i + 2] for i in range(len(text) - 1)}


def _int(value):
    try:
        return int(str(value).lstrip("#")) if value not in (None, "", "null") else None
    except ValueError:
        return None


def _parent_map(con, as_of):
    """자식 할일 → 주 상위 할일. as_of 이전에 생긴 연결만, 거절 제외, 확정 우선"""
    found = {}
    for row in con.execute(
        "SELECT src_id, dst_id FROM edges WHERE relation='parent' AND state<>'rejected' AND src_kind='todo'"
        " AND dst_kind='todo' AND created_at < ? ORDER BY state='proposed', id", (as_of,)):
        if str(row["src_id"]).isdigit() and str(row["dst_id"]).isdigit():
            found.setdefault(int(row["dst_id"]), int(row["src_id"]))
    return found


def _top(parents, todo_id):
    seen = set()
    while todo_id in parents and todo_id not in seen:
        seen.add(todo_id)
        todo_id = parents[todo_id]
    return todo_id


def _under(parents, todo_id, exclude):
    seen = set()
    while todo_id in parents and todo_id not in seen:
        seen.add(todo_id)
        todo_id = parents[todo_id]
        if todo_id in exclude:
            return True
    return False


def _task_of(todos, todo_id):
    row = todos.get(_int(todo_id)) if todo_id else None
    if not row:
        return None
    return row["parent_id"] if row["role"] == "step" and row["parent_id"] else row["id"]


def _context(con, as_of, todos):
    """할일별 문서 키·레포·마지막 활동 시각(as_of 이전 것만)"""
    docs, repos, last = defaultdict(set), defaultdict(set), {}
    for row in con.execute(
        "SELECT src_id, dst_id FROM edges WHERE relation='evidence' AND src_kind='todo' AND created_at < ?", (as_of,)):
        if str(row["src_id"]).isdigit():
            docs[int(row["src_id"])].add(row["dst_id"])
    by_session = defaultdict(set)
    for row in con.execute(
        "SELECT src_id, dst_id FROM edges WHERE relation='result' AND src_kind='session' AND created_at < ?", (as_of,)):
        by_session[row["src_id"]].add(row["dst_id"])
    for row in con.execute(
        "SELECT st.todo_id, st.created_at, s.cwd, s.claude_session_id FROM session_todos st"
        " JOIN sessions s ON s.id = st.session_id WHERE st.created_at < ?", (as_of,)):
        todo_id = row["todo_id"]
        if todo_id not in todos:
            continue
        if row["cwd"]:
            repos[todo_id].add(repo_of(row["cwd"]))
        docs[todo_id] |= by_session.get(row["claude_session_id"], set())
        last[todo_id] = max(last.get(todo_id, ""), row["created_at"])
    return docs, repos, last


def _status_at(row, as_of):
    if row["status"] == "done" and row["completed_at"] and row["completed_at"] < as_of:
        return "끝남"
    return "진행"


def _shift(stamp, days):
    try:
        return (datetime.fromisoformat(stamp[:19]) + timedelta(days=days)).isoformat()
    except ValueError:
        return "0000"


PROMPT = """너는 한 사람의 할일 트리를 관리한다. 새 요청이 들어왔다. 이 요청이 기존 할일 트리의 어디에 들어가는지 정하라.

## 새 요청
제목: {title}
레포: {repo}
글에 나온 문서: {refs}
본문:
{body}

## 기존 할일 (트리별, 최근 활동 순)
{candidates}

## 끝난 옛 일 (상위 후보 아님 — 비슷한 일을 했던 기록)
{past}

## 판정 기준
action 은 넷 중 하나다.
- chat: 할일이 아니다. 답 한 번으로 끝나는 질문·설명 요청·의견 나누기로, 코드·문서·설정을 바꾸지 않고 남길 산출물도 없다.
  예: 개념 설명, 지금 상태 묻기, 방법 비교 의견. 무언가를 만들거나 고치거나 조사해 정리해 달라는 요청이면 chat 이 아니다.
  target·kind·similar 는 비운다.
- same: 기존 할일을 그대로 이어서 하는 것(중단된 일 재개·'이어서'·같은 일을 다시 맡김·같은 확인을 다시 함).
  새 행이 필요 없다. target 은 그 원래 할일.
- step: 기존 할일의 산출물을 그 할일의 완료 조건 안에서 다듬는 하위 수정·확인·결정. 자기 완료 조건이 따로 없다.
  예: 같은 Confluence 페이지의 스타일·표·문구 수정, 이미 진행 중인 캐릭터 머리 모양을 2차·3차로 다시 고치기,
  같은 PR 의 주석 정리, 같은 문의에 대한 답변, 진행 중인 산출물에서 발견된 버그, 같은 퀴즈·문서의 문항 추가·삭제.
  다시 고치기·마감 손보기·피드백 반영은, 그 요청이 자기 합격 기준이나 검증 방법을 적어 두었더라도 새 완료 조건이 아니다 — step 이다.
- task: 자기 완료 조건(새 기능·다른 산출물·배포가 끝난 것의 버그·날짜가 있는 확인·감시)이 따로 있는 일.
  관련 트리가 있으면 target 에 붙일 상위 할일을 고르고, 없으면 target 은 null.
target: same·step 이면 그 할일 id, task 면 상위가 될 할일 id(없으면 null). 트리 맨 위보다 가장 가까운 할일을 고른다.
kind (task 일 때 상위와의 관계): derived(그 할일을 하다 나온 일) · fix(그 할일 결과물의 오류 수정) ·
enhance(그 결과물 고도화·기능 추가) · verify(그 할일 결과의 배포·반영 확인, 감시) · counterpart(HK↔KT 처럼 같은 변경을 다른 쪽에)
· part(상위 목표를 이루는 한 부분) · none.
기존 트리는 잘못 쪼개져 있을 수 있다. 같은 일·같은 산출물이 여러 개의 독립 할일로 흩어져 있어도 그 모양을 선례로 따르지 말고,
의미로 판단하라. 흩어진 것들 중 하나에 붙일 때는 그 일 전체를 담는 할일(프로젝트·산출물 전체를 가리키는 가장 넓은 할일)을 고른다.
같은 제품·프로젝트 안의 새 기능·버그는 관련 트리가 있는 것이다 — target 을 null 로 두지 말고 그 프로젝트 할일에 붙인다.
'신호' 는 참고다. 같은 레포라는 것만으로는 관련이 약하다(한 레포에 여러 트리가 있다). 의미가 맞아야 한다.
관련 할일이 없으면 억지로 붙이지 말고 task + target null.
confidence 는 0~1. 맞을 확률을 정직하게 적는다.
alternatives 는 target 다음으로 그럴듯한 할일 id 최대 2개.
similar 는 '끝난 옛 일' 중 이번 요청과 같은 종류의 일을 했던 것(결과물·방법을 참고할 만한 것) id 최대 3개. 없으면 [].
제목 낱말이 겹치는 것만으로는 아니다. similar_confidence 는 그 묶음이 맞을 확률 0~1.

JSON 하나만 출력한다:
{{"action": "chat|same|step|task", "target": 123, "kind": "...", "alternatives": [456], "confidence": 0.0, "reason": "한 줄",
 "similar": [789], "similar_confidence": 0.0}}
"""

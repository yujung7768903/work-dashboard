"""tracker — 끝난 할일을 사실로 찾아 닫고 근거를 남김

- 근거: 병합(merged) · 운영 배포(deployed) · 보조 완료 보고(report) · Jira 완료(jira) · 세부 할일 모두 완료(items)
- 운영 배포 워크플로가 있는 저장소는 배포까지 끝나야 끝남, 그 밖은 병합이면 끝남
- 걸린 PR 이 하나라도 열려 있거나 머지 없이 닫혔거나, 병합이 그 할일의 마지막 수행 시작보다 앞이면 닫지 않음
- 세부 할일 근거는 하위 할일이 모두 끝났고, 조회 보조가 아닌 세션이 끝낸 것이 있고, 다시 연 할일이면 그 뒤에 끝낸 것이 있을 때만
- 열린 할일을 둘 이상 맡은 세션의 PR·브랜치는 근거로 쓰지 않음 — 할일에 직접 걸린 PR 만
- planner 의 답을 기다리는 요청이 있으면 닫지 않음
- 열린 확인 질문이 있으면 근거로 질문이 해소되는지 모델에 한 번 물음. 아니면 맥락에 한 줄, 호출 실패면 그대로
- 외부 조건 대기(blocked=external)는 [조건] 맥락과 사실을 모델에 한 번 물어 충족이면 풂. 호출 실패면 그대로
"""
import json
import logging
import os
import re
import sqlite3
import subprocess
from datetime import datetime, timezone

from app import evidence as refs
from app import progress
from app.db import meta_get, meta_set, now
from app.manager import lookups
from app.planner import requests
from app.progress.plan import PLANNER_ITEM, PLANNER_STAGE
from app.ranking import contexts
from app.linking import linker
from app.tracking import github

log = logging.getLogger(__name__)

KINDS = ("merged", "deployed", "report", "jira", "items")
OPEN = "status NOT IN ('done','invalid')"
VIA = "tracker"  # 닫으며 답한 확인 질문의 answered_via
ANSWER_KINDS = ("confirm", "action")  # 근거로 답하는 질문, 그 밖은 취소
DEFAULT_BRANCHES = ("main", "master", "HEAD")
WORKTREE = re.compile(r"^(.*?)/\.claude/worktrees/([^/]+)")
GITHUB_REMOTE = re.compile(r"github[\w.-]*[:/]+([\w.-]+/[\w.-]+?)(?:\.git)?/?$")
GIT_TIMEOUT_SEC = 5
SHARED_SESSION = 2  # 세션이 맡은 열린 할일이 이만큼이면 그 세션 근거를 쓰지 않음
CONTEXT_SOURCE = "manager"
UNRESOLVED = "tracker: {evidence} — 확인 질문 미해소: {reason}"  # 맥락 한 줄
EXTERNAL = "external"
CONDITION = "[조건]"
UNBLOCKED = "[조건 풀림]"
PREREQ_KEY = "tracker_prereq:{id}"  # meta — 마지막으로 조건을 물은 시각
PREREQ_EVERY_SEC = 3600
JSON_OBJECT = re.compile(r"\{.*\}", re.S)

SCHEMA = """
CREATE TABLE IF NOT EXISTS todo_closures(
  id INTEGER PRIMARY KEY,
  todo_id INTEGER NOT NULL REFERENCES todos(id) ON DELETE CASCADE,
  kind TEXT NOT NULL CHECK (kind IN ('merged','deployed','report','jira','items')),
  evidence TEXT NOT NULL CHECK (length(trim(evidence)) > 0),
  created_at TEXT NOT NULL,
  reported_at TEXT
);
CREATE INDEX IF NOT EXISTS todo_closures_unreported ON todo_closures(reported_at);
"""


def migrate(con):
    con.executescript(SCHEMA)
    con.commit()


def close(con, todo_id, kind, evidence):
    """열린 할일을 done 으로 닫고 근거를 남김(closure·reason). 열린 확인 질문은 근거로 답하고 결정 질문은 취소
    - 확인 질문과 결정 질문이 함께 열려 있으면 확인 질문만 답하고 할일은 그대로
    → closure id, 이미 닫혔거나 닫지 않았으면 None"""
    if kind not in KINDS:
        raise progress.PlanError(f"근거 종류는 {KINDS} 중 하나: {kind!r}")
    with progress.write(con):
        if not con.execute(f"SELECT 1 FROM todos WHERE id=? AND {OPEN}", (todo_id,)).fetchone():
            return None
        opened = progress.open_asks_of(con, todo_id)
        asks = [ask for ask in opened if ask["kind"] in ANSWER_KINDS]
        keep = bool(asks) and len(asks) < len(opened)
        for ask in asks:
            progress.answer_ask(con, ask["id"], ask["version"], text=evidence, via=VIA,
                                status="done" if ask is asks[-1] and not keep else None)
        if keep:
            return None
        if not asks:
            progress.set_status(con, todo_id, "done")
        note = f"{VIA}: {evidence}"
        con.execute("UPDATE todos SET mgr_reason = CASE WHEN COALESCE(mgr_reason, '') = '' THEN ?"
                    " ELSE mgr_reason || ' / ' || ? END WHERE id=?", (note, note, todo_id))
        return con.execute(
            "INSERT INTO todo_closures(todo_id, kind, evidence, created_at) VALUES (?,?,?,?)",
            (todo_id, kind, evidence, now())).lastrowid


def take_unreported(con):
    """아직 알리지 않은 닫힘 [{todo_id, title, kind, evidence, created_at}] — 알린 것으로 찍음"""
    with progress.write(con):
        rows = [dict(r) for r in con.execute(
            "SELECT c.id, c.todo_id, t.title, c.kind, c.evidence, c.created_at FROM todo_closures c"
            " JOIN todos t ON t.id = c.todo_id WHERE c.reported_at IS NULL ORDER BY c.id")]
        con.executemany("UPDATE todo_closures SET reported_at=? WHERE id=?", [(now(), r["id"]) for r in rows])
    return rows


def close_jira(con, done_keys):
    """Jira 완료 키가 출처인 열린 할일을 닫음 → 닫은 [{todo_id, kind, evidence}]"""
    keys = {k.strip().upper() for k in done_keys if k and k.strip()}
    out = []
    for row in con.execute(f"SELECT id, mgr_source_ref FROM todos WHERE {OPEN} AND mgr_source='jira'").fetchall():
        key = (row["mgr_source_ref"] or "").strip().upper()
        if key in keys:
            out.append(_closed(con, row["id"], "jira", f"Jira {key} 완료"))
    return out


def track(con, gh=github, ask_fn=None):
    """열린 할일마다 끝남 근거를 찾아 닫음 → 닫은 [{todo_id, kind, evidence}]"""
    out, shared, lookup_sessions = [], shared_sessions(con), _lookup_sessions()
    for row in con.execute(
            f"SELECT id, mgr_open_target FROM todos WHERE {OPEN} AND COALESCE(role, '') = '' ORDER BY id").fetchall():
        if requests.has_open(con, row["id"]):
            continue
        try:
            found = items_done(con, row["id"], lookup_sessions) or merge_evidence(con, row, gh, shared)
            if found and _resolves(con, row["id"], found[1], ask_fn):
                closed = _closed(con, row["id"], *found)
                if closed:
                    out.append(closed)
        except Exception:
            log.exception("할일 %s 끝남 판정 실패", row["id"])
    return out


def unblock(con, todo_id, reason=None):
    """외부 조건 대기를 풂 — blocked·notified_at 을 비우고 사유는 맥락 한 줄. 대기가 아니었으면 False"""
    with progress.write(con):
        changed = con.execute("UPDATE todos SET mgr_blocked=NULL, mgr_notified_at=NULL WHERE id=? AND mgr_blocked=?",
                              (todo_id, EXTERNAL)).rowcount
    if changed and (reason or "").strip():
        contexts.add(con, todo_id, CONTEXT_SOURCE, f"{UNBLOCKED} {reason.strip()}")
    return bool(changed)


def check_prereqs(con, gh=github, ask_fn=None):
    """외부 조건 대기 할일의 조건이 맞으면 풂 → 푼 [{todo_id, reason}]. 할일마다 PREREQ_EVERY_SEC 에 한 번 물음"""
    out = []
    for row in con.execute(f"SELECT id, title, mgr_open_target FROM todos WHERE {OPEN} AND mgr_blocked=?"
                           " ORDER BY id", (EXTERNAL,)).fetchall():
        try:
            key = PREREQ_KEY.format(id=row["id"])
            last = _time(meta_get(con, key))
            if last and (datetime.now(timezone.utc) - last).total_seconds() < PREREQ_EVERY_SEC:
                continue
            lines = [c["body"] for c in contexts.for_todo(con, row["id"])]
            conditions = [b for b in lines if b.startswith(CONDITION)]
            if not conditions:
                continue
            verdict = prereq_met(conditions, prereq_facts(con, row, lines, gh), ask_fn)
            if verdict is None:
                continue
            meta_set(con, key, now())
            if verdict["met"] and unblock(con, row["id"], verdict["reason"]):
                out.append({"todo_id": row["id"], "reason": verdict["reason"]})
        except Exception:
            log.exception("할일 %s 외부 조건 판정 실패", row["id"])
    return out


def prereq_facts(con, row, lines, gh=github):
    """조건 판정에 넘길 사실 — 지금 시각, 할일 제목·맥락, 걸린 PR 상태"""
    prs = []
    for slug, number in _pr_refs(con, row, []):
        pr = gh.pr(slug, number) or {}
        prs.append(f"{slug}#{number} {pr.get('state') or '조회 실패'}"
                   + (f" {pr['mergedAt']}" if pr.get("mergedAt") else ""))
    return {"now": datetime.now().astimezone().isoformat(timespec="minutes"), "title": row["title"],
            "contexts": [b for b in lines if not b.startswith(CONDITION)], "prs": prs}


def prereq_met(conditions, facts, ask_fn=None):
    """외부 조건이 사실로 맞는가 → {met, reason} | None(호출·읽기 실패)"""
    text = PREREQ.format(conditions="\n".join(conditions), now=facts["now"], title=facts["title"],
                         contexts="\n".join(f"- {c}" for c in facts["contexts"]) or "(없음)",
                         prs="\n".join(f"- {p}" for p in facts["prs"]) or "(없음)")
    data = _ask_json(text, ask_fn)
    reason = str(data.get("reason") or "").strip() if data else ""
    if not data or not isinstance(data.get("met"), bool) or not reason:
        return None
    return {"met": data["met"], "reason": reason}


def _ask_json(text, ask_fn):
    try:
        data = json.loads(JSON_OBJECT.search((ask_fn or linker.call_model)(text) or "").group())
    except Exception:
        return None
    return data if isinstance(data, dict) else None


def judge(question, evidence, ask_fn=None):
    """근거로 확인 질문이 해소되는가 → {resolved, reason} | None(호출·읽기 실패)"""
    data = _ask_json(JUDGE.format(question=question, evidence=evidence), ask_fn)
    reason = str(data.get("reason") or "").strip() if data else ""
    if not data or not isinstance(data.get("resolved"), bool) or not reason:
        return None
    return {"resolved": data["resolved"], "reason": reason}


def _resolves(con, todo_id, evidence, ask_fn):
    """열린 확인 질문이 없거나 모두 근거로 해소됨 → True. 미해소면 맥락 한 줄(같은 근거는 한 번만 물음)"""
    asks = [ask for ask in progress.open_asks_of(con, todo_id) if ask["kind"] in ANSWER_KINDS]
    if not asks:
        return True
    head = UNRESOLVED.format(evidence=evidence, reason="")
    if any(c["body"].startswith(head) for c in contexts.for_todo(con, todo_id)):
        return False
    for ask in asks:
        verdict = judge(ask["question"], evidence, ask_fn)
        if verdict is None:
            return False
        if not verdict["resolved"]:
            contexts.add(con, todo_id, CONTEXT_SOURCE, UNRESOLVED.format(evidence=evidence, reason=verdict["reason"]))
            return False
    return True


def items_done(con, todo_id, lookup_sessions=frozenset()):
    """계획 항목을 뺀 세부 할일이 모두 done·skipped 이고 이 할일의 진행으로 볼 done 이 하나 이상 → ('items', 근거)
    lookup_sessions: 조회 보조 세션, None(모름)이면 판정 안 함"""
    if lookup_sessions is None or _has_open_descendant(con, todo_id):
        return None
    ids = [r[0] for r in con.execute(
        "SELECT i.id FROM stage_items i JOIN todo_stages s ON s.id = i.stage_id WHERE s.todo_id=? AND s.is_record=0"
        " AND NOT (s.category_code=? AND s.title=? AND i.title=?)", (todo_id, *PLANNER_STAGE, PLANNER_ITEM))]
    statuses = [progress.item_status(con, i) for i in ids]
    if "done" not in statuses or not set(statuses) <= {"done", "skipped"}:
        return None
    if not _has_own_progress(con, todo_id, ids, lookup_sessions):
        return None
    return "items", f"세부 할일 {len(statuses)}개 모두 완료"


def _has_open_descendant(con, todo_id):
    return con.execute(
        "WITH RECURSIVE below(id) AS (SELECT id FROM todos WHERE parent_id=?"
        " UNION SELECT t.id FROM todos t JOIN below b ON t.parent_id = b.id)"
        f" SELECT 1 FROM todos WHERE id IN below AND {OPEN} LIMIT 1", (todo_id,)).fetchone() is not None


def _has_own_progress(con, todo_id, item_ids, lookup_sessions):
    """조회 보조가 아닌 쪽이 끝낸 수행이 있나. 다시 연 할일이면 그 시각 뒤의 것만"""
    reopened = _reopened_at(con, todo_id)
    runs = con.execute(
        "SELECT r.completed_at, x.claude_session_id FROM stage_item_runs r LEFT JOIN sessions x ON x.id = r.session_id"
        f" WHERE r.status='done' AND r.item_id IN ({','.join('?' * len(item_ids))})", item_ids)
    return any(sid not in lookup_sessions and (reopened is None or at > reopened) for at, sid in runs)


def _reopened_at(con, todo_id):
    """다시 연 시각, 없으면 None. 시각 칸이 생기기 전에 다시 연 할일은 마지막 닫힘 시각으로 대신함"""
    return con.execute(
        "SELECT MAX(at) FROM (SELECT reopened_at AS at FROM todos WHERE id=?"
        " UNION ALL SELECT created_at FROM todo_closures WHERE todo_id=?)", (todo_id, todo_id)).fetchone()[0]


def _lookup_sessions():
    """조회 보조 세션 집합, 매니저 DB 를 못 읽으면 None"""
    try:
        return lookups.task_lookup_sessions()
    except sqlite3.Error:
        log.exception("매니저 보조 기록을 못 읽음 → 이번에는 세부 할일 근거로 닫지 않음")
        return None


def shared_sessions(con):
    """열린 할일을 SHARED_SESSION 개 이상 맡은 세션 id"""
    return {r[0] for r in con.execute(
        f"SELECT x.session_id FROM session_todos x JOIN todos t ON t.id = x.todo_id WHERE t.{OPEN}"
        " GROUP BY x.session_id HAVING COUNT(*) >= ?", (SHARED_SESSION,))}


def merge_evidence(con, row, gh=github, shared=None):
    """병합·운영 배포 근거 → ('merged'|'deployed', 근거) 또는 None"""
    runs = _runs(con, row["id"])
    shared = shared_sessions(con) if shared is None else shared
    own = [r for r in runs if r["session_id"] not in shared]
    merges, states, seen = [], set(), set()
    for slug, number in _pr_refs(con, row, own):
        if (slug, number) not in seen:
            seen.add((slug, number))
            states.add(_add_pr(merges, slug, gh.pr(slug, number)))
    for slug, branch in _branches(own):
        for pr in gh.branch_prs(slug, branch):
            if (slug, pr.get("number")) not in seen:
                seen.add((slug, pr.get("number")))
                states.add(_add_pr(merges, slug, pr))
    merges += _local_merges(con, own)
    if states & {"OPEN", "CLOSED"} or not merges:
        return None
    started = max((_time(r["started_at"]) for r in runs if r["started_at"]), default=None)
    merged = max((m["at"] for m in merges if m["at"]), default=None)
    if started and (merged is None or merged < started):
        return None
    deploys = []
    for merge in merges:
        workflows = gh.prd_workflows(merge["slug"]) if merge["slug"] else ()
        if len(workflows) > 1:
            log.warning("%s 운영 배포 워크플로 후보 %d개 — 판정 안 함: %s", merge["slug"], len(workflows),
                        ", ".join(w.get("path") or w.get("name") or "?" for w in workflows))
            return None
        if workflows:
            deploys.append((merge, workflows[0]))
    if not deploys:
        return "merged", " · ".join(m["label"] for m in merges)
    lines = []
    for merge, workflow in deploys:
        last = gh.last_success(merge["slug"], workflow["id"])
        if not (last and merge["sha"] and gh.contains(merge["slug"], last["head_sha"], merge["sha"])):
            return None
        lines.append(f"{merge['label']} → 운영 배포 {workflow.get('name') or workflow.get('path')}"
                     f" {(last.get('created_at') or '')[:10]}")
    return "deployed", " · ".join(lines)


def _closed(con, todo_id, kind, evidence):
    if close(con, todo_id, kind, evidence) is None:
        return None
    return {"todo_id": todo_id, "kind": kind, "evidence": evidence}


def _add_pr(merges, slug, pr):
    """PR 하나 → 상태(OPEN·MERGED·CLOSED). 병합이면 merges 에 더함"""
    state = ((pr or {}).get("state") or "").upper()
    if state == "MERGED":
        merges.append({"slug": slug, "sha": ((pr.get("mergeCommit") or {}).get("oid")), "at": _time(pr.get("mergedAt")),
                       "label": f"PR {slug}#{pr.get('number')} 병합"})
    return state


def _runs(con, todo_id):
    return [dict(r) for r in con.execute(
        "SELECT COALESCE(r.cwd, s.cwd) AS cwd, s.git_branch AS branch, s.claude_session_id AS sid, r.started_at,"
        " r.session_id"
        " FROM stage_item_runs r JOIN stage_items i ON i.id = r.item_id JOIN todo_stages st ON st.id = i.stage_id"
        " LEFT JOIN sessions s ON s.id = r.session_id WHERE st.todo_id=? AND r.started_at IS NOT NULL", (todo_id,))]


def _pr_refs(con, row, runs):
    """산출물 PR — 할일 대상 주소, 할일 근거 문서, 수행 세션 결과 문서 → [(slug, 번호)]"""
    keys = [k for k in refs.extract(row["mgr_open_target"] or "") if k.startswith(f"{refs.PR}:")]
    keys += [r[0] for r in con.execute(
        "SELECT dst_id FROM edges WHERE src_kind='todo' AND src_id=? AND dst_kind='doc' AND dst_id LIKE 'pr:%'",
        (str(row["id"]),))]
    sids = sorted({r["sid"] for r in runs if r["sid"]})
    if sids:
        keys += [r[0] for r in con.execute(
            "SELECT dst_id FROM edges WHERE src_kind='session' AND relation='result' AND dst_kind='doc'"
            f" AND dst_id LIKE 'pr:%' AND src_id IN ({','.join('?' * len(sids))})", sids)]
    out = []
    for key in dict.fromkeys(keys):
        slug, _, number = key[len(refs.PR) + 1:].partition("#")
        if number.isdigit():
            out.append((slug, int(number)))
    return out


def _branches(runs):
    """수행 세션의 (저장소 slug, 브랜치) — 기본 브랜치·저장소 모름은 뺌"""
    out = []
    for run in runs:
        cwd = run["cwd"] or ""
        tree = WORKTREE.match(cwd)
        branch = run["branch"] or (f"worktree-{tree.group(2)}" if tree else None)
        slug = _slug(tree.group(1) if tree else cwd)
        if slug and branch and branch not in DEFAULT_BRANCHES and (slug, branch) not in out:
            out.append((slug, branch))
    return out


def _local_merges(con, runs):
    """대시보드가 병합한 워크트리"""
    paths = sorted({r["cwd"] for r in runs if r["cwd"] and WORKTREE.match(r["cwd"])})
    if not paths:
        return []
    rows = con.execute(
        "SELECT repo, branch, merged_at, merge_hash FROM worktrees WHERE merged_at IS NOT NULL"
        f" AND path IN ({','.join('?' * len(paths))})", paths).fetchall()
    return [{"slug": _slug(r["repo"]), "sha": r["merge_hash"], "at": _time(r["merged_at"]),
             "label": f"{os.path.basename(r['repo'])} 에 {r['branch']} 병합({(r['merge_hash'] or '')[:7]})"} for r in rows]


_SLUGS = {}


def _slug(path):
    """로컬 저장소 → GitHub owner/repo, 모르면 None"""
    if not path:
        return None
    if path not in _SLUGS:
        try:
            url = subprocess.run(["git", "-C", path, "remote", "get-url", "origin"], capture_output=True, text=True,
                                 timeout=GIT_TIMEOUT_SEC).stdout.strip()
        except (OSError, subprocess.TimeoutExpired):
            url = ""
        match = GITHUB_REMOTE.search(url)
        _SLUGS[path] = match.group(1) if match else None
    return _SLUGS[path]


def _time(text):
    try:
        at = datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return at if at.tzinfo else at.replace(tzinfo=timezone.utc)


JUDGE = """할일에 사용자에게 물은 확인 질문이 열려 있다. 아래 근거만으로 이 질문이 해소되는지 판정하라.

## 질문
{question}

## 근거
{evidence}

## 기준
근거가 질문이 확인하려던 것을 모두 보여 주면 resolved true.
질문에 근거가 다루지 않는 조건(설치·설정 등록·운영 반영·화면 확인·사용자 판단 등)이 남아 있으면 false.

JSON 하나만 출력한다:
{{"resolved": false, "reason": "한 줄"}}
"""


PREREQ = """할일이 외부 조건(일정·다른 팀·서비스 종료 등)을 기다리며 멈춰 있다. 아래 사실만으로 조건이 지금 충족됐는지 판정하라.

## 조건
{conditions}

## 사실
지금: {now}
할일: {title}
맥락(오래된 순):
{contexts}
걸린 PR:
{prs}

## 기준
사실이 조건 충족을 보여 줄 때만 met true. 사실에 없거나 애매하면 false.
reason: met 이면 충족 근거, 아니면 무엇이 아직인지 한 줄.

JSON 하나만 출력한다:
{{"met": false, "reason": "한 줄"}}
"""

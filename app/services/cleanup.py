"""매니저 탭 '청소' — 매니저 CLAUDE.md·전역 AGENTS.md·매니저 메모리를 항목별로 하루 한 번 취합, 고른 답 처리

- 항목: 기억 구조가 꺼내는 기준 단위 — 규칙 파일은 월간 정리 문장 단위(글머리표·문단·표 하나), 메모리는 파일 하나
- 발화: 기억 구조 recall_log 후보 상위 3(주입 후보)·10 등장 횟수와 마지막 등장, 기록 시작(record_since) 이후만
- 추가일: 매니저 CLAUDE.md 는 git blame 마지막 수정, 메모리는 파일 수정 시각, AGENTS.md 는 git 밖이라 없음
- 이슈: 오래 안 씀(규칙), 의미 없음·이동 후보(모델 항목 판정), 중복·충돌(임베딩 근접쌍 → 모델 판정)
- 모델 판정은 항목·쌍 원문 해시로 캐시 → 바뀐 것만 다시 물음
- 답: 매니저 CLAUDE.md·메모리 → 월간 정리 경로(manager.py memory-check answer), CLAUDE.md 는 모았다가 보조가 반영
- AGENTS.md → git 밖이라 사본을 남기고 바로 고침
- 이동 → 뇌 주입(memory mode inject) 전엔 원문 유지, 켜지면 기준을 moved:<키> 로 옮긴 뒤 원문 제거
"""
import fcntl
import hashlib
import json
import math
import operator
import os
import sqlite3
import struct
import subprocess
import sys
import time
from contextlib import contextmanager
from datetime import datetime

from app.constants import (
    CLAUDE_BIN,
    CLEANUP_DIR_ENV,
    CLEANUP_GLOBAL_RULES_DEFAULT,
    CLEANUP_GLOBAL_RULES_ENV,
    CLEANUP_JUDGE_BATCH,
    CLEANUP_JUDGE_MODEL,
    CLEANUP_JUDGE_TIMEOUT_SEC,
    CLEANUP_MANAGER_TIMEOUT_SEC,
    CLEANUP_MEMORY_DB_DEFAULT,
    CLEANUP_MEMORY_DB_ENV,
    CLEANUP_MIN_CHARS,
    CLEANUP_PAIR_LIMIT,
    CLEANUP_PAIR_MIN_SIM,
    CLEANUP_RECHECK_DAYS,
    CLEANUP_STALE_AGE_DAYS,
    CLEANUP_STALE_LOG_DAYS,
)
from app.db import resolve_path
from app.errors import Conflict, NotFound, Validation

RULES = "rules"
GLOBAL = "global"
MEMORY = "memory"
RULES_LABEL = "manager/CLAUDE.md"
GLOBAL_LABEL = "AGENTS.md"
VERDICTS = ("keep", "edit", "delete", "move", "hold")
ISSUE_ORDER = ("conflict", "duplicate", "meaningless", "stale", "move")
RECOMMENDS = ("keep", "edit", "delete", "move")
QUOTE_MAX = 1200
RULE_HEAD_MAX = 240
DAY = 86400
REPORT_FILE = "cleanup_report.json"
STATE_FILE = "cleanup_state.json"
LOCK_FILE = "cleanup.lock"
BUILD_LOCK_FILE = "cleanup_build.lock"
BACKUP_DIR = "agents-backup"
STAMP = "%Y-%m-%dT%H:%M:%S"
JUDGE_TEXT_MAX = 400

ITEM_SYSTEM = (
    "너는 Claude Code 에이전트의 규칙 파일(CLAUDE.md·AGENTS.md)과 메모리를 청소하는 검토자다. "
    "사용자 목표: 핵심 정체성(말투·사고방식·안전 원칙처럼 언제나 지킬 것)만 규칙 파일에 남기고, "
    "나머지는 '뇌'(상황에 맞을 때만 꺼내 주입하는 기억 저장소)가 맡게 한다.\n"
    "각 항목을 보고 이슈가 있는 것만 결과에 넣는다. 애매하면 넣지 않는다.\n"
    "- meaningless(의미 없음): 행동을 바꾸지 않는 문장 — 기본 동작과 같은 일반론, 내용 없는 선언, "
    "guard 가 있어 훅·코드가 이미 강제하는 것, 낡은 사실. recommend 는 delete, 고치면 살아나면 edit(고친 문장을 edit 에)\n"
    "- move(이동 후보): 언제나 지킬 정체성·안전 원칙이 아니라 특정 레포·도구·상황에서만 필요한 지식·사실·절차. recommend 는 move\n"
    "reason 은 왜 그렇게 보는지 매니저 의견 한 줄(60자 안팎), 명사형 종결 개조식(예: 'HK 작업 때만 필요한 경로 정보'). n 은 항목 번호"
)
ITEM_SCHEMA = {
    "type": "object",
    "properties": {"items": {"type": "array", "items": {
        "type": "object",
        "properties": {
            "n": {"type": "integer"},
            "issue": {"type": "string", "enum": ["meaningless", "move"]},
            "recommend": {"type": "string", "enum": ["delete", "edit", "move"]},
            "reason": {"type": "string"},
            "edit": {"type": "string"},
        },
        "required": ["n", "issue", "recommend", "reason"],
    }}},
    "required": ["items"],
}
PAIR_SYSTEM = (
    "너는 에이전트 규칙·메모리 문장 쌍을 검토한다. 임베딩이 가까운 쌍이라 주제만 비슷한 것이 많다.\n"
    "- duplicate: 같은 규칙을 두 번 씀 — 하나만 남기면 됨. drop 은 지울 쪽(a|b): 덜 구체적이거나 짧거나 낡은 쪽\n"
    "- conflict: 같은 상황에 서로 다른 행동을 요구. drop 은 고쳐야 할 쪽(a|b), 고친 문장을 edit 에\n"
    "주제만 비슷하거나 대상이 다른 것(예: HK 경로와 KT 경로)은 결과에 넣지 않는다.\n"
    "reason 은 한 줄(60자 안팎), 명사형 종결 개조식. a·b 라벨 대신 내용으로 지칭(예: '표 쪽이 예외까지 포함'). n 은 쌍 번호"
)
PAIR_SCHEMA = {
    "type": "object",
    "properties": {"pairs": {"type": "array", "items": {
        "type": "object",
        "properties": {
            "n": {"type": "integer"},
            "relation": {"type": "string", "enum": ["duplicate", "conflict"]},
            "drop": {"type": "string", "enum": ["a", "b"]},
            "reason": {"type": "string"},
            "edit": {"type": "string"},
        },
        "required": ["n", "relation", "drop", "reason"],
    }}},
    "required": ["pairs"],
}


# ---- 위치 ----

def data_dir():
    path = os.environ.get(CLEANUP_DIR_ENV) or os.path.dirname(resolve_path())
    os.makedirs(path, exist_ok=True)
    return path


def global_rules_path():
    return os.environ.get(CLEANUP_GLOBAL_RULES_ENV) or CLEANUP_GLOBAL_RULES_DEFAULT


def memory_db_path():
    return os.environ.get(CLEANUP_MEMORY_DB_ENV) or CLEANUP_MEMORY_DB_DEFAULT


def manager_home():
    from app.services import manager_panel

    return manager_panel.manager_home()


def _memory_check(home):
    """매니저 월간 정리 모듈 — 문장 분해·문장 id·상태를 그대로 씀"""
    if home not in sys.path:
        sys.path.insert(0, home)
    import memory_check

    return memory_check


def _ensure_brain(home):
    """세컨브레인(memory 패키지) 경로를 import 에 올림 — 위치는 매니저의 second_brain 이 정함"""
    if home not in sys.path:
        sys.path.insert(0, home)
    import second_brain

    second_brain.ensure()


def _now_stamp(now=None):
    return time.strftime(STAMP, time.localtime(now or time.time()))


def _read_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def _write_json(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    os.replace(tmp, path)


@contextmanager
def _locked(name=LOCK_FILE, blocking=True):
    with open(os.path.join(data_dir(), name), "w") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB))
        except BlockingIOError:
            yield False
            return
        yield True


def _hash(*parts):
    return hashlib.sha1("\n".join(parts).encode("utf-8")).hexdigest()[:16]


def _head(text):
    t = " ".join((text or "").split())
    if t.startswith("- "):
        t = t[2:]
    return t if len(t) <= RULE_HEAD_MAX else t[:RULE_HEAD_MAX].rsplit(" ", 1)[0] + " …"


# ---- 기억 구조(읽기) ----

def read_brain(path=None):
    """{standards, always, hits, record_since, inject_from, mode, vectors} — DB 없으면 빈 값"""
    path = path or memory_db_path()
    empty = {"standards": {}, "always": set(), "hits": {}, "record_since": None, "inject_from": None,
             "mode": "off", "vectors": {}}
    if not os.path.exists(path):
        return empty
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        out = dict(empty)
        rows = con.execute(
            "SELECT id, rule, kind, guard_ref, embedding FROM standard WHERE status='active' "
            "AND (id LIKE 'md:%' OR id LIKE 'mem:%')").fetchall()
        out["standards"] = {r[0]: {"rule": r[1], "kind": r[2], "guard": r[3]} for r in rows}
        out["vectors"] = {r[0]: _unit_vector(r[4]) for r in rows if r[4]}
        out["always"] = {"md:" + r[0][5:] for r in con.execute(
            "SELECT id FROM standard WHERE id LIKE 'safe:%' AND status='active'")}
        out["hits"] = _hits(con)
        meta = dict(con.execute("SELECT key, value FROM meta").fetchall())
        out["record_since"] = meta.get("record_since")
        out["inject_from"] = meta.get("inject_from")
        out["mode"] = _mode(meta)
        return out
    finally:
        con.close()


def brain_mode(path=None):
    """지금 뇌 주입 상태(off·record·inject) — meta 만 읽음, 취합 보고서보다 최신"""
    path = path or memory_db_path()
    if not os.path.exists(path):
        return "off"
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        return _mode(dict(con.execute("SELECT key, value FROM meta").fetchall()))
    finally:
        con.close()


def _mode(meta):
    """memory/api.py mode 와 같은 판정 — 환경변수·고정값 → 주입 시작일 전 record → 관문 통과면 inject"""
    forced = os.environ.get("MEMORY_MODE") or meta.get("mode")
    if forced in ("off", "record", "inject"):
        return forced
    if datetime.now().replace(microsecond=0).isoformat() < (meta.get("inject_from") or "9999"):
        return "record"
    return "inject" if meta.get("inject_gate") == "ok" else "record"


def _hits(con):
    """기준 id → {top3, top10, last}"""
    out = {}
    for at, raw in con.execute("SELECT at, candidates FROM recall_log"):
        try:
            ranked = json.loads(raw or "[]")
        except ValueError:
            continue
        for rank, entry in enumerate(ranked[:10]):
            sid = entry[0] if isinstance(entry, list) else entry
            hit = out.setdefault(sid, {"top3": 0, "top10": 0, "last": None})
            hit["top10"] += 1
            if rank < 3:
                hit["top3"] += 1
            hit["last"] = max(hit["last"] or "", at)
    return out


def _unit_vector(blob):
    values = struct.unpack(f"{len(blob) // 4}f", blob)
    norm = math.sqrt(sum(x * x for x in values)) or 1.0
    return tuple(x / norm for x in values)


# ---- 항목 모으기 ----

def _blame_dates(path):
    """줄 번호 → 마지막 수정일(YYYY-MM-DD), git 밖·실패면 빈 dict"""
    try:
        done = subprocess.run(["git", "blame", "--line-porcelain", os.path.basename(path)],
                              cwd=os.path.dirname(path), capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return {}
    if done.returncode != 0:
        return {}
    out, line_no = {}, 0
    for line in done.stdout.splitlines():
        if line.startswith("author-time "):
            stamp = int(line.split()[1])
        elif line.startswith("\t"):
            line_no += 1
            out[line_no] = time.strftime("%Y-%m-%d", time.localtime(stamp))
    return out


def collect(home=None, brain=None):
    """항목 목록 — 규칙 파일 문장(매니저 CLAUDE.md·AGENTS.md)과 메모리 파일"""
    home = home or manager_home()
    mc = _memory_check(home)
    brain = brain or {"standards": {}, "always": set(), "hits": {}}
    items = []
    for source, path, label in ((RULES, mc.rules_path(), RULES_LABEL), (GLOBAL, global_rules_path(), GLOBAL_LABEL)):
        dates = _blame_dates(path) if source == RULES else {}
        for unit in mc._units_of(path, label, "rules"):
            if len(unit["text"]) < CLEANUP_MIN_CHARS:
                continue
            lines = range(unit["line_no"], unit["end_line"] + 1)
            known = [dates[n] for n in lines if n in dates]
            checks = [mc.sentence_id(mc.RULES_NAME, unit["line"])] if source == RULES else []
            items.append(_item(brain, "md:" + unit["id"], source, label, path, unit["line_no"], unit["end_line"],
                               unit["text"], unit["line"], max(known) if known else None, checks))
    mem_dir = mc.memory_dir()
    try:
        names = sorted(n for n in os.listdir(mem_dir) if n.endswith(".md") and n != mc.INDEX)
    except OSError:
        names = []
    for name in names:
        path = os.path.join(mem_dir, name)
        units = mc._units_of(path, name, "memory")
        if not units:
            continue
        added = time.strftime("%Y-%m-%d", time.localtime(os.path.getmtime(path)))
        desc = mc._description(path) or name
        body = "\n".join(u["line"] for u in units)
        items.append(_item(brain, "mem:" + name[:-3], MEMORY, "memory/" + name, path, units[0]["line_no"],
                           units[-1]["end_line"], desc, body, added, [u["id"] for u in units]))
    return items


def _item(brain, key, source, label, path, line_no, end_line, text, quote, added, checks):
    standard = brain["standards"].get(key) or {}
    hit = brain["hits"].get(key) or {}
    return {
        "key": key, "source": source, "file": label, "path": path, "line_no": line_no, "end_line": end_line,
        "text": _head(standard.get("rule") or text), "quote": quote[:QUOTE_MAX], "line": quote,
        "kind": standard.get("kind"), "guard": standard.get("guard"), "always_on": key in brain["always"],
        "added": added, "hits3": hit.get("top3", 0), "hits10": hit.get("top10", 0), "last_hit": hit.get("last"),
        "checks": checks, "hash": _hash(key, quote),
    }


def near_pairs(items, vectors, min_sim=CLEANUP_PAIR_MIN_SIM, limit=CLEANUP_PAIR_LIMIT):
    """임베딩 코사인 상위 쌍 [(sim, key_a, key_b)] — 순수 파이썬, 430항목 약 4초"""
    keyed = [(it["key"], vectors[it["key"]]) for it in items if it["key"] in vectors]
    pairs = []
    for i, (key_a, vec_a) in enumerate(keyed):
        for key_b, vec_b in keyed[i + 1:]:
            sim = sum(map(operator.mul, vec_a, vec_b))
            if sim >= min_sim:
                pairs.append((round(sim, 3), key_a, key_b))
    pairs.sort(reverse=True)
    return pairs[:limit]


# ---- 모델 판정 ----

def ask_claude(system, prompt, schema):
    """claude -p 한 번 → 구조화 결과 dict, 실패는 예외 — 훅·MCP·도구 없이, 기억 주입 끔"""
    cmd = [CLAUDE_BIN, "-p", "--no-session-persistence", "--output-format", "json", "--model", CLEANUP_JUDGE_MODEL,
           "--system-prompt", system, "--tools", "", "--strict-mcp-config",
           "--settings", json.dumps({"disableAllHooks": True}), "--json-schema", json.dumps(schema, ensure_ascii=False)]
    done = subprocess.run(cmd, input=prompt, capture_output=True, text=True, timeout=CLEANUP_JUDGE_TIMEOUT_SEC,
                          cwd=data_dir(), env=dict(os.environ, MEMORY_MODE="off"))
    if not done.stdout.strip():
        raise RuntimeError(f"claude 출력 없음: {done.stderr[-300:]}")
    outer = json.loads(done.stdout)
    if outer.get("is_error"):
        raise RuntimeError(f"claude 오류: {str(outer.get('result'))[:300]}")
    data = outer.get("structured_output")
    if data is None:
        data = json.loads(outer.get("result") or "{}")
    return data


def _judge_line(n, item):
    extra = [f"종류:{item['kind']}"] if item.get("kind") else []
    if item.get("guard"):
        extra.append(f"guard:{item['guard']}")
    if item.get("always_on"):
        extra.append("상시 안전 기준")
    return (f"[{n}] ({item['file']}{' ' + ' '.join(extra) if extra else ''}) 요약: {item['text']}\n"
            f"    원문: {' '.join(item['line'].split())[:JUDGE_TEXT_MAX]}")


def judge_items(items, cache, ask=ask_claude):
    """캐시에 없는 항목만 배치로 물음 → 캐시 갱신, 실패 메시지 목록 반환"""
    todo = [it for it in items if it["hash"] not in cache]
    errors = []
    for start in range(0, len(todo), CLEANUP_JUDGE_BATCH):
        batch = todo[start:start + CLEANUP_JUDGE_BATCH]
        prompt = "\n".join(_judge_line(n, it) for n, it in enumerate(batch, 1))
        try:
            result = ask(ITEM_SYSTEM, prompt, ITEM_SCHEMA)
        except Exception as error:  # 호출 실패 → 그 배치는 캐시하지 않고 다음 취합 때 다시
            errors.append(str(error)[:300])
            continue
        got = {r.get("n"): r for r in result.get("items") or []}
        for n, it in enumerate(batch, 1):
            cache[it["hash"]] = _clean_item(got.get(n))
    return errors


def _clean_item(raw):
    if not raw or raw.get("issue") not in ("meaningless", "move") or raw.get("recommend") not in RECOMMENDS:
        return None
    return {"type": raw["issue"], "recommend": raw["recommend"], "reason": (raw.get("reason") or "").strip(),
            "edit": (raw.get("edit") or "").strip() or None}


def judge_pairs(pairs, by_key, cache, ask=ask_claude):
    """캐시에 없는 쌍만 한 번에 물음 → 캐시 갱신, 실패 메시지 목록 반환"""
    todo = [p for p in pairs if _pair_hash(p, by_key) not in cache]
    if not todo:
        return []
    lines = []
    for n, (sim, key_a, key_b) in enumerate(todo, 1):
        lines.append(f"[{n}] 유사도 {sim}\n  a {_judge_line('a', by_key[key_a])}\n  b {_judge_line('b', by_key[key_b])}")
    try:
        result = ask(PAIR_SYSTEM, "\n".join(lines), PAIR_SCHEMA)
    except Exception as error:  # 호출 실패 → 캐시하지 않고 다음 취합 때 다시
        return [str(error)[:300]]
    got = {r.get("n"): r for r in result.get("pairs") or []}
    for n, pair in enumerate(todo, 1):
        raw = got.get(n)
        ok = raw and raw.get("relation") in ("duplicate", "conflict") and raw.get("drop") in ("a", "b")
        cache[_pair_hash(pair, by_key)] = {
            "relation": raw["relation"], "drop": raw["drop"], "reason": (raw.get("reason") or "").strip(),
            "edit": (raw.get("edit") or "").strip() or None} if ok else None
    return []


def _pair_hash(pair, by_key):
    return _hash(PAIR_SYSTEM, by_key[pair[1]]["hash"], by_key[pair[2]]["hash"])


# ---- 이슈 조립 ----

def assemble(items, item_cache, pair_cache, pairs, log_days, now=None):
    """항목마다 issues·recommend·reason 을 붙임"""
    now = now or time.time()
    by_key = {it["key"]: it for it in items}
    for it in items:
        it["issues"] = []
        judged = item_cache.get(it["hash"])
        if judged:
            it["issues"].append(dict(judged))
        stale = _stale(it, log_days, now)
        if stale:
            it["issues"].append(stale)
    for pair in pairs:
        verdict = pair_cache.get(_pair_hash(pair, by_key))
        if not verdict:
            continue
        drop, keep = (pair[1], pair[2]) if verdict["drop"] == "a" else (pair[2], pair[1])
        fix = "delete" if verdict["relation"] == "duplicate" else "edit"
        by_key[drop]["issues"].append({"type": verdict["relation"], "recommend": fix, "reason": verdict["reason"],
                                       "edit": verdict["edit"] if fix == "edit" else None, "partner": keep})
        by_key[keep]["issues"].append({"type": verdict["relation"], "recommend": "keep", "reason": verdict["reason"],
                                       "edit": None, "partner": drop})
    for it in items:
        it["issues"].sort(key=lambda x: ISSUE_ORDER.index(x["type"]))
        acting = [x for x in it["issues"] if x["recommend"] != "keep"]
        first = (acting or it["issues"] or [None])[0]
        it["recommend"] = first["recommend"] if first else None
        it["reason"] = first["reason"] if first else None
    return items


def _stale(item, log_days, now):
    if log_days is None or log_days < CLEANUP_STALE_LOG_DAYS or item["hits10"] or item["always_on"]:
        return None
    if item["added"]:
        age = (now - time.mktime(time.strptime(item["added"], "%Y-%m-%d"))) / DAY
        if age < CLEANUP_STALE_AGE_DAYS:
            return None
    recommend = "move" if item.get("kind") == "fact" else "delete"
    return {"type": "stale", "recommend": recommend, "edit": None,
            "reason": f"발화 기록 {log_days}일 동안 한 번도 후보에 오르지 않음"}


def _log_days(record_since, now):
    if not record_since:
        return None
    try:
        start = time.mktime(time.strptime(record_since[:19], STAMP))
    except ValueError:
        return None
    return int((now - start) // DAY)


# ---- 취합 ----

def build(home=None, ask=ask_claude, brain_path=None, now=None, release=True):
    """하루 한 번 취합 → 보고서 저장, 이동 대기 정리·모은 CLAUDE.md 답 반영까지"""
    now = now or time.time()
    home = home or manager_home()
    with _locked(BUILD_LOCK_FILE, blocking=False) as got:
        if not got:
            raise Conflict("이미 취합 중입니다")
        released = release_moves(home, brain_path) if release else []
        brain = read_brain(brain_path)
        items = collect(home, brain)
        old = _read_json(os.path.join(data_dir(), REPORT_FILE), {})
        item_cache = dict((old.get("cache") or {}).get("items") or {})
        pair_cache = dict((old.get("cache") or {}).get("pairs") or {})
        by_key = {it["key"]: it for it in items}
        pairs = near_pairs(items, brain["vectors"])
        errors = judge_items(items, item_cache, ask) + judge_pairs(pairs, by_key, pair_cache, ask)
        log_days = _log_days(brain["record_since"], now)
        assemble(items, item_cache, pair_cache, pairs, log_days, now)
        live = {it["hash"] for it in items}
        live_pairs = {_pair_hash(p, by_key) for p in pairs}
        report = {
            "built_at": _now_stamp(now), "record_since": brain["record_since"], "log_days": log_days,
            "inject_from": brain["inject_from"], "mode": brain["mode"], "errors": errors, "released": released,
            "items": [{k: v for k, v in it.items() if k not in ("line", "path", "hash")} for it in items],
            "cache": {"items": {h: v for h, v in item_cache.items() if h in live},
                      "pairs": {h: v for h, v in pair_cache.items() if h in live_pairs}},
        }
        _write_json(os.path.join(data_dir(), REPORT_FILE), report)
    rules = apply_rules(home) if _pending_rules(home) else None
    return {"built_at": report["built_at"], "items": len(items), "issues": sum(1 for it in items if it["issues"]),
            "errors": errors, "released": released, "rules": rules}


# ---- 화면 ----

def listing(home=None):
    """보고서 + 답 기록 → 화면 모양. 아직 취합 전이면 items 빈 목록"""
    home = home or manager_home()
    report = _read_json(os.path.join(data_dir(), REPORT_FILE), {})
    state = _read_json(os.path.join(data_dir(), STATE_FILE), {})
    answers = state.get("answers") or {}
    built = report.get("built_at")
    now = time.time()
    items = []
    for it in report.get("items") or []:
        answer = answers.get(it["key"])
        it = dict(it, answer=answer, open=_actionable(it) and not _settled(answer, built, now))
        items.append(it)
    items.sort(key=lambda it: (not it["open"], _rank(it), -it["hits10"]))
    return {
        "built_at": built, "record_since": report.get("record_since"), "log_days": report.get("log_days"),
        "stale_from_days": CLEANUP_STALE_LOG_DAYS, "inject_from": report.get("inject_from"),
        "mode": brain_mode(), "errors": report.get("errors") or [], "items": items,
        "pending": {"rules": _pending_rules(home), "round_rules": _round_rules(home),
                    "moves": len(state.get("moves") or {})},
        "building": _building(),
    }


def _actionable(item):
    """권장이 유지뿐인 이슈(중복·충돌 쌍의 남길 쪽)만 있으면 봐야 할 이슈 아님 — 짝 쪽에서 처리"""
    return any(issue["recommend"] != "keep" for issue in item.get("issues") or [])


def _rank(item):
    issues = [x for x in item.get("issues") or [] if x["recommend"] != "keep"]
    return ISSUE_ORDER.index(issues[0]["type"]) if issues else len(ISSUE_ORDER)


def _settled(answer, built, now):
    """답한 항목은 이슈 목록에서 뺌 — 보류는 다음 취합에 다시, 유지는 RECHECK_DAYS 동안"""
    if not answer:
        return False
    if answer["verdict"] == "hold":
        return bool(built) and answer["at"] >= built
    if answer["verdict"] == "keep":
        at = time.mktime(time.strptime(answer["at"], STAMP))
        return now - at < CLEANUP_RECHECK_DAYS * DAY
    return True


def _building():
    with _locked(BUILD_LOCK_FILE, blocking=False) as got:
        return not got


def _pending_rules(home):
    try:
        return len(_memory_check(home).load_state().get("pending_rule_edits") or [])
    except Exception:  # 매니저 상태 파일 깨짐 → 반영 대기 0 으로 보임
        return 0


def _running_round(home):
    """진행 중인 월간 정리 회차 또는 None — 회차 안 문장의 CLAUDE.md 답은 회차 끝에 반영"""
    try:
        rnd = _memory_check(home).load_state().get("round")
    except Exception:  # 매니저 상태 파일 깨짐 → 회차 없음으로 봄
        return None
    return rnd if rnd and rnd.get("status") == "running" else None


def _round_rules(home):
    rnd = _running_round(home)
    return len(rnd.get("rule_edits") or []) if rnd else 0


def start_build(home=None):
    """화면의 '지금 취합' → dash.py cleanup-build 를 뒤에서 띄움(모델 판정에 수 분)"""
    if _building():
        raise Conflict("이미 취합 중입니다")
    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    log = open(os.path.join(data_dir(), "cleanup_build.log"), "a")
    subprocess.Popen([sys.executable, os.path.join(root, "dash.py"), "cleanup-build"], cwd=root,
                     stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, start_new_session=True)
    return {"started": True}


# ---- 답 처리 ----

def _manager_cli(home, *args):
    done = subprocess.run([sys.executable, os.path.join(home, "manager.py"), *args], cwd=home, capture_output=True,
                          text=True, timeout=CLEANUP_MANAGER_TIMEOUT_SEC, stdin=subprocess.DEVNULL)
    if done.returncode != 0:
        tail = (done.stdout or done.stderr).strip().splitlines()[-3:]
        raise Conflict(" ".join(tail) or f"manager.py {' '.join(args)} exit {done.returncode}")
    return done.stdout


def _memory_answer(home, check_id, verdict, text=None):
    args = ["memory-check", "answer", check_id, verdict]
    if verdict == "edit":
        args += ["--", text]
    _manager_cli(home, *args)


def answer(key, verdict, text=None, home=None):
    """화면에서 고른 답 처리 → {key, verdict, note}"""
    if verdict not in VERDICTS:
        raise Validation(f"답은 {'·'.join(VERDICTS)} 중 하나여야 합니다")
    text = (text or "").strip()
    if verdict == "edit" and not text:
        raise Validation("고칠 문장을 적어 주세요")
    home = home or manager_home()
    item = next((it for it in collect(home) if it["key"] == key), None)
    if not item:
        raise NotFound("그 문장이 그새 바뀌었습니다 — 다시 취합한 뒤 고르세요")
    with _locked():
        state = _read_json(os.path.join(data_dir(), STATE_FILE), {})
        note = _answer_item(home, state, item, verdict, text)
        _write_json(os.path.join(data_dir(), STATE_FILE), state)
    return {"key": key, "verdict": verdict, "note": note}


def answer_many(keys, verdict, home=None):
    """여러 항목에 같은 답 → {verdict, done: [키], failed: [{key, error}], notes: [안내]}

    - 개선은 항목마다 문장이 달라 받지 않음
    - 항목은 한 번만 모음(274항목 약 0.8초), AGENTS.md 는 아래 줄부터 지움 → 앞 항목 줄 번호 유지
    - 한 항목 실패 → 나머지 계속, 실패만 반환
    """
    if verdict not in VERDICTS:
        raise Validation(f"답은 {'·'.join(VERDICTS)} 중 하나여야 합니다")
    if verdict == "edit":
        raise Validation("개선은 항목마다 문장이 달라 하나씩 고르세요")
    keys = list(dict.fromkeys(k for k in (keys or []) if isinstance(k, str) and k))
    if not keys:
        raise Validation("처리할 항목을 고르세요")
    home = home or manager_home()
    by_key = {it["key"]: it for it in collect(home)}
    order = sorted((k for k in keys if k in by_key),
                   key=lambda k: (by_key[k]["source"] == GLOBAL, -by_key[k]["line_no"]))
    done, failed, notes = [], [], []
    failed.extend({"key": k, "error": "그 문장이 그새 바뀌었습니다 — 다시 취합한 뒤 고르세요"}
                  for k in keys if k not in by_key)
    with _locked():
        path = os.path.join(data_dir(), STATE_FILE)
        state = _read_json(path, {})
        try:
            for key in order:
                try:
                    note = _answer_item(home, state, by_key[key], verdict, "")
                except (Conflict, NotFound, Validation) as error:
                    failed.append({"key": key, "error": str(error)})
                    continue
                done.append(key)
                if note and note not in notes:
                    notes.append(note)
        finally:
            _write_json(path, state)
    return {"verdict": verdict, "done": done, "failed": failed, "notes": notes}


def _answer_item(home, state, item, verdict, text):
    """답 하나 반영 + state 기록(저장은 부르는 쪽) → 안내 문구"""
    key = item["key"]
    if verdict == "move":
        note = "뇌 주입이 켜지면 기준을 옮기고 원문을 지웁니다"
        state.setdefault("moves", {})[key] = {"at": _now_stamp(), "source": item["source"], "file": item["file"],
                                             "text": item["text"]}
    else:
        note = _apply(home, item, verdict, text)
        (state.get("moves") or {}).pop(key, None)
    state.setdefault("answers", {})[key] = {"verdict": verdict, "at": _now_stamp(), "text": text or None,
                                            "note": note}
    return note


def _apply(home, item, verdict, text):
    if item["source"] == RULES:
        if verdict in ("edit", "delete"):
            rnd = _running_round(home)
            in_round = bool(rnd) and item["checks"][0] in (rnd.get("items") or [])
            _memory_answer(home, item["checks"][0], verdict, text)
            if in_round:
                return "월간 정리 회차가 끝날 때 CLAUDE.md 에 반영합니다"
            return "CLAUDE.md 반영 대기에 넣었습니다 — 보조가 워크트리에서 고쳐 병합합니다"
        _memory_answer(home, item["checks"][0], verdict)
        return ""
    if item["source"] == GLOBAL:
        if verdict in ("edit", "delete"):
            _edit_global(home, item, verdict, text)
            return "AGENTS.md 를 고쳤습니다(사본은 agents-backup)"
        return ""
    checks = item["checks"]
    if verdict == "edit":
        _memory_answer(home, checks[0], "edit", text)
        for check in checks[1:]:
            _memory_answer(home, check, "delete")
        return "메모리 본문을 고친 문장으로 바꿨습니다"
    for check in checks:
        _memory_answer(home, check, verdict)
    return "메모리 파일을 지웠습니다" if verdict == "delete" else ""


def _edit_global(home, item, verdict, text):
    """AGENTS.md 직접 수정 — git 밖이라 고치기 전 사본"""
    mc = _memory_check(home)
    path = item["path"]
    with open(path, encoding="utf-8") as f:
        lines = f.read().splitlines()
    start, end = item["line_no"] - 1, item["end_line"]
    if "\n".join(x.strip() for x in lines[start:end]) != item["line"]:
        raise Conflict("AGENTS.md 가 그새 바뀌었습니다 — 다시 취합한 뒤 고르세요")
    backup = os.path.join(data_dir(), BACKUP_DIR)
    os.makedirs(backup, exist_ok=True)
    with open(os.path.join(backup, "AGENTS.md." + time.strftime("%Y%m%d-%H%M%S")), "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    if verdict == "delete":
        del lines[start:end]
    elif "\n" in text:
        lines[start:end] = text.splitlines()
    else:
        lines[start:end] = [mc._edited_line({"label": "", "line": item["line"]}, text)]
    mode = os.stat(path).st_mode & 0o777
    tmp = path + ".cleanup.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    os.chmod(tmp, mode)
    os.replace(tmp, path)


def apply_rules(home=None):
    """모은 매니저 CLAUDE.md 답을 보조에 넘김(memory-check apply)"""
    home = home or manager_home()
    out = _manager_cli(home, "memory-check", "apply")
    try:
        return json.loads(out)
    except ValueError:
        return {"note": out.strip()[-200:]}


# ---- 이동 ----

def release_moves(home, brain_path=None):
    """뇌 주입이 켜졌으면 이동 대기 항목의 기준을 moved:<키> 로 옮긴 뒤 원문 제거 → 처리한 키 목록"""
    path = brain_path or memory_db_path()
    if brain_mode(path) != "inject":
        return []
    with _locked():
        state = _read_json(os.path.join(data_dir(), STATE_FILE), {})
        moves = state.get("moves") or {}
        if not moves:
            return []
        items = {it["key"]: it for it in collect(home)}
        done = []
        for key in list(moves):
            item = items.get(key)
            if item:
                _copy_standard(home, path, key)
                _apply(home, item, "delete", "")
            moves.pop(key)
            done.append(key)
            state.setdefault("answers", {}).setdefault(key, {})["note"] = "뇌로 옮기고 원문을 지웠습니다"
        _write_json(os.path.join(data_dir(), STATE_FILE), state)
    return done


def _copy_standard(home, path, key):
    """기준을 moved:<키> 로 복제(조각 연결·임베딩 포함) 뒤 원래 기준 보관 — 원문 삭제 뒤에도 뇌에 남김"""
    _ensure_brain(home)
    from memory import db as mdb
    from memory import episodes

    con = mdb.connect(path)
    try:
        con.row_factory = sqlite3.Row
        row = con.execute("SELECT * FROM standard WHERE id=?", (key,)).fetchone()
        if not row:
            return
        sid = "moved:" + key
        episodes.add_standard(con, sid=sid, rule=row["rule"], quote=row["quote"], kind=row["kind"],
                              type_id=row["type_id"], origin="moved", source_ref=row["source_ref"])
        con.execute("UPDATE standard SET embedding=?, embed_model=?, tagged_at=? WHERE id=?",
                    (row["embedding"], row["embed_model"], row["tagged_at"], sid))
        for frag in con.execute("SELECT fragment_id, weight, origin FROM standard_fragment WHERE standard_id=?",
                                (key,)).fetchall():
            con.execute("INSERT OR IGNORE INTO standard_fragment(standard_id,fragment_id,weight,origin,rev) "
                        "VALUES (?,?,?,?,?)", (sid, frag[0], frag[1], frag[2], mdb.next_rev(con)))
        # 원래 기준 보관 — mem: 기준은 파일이 지워져도 적재가 보관하지 않아 복제본과 겹침
        con.execute("UPDATE standard SET status='archived', updated_at=?, rev=? WHERE id=?",
                    (mdb.now(), mdb.next_rev(con), key))
        con.commit()
    finally:
        con.close()

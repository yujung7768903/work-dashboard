"""할일 자리 판정 재현 — 정답셋(tests/fixtures/linker_gold.json)의 할일마다 그 할일이 생긴 순간의 정보로
linker 를 다시 돌려 맞혔는지 센다. DB 는 읽기만 한다.

    python3 -m app.services.linker_eval [--db PATH] [--only ID,ID] [--jobs 4] [--out result.json]

현재 구조(spawn·매니저가 실제로 붙인 자리)도 같은 기준으로 채점해 기준선으로 같이 낸다 —
생긴 뒤 LIVE_WINDOW_MIN 분 안에 생긴 상위 연결만 '그때 붙은 자리' 로 본다(나중에 사람이 묶은 것은 빼고)

request 가 있는 정답은 DB 할일 대신 그 요청 글을 at 시각 기준으로 판정 — 할일 아님 맞힘·할일 오판률 집계
"""
import argparse
import json
import os
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

from app.constants import DEFAULT_DB_PATH
from app.services import linker

GOLD = os.path.join(os.path.dirname(__file__), "..", "..", "tests", "fixtures", "linker_gold.json")
LIVE_WINDOW_MIN = 10
BINS = ((0.8, 1.01), (0.6, 0.8), (0.0, 0.6))


def load_gold(path=GOLD):
    with open(path) as handle:
        gold = json.load(handle)
    groups = gold.get("groups", {})
    for item in gold["items"]:
        accept = set()
        for target in item["target"]:
            accept |= set(groups[target]) if isinstance(target, str) else {target}
        item["accept"] = accept
    return gold["items"]


def item_input(con, todo_id):
    """그 할일이 생길 때 판정에 들어갔을 정보 — 제목·지시문(note)·띄운 레포·출처 세션의 할일"""
    row = con.execute("SELECT * FROM todos WHERE id=?", (todo_id,)).fetchone()
    session = con.execute(
        "SELECT s.cwd, s.claude_session_id FROM session_todos st JOIN sessions s ON s.id = st.session_id"
        " WHERE st.todo_id=? ORDER BY st.created_at LIMIT 1", (todo_id,)).fetchone()
    origin_todo = None
    if session:
        origin = con.execute(
            "SELECT origin_session_id, created_at FROM session_origins WHERE claude_session_id=?",
            (session["claude_session_id"],)).fetchone()
        if origin and origin["origin_session_id"]:
            found = con.execute(
                "SELECT st.todo_id FROM session_todos st JOIN sessions s ON s.id = st.session_id"
                " WHERE s.claude_session_id=? AND st.created_at<=? ORDER BY st.created_at DESC LIMIT 1",
                (origin["origin_session_id"], origin["created_at"])).fetchone()
            origin_todo = found["todo_id"] if found else None
    item = {
        "title": row["title"],
        "body": row["note"] or row["mgr_detail"] or "",
        "cwd": session["cwd"] if session else None,
        "origin_todo_id": origin_todo,
    }
    return item, row["created_at"]


def live_placement(con, todo_id, created_at):
    """생긴 직후 실제로 붙은 상위(없으면 None)"""
    until = (datetime.fromisoformat(created_at[:19]) + timedelta(minutes=LIVE_WINDOW_MIN)).isoformat()
    row = con.execute(
        "SELECT src_id FROM edges WHERE relation='parent' AND dst_kind='todo' AND dst_id=? AND src_kind='todo'"
        " AND state<>'rejected' AND created_at<=? ORDER BY id LIMIT 1", (str(todo_id), until)).fetchone()
    return int(row["src_id"]) if row else None


def judge_one(db_path, gold_item, ask=linker.ask):
    con = sqlite3.connect(db_path)
    con.row_factory = sqlite3.Row
    try:
        if "request" in gold_item:
            data = linker.facts(con, gold_item["request"], as_of=gold_item["at"])
            verdict, live = ask(data), None
        else:
            item, created_at = item_input(con, gold_item["id"])
            data = linker.facts(con, item, as_of=created_at, exclude=[gold_item["id"]])
            verdict = ask(data)
            live = live_placement(con, gold_item["id"], created_at)
    finally:
        con.close()
    return {"id": gold_item["id"], "verdict": verdict, "live": live, "candidates": len(data["candidates"])}


def score(gold_items, results):
    by_id = {r["id"]: r for r in results}
    rows = []
    for item in gold_items:
        result = by_id.get(item["id"])
        if not result:
            continue
        verdict = result["verdict"]
        tree1 = verdict["target"] in item["accept"] or (not item["accept"] and verdict["action"] == linker.CHAT)
        tree3 = tree1 or any(alt in item["accept"] for alt in verdict["alternatives"])
        action = verdict["action"] in item["action"]
        rows.append({
            "id": item["id"], "sure": item["sure"], "gold_chat": linker.CHAT in item["action"],
            "pred_chat": verdict["action"] == linker.CHAT, "tree1": tree1, "tree3": tree3, "action": action,
            "both": tree1 and action, "confidence": verdict["confidence"],
            "live_tree": result["live"] in item["accept"],
            "pred": f"{verdict['action']}→{verdict['target']}({verdict['kind']})", "reason": verdict["reason"],
        })
    return rows


def summary(rows):
    def rate(sub, key):
        return f"{sum(r[key] for r in sub)}/{len(sub)}" if sub else "0/0"

    out = {}
    for name, sub in (("전체", rows), ("확실한 라벨", [r for r in rows if r["sure"]])):
        out[name] = {
            "현재 구조 트리 정답": rate(sub, "live_tree"),
            "판정 트리@1": rate(sub, "tree1"),
            "판정 트리@3": rate(sub, "tree3"),
            "깊이(action)": rate(sub, "action"),
            "트리+깊이": rate(sub, "both"),
        }
    chat = [r for r in rows if r["gold_chat"]]
    tasks = [r for r in rows if not r["gold_chat"]]
    out["할일 아님"] = {
        "할일 아님 맞힘": rate(chat, "pred_chat"),
        "할일을 할일 아님으로 오판": rate(tasks, "pred_chat"),
    }
    out["확신 구간별 트리+깊이"] = {
        f"{low:.1f}~{min(high, 1.0):.1f}": rate([r for r in rows if low <= r["confidence"] < high], "both")
        for low, high in BINS
    }
    return out


def main(argv=None):
    parser = argparse.ArgumentParser(description="할일 자리 판정 재현")
    parser.add_argument("--db", default=DEFAULT_DB_PATH)
    parser.add_argument("--only", default="")
    parser.add_argument("--jobs", type=int, default=4)
    parser.add_argument("--out", default="")
    args = parser.parse_args(argv)
    gold = load_gold()
    if args.only:
        wanted = {int(x) if x.isdigit() else x for x in args.only.split(",")}
        gold = [g for g in gold if g["id"] in wanted]
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        results = list(pool.map(lambda g: judge_one(args.db, g), gold))
    rows = score(gold, results)
    report = {"summary": summary(rows), "rows": rows}
    if args.out:
        with open(args.out, "w") as handle:
            json.dump(report, handle, ensure_ascii=False, indent=1)
    print(json.dumps(report["summary"], ensure_ascii=False, indent=1))
    for row in rows:
        if not row["both"]:
            print(f"  틀림 #{row['id']} {row['pred']} conf={row['confidence']:.2f} — {row['reason'][:90]}")


if __name__ == "__main__":
    main()

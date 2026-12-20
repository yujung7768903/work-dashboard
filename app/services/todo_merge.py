"""같은 일 두 카드를 하나로 합친다 — 중복(duplicate) 제안을 확인했을 때.

남길 할일(keep)로 합칠 할일(drop)의 진행 단계(수행)·단계·하위·근거·관련 연결을 옮기고, drop 은 끝냄(매니저 할일이면 무효)
으로 닫는다. drop 을 선행으로 기다리던 할일은 keep 을 기다리게 바꾼다 — 그대로 두면 drop 이 닫히는 순간
keep 이 안 끝났는데도 풀린다. 중복 연결(keep → drop)은 확정으로 남아 '#drop 은 #keep 으로 합침' 기록이 된다
"""
import sqlite3

from app.constants import ACYCLIC_RELATIONS, NODE_TODO, PARENT_COLUMN_CREATORS, REL_DUPLICATE, REL_PARENT, REL_RELATED
from app.db import now
from app.repositories import graph as graph_repo

MERGED_MARK = "[합침]"


def merge(con, keep, drop):
    """트랜잭션은 부르는 쪽(graph.set_state)"""
    keep, drop = int(keep), int(drop)
    k, d = str(keep), str(drop)
    stamp = now()
    _move_stages(con, keep, drop)
    for edge in [dict(r) for r in con.execute(
            "SELECT * FROM edges WHERE ((src_kind=? AND src_id=?) OR (dst_kind=? AND dst_id=?)) AND relation<>?",
            (NODE_TODO, d, NODE_TODO, d, REL_DUPLICATE))]:
        _move(con, edge, d, k, stamp)
    con.execute("UPDATE todos SET parent_id=? WHERE parent_id=? AND id<>?", (keep, drop, keep))
    if con.execute("SELECT parent_id FROM todos WHERE id=?", (keep,)).fetchone()["parent_id"] is None:
        row = con.execute(
            f"SELECT src_id FROM edges WHERE relation=? AND dst_kind=? AND dst_id=? AND src_kind=? AND state='confirmed'"
            f" AND created_by IN ({','.join('?' * len(PARENT_COLUMN_CREATORS))}) LIMIT 1",
            (REL_PARENT, NODE_TODO, k, NODE_TODO, *PARENT_COLUMN_CREATORS)).fetchone()
        if row:
            con.execute("UPDATE todos SET parent_id=? WHERE id=?", (int(row["src_id"]), keep))
    for row in con.execute("SELECT id, mgr_after_ids FROM todos WHERE mgr_after_ids IS NOT NULL").fetchall():
        ids = [x.strip() for x in row["mgr_after_ids"].split(",") if x.strip()]
        if d in ids:
            moved = list(dict.fromkeys(k if x == d else x for x in ids if not (x == d and row["id"] == keep)))
            con.execute("UPDATE todos SET mgr_after_ids=? WHERE id=?", (",".join(moved) or None, row["id"]))
    con.execute(
        "UPDATE todos SET status='done', completed_at=?, updated_at=?, parent_id=NULL,"
        " note=TRIM(COALESCE(note, '') || char(10) || ?),"
        " mgr_status=CASE WHEN mgr_kind IS NOT NULL THEN 'invalid' ELSE mgr_status END WHERE id=?",
        (stamp, stamp, f"{MERGED_MARK} #{keep} 로 합침", drop))


def _move_stages(con, keep, drop):
    """drop 의 단계(수행 포함)를 keep 뒤에 이어 붙임"""
    offset = con.execute("SELECT COALESCE(MAX(seq), 0) FROM todo_stages WHERE todo_id=?", (keep,)).fetchone()[0]
    con.execute("UPDATE todo_stages SET todo_id=?, seq=seq+? WHERE todo_id=?", (keep, offset, drop))


def _move(con, edge, d, k, stamp):
    """drop 쪽 끝을 keep 으로. 자기 자신·순환·이미 있는 연결이 되면 지운다"""
    src = (edge["src_kind"], k if (edge["src_kind"], edge["src_id"]) == (NODE_TODO, d) else edge["src_id"])
    dst = (edge["dst_kind"], k if (edge["dst_kind"], edge["dst_id"]) == (NODE_TODO, d) else edge["dst_id"])
    if edge["relation"] == REL_RELATED and dst < src:
        src, dst = dst, src
    drop_it = src == dst or (edge["relation"] in ACYCLIC_RELATIONS
                             and graph_repo.reaches(con, edge["relation"], dst, src))
    if not drop_it:
        try:
            con.execute("UPDATE edges SET src_kind=?, src_id=?, dst_kind=?, dst_id=?, updated_at=? WHERE id=?",
                        (*src, *dst, stamp, edge["id"]))
            return
        except sqlite3.IntegrityError:  # keep 에 같은 연결이 이미 있다
            pass
    con.execute("DELETE FROM edges WHERE id=?", (edge["id"],))

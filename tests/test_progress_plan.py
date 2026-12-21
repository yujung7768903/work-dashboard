"""계획 등록과 수행 기록"""
import unittest

from app.progress import (
    PlanError,
    StaleError,
    claim,
    finish_run,
    finish_session_runs,
    live_planner,
    register_plan,
    skip_item,
    start_run,
)
from app.db import transaction
from tests.support import temp_db

T = "2026-12-20T00:00:00+00:00"


def count(con, where):
    return con.execute(f"SELECT COUNT(*) FROM {where}").fetchone()[0]


def make_todo(con, title="t"):
    cur = con.execute(
        "INSERT INTO todos(title, sort_order, created_at, updated_at) VALUES(?, 1, ?, ?)",
        (title, T, T),
    )
    con.commit()
    return cur.lastrowid


def make_session(con, name):
    cur = con.execute(
        "INSERT INTO sessions(claude_session_id, started_at, last_seen_at) VALUES(?, ?, ?)", (name, T, T)
    )
    con.commit()
    return cur.lastrowid


class PlanTest(unittest.TestCase):
    def setUp(self):
        self.con = temp_db()
        self.todo = make_todo(self.con)
        self.session = make_session(self.con, "s1")

    def tearDown(self):
        self.con.close()

    def test_register_creates_stages_items_and_planned_runs(self):
        out = register_plan(self.con, self.todo, [
            {"category": "research", "title": "조사", "items": [
                {"key": "g", "title": "구글 조사", "target_count": 30},
                {"key": "t", "title": "스레드 조사", "target_count": 30}]},
            {"category": "build", "title": "제작", "items": [{"key": "i", "title": "구현", "after": ["g", "t"]}]},
        ])
        self.assertEqual(len(out["stage_ids"]), 2)
        self.assertEqual(set(out["item_ids"]), {"g", "t", "i"})
        self.assertEqual(count(self.con, "stage_item_runs WHERE status='planned'"), 3)
        self.assertEqual(count(self.con, "item_dependencies"), 2)

    def test_register_appends_to_existing_plan(self):
        register_plan(self.con, self.todo, [{"category": "build", "title": "제작", "items": [{"key": "a", "title": "A"}]}])
        first = self.con.execute("SELECT id FROM stage_items").fetchone()[0]
        register_plan(self.con, self.todo, [{"category": "qa", "title": "QA", "items": [
            {"key": "b", "title": "B", "after": [first]}]}])
        seqs = [r[0] for r in self.con.execute("SELECT seq FROM todo_stages ORDER BY seq")]
        self.assertEqual(seqs, [1, 2])
        self.assertEqual(count(self.con, "item_dependencies"), 1)

    def test_session_fills_session_runs(self):
        register_plan(self.con, self.todo, [{"category": "build", "title": "제작", "items": [
            {"title": "A", "runs": [{"executor": "session"}]}]}], session_id=self.session)
        self.assertEqual(count(self.con, f"stage_item_runs WHERE session_id={self.session}"), 1)

    def test_keyless_items_with_same_title_keep_both(self):
        out = register_plan(self.con, self.todo, [{"category": "build", "title": "제작", "items": [
            {"title": "수정"}, {"title": "수정"}]}])
        self.assertEqual(sorted(out["item_ids"]), ["0.0", "0.1"])
        self.assertEqual(len(set(out["item_ids"].values())), 2)

    def test_subagent_run_without_agent_ref_rejected(self):
        with self.assertRaises(PlanError):
            register_plan(self.con, self.todo, [{"category": "build", "title": "제작", "items": [
                {"title": "A", "runs": [{"executor": "subagent"}]}]}])
        with self.assertRaises(PlanError):
            register_plan(self.con, self.todo, [{"category": "build", "title": "제작", "items": [
                {"title": "A", "runs": [{"executor": "robot"}]}]}])
        self.assertEqual(count(self.con, "todo_stages"), 0)

    def test_start_without_executor_rejected(self):
        out = register_plan(self.con, self.todo, [{"category": "build", "title": "제작", "items": [{"title": "A"}]}])
        with self.assertRaises(PlanError):
            start_run(self.con, out["run_ids"][0])

    def test_failed_without_reason_rejected(self):
        run = claim(self.con, self.session, self.todo)
        with self.assertRaises(PlanError):
            finish_run(self.con, run, "failed")

    def test_cycle_rolls_back_everything(self):
        with self.assertRaises(PlanError):
            register_plan(self.con, self.todo, [{"category": "build", "title": "제작", "items": [
                {"key": "a", "title": "A", "after": ["b"]}, {"key": "b", "title": "B", "after": ["a"]}]}])
        self.assertEqual(count(self.con, "todo_stages"), 0)
        self.assertFalse(self.con.in_transaction)

    def test_unknown_after_key_rejected(self):
        with self.assertRaises(PlanError):
            register_plan(self.con, self.todo, [{"category": "build", "title": "제작", "items": [
                {"key": "a", "title": "A", "after": ["zz"]}]}])
        self.assertEqual(count(self.con, "todo_stages"), 0)

    def test_claim_without_plan_creates_planning_item(self):
        run = claim(self.con, self.session, self.todo)
        row = self.con.execute(
            "SELECT r.status, i.title, s.category_code FROM stage_item_runs r"
            " JOIN stage_items i ON i.id=r.item_id JOIN todo_stages s ON s.id=i.stage_id WHERE r.id=?",
            (run,),
        ).fetchone()
        self.assertEqual(tuple(row), ("running", "계획 세우기", "plan"))

    def test_claim_twice_is_idempotent(self):
        self.assertEqual(claim(self.con, self.session, self.todo), claim(self.con, self.session, self.todo))
        self.assertEqual(count(self.con, "stage_item_runs"), 1)

    def test_claim_with_existing_plan_adds_planning_item(self):
        register_plan(self.con, self.todo, [{"category": "build", "title": "제작", "items": [{"title": "A"}]}])
        claim(self.con, self.session, self.todo)
        self.assertEqual(count(self.con, "stage_items WHERE title='계획 세우기'"), 1)

    def test_second_session_joins_without_planning_again(self):
        claim(self.con, self.session, self.todo)
        run = claim(self.con, make_session(self.con, "s2"), self.todo)
        self.assertEqual(live_planner(self.con, self.todo), self.session)
        self.assertEqual(count(self.con, "stage_items WHERE title='계획 세우기'"), 1)
        item = self.con.execute(
            "SELECT i.title, s.is_record FROM stage_item_runs r JOIN stage_items i ON i.id=r.item_id"
            " JOIN todo_stages s ON s.id=i.stage_id WHERE r.id=?", (run,)).fetchone()
        self.assertEqual(tuple(item), ("참여", 1))

    def test_ended_planner_is_retired_and_replaced(self):
        first = claim(self.con, self.session, self.todo)
        self.con.execute("UPDATE sessions SET state='ended' WHERE id=?", (self.session,))
        self.con.commit()
        second = make_session(self.con, "s2")
        claim(self.con, second, self.todo)
        self.assertEqual(live_planner(self.con, self.todo), second)
        status = self.con.execute("SELECT status FROM stage_item_runs WHERE id=?", (first,)).fetchone()[0]
        self.assertEqual(status, "done")
        self.assertEqual(count(self.con, "stage_items WHERE title='계획 세우기'"), 1)

    def test_finished_planning_item_is_reused(self):
        first = claim(self.con, self.session, self.todo)
        finish_run(self.con, first, "done")
        claim(self.con, make_session(self.con, "s2"), self.todo)
        self.assertEqual(count(self.con, "stage_items WHERE title='계획 세우기'"), 1)

    def test_claim_returns_session_planned_run(self):
        out = register_plan(self.con, self.todo, [{"category": "build", "title": "제작", "items": [
            {"title": "A", "runs": [{"executor": "session"}]}]}], session_id=self.session)
        self.assertEqual(claim(self.con, self.session, self.todo), out["run_ids"][0])

    def test_start_run_twice_raises_stale(self):
        out = register_plan(self.con, self.todo, [{"category": "build", "title": "제작", "items": [{"title": "A"}]}])
        run = out["run_ids"][0]
        start_run(self.con, run, executor="session", session_id=self.session)
        with self.assertRaises(StaleError):
            start_run(self.con, run, executor="session", session_id=self.session)

    def test_finish_run_records_failure(self):
        run = claim(self.con, self.session, self.todo)
        finish_run(self.con, run, "failed", fail_reason="403")
        row = self.con.execute("SELECT status, fail_reason, completed_at FROM stage_item_runs WHERE id=?", (run,)).fetchone()
        self.assertEqual((row[0], row[1]), ("failed", "403"))
        self.assertIsNotNone(row[2])
        with self.assertRaises(StaleError):
            finish_run(self.con, run, "done")

    def test_finish_run_rejects_unknown_status(self):
        run = claim(self.con, self.session, self.todo)
        with self.assertRaises(PlanError):
            finish_run(self.con, run, "planned")

    def test_finish_session_runs_only_touches_that_session(self):
        mine = claim(self.con, self.session, self.todo)
        other_todo = make_todo(self.con, "u")
        theirs = claim(self.con, make_session(self.con, "s2"), other_todo)
        self.assertEqual(finish_session_runs(self.con, self.session), [mine])
        status = dict(self.con.execute("SELECT id, status FROM stage_item_runs").fetchall())
        self.assertEqual(status, {mine: "done", theirs: "running"})

    def test_skip_item(self):
        out = register_plan(self.con, self.todo, [{"category": "build", "title": "제작", "items": [{"key": "a", "title": "A"}]}])
        skip_item(self.con, out["item_ids"]["a"], "필요 없음")
        self.assertEqual(count(self.con, "stage_items WHERE skip_reason='필요 없음'"), 1)
        with self.assertRaises(PlanError):
            skip_item(self.con, out["item_ids"]["a"], " ")


if __name__ == "__main__":
    unittest.main()


class JoinTransactionTest(unittest.TestCase):
    def setUp(self):
        self.con = temp_db()
        self.todo = make_todo(self.con)
        self.session = make_session(self.con, "s1")

    def tearDown(self):
        self.con.close()

    def test_outer_rollback_drops_runs(self):
        with self.assertRaises(RuntimeError):
            with transaction(self.con):
                claim(self.con, self.session, self.todo)
                raise RuntimeError("바깥 실패")
        self.assertEqual(count(self.con, "stage_item_runs"), 0)
        self.assertEqual(count(self.con, "todo_stages"), 0)

    def test_caught_inner_error_rolls_back_only_inner(self):
        with transaction(self.con):
            claim(self.con, self.session, self.todo)
            try:
                register_plan(self.con, self.todo, [{"category": "build", "title": "제작", "items": [
                    {"key": "a", "title": "A", "after": ["b"]}, {"key": "b", "title": "B", "after": ["a"]}]}])
            except PlanError:
                pass
        self.assertEqual(count(self.con, "todo_stages WHERE category_code='build'"), 0)
        self.assertEqual(count(self.con, "stage_item_runs"), 1)

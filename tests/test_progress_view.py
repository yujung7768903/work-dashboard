"""진행 지도 파생 값"""
import unittest

from app.progress import (
    claim, columns, finish_run, item_status, map_payload, open_ask, progress, record_past_run,
    register_plan, stage_times, start_run,
)
from tests.support import temp_db
from tests.test_progress_plan import make_session, make_todo


def build(*items):
    return [{"category": "build", "title": "제작", "items": list(items)}]


class ViewTest(unittest.TestCase):
    def setUp(self):
        self.con = temp_db()
        self.todo = make_todo(self.con)
        self.session = make_session(self.con, "s1")

    def tearDown(self):
        self.con.close()

    def run_item(self, run_id, status="done", session=None):
        start_run(self.con, run_id, executor="session", session_id=session or self.session)
        finish_run(self.con, run_id, status, fail_reason="x" if status == "failed" else None)

    def set_span(self, run_id, start, end):
        self.con.execute("UPDATE stage_item_runs SET started_at=?, completed_at=? WHERE id=?", (start, end, run_id))
        self.con.commit()

    def test_progress_drops_when_item_added(self):
        out = register_plan(self.con, self.todo, build({"key": "a", "title": "A"}, {"key": "b", "title": "B"}))
        self.run_item(out["run_ids"][0])
        self.assertEqual(progress(self.con, self.todo), {"done": 1, "total": 2, "percent": 50})
        register_plan(self.con, self.todo, build({"title": "C"}))
        self.assertEqual(progress(self.con, self.todo)["percent"], 33)

    def test_progress_without_items_is_none(self):
        self.assertEqual(progress(self.con, self.todo), {"done": 0, "total": 0, "percent": None})

    def test_record_stage_excluded(self):
        record_past_run(self.con, self.session, self.todo)
        self.assertEqual(progress(self.con, self.todo)["total"], 0)
        self.assertEqual(map_payload(self.con, self.todo)["stages"], [])

    def test_planner_item_hidden_from_map_and_progress(self):
        finish_run(self.con, claim(self.con, self.session, self.todo), "done")
        register_plan(self.con, self.todo, build({"title": "A"}))
        self.assertEqual(progress(self.con, self.todo)["total"], 1)
        stages = map_payload(self.con, self.todo)["stages"]
        self.assertEqual([stage["category"] for stage in stages], ["build"])

    def test_plan_stage_titled_like_planner_keeps_user_items(self):
        claim(self.con, self.session, self.todo)
        register_plan(self.con, self.todo, [{"category": "plan", "title": "계획", "items": [{"title": "범위 정하기"}]}])
        titles = [item["title"] for stage in map_payload(self.con, self.todo)["stages"]
                  for card in stage["cards"] for item in card["items"]]
        self.assertEqual(titles, ["범위 정하기"])

    def test_failed_and_skipped_count_as_finished(self):
        out = register_plan(self.con, self.todo, build({"key": "a", "title": "A"}, {"key": "b", "title": "B"}))
        self.run_item(out["run_ids"][0], "failed")
        self.con.execute("UPDATE stage_items SET skip_reason='불필요' WHERE id=?", (out["item_ids"]["b"],))
        self.assertEqual(progress(self.con, self.todo)["percent"], 100)
        self.assertEqual(item_status(self.con, out["item_ids"]["a"]), "failed")
        self.assertEqual(item_status(self.con, out["item_ids"]["b"]), "skipped")

    def test_columns_follow_longest_path(self):
        out = register_plan(self.con, self.todo, build(
            {"key": "a", "title": "A"}, {"key": "b", "title": "B"},
            {"key": "c", "title": "C", "after": ["a", "b"]}, {"key": "d", "title": "D", "after": ["c"]}))
        ids = out["item_ids"]
        self.assertEqual(columns(self.con, self.todo), {ids["a"]: 0, ids["b"]: 0, ids["c"]: 1, ids["d"]: 2})

    def test_cards_split_by_executor(self):
        out = register_plan(self.con, self.todo, [{"category": "research", "title": "조사", "items": [
            {"key": "g", "title": "구글"}, {"key": "t", "title": "스레드"}]}])
        self.run_item(out["run_ids"][0])
        self.run_item(out["run_ids"][1], session=make_session(self.con, "s2"))
        cards = map_payload(self.con, self.todo)["stages"][0]["cards"]
        self.assertEqual(len(cards), 2)

    def test_unassigned_items_share_one_card(self):
        register_plan(self.con, self.todo, build({"title": "A"}, {"title": "B"}))
        cards = map_payload(self.con, self.todo)["stages"][0]["cards"]
        self.assertEqual([(c["executor"], len(c["items"])) for c in cards], [(None, 2)])

    def test_unassigned_items_join_planner_card(self):
        finish_run(self.con, claim(self.con, self.session, self.todo), "done")
        out = register_plan(self.con, self.todo, [{"category": "qa", "title": "QA", "items": [
            {"key": "a", "title": "A"}, {"key": "b", "title": "B", "after": ["a"]}]}])
        self.run_item(out["run_ids"][0])
        cards = map_payload(self.con, self.todo)["stages"][0]["cards"]
        self.assertEqual([(c["executor"], c["session_id"], len(c["items"])) for c in cards],
                         [("session", self.session, 2)])

    def test_separate_session_items_get_own_cards(self):
        finish_run(self.con, claim(self.con, self.session, self.todo), "done")
        register_plan(self.con, self.todo, [{"category": "qa", "title": "QA", "items": [
            {"title": "A", "worker": "session"}, {"title": "B", "worker": "session"}, {"title": "C"}]}])
        cards = map_payload(self.con, self.todo)["stages"][0]["cards"]
        self.assertEqual(sorted((c["worker"] or "", len(c["items"])) for c in cards),
                         [("", 1), ("session", 1), ("session", 1)])

    def test_missed_parallel_detected(self):
        out = register_plan(self.con, self.todo, [{"category": "research", "title": "조사", "items": [
            {"key": "g", "title": "구글"}, {"key": "t", "title": "스레드"}]}])
        g, t = out["run_ids"]
        self.run_item(g)
        self.run_item(t)
        self.set_span(g, "2026-12-20T00:00:00+00:00", "2026-12-20T01:00:00+00:00")
        self.set_span(t, "2026-12-20T01:00:00+00:00", "2026-12-20T02:00:00+00:00")
        ids = out["item_ids"]
        self.assertEqual(map_payload(self.con, self.todo)["missed_parallel"], [[ids["g"], ids["t"]]])

    def test_items_after_unfinished_item_are_not_missed_parallel(self):
        out = register_plan(self.con, self.todo, build(
            {"key": "p", "title": "P"}, {"key": "b", "title": "B", "after": ["p"]}, {"key": "c", "title": "C", "after": ["p"]}))
        _, b, c = out["run_ids"]
        self.run_item(b)
        self.run_item(c)
        self.set_span(b, "2026-12-20T00:00:00+00:00", "2026-12-20T01:00:00+00:00")
        self.set_span(c, "2026-12-20T01:00:00+00:00", "2026-12-20T02:00:00+00:00")
        self.assertEqual(map_payload(self.con, self.todo)["missed_parallel"], [])

    def test_planning_item_is_not_missed_parallel(self):
        planning = claim(self.con, self.session, self.todo)
        finish_run(self.con, planning, "done")
        out = register_plan(self.con, self.todo, build({"title": "A"}))
        self.run_item(out["run_ids"][0])
        self.set_span(planning, "2026-12-20T00:00:00+00:00", "2026-12-20T01:00:00+00:00")
        self.set_span(out["run_ids"][0], "2026-12-20T01:00:00+00:00", "2026-12-20T02:00:00+00:00")
        self.assertEqual(map_payload(self.con, self.todo)["missed_parallel"], [])

    def test_stage_times_of_missing_stage_is_none(self):
        self.assertIsNone(stage_times(self.con, 9999))

    def test_dependent_items_are_not_missed_parallel(self):
        out = register_plan(self.con, self.todo, build({"key": "a", "title": "A"}, {"key": "b", "title": "B", "after": ["a"]}))
        a, b = out["run_ids"]
        self.run_item(a)
        self.run_item(b)
        self.set_span(a, "2026-12-20T00:00:00+00:00", "2026-12-20T01:00:00+00:00")
        self.set_span(b, "2026-12-20T01:00:00+00:00", "2026-12-20T02:00:00+00:00")
        self.assertEqual(map_payload(self.con, self.todo)["missed_parallel"], [])

    def test_pending_ask_overrides_doing(self):
        run = claim(self.con, self.session, self.todo)
        item = self.con.execute("SELECT item_id FROM stage_item_runs WHERE id=?", (run,)).fetchone()[0]
        self.assertEqual(item_status(self.con, item), "doing")
        open_ask(self.con, self.todo, "confirm", "확인?", item_id=item)
        self.assertEqual(item_status(self.con, item), "pending_confirm")

    def test_question_item_follows_last_closed_ask(self):
        from app.progress import answer_ask, cancel_ask, question_item
        answered, cancelled = question_item(self.con, self.todo, "고르기"), question_item(self.con, self.todo, "확인")
        ask = open_ask(self.con, self.todo, "decision", "고르기?", item_id=answered, options=[{"label": "A"}, {"label": "B"}])
        answer_ask(self.con, ask, 0, text="A", via="test")
        ask = open_ask(self.con, self.todo, "confirm", "확인?", item_id=cancelled)
        cancel_ask(self.con, ask, 0)
        self.assertEqual(item_status(self.con, answered), "done")
        self.assertEqual(item_status(self.con, cancelled), "skipped")
        self.assertEqual(progress(self.con, self.todo)["done"], 2)

    def test_stage_times_end_only_when_all_finished(self):
        out = register_plan(self.con, self.todo, build({"title": "A"}, {"title": "B"}))
        stage = out["stage_ids"][0]
        self.run_item(out["run_ids"][0])
        started, completed = stage_times(self.con, stage)
        self.assertIsNotNone(started)
        self.assertIsNone(completed)
        self.run_item(out["run_ids"][1])
        self.assertIsNotNone(stage_times(self.con, stage)[1])

    def test_needs_close_when_all_items_finished(self):
        out = register_plan(self.con, self.todo, build({"title": "A"}))
        self.assertFalse(map_payload(self.con, self.todo)["needs_close"])
        self.run_item(out["run_ids"][0])
        payload = map_payload(self.con, self.todo)
        self.assertTrue(payload["needs_close"])
        self.assertEqual(payload["edges"], [])


if __name__ == "__main__":
    unittest.main()

"""맥락·ranker·대기열 — 모델은 가짜로 바꿔 반영 규칙만 본다"""
import unittest
from datetime import date

from app import ranking
from app.errors import Validation
from app.ranking import queue, ranker
from app.repositories import categories as category_repo
from app.repositories import todos as todo_repo
from tests.support import temp_db


def fixed(level, before=None, reason="근거"):
    return lambda text: {"level": level, "before": before, "reason": reason}


class QueueTest(unittest.TestCase):
    def test_deadline_floor(self):
        fri = date(2026, 12, 18)
        self.assertEqual(queue.deadline_floor("2026-12-17", fri), 4)
        self.assertEqual(queue.deadline_floor("2026-12-18", fri), 3)
        self.assertEqual(queue.deadline_floor("2026-12-22", fri), 3)  # 월·화 = 영업일 2일
        self.assertEqual(queue.deadline_floor("2026-12-23", fri), 0)
        self.assertEqual(queue.deadline_floor("모름", fri), 0)

    def test_effective_priority_is_max(self):
        self.assertEqual(queue.effective_priority(1, "2000-01-01"), 4)
        self.assertEqual(queue.effective_priority(2, None), 2)
        self.assertEqual(queue.effective_priority(None, None), 0)


class RankingTest(unittest.TestCase):
    def setUp(self):
        self.con = temp_db()
        self.category = category_repo.list_all(self.con)[0]["id"]

    def _todo(self, title, priority=None, parent_id=None):
        tid = todo_repo.create(self.con, title, category_id=self.category, parent_id=parent_id)["id"]
        if priority is not None:
            self.con.execute("UPDATE todos SET priority=? WHERE id=?", (priority, tid))
            self.con.commit()
        return tid

    def _pos(self, tid):
        return self.con.execute("SELECT queue_pos FROM todos WHERE id=?", (tid,)).fetchone()[0]

    def test_new_todo_goes_to_tail(self):
        a, b = self._todo("a"), self._todo("b")
        self.assertLess(self._pos(a), self._pos(b))

    def test_rank_before_takes_midpoint(self):
        a, b = self._todo("a", 2), self._todo("b", 2)
        c = self._todo("c")
        result = ranking.rank(self.con, c, ask_fn=fixed(2, before=b))
        self.assertEqual(result["level"], 2)
        self.assertEqual(self._pos(c), (self._pos(a) + self._pos(b)) / 2)
        row = self.con.execute("SELECT priority, reason FROM todo_rankings WHERE todo_id=?", (c,)).fetchone()
        self.assertEqual(tuple(row), (2, "근거"))

    def test_rank_before_first_and_tail(self):
        a = self._todo("a", 3)
        b = self._todo("b")
        ranking.rank(self.con, b, ask_fn=fixed(3, before=a))
        self.assertLess(self._pos(b), self._pos(a))
        c = self._todo("c", 3)
        d = self._todo("d")
        ranking.rank(self.con, d, ask_fn=fixed(3, before=999))  # 그 단계에 없는 id → 맨 뒤
        self.assertGreater(self._pos(d), self._pos(c))

    def test_model_failure_changes_nothing(self):
        a = self._todo("a", 1)
        before = self._pos(a)
        self.assertIsNone(ranking.rank(self.con, a, ask_fn=lambda text: None))
        self.assertEqual(self._pos(a), before)
        self.assertEqual(self.con.execute("SELECT priority FROM todos WHERE id=?", (a,)).fetchone()[0], 1)
        self.assertEqual(self.con.execute("SELECT COUNT(*) FROM todo_rankings").fetchone()[0], 0)

    def test_parse(self):
        self.assertEqual(ranker.parse('앞말 {"level": 3, "before": "#12", "reason": "장애"}'),
                         {"level": 3, "before": 12, "reason": "장애"})
        self.assertIsNone(ranker.parse('{"level": 5, "before": null, "reason": "x"}'))
        self.assertIsNone(ranker.parse('{"level": 2, "before": null, "reason": ""}'))
        self.assertIsNone(ranker.parse("판정 못 함"))

    def test_prompt_carries_context_and_parent(self):
        top = self._todo("상위 목표", 3)
        ranking.contexts.add(self.con, top, "user", "이번 주 안에 끝내야 함")
        child = self._todo("하위", parent_id=top)
        ranking.contexts.add(self.con, child, "manager", "운영 장애 관련")
        seen = {}
        ranking.rank(self.con, child, hint="사용자가 급하다고 함", ask_fn=lambda text: seen.setdefault("t", text) and None)
        for part in ("이번 주 안에 끝내야 함", "운영 장애 관련", "사용자가 급하다고 함", "상위 목표"):
            self.assertIn(part, seen["t"])

    def test_context_validation(self):
        a = self._todo("a")
        with self.assertRaises(Validation):
            ranking.contexts.add(self.con, a, "bot", "x")
        with self.assertRaises(Validation):
            ranking.contexts.add(self.con, a, "user", "  ")

    def test_stale_ids_follow_own_and_parent_context(self):
        top = self._todo("top")
        child = self._todo("child", parent_id=top)
        other = self._todo("other")
        self.assertEqual(ranking.stale_ids(self.con), [])
        self.con.execute("INSERT INTO todo_rankings(todo_id, priority, reason, created_at) VALUES (?, 2, 'r', ?)",
                         (child, "2026-12-01T00:00:00+00:00"))
        self.con.execute("INSERT INTO todo_contexts(todo_id, body, source, created_at) VALUES (?, 'x', 'user', ?)",
                         (top, "2026-12-02T00:00:00+00:00"))
        self.assertEqual(ranking.stale_ids(self.con), [top, child])
        self.con.execute("INSERT INTO todo_rankings(todo_id, priority, reason, created_at) VALUES (?, 2, 'r', ?)",
                         (child, "2026-12-03T00:00:00+00:00"))
        self.assertEqual(ranking.stale_ids(self.con), [top])
        self.assertNotIn(other, ranking.stale_ids(self.con))

    def test_defer_moves_to_level_tail(self):
        a, b = self._todo("a", 2), self._todo("b", 2)
        self._todo("high", 4)
        queue.defer(self.con, a)
        self.assertGreater(self._pos(a), self._pos(b))


if __name__ == "__main__":
    unittest.main()

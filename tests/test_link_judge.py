"""할일 연관성 판정 반영(link_judge)과 같은 일 합치기(todo_merge). 모델은 가짜 판정으로 대신한다"""
import unittest

from app.constants import EDGE_CONFIRMED, EDGE_PROPOSED, NODE_TODO, REL_DUPLICATE, REL_PARENT, REL_RELATED
from app.repositories import categories as category_repo
from app.repositories import graph as graph_repo
from app.repositories import todos as todo_repo
from app.services import link_judge
from tests.support import temp_db


def fake(**verdict):
    base = {"action": "task", "target": None, "kind": "none", "alternatives": [], "confidence": 0.0, "reason": "r",
            "similar": [], "similar_confidence": 0.0}
    return lambda data: {**base, **verdict}


class LinkJudgeTest(unittest.TestCase):
    def setUp(self):
        self.con = temp_db()
        self.category = category_repo.list_all(self.con)[0]["id"]

    def _todo(self, title, **fields):
        return todo_repo.create(self.con, title, category_id=self.category, **fields)["id"]

    def _edge(self, src, dst, relation):
        return graph_repo._find(self.con, (NODE_TODO, str(src)), (NODE_TODO, str(dst)), relation)

    def test_sure_parent_is_confirmed_with_parent_id(self):
        goal, new = self._todo("토스 지원"), self._todo("토스 지원 — 이력서")
        link_judge.run(self.con, new, ask=fake(target=goal, kind="part", confidence=0.9))
        self.assertEqual(todo_repo.get(self.con, new)["parent_id"], goal)
        edge = self._edge(goal, new, REL_PARENT)
        self.assertEqual((edge["state"], edge["basis"]), (EDGE_CONFIRMED, "purpose"))

    def test_unsure_parent_is_only_proposed(self):
        goal, new = self._todo("토스 지원"), self._todo("이력서")
        link_judge.run(self.con, new, ask=fake(target=goal, kind="part", confidence=0.6))
        self.assertIsNone(todo_repo.get(self.con, new)["parent_id"])
        self.assertEqual(self._edge(goal, new, REL_PARENT)["state"], EDGE_PROPOSED)

    def test_same_is_always_a_merge_proposal(self):
        old, new = self._todo("와이어프레임"), self._todo("와이어프레임 v2")
        link_judge.run(self.con, new, ask=fake(action="same", target=old, confidence=0.99))
        self.assertEqual(self._edge(old, new, REL_DUPLICATE)["state"], EDGE_PROPOSED)
        self.assertNotEqual(todo_repo.get(self.con, new)["status"], "done")

    def test_chat_makes_no_link(self):
        goal, new = self._todo("토스 지원"), self._todo("이력서 양식 질문")
        report = link_judge.run(self.con, new, ask=fake(action="chat", target=goal, similar=[goal], confidence=0.9,
                                                        similar_confidence=0.9))
        self.assertEqual(report["applied"], [])
        self.assertIsNone(self._edge(goal, new, REL_PARENT))
        self.assertIsNone(todo_repo.get(self.con, new)["parent_id"])

    def test_check_codes(self):
        cases = [(fake(confidence=0.9), link_judge.CHECK_TASK),
                 (fake(action="chat", confidence=0.9), link_judge.CHECK_CHAT),
                 (fake(action="chat", confidence=0.5), link_judge.CHECK_ASK)]
        for ask, code in cases:
            self.assertEqual(link_judge.check(self.con, "질문", ask=ask)[1], code)
        self.assertEqual(self.con.execute("SELECT COUNT(*) FROM todos").fetchone()[0], 0)

    def test_given_verdict_is_applied_without_asking(self):
        goal, new = self._todo("토스 지원"), self._todo("이력서")

        def never(data):
            raise AssertionError("linker 를 다시 부름")

        verdict = fake(target=goal, kind="part", confidence=0.9)(None)
        link_judge.run(self.con, new, ask=never, verdict=verdict)
        self.assertEqual(todo_repo.get(self.con, new)["parent_id"], goal)

    def test_similar_old_work_is_related(self):
        old, new = self._todo("SRE 이력서"), self._todo("토스 이력서")
        link_judge.run(self.con, new, ask=fake(similar=[old], similar_confidence=0.85))
        edge = self._edge(min(old, new), max(old, new), REL_RELATED)
        self.assertEqual(edge["state"], EDGE_CONFIRMED)

    def test_judged_once_and_rejected_not_revived(self):
        goal, new = self._todo("목표"), self._todo("하위")
        link_judge.run(self.con, new, ask=fake(target=goal, confidence=0.5))
        graph_repo.set_state(self.con, self._edge(goal, new, REL_PARENT)["id"], "rejected")
        self.assertEqual(link_judge.run(self.con, new, ask=fake(target=goal, confidence=0.5))["skipped"], "판정함")
        self.con.execute("DELETE FROM link_judgments")
        report = link_judge.run(self.con, new, ask=fake(target=goal, confidence=0.5))
        self.assertEqual(report["applied"], [])

    def test_confirming_duplicate_merges_into_older(self):
        keep, drop = self._todo("스토어 배포"), self._todo("iOS 스토어 배포")
        step = self._todo("빌드 서명", parent_id=drop)
        waiter = self._todo("출시 공지")
        self.con.execute("UPDATE todos SET mgr_after_ids=? WHERE id=?", (str(drop), waiter))
        self.con.commit()
        link_judge.run(self.con, drop, ask=fake(action="same", target=keep))
        graph_repo.set_state(self.con, self._edge(keep, drop, REL_DUPLICATE)["id"], EDGE_CONFIRMED)
        dropped = todo_repo.get(self.con, drop)
        self.assertEqual(dropped["status"], "invalid")
        self.assertIn(f"#{keep} 로 합침", dropped["note"])
        self.assertEqual(todo_repo.get(self.con, step)["parent_id"], keep)
        self.assertEqual(self._edge(keep, step, REL_PARENT)["state"], EDGE_CONFIRMED)
        self.assertEqual(todo_repo.get(self.con, waiter)["mgr_after_ids"], str(keep))


if __name__ == "__main__":
    unittest.main()

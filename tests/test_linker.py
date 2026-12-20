"""할일 자리 판정(linker) — 모델 호출 없이 근거 모으기·출력 읽기만 본다.

판정 자체는 모델 몫이라 단위 테스트 대상이 아니다(정확도는 linker_eval 재현으로 잰다).
여기서는 시점(as_of) 이후 정보가 새지 않는지, 같은 문서 신호가 붙는지, 출력이 망가져도 확신 0 으로 떨어지는지를 본다.
"""
import unittest

from app.constants import NODE_DOC, NODE_TODO, PARENT_BASES, REL_EVIDENCE
from app.repositories import categories as category_repo
from app.repositories import graph as graph_repo
from app.repositories import todos as todo_repo
from app.services import linker, linker_eval
from tests.support import temp_db


class LinkerFactsTest(unittest.TestCase):
    def setUp(self):
        self.con = temp_db()
        self.category = category_repo.list_all(self.con)[0]["id"]

    def _todo(self, title, created_at, **fields):
        todo = todo_repo.create(self.con, title, category_id=self.category, **fields)
        self.con.execute("UPDATE todos SET created_at=? WHERE id=?", (created_at, todo["id"]))
        self.con.commit()
        return todo["id"]

    def test_hides_todos_made_after_as_of(self):
        old = self._todo("CORS 허용 도메인 제한", "2026-11-13T07:10:00+00:00")
        self._todo("나중에 생긴 할일", "2026-11-25T00:00:00+00:00")
        data = linker.facts(self.con, {"title": "PR 주석 정리"}, as_of="2026-11-20T00:00:00+00:00")
        self.assertEqual([c["id"] for c in data["candidates"]], [old])

    def test_excluded_todo_is_not_a_candidate(self):
        me = self._todo("자기 자신", "2026-11-13T00:00:00+00:00")
        data = linker.facts(self.con, {"title": "x"}, as_of="2026-11-20T00:00:00+00:00", exclude=[me])
        self.assertEqual(data["candidates"], [])

    def test_shared_document_becomes_a_signal(self):
        cors = self._todo("CORS 허용 도메인 제한", "2026-11-13T00:00:00+00:00")
        graph_repo.add_edge(self.con, (NODE_TODO, cors), (NODE_DOC, "pr:hkilbo/hk-herb-server#40"), REL_EVIDENCE)
        item = {"title": "PR 주석 정리", "body": "https://github.com/hkilbo/hk-herb-server/pull/40 주석을 개조식으로"}
        data = linker.facts(self.con, item)
        self.assertIn("같은 문서 pr:hkilbo/hk-herb-server#40", data["candidates"][0]["signals"])

    def test_artifact_url_in_request_counts_as_document(self):
        data = linker.facts(self.con, {"title": "도감", "body": "https://claude.ai/artifact/LkV7o6S7QqxztafZW2t3qH"})
        self.assertEqual(data["item"]["refs"], ["artifact:LkV7o6S7QqxztafZW2t3qH"])

    def test_steps_are_shown_under_their_task_not_as_candidates(self):
        task = self._todo("대나무숲 도감", "2026-11-12T00:00:00+00:00")
        step = self._todo("엄지공주 머리 2차", "2026-11-25T00:00:00+00:00", parent_id=task)
        self.con.execute("UPDATE todos SET role='step' WHERE id=?", (step,))
        self.con.commit()
        data = linker.facts(self.con, {"title": "엄지공주 머리 3차"})
        self.assertEqual([c["id"] for c in data["candidates"]], [task])
        self.assertEqual(data["candidates"][0]["steps"], ["엄지공주 머리 2차"])

    def test_spawn_boilerplate_is_cut(self):
        body = "(매니저 spawn) 매니저가 띄운 보조 세션의 일.\n자리: 임시\n본문\n\n큰 단계가 바뀔 때마다 진행률"
        self.assertEqual(linker.clean_body(body), "본문")


class LinkerParseTest(unittest.TestCase):
    def test_reads_json_among_words(self):
        verdict = linker.parse('판정: {"action": "step", "target": "#740", "kind": "fix", "alternatives": [368],'
                               ' "confidence": 0.9, "reason": "같은 PR"} 끝')
        self.assertEqual((verdict["action"], verdict["target"], verdict["alternatives"]), ("step", 740, [368]))

    def test_unknown_action_has_zero_confidence(self):
        self.assertEqual(linker.parse('{"action": "merge", "confidence": 1}')["confidence"], 0.0)

    def test_broken_output_has_zero_confidence(self):
        verdict = linker.parse("모르겠음")
        self.assertIsNone(verdict["action"])
        self.assertEqual(verdict["confidence"], 0.0)

    def test_null_target_for_new_tree(self):
        self.assertIsNone(linker.parse('{"action": "task", "target": null, "confidence": 0.7}')["target"])

    def test_chat_is_not_a_task_and_has_no_target(self):
        verdict = linker.parse('{"action": "chat", "target": 12, "similar": [3], "confidence": 0.8}')
        self.assertEqual((verdict["action"], verdict["target"], verdict["similar"]), ("chat", None, []))
        self.assertIsNone(linker.parent_basis(verdict))

    def test_prompt_offers_chat(self):
        data = {"item": {"title": "t", "body": "", "repo": None, "refs": []}, "candidates": [], "past": [],
                "top_titles": {}}
        self.assertIn("chat", linker.prompt(data))


class LinkerEvalScoreTest(unittest.TestCase):
    def test_chat_gold_counts_when_judged_chat(self):
        gold = [{"id": 1, "action": ["chat"], "accept": set(), "sure": True}]
        results = [{"id": 1, "live": None, "verdict": linker.parse('{"action": "chat", "confidence": 0.9}')}]
        [row] = linker_eval.score(gold, results)
        self.assertTrue(row["both"])

    def test_gold_has_chat_and_question_like_tasks(self):
        gold = linker_eval.load_gold()
        self.assertGreaterEqual(sum(item["action"] == ["chat"] for item in gold), 3)
        self.assertTrue(any("request" in item and "chat" not in item["action"] for item in gold))

    def test_request_item_is_judged_from_its_text_without_db_todo(self):
        from tests.support import temp_db_path, temp_db

        path = temp_db_path()
        temp_db(path).close()
        seen = {}

        def ask(data):
            seen.update(data["item"])
            return linker.parse('{"action": "chat", "confidence": 0.9}')

        gold = {"id": "chat-x", "request": {"title": "WAL 이 뭐야?", "body": ""}, "at": "2026-12-01T00:00:00+00:00"}
        result = linker_eval.judge_one(path, gold, ask=ask)
        self.assertEqual((seen["title"], result["live"], result["verdict"]["action"]), ("WAL 이 뭐야?", None, "chat"))

    def test_summary_counts_tasks_misjudged_as_chat(self):
        gold = [{"id": 1, "action": ["chat"], "accept": set(), "sure": True},
                {"id": 2, "action": ["task"], "accept": {None}, "sure": True},
                {"id": 3, "action": ["task"], "accept": {None}, "sure": True}]
        results = [{"id": i, "live": None, "verdict": linker.parse(f'{{"action": "{a}", "confidence": 0.9}}')}
                   for i, a in ((1, "chat"), (2, "chat"), (3, "task"))]
        summary = linker_eval.summary(linker_eval.score(gold, results))
        self.assertEqual(summary["할일 아님"], {"할일 아님 맞힘": "1/1", "할일을 할일 아님으로 오판": "1/2"})

    def test_task_without_parent_is_not_chat(self):
        gold = [{"id": 1, "action": ["chat"], "accept": set(), "sure": True}]
        results = [{"id": 1, "live": None, "verdict": linker.parse('{"action": "task", "confidence": 0.9}')}]
        [row] = linker_eval.score(gold, results)
        self.assertFalse(row["both"])


class LinkerBasisTest(unittest.TestCase):
    def test_every_kind_maps_to_a_parent_basis(self):
        for kind in linker.KINDS:
            basis = linker.parent_basis({"action": "task", "target": 1, "kind": kind})
            self.assertIn(basis, PARENT_BASES, kind)
        self.assertEqual(
            {k: linker.KIND_BASIS[k] for k in ("derived", "counterpart", "part")},
            {"derived": "trigger", "counterpart": "port", "part": "purpose"},
        )

    def test_same_makes_no_edge_and_step_is_background(self):
        self.assertIsNone(linker.parent_basis({"action": "same", "target": 1, "kind": "none"}))
        self.assertIsNone(linker.parent_basis({"action": "task", "target": None, "kind": "fix"}))
        self.assertEqual(linker.parent_basis({"action": "step", "target": 1, "kind": "fix"}), "background")


if __name__ == "__main__":
    unittest.main()

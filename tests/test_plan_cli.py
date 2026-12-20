"""dash.py plan — 진행 지도 등록·갱신 CLI"""
import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

import dash
from app import progress
from app.constants import DB_PATH_ENV, SESSION_ID_ENV
from app.db import connect
from app.repositories import categories as category_repo
from app.repositories import sessions as session_repo
from app.repositories import todos as todo_repo
from tests.support import temp_db_path

PLAN = [
    {"category": "research", "title": "출처 조사", "items": [
        {"key": "naver", "title": "네이버 뉴스", "target_count": 10, "runs": [{"executor": "session"}]},
        {"key": "dart", "title": "DART 공시", "target_count": 5},
    ]},
    {"category": "docs", "title": "정리", "items": [
        {"title": "보고서", "after": ["naver", "dart"]},
    ]},
]


class PlanCliTest(unittest.TestCase):
    def setUp(self):
        os.environ[DB_PATH_ENV] = temp_db_path()
        os.environ[SESSION_ID_ENV] = "plan-sess"
        self.addCleanup(os.environ.pop, DB_PATH_ENV, None)
        self.addCleanup(os.environ.pop, SESSION_ID_ENV, None)
        self.con = connect()
        category = category_repo.list_all(self.con)[0]["id"]
        self.todo = todo_repo.create(self.con, "시장 조사", category_id=category)["id"]
        self.session = session_repo.register(self.con, "plan-sess")["id"]

    def run_cli(self, *argv, stdin=None):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err), mock.patch("sys.stdin", io.StringIO(stdin or "")):
            code = dash.main(["plan", *map(str, argv)])
        return code, out.getvalue(), err.getvalue()

    def add_plan(self):
        code, out, err = self.run_cli("add", self.todo, "--json", "-", stdin=json.dumps(PLAN))
        self.assertEqual(code, 0, err)
        return out

    def ids(self):
        items = {row["title"]: row["id"] for row in self.con.execute("SELECT id, title FROM stage_items")}
        runs = {row["item_id"]: row["id"] for row in self.con.execute("SELECT id, item_id FROM stage_item_runs")}
        return items, runs

    def test_add_from_stdin_registers_plan_with_session_runs(self):
        out = self.add_plan()
        items, runs = self.ids()
        self.assertEqual(len(items), 3)
        self.assertIn(f"수행 {runs[items['네이버 뉴스']]}", out)
        owner = self.con.execute(
            "SELECT session_id FROM stage_item_runs WHERE id=?", (runs[items["네이버 뉴스"]],)).fetchone()[0]
        self.assertEqual(owner, self.session)

    def test_add_from_file_accepts_stages_object(self):
        path = os.path.join(tempfile.mkdtemp(), "plan.json")
        with open(path, "w") as handle:
            json.dump({"stages": PLAN}, handle)
        code, _, err = self.run_cli("add", self.todo, "--json", path)
        self.assertEqual(code, 0, err)
        self.assertEqual(progress.progress(self.con, self.todo)["total"], 3)

    def test_cycle_is_rejected_with_message(self):
        cyclic = [{"category": "build", "title": "x", "items": [
            {"key": "a", "title": "a", "after": ["b"]}, {"key": "b", "title": "b", "after": ["a"]}]}]
        code, _, err = self.run_cli("add", self.todo, "--json", "-", stdin=json.dumps(cyclic))
        self.assertEqual(code, 1)
        self.assertIn("순환", err)
        self.assertEqual(progress.progress(self.con, self.todo)["total"], 0)

    def test_bad_plan_shapes_are_rejected_without_traceback(self):
        bad = {
            "빈 계획": [],
            "stages 없는 객체": {"plan": []},
            "객체 아님": "plan",
            "단계 객체 아님": [1],
            "카테고리 없음": [{"title": "t", "items": [{"title": "a"}]}],
            "제목 없음": [{"category": "build", "items": [{"title": "a"}]}],
            "항목 없음": [{"category": "build", "title": "t", "items": []}],
            "항목 목록 아님": [{"category": "build", "title": "t", "items": "a"}],
            "항목 제목 없음": [{"category": "build", "title": "t", "items": [{"key": "a"}]}],
            "목적 오타": [{"category": "build", "title": "t", "items": [{"title": "a", "runs": [{"purpose": "crosscheck"}]}]}],
            "건수 문자열": [{"category": "build", "title": "t", "items": [{"title": "a", "target_count": "10"}]}],
            "건수 0": [{"category": "build", "title": "t", "items": [{"title": "a", "target_count": 0}]}],
            "key 중복": [{"category": "build", "title": "t", "items": [{"key": "a", "title": "a"}, {"key": "a", "title": "b"}]}],
            "자기 선행": [{"category": "build", "title": "t", "items": [{"key": "a", "title": "a", "after": ["a"]}]}],
            "위치 key 자기 선행": [{"category": "build", "title": "t", "items": [{"title": "a", "after": ["0.0"]}]}],
            "선행 목록 아님": [{"category": "build", "title": "t", "items": [{"title": "a", "after": "b"}]}],
            "수행 목록 아님": [{"category": "build", "title": "t", "items": [{"title": "a", "runs": {}}]}],
        }
        for name, plan in bad.items():
            code, _, err = self.run_cli("add", self.todo, "--json", "-", stdin=json.dumps(plan))
            self.assertEqual(code, 1, name)
            self.assertNotIn("Traceback", err, name)
            self.assertRegex(err, "[가-힣]", name)
        self.assertEqual(progress.progress(self.con, self.todo)["total"], 0)

    def test_broken_json_is_rejected(self):
        code, _, err = self.run_cli("add", self.todo, "--json", "-", stdin="{")
        self.assertEqual(code, 1)
        self.assertIn("JSON", err)

    def test_missing_run_and_item_say_so(self):
        self.assertIn("없는 수행", self.run_cli("start", 999)[2])
        self.assertIn("없는 수행", self.run_cli("done", 999)[2])
        self.assertIn("없는 세부 할일", self.run_cli("ask", 999, "--kind", "confirm", "--question", "q", "--run", 1)[2])
        self.assertIn("없는 세부 할일", self.run_cli("ask", 999, "--kind", "confirm", "--question", "q")[2])

    def test_ask_needs_a_running_run_or_run_flag(self):
        self.add_plan()
        items, runs = self.ids()
        code, _, err = self.run_cli("ask", items["보고서"], "--kind", "confirm", "--question", "q")
        self.assertEqual(code, 1)
        self.assertIn("진행 중 수행", err)

    def test_ask_rejects_run_of_other_item_bad_recommend_and_empty_label(self):
        self.add_plan()
        items, runs = self.ids()
        item, other_run = items["보고서"], runs[items["네이버 뉴스"]]
        own_run = runs[item]
        cases = (
            (["--run", other_run], "이 항목의 수행이 아님"),
            (["--run", own_run, "--option", "A", "--recommend", 2], "추천"),
            (["--run", own_run, "--option", "::설명"], "라벨"),
        )
        for extra, message in cases:
            code, _, err = self.run_cli("ask", item, "--kind", "decision", "--question", "q", *extra)
            self.assertEqual(code, 1, extra)
            self.assertIn(message, err)

    def test_second_open_ask_message_is_korean(self):
        self.add_plan()
        items, runs = self.ids()
        run = runs[items["보고서"]]
        self.run_cli("ask", items["보고서"], "--kind", "confirm", "--question", "q", "--run", run)
        code, _, err = self.run_cli("ask", items["보고서"], "--kind", "confirm", "--question", "q", "--run", run)
        self.assertEqual(code, 1)
        self.assertIn("열린 질문", err)

    def test_missing_todo_exits_one(self):
        code, _, err = self.run_cli("add", 999, "--json", "-", stdin=json.dumps(PLAN))
        self.assertEqual(code, 1)
        self.assertIn("찾을 수 없", err)

    def test_start_done_records_run_for_this_session(self):
        self.add_plan()
        items, runs = self.ids()
        run = runs[items["DART 공시"]]
        self.assertEqual(self.run_cli("start", run, "--model", "opus", "--cwd", "/w")[0], 0)
        code, out, _ = self.run_cli("done", run, "--result", "5건 읽음", "--done-count", 5)
        self.assertEqual(code, 0)
        self.assertIn("완료", out)
        row = self.con.execute("SELECT * FROM stage_item_runs WHERE id=?", (run,)).fetchone()
        self.assertEqual((row["status"], row["executor"], row["session_id"], row["model"], row["done_count"]),
                         ("done", "session", self.session, "opus", 5))

    def test_start_with_agent_ref_is_subagent(self):
        self.add_plan()
        items, runs = self.ids()
        self.run_cli("start", runs[items["DART 공시"]], "--agent-ref", "researcher-1")
        executor = self.con.execute(
            "SELECT executor FROM stage_item_runs WHERE id=?", (runs[items["DART 공시"]],)).fetchone()[0]
        self.assertEqual(executor, "subagent")

    def test_fail_needs_reason_and_keeps_it(self):
        self.add_plan()
        items, runs = self.ids()
        run = runs[items["네이버 뉴스"]]
        self.run_cli("start", run)
        code, _, err = self.run_cli("fail", run, "--reason", "로그인 필요")
        self.assertEqual(code, 0, err)
        self.assertEqual(progress.item_status(self.con, items["네이버 뉴스"]), "failed")

    def test_done_on_planned_run_is_rejected(self):
        self.add_plan()
        items, runs = self.ids()
        code, _, err = self.run_cli("done", runs[items["보고서"]])
        self.assertEqual(code, 1)
        self.assertIn("running", err)

    def test_skip_keeps_reason(self):
        self.add_plan()
        items, _ = self.ids()
        self.assertEqual(self.run_cli("skip", items["DART 공시"], "--reason", "범위 밖")[0], 0)
        self.assertEqual(progress.item_status(self.con, items["DART 공시"]), "skipped")

    def test_ask_with_options_and_recommendation_targets_running_run(self):
        self.add_plan()
        items, runs = self.ids()
        run = runs[items["네이버 뉴스"]]
        self.run_cli("start", run)
        code, out, err = self.run_cli(
            "ask", items["네이버 뉴스"], "--kind", "decision", "--question", "범위?",
            "--option", "국내::국내 기사만", "--option", "전체", "--recommend", 2)
        self.assertEqual(code, 0, err)
        ask = self.con.execute("SELECT * FROM item_asks").fetchone()
        options = self.con.execute("SELECT label, detail, recommended FROM ask_options ORDER BY seq").fetchall()
        self.assertEqual((ask["run_id"], ask["kind"]), (run, "decision"))
        self.assertEqual([tuple(o) for o in options], [("국내", "국내 기사만", 0), ("전체", None, 1)])
        self.assertIn(f"질문 {ask['id']}", out)

    def test_show_summarizes_progress_items_and_run_ids(self):
        self.add_plan()
        items, runs = self.ids()
        self.run_cli("start", runs[items["네이버 뉴스"]])
        self.run_cli("done", runs[items["네이버 뉴스"]], "--done-count", 7)
        self.run_cli("skip", items["DART 공시"], "--reason", "범위 밖")
        code, out, _ = self.run_cli("show", self.todo)
        self.assertEqual(code, 0)
        self.assertIn("진행 2/3 (67%)", out)
        self.assertIn("[조사] 출처 조사", out)
        self.assertIn(f"항목 {items['네이버 뉴스']} 완료 7/10 네이버 뉴스", out)
        self.assertIn("건너뜀(범위 밖)", out)
        self.assertIn(f"수행 {runs[items['보고서']]}", out)
        self.assertIn(f"선행 {items['네이버 뉴스']},{items['DART 공시']}", out)

    def test_show_without_plan(self):
        code, out, _ = self.run_cli("show", self.todo)
        self.assertEqual(code, 0)
        self.assertIn("계획 없음", out)


if __name__ == "__main__":
    unittest.main()

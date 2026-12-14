"""매니저 탭 '청소' — 항목 모으기·발화 집계·이슈 조립·답 처리·이동

매니저 월간 정리 모듈(memory_check)과 기억 구조 스키마는 실제 매니저 레포 것을 쓰고,
파일·상태·DB 는 전부 임시 폴더로 돌린다. manager.py CLI 호출은 같은 모듈을 프로세스 안에서 부르는 것으로 바꾼다
"""
import json
import os
import shutil
import struct
import sys
import tempfile
import time
import unittest

import server
from app.constants import MANAGER_HOME_DEFAULT
from app.services import cleanup

HOME = os.environ.get("WORK_DASHBOARD_MANAGER_HOME") or MANAGER_HOME_DEFAULT
RULES_TEXT = """# 매니저 규칙

- 매니저는 사용자에게 합쇼체 존댓말로 짧게 결과부터 말한다
- KT 메인 서버 경로는 ~/work/kt-cms-server 이다
- 짧은 줄
"""
GLOBAL_TEXT = """# 전역

- 대화는 반말 해체로 끝내고 한다체를 쓰지 않는다
- 검증 없이 완료를 선언하지 않는다, 빌드까지 돌려본다
"""
MEMORY_A = """---
name: handoff
description: 보조 보고는 한 줄로
metadata:
  type: feedback
---

보조 세션 보고는 한 줄로 요약해 전한다.
**Why:** 길면 안 읽힘
"""
MEMORY_B = """---
name: path
description: 엑셀 웹 입력 요령
metadata:
  type: reference
---

엑셀 웹 입력은 이름 상자 이동 뒤 Escape 를 누른다.
"""


def vector(*values):
    padded = list(values) + [0.0] * (4 - len(values))
    return struct.pack("4f", *padded)


@unittest.skipUnless(os.path.isfile(os.path.join(HOME, "memory_check.py")), "매니저 레포 없음")
class CleanupTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.rules = self._file("CLAUDE.md", RULES_TEXT)
        self.global_rules = self._file("AGENTS.md", GLOBAL_TEXT)
        self.mem_dir = os.path.join(self.tmp, "memory")
        os.makedirs(self.mem_dir)
        self._file("memory/feedback-handoff.md", MEMORY_A)
        self._file("memory/reference-excel.md", MEMORY_B)
        self._file("memory/MEMORY.md", "- [보고](feedback-handoff.md)\n- [엑셀](reference-excel.md)\n")
        self.brain_path = os.path.join(self.tmp, "memory.db")
        env = {
            "MANAGER_HOME": os.path.join(self.tmp, "mgr"),
            "MANAGER_RULES_FILE": self.rules,
            "MANAGER_MEMORY_DIR": self.mem_dir,
            "WORK_DASHBOARD_GLOBAL_RULES": self.global_rules,
            "WORK_DASHBOARD_CLEANUP_DIR": os.path.join(self.tmp, "cleanup"),
            "WORK_DASHBOARD_MANAGER_HOME": HOME,
            "MEMORY_DB": self.brain_path,
            "MEMORY_STATE_DIR": os.path.join(self.tmp, "memstate"),
            "MEMORY_MODE": "",
        }
        for key, value in env.items():
            old = os.environ.get(key)
            os.environ[key] = value
            self.addCleanup(self._restore, key, old)
        self.mc = cleanup._memory_check(HOME)
        self.cli_calls = []
        original = cleanup._manager_cli
        cleanup._manager_cli = self._fake_cli
        self.addCleanup(setattr, cleanup, "_manager_cli", original)
        self.asks = []

    def _restore(self, key, old):
        if old is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = old

    def _file(self, name, text):
        path = os.path.join(self.tmp, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        return path

    def _fake_cli(self, home, *args):
        """manager.py memory-check answer|apply 를 같은 모듈로 프로세스 안에서"""
        self.cli_calls.append(args)
        if args[:2] == ("memory-check", "apply"):
            return json.dumps({"spawned": True, "note": "보조가 CLAUDE.md 를 고치는 중"})
        _, _, sid, verdict, *rest = args
        text = rest[1] if rest and rest[0] == "--" else None
        self.mc.answer(sid, verdict, text)
        return "{}"

    def _brain(self, items, mode="record", hits=None):
        """기억 구조 스키마로 임시 DB — 항목마다 기준·벡터, 발화 기록"""
        if HOME not in sys.path:
            sys.path.insert(0, HOME)
        import second_brain
        second_brain.ensure()
        from memory import db as mdb
        from memory import episodes

        con = mdb.connect(self.brain_path)
        vectors = {"md:" + it["key"][3:] if it["key"].startswith("md:") else it["key"]: None for it in items}
        for n, it in enumerate(items):
            episodes.add_standard(con, sid=it["key"], rule=it["text"], quote=it["line"],
                                  kind="fact" if "경로" in it["text"] else "rule", source_ref="test")
            vectors[it["key"]] = vector(1.0, 0.0, 0.0) if "반말" in it["text"] or "합쇼체" in it["text"] \
                else vector(0.0, 1.0 * (n + 1), 0.5 * n, 0.3)
            con.execute("UPDATE standard SET embedding=? WHERE id=?", (vectors[it["key"]], it["key"]))
        mdb.meta_set(con, "record_since", "2026-11-01T00:00:00")
        mdb.meta_set(con, "mode", mode)
        for at, keys in hits or []:
            con.execute("INSERT INTO recall_log(id,at,point,agent,device,fragments,candidates,injected,path,latency_ms) "
                        "VALUES (?,?,?,?,?,?,?,?,?,?)",
                        (mdb.new_id(), at, "turn_start", "a", "d", "[]", json.dumps([[k, 0.5] for k in keys]), "[]",
                         "p", 1))
        con.commit()
        con.close()

    def _ask(self, system, prompt, schema):
        self.asks.append(prompt)
        if "pairs" in schema["properties"]:
            return {"pairs": [{"n": 1, "relation": "conflict", "drop": "a", "reason": "말투 충돌",
                               "edit": "매니저는 합쇼체, 보조는 반말"}]}
        lines = [line for line in prompt.splitlines() if line.startswith("[")]
        out = []
        for line in lines:
            n = int(line[1:line.index("]")])
            if "경로" in line:
                out.append({"n": n, "issue": "move", "recommend": "move", "reason": "KT 작업 때만 필요한 경로"})
        return {"items": out}

    # ---- 모으기 ----

    def test_collect_maps_items_to_monthly_cleanup_ids(self):
        items = cleanup.collect(HOME)
        by_source = {}
        for it in items:
            by_source.setdefault(it["source"], []).append(it)
        self.assertEqual(len(by_source["rules"]), 2)  # 15자 미만 줄은 기준이 아님
        self.assertEqual(len(by_source["global"]), 2)
        self.assertEqual(sorted(it["key"] for it in by_source["memory"]), ["mem:feedback-handoff", "mem:reference-excel"])
        rule = by_source["rules"][0]
        monthly = {u["id"] for u in self.mc.rule_units()}
        self.assertIn(rule["checks"][0], monthly)
        memo = next(it for it in by_source["memory"] if it["key"] == "mem:feedback-handoff")
        self.assertEqual(memo["text"], "보조 보고는 한 줄로")
        self.assertEqual(len(memo["checks"]), 2)
        self.assertEqual(by_source["global"][0]["checks"], [])

    # ---- 취합 ----

    def test_build_counts_recalls_judges_once_and_caches(self):
        items = cleanup.collect(HOME)
        path_key = next(it["key"] for it in items if "경로" in it["text"])
        self._brain(items, hits=[("2026-12-01T10:00:00", [path_key]), ("2026-12-02T10:00:00", ["x", "y", "z", path_key])])
        report = cleanup.build(HOME, ask=self._ask, release=False)
        self.assertEqual(report["items"], len(items))
        self.assertEqual(report["errors"], [])
        listing = cleanup.listing(HOME)
        by_key = {it["key"]: it for it in listing["items"]}
        self.assertEqual((by_key[path_key]["hits3"], by_key[path_key]["hits10"]), (1, 2))
        self.assertEqual(by_key[path_key]["last_hit"], "2026-12-02T10:00:00")
        self.assertEqual(by_key[path_key]["recommend"], "move")
        conflicts = [it for it in listing["items"] if any(i["type"] == "conflict" for i in it["issues"])]
        self.assertEqual(len(conflicts), 2)
        fix = next(it for it in conflicts if it["recommend"] == "edit")
        self.assertEqual(fix["issues"][0]["edit"], "매니저는 합쇼체, 보조는 반말")
        self.assertTrue(fix["issues"][0]["partner"])
        kept = next(it for it in conflicts if it is not fix)
        self.assertFalse(kept["open"])  # 남길 쪽은 짝에서 처리 → 봐야 할 이슈 아님
        self.assertTrue(fix["open"])
        calls = len(self.asks)
        cleanup.build(HOME, ask=self._ask, release=False)
        self.assertEqual(len(self.asks), calls)  # 원문이 그대로면 다시 묻지 않음

    def test_failed_model_call_is_not_cached(self):
        self._brain(cleanup.collect(HOME))

        def broken(*_):
            raise RuntimeError("claude 출력 없음")

        report = cleanup.build(HOME, ask=broken, release=False)
        self.assertTrue(report["errors"])
        cleanup.build(HOME, ask=self._ask, release=False)
        self.assertTrue(self.asks)

    def test_stale_waits_for_enough_log_days(self):
        item = {"hits10": 0, "always_on": False, "added": "2026-01-01", "kind": "rule"}
        now = time.mktime(time.strptime("2026-12-10", "%Y-%m-%d"))
        self.assertIsNone(cleanup._stale(item, 3, now))
        self.assertEqual(cleanup._stale(item, 20, now)["recommend"], "delete")
        self.assertEqual(cleanup._stale(dict(item, kind="fact"), 20, now)["recommend"], "move")
        self.assertIsNone(cleanup._stale(dict(item, hits10=1), 20, now))
        self.assertIsNone(cleanup._stale(dict(item, added="2026-12-01"), 20, now))

    # ---- 답 ----

    def _built(self, mode="record"):
        self._brain(cleanup.collect(HOME), mode=mode)
        cleanup.build(HOME, ask=self._ask, release=False)
        return {it["key"]: it for it in cleanup.listing(HOME)["items"]}

    def test_rules_delete_goes_to_pending_claude_md_edits(self):
        items = self._built()
        key = next(k for k, it in items.items() if it["source"] == "rules" and "경로" in it["text"])
        result = cleanup.answer(key, "delete", home=HOME)
        self.assertIn("CLAUDE.md 반영 대기", result["note"])
        self.assertEqual(len(self.mc.load_state()["pending_rule_edits"]), 1)
        with open(self.rules, encoding="utf-8") as f:
            self.assertIn("kt-cms-server", f.read())  # 파일은 보조가 고침
        listing = cleanup.listing(HOME)
        self.assertEqual(listing["pending"]["rules"], 1)
        self.assertFalse(next(it for it in listing["items"] if it["key"] == key)["open"])

    def test_memory_delete_removes_file_and_index_line(self):
        self._built()
        cleanup.answer("mem:reference-excel", "delete", home=HOME)
        self.assertFalse(os.path.exists(os.path.join(self.mem_dir, "reference-excel.md")))
        with open(os.path.join(self.mem_dir, "MEMORY.md"), encoding="utf-8") as f:
            self.assertNotIn("reference-excel", f.read())

    def test_memory_edit_replaces_body(self):
        self._built()
        cleanup.answer("mem:feedback-handoff", "edit", "보조 보고는 결과 한 줄", home=HOME)
        with open(os.path.join(self.mem_dir, "feedback-handoff.md"), encoding="utf-8") as f:
            text = f.read()
        self.assertIn("보조 보고는 결과 한 줄", text)
        self.assertNotIn("**Why:**", text)
        self.assertIn("description: 보조 보고는 한 줄로", text)

    def test_global_edit_writes_file_with_backup(self):
        items = self._built()
        key = next(k for k, it in items.items() if it["source"] == "global" and "검증" in it["text"])
        cleanup.answer(key, "edit", "검증 없이 완료라고 하지 않는다", home=HOME)
        with open(self.global_rules, encoding="utf-8") as f:
            self.assertIn("- 검증 없이 완료라고 하지 않는다\n", f.read())
        backups = os.listdir(os.path.join(self.tmp, "cleanup", "agents-backup"))
        self.assertEqual(len(backups), 1)
        with self.assertRaises(cleanup.NotFound):
            cleanup.answer(key, "delete", home=HOME)

    def test_edit_needs_text_and_verdict_is_checked(self):
        items = self._built()
        key = next(iter(items))
        with self.assertRaises(cleanup.Validation):
            cleanup.answer(key, "edit", "  ", home=HOME)
        with self.assertRaises(cleanup.Validation):
            cleanup.answer(key, "drop", home=HOME)

    def test_answer_many_deletes_global_lines_bottom_up_and_reports_missing(self):
        items = self._built()
        globals_top_first = sorted((it for it in items.values() if it["source"] == "global"),
                                   key=lambda it: it["line_no"])
        keys = [it["key"] for it in globals_top_first] + ["mem:reference-excel", "md:gone"]
        result = cleanup.answer_many(keys, "delete", home=HOME)
        self.assertEqual(sorted(result["done"]), sorted(keys[:-1]))
        self.assertEqual([f["key"] for f in result["failed"]], ["md:gone"])
        with open(self.global_rules, encoding="utf-8") as f:
            self.assertNotIn("- ", f.read())
        self.assertFalse(os.path.exists(os.path.join(self.mem_dir, "reference-excel.md")))
        answered = {it["key"]: it for it in cleanup.listing(HOME)["items"] if it["answer"]}
        self.assertEqual(answered["mem:reference-excel"]["answer"]["verdict"], "delete")

    def test_answer_many_keep_and_move_and_rejects_edit(self):
        items = self._built()
        keys = [k for k, it in items.items() if it["source"] == "memory"]
        self.assertEqual(cleanup.answer_many(keys, "keep", home=HOME)["done"], keys)
        listing = {it["key"]: it for it in cleanup.listing(HOME)["items"]}
        self.assertTrue(all(listing[k]["answer"]["verdict"] == "keep" for k in keys))
        self.assertEqual(cleanup.answer_many(keys[:1], "move", home=HOME)["done"], keys[:1])
        self.assertEqual(cleanup.listing(HOME)["pending"]["moves"], 1)
        with self.assertRaises(cleanup.Validation):
            cleanup.answer_many(keys, "edit", home=HOME)
        with self.assertRaises(cleanup.Validation):
            cleanup.answer_many([], "keep", home=HOME)

    def test_hold_shows_again_after_next_build(self):
        items = self._built()
        key = next(k for k, it in items.items() if it["open"])
        cleanup.answer(key, "hold", home=HOME)
        self.assertFalse(next(it for it in cleanup.listing(HOME)["items"] if it["key"] == key)["open"])
        time.sleep(1.1)
        cleanup.build(HOME, ask=self._ask, release=False)
        self.assertTrue(next(it for it in cleanup.listing(HOME)["items"] if it["key"] == key)["open"])

    # ---- 이동 ----

    def test_move_waits_for_injection_then_copies_standard_and_removes_original(self):
        self._built(mode="record")
        cleanup.answer("mem:reference-excel", "move", home=HOME)
        self.assertEqual(cleanup.release_moves(HOME), [])
        self.assertTrue(os.path.exists(os.path.join(self.mem_dir, "reference-excel.md")))
        self.assertEqual(cleanup.listing(HOME)["pending"]["moves"], 1)
        self._set_mode("inject")
        self.assertEqual(cleanup.release_moves(HOME), ["mem:reference-excel"])
        self.assertFalse(os.path.exists(os.path.join(self.mem_dir, "reference-excel.md")))
        import sqlite3

        con = sqlite3.connect(self.brain_path)
        rows = dict(con.execute("SELECT id, status FROM standard WHERE id LIKE '%reference-excel'").fetchall())
        con.close()
        self.assertEqual(rows, {"mem:reference-excel": "archived", "moved:mem:reference-excel": "active"})
        self.assertEqual(cleanup.listing(HOME)["pending"]["moves"], 0)

    def _set_mode(self, mode):
        import sqlite3

        con = sqlite3.connect(self.brain_path)
        con.execute("UPDATE meta SET value=? WHERE key='mode'", (mode,))
        con.commit()
        con.close()

    # ---- 라우트 ----

    def test_routes(self):
        self._built()
        listing = server.route(None, "GET", "/api/manager-cleanup", {}, {})
        self.assertIn("items", listing)
        result = server.route(None, "POST", "/api/cleanup-answer", {}, {"key": "mem:feedback-handoff",
                                                                        "verdict": "keep"})
        self.assertEqual(result["verdict"], "keep")
        many = server.route(None, "POST", "/api/cleanup-answer-many", {}, {"keys": ["mem:feedback-handoff"],
                                                                           "verdict": "hold"})
        self.assertEqual(many["done"], ["mem:feedback-handoff"])
        for head in ("cleanup-answer", "cleanup-answer-many", "cleanup-build", "cleanup-apply"):
            self.assertIn(head, server.LOCAL_ONLY_HEADS)


if __name__ == "__main__":
    unittest.main()

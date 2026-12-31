"""tracker — gh·Popen 은 가짜로 바꿔 끝남 판정·닫기·기록만 본다"""
import contextlib
import io
import json
import os
import unittest
from unittest import mock

import dash
from app import progress, tracking
from app.repositories import todos as todo_repo
from app.tasks import manage
from app.ranking import contexts as ranking_contexts
from app.tracking import tracker
from tests.support import manager_home, temp_db, temp_db_path

T = "2026-12-20T01:00:00+00:00"
REPO = "/tmp/no-such-repo"
SLUG = "me/repo"


class FakeGh:
    def __init__(self, prs=(), workflow=None, last=None, contains=True):
        self.prs, self.workflow, self.last, self._contains = list(prs), workflow, last, contains

    def pr(self, slug, number):
        return next((p for p in self.prs if p["number"] == number), None)

    def branch_prs(self, slug, branch):
        return [p for p in self.prs if p.get("head") == branch]

    def prd_workflows(self, slug):
        return self.workflow if isinstance(self.workflow, tuple) else ((self.workflow,) if self.workflow else ())

    def last_success(self, slug, workflow_id):
        return self.last

    def contains(self, slug, head_sha, sha):
        return self._contains


def merged(number, head="worktree-x", at="2026-12-20T02:00:00Z", sha="abc1234"):
    return {"number": number, "head": head, "state": "MERGED", "mergedAt": at, "mergeCommit": {"oid": sha}}


class TrackerTest(unittest.TestCase):
    def setUp(self):
        manager_home(self)
        self.con = temp_db()
        self.sid = self.con.execute(
            "INSERT INTO sessions(claude_session_id, cwd, git_branch, started_at, last_seen_at) VALUES(?,?,?,?,?)",
            ("s1", f"{REPO}/.claude/worktrees/x", "worktree-x", T, T)).lastrowid
        self.con.commit()
        tracker._SLUGS[REPO] = SLUG

    def _todo(self, title="일"):
        return todo_repo.create(self.con, title)["id"]

    def _claim(self, tid, at=T):
        run = progress.claim(self.con, self.sid, tid, f"{REPO}/.claude/worktrees/x")
        self.con.execute("UPDATE stage_item_runs SET started_at=? WHERE id=?", (at, run))
        self.con.commit()

    def _status(self, tid):
        return self.con.execute("SELECT status FROM todos WHERE id=?", (tid,)).fetchone()[0]

    def test_branch_pr_merged_closes(self):
        tid = self._todo()
        self._claim(tid)
        closed = tracking.track(self.con, FakeGh([merged(7)]))
        self.assertEqual(closed, [{"todo_id": tid, "kind": "merged", "evidence": f"PR {SLUG}#7 병합"}])
        self.assertEqual(self._status(tid), "done")

    def test_open_pr_keeps_open(self):
        tid = self._todo()
        self._claim(tid)
        self.con.execute("UPDATE todos SET mgr_open_target=? WHERE id=?",
                         (f"https://github.com/{SLUG}/pull/8", tid))
        self.con.commit()
        gh = FakeGh([merged(7), {"number": 8, "state": "OPEN"}])
        self.assertEqual(tracking.track(self.con, gh), [])
        self.assertEqual(self._status(tid), "todo")

    def test_closed_unmerged_pr_keeps_open(self):
        tid = self._todo()
        self._claim(tid)
        self.assertEqual(tracking.track(self.con, FakeGh([merged(7), {"number": 9, "head": "worktree-x",
                                                                         "state": "CLOSED"}])), [])

    def test_session_with_two_open_todos_is_not_evidence(self):
        tid, other = self._todo(), self._todo("다른 일")
        self._claim(tid)
        self._claim(other)
        self.assertEqual(tracking.track(self.con, FakeGh([merged(7)])), [])
        self.con.execute("UPDATE todos SET mgr_open_target=? WHERE id=?", (f"https://github.com/{SLUG}/pull/7", tid))
        self.con.commit()
        self.assertEqual([c["todo_id"] for c in tracking.track(self.con, FakeGh([merged(7)]))], [tid])

    def test_several_prd_workflows_are_not_judged(self):
        tid = self._todo()
        self._claim(tid)
        workflows = ({"id": 1, "path": "a-prd.yml"}, {"id": 2, "path": "b-prd.yml"})
        last = {"head_sha": "fff", "created_at": "2026-12-20T05:00:00Z"}
        self.assertEqual(tracking.track(self.con, FakeGh([merged(7)], workflows, last)), [])

    def test_confirm_question_needs_model_verdict(self):
        tid = self._todo()
        self._claim(tid)
        progress.open_ask(self.con, tid, "confirm", "훅 등록 안 돼 이 PC 에선 동작 안 함 — 확인")
        gh = FakeGh([merged(7)])
        self.assertEqual(tracking.track(self.con, gh, ask_fn=lambda text: "모름"), [])
        self.assertEqual(self._status(tid), "pending_confirm")
        no = '{"resolved": false, "reason": "훅 등록이 남음"}'
        self.assertEqual(tracking.track(self.con, gh, ask_fn=lambda text: no), [])
        bodies = [c["body"] for c in ranking_contexts.for_todo(self.con, tid)]
        self.assertEqual(bodies, [f"tracker: PR {SLUG}#7 병합 — 확인 질문 미해소: 훅 등록이 남음"])
        called = []
        tracking.track(self.con, gh, ask_fn=lambda text: called.append(text) or no)
        self.assertEqual(called, [])  # 같은 근거는 다시 묻지 않음

    def test_close_is_noop_when_already_closed(self):
        tid = self._todo()
        progress.set_status(self.con, tid, "invalid")
        self.assertIsNone(tracking.close(self.con, tid, "report", "근거"))
        self.assertEqual(self._status(tid), "invalid")

    def test_one_failure_does_not_stop_the_loop(self):
        a, b = self._todo(), self._todo()
        with mock.patch.object(tracker, "items_done", side_effect=[RuntimeError("x"), ("items", "끝")]), \
                self.assertLogs(tracker.log, "ERROR"):
            self.assertEqual([c["todo_id"] for c in tracking.track(self.con, FakeGh())], [b])

    def test_merge_before_last_run_keeps_open(self):
        tid = self._todo()
        self._claim(tid, at="2026-12-20T03:00:00+00:00")
        self.assertEqual(tracking.track(self.con, FakeGh([merged(7)])), [])

    def test_deploy_repo_needs_prd_run(self):
        tid = self._todo()
        self._claim(tid)
        workflow = {"id": 1, "name": "deploy-prd"}
        last = {"head_sha": "fff", "created_at": "2026-12-20T05:00:00Z"}
        self.assertEqual(tracking.track(self.con, FakeGh([merged(7)], workflow, last, contains=False)), [])
        closed = tracking.track(self.con, FakeGh([merged(7)], workflow, last))
        self.assertEqual(closed[0]["kind"], "deployed")
        self.assertIn("운영 배포 deploy-prd 2026-12-20", closed[0]["evidence"])

    def test_items_done_closes_and_answers_confirm(self):
        tid = self._todo()
        plan = progress.register_plan(self.con, tid, [{"category": "build", "title": "구현", "items": [{"title": "a"}]}])
        run = plan["run_ids"][0]
        progress.start_run(self.con, run, session_id=self.sid, executor="session")
        progress.finish_run(self.con, run, "done")
        progress.open_ask(self.con, tid, "confirm", "끝났나요")
        closed = tracking.track(self.con, FakeGh(), ask_fn=lambda text: '{"resolved": true, "reason": "다 끝남"}')
        self.assertEqual(closed[0]["kind"], "items")
        ask = self.con.execute("SELECT status, answered_via FROM todo_asks WHERE todo_id=?", (tid,)).fetchone()
        self.assertEqual(tuple(ask), ("answered", tracker.VIA))
        self.assertEqual(self._status(tid), "done")
        reason = self.con.execute("SELECT mgr_reason FROM todos WHERE id=?", (tid,)).fetchone()[0]
        self.assertEqual(reason, "tracker: 세부 할일 1개 모두 완료")

    def test_close_answers_every_confirm_and_keeps_open_decision(self):
        tid = self._todo()
        asks = [progress.open_ask(self.con, tid, kind, q, options=[{"label": "A"}, {"label": "B"}] if kind == "decision" else None)
                for kind, q in
                (("confirm", "하나"), ("decision", "고를 것"), ("action", "둘"))]
        self.assertIsNone(tracking.close(self.con, tid, "report", "근거"))
        rows = [tuple(self.con.execute("SELECT status, answer FROM todo_asks WHERE id=?", (a,)).fetchone()) for a in asks]
        self.assertEqual(rows, [("answered", "근거"), ("open", None), ("answered", "근거")])
        self.assertEqual(self._status(tid), "pending_decision")
        self.assertEqual(tracking.take_unreported(self.con), [])

    def test_close_answers_every_confirm(self):
        tid = self._todo()
        asks = [progress.open_ask(self.con, tid, kind, q, options=[{"label": "A"}, {"label": "B"}] if kind == "decision" else None)
                for kind, q in (("confirm", "하나"), ("action", "둘"))]
        self.assertIsNotNone(tracking.close(self.con, tid, "report", "근거"))
        self.assertEqual([self.con.execute("SELECT status FROM todo_asks WHERE id=?", (a,)).fetchone()[0] for a in asks],
                         ["answered", "answered"])
        self.assertEqual(self._status(tid), "done")

    def test_every_confirm_must_resolve(self):
        tid = self._todo()
        progress.open_ask(self.con, tid, "confirm", "하나")
        progress.open_ask(self.con, tid, "confirm", "둘")
        verdicts = iter(['{"resolved": true, "reason": "됨"}', '{"resolved": false, "reason": "둘이 남음"}'])
        self.assertFalse(tracker._resolves(self.con, tid, "근거", lambda text: next(verdicts)))

    def test_planning_item_alone_is_not_done(self):
        tid = self._todo()
        run = progress.claim(self.con, self.sid, tid)
        progress.finish_run(self.con, run, "done")
        self.assertIsNone(tracker.items_done(self.con, tid))

    def test_jira_and_report(self):
        tid = self._todo()
        self.con.execute("UPDATE todos SET mgr_source='jira', mgr_source_ref='PFD-1' WHERE id=?", (tid,))
        self.con.commit()
        self.assertEqual(tracking.close_jira(self.con, ["pfd-1"])[0]["evidence"], "Jira PFD-1 완료")
        other = self._todo()
        progress.open_ask(self.con, other, "decision", "어느 쪽", options=[{"label": "A"}, {"label": "B"}])
        tracking.close(self.con, other, "report", "완료 조건 충족")
        self.assertEqual(self.con.execute("SELECT status FROM todo_asks WHERE todo_id=?", (other,)).fetchone()[0],
                         "cancelled")
        rows = tracking.take_unreported(self.con)
        self.assertEqual([(r["todo_id"], r["kind"]) for r in rows], [(tid, "jira"), (other, "report")])
        self.assertEqual(tracking.take_unreported(self.con), [])


class ItemsEvidenceTest(unittest.TestCase):
    """세부 할일 모두 완료 근거 — 그 할일의 일이 끝난 것만"""

    def setUp(self):
        self.con = temp_db()
        self.tid = todo_repo.create(self.con, "작업 대시보드")["id"]
        self.sids = {sid: self.con.execute(
            "INSERT INTO sessions(claude_session_id, started_at, last_seen_at) VALUES(?,?,?)", (sid, T, T)).lastrowid
            for sid in ("own", "lookup")}
        self.con.commit()
        manager_home(self, ("own", self.tid, 0), ("lookup", self.tid, 1))

    def _finish_item(self, sid, at=T, tid=None):
        plan = progress.register_plan(self.con, tid or self.tid,
                                      [{"category": "build", "title": "구현", "items": [{"title": "a"}]}])
        run = plan["run_ids"][0]
        progress.start_run(self.con, run, session_id=self.sids[sid], executor="session")
        progress.finish_run(self.con, run, "done")
        self.con.execute("UPDATE stage_item_runs SET completed_at=? WHERE id=?", (at, run))
        self.con.commit()

    def _closed(self):
        return [(c["todo_id"], c["evidence"]) for c in tracking.track(self.con, FakeGh())]

    def test_open_descendant_keeps_group_open(self):
        child = todo_repo.create(self.con, "하위", parent_id=self.tid)["id"]
        grandchild = todo_repo.create(self.con, "하위의 하위", parent_id=child)["id"]
        self._finish_item("own")
        self.assertEqual(self._closed(), [])
        progress.set_status(self.con, child, "done")
        self.assertEqual(self._closed(), [])
        progress.set_status(self.con, grandchild, "invalid")
        self.assertEqual(self._closed(), [(self.tid, "세부 할일 1개 모두 완료")])

    def test_lookup_helper_items_are_not_evidence(self):
        self._finish_item("lookup")
        self.assertEqual(self._closed(), [])
        self._finish_item("own")
        self.assertEqual(self._closed(), [(self.tid, "세부 할일 2개 모두 완료")])

    def test_lookup_helper_closes_the_todo_made_for_it(self):
        manager_home(self, ("lookup", None, 1))
        self._finish_item("lookup")
        self.assertEqual(self._closed(), [(self.tid, "세부 할일 1개 모두 완료")])

    def test_unreadable_manager_db_skips_items_only(self):
        home = manager_home(self)
        with open(os.path.join(home, "state", "manager.db"), "w") as handle:
            handle.write("깨진 파일" * 200)
        self._finish_item("own")
        self.con.execute("UPDATE todos SET mgr_open_target=? WHERE id=?",
                         (f"https://github.com/{SLUG}/pull/7", todo_repo.create(self.con, "PR 일")["id"]))
        self.con.commit()
        with self.assertLogs(tracker.log, "ERROR"):
            closed = tracking.track(self.con, FakeGh([merged(7)]))
        self.assertEqual([c["kind"] for c in closed], ["merged"])

    def test_reopened_todo_needs_newly_finished_item(self):
        self._finish_item("own")
        self.assertEqual(len(self._closed()), 1)
        manage.reopen(self.con, self.tid, "아직 안 끝남")
        self.assertEqual(self._closed(), [])
        self._finish_item("own", at="2099-01-01T00:00:00+00:00")
        self.assertEqual(self._closed(), [(self.tid, "세부 할일 2개 모두 완료")])

    def test_reopen_after_user_done_or_status_edit_counts(self):
        self._finish_item("own")
        progress.set_status(self.con, self.tid, "done")
        todo_repo.update(self.con, self.tid, status="doing")
        self.assertEqual(self._closed(), [])

    def test_fix_request_on_waiting_confirm_counts(self):
        self._finish_item("own")
        progress.open_ask(self.con, self.tid, "confirm", "끝났나요")
        manage.reopen(self.con, self.tid, "색을 고칠 것")
        self.assertEqual(self._closed(), [])

    def test_reopen_before_the_stamp_existed_uses_last_closure(self):
        self._finish_item("own")
        self._closed()
        progress.set_status(self.con, self.tid, "doing")
        self.con.execute("UPDATE todos SET reopened_at=NULL")
        self.con.commit()
        self.assertEqual(self._closed(), [])


class PrereqTest(unittest.TestCase):
    def setUp(self):
        self.con = temp_db()
        self.tid = todo_repo.create(self.con, "배포 뒤 확인")["id"]
        self.con.execute("UPDATE todos SET mgr_blocked='external', mgr_notified_at=? WHERE id=?", (T, self.tid))
        self.con.commit()
        ranking_contexts.add(self.con, self.tid, "manager", "[조건] 12-23 정기 배포가 끝나면")

    def _blocked(self):
        return self.con.execute("SELECT mgr_blocked, mgr_notified_at FROM todos WHERE id=?", (self.tid,)).fetchone()

    def test_met_unblocks_with_context(self):
        seen = []
        verdict = '{"met": true, "reason": "12-23 배포 지남"}'
        out = tracking.check_prereqs(self.con, FakeGh(), ask_fn=lambda text: seen.append(text) or verdict)
        self.assertEqual(out, [{"todo_id": self.tid, "reason": "12-23 배포 지남"}])
        self.assertIn("[조건] 12-23 정기 배포가 끝나면", seen[0])
        self.assertEqual(tuple(self._blocked()), (None, None))
        self.assertEqual(ranking_contexts.for_todo(self.con, self.tid)[-1]["body"], "[조건 풀림] 12-23 배포 지남")

    def test_unmet_or_failed_call_keeps_blocked(self):
        self.assertEqual(tracking.check_prereqs(self.con, FakeGh(), ask_fn=lambda text: "모름"), [])
        self.assertEqual(self._blocked()[0], "external")
        called = []
        tracking.check_prereqs(self.con, FakeGh(), ask_fn=lambda text: called.append(1) or "모름")
        self.assertEqual(called, [1])  # 실패는 다음 판정에 다시 물음
        tracking.check_prereqs(self.con, FakeGh(), ask_fn=lambda text: '{"met": false, "reason": "아직 12-21"}')
        tracking.check_prereqs(self.con, FakeGh(), ask_fn=lambda text: called.append(2) or "모름")
        self.assertEqual(called, [1])  # 판정한 뒤 한 시간은 다시 묻지 않음
        self.assertEqual(self._blocked()[0], "external")


class TrackCliTest(unittest.TestCase):
    def setUp(self):
        self.path = temp_db_path()
        self.env = mock.patch.dict(os.environ, {"WORK_DASHBOARD_DB": self.path})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.con = temp_db(self.path)
        todo_repo.create(self.con, "판정 없는 일")

    def test_track_spawns_rank_without_waiting(self):
        out = io.StringIO()
        with mock.patch.object(dash.tracking, "track", return_value=[]), \
                mock.patch("app.sessions.session_message.agent_rows", return_value=[]), \
                mock.patch.object(dash.subprocess, "Popen") as popen, contextlib.redirect_stdout(out):
            self.assertEqual(dash.main(["track"]), 0)
        self.assertEqual(popen.call_args[0][0][-2:], ["rank", "--stale"])
        self.assertEqual(json.loads(out.getvalue()), {"closed": [], "unblocked": [], "rank_stale": 1,
                                                      "planner_notes": 0, "planner_pushed": 0, "planner_woken": [],
                                                      "sessions_ended": 0})


if __name__ == "__main__":
    unittest.main()

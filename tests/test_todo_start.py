"""할일 케밥의 "시작" — 위치 판정·지시문·세션 연결, 제목 변경 시 잡 이름 동기화. 실제 `claude --bg` 는 안 띄움"""
import contextlib
import json
import os
import subprocess
import tempfile
import unittest
from unittest import mock

import server
from app.constants import STATE_ENDED, STATUS_DOING, STATUS_DONE
from app.errors import Validation
from app.repositories import sessions as session_repo
from app.repositories import todos as todo_repo
from app.sessions import session_name
from app.tasks import todo_start
from tests.support import temp_db

SID = "sess-start"
JOB = "abcd1234"
CHILD = "child-session-id"


class Recorder:
    """주입 런처 — 받은 인자만 기록"""

    def __init__(self, job_id=JOB, session_id=CHILD, error=""):
        self.calls = []
        self.result = {"job_id": job_id, "session_id": session_id, "error": error}

    def __call__(self, prompt, cwd, name=""):
        self.calls.append({"prompt": prompt, "cwd": cwd, "name": name})
        return self.result


def _git_repo():
    path = tempfile.mkdtemp()
    subprocess.run(["git", "init", "-q", path], check=True, timeout=30)
    return path


class StartCase(unittest.TestCase):
    """맨 위 할일 하나 + 그 아래 할일 하나, 작업 위치는 임시 저장소"""

    def setUp(self):
        self.con = temp_db()
        self.repo = _git_repo()
        self.workspace = todo_repo.create(self.con, "워크스페이스")
        self.todo = self._todo("시작할 일")
        session_repo.register(self.con, SID, cwd=self.repo)
        session_repo.link_todo(self.con, SID, self.todo["id"])
        session_repo.set_state(self.con, SID, STATE_ENDED)

    def _todo(self, title, precondition=None):
        return todo_repo.create(
            self.con, title, parent_id=self.workspace["id"], precondition=precondition
        )


class Prompt(StartCase):
    def setUp(self):
        super().setUp()
        self.workspace = todo_repo.update(self.con, self.workspace["id"], note="목표: 끝까지 돌리기")

    def _text(self, cwd=None, **fields):
        todo = todo_repo.update(self.con, self.todo["id"], **fields) if fields else self.todo
        return todo_start.build_prompt(todo, [self.workspace], cwd or _git_repo())

    def test_carries_ancestor_note_and_todo(self):
        text = self._text()
        self.assertIn("끝까지 돌리기", text)
        self.assertIn(self.todo["title"], text)

    def test_cancels_harness_push_pr_instruction(self):
        text = self._text()
        self.assertIn("푸시·PR 을 하지 않는다", text)
        self.assertIn("EnterWorktree", text)

    def test_commits_only_when_fully_done(self):
        text = self._text()
        self.assertIn("diff 로 확인해 커밋한다", text)
        self.assertIn("커밋하지 않고 변경을", text)

    def test_no_removed_autorun_commands(self):
        """없어진 autorun-finish·autorun-request 를 시키면 세션이 없는 명령을 부름"""
        for cwd in (None, tempfile.mkdtemp()):
            self.assertNotIn("autorun", self._text(cwd=cwd))

    def test_carries_precondition_and_recheck(self):
        text = self._text(precondition="포트 9080 이 비어 있을 것")
        self.assertIn("포트 9080 이 비어 있을 것", text)
        self.assertIn("코드를 고치기 전에", text)

    def test_tells_to_confirm_location_when_note_looks_unrelated(self):
        text = self._text()
        self.assertIn("할일 note 와 무관해 보이면", text)
        self.assertIn("사용자에게 작업 위치를 확인한다", text)

    def test_non_git_cwd_skips_worktree_and_commit_instructions(self):
        plain = tempfile.mkdtemp()
        text = self._text(cwd=plain)
        self.assertNotIn("EnterWorktree", text)
        self.assertNotIn("diff 로 확인해 커밋한다", text)
        self.assertIn(plain, text)

    def test_this_repo_gets_the_concrete_test_command(self):
        this_repo = os.path.dirname(
            os.path.dirname(os.path.dirname(os.path.abspath(todo_start.__file__)))
        )
        self.assertIn("python3 -m tests", self._text(cwd=this_repo))

    def test_other_project_gets_a_generic_test_instruction(self):
        text = self._text()
        self.assertNotIn("python3 -m tests", text)
        self.assertIn("README·CLAUDE.md", text)


class ManualStart(StartCase):
    def test_uses_tree_history_cwd(self):
        launcher = Recorder()
        result = todo_start.start_todo(self.con, self.todo["id"], launcher=launcher)
        self.assertEqual(result["session_id"], CHILD)
        self.assertEqual(launcher.calls[0]["cwd"], self.repo)

    def test_starts_todo_with_precondition(self):
        todo = self._todo("조건 붙은 일", precondition="다른 게 먼저 끝날 것")
        launcher = Recorder()
        todo_start.start_todo(self.con, todo["id"], launcher=launcher)
        self.assertIn("다른 게 먼저 끝날 것", launcher.calls[0]["prompt"])

    def test_job_name_carries_the_todo_id(self):
        launcher = Recorder()
        todo_start.start_todo(self.con, self.todo["id"], launcher=launcher)
        self.assertEqual(launcher.calls[0]["name"], f"#{self.todo['id']} | {self.todo['title']}")

    def test_links_child_session_and_marks_doing(self):
        todo_start.start_todo(self.con, self.todo["id"], launcher=Recorder())
        self.assertEqual(session_repo.linked_todo_ids(self.con, CHILD), [self.todo["id"]])
        self.assertEqual(todo_repo.get(self.con, self.todo["id"])["status"], STATUS_DOING)

    def test_blocks_when_cwd_is_unknown(self):
        workspace = todo_repo.create(self.con, "위치 모름")
        todo = todo_repo.create(self.con, "위치 모르는 일", parent_id=workspace["id"])
        with self.assertRaises(Validation) as caught:
            todo_start.start_todo(self.con, todo["id"], launcher=Recorder())
        self.assertEqual(str(caught.exception), todo_start.REASON_NO_CWD)

    def test_explicit_cwd_is_used_when_tree_has_no_history(self):
        workspace = todo_repo.create(self.con, "위치 모름")
        todo = todo_repo.create(self.con, "위치 모르는 일", parent_id=workspace["id"])
        chosen = tempfile.mkdtemp()
        launcher = Recorder()
        todo_start.start_todo(self.con, todo["id"], launcher=launcher, cwd=chosen)
        self.assertEqual(launcher.calls[0]["cwd"], chosen)

    def test_explicit_cwd_must_be_an_existing_directory(self):
        missing = os.path.join(tempfile.mkdtemp(), "없음")
        with self.assertRaises(Validation):
            todo_start.start_todo(self.con, self.todo["id"], launcher=Recorder(), cwd=missing)

    def test_launch_failure_raises(self):
        launcher = Recorder(job_id="", session_id="", error="claude 없음")
        with self.assertRaises(Validation):
            todo_start.start_todo(self.con, self.todo["id"], launcher=launcher)

    def test_web_route_starts_todo(self):
        with mock.patch.object(todo_start.claude_jobs, "launch", Recorder()):
            result = server.route(self.con, "POST", "/api/todo-start", {}, {"id": self.todo["id"]})
        self.assertEqual(result["session_id"], CHILD)


class TitleRename(StartCase):
    """제목을 고치면 그 할일을 잡은 세션 이름도 따라감 — --bg 잡은 state.json, 대화형 세션은 소켓"""

    def setUp(self):
        super().setUp()
        self.jobs = tempfile.mkdtemp()
        self.live = {}
        self.sent = []

    def _job(self, job_id, session_id, name, flags=None):
        os.makedirs(os.path.join(self.jobs, job_id), exist_ok=True)
        state = {"sessionId": session_id, "name": name, "nameSource": "user"}
        if flags is not None:
            state["respawnFlags"] = flags
        with open(self._path(job_id), "w", encoding="utf-8") as handle:
            json.dump(state, handle)

    def _path(self, job_id):
        return os.path.join(self.jobs, job_id, "state.json")

    def _state(self, job_id):
        with open(self._path(job_id), encoding="utf-8") as handle:
            return json.load(handle)

    def _rename(self, title):
        updated = todo_repo.update(self.con, self.todo["id"], title=title)
        return session_name.sync_todo(
            self.con, updated, jobs_root=self.jobs, agents=lambda: self.live,
            deliver=lambda path, line: self.sent.append((path, json.loads(line))),
        )

    def test_renames_job_of_the_linked_session(self):
        old = f"#{self.todo['id']} | {self.todo['title']}"
        self._job(SID[:8], SID, old, ["--name", old])
        self.assertEqual(self._rename("고친 제목"), [SID])
        self.assertEqual(self.sent, [])
        state = self._state(SID[:8])
        new = f"#{self.todo['id']} | 고친 제목"
        self.assertEqual(state["name"], new)
        self.assertEqual(state["respawnFlags"], ["--name", new])

    def test_skips_job_of_another_session(self):
        self._job(SID[:8], "다른-세션", "남의 잡")
        self.assertEqual(self._rename("고친 제목"), [])
        self.assertEqual(self._state(SID[:8])["name"], "남의 잡")

    def test_ended_session_without_job_file_is_left_alone(self):
        self.assertEqual(self._rename("고친 제목"), [])
        self.assertEqual(self.sent, [])

    def test_live_interactive_session_gets_a_rename_frame(self):
        self.live[SID] = {"pid": 4242, "name": "work-dashboard-68", "kind": "interactive"}
        self.assertEqual(self._rename("고친 제목"), [SID])
        ((path, frame),) = self.sent
        self.assertTrue(path.endswith("/4242.sock"))
        self.assertEqual(frame["action"], "rename")
        self.assertEqual(frame["name"], f"#{self.todo['id']} | 고친 제목")

    def test_session_already_named_is_not_touched(self):
        self.live[SID] = {"pid": 4242, "name": f"#{self.todo['id']} | 고친 제목"}
        self.assertEqual(self._rename("고친 제목"), [])

    def test_bg_row_without_pid_is_not_a_socket_target(self):
        self.live[SID] = {"name": "잡", "kind": "background"}
        self.assertEqual(self._rename("고친 제목"), [])

    def test_unreachable_socket_skips_that_session_only(self):
        other = "other-live-session"
        session_repo.register(self.con, other, cwd=self.repo)
        session_repo.link_todo(self.con, other, self.todo["id"])
        self.live[SID] = {"pid": 1, "name": "죽은 소켓"}
        self.live[other] = {"pid": 2, "name": "산 소켓"}

        def deliver(path, line):
            if path.endswith("/1.sock"):
                raise Validation("세션 소켓에 연결하지 못했습니다")
            self.sent.append((path, json.loads(line)))

        updated = todo_repo.update(self.con, self.todo["id"], title="고친 제목")
        renamed = session_name.sync_todo(
            self.con, updated, jobs_root=self.jobs, agents=lambda: self.live, deliver=deliver
        )
        self.assertEqual(renamed, [other])

    def test_later_sync_reads_sessions_now_and_renames_in_the_background(self):
        jobs = []
        self.live[SID] = {"pid": 4242, "name": "옛 이름"}
        updated = todo_repo.update(self.con, self.todo["id"], title="고친 제목")
        with mock.patch.object(session_name, "schedule", jobs.append), mock.patch.object(
            session_name.session_message, "live_sessions", lambda claude_bin=None: self.live
        ), mock.patch.object(
            session_name.session_message, "deliver",
            lambda path, line: self.sent.append((path, json.loads(line))),
        ):
            session_name.sync_todo_later(self.con, updated)
            self.assertEqual(self.sent, [])
            self.con.close()
            jobs[0]()
        self.assertEqual(self.sent[0][1]["name"], f"#{self.todo['id']} | 고친 제목")

    def test_patch_renames_only_when_title_changes(self):
        calls = []
        with mock.patch.object(session_name, "sync_todo_later", lambda con, todo: calls.append(todo["title"])):
            path = f"/api/todos/{self.todo['id']}"
            server.route(self.con, "PATCH", path, {}, {"note": "메모만"})
            self.assertEqual(calls, [])
            server.route(self.con, "PATCH", path, {}, {"title": "고친 제목"})
        self.assertEqual(calls, ["고친 제목"])

    def _patched(self):
        stack = contextlib.ExitStack()
        stack.enter_context(mock.patch.object(
            session_name.session_message, "live_sessions", lambda claude_bin=None: self.live))
        stack.enter_context(mock.patch.object(
            session_name.session_message, "deliver",
            lambda path, line: self.sent.append((path, json.loads(line)))))
        return stack

    def _names(self):
        return [frame["name"] for _, frame in self.sent]

    def test_done_marks_the_name_and_reopening_removes_it(self):
        self.live[SID] = {"pid": 4242, "name": "옛 이름"}
        with self._patched():
            todo_repo.update(self.con, self.todo["id"], status=STATUS_DONE)
            self.assertEqual(session_name.sync_changed(self.con), [SID])
            self.assertEqual(session_name.sync_changed(self.con), [])
            todo_repo.update(self.con, self.todo["id"], status=STATUS_DOING)
            session_name.sync_changed(self.con)
        head, title = f"#{self.todo['id']}", self.todo["title"]
        self.assertEqual(self._names(), [f"{head}(완료) | {title}", f"{head} | {title}"])

    def test_done_leaves_a_session_that_moved_on_to_another_todo(self):
        self.live[SID] = {"pid": 4242, "name": "다음 일"}
        session_repo.link_todo(self.con, SID, self._todo("다음 일")["id"])
        with self._patched():
            todo_repo.update(self.con, self.todo["id"], status=STATUS_DONE)
            self.assertEqual(session_name.sync_changed(self.con), [])
        self.assertEqual(self.sent, [])

    def test_other_status_changes_do_not_rename(self):
        todo_repo.update(self.con, self.todo["id"], status="invalid")
        self.assertEqual(self.con.done_changed, set())

    def test_recent_done_by_another_process_is_caught_up(self):
        self.live[SID] = {"pid": 4242, "name": "옛 이름"}
        todo_repo.update(self.con, self.todo["id"], status=STATUS_DONE)
        self.con.done_changed.clear()
        with self._patched():
            self.assertEqual(session_name.sync_recent_done(self.con), [SID])
            self.con.execute("UPDATE todos SET completed_at='2020-01-01T00:00:00+00:00'")
            self.assertEqual(session_name.sync_recent_done(self.con), [])


if __name__ == "__main__":
    unittest.main()


class PlannerStart(StartCase):
    """시작은 planner 를 거침 — 기동 프롬프트에 planner 안내, 살아 있는 planner 가 있으면 거절"""

    def test_prompt_starts_with_planner_guide(self):
        launcher = Recorder()
        todo_start.start_todo(self.con, self.todo["id"], launcher=launcher, cwd=self.repo)
        prompt = launcher.calls[0]["prompt"]
        self.assertTrue(prompt.startswith("# planner"))
        self.assertIn(f"plan add {self.todo['id']}", prompt)

    def test_refused_while_planner_alive(self):
        todo_start.start_todo(self.con, self.todo["id"], launcher=Recorder(), cwd=self.repo)
        launcher = Recorder(session_id="another")
        with self.assertRaises(Validation):
            todo_start.start_todo(self.con, self.todo["id"], launcher=launcher, cwd=self.repo)
        self.assertEqual(launcher.calls, [])

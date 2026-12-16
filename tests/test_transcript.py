import json
import os
import tempfile
import unittest
from unittest import mock

from app.constants import TRANSCRIPT_MAX_CHARS, TRANSCRIPT_MAX_MESSAGES
from app.errors import NotFound
from app.repositories import categories as category_repo
from app.repositories import sessions as session_repo
from app.repositories import todos as todo_repo
from app.services import session_link, transcript
from tests.support import temp_db

SID = "sess-transcript"


def speech(role, text, stamp="", cwd=""):
    """parse_line 이 돌려주는 한 발화"""
    return {"role": role, "text": text, "stamp": stamp, "cwd": cwd}


def write_transcript(session_id, entries):
    """~/.claude/projects/<프로젝트>/<세션id>.jsonl 흉내. root 를 돌려줌"""
    root = tempfile.mkdtemp()
    project = os.path.join(root, "-home-user-work")
    os.makedirs(project)
    with open(os.path.join(project, f"{session_id}.jsonl"), "w", encoding="utf-8") as handle:
        for entry in entries:
            handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return root


class ParseLineTest(unittest.TestCase):
    def test_reads_plain_user_text(self):
        line = json.dumps({"type": "user", "message": {"content": "할일  추가해줘"}})
        self.assertEqual(
            transcript.parse_line(line), speech("user", "할일 추가해줘")
        )

    def test_reads_assistant_text_blocks_only(self):
        line = json.dumps(
            {
                "type": "assistant",
                "message": {
                    "content": [
                        {"type": "thinking", "thinking": "속마음"},
                        {"type": "text", "text": "네 추가했습니다"},
                        {"type": "tool_use", "name": "Bash"},
                    ]
                },
            }
        )
        self.assertEqual(
            transcript.parse_line(line), speech("assistant", "네 추가했습니다")
        )

    def test_skips_non_conversation_lines(self):
        skipped = [
            {"type": "user", "message": {"content": [{"type": "tool_result"}]}},
            {"type": "user", "isMeta": True, "message": {"content": "주입된 컨텍스트"}},
            {"type": "assistant", "isSidechain": True, "message": {"content": "서브에이전트"}},
            {"type": "system", "message": {"content": "훅 출력"}},
            {"type": "user", "message": {"content": "<system-reminder> 어쩌구"}},
            "깨진 줄",
        ]
        for entry in skipped:
            line = entry if isinstance(entry, str) else json.dumps(entry)
            self.assertIsNone(transcript.parse_line(line), line)

    def test_truncates_long_text(self):
        line = json.dumps({"type": "user", "message": {"content": "가" * 1000}})
        self.assertEqual(len(transcript.parse_line(line)["text"]), TRANSCRIPT_MAX_CHARS)


class RecentTest(unittest.TestCase):
    def test_returns_last_messages_in_order(self):
        entries = [
            {"type": "user", "message": {"content": f"질문 {index}"}}
            for index in range(TRANSCRIPT_MAX_MESSAGES + 5)
        ]
        root = write_transcript(SID, entries)
        messages = transcript.recent(SID, root=root)
        self.assertEqual(len(messages), TRANSCRIPT_MAX_MESSAGES)
        self.assertEqual(messages[-1]["text"], f"질문 {TRANSCRIPT_MAX_MESSAGES + 4}")

    def test_widens_window_past_tool_result_tail(self):
        """꼬리가 전부 도구 결과여도 앞쪽 발화를 찾아낸다"""
        entries = [{"type": "user", "message": {"content": "맨 앞 질문"}}]
        entries += [
            {"type": "user", "message": {"content": [{"type": "tool_result", "x": "y" * 400}]}}
            for _ in range(2000)
        ]
        root = write_transcript(SID, entries)
        self.assertEqual(
            transcript.recent(SID, root=root), [speech("user", "맨 앞 질문")]
        )

    def test_missing_transcript_is_empty(self):
        self.assertEqual(transcript.recent(SID, root=tempfile.mkdtemp()), [])

    def test_tail_drops_partial_first_line(self):
        root = write_transcript(SID, [{"type": "user", "message": {"content": "x"}}] * 3)
        path = transcript.find_path(SID, root)
        self.assertEqual(transcript.tail(path, max_bytes=10), [])


def ask(tool_use_id, questions):
    """Claude 가 AskUserQuestion 을 부른 transcript 줄"""
    return {
        "type": "assistant",
        "message": {
            "content": [
                {"type": "text", "text": "골라 주세요"},
                {"type": "tool_use", "id": tool_use_id, "name": "AskUserQuestion",
                 "input": {"questions": questions}},
            ]
        },
    }


def answered(tool_use_id):
    """그 질문에 답(또는 Esc 중단)이 들어온 줄"""
    return {
        "type": "user",
        "message": {"content": [{"type": "tool_result", "tool_use_id": tool_use_id, "content": "ok"}]},
    }


QUESTIONS = [{"question": "제목 문체는?", "header": "제목", "multiSelect": False,
              "options": [{"label": "질문형", "description": "a"}, {"label": "명사형", "description": "b"}]}]


class PendingQuestionTest(unittest.TestCase):
    def test_unanswered_question_is_pending(self):
        root = write_transcript(SID, [{"type": "user", "message": {"content": "초안 써줘"}}, ask("toolu_1", QUESTIONS)])
        self.assertEqual(
            transcript.pending_question(SID, root),
            {"tool_use_id": "toolu_1", "questions": QUESTIONS},
        )

    def test_answered_or_interrupted_question_is_not_pending(self):
        root = write_transcript(SID, [ask("toolu_1", QUESTIONS), answered("toolu_1")])
        self.assertIsNone(transcript.pending_question(SID, root))

    def test_latest_question_wins(self):
        """앞 질문은 답했고 뒤 질문만 열려 있으면 뒤 것이 대기다"""
        root = write_transcript(
            SID, [ask("toolu_1", QUESTIONS), answered("toolu_1"), ask("toolu_2", QUESTIONS)]
        )
        self.assertEqual(transcript.pending_question(SID, root)["tool_use_id"], "toolu_2")

    def test_no_question_or_no_file(self):
        root = write_transcript(SID, [{"type": "assistant", "message": {"content": [{"type": "text", "text": "끝"}]}}])
        self.assertIsNone(transcript.pending_question(SID, root))
        self.assertIsNone(transcript.pending_question(SID, tempfile.mkdtemp()))


class DetailTest(unittest.TestCase):
    def test_detail_carries_pending_question(self):
        con = temp_db()
        session = session_repo.register(con, SID)
        root = write_transcript(SID, [ask("toolu_9", QUESTIONS)])
        with mock.patch.object(transcript, "TRANSCRIPT_ROOT", root):
            payload = session_link.detail(con, session["id"])
        self.assertEqual(payload["pending_question"]["tool_use_id"], "toolu_9")

    def test_detail_carries_session_id_and_messages(self):
        con = temp_db()
        session = session_repo.register(con, SID, cwd="/home/user/work")
        root = write_transcript(SID, [{"type": "user", "message": {"content": "안녕"}}])
        with mock.patch.object(transcript, "TRANSCRIPT_ROOT", root):
            payload = session_link.detail(con, session["id"])
        self.assertEqual(payload["session"]["claude_session_id"], SID)
        self.assertEqual(payload["messages"], [speech("user", "안녕")])

    def test_detail_carries_linked_todos(self):
        """세션에서 팝업을 열어도 개요 탭에 보여줄 할일이 함께 와야 한다"""
        con = temp_db()
        session = session_repo.register(con, SID)
        category = category_repo.get_by_name(con, "운영")["id"]
        todo = todo_repo.create(con, "락 재설계", category_id=category, note="본문")
        session_repo.link_todo(con, SID, todo["id"])
        with mock.patch.object(transcript, "TRANSCRIPT_ROOT", "/nowhere"):
            payload = session_link.detail(con, session["id"])
        self.assertEqual([row["note"] for row in payload["todos"]], ["본문"])

    def test_unknown_session_raises(self):
        con = temp_db()
        with self.assertRaises(NotFound):
            session_link.detail(con, 999)


if __name__ == "__main__":
    unittest.main()


class FindPathCacheTest(unittest.TestCase):
    """찾은 transcript 경로는 기억해 다시 glob 하지 않고, 파일이 옮겨지거나 없어지면 다시 찾는다"""

    def test_remembers_found_path_and_refinds_after_move(self):
        root = tempfile.mkdtemp()
        first = os.path.join(root, "proj-a")
        second = os.path.join(root, "proj-b")
        os.makedirs(first)
        os.makedirs(second)
        path = os.path.join(first, "sid.jsonl")
        open(path, "w").close()
        self.assertEqual(transcript.find_path("sid", root), path)
        with mock.patch.object(transcript.glob, "glob", side_effect=AssertionError("다시 glob 함")):
            self.assertEqual(transcript.find_path("sid", root), path)
        moved = os.path.join(second, "sid.jsonl")
        os.rename(path, moved)
        self.assertEqual(transcript.find_path("sid", root), moved)
        os.remove(moved)
        self.assertIsNone(transcript.find_path("sid", root))

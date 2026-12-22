"""할일 제목이 세션 이름이 되게 한다 — `#id | 제목`, 끝난 할일은 `#id(완료) | 제목`.

할일 케밥 "시작" 잡은 뜰 때 이 이름을 받지만, 사람이 연 세션은 처음 문장으로 이름이 붙고 그대로다.
그러면 `claude agents` 목록에서 어느 세션이 어느 할일인지 보드와 맞춰 볼 수 없다.
그래서 할일을 세션에 연결할 때와 제목을 고칠 때 그 할일을 잡은 세션 전부를 다시 이름 붙인다.
완료되거나 완료가 풀릴 때는 그 할일이 마지막 연결인 세션만 바꾼다 — 다음 할일로 넘어간 세션의
이름을 옛 할일로 덮지 않는다. 상태를 바꾸는 길이 여럿이라 연결(con.done_changed)에 모아 두고
CLI·서버가 끝에 한 번 맞춘다. 대시보드 밖 프로세스(매니저)가 끝낸 것은 5분 주기 track 이 맞춘다.

세션 종류별 길:
  --bg 잡          state.json 의 name (claude_jobs.rename_job). 리밋 재개 플래그까지 같이 고친다
  살아 있는 대화형  cc-socks 소켓에 control/rename (session_message). /rename 과 같다
  끝난 세션         건드리지 않는다. 다시 열리면 그때 task link 가 다시 이름을 붙인다
"""
import threading
from datetime import datetime, timedelta, timezone

from app.constants import CLAUDE_JOBS_ROOT, STATUS_DONE
from app.errors import Validation
from app.repositories import sessions as session_repo
from app.repositories import todos as todo_repo
from app.sessions import claude_jobs, session_message

RECENT_DONE_SEC = 900  # track 주기 5분의 세 배 — 한두 번 건너뛰어도 놓치지 않게


def sync_todo(con, todo, *, agents=None, deliver=None, jobs_root=CLAUDE_JOBS_ROOT):
    """그 할일을 잡은 세션의 이름을 지금 맞춘다. 바꾼 세션 id 목록. CLI 처럼 끝나기 전에 마쳐야 하는 곳용"""
    return _apply(
        session_repo.list_by_todo(con, todo["id"]), claude_jobs.job_name(todo),
        agents=agents, deliver=deliver, jobs_root=jobs_root,
    )


def sync_todo_later(con, todo):
    """웹 요청용 — `claude agents` 1~2초가 응답을 붙잡지 않게 뒷일로. DB 는 지금 읽고 스레드는 파일·소켓만 만진다"""
    sessions = session_repo.list_by_todo(con, todo["id"])
    if not sessions:
        return
    name = claude_jobs.job_name(todo)
    schedule(lambda: _apply(sessions, name))


def sync_changed(con):
    """이 연결에서 done 여부가 바뀐 할일의 세션 이름을 지금 맞춘다. 바꾼 세션 id 목록 (CLI 용)"""
    return _apply_all(_current_targets(con, _take_changed(con)))


def sync_changed_later(con):
    """웹 요청용 — DB 는 지금 읽고 이름 붙이기는 뒷일로"""
    targets = _current_targets(con, _take_changed(con))
    if targets:
        schedule(lambda: _apply_all(targets))


def sync_recent_done(con, within_sec=RECENT_DONE_SEC):
    """최근 끝난 할일의 세션 이름을 맞춘다. 바꾼 세션 id 목록 (track 용)"""
    since = (datetime.now(timezone.utc) - timedelta(seconds=within_sec)).isoformat(timespec="seconds")
    ids = [
        row["id"]
        for row in con.execute("SELECT id FROM todos WHERE status=? AND completed_at>=?", (STATUS_DONE, since))
    ]
    return _apply_all(_current_targets(con, ids))


def _take_changed(con):
    ids = sorted(con.done_changed)
    con.done_changed.clear()
    return ids


def _current_targets(con, todo_ids):
    """[(세션들, 이름)] — 그 할일이 마지막 연결인 세션만"""
    targets = []
    for todo_id in todo_ids:
        sessions = [s for s in session_repo.list_by_todo(con, todo_id) if s["linked_todo_id"] == todo_id]
        if sessions:
            targets.append((sessions, claude_jobs.job_name(todo_repo.get(con, todo_id))))
    return targets


def _apply_all(targets):
    return [session_id for sessions, name in targets for session_id in _apply(sessions, name)]


def schedule(work):
    """뒷일 실행. 테스트는 이 함수를 동기 실행으로 갈아끼운다"""
    threading.Thread(target=work, daemon=True).start()


def _apply(sessions, name, agents=None, deliver=None, jobs_root=CLAUDE_JOBS_ROOT):
    renamed = []
    live = None  # `claude agents` 는 필요할 때 한 번만
    for session in sessions:
        session_id = session["claude_session_id"] or ""
        if not session_id:
            continue
        if claude_jobs.rename_job(session_id, name, jobs_root=jobs_root):
            renamed.append(session_id)
            continue
        if live is None:
            live = (agents or session_message.live_sessions)()
        row = live.get(session_id) or {}
        if not row.get("pid") or row.get("name") == name:
            continue
        try:
            (deliver or session_message.deliver)(
                session_message.socket_path(row["pid"]), session_message.rename_line(session_id, name)
            )
        except Validation:
            continue  # 한 세션에 못 닿았다고 나머지·호출한 작업까지 멈추면 안 된다
        renamed.append(session_id)
    return renamed

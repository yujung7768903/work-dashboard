"""`claude --bg` 잡 띄우기·끝난 세션 재개·잡 이름 붙이기 — todo_start·session_message·session_name 공용"""
import json
import os
import re
import subprocess
import time

from app.constants import CLAUDE_BIN, CLAUDE_JOBS_ROOT, CLAUDE_LAUNCH_TIMEOUT_SEC, START_MODEL, STATUS_DONE

# --bg 출력 "backgrounded … <8자리>" 의 8자리 = 잡 id
JOB_ID_PATTERN = re.compile(r"backgrounded[^\n]*?([0-9a-f]{8})")
SESSION_WAIT_SEC = 30  # 잡이 state.json 에 sessionId 를 적을 때까지
SESSION_POLL_SEC = 1
NAME_RETRY = 5
JOB_ID_LENGTH = 8  # 잡 디렉터리 이름 = 세션 id 앞 8자
NAME_RETRY_SLEEP_SEC = 2
DONE_MARK = "(완료)"


def launch(prompt, cwd, name="", claude_bin=CLAUDE_BIN, jobs_root=CLAUDE_JOBS_ROOT):
    """`claude --bg` 기동 후 잡 id·세션 id 회수 — 리밋 재개는 resume-limited-jobs.py 가 state.json 으로 담당"""
    # 권한 모드 미지정 → 사용자 settings.json defaultMode 상속, acceptEdits 고정 시 Bash 승인 대기로 잡 정지
    argv = [claude_bin, "--bg", "--model", START_MODEL, prompt]
    try:
        result = subprocess.run(
            argv, cwd=cwd, capture_output=True, text=True,
            timeout=CLAUDE_LAUNCH_TIMEOUT_SEC,
        )
    except Exception as error:  # 실행 파일 없음, 기동 지연
        return {"job_id": "", "session_id": "", "error": str(error)}
    output = (result.stdout or "") + (result.stderr or "")
    match = JOB_ID_PATTERN.search(output)
    if not match:
        return {"job_id": "", "session_id": "", "error": output.strip()[-300:]}
    job_id = match.group(1)
    session_id = _wait_for_session(jobs_root, job_id)
    if name:
        _name_job(jobs_root, job_id, name)
    return {"job_id": job_id, "session_id": session_id, "error": ""}


def _wait_for_session(jobs_root, job_id):
    """잡이 state.json 에 적은 세션 id, 시간 초과 시 빈 문자열"""
    path = os.path.join(jobs_root, job_id, "state.json")
    deadline = time.time() + SESSION_WAIT_SEC
    while time.time() < deadline:
        session_id = (_read_json(path) or {}).get("sessionId")
        if session_id:
            return session_id
        time.sleep(SESSION_POLL_SEC)
    return ""


def job_name(todo):
    """세션·잡 이름 — 할일 id 를 앞에 둬 `claude agents` 목록과 보드 대조, 끝난 할일은 `#id(완료) | 제목`"""
    mark = DONE_MARK if todo["status"] == STATUS_DONE else ""
    return f"#{todo['id']}{mark} | {todo['title']}"


def rename_job(session_id, name, jobs_root=CLAUDE_JOBS_ROOT):
    """--bg 잡이면 잡 이름 변경, 아니면 False — state.json 의 sessionId 일치 확인 후에만 수정"""
    job_id = (session_id or "")[:JOB_ID_LENGTH]
    if not job_id:
        return False
    state = _read_json(os.path.join(jobs_root, job_id, "state.json"))
    if not state or state.get("sessionId") != session_id:
        return False
    if state.get("name") == name:
        return True
    return _name_job(jobs_root, job_id, name)


def _name_job(jobs_root, job_id, name):
    """state.json 에 이름 기록 — 데몬의 동시 쓰기와 경합 가능 → 재시도"""
    path = os.path.join(jobs_root, job_id, "state.json")
    for _ in range(NAME_RETRY):
        state = _read_json(path)
        if state is not None:
            state["name"], state["nameSource"] = name, "user"
            # 리밋 재기동 플래그에도 이름 포함 → 같이 수정
            flags = state.get("respawnFlags")
            if isinstance(flags, list) and "--name" in flags:
                flags[flags.index("--name") + 1] = name
            try:
                with open(path, "w", encoding="utf-8") as handle:
                    json.dump(state, handle, ensure_ascii=False)
            except OSError:
                return False
            if (_read_json(path) or {}).get("name") == name:
                return True
        time.sleep(NAME_RETRY_SLEEP_SEC)
    return False


def _read_json(path):
    try:
        with open(path, encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return None


def child_env():
    """자식 claude 환경 — 상속된 CLAUDECODE 제거(중첩 실행 거절 방지)"""
    env = dict(os.environ)
    env.pop("CLAUDECODE", None)
    return env


def resume_session(session_id, text, cwd, claude_bin=CLAUDE_BIN):
    """끝난 세션을 `claude --bg --resume` 으로 재기동, text 를 첫 프롬프트로 전달

    모델 미지정 → 세션이 쓰던 모델 유지, 살아 있는 세션 여부는 호출부(session_message.send)가 확인
    """
    argv = [claude_bin, "--bg", "--resume", session_id, text]
    try:
        result = subprocess.run(
            argv, cwd=cwd, capture_output=True, text=True,
            timeout=CLAUDE_LAUNCH_TIMEOUT_SEC, env=child_env(),
        )
    except Exception as error:  # 실행 파일 없음, 기동 지연
        return {"job_id": "", "error": str(error)}
    output = (result.stdout or "") + (result.stderr or "")
    match = JOB_ID_PATTERN.search(output)
    if not match:
        return {"job_id": "", "error": output.strip()[-300:]}
    return {"job_id": match.group(1), "error": ""}

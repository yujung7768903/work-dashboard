#!/usr/bin/env python3
"""브랜치를 골라 그 워크트리의 작업 대시보드 서버를 띄운다.

사용법: run.py [브랜치|워크트리이름]

- 인자 없음 → 메인 체크아웃(master) 을 9080 으로
- 그 외 브랜치 → 워크트리를 찾아 9081~9139 중 비어 있는 첫 포트로
- 이미 그 디렉터리를 서비스하는 프로세스가 있으면 재기동하지 않고 그 주소만 알린다
  (다른 세션이 그 화면을 보고 있을 수 있다)

DB 는 ~/.claude/work-dashboard/dash.db 하나를 모든 워크트리가 공유한다. 포트가 갈리는 건
코드(화면)뿐이고 데이터는 같다.
"""
import os
import re
import socket
import subprocess
import sys
import time

# plugin/skills/run/ 의 네 단계 위 = 대시보드 저장소. 링크로 불려도 실제 경로 기준
REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.realpath(__file__)))))
MASTER_PORT = 9080
PORT_RANGE = range(9081, 9140)
LOG_DIR = os.path.expanduser("~/.claude/work-dashboard/logs")
READY_TIMEOUT = 10.0
SERVER_ENTRY = "server.py"
SLUG_PATTERN = re.compile(r"[^A-Za-z0-9._-]+")


def main(argv):
    if argv[:1] == ["--self-check"]:
        return self_check()
    if len(argv) > 1:
        return fail("인자는 브랜치 하나만 받는다: run.py [브랜치]")
    root, branch = resolve(argv[0] if argv else None)
    if root is None:
        return 1
    running = served_port(root)
    if running:
        print(f"이미 떠 있음 ({branch}, 재기동하지 않음)")
        print(f"url: http://127.0.0.1:{running}/")
        return 0
    port = pick_port(root)
    if port is None:
        return fail(port_error(root))
    log = launch(root, port)
    if not wait_ready(port):
        return fail(f"서버가 {READY_TIMEOUT:.0f}초 안에 응답하지 않음. 로그: {log}")
    print(f"{branch} → {root}")
    print(f"로그: {log}")
    print(f"url: http://127.0.0.1:{port}/")
    return 0


def resolve(arg):
    """인자를 (워크트리 경로, 브랜치) 로. 없으면 만들어 보고, 못 만들면 (None, None)"""
    trees = worktrees()
    if arg is None:
        return REPO, branch_of(trees, REPO) or "master"
    for path, branch in trees:
        if arg in (branch, os.path.basename(path)):
            return path, branch
    if not branch_exists(arg):
        names = ", ".join(sorted(branch for _, branch in trees))
        fail(f"브랜치도 워크트리도 아님: {arg}\n지금 있는 워크트리 브랜치: {names}")
        return None, None
    return create_worktree(arg)


def worktrees():
    pairs, path = [], None
    for line in git("worktree", "list", "--porcelain").splitlines():
        if line.startswith("worktree "):
            path = line[len("worktree ") :]
        elif line.startswith("branch refs/heads/") and path:
            pairs.append((path, line[len("branch refs/heads/") :]))
            path = None
    return pairs


def branch_of(trees, root):
    for path, branch in trees:
        if path == root:
            return branch
    return None


def branch_exists(name):
    return bool(git("branch", "--list", name).strip())


def create_worktree(branch):
    target = os.path.join(REPO, ".claude", "worktrees", SLUG_PATTERN.sub("-", branch))
    done = subprocess.run(
        ["git", "-C", REPO, "worktree", "add", target, branch],
        capture_output=True,
        text=True,
    )
    if done.returncode != 0:
        fail(f"워크트리를 만들 수 없음: {done.stderr.strip()}")
        return None, None
    print(f"워크트리 생성: {target}")
    return target, branch


def served_port(root):
    """cwd 가 root 이고 server.py 를 돌리는 프로세스의 포트. 없으면 None"""
    for entry in os.listdir("/proc"):
        if not entry.isdigit():
            continue
        try:
            if os.readlink(f"/proc/{entry}/cwd") != root:
                continue
            with open(f"/proc/{entry}/cmdline", "rb") as handle:
                args = handle.read().decode("utf-8", "replace").split("\0")
        except OSError:  # 이미 죽었거나 권한 밖
            continue
        if any(SERVER_ENTRY in arg for arg in args):
            return port_in(args) or MASTER_PORT
    return None


def port_in(args):
    """커맨드라인에서 --port 값 뽑기. 없으면 None (서버 기본값을 쓴 것)"""
    for index, arg in enumerate(args):
        if arg.startswith("--port="):
            return int(arg.split("=", 1)[1])
        if arg == "--port" and index + 1 < len(args):
            return int(args[index + 1])
    return None


def pick_port(root):
    if root == REPO:
        return MASTER_PORT if is_free(MASTER_PORT) else None
    return next((port for port in PORT_RANGE if is_free(port)), None)


def port_error(root):
    if root == REPO:
        return f"{MASTER_PORT} 이 이미 다른 프로세스에 점유됨 (master 는 이 포트 고정)"
    return f"비어 있는 포트가 없음: {PORT_RANGE.start}~{PORT_RANGE.stop - 1}"


def is_free(port):
    with socket.socket() as probe:
        try:
            probe.bind(("127.0.0.1", port))
        except OSError:
            return False
    return True


def launch(root, port):
    os.makedirs(LOG_DIR, exist_ok=True)
    log = os.path.join(LOG_DIR, f"{os.path.basename(root)}-{port}.log")
    with open(log, "ab") as handle:
        # start_new_session: 이 세션이 끝나도 서버는 남는다
        subprocess.Popen(
            ["python3", SERVER_ENTRY, "--port", str(port)],
            cwd=root,
            stdout=handle,
            stderr=handle,
            stdin=subprocess.DEVNULL,
            start_new_session=True,
        )
    return log


def wait_ready(port):
    deadline = time.monotonic() + READY_TIMEOUT
    while time.monotonic() < deadline:
        with socket.socket() as probe:
            probe.settimeout(0.5)
            if probe.connect_ex(("127.0.0.1", port)) == 0:
                return True
        time.sleep(0.2)
    return False


def git(*args):
    done = subprocess.run(["git", "-C", REPO, *args], capture_output=True, text=True)
    return done.stdout if done.returncode == 0 else ""


def fail(message):
    print(message, file=sys.stderr)
    return 1


def self_check():
    assert port_in(["python3", "server.py", "--port", "9081"]) == 9081
    assert port_in(["python3", "server.py", "--port=9099"]) == 9099
    assert port_in(["python3", "server.py"]) is None
    assert SLUG_PATTERN.sub("-", "feat/detail-popup") == "feat-detail-popup"
    trees = [("/repo", "master"), ("/repo/.claude/worktrees/wt", "feat/x")]
    assert branch_of(trees, "/repo") == "master"
    assert branch_of(trees, "/nope") is None
    assert pick_port(REPO) in (MASTER_PORT, None)
    print("ok")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

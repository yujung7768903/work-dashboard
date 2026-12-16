#!/usr/bin/env python3
"""work-dashboard 주기 작업 crontab 설치·제거 — 맥·리눅스·WSL 공통

  python3 cron.py install | uninstall | show

- crontab 의 `# BEGIN work-dashboard` ~ `# END work-dashboard` 구역만 통째로 교체한다. 다른 구역·손으로 쓴 줄은 건드리지 않는다
- 작업 목록은 JOBS 하나가 정본이다. 경로는 워크트리에서 실행해도 메인 체크아웃 기준이다
"""
import os
import subprocess
import sys

BEGIN, END = "# BEGIN work-dashboard", "# END work-dashboard"
OLD_PLIST = os.path.expanduser("~/Library/LaunchAgents/com.user.work-dashboard-autorun.plist")  # 지워진 autorun-tick

# (주기, 명령) — 명령은 저장소 루트에서 돈다
JOBS = [
    ("@reboot", "sleep 60 && ./start.sh"),
    ("30 9 * * *", "python3 dash.py cleanup-build"),
    ("0 10 * * 1-5", "python3 dash.py judge-stale"),
    ("*/10 * * * *", "python3 dash.py gtasks-sync"),  # 연동이 꺼져 있으면 아무것도 안 하고 끝난다
]


def repo_root():
    common = subprocess.run(["git", "rev-parse", "--path-format=absolute", "--git-common-dir"],
                            cwd=os.path.dirname(os.path.abspath(__file__)),
                            capture_output=True, text=True, check=True).stdout.strip()
    return os.path.dirname(common)


def block(root):
    log = os.path.join(root, "logs", "cron.log")
    lines = [f"{when} cd {root} && {cmd} >> {log} 2>&1" for when, cmd in JOBS]
    return "\n".join([BEGIN, *lines, END])


def strip(text):
    """우리 구역을 뺀 나머지 줄"""
    out, inside = [], False
    for line in text.splitlines():
        if line == BEGIN:
            inside = True
        elif line == END:
            inside = False
        elif not inside:
            out.append(line)
    return "\n".join(out).rstrip("\n")


def read_crontab():
    done = subprocess.run(["crontab", "-l"], capture_output=True, text=True)
    return done.stdout if done.returncode == 0 else ""  # 비어 있으면 0 이 아니다


def main(cmd):
    root = repo_root()
    if cmd == "show":
        print(block(root))
        return
    if cmd not in ("install", "uninstall"):
        sys.exit(__doc__)
    os.makedirs(os.path.join(root, "logs"), exist_ok=True)
    rest = strip(read_crontab())
    new = block(root) if cmd == "install" else ""
    text = "\n".join(p for p in (rest, new) if p) + "\n"
    subprocess.run(["crontab", "-"], input=text, text=True, check=True)
    print("crontab work-dashboard 구역 " + ("설치" if new else "제거"))
    if new and os.path.exists(OLD_PLIST):
        print(f"예전 launchd 등록이 남아 있습니다. 내리려면:\n"
              f"  launchctl bootout gui/{os.getuid()} {OLD_PLIST} && mv {OLD_PLIST} ~/.claude/work-dashboard/")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "")

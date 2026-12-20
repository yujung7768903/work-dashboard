#!/usr/bin/env python3
"""이 레포의 주기 작업 설치·제거

  python3 bin/schedule.py install | uninstall | show

맥은 launchd(gui 도메인), 리눅스·WSL 은 crontab 의 이 레포 구역. 작업 목록은 JOBS 가 정본이다.
세 레포(work-manager·work-dashboard·second-brain)가 같은 파일을 쓰고 NAME·LEGACY·JOBS 만 다르다.
"""
import os
import plistlib
import shlex
import subprocess
import sys

NAME = "work-dashboard"
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MAC = sys.platform == "darwin"  # 맥 cron 의 자손은 키체인을 못 읽어 claude 가 실패한다
LOGS = os.path.join(REPO, "logs")
AGENTS = os.path.expanduser("~/Library/LaunchAgents")
BEGIN, END = f"# BEGIN {NAME}", f"# END {NAME}"
PATH = ":".join(os.path.expanduser(d) for d in (  # 맥 pyenv·Homebrew 포함, 없는 경로는 무시됨
    "~/.pyenv/shims", "~/.local/bin", "~/.bun/bin", "/opt/homebrew/bin", "/usr/local/bin", "/usr/bin", "/bin"))
LEGACY = ()  # 구역 밖에서 함께 걷어 낼 예전 등록 줄의 표지

# (이름, 주기, 명령) — 명령은 레포 루트에서 돈다. 주기: {"every": 초} · {"at": "HH:MM", "weekdays": "1-5"} · {"boot": True}
JOBS = [
    ("server", {"boot": True}, "sleep 60 && ./start.sh"),
    ("cleanup-build", {"at": "09:30"}, "python3 dash.py cleanup-build"),
    ("judge-stale", {"at": "10:00", "weekdays": "1-5"}, "python3 dash.py judge-stale"),
    ("gtasks-sync", {"every": 600}, "python3 dash.py gtasks-sync"),
]


def days(spec):
    """'1-5'·'1,3' → [1..5]"""
    out = []
    for part in str(spec).split(","):
        a, _, b = part.partition("-")
        out += range(int(a), int(b or a) + 1)
    return out


def cron_line(name, when, cmd):
    if "boot" in when:
        t = "@reboot"
    elif "every" in when:
        m, rest = divmod(when["every"], 60)
        if rest or not m or (m > 60 and m % 60):
            raise ValueError(f"cron 은 60분 이하의 분 단위나 시간 단위만 된다: {when}")
        t = f"*/{m} * * * *" if m < 60 else "0 * * * *" if m == 60 else f"0 */{m // 60} * * *"
    else:
        h, mi = when["at"].split(":")
        t = f"{int(mi)} {int(h)} * * {when.get('weekdays', '*')}"
    log = shlex.quote(os.path.join(LOGS, f"{name}.log"))
    return f"{t} PATH={shlex.quote(PATH)} && cd {shlex.quote(REPO)} && {cmd} >> {log} 2>&1"


def plist(name, when, cmd):
    log = os.path.join(LOGS, f"{name}.log")
    p = {"Label": f"{NAME}.{name}", "ProgramArguments": ["/bin/sh", "-c", cmd], "WorkingDirectory": REPO,
         "EnvironmentVariables": {"PATH": PATH}, "StandardOutPath": log, "StandardErrorPath": log,
         "AbandonProcessGroup": True}  # 작업이 nohup & 로 띄운 상주 프로세스를 끝날 때 거두지 않음
    if "boot" in when:
        p["RunAtLoad"] = True
    elif "every" in when:
        p["StartInterval"] = when["every"]
    else:
        h, mi = (int(x) for x in when["at"].split(":"))
        wd = when.get("weekdays")
        p["StartCalendarInterval"] = [{"Hour": h, "Minute": mi, "Weekday": d} for d in days(wd)] if wd \
            else {"Hour": h, "Minute": mi}
    return p


def strip(text):
    """우리 구역과 구역 밖 LEGACY 줄을 뺀 나머지"""
    out, inside = [], False
    for line in text.splitlines():
        if line == BEGIN:
            inside = True
        elif line == END:
            inside = False
        elif not inside and not any(m in line for m in LEGACY):
            out.append(line)
    return "\n".join(out).rstrip("\n")


def set_crontab(lines):
    cur = subprocess.run(["crontab", "-l"], capture_output=True, text=True)  # 비어 있으면 0 이 아니다
    block = "\n".join([BEGIN, *lines, END]) if lines else ""
    text = "\n".join(p for p in (strip(cur.stdout if cur.returncode == 0 else ""), block) if p)
    subprocess.run(["crontab", "-"], input=text + "\n", text=True, check=True)


def set_launchd(plists):
    domain = f"gui/{os.getuid()}"
    os.makedirs(AGENTS, exist_ok=True)
    for f in os.listdir(AGENTS):
        if f.startswith(f"{NAME}.") and f.endswith(".plist"):
            subprocess.run(["launchctl", "bootout", f"{domain}/{f[:-6]}"], capture_output=True)
            os.remove(os.path.join(AGENTS, f))
    for p in plists:
        f = os.path.join(AGENTS, f"{p['Label']}.plist")
        with open(f, "wb") as fh:
            plistlib.dump(p, fh)
        subprocess.run(["launchctl", "bootstrap", domain, f], check=True)
        print(f"launchd 등록: {p['Label']}")


def main(cmd):
    if cmd == "show":
        for j in JOBS:
            print(plistlib.dumps(plist(*j)).decode() if MAC else cron_line(*j))
        return
    if cmd not in ("install", "uninstall"):
        sys.exit(__doc__)
    if os.path.isfile(os.path.join(REPO, ".git")):
        sys.exit("워크트리에서는 설치·제거하지 않습니다 — 원본 체크아웃에서 실행하세요")
    jobs = JOBS if cmd == "install" else []
    os.makedirs(LOGS, exist_ok=True)
    set_crontab([] if MAC else [cron_line(*j) for j in jobs])  # 맥도 예전 cron 등록은 걷어 냄
    if MAC:
        set_launchd([plist(*j) for j in jobs])
    print(f"{NAME} 주기 작업 {len(jobs)}건 {'launchd' if MAC else 'cron'}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "")

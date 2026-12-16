#!/usr/bin/env python3
"""work-dashboard 주기 작업 설치·제거 — 맥은 launchd, 그 밖은 cron

  python3 bin/schedule.py install | uninstall | show
"""
import os
import plistlib
import subprocess
import sys

REPO = "work-dashboard"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LOG = os.path.join(ROOT, "logs", "schedule.log")
BEGIN, END = f"# BEGIN {REPO}", f"# END {REPO}"
AGENTS = os.path.expanduser("~/Library/LaunchAgents")
PATH = f"{os.path.expanduser('~/.local/bin')}:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"
MAC = sys.platform == "darwin"  # 맥 cron 의 자손은 키체인을 못 읽어 claude 가 실패한다

# (이름, 주기, 명령) — 명령은 저장소 루트에서 돈다
JOBS = [
    ("server", {"boot": True}, "sleep 60 && ./start.sh"),
    ("cleanup-build", {"at": "09:30"}, "python3 dash.py cleanup-build"),
    ("judge-stale", {"at": "10:00", "weekdays": "1-5"}, "python3 dash.py judge-stale"),
    ("gtasks-sync", {"every": 600}, "python3 dash.py gtasks-sync"),
]


def days(spec):
    """'1-5' · '1,3' → [1, 2, 3, 4, 5]"""
    out = []
    for part in spec.split(","):
        a, _, b = part.partition("-")
        out += range(int(a), int(b or a) + 1)
    return out


def cron_when(when):
    if when.get("boot"):
        return "@reboot"
    if "every" in when:
        minutes, rest = divmod(when["every"], 60)
        if rest or not minutes:
            raise ValueError(f"cron 은 분 단위만 된다: {when}")
        return f"*/{minutes} * * * *" if minutes < 60 else f"0 */{minutes // 60} * * *"
    hour, minute = when["at"].split(":")
    return f"{int(minute)} {int(hour)} * * {when.get('weekdays', '*')}"


def cron_block(root=ROOT, log=LOG):
    lines = [f"{cron_when(w)} cd {root} && {cmd} >> {log} 2>&1" for _, w, cmd in JOBS]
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


def plist(name, when, cmd, root=ROOT, log=LOG):
    job = {
        "Label": f"{REPO}.{name}",
        "ProgramArguments": ["/bin/sh", "-c", cmd],
        "WorkingDirectory": root,
        "EnvironmentVariables": {"PATH": PATH},
        "StandardOutPath": log,
        "StandardErrorPath": log,
        "AbandonProcessGroup": True,
    }
    if when.get("boot"):
        job["RunAtLoad"] = True
    elif "every" in when:
        job["StartInterval"] = when["every"]
    else:
        hour, minute = (int(x) for x in when["at"].split(":"))
        at = {"Hour": hour, "Minute": minute}
        job["StartCalendarInterval"] = (
            [{**at, "Weekday": d} for d in days(when["weekdays"])] if "weekdays" in when else at
        )
    return job


def read_crontab():
    done = subprocess.run(["crontab", "-l"], capture_output=True, text=True)
    return done.stdout if done.returncode == 0 else ""  # 비어 있으면 0 이 아니다


def write_crontab(new):
    rest = strip(read_crontab())
    text = "\n".join(p for p in (rest, new) if p) + "\n"
    subprocess.run(["crontab", "-"], input=text, text=True, check=True)


def mac_remove():
    domain = f"gui/{os.getuid()}"
    for name in os.listdir(AGENTS) if os.path.isdir(AGENTS) else []:
        if name.startswith(REPO + ".") and name.endswith(".plist"):
            subprocess.run(["launchctl", "bootout", f"{domain}/{name[:-6]}"], capture_output=True)
            os.remove(os.path.join(AGENTS, name))


def mac_install():
    os.makedirs(AGENTS, exist_ok=True)
    for name, when, cmd in JOBS:
        path = os.path.join(AGENTS, f"{REPO}.{name}.plist")
        with open(path, "wb") as f:
            plistlib.dump(plist(name, when, cmd), f)
        subprocess.run(["launchctl", "bootstrap", f"gui/{os.getuid()}", path], check=True)
    if BEGIN in read_crontab():
        print(f"crontab 에 예전 {REPO} 구역이 남아 있어 같은 작업이 두 번 돈다 — crontab -e 로 지울 것")


def main(cmd):
    if cmd == "show":
        if MAC:
            for job in JOBS:
                print(plistlib.dumps(plist(*job)).decode())
        else:
            print(cron_block())
        return
    if cmd not in ("install", "uninstall"):
        sys.exit(__doc__)
    if os.path.isfile(os.path.join(ROOT, ".git")):
        sys.exit("워크트리에서는 설치하지 않는다 — 메인 체크아웃에서 실행할 것")
    os.makedirs(os.path.dirname(LOG), exist_ok=True)
    if MAC:
        mac_remove()
        if cmd == "install":
            mac_install()
    else:
        write_crontab(cron_block() if cmd == "install" else "")
    print(f"{REPO} 주기 작업 {'설치' if cmd == 'install' else '제거'} ({'launchd' if MAC else 'cron'})")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "")

"""gh 읽기 조회 — PR·운영 배포 워크플로·커밋 포함 여부. 실패하면 None"""
import json
import os
import re
import subprocess
from functools import lru_cache

TIMEOUT_SEC = 20
PRD_WORKFLOW = re.compile(r"(?<![a-z])(?<!non-)(?<!non_)(prd|prod|production)(?![a-z])(?![-_]like)", re.I)
DEPLOY_WORD = re.compile(r"deploy|배포", re.I)
OTHER_ACCOUNT = re.compile(r"Could not resolve to a Repository|HTTP 40[134]|authentication", re.I)  # 계정을 바꿔 볼 실패
PR_FIELDS = "number,url,state,mergedAt,mergeCommit"
ACCOUNT = re.compile(r"account (\S+)")
CONTAINED = ("ahead", "identical")  # compare base...head 에서 head 가 base 를 품음


def _run(args, token=None):
    """→ (stdout|None, stderr)"""
    env = dict(os.environ, GH_TOKEN=token) if token else None
    try:
        proc = subprocess.run(["gh", *args], capture_output=True, text=True, timeout=TIMEOUT_SEC, env=env)
    except (OSError, subprocess.TimeoutExpired):
        return None, ""
    return (proc.stdout if proc.returncode == 0 else None), proc.stderr


@lru_cache(maxsize=1)
def _tokens():
    """로그인된 계정 토큰들 — 기본 계정이 못 보는 저장소용"""
    status = subprocess.run(["gh", "auth", "status"], capture_output=True, text=True, timeout=TIMEOUT_SEC)
    users = ACCOUNT.findall(status.stdout + status.stderr)
    return tuple(t.strip() for t in (_run(["auth", "token", "--user", u])[0] for u in users) if t and t.strip())


def gh(*args):
    """gh 한 번 → stdout. 저장소를 못 보는 실패면 다른 계정 토큰으로"""
    out, err = _run(args)
    if out is None and OTHER_ACCOUNT.search(err or ""):
        try:
            tokens = _tokens()
        except (OSError, subprocess.TimeoutExpired):
            tokens = ()
        for token in tokens:
            out, _ = _run(args, token)
            if out is not None:
                break
    return out


def _json(*args):
    out = gh(*args)
    try:
        return json.loads(out) if out else None
    except ValueError:
        return None


def pr(slug, number):
    return _json("pr", "view", str(number), "-R", slug, "--json", PR_FIELDS)


def branch_prs(slug, branch):
    return _json("pr", "list", "-R", slug, "--head", branch, "--state", "all", "--json", PR_FIELDS) or []


@lru_cache(maxsize=None)
def prd_workflows(slug):
    """운영 배포 워크플로 후보 ({id, name, path}, …) — active 이고 이름·경로에 prd·prod 가 든 것,
    그중 deploy·배포가 함께 든 것이 있으면 그것만"""
    data = _json("api", f"repos/{slug}/actions/workflows") or {}
    found = [w for w in data.get("workflows") or [] if w.get("state") == "active"
             and PRD_WORKFLOW.search(f"{w.get('name') or ''} {w.get('path') or ''}")]
    deploy = [w for w in found if DEPLOY_WORD.search(f"{w.get('name') or ''} {w.get('path') or ''}")]
    return tuple(deploy or found)


def last_success(slug, workflow_id):
    """워크플로 마지막 성공 실행 {head_sha, created_at}, 없으면 None"""
    data = _json("api", f"repos/{slug}/actions/workflows/{workflow_id}/runs?status=success&per_page=1") or {}
    runs = data.get("workflow_runs") or []
    return runs[0] if runs else None


def contains(slug, head_sha, sha):
    """head_sha 가 sha 를 품는가"""
    out = gh("api", f"repos/{slug}/compare/{sha}...{head_sha}", "--jq", ".status")
    return (out or "").strip() in CONTAINED

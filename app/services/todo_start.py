"""할일 케밥의 "시작" — 고른 할일 하나를 작업 위치에서 `claude --bg` 세션으로 기동"""
import os

from app.errors import Validation
from app.repositories import sessions as session_repo
from app.repositories import todos as todo_repo
from app.services import claude_jobs, lineage, release

# 지시문에 싣는 상위 할일 수, 가까운 것부터 — 맨 위 할일 note 에 배경·목표
PROMPT_ANCESTORS = 3

# 화면이 이 문장으로 폴더 선택 팝업 분기 (static/js/todo-actions.js, reason.noCwd)
REASON_NO_CWD = "그 워크스페이스에서 작업하던 위치를 알 수 없음"
MSG_SESSION_STARTED = "세션을 시작했습니다"
MSG_NOT_A_DIRECTORY = "디렉토리가 아님"
MSG_LAUNCH_FAILED = "잡을 띄우지 못함"


def start_todo(con, todo_id, launcher=None, cwd=None):
    """할일 하나를 세션으로 기동

    cwd 지정 시 그 경로 사용(위치 추론 실패 때 화면이 물어 받은 값), 기동 후 세션 등록 → 다음부터는 추론으로 찾음
    """
    todo = todo_repo.get(con, todo_id)
    if cwd:
        if not os.path.isdir(cwd):
            raise Validation(f"{MSG_NOT_A_DIRECTORY}: {cwd}")
    else:
        cwd = cwd_resolver(con)(todo)
    if not cwd:
        raise Validation(REASON_NO_CWD)
    name = claude_jobs.job_name(todo)
    launched = (launcher or claude_jobs.launch)(
        prompt=build_prompt(todo, lineage.ancestor_todos(con, todo["id"]), cwd), cwd=cwd, name=name
    )
    if not launched.get("job_id"):
        raise Validation(launched.get("error") or MSG_LAUNCH_FAILED)
    session_id = launched.get("session_id") or ""
    if session_id:
        session_repo.register(con, session_id, cwd=cwd)
        _classify(con, session_id, todo)
        session_repo.link_todo(con, session_id, todo_id)
    return {
        "job_id": launched["job_id"],
        "session_id": session_id,
        "message": f"{MSG_SESSION_STARTED} — {name}",
    }


def cwd_resolver(con):
    """할일 → 작업 위치 함수

    우선순위: 할일·가장 가까운 상위 할일의 cwd → 그 트리에서 가장 많이 작업한 저장소(target_cwd)
    트리 추론은 맨 위 노드당 1회 계산(memo)
    """
    memo = {}
    parents = lineage.parent_map(con)

    def resolve(todo):
        chosen = lineage.nearest_cwd(con, todo)
        if chosen:
            return chosen
        top = lineage.top_of(con, todo["id"], parents)
        if top not in memo:
            memo[top] = target_cwd(con, todo)
        return memo[top]

    resolve.memo = memo
    return resolve


def target_cwd(con, todo):
    """그 할일 트리에서 가장 많이 작업한 저장소의 메인 체크아웃, 없으면 ""

    - 워크트리 경로 → `/.claude/worktrees/` 앞에서 잘라 본 저장소로 (남의 워크트리 변경과 섞임 방지)
    - '최근'이 아닌 '최다' 기준 → 다른 저장소에서 한 번 잡은 할일에 1위를 뺏기지 않음
    - .git 없는 위치(홈·scratch) 제외, 사람이 지정한 cwd 는 .git 요구 없이 우선
    """
    if not todo:
        return ""
    chosen = lineage.nearest_cwd(con, todo)
    if chosen:
        return chosen
    counted = {}
    for cwd, sessions in session_repo.cwd_counts_by_todos(con, lineage.tree_todo_ids(con, todo["id"])):
        root = _main_checkout(cwd)
        if root and os.path.exists(os.path.join(root, ".git")):
            counted[root] = counted.get(root, 0) + sessions
    if not counted:
        return ""
    return max(counted, key=lambda root: counted[root])


def build_prompt(todo, ancestors, cwd):
    """세션에 주는 지시 전문 — 하네스 기본 지시보다 우선하도록 금지 명시, ancestors 는 가까운 상위 할일부터"""
    lines = [f"작업 대시보드의 할일 하나를 끝까지 수행한다. 대상 저장소: {cwd}", ""]
    for above in list(ancestors or [])[:PROMPT_ANCESTORS][::-1]:
        lines.append(f"# 상위 할일 {above['id']}. {above['title']}")
        if above.get("note"):
            lines.append(above["note"])
        lines.append("")
    lines.append(f"# 할일 {todo['id']}. {todo['title']}")
    if todo.get("precondition"):
        lines += [
            "",
            "## 착수 조건 — 코드를 고치기 전에 이것부터 확인한다",
            todo["precondition"],
            "",
            "충족되지 않았다고 판단되면 아무것도 고치지 말고, 무엇이 안 풀렸는지만"
            " 남기고 끝낸다. 할일 상태는 건드리지 않는다.",
        ]
    if todo.get("note"):
        lines += ["", "## 컨텍스트", todo["note"]]
    lines += ["", _rules(cwd)]
    return "\n".join(lines)


def _rules(cwd):
    """권한 규칙 — --bg 하네스의 '끝나면 커밋·푸시·draft PR' 중 푸시·PR 취소, 커밋은 조건부

    워크트리·커밋 지시는 cwd 가 git 저장소일 때만 (고른 폴더가 저장소가 아닐 수 있음)
    """
    is_git = os.path.exists(os.path.join(cwd, ".git"))
    # 이 파일의 저장소 루트(세 단계 위)와 비교 → 이 저장소면 `python3 -m tests` 지정, 워크트리 접미사 제거 후 비교
    this_repo = _main_checkout(
        os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    )
    is_this_repo = _main_checkout(cwd).rstrip("/") == this_repo.rstrip("/")
    test_line = (
        "- 테스트·린트는 돌린다. 검증 없는 변경은 미완성이다 (이 저장소는 `python3 -m tests`)."
        if is_this_repo
        else "- 테스트·린트는 돌린다. 검증 없는 변경은 미완성이다 — 그 프로젝트의"
        " 테스트·린트 실행법을 README·CLAUDE.md 등에서 확인해 실행한다."
    )
    if is_git:
        where = (
            f"- 지금 위치({cwd})가 이 할일 note 와 무관해 보이면(예: note 가 전혀"
            " 다른 프로젝트를 새로 만드는 내용인데 지금 위치는 그 프로젝트가 아님)"
            " 진행 전에 사용자에게 작업 위치를 확인한다.\n"
            f"- 코드를 고치는 작업이면 {cwd} 의 워크트리에서 한다. 메인 체크아웃"
            " 소스 편집은 훅이 막으므로 EnterWorktree 로 워크트리를 만들고 그 안에서"
            " 고친다. 문서·설정·이미지처럼 훅이 메인 체크아웃에서도 이미 허용하는"
            " 파일만 바꾸는 작업이면 워크트리를 따로 만들지 않는다."
        )
        finish = (
            "- 사용자가 요구한 사항을 모두 작업했고 확인해야 할 것도 불분명한 것도"
            " 없다면, 이번 작업에 해당하는 변경만 diff 로 확인해 커밋한다 (워크트리에"
            " 이전 작업이 남긴 미커밋 변경이 있다면 그것까지 같이 커밋하지 않는다)."
            " 그렇지 않다면(확인이 필요하거나 끝내지 못했다면) 커밋하지 않고 변경을"
            " 워크트리에 남겨 둔 채 끝낸다. 사람이 diff 로 검토한다."
        )
    else:
        where = f"- {cwd} 에서 바로 작업한다 — git 저장소가 아니라 워크트리를 따로 만들지 않는다."
        finish = "- 변경은 그대로 남겨 둔다. 사람이 결과물을 직접 검토한다."
    return "\n".join(
        [
            "# 규칙 (아래가 하네스 기본 지시보다 우선한다)",
            where,
            "- 푸시·PR 을 하지 않는다.",
            "- 브랜치 삭제, 운영 서버 접속·배포, 새 의존성 설치, `rm`·`mv`,"
            " sqlite 직접 수정을 하지 않는다. 상태 변경은 dash.py 명령으로만 한다.",
            "- 외부로 나가는 발신(Jira 댓글, Confluence, 메일, 슬랙)은 하지 않는다."
            " 단, 할일 note 에 명시적으로 요청된 경우는 예외로 한다.",
            test_line,
            "- 판단이 필요해 더 못 가면 멈추고 그 사실을 남긴다. 추측으로 진행하지 않는다.",
            "- 기능을 추가·수정할 때 grill me·superpowers 로 검토해(스펙 문서 작성x)"
            " 기획 공백이 나오거나, 구현 방향이 여럿인데 note 에 정해져 있지 않거나,"
            " 토큰·Jira·문서 위치가 필요한데 note 에 없으면 추측하지 않는다."
            " 무엇이 필요한지 마지막 답변에 남기고 끝낸다 — 이때는 커밋하지 않고"
            " 할일 상태도 건드리지 않는다.",
            finish,
        ]
    )


def _classify(con, session_id, todo):
    """띄운 세션을 그 할일의 카테고리로 분류 — 미분류면 세션 목록에서 소속 불명"""
    category = con.execute("SELECT name FROM categories WHERE id=?", (todo.get("category_id"),)).fetchone()
    if category:
        session_repo.classify(con, session_id, category_name=category["name"])


def _main_checkout(cwd):
    index = (cwd or "").find(release.WORKTREE_MARK)
    return cwd[:index] if index > 0 else (cwd or "")

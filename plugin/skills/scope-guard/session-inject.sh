#!/usr/bin/env bash
# scope-guard SessionStart 훅: 이 세션이 잡은 작업 대시보드 할일을 범위로 주입한다.
# session_id 는 훅 규약대로 stdin JSON 으로 들어오므로 그대로 넘긴다.
# 할일을 안 잡았거나 다 끝난 세션이면 아무것도 출력하지 않는다.
# ponytail: SessionStart 는 plain stdout 이 컨텍스트로 주입된다는 전제.
set -euo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
exec python3 "$DIR/scope_db.py" hook 2>/dev/null

# 작업 대시보드

[English](../../README.md) · **한국어** · [日本語](../ja-JP/README.md) · [中文](../zh-CN/README.md)

Claude Code 와 함께 일하는 사람을 위한 로컬 작업 관리 도구. 사람은 브라우저로,
Claude 는 CLI 로 다루고, 둘이 같은 sqlite 파일을 읽고 쓴다. 프레임워크도, 번들러도,
`pip install` 도 없다.

작업은 할일의 숲이다. 상위가 없는 할일이 그 트리의 맨 위이고, 배경·목적·목표는 맨 위
할일의 note 에 둔다. 할일에서 나온 파생 요청·결정·확인은 그 할일의 단계로 아래에 붙는다.
Claude Code 세션은 훅이 등록하고, 할일(단계) 연결은 매니저가 한다.
워크스페이스와 보드는 없어졌다(2026-11-18) — 아래 절에 '워크스페이스'가 남아 있으면 '트리의
맨 위 할일'로 읽는다.

> [!NOTE]
> 1인용이고 인증이 없으며 외부 서비스를 쓰지 않는다. 전부 내 PC 의 sqlite 파일 하나에
> 들어 있다.

![워크스페이스마다 할일을 담고 있는 보드](../screenshots/board-ko.png)

할일 하나가 그 일을 하고 있는 세션과 워크트리를 거느린다. 훅이 프롬프트를 보낼 때
`working`, 멈출 때 `idle` 로 표시하므로, 나를 기다리는 세션이 아직 돌고 있는 세션처럼
보이지 않는다.

![워크스페이스별로 묶인 워크트리 하위 탭](../screenshots/worktrees-ko.png)

워크트리 하위 탭은 각 브랜치가 얼마나 벌어졌는지와 그 세션이 무엇을 하던 중이었는지를
보여주고, 케밥 메뉴에서 병합하거나 개발 서버를 띄운다.

![한도 창과 토큰 추이를 보여주는 사용량 화면](../screenshots/usage-ko.png)

사용량 화면은 로컬 Claude Code 로그를 읽어 한도 창과 일별 토큰·비용 추이를 그린다.

## 배경·동기화

![현재 첫 화면 — 사용량 한도와 다음 할일·돌고 있는 세션 (할일·세션 내용은 가림)](../screenshots/home-2026-12-ko.png)

배경

- Claude Code 세션을 여러 개 돌리면 어느 세션이 무슨 일을 하는지 놓침 → 할일 트리에 세션·워크트리를 붙여 한 화면에서 봄
- 할일·결정·진행 상황을 사람(브라우저)과 Claude(CLI)가 같은 sqlite 파일로 공유
- 매니저([work-manager](https://github.com/yujung7768903/work-manager))가 세션을 할일에 연결하고 결정 대기·확인 대기를 이 화면에 띄움

동기화

- 매일 GitHub 에 push — work-manager 레포의 일일 동기화(`sync/daily_sync.py`)가 이 레포도 함께 처리
- 원격이 로컬의 조상일 때만 push, 갈라지면 멈추고 알림 (force push 없음)
- `dash.py merge` 는 병합 직후에도 바로 push
- 설치(리눅스·WSL cron, 맥 launchd): work-manager 레포에서 `python3 sync/install.py install`
- 다른 PC(맥 포함): 이 레포를 클론해 `./setup.sh`(훅 등록)·`./start.sh`(서버) 뒤 위 동기화를 설치
- `dashboard.db` 는 git 에 올라가지 않음 → 할일 데이터는 PC 마다 따로

## 기능

- **보드** — 워크스페이스가 할일을 담는다.
  할일마다 우선순위 숫자를 둘 수 있고(클수록 높음, 열린 할일 중 최고와 함께 `3/10` 으로 표시),
  워크스페이스는 열린 할일의 최고 우선순위 → 열린 할일 수 순으로 선다. 워크스페이스 안 순서는 드래그로 재정렬한다.
- **세션 실시간 추적** — 훅이 Claude Code 세션을 등록하고 워크스페이스 컨텍스트를
  주입하며, 작업하는 동안 보드를 계속 맞춰 놓는다.
- **워크트리 관리** — 각 git 워크트리의 상태와 커밋을 보고, 그 워크트리의 개발 서버를
  보드에서 바로 실행·재실행·중지한다.
- **병합 한 커맨드** — 상태 확인 → 대상 브랜치 들이기 → 테스트 → 병합 → 할일·서버·
  브랜치 해제를 그 순서로 한다.
- **매니저 화면** — 손대지 않아도 도는 것(crontab·매니저 주기 점검·SRE 체크)의 다음 실행·마지막 결과,
  세션이 맡고 있는 할일, 사용자 결정 대기를 보기 전용으로 모아 본다. 매니저 레포가 `~/work/manager` 가
  아니면 `WORK_DASHBOARD_MANAGER_HOME` 을 준다.
- **사용량 화면** — 로컬 Claude Code 로그에서 읽은 한도 창과 일별 토큰·비용 추이.
- **상태줄** — 지금 잡은 할일, 워크트리, 서버 포트를 Claude Code 상태줄에 그린다.
- **화면 언어 4종** — 영어(기본) · 한국어 · 일본어 · 중국어. 지구본 아이콘에서 바꾼다.
  서버가 만들어 내려주는 문구도 고른 언어를 따른다.
- **밝게·어둡게** — 해·달 아이콘에서 기기 설정 / 밝게 / 어둡게를 고른다. 계정이 아니라
  브라우저마다 남는다.

## 요구사항

| | |
| --- | --- |
| 필수 | Python 3.9+ (표준 라이브러리만), Git, 최신 브라우저 |
| 선택 | Claude Code — 세션 추적·상태줄에 필요 |
| 선택 | Node.js — 테스트 중 일부 화면 검증이 `node` 로 돈다 |
| 선택 | `PATH` 의 `markdownlint-cli2` — 마크다운 린트 훅이 쓴다 |

## 빠른 시작

```bash
git clone https://github.com/yujung7768903/work-dashboard.git
cd work-dashboard
./setup.sh
./start.sh
```

`http://127.0.0.1:9080` 을 연다. DB 는 최초 연결 때 만들어지므로 마이그레이션 단계가
없다.

`setup.sh` 는 한 번만 돌리면 되는 유일한 단계다. [훅](#훅)을 `~/.claude/settings.json`
에 여덟 항목으로, 절대 경로로 등록한다. 두 번째 실행은 바뀐 것이 없다고만 찍고,
체크아웃을 옮긴 뒤에는 항목을 하나 더 붙이는 대신 경로를 고쳐 쓴다. 직접 넣어둔 훅은
건드리지 않고, 이전 파일은 `settings.json.bak` 으로 남긴다.

그다음 Claude Code 세션을 연다. 워크스페이스가 아직 없으면 그 세션에 초기 설정
절차가 주입된다 — `~/.claude/projects` 의 최근 기록을 세션당 한 줄로 요약해 읽고,
묶어서 워크스페이스와 할일을 제안한 뒤 사용자가 고친 것만 DB 에 쓴다. 아무 말이나
보내면 시작된다 — 훅이 첫 프롬프트에 절차를 주입하므로 세팅해달라고 할 필요는 없다.
쓰지 않을 거면 `python3 dash.py onboard --skip` 으로 다시 뜨지 않게 한다.

### 크론 등록 — `track`

`crontab -e` 로 아래 줄을 넣는다. 넣지 않으면 매니저가 점검할 때만 돌아, 매니저가 꺼져 있는 동안 끝난 할일이
열린 채 남고 죽은 세션이 작업 중으로 보이며 planner 알림이 밀린다.

```cron
*/5 * * * * PATH=$HOME/.local/bin:/usr/local/bin:/usr/bin:/bin /usr/bin/python3 /absolute/path/work-dashboard/dash.py track >> /absolute/path/work-dashboard/logs/track.log 2>&1
```

`PATH` 에 `claude` 명령이 있는 폴더(`which claude`)를 넣는다. 크론은 셸 설정을 읽지 않는다.
로그 폴더는 `mkdir -p logs` 로 한 번 만든다. 앞 실행이 안 끝났으면 건너뛴다.

## 명령

| 명령 | 언제 | 하는 일 |
| --- | --- | --- |
| `./setup.sh` | 설치할 때 한 번 | 훅 여덟 개를 `~/.claude/settings.json` 에 등록 |
| `./start.sh` | 매번 | 서버를 띄우고 pid 와 로그 경로를 출력 |
| `./restart.sh` | 매번 | 이 디렉토리에서 띄운 서버를 다시 시작 |
| `./stop.sh` | 매번 | 이 디렉토리에서 띄운 서버를 중지 |
| `python3 server.py` | `start.sh` 대신 | 포그라운드로 실행 |

```bash
./start.sh --port 9081     # 다른 포트. 예를 들어 워크트리용
./start.sh --lan           # 폰·아이패드에서도 열리게
./stop.sh --port 9081      # 그중 그 포트로 뜬 것만
```

`start.sh` 는 인자를 `server.py` 로 그대로 넘기고 pid 와 로그 경로를 출력한다. 로그는
하루 한 파일(`logs/YYYY-MM-DD.log`)이고, 7일 넘게 손대지 않은 파일은 다음 실행 때
지운다.

`stop.sh` 와 `restart.sh` 는 이 디렉토리를 작업 위치로 쓰는 서버만 건드린다. 워크트리
서버와 메인 체크아웃 서버가 서로를 죽이지 않는다. 한 디렉토리에 서버가 여럿이면
`--port` 로 대상을 좁힌다.

`--lan` 은 `start.sh` 가 스스로 읽는 유일한 플래그다. `0.0.0.0` 에 바인딩하고, 다른
기기에 그대로 붙여넣을 수 있는 주소(`http://192.168.x.x:9080`)로 바꿔 찍는다 —
`server.py` 가 되돌려 찍는 `0.0.0.0` 이 아니라.

> [!WARNING]
> `--lan` 을 주면 같은 네트워크의 누구나 대시보드를 열 수 있다. 인증은 없다. 예외는
> 세션 탭의 입력칸 하나다 — 도구가 달린 에이전트에 프롬프트를 넣는 힘이 있어 이 PC 에서
> 온 요청만 받는다.

9080 은 메인 체크아웃 자리다. 늘 같은 주소여야 하기 때문이고, 워크트리는 9081 부터
쓴다. 워크트리 안에서 뜬 `server.py` 는 `--port 9080` 을 거절한다.

## 웹 화면

| 탭 | 내용 |
| --- | --- |
| 보드 | 전체 트리, 다음에 할 일, 돌고 있는 세션(2초 폴링) |
| 트리 | 워크스페이스마다 깊이 제한 없는 할일 트리 — 목록·맵 두 보기 |
| 워크스페이스 | 워크스페이스 생성과 배경·목적·목표·고려사항 편집 |
| 설정 | 라벨 |
| 사용량 | 한도 창과 토큰·비용 추이 |

보드에는 하위 탭이 둘 있다 — **할일**과 **워크트리**. 할일 하위 탭은 두 뷰를 오간다 —
워크스페이스별(워크스페이스마다 카드 하나)과 상태별. 상태별은 같은 할일을 할일 줄과 같은
상태 넷(대기·진행중·검토 대기·완료) 컬럼으로 세운다. 거기서는 할일 하나가 카드 하나이고,
할일 번호와 어느 워크스페이스의 할일인지가 제목 위 작은 줄로 얹힌다. 카드 높이는 전부 같고, 두 줄을
넘는 제목은 말줄임으로 끊는다. 카드는 그 할일을 잡은 세션이 마지막으로 돌던 순서(최신순)로
서고, 세션이 한 번도 잡지 않은 할일은 아래로 모인다. 워크트리 하위 탭에서는 각 줄의
케밥 메뉴(⋮)로 그 워크트리를 적용(병합)·삭제하고, 서버를 실행·재실행·중지한다. 이 탭은
워크스페이스별·프로젝트별로 묶어 볼 수 있고, 프로젝트별 보기는 어느 워크스페이스에도
안 걸린 워크트리까지 보여준다. 카드는 1열·2열로 배치할 수 있고(상태별은 컬럼 넷 고정),
좌측 레일은 아이콘만 남게 접힌다.

트리 탭은 워크스페이스 하나를 트리 하나로 그린다(워크스페이스 없는 할일은 '미분류' 트리 하나).
할일과 *맥락*(할일은 아니지만 배경이 되는 묶음)이 `edges` 에 담긴 관계로 서로 매달린다 —
**상위**(왜 생겼나: 계기·목적·배경, 상위 결과물에서 나온 일이면 에러 수정·고도화·확인·짝(HK↔KT), 여러 개 가능), **선행**(무엇을 먼저 끝내야 하나),
**근거**(Jira 이슈·Confluence 페이지·PR. 제목·note 에서 자동으로 뽑아 잇는다), **관련**.
세션은 **수행**으로 붙는다. 연결마다 기준과 근거 문장이 남고 확정·제안 중 하나다. 제안은 점선과
확인·거절 버튼으로 보이고, 위쪽 '제안' 버튼이 전부 모아 보여 준다. 상위·선행이 순환이 되는
연결은 저장할 때 거부한다.

**목록**은 트리 1개가 1행(진행률·상태별 개수)이고 줄마다 깊이 제한 없이 펼친다. 상위가 둘인
할일은 두 상위 밑에 다 보이고 '다른 상위 N개' 로 표시되며, 진행률은 상위마다 센다. 행을 누르면
오른쪽 패널에 그 트리가 맵으로 열리고, 목록과 패널 사이 경계를 끌어 패널 폭을 정한다. **맵**은
진행 중인 트리 전부를 이동·확대되는 한 판에 그린다 — 카드는 주 상위 밑에 한 번만 놓고, 다른
상위는 곡선을, 선행은 점선 화살표를 더 긋는다. 색이 상태다 — 진행 중은 액센트 파랑,
확인 대기(작업은 끝났고 사람 확인만 남음)는 호박색, 할 일은 중립, 완료는 옅은 회색이고,
연결된 세션이 답·권한을 기다리면 카드에 빨간 테두리가 붙는다. 카드에서 상태를 바꾸고
하위 할일을 추가하며, 확인 대기 카드는 완료 처리 버튼으로 바로 닫는다. 트리 완료는 저장하지
않고 그 트리의 할일이 전부 done 인지로 계산한다.

할일 오른쪽에는 **결과물** 카드가 붙는다 — 그 할일을 맡은 세션이 만들거나 고친 것이다. 세션이
만들거나 고친 Confluence 페이지, 만들거나 고치거나 댓글 단 Jira 이슈, 만든 PR, 발행한 아티팩트,
완료 보고(`manager.py 퇴근-보조 --open`·`ask --open`)에 산출물로 남긴 사이트·파일, 코드 레포 밖에
새로 만든 파일(`~/.claude`·`/tmp`·숨김 폴더는 뺀다)이다. 읽기만 한 문서는 결과가 아니다 —
세션 transcript 의 성공한 쓰기 호출에서만 뽑고, 이미 근거로 올라 있는 문서면 같은 노드에 결과
관계만 더한다. 카드 왼쪽 위 배지(혼자 서는 카드의 상태 칩과 같은 자리)에 종류 로고가 있고(인라인
SVG, 외부 파비콘을 불러오지 않는다), 누르면 새 탭으로 열거나 파일이면 담긴 폴더를 탐색기로 연다.
폴더 열기는 결과물로 등록된 파일 노드 id 만 받고 경로는 받지 않는다. 결과는 그 세션이 그때 맡던
할일에 붙고, 넷을 넘으면 최근 셋과 'N개 더' 카드로 접는다. 할일을 안 맡은 세션의 결과는 관계로만
남고 트리에는 자리가 없다.

할일 줄과 세션 줄은 같은 팝업을 열고, 팝업은 탭 세 개다.

| 팝업 탭 | 내용 |
| --- | --- |
| 개요 | 제목, History, 착수 조건, 컨텍스트 노트 전문 |
| 세션 | 세션 id·위치·최근 대화 10건, 워크스페이스 지정, 그리고 돌고 있는 Claude 세션에 문장을 보내는 입력칸. Claude 가 선택창을 띄워 기다리는 동안은 선택지가 버튼으로 보이고, 누르면 입력칸이 채워지고 보내기로 답한다. 끝난 세션은 `--resume` 으로 다시 띄운다 |
| 워크트리 | 그 할일이 썼던 워크트리 — 상태·History·커밋 |

## CLI

`dash.py` 는 Claude Code 가 쓰는 진입점이다. 모든 명령이 웹과 같은 DB 를 보므로 한쪽의
변경은 다른 쪽에서 새로고침하면 보인다.

### 보드

```bash
python3 dash.py task add --title "..." --detail "..."   # 할일인지·어디로 갈지 판정해 등록
python3 dash.py task list                            # 전체 트리
python3 dash.py task show [<할일id>]                    # 할일 전문. id 생략하면 이 세션이 잡은 할일
python3 dash.py task update <할일id> [--title] [--note] [--precondition] [--priority] [--parent <상위할일id|none>]
python3 dash.py task link <할일id> [--takeover] [--status done] [--past]
python3 dash.py task add --title "..." [--source teams --ref URL] [--due YYYY-MM-DD] [--unattended] [--ask decision|action]   # 출처를 남겨 등록, --ask 면 할일 대신 질문으로
python3 dash.py task done <todo-id> "..." [--open URL] [--by-user "..."]   # 끝냈다고 보고, 사용자 확인 대기 (--by-user 는 사용자 말이 곧 확인)
python3 dash.py task <answer|confirm|reopen|invalid> <todo-id> "..."   # 열린 질문·완료 보고에 대한 사용자 답
python3 dash.py task unblock <todo-id> "..."   # 외부 조건 대기를 풂 (거는 것은 --prereq '<조건>')
python3 dash.py task <propose|approve|reject> <todo-id> ["..."]   # 착수 전 수행 방식과 승인·반려
python3 dash.py link <상위|선행|근거|관련> <앞> <뒤> [--basis 계기|목적|배경] [--evidence ...] [--proposed]
python3 dash.py edges <노드>                          # 12 · ctx:3 · session:<id> · jira:PFD-1
python3 dash.py edge <confirm|reject|rm> <연결id>
python3 dash.py add-context <제목> [--note ...]
python3 dash.py collect-results [--session ID] [--dry-run] [--verbose]   # transcript 에서 세션 결과물 다시 뽑기(백필)
```

`task update --parent` 는 예전 상위 열(같은 워크스페이스만)을 그대로 쓰고 그래프에 같이 적는다. `link` 는
워크스페이스를 넘어서도 어떤 관계든 잇는다 — 상위는 앞이 상위·뒤가 하위, 선행은 앞을 먼저 끝내야
뒤를 한다. 상위 할일(`task update --parent`)은 같은 워크스페이스의 할일이어야 하고, 자기 자신이나 자기 하위를 상위로 둘 수
없다. `--parent` 를 주면 워크스페이스는 상위 할일의 것을 따른다. 다른 워크스페이스로 옮기면
하위 할일이 따라가고, 할일을 지우면 그 하위는 한 단계 위로 올라간다. `review` 는 작업은
끝났고 확인만 남은 상태다 — 열린 할일로 남지만 `next` 후보에서는 빠진다.

### 세션

```bash
python3 dash.py sessions                             # 돌고 있는 세션
```

`task link` 는 이 세션이 그 할일에 착수했다는 선언이고, 할일을 `doing` 으로 올린다.
실제로 하고 있는 것 하나만 연결한다 — `merge` 는 세션에 연결된 할일을 전부 닫으므로,
나중에 하려고 만들어 둔 후속 할일은 착수하는 세션이 연결할 때까지 연결하지 않는다.
`--past` 는 끝난 히스토리 세션을 연결하며 상태는 건드리지 않는다.

세션 인자는 생략할 수 있다. 생략하면 Claude Code 가 세션이 띄운 모든 프로세스에 넣어
주는 `CLAUDE_CODE_SESSION_ID` 로 자기 세션을 찾는다.

### 워크트리와 병합

```bash
python3 dash.py merge                        # 확인 → 대상 들이기 → 테스트 → 병합 → 해제
python3 dash.py merge --message "제목"        # 병합 커밋 제목
python3 dash.py merge --test "npm test"      # tests/__main__.py 가 없는 저장소
python3 dash.py merge --no-test
python3 dash.py finish [--worktree PATH]     # 해제만 — 할일 done + 서버 종료
python3 dash.py statusline <세션> [--cwd PATH]
```

`merge` 는 대상 브랜치를 워크트리에 들인 뒤에 테스트를 돌린다. 테스트한 트리가 곧
병합될 트리다. 테스트하는 사이 다른 세션이 대상 브랜치에 병합하면 다시 들여 다시
테스트한다(최대 3번). 워크트리에서 충돌로 멈추면 파일을 해결하고 `git add` 한 뒤 같은
명령을 다시 실행하면 이어받는다. 메인 체크아웃은 모든 세션이 같이 쓰므로 병합 중
상태로 남기지 않는다 — 마지막 병합이 그래도 충돌하면 `git merge --abort` 로 되돌리고
멈추며, 같은 명령을 다시 실행하면 바뀐 대상 브랜치를 들인다. 병합 뒤 대상 브랜치를 `origin` 에
push 한다(실패해도 병합은 그대로, `logs/push-failures.log` 에 남는다). 워크트리는 지우지 않는다 — `ExitWorktree` 몫이다.

### 초기 설정·언어

```bash
python3 dash.py onboard [--skip]             # 초기 설정이 필요한 상태인지
python3 dash.py scan-history --days 7        # 지난 세션당 한 줄 요약
python3 dash.py language [en|ko|ja|zh]       # 인자가 없으면 현재 값
python3 dash.py usage                        # 한도 사용률과 토큰 추이
```

## Claude Code 연동

### 세션 컨텍스트

훅은 세션마다 `<work-dashboard state="...">` 블록을 **하나만** 주입한다. 어떤 것이
들어가는지는 보드 상태에 달렸다.

| 상태 | 조건 | 주입 내용 |
| --- | --- | --- |
| `classified` | 브랜치의 Jira ID 로 매칭된 워크스페이스가 있음 | 배경·목적·목표·고려사항, 할일 목록, 범위 준수 지침 |
| `onboarding` | 워크스페이스가 하나도 없고 사용자가 거절한 적도 없음 | 초기 설정 절차 |
| `unclassified` | 그 외 | 현재 위치·브랜치, 진행 중 워크스페이스, 분류 절차 |
| `released` | 이 세션이 잡은 할일이 전부 `done` | 새 요청은 끝난 할일에 얹지 말고 새 할일로 받으라는 지시 |

세션은 분류도 할일 등록도 하지 않는다 — 할일 연결은 매니저가 한다.

### 훅

모든 훅은 어떤 실패에서도 조용히 `exit 0` 으로 끝난다. 대시보드 문제로 세션이 안
열리거나 파일을 못 고치게 되는 일은 없어야 한다. `exit 2` 는 막는 것이 목적일 때만
쓴다.

| 훅 | 이벤트 | 하는 일 |
| --- | --- | --- |
| `hooks/dash_hook.py` | `SessionStart`, `UserPromptSubmit`, `Stop`, `SessionEnd` | 세션 등록·상태 추적과 위 컨텍스트 블록 주입. `Stop`·`SessionEnd` 에서 transcript 에 새로 붙은 꼬리를 읽어 결과물을 모은다 |
| `hooks/worktree_serve.py` | `Stop` | 고친 워크트리에 서비스 중인 서버가 없으면 막고 빈 포트(9081–9139)를 건네준다 |
| `hooks/worktree_guard.py` | `PreToolUse` (`Write`·`Edit`·`NotebookEdit`) | `~/work/` 메인 체크아웃의 소스 편집을 막는다. `ALLOW_MAIN_CHECKOUT=1` 로 우회 |
| `hooks/commit_scope_guard.py` | `PreToolUse` (`Bash`) | pathspec 없는 `git add -A`·`git commit -a` 를 막는다. `ALLOW_BROAD_COMMIT=1` 로 우회 |
| `hooks/md_lint.py` | `PostToolUse` (`Write`·`Edit`·`NotebookEdit`) | 이 저장소에 저장된 `.md` 를 `markdownlint-cli2` 로 검사 |
| `hooks/stale_base.py` | `UserPromptSubmit` | 브랜치가 upstream 또는 기준 브랜치보다 뒤처졌으면 세션당 한 번 경고 |

`worktree_serve.py` 는 이 저장소의 `.claude/settings.json` 에 이미 등록돼 있어 새로
clone 해도 따로 할 일이 없다. 나머지 다섯은 `./setup.sh` 가 `~/.claude/settings.json`
에 절대 경로로 등록한다. 경로는 워크트리가 아니라 메인 체크아웃을 가리켜야 한다 —
워크트리는 병합 뒤 지워진다. 손으로 넣으면 이런 모양이다.

```json
{
  "hooks": [
    {
      "type": "command",
      "command": "python3 /절대경로/work-dashboard/hooks/dash_hook.py SessionStart",
      "timeout": 2
    }
  ]
}
```

`dash_hook.py` 는 이벤트 이름을 유일한 인자로 받으므로, 마지막 인자만 바꿔 이벤트마다
하나씩 추가한다.

### 상태줄

`~/.claude/statusline-command.js` 가 `dash.py statusline <세션> --cwd <경로>` 를 부르고
그 출력을 사용률 막대 아래 둘째 줄에 그린다.

```text
Context ████░░░░░░ 42% │ Usage ███░░░░░░░ 30% │ Weekly ██████░░░░ 55%
[doing | tab-underline | :9092] 보드에 할일·워크트리 탭 분리하고 워크트리 뷰 추가
```

대괄호 안은 항상 **상태 | 워크트리 | 포트** 순서이고, 없는 칸은 구분자까지 같이 빠진다.
셋 다 없으면 대괄호 자체가 없다.

### 할일 시작

할일 메뉴의 **시작** 은 그 할일을 백그라운드 `claude` 잡으로 띄운다. 작업 위치는 그 할일
트리에서 가장 많이 작업한 저장소로 정한다. 정할 수 없으면 폴더 선택 팝업으로 한 번 묻고,
거기서 띄운 세션이 기록되므로 다음부터는 묻지 않는다.

### 착수 조건 확인

`#id` 줄은 그 할일 상태로 판정하고, `확인:` 명령은 상세 팝업의 `확인` 버튼으로만
돈다 — `POST /api/precondition-check` 는 `{todo_id, index}` 만 받고 무엇을 돌릴지는
저장된 조건 문장에서 서버가 다시 읽는다.

### 팝업에서 세션에 말 걸기

세션 탭의 입력칸은 `POST /api/session-message` 에 `{session_id, text}` 를 보낸다. 살아
있는 세션은 자기 유닉스 소켓(`cc-socks/<pid>.sock`, Claude Code 의 세션 간 SendMessage 가
쓰는 것과 같은 길)으로 문장을 받는다. pid 는 매번 `claude agents --json` 으로 찾고 저장하지
않는다 — 데몬의 spare 프로세스는 처음 등록될 때와 다른 세션을 맡을 수 있다. AskUserQuestion
선택창이 열려 있으면 `now` 우선순위로 보내 선택창이 Esc 처럼 닫히고 그 문장이 다음 입력이
되고, 아니면 지금 하는 일 뒤에 줄을 선다. 끝난 세션은 `claude --bg --resume <session_id>
"<text>"` 로 다시 띄운다. 받는 세션은 이 문장을 다른 세션이 보낸 메시지로 취급해서
커밋·푸시처럼 되돌리기 힘든 작업은 한 번 되묻는다.

### 팝업에서 결정에 답하기

매니저가 들고 있는 결정은 그 결정을 올린 세션이 지금 잡은 할일의 개요 탭 제목 아래에 뜬다 —
선택지 버튼(키·라벨·설명·추천 표시)과 의견 입력칸. 세션이 잡은 할일이 없는 결정은 매니저 탭
결정 팝업의 '답하기'에서 답한다. 선택지는 누르면 고르기만 하고, '답 보내기'가
`POST /api/decision-answer` 에 `{id, choice, feedback}` 를 보낸다. 서버는 `manager.py answer-ui`
를 셸 없이 리스트 인자로 뒤에서 돌리고 바로 돌아온다 — 끝난 세션을 되살려 도착을 확인하면 최대
90초 걸린다. 팝업은 `GET /api/decisions/<id>` 를 폴링해 매니저의 `answer_state` 를 사람 말로
보인다(전달됨·매니저에게 넘김·전달 확인 못 함·원 세션 없음). 세션 입력처럼 이 PC 에서 온 요청만
받는다. 이미 답한 결정은 아래에 접혀 남고 다시 답할 수 있다.

### 팝업에서 권한 요청에 답하기

할일을 지금 잡은 세션이 권한 창에 멈춰 있으면 개요 탭 결정 위에 뜬다 — 도구, 명령 전문(세션
transcript 에서 읽는다. 매니저 미리보기는 비밀값을 가리고 200자에서 자른 것이다), 대상 경로, 작업
위치, 기다린 시간. 매니저 `permission_gate` 훅이 기다리는 요청(매니저 `state/perm/` 의 요청 파일,
최대 9분)이면 '허용'·'거부'를 고르고 '답 보내기'로 보낸다. `POST /api/permission-answer` 가
`manager.py perm-answer <id> yes|no` 를 리스트 인자로 부른다. 세션·요청 시각·(허용이면) 도구 호출
id 가 팝업이 보인 것과 같을 때만 넘긴다 — 요청 id 는 4자리라 다시 쓰인다. 보인 명령을 요청과
맞추지 못하면 거부만 고를 수 있다. 훅이 이미 세션 터미널 프롬프트로 넘긴 요청은 거기서 답할
`claude attach <id>` 명령을, 꺼진 세션은 권한 창도 없어졌다는 것을 보인다. 이 PC 에서 온 요청만
받고 자동 허용은 없다.

### 세션 이름은 할일 제목을 따라간다

할일에 연결된 세션은 할일 **시작** 잡이 뜰 때 받는 것과 같은 `#<id> | <제목>` 이름을 갖는다.
할일을 연결할 때(`task link`, 웹에서 세션을 워크스페이스로 분류할 때)와 제목을 고칠 때(팝업,
`task update`, 자동 생성 제목을 요약이 갈아 끼울 때) 그 할일을 잡은 세션 전부의 이름을 다시
붙인다. 백그라운드 잡은 `state.json` 으로, 살아 있는 대화형 세션은 메시지와 같은 유닉스 소켓에
`{"type":"control","action":"rename"}` 을 보내서 — 세션 안에서 `/rename` 한 것과 같다.
할일이 끝나면 `#<id>(완료) | <제목>` 이 되고 다시 열면 표시가 빠진다. 그 할일이 마지막 연결인 세션만
바꾼다. 다른 프로세스가 끝낸 할일은 `dash.py track` 이 5분 안에 맞춘다. 이미 끝난 세션은 다시 열려 할일을
연결할 때까지 예전 이름으로 남는다.

## 설정

| 항목 | 위치 |
| --- | --- |
| DB | `~/.claude/work-dashboard/dash.db`. `WORK_DASHBOARD_DB` 로 덮어쓴다 |
| 호스트·포트 | `server.py --host` / `--port` (기본 `127.0.0.1:9080`) |
| 화면 언어 | 지구본 아이콘 또는 `dash.py language`. `meta.language` 에 저장 |
| 화면 취향 | 밝기·보드 열 수·레일 접힘 — 브라우저의 `localStorage` 에 저장 |
| 화면 문구 | `static/lang/{en,ko,ja,zh}.json`. 키가 서로 같고 영어가 폴백 |
| 디자인 토큰 | `static/css/app.css` 의 `:root` — 간격·글자·둥글기의 유일한 출처 |
| 마크다운 규칙 | `.markdownlint.json` |

## 데이터 모델

sqlite 를 웹 서버·CLI·훅이 직접 연다. 중재하는 프로세스는 없다. `connect()` 가 스키마를
만들고 외래키와 WAL 을 켠다. `*_at` 컬럼은
전부 ISO 8601 UTC 텍스트다.

| 테이블 | 역할 |
| --- | --- |
| `workspaces` | 브랜치·Jira 단위 작업. 배경·목적·목표·고려사항을 보관 |
| `todos` | 할일. 워크스페이스에 속하거나 어디에도 속하지 않을 수 있다. `parent_id` 는 같은 워크스페이스의 상위 할일(NULL 이면 워크스페이스 바로 아래). |
| `labels`, `todo_labels` | 라벨은 할일의 성격이라 한 할일에 여럿 붙는다 |
| `sessions` | Claude Code 세션. 훅이 등록·갱신한다 |
| `session_todos` | 세션이 잡은 할일. 세션의 워크스페이스는 여기서 파생한다 |
| `worktrees` | 워크트리 이력. 병합·삭제로 디렉토리가 사라져도 남는다 |
| `transcript_scans` | 결과물 수집이 transcript(서브에이전트 포함)를 어디까지 읽었는지. 훅이 새 꼬리만 읽게 한다 |
| `usage_samples` | 사용량 화면이 쓰는 한도·토큰 샘플 |
| `meta` | 단일 설정과 내부 플래그 |

## 프로젝트 구조

```text
work-dashboard/
├── dash.py               # CLI 진입점 — 파싱·위임·출력만
├── server.py             # HTTP 진입점 (http.server, 프레임워크 없음)
├── setup.sh              # 훅을 ~/.claude/settings.json 에 등록
├── start.sh              # 백그라운드 실행, 날짜별 로그, 7일치 정리
├── stop.sh · restart.sh  # 이 디렉토리의 서버만 다룬다
├── serving.sh            # 서버 탐지·종료 공용 함수
├── app/
│   ├── constants.py      # 매직넘버는 전부 여기로
│   ├── db.py             # 연결·스키마·트랜잭션
│   ├── repositories/     # 엔티티별 저장·조회와 정합성 규칙
│   ├── sessions/         # Claude 세션 띄우기·메시지·이름·대화·결과물
│   ├── linking/          # 요청·세션을 할일에 잇기
│   ├── tree/             # 할일 계보와 트리 조립
│   ├── worktree/         # 워크트리·서버·병합·해제
│   ├── manager/          # 매니저 탭과 화면에서 답하기
│   ├── tasks/            # task 명령·시작·착수 조건
│   ├── ranking/          # 대기열·후보·다음 할 일
│   ├── tracking/         # 끝난 할일 닫기, 방치된 할일 정리
│   └── planner/          # 할일 하나를 총괄하는 세션
├── hooks/                # Claude Code 훅
├── static/               # ES 모듈 프론트엔드 (번들러 없음)
│   ├── index.html        # 단일 페이지. 문구 대신 data-i18n 키만 갖는다
│   ├── lang/             # en · ko · ja · zh, 키 집합이 같다
│   ├── css/              # app.css 가 토큰을 정의하고 usage.css 는 참조만
│   └── js/               # boot·i18n·theme·layout·board·workspace·sessions·usage
├── tests/                # python3 -m tests
└── docs/superpowers/     # 설계 문서와 계획
```

## 테스트

```bash
python3 -m tests
```

리포지토리·서비스·CLI·훅을 덮고, 네 언어 파일의 키와 자리표시자가 일치하는지 보며,
CSS 의 간격·글자가 생 px 이 아니라 디자인 토큰을 쓰는지 강제한다. 화면 동작 검증은
`node` 로 돌고 같은 이름의 파이썬 테스트가 부른다. `start.sh` 같은 스크립트를 실제로
실행해 보는 테스트는 9900–9999 포트에 서버를 띄우며, 이 대역은 화면에 그리지 않는다.

## 설계 문서

`docs/superpowers/specs/` 에 단계별 설계와 확정 결정이, `docs/superpowers/plans/` 에
구현 계획이 있다.

# Work Dashboard

**English** · [한국어](docs/ko-KR/README.md) · [日本語](docs/ja-JP/README.md) · [中文](docs/zh-CN/README.md)

A local work tracker for people who pair with Claude Code. You drive it from the
browser, Claude drives it from the CLI, and both read and write the same SQLite
file. No frameworks, no bundler, no `pip install`.

Work is a forest of todos. A todo with no parent is the top of its own tree;
background, purpose and goal live in that top todo's note, and the steps of a
todo (derived requests, decisions, confirmations) hang under it. Every Claude
Code session is registered and is linked by the manager to
the todo (or step) it is working on, so the tree always shows what is running and
the next session knows where things stand. There are no workspaces and no board
any more.

> [!NOTE]
> Workspaces and the board were removed on 2026-11-18. Where a later section
> still says *workspace*, read *the tree's top todo*.
>
> Single user, no authentication, no external services. Everything lives in one
> SQLite file on your machine.

![The board, with each workspace holding its todos](docs/screenshots/board-en.png)

Every todo carries the sessions and worktrees that are working on it. Hooks mark
a session `working` when you send a prompt and `idle` when it stops, so a session
that is waiting for you no longer looks like one that is still busy.

![The worktree sub-tab, grouped by workspace](docs/screenshots/worktrees-en.png)

The worktree sub-tab shows how far each branch has drifted and what its session
was doing, and the kebab menu merges the branch or starts its dev server.

![The usage view, with rate-limit windows and token trends](docs/screenshots/usage-en.png)

The usage view reads the local Claude Code logs for rate-limit windows and daily
token and cost trends.

## Features

- **Todo trees** — a todo without a parent is a tree's top; anything can hang
  under anything through the relation graph. Todos can carry a priority number
  (higher first, shown as `3/10` against the highest open one), and trees are
  ordered by their top todo's priority.
- **Live session tracking** — hooks register each Claude Code session, inject its
  tree context, and keep the tree in sync while you work.
- **Worktree lifecycle** — see each git worktree's state and commits, and start,
  restart or stop its dev server from the worktree tab.
- **One-command merge** — status check → pull the target branch in → run tests →
  merge → release the todo, the session's runs, the server and the branch, in that order.
- **Manager view** — read-only list of what runs without you (crontab, the
  manager's periodic check, SRE checks) with next run and last result, plus the
  manager's helper sessions and the decisions waiting for you, and a daily
  cleanup review of the manager's rules and memory. Set
  `WORK_DASHBOARD_MANAGER_HOME` if the manager repo is not at `~/work/manager`.
- **Usage view** — rate-limit windows and daily token and cost trends, read from
  local Claude Code logs.
- **Status line** — the current todo, worktree and server port, rendered into the
  Claude Code status line.
- **Four UI languages** — English (default), Korean, Japanese and Chinese from
  the globe icon. Messages the server produces follow the choice too.
- **Light and dark** — system, light or dark from the sun-and-moon icon, kept
  per browser rather than per account.

## GitHub sync

- Pushed to GitHub once a day by the daily sync in [work-manager](https://github.com/yujung7768903/work-manager) (`sync/daily_sync.py`)
- Fast-forward only: if local and remote have diverged it stops and reports, never force-pushes
- `dash.py merge` also pushes right after a merge
- Install the schedule (cron on Linux/WSL, launchd on macOS) from the work-manager checkout: `python3 sync/install.py install`
- `dashboard.db` is not tracked, so todo data stays on each machine

## Requirements

| | |
| --- | --- |
| Required | Python 3.9+ (standard library only), Git, a modern browser |
| Optional | Claude Code — for session tracking and the status line |
| Optional | Node.js — some UI checks in the test suite run under `node` |
| Optional | `markdownlint-cli2` on `PATH` — used by the markdown lint hook |
| Optional | A Python with `ssl` — needed for the Google Tasks sync. Even a 3.9 can be built without it, so check with `python3 -c "import ssl"`. `start.sh` picks one that has it, and `WORK_DASHBOARD_PYTHON` overrides the choice |

## Quickstart

```bash
git clone https://github.com/yujung7768903/work-dashboard.git
cd work-dashboard
./setup.sh
./start.sh
```

Then open `http://127.0.0.1:9080`. The database is created on first connect, so
there is no migration step.

`setup.sh` is the one step you run only once. It registers the [hooks](#hooks)
in `~/.claude/settings.json` as eight entries with absolute paths. A second run
reports no change, and once you move the checkout it rewrites those paths
instead of adding a second copy. Hooks you added yourself are left alone, and
the previous file is kept as `settings.json.bak`.

Open a Claude Code session next. Sessions are registered by the hooks; the
dashboard assigns their category and the manager links them to todos.
`python3 dash.py scan-history` summarises your recent history one line per
session if you want to seed todos from it.

Scheduled jobs live in `bin/schedule.py` (`JOBS`). macOS gets launchd agents
labelled `work-dashboard.<job>`, Linux and WSL get the `# BEGIN work-dashboard`
block of the crontab; each job logs to `logs/<job>.log`.

| Job | Schedule | What it does |
| --- | --- | --- |
| `server` | at boot (login on macOS), after 60 s | `start.sh` — the dashboard server on 9080 |
| `cleanup-build` | 09:30 daily | [rules & memory cleanup](#rules--memory-cleanup) |
| `judge-stale` | 10:00 weekdays | closes stale todos |
| `gtasks-sync` | every 10 min | exits at once while the Google Tasks integration is off |

```sh
python3 bin/schedule.py show        # what would be installed (plist on macOS, cron lines elsewhere)
python3 bin/schedule.py install     # from the main checkout; refused inside a worktree
python3 bin/schedule.py uninstall   # removes everything this repo registered
```

- Why not cron on macOS: processes cron starts, and their children, cannot read the keychain, so `claude` fails with "Not logged in" (checked 12-16). Installing on macOS also removes the old cron block
- Every launchd agent sets `AbandonProcessGroup` — by default launchd kills whatever the job started with `nohup … &` when the job exits (12-16)
- WSL: the cron daemon does not start by itself. Add `command = service cron start` under `[boot]` in `/etc/wsl.conf`, or run `sudo service cron start`
- Check: `launchctl list | grep work-dashboard` on macOS, `crontab -l` elsewhere
- work-manager, work-dashboard and second-brain carry the same `bin/schedule.py`; only `NAME`, `LEGACY` and `JOBS` differ. Change all three together

## Commands

| Command | When | What it does |
| --- | --- | --- |
| `./setup.sh` | Once, at install | Registers the eight hooks in `~/.claude/settings.json` |
| `./start.sh` | Every time | Starts the server, prints its pid and log path |
| `./restart.sh` | Every time | Replaces the server started from this directory |
| `./stop.sh` | Every time | Stops the server started from this directory |
| `python3 server.py` | Instead of `start.sh` | Runs in the foreground |

```bash
./start.sh --port 9081     # a different port, e.g. for a worktree
./start.sh --lan           # also reachable from your phone or tablet
./start.sh --force         # a second server in this directory anyway
./stop.sh --port 9081      # stop only the one on that port
```

`start.sh` passes its arguments through to `server.py` and prints the pid and log
path. Logs are one file per day (`logs/YYYY-MM-DD.log`); files untouched for more
than seven days are removed on the next start.

One directory serves one server. If something is already running here, `start.sh`
refuses, names the port, and exits 1 — use `./restart.sh` to replace it. The
board's kebab menu and the Stop hook already worked this way; the script did not,
so a worktree could end up with two servers and no way to tell which one served
the current code. `--force` overrides it, and the script tests use that to run
two on purpose.

`stop.sh` and `restart.sh` only act on servers whose working directory is this
one, so worktree servers and the main checkout never stop each other. Add
`--port` when a single directory is running more than one.

`--lan` is the only flag `start.sh` reads itself. It binds to `0.0.0.0` and
prints the address other devices can actually open — `http://192.168.x.x:9080`
rather than the `0.0.0.0` that `server.py` echoes back.

> [!WARNING]
> With `--lan`, anything on the same network can open the dashboard, and there is
> no authentication. The one exception is the session tab's input box: it puts
> prompts into a tool-enabled agent, so the server accepts it from this PC only.

Port 9080 belongs to the main checkout so that it always has the same address.
Worktrees run from 9081 up, and `server.py` refuses `--port 9080` when it is
started inside a worktree.

## The web UI

| Tab | What it holds |
| --- | --- |
| Tree | Every tree of todos nested to any depth — List, Todos and Map views |
| Worktrees | Each git worktree's state and commits, grouped by tree or by project |
| Manager | Automations, helper sessions, next-up candidates and the decisions and confirmations waiting on you |
| Settings | Categories and labels |
| Usage | Rate-limit windows and the token and cost trend |

On the worktree tab, the kebab menu (⋮) on each row applies (merges) or deletes
the worktree, and starts, restarts or stops its server. It groups worktrees by
tree or by project; the project view also lists worktrees no tree claims. The
left rail collapses to icons.

The tree tab draws one tree per top todo. Todos and *contexts* — background bundles that are not
todos themselves — hang under each other through a relation graph stored in
`edges`: **parent** (why it exists: trigger, purpose or background; a todo may
have several), **precedes** (what has to finish first), **evidence** (Jira
issues, Confluence pages and PRs, extracted from the title and note
automatically) and **related**. Sessions link in as **performs**. Each link keeps
its basis and the sentence it rests on, and is either confirmed or a
suggestion; suggestions show dashed with accept/reject buttons, and a
Suggestions button lists them all. Parent and precedes links that would form a
cycle are refused on save.

**List** shows one row per tree — progress and counts by status — and expands
to any depth, one row at a time; a todo with two parents appears under both,
marked "N other parents", and progress counts it under each. Clicking a row
opens its tree as a map in a right-hand panel whose width you drag at the
boundary. **Map** puts every tree in progress on one pannable, zoomable canvas:
each card is drawn once under its main parent, other parents get extra curves
and precedes links get dashed arrows. Colors carry the state: in progress is the
accent blue, review (work done, waiting for your check) is amber, todo is
neutral and done is faded grey; a card whose session is waiting for your reply
or permission gets a red ring. From a card you change the status, add a
sub-todo, or — on a review card — mark it done. A tree counts as complete when
every todo in it is done; nothing is stored for that.

To the right of each todo hang **result** cards — what the sessions working on
it created or changed: Confluence pages they created or edited, Jira issues they
created, edited or commented on, PRs they opened, artifacts they published,
sites and files they named as the deliverable in a completion report
(`manager.py 퇴근-보조 --open` or `ask --open`), and new files they wrote
outside any code repository (and outside `~/.claude`, `/tmp` and hidden
folders). Reading a document never counts: results come only from successful
write calls in the session transcript, and a page that is already linked as
evidence gets the result link on the same node. The badge in the top-left corner
— the same slot a standalone card uses for its state — shows the kind's logo
(inline SVG, no external favicons). Clicking opens the page in a new tab, or,
for a file, its folder in the file manager; that endpoint takes only the id of
a registered result file, never a path. A result attaches to the todo its
session held at the time; a todo with more than four shows the latest three and
a "N more" card. Results of a session that never claimed a todo stay in the
graph but have no place in the tree.

Clicking a todo row or a session row opens the same dialog with three tabs:

| Dialog tab | What it holds |
| --- | --- |
| Overview | Title, history, preconditions and the full context note. URLs in the note open in a new tab; absolute paths (`~/…`, `/…`) open the file manager on the machine running the server |
| Session | Session id, location, the last 10 exchanges, and an input box that sends text to the running Claude session. While Claude waits on a multiple-choice question, the choices appear as buttons: picking fills the box, Send answers. An ended session is relaunched with `--resume` |
| Worktree | The worktrees this todo used — state, history and commits |

## The CLI

`dash.py` is what Claude Code uses. Every command works on the same database as
the web UI, so a change on one side shows up on the other after a refresh.

### Todos and the graph

```bash
python3 dash.py ls [--json]                          # every tree, by top todo
python3 dash.py add-category <name>
python3 dash.py set-parent <todo-id> <parent-todo-id|none>
python3 dash.py link <parent|precedes|evidence|related> <from> <to> [--basis trigger|purpose|background] [--evidence ...] [--proposed]
python3 dash.py edges <node>                         # 12 · ctx:3 · session:<id> · jira:PFD-1
python3 dash.py edge <confirm|reject|rm> <edge-id>
python3 dash.py add-context <title> [--category NAME] [--note ...]
python3 dash.py collect-results [--session ID] [--dry-run] [--verbose]   # backfill session results from transcripts
```

`set-parent` keeps the single parent column and mirrors it into the graph
(`none` makes the todo a tree top); `link` adds any relation across trees
(Korean names 상위·선행·근거·관련 and 계기·목적·배경·에러수정·고도화·확인·짝 work as well;
the last four — fix · enhance · verify · port — mark work born from the parent's result). A todo can never
sit under itself or its own sub-todo; deleting a todo lifts its sub-todos one
level. `review` means the work is done
and only your check remains — it stays open, but `next` skips it.

### Sessions

```bash
python3 dash.py sessions                             # running sessions
python3 dash.py link-todo <todo-id> [--status done] [--past]
python3 dash.py show-todo [--session [ID]]            # todos this session holds (default: this session)
python3 dash.py show-note <todo-id>                  # the full context note
```

`link-todo` declares that the session has started that todo and moves it to
`doing`, and records a running run for that session on the todo's progress map
(a "계획 세우기" item when there is no plan yet). `merge` closes every todo
linked to the session and finishes its running runs; `finish` only finishes the
runs and leaves the todo's status alone. `--past` links a finished
history session as a done run under the todo's "이전 기록" stage and leaves the
status alone.

```bash
python3 dash.py plan show <todo-id>                  # progress, stages, item states, run ids
python3 dash.py plan add <todo-id> --json <file|->   # stages · items · after · planned runs, one transaction
python3 dash.py plan start <run-id> [--agent-ref NAME] [--model M] [--provider P] [--cwd DIR]
python3 dash.py plan done <run-id> [--result TEXT] [--done-count N]
python3 dash.py plan fail <run-id> --reason TEXT
python3 dash.py plan skip <item-id> --reason TEXT
python3 dash.py plan ask <item-id> --kind decision|confirm --question TEXT [--option "label::detail" ...] [--recommend N]
```

`plan` writes the progress map. A session that takes a todo registers its plan
first (the global `plan` skill holds the JSON shape and the per-category
criteria); `--agent-ref` marks a run as a subagent's. `ask` sends the answer back
to the item's running run unless `--run` says otherwise.

Session arguments may be omitted: the CLI falls back to `CLAUDE_CODE_SESSION_ID`,
which Claude Code sets for every process a session spawns.

### Worktrees and merging

```bash
python3 dash.py merge                        # check → pull target in → test → merge → release
python3 dash.py merge --message "title"      # merge commit title
python3 dash.py merge --test "npm test"      # a repository without tests/__main__.py
python3 dash.py merge --no-test
python3 dash.py finish [--worktree PATH]     # release only: session runs done + server stopped
python3 dash.py statusline <session> [--cwd PATH]
```

`merge` runs the test suite after the target branch has been pulled into the
worktree, so what is tested is what is merged. If another session merges into
the target while the tests run, it pulls the target in again and reruns the
tests (up to 3 times). If it stops on a conflict in the worktree, resolve the
files, `git add` them and run the same command again to continue. The main
checkout is shared by every session and is never left mid-merge: if the final
merge there still conflicts, `merge` runs `git merge --abort` and stops, and
running the same command again picks up the new target. After landing it pushes the
target branch to `origin` (a push failure is reported and logged to
`logs/push-failures.log`, never undoes the merge), and it does not remove the worktree — `ExitWorktree` does that.

### Setup and language

```bash
python3 dash.py onboard [--skip]             # is first-time setup still needed?
python3 dash.py scan-history --days 7        # one line per past session
python3 dash.py language [en|ko|ja|zh]       # no argument prints the current value
python3 dash.py usage                        # rate-limit usage and token trend
```

## Claude Code integration

### Session context

Hooks inject exactly one `<work-dashboard state="...">` block per session. Which
one depends on the state of the board.

| State | When | What is injected |
| --- | --- | --- |
| `classified` | The session holds a todo, or the branch's Jira ID names one | The top todo's note, the tree's todos, scope rules, and — when it holds the todo — to register a plan first |
| `unclassified` | Anything else | Location, branch, open trees, and that filing is not the session's job |
| `released` | Every todo this session claimed is `done`, or the session has no planned or running run left | Take new requests as a new todo, not on top of a finished one |

Sessions do not classify themselves or add todos. Categories belong to todos
only, and the manager links the session to its todo (or a step of
it). The hook only reminds a session whose todos are all done not to pile new
work on them.

### Hooks

Every hook exits 0 silently on any failure. A dashboard problem must never stop a
session from opening or a file from being edited. `exit 2` is only used where
blocking is the point.

| Hook | Event | What it does |
| --- | --- | --- |
| `hooks/dash_hook.py` | `SessionStart`, `UserPromptSubmit`, `Stop`, `SessionEnd` | Registers sessions, tracks their state, and injects the context block above. On `Stop` and `SessionEnd` it reads the new tail of the session transcript for results |
| `hooks/worktree_serve.py` | `Stop` | If you changed a worktree but nothing is serving it, blocks and hands over a free port (9081–9139) |
| `hooks/worktree_guard.py` | `PreToolUse` (`Write`, `Edit`, `NotebookEdit`) | Blocks source edits in the main checkout under `~/work/`. `ALLOW_MAIN_CHECKOUT=1` bypasses |
| `hooks/commit_scope_guard.py` | `PreToolUse` (`Bash`) | Blocks pathspec-less `git add -A` and `git commit -a`. `ALLOW_BROAD_COMMIT=1` bypasses |
| `hooks/md_lint.py` | `PostToolUse` (`Write`, `Edit`, `NotebookEdit`) | Lints saved `.md` files in this repository with `markdownlint-cli2` |
| `hooks/stale_base.py` | `UserPromptSubmit` | Warns once per session when the branch is behind its upstream or base branch |

`worktree_serve.py` is already registered in this repository's
`.claude/settings.json`, so a fresh clone needs no setup for it. `./setup.sh`
registers the other five in `~/.claude/settings.json` with an absolute path —
pointing at the main checkout, not a worktree, since worktrees are deleted after
a merge. By hand it looks like this:

```json
{
  "hooks": [
    {
      "type": "command",
      "command": "python3 /absolute/path/work-dashboard/hooks/dash_hook.py SessionStart",
      "timeout": 2
    }
  ]
}
```

`dash_hook.py` takes the event name as its only argument, so add it once per
event with the last argument changed.

### Status line

`~/.claude/statusline-command.js` calls `dash.py statusline <session> --cwd <path>`
and drops its output on the second line, under the usage bars.

```text
Context ████░░░░░░ 42% │ Usage ███░░░░░░░ 30% │ Weekly ██████░░░░ 55%
[doing | tab-underline | :9092] split todos and worktrees into board sub-tabs
```

The bracket is always **status | worktree | port**; missing parts drop out along
with their separator, and if all three are missing the bracket goes too.

### Stale `doing` judgment

A todo left in `doing` for 14 days is usually either finished, no longer worth
doing, or never really started. Which one is not something a rule can tell — the
evidence lives in different places (a merged worktree, a completion message in
the last session, a sibling todo that did the work instead). So once a day a
`claude -p` call reads the evidence for each stale todo and returns a verdict:

| verdict | what happens |
| --- | --- |
| `done` | status → done, note gets `[자동 판정 <date>] 완료로 닫음 — <reason>` |
| `invalid` | status → done, note says `무효로 닫음` |
| `todo` | status → todo (it was never in progress) |
| `keep` | nothing; asked again after 14 days |

A verdict under 0.7 confidence changes nothing. Todos held by a live session
are never judged. Everything is reversible
from the board — the note line says why it moved.

Scheduled by `bin/schedule.py` at 10:00 on weekdays.

```bash
python3 dash.py judge-stale --dry-run [--limit N]   # see verdicts without writing anything
```

### Rules & memory cleanup

The manager tab's **Cleanup** sub-tab lists every item of the manager's
`CLAUDE.md`, the global `~/.claude/AGENTS.md` and the manager's memory files,
with how often the manager's memory store recalled it (top 3 · top 10
candidates) and when it was added or last edited. Once a day `cleanup-build`
collects them and flags what to look at — **conflict** and **duplicate** (close
embedding pairs, then a `claude -p` review), **no effect** and **move to brain**
(a `claude -p` review of each item), **unused** (no recall in 14+ days of
logging) — with a suggested action and a one-line reason. Reviews are cached by
text, so only changed items are asked again.

| answer | manager `CLAUDE.md` | `AGENTS.md` | memory file |
| --- | --- | --- | --- |
| keep | hidden for 180 days | same | same |
| edit / delete | queued; a helper edits it in a worktree and merges (`memory-check apply`) | edited at once, backup in `agents-backup/` | edited / deleted at once |
| move | kept until brain injection is on, then copied to `moved:<key>` and removed | same | same |
| later | shown again at the next build | same | same |

Scheduled by `bin/schedule.py` at 09:30 daily.

### Starting a todo

A todo's **Start** (its menu) runs it as a background `claude` job in the
directory that todo's tree has worked in most. When nothing can be inferred, a
folder picker asks once; the session started there is recorded, so later starts
find the directory on their own.

### Precondition checks

The `Check` button in the todo dialog runs the
stored command — `POST /api/precondition-check` takes `{todo_id, index}` and
reads the command back from the saved text, never from the request.

### Talking to a session from the dialog

The session tab's input box posts `{session_id, text}` to `POST /api/session-message`.
A live session receives the text over its own unix socket (`cc-socks/<pid>.sock`,
the same channel Claude Code uses for cross-session SendMessage), found through
`claude agents --json` each time — the pid is never stored, because the daemon's
spare processes can end up serving a different session than the one they registered
as. While an `AskUserQuestion` dialog is open the message goes out with priority
`now`, which closes the dialog like Esc and makes the text the next input; otherwise
it queues behind the current work. A session that has ended is relaunched with
`claude --bg --resume <session_id> "<text>"` instead. The receiving session treats
the text as a message from another session, so it confirms before irreversible
actions such as commits or pushes.

### Answering a decision from the dialog

A decision the manager holds shows up under the title of the todo its session
currently holds, in the overview tab: option buttons (key, label, description,
a *Recommended* tag) and a comment box. A decision whose session holds no todo
is answered from the decision popup on the manager tab instead. Clicking an
option only selects it; **Send answer** posts `{id, choice, feedback}` to
`POST /api/decision-answer`, which runs `manager.py answer-ui` in the background
with list arguments (no shell) and returns at once — waking a finished session
and waiting for the answer to arrive can take up to 90 seconds. The dialog then
polls `GET /api/decisions/<id>` and shows the manager's `answer_state` in words
(delivered, handed to the manager, delivery unconfirmed, no original session).
Like session input, answers are accepted from this PC only. Answered decisions
stay folded below and can be answered again.

### Answering a permission request from the dialog

A permission prompt the todo's current session is stuck on shows up above the
decisions: tool, full command (from the session transcript — the manager's
preview is masked and cut at 200 characters), target path, working directory and
how long it has waited. When the manager's `permission_gate` hook is waiting on
it (the request file under the manager's `state/perm/`, up to 9 minutes), pick
**Allow** or **Deny** and **Send answer**; `POST /api/permission-answer` runs
`manager.py perm-answer <id> yes|no` with list arguments. The request is passed
on only if the session, request timestamp and (for Allow) the tool call id still
match what the dialog showed — request ids are 4 digits and get reused. If the
command shown cannot be matched to the request, only Deny is offered. Requests
the hook already handed to the session's own terminal prompt show the
`claude attach <id>` command to answer there; a session that ended takes its
prompt with it, which is shown as such. Answers are accepted from this PC only,
and nothing is allowed automatically.

### Session names follow todo titles

A session linked to a todo is named `#<id> | <title>`, the same name a todo's
**Start** gives its job at launch. Linking a todo (`link-todo`) and editing a title (the dialog, `edit-todo`, the summary
that replaces an auto-created title) rename every session holding that todo: a
background job through its `state.json`, a live interactive session through the
same unix socket as messages, with `{"type":"control","action":"rename"}` — what
`/rename` does inside the session. Nothing polls; those are the only moments a
name can drift. A session that has already ended keeps its old name until it is
resumed and links the todo again.

## Google Tasks sync

Bolted on so the board can be read and ticked off from a phone. Google allows
exactly one level of nesting, which the three layers drop straight into.

```text
Google list        =  Category
 └ Top-level task  =  Workspace
    └ Subtask      =  A todo in that workspace
```

List names are the category names **verbatim**. Prefix them and a list made by
hand on the phone never matches, leaving two of everything forever.

The structure travels both ways. **A top-level task created on the phone becomes
a workspace, and its subtasks become that workspace's todos.** A todo with no
workspace also goes up as a top-level task, but the link it leaves behind means
the next run reads it as already paired — only *unpaired* top-level tasks are
taken as workspaces, so nothing multiplies run after run.

### First-time setup

This can be finished on screen, without a terminal. `Connect` in the Settings tab
walks through where to get the credentials, takes the two values, writes them to
`~/.claude/work-dashboard/gtasks.json` (mode 600) and opens the consent screen.
What you typed survives a failed consent, so nothing has to be typed twice.

What the walkthrough covers: create a project in the
[Google Cloud Console](https://console.cloud.google.com/), enable the **Google
Tasks API**, then create **Credentials → OAuth client ID → Desktop app**.

From a terminal instead, credentials are resolved in the order
**argument > environment variable > `gtasks.json`**.

```bash
# (a) environment — no secret left in shell history
GTASKS_CLIENT_ID=<ID> GTASKS_CLIENT_SECRET=<SECRET> python3 dash.py gtasks-auth

# (b) written to the file beforehand, so the command needs no arguments
cat > ~/.claude/work-dashboard/gtasks.json <<'EOF'
{ "client_id": "<ID>", "client_secret": "<SECRET>" }
EOF
chmod 600 ~/.claude/work-dashboard/gtasks.json
python3 dash.py gtasks-auth

# (c) flags — they stay in shell history, so this is the last resort
python3 dash.py gtasks-auth --client-id <ID> --client-secret <SECRET>
```

Consent adds a `refresh_token` to the same file, making three keys. **It cannot
be written in by hand** — only Google's consent screen issues one. If you already
have all three from somewhere else, write them in and skip `gtasks-auth`. Where a
browser cannot open (headless, no default browser), the authorisation URL is
printed rather than waited on.

### The settings screen

Authentication on its own syncs nothing. **Categories are matched before anything
is switched on.**

1. `Connect` — shown only while there is no authentication. Credentials already
   on file skip the walkthrough and the input.
2. `Match categories` — reads both sides and offers the candidates **as
   checkboxes, each carrying the count from both sides**, in three groups: on
   both sides (checking merges them), dashboard only, Google only.
3. `Start syncing` — creates, links and enables **only what was checked**.
   Anything left unchecked is created on neither side. No todos move here.
4. Only then do the master switch and the per-category switches appear. **Every
   category starts off** — matching lists and exchanging todos are separate
   decisions, and starting on would push every category's todos to the phone in
   the first sync. Turning the master off greys the rest out without changing
   their values.

**Showing both counts is the whole point.** Same name is not same thing: a
dashboard `Study` holding 2 todos and a phone `Study` holding 61 are unrelated,
and checking on the name alone merges two piles with no way back.

The picker appears once, at step 2. After that the master switch is a switch —
there is no reason to re-confirm lists that are already matched, and before
matching there is nothing to switch on, so the switch is hidden entirely.
`Add categories` pulls in further Google lists later on; ones already linked show
up locked.

`Disconnect` discards the Google **account authorisation only**. Todos on both
sides, the category links and `client_id`/`client_secret` all stay, so
reconnecting resumes where it left off. `meta.gtasks_seen_ids` is cleared,
though — left behind, it would read tasks that vanished in the meantime as
"deleted on the phone" and delete perfectly good todos.

**A failure never switches the integration off.** One dropped wifi should not
silently disable a setting for days. Instead the reason appears next to the title
(`⚠ Sign-in expired`) and a human decides. That reason is whatever the last sync
left in `gtasks_state.last_error` — opening the tab does not ask Google.

### Syncing

**`gtasks-sync` takes no credentials.** Setup is a one-off; after it, the stored
`refresh_token` fetches access tokens by itself. **If the integration is off it
does nothing and exits** — cron calls it constantly, so that is not a failure.

```bash
python3 dash.py gtasks-sync --dry-run   # report what would change, write nothing
python3 dash.py gtasks-sync
```

**Run `--dry-run` first** — every open todo is created on Google.

The API has no webhooks, so calling it on a schedule is the only option.
`python3 bin/schedule.py install` schedules it every ten minutes; with no schedule in
place it runs only when `Sync now` is pressed. The settings screen says exactly that
(`no schedule | Never synced`). Rather than printing a hard-coded interval,
it reads `StartInterval` from launchd (`~/Library/LaunchAgents/*.plist`) and
looks for `gtasks-sync` in `crontab -l` — telling someone who scheduled nothing
that it runs "every 10 minutes" would be a lie.


### Sync rules

| Field | Direction | On conflict |
| --- | --- | --- |
| Title | Both ways | Newer of `updated_at` and `updated` wins |
| Completion | Both ways | Same |
| Note and preconditions | Push only | Editing on the phone changes nothing here |
| Workspace background, purpose, goal, considerations | Push only | Carried as four lines in the single `notes` field |
| Labels | Not synced | — |

- Timestamps are consulted **only when the content actually differs**. Otherwise
  what we just pushed makes the remote look newer every time, and the two sides
  ping-pong forever.
- They are compared truncated to the second. `db.now()` writes whole seconds and
  Google returns milliseconds; left alone, a local edit made within the same
  second is silently reverted.
- A tie goes to the local side.
- A completion arriving from the phone that a local rule rejects is **skipped
  and reported**. Local rules win.
- The phone has no `todo`/`doing` distinction. Un-completing there comes back as
  `todo` even if it was `doing`; a workspace likewise comes back `active` rather
  than `inactive`.
- A category switched off is skipped whole. Its list link stays, so switching it
  back on does not create a second list.
- Only todos directly under a workspace are exported — Google nests one level.
  A todo that already had a Google task and is moved under a parent todo has
  that task removed and its link cleared; it goes back up if it returns to the
  workspace root. `review` is exported as not completed.

### Deletion

`meta.gtasks_seen_ids` holds the task ids from the previous run, and that is the
only thing separating "newly created on the phone" from "deleted on the
dashboard".

| Case | What happens |
| --- | --- |
| Deleted on the dashboard | Deleted on Google too |
| Deleted on the phone, not completed | Deleted on the dashboard too |
| Deleted on the phone, completed | Left alone — "delete completed items" must not dig up graves |

Links on completed items are kept as well. Drop the link and the next run reads
them as not yet pushed and digs the grave straight back up.

Deleting requires **evidence it was seen on the previous run**. A link with no
sighting means the list or the account changed, so it is pushed again rather than
deleted — without that condition, moving to a different account would make every
link unfamiliar at once and wipe out every open todo.

**Workspaces are the awkward case.** Google deletes subtasks along with their
parent, while on the dashboard the workspace's todos survive, uncategorised.
Leaving their links in place would have the next run read them as deleted on the
phone. So the links of the subtasks about to disappear are cut before the parent
is deleted, and those todos are pushed back as top-level tasks in the same run.

## Configuration

| What | Where |
| --- | --- |
| Database | `~/.claude/work-dashboard/dash.db`, overridden by `WORK_DASHBOARD_DB` |
| Host and port | `server.py --host` / `--port` (default `127.0.0.1:9080`) |
| UI language | The globe icon, or `dash.py language`. Stored as `meta.language` |
| Appearance | Brightness, board column count and rail state — stored per browser in `localStorage` |
| UI strings | `static/lang/{en,ko,ja,zh}.json`, keyed identically. English is the fallback |
| Design tokens | `:root` in `static/css/app.css` — the single source for spacing, type and radii |
| Markdown rules | `.markdownlint.json` |

## Data model

SQLite, opened directly by the web server, the CLI and the hooks — no process
mediates. `connect()` creates the schema, enables foreign keys and WAL, and seeds
the six default categories once. All `*_at` columns are ISO 8601 UTC text.

| Table | Role |
| --- | --- |
| `categories` | Top-level grouping. Does not affect priority. `google_list_id` links the Google list, `gtasks_enabled` is the per-category sync switch (off by default) |
| `workspaces` | Legacy, empty after migration — a workspace became the top todo of its tree (background and goal moved into its note) |
| `todos` | A todo (`role` NULL) or a hidden record: a manager decision/confirmation envelope (`role='ask'`, `mgr_ask_id` → `item_asks`) or helper feedback (`role='feedback'`). `parent_id` points at the parent (NULL = tree top). `mgr_*` columns hold the manager's notification and answer state; the view `manager_tasks` shows them under the manager's names, and the trigger `manager_ask_sync` copies an envelope's answer, close and delivery to its `item_asks` row. `google_task_id` links the Google task |
| `labels`, `todo_labels` | Labels describe a todo's nature; a todo can carry several |
| `sessions` | Claude Code sessions, registered and updated by the hooks |
| `stage_categories` | The nine fixed stage categories (plan, research, analysis, architecture, design, build, debug, qa, docs) |
| `todo_stages`, `stage_items` | A todo's plan: stages, each classified by one category, holding items. `is_record=1` marks the "이전 기록" stage kept out of the map and progress |
| `item_dependencies` | Which item has to finish before another; both items must belong to the same todo, and cycles are rejected |
| `stage_item_runs` | One execution of an item — who (session, subagent, external tool), when, result or failure reason. Planned runs exist before they start |
| `item_asks`, `ask_options` | A confirmation or decision on an item; at most one open per item |
| `session_todos` | View over `stage_item_runs`: which todo a session worked on and when it first did. A session's tree is derived from here |
| `worktrees` | Worktree history, kept after the directory is merged away or deleted |
| `transcript_scans` | How far result collection has read each transcript (subagent transcripts included), so a hook reads only the new tail |
| `usage_samples` | Rate-limit and token samples behind the usage view |
| `gtasks_state` | Google Tasks settings — `enabled`, `last_sync_at`, `last_error`. A single row |
| `meta` | Single-value settings and internal flags, `gtasks_seen_ids` among them |

## Project structure

```text
work-dashboard/
├── dash.py               # CLI entry point — parses, delegates, prints
├── server.py             # HTTP entry point (http.server, no framework)
├── setup.sh              # registers the hooks in ~/.claude/settings.json
├── start.sh              # background start, dated logs, 7-day retention
├── stop.sh · restart.sh  # act only on this directory's server
├── serving.sh            # shared server discovery and shutdown functions
├── app/
│   ├── constants.py      # every magic number lives here
│   ├── db.py             # connection, schema, transactions
│   ├── progress/         # progress map: plan and run writes, asks, derived values
│   ├── repositories/     # per-entity storage and consistency rules
│   └── services/         # logic spanning several entities
├── hooks/                # Claude Code hooks
├── static/               # ES modules, no bundler
│   ├── index.html        # single page; carries data-i18n keys, never text
│   ├── lang/             # en · ko · ja · zh, identical key sets
│   ├── css/              # app.css defines the tokens, usage.css only uses them
│   └── js/               # boot, i18n, theme, layout, tree, sessions, manager, usage
├── tests/                # python3 -m tests
└── docs/superpowers/     # specs and plans
```

## Tests

```bash
python3 -m tests
```

The suite covers the repositories, services, CLI and hooks, checks that the four
language files agree on keys and placeholders, and enforces that CSS spacing and
type use design tokens rather than raw pixels. UI behaviour checks run under
`node` and are invoked by the Python test of the same name. The tests that
exercise `start.sh` and its siblings bring up real servers on ports 9900–9999, a
band the dashboard never displays.

## Design documents

`docs/superpowers/specs/` holds the design and confirmed decisions for each
stage; `docs/superpowers/plans/` holds the implementation plans.

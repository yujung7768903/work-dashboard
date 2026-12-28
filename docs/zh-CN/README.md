# 工作看板

[English](../../README.md) · [한국어](../ko-KR/README.md) · [日本語](../ja-JP/README.md) · **中文**

一个面向「与 Claude Code 搭档工作」的本地任务管理工具。人从浏览器操作，Claude 从 CLI
操作，两边读写同一个 SQLite 文件。没有框架，没有打包器，也不需要 `pip install`。

工作是一片待办之林。没有上级的待办就是其树的顶端，背景、目的、目标写在顶端待办的
note 里。由待办派生的请求、决定与确认作为该待办的步骤挂在其下。会话由钩子登记，
待办（步骤）关联由管理器完成。工作区与看板已于 2026-11-18 移除 —— 下文若仍写
「工作区」，请理解为「树的顶端待办」。

> [!NOTE]
> 单人使用，无鉴权，不依赖任何外部服务。所有数据都在本机的一个 SQLite 文件里。

![每个工作区都装着自己待办的看板](../screenshots/board-zh.png)

一个待办带着正在做它的会话和工作树。钩子会在你发出提示时记为 `working`，停下时记为
`idle`，所以在等你回话的会话不会看起来跟还在忙的一样。

![按工作区分组的工作树子标签页](../screenshots/worktrees-zh.png)

工作树子标签页显示每个分支偏离了多少、那个会话当时在做什么，右侧菜单可以合并分支或
启动它的开发服务器。

![显示限额窗口与 token 趋势的用量视图](../screenshots/usage-zh.png)

用量视图读取本地 Claude Code 日志，画出限额窗口和每日 token 与费用趋势。

## 功能

- **看板** —— 工作区容纳待办。待办可设优先级数字（越大越优先，与未完成中的最高值一起显示为 `3/10`），工作区按未完成待办的最高优先级、再按未完成数量排序；工作区内顺序支持拖拽
  排序。
- **会话实时追踪** —— 钩子注册每个 Claude Code 会话，注入其工作区上下文，并在工作过程中
  持续同步看板。
- **工作树管理** —— 查看每个 git 工作树的状态与提交，并直接从看板启动、重启或停止它的
  开发服务器。
- **一条命令完成合并** —— 状态检查 → 拉入目标分支 → 跑测试 → 合并 → 释放待办、服务器与
  分支，严格按此顺序。
- **用量视图** —— 从本地 Claude Code 日志读取的限额窗口，以及每日 token 与费用趋势。
- **状态栏** —— 把当前待办、工作树和服务器端口渲染进 Claude Code 状态栏。
- **四种界面语言** —— 英语(默认)、韩语、日语、中文，点击地球图标切换。服务器返回的
  提示语也跟随所选语言。
- **浅色与深色** —— 点击日月图标在跟随系统 / 浅色 / 深色之间选择。它记在浏览器里，
  而不是账号里。

## 环境要求

| | |
| --- | --- |
| 必需 | Python 3.9+(仅标准库)、Git、现代浏览器 |
| 可选 | Claude Code —— 会话追踪与状态栏需要 |
| 可选 | Node.js —— 测试中的部分界面检查在 `node` 下运行 |
| 可选 | `PATH` 中的 `markdownlint-cli2` —— Markdown lint 钩子会用到 |

## 快速开始

```bash
git clone https://github.com/yujung7768903/work-dashboard.git
cd work-dashboard
./setup.sh
./start.sh
```

然后打开 `http://127.0.0.1:9080`。数据库在首次连接时创建，因此没有迁移步骤。

`setup.sh` 是只需运行一次的唯一步骤，它把[钩子](#钩子)以绝对路径登记到
`~/.claude/settings.json`，共八条。第二次运行只会提示没有变化；把检出目录挪走之后，它改写
路径而不是再添一条。你自己加的钩子原样保留，原文件留作 `settings.json.bak`。

接着开一个 Claude Code 会话。若还没有工作区，这个会话会被注入初始设置流程 —— 它把
`~/.claude/projects` 里最近的历史按每个会话一行读成摘要，归拢后提出工作区和待办，等你改完
才写进数据库。随便发一句话就会开始 —— 钩子会在第一条提示里注入流程，不必特意说“帮我
设置”。不想用就执行 `python3 dash.py onboard --skip`，以后不再出现。

### 注册 cron —— `track`

用 `crontab -e` 加入下面这一行。不加的话，只有管理器巡检时才会执行；管理器关闭期间，已完成的待办会一直开着，
已退出的会话仍显示为进行中，planner 通知也会积压。

```cron
*/5 * * * * PATH=$HOME/.local/bin:/usr/local/bin:/usr/bin:/bin /usr/bin/python3 /absolute/path/work-dashboard/dash.py track >> /absolute/path/work-dashboard/logs/track.log 2>&1
```

`PATH` 要包含 `claude` 命令所在目录（`which claude`），cron 不会读取 shell 配置。
日志目录用 `mkdir -p logs` 建一次即可。上一次还没跑完时会自动跳过。

## 脚本命令

| 命令 | 何时用 | 做什么 |
| --- | --- | --- |
| `./setup.sh` | 安装时一次 | 把八条钩子登记到 `~/.claude/settings.json` |
| `./start.sh` | 每次 | 启动服务器，打印 pid 和日志路径 |
| `./restart.sh` | 每次 | 重启由本目录启动的服务器 |
| `./stop.sh` | 每次 | 停止由本目录启动的服务器 |
| `python3 server.py` | 代替 `start.sh` | 改为前台运行 |

```bash
./start.sh --port 9081     # 换个端口，例如给工作树用
./start.sh --lan           # 让手机、平板也能打开
./stop.sh --port 9081      # 只停在该端口上的那个
```

`start.sh` 会把参数原样传给 `server.py`，并打印 pid 和日志路径。日志按天一个文件
(`logs/YYYY-MM-DD.log`)，超过七天未被写入的文件会在下次启动时清理。

`stop.sh` 与 `restart.sh` 只作用于以本目录为工作目录的服务器，因此工作树的服务器和主
检出的服务器不会互相误杀。同一个目录里跑着多个时，用 `--port` 把范围收窄到一个。

`--lan` 是 `start.sh` 自己解析的唯一参数：它绑定到 `0.0.0.0`，并打印其他设备可以直接
粘贴的地址(`http://192.168.x.x:9080`)，而不是 `server.py` 原样回显的 `0.0.0.0`。

> [!WARNING]
> 加上 `--lan` 后，同一网络里的任何人都能打开看板，而且没有任何鉴权。唯一的例外是
> 会话标签里的输入框：它能把提示词送进带工具的智能体，所以服务端只接受来自本机的请求。

9080 是主检出的位置，为的是它始终是同一个地址；工作树从 9081 起用。在工作树里启动的
`server.py` 会拒绝 `--port 9080`。

## 网页界面

| 标签页 | 内容 |
| --- | --- |
| 看板 | 完整树、下一件待办、正在运行的会话(每 2 秒轮询) |
| 工作区 | 创建工作区，编辑背景、目的、目标与注意事项 |
| 设置 | 标签 |
| 用量 | 限额窗口与 token、费用趋势 |

看板下有两个子标签：**待办** 和 **工作树**。待办子标签可以在两种视图间切换 —— 按工作区
(每个工作区一张卡片)和按状态。按状态会把同样的待办按与待办行相同的四个状态
(等待·进行中·待审查·完成)分成列；在那里一个待办就是一张卡片，待办编号和所属工作区写在标题
上方的小行里，卡片高度一致，超过两行的标题用省略号截断。卡片按承接该待办的会话最后运行的
时间(由新到旧)排列，从未被会话承接的待办排在最后。
在工作树子标签里，每行的更多菜单(⋮)可以
应用(合并)或删除该工作树，并启动、重启、停止它的服务器。该子标签可以按工作区或按项目
分组，按项目的视图还会列出不属于任何工作区的工作树。卡片能排成一列或两列(按状态固定
四列)，左侧导航栏也可以折叠成图标。

待办行与会话行打开的是同一个弹窗，弹窗分为三个标签页。

| 弹窗标签页 | 内容 |
| --- | --- |
| 概览 | 标题、历史、开工条件与上下文备注全文 |
| 会话 | 会话 id、位置、最近 10 条往来、工作区的指定，以及一个把文字发给正在运行的 Claude 会话的输入框。Claude 弹出选择框等待时，选项以按钮显示，点选会填入输入框，按发送作答。已结束的会话用 `--resume` 重新拉起 |
| 工作树 | 该待办用过的工作树 —— 状态、历史与提交 |

## 命令行

`dash.py` 是 Claude Code 使用的入口。所有命令与网页共用同一个数据库，一边的改动在另一边
刷新后即可看到。

### 看板

```bash
python3 dash.py task add --title "..." --detail "..."   # 判断是否为待办及归属后登记
python3 dash.py task list                            # 完整树
python3 dash.py task show [<待办id>]                    # 待办全文；省略 id 则为本会话的待办
python3 dash.py task update <待办id> [--title] [--note] [--precondition] [--priority] [--parent <上级待办id|none>]
python3 dash.py task link <待办id> [--takeover] [--status done] [--past]
python3 dash.py task add --title "..." [--source teams --ref URL] [--due YYYY-MM-DD] [--unattended] [--ask decision|action]   # 带来源登记，--ask 则记为问题
python3 dash.py task done <todo-id> "..." [--open URL] [--by-user "..."]   # 报告完成，等待用户确认 (--by-user 表示用户已确认)
python3 dash.py task <answer|confirm|reopen|invalid> <todo-id> "..."   # 用户对问题或完成报告的回答
python3 dash.py task unblock <todo-id> "..."   # 解除外部条件等待 (用 --prereq '<条件>' 设置)
python3 dash.py task <propose|approve|reject> <todo-id> ["..."]   # 动手前的执行方式及批准、驳回
```

### 会话

```bash
python3 dash.py sessions                             # 正在运行的会话
```

`task link` 是"本会话已着手这条待办"的声明，会把它推进到 `doing`。只关联真正在做的
那一条 —— `merge` 会关闭所有与该会话关联的待办，因此为以后准备的后续待办先不关联，
等真正着手的会话去关联。`--past` 用于关联已结束的历史会话，不改动待办状态。

会话参数可以省略：省略时 CLI 会退回到 `CLAUDE_CODE_SESSION_ID`，这是 Claude Code 为会话
派生的每个进程都设置的变量。

### 工作树与合并

```bash
python3 dash.py merge                        # 检查 → 拉入目标 → 测试 → 合并 → 释放
python3 dash.py merge --message "标题"        # 合并提交标题
python3 dash.py merge --test "npm test"      # 没有 tests/__main__.py 的仓库
python3 dash.py merge --no-test
python3 dash.py finish [--worktree PATH]     # 仅释放 —— 待办置为 done、停掉服务器
python3 dash.py statusline <会话> [--cwd PATH]
```

`merge` 会在把目标分支拉进工作树之后 **只跑一次** 测试，被测的那棵树就是将被合并的那棵。
如果因冲突中断，解决文件后 `git add`，再执行同一条命令即可接着走。合并后会把目标分支 push 到 `origin`（失败不影响合并，记录到 `logs/push-failures.log`），也不会
删除工作树 —— 那是 `ExitWorktree` 的职责。

### 初始设置与语言

```bash
python3 dash.py onboard [--skip]             # 是否仍需初始设置
python3 dash.py scan-history --days 7        # 过去每个会话一行摘要
python3 dash.py language [en|ko|ja|zh]       # 不带参数则打印当前值
python3 dash.py usage                        # 限额使用率与 token 趋势
```

## 与 Claude Code 的集成

### 会话上下文

钩子每个会话只注入 **一个** `<work-dashboard state="...">` 块，注入哪一个取决于看板状态。

| 状态 | 条件 | 注入内容 |
| --- | --- | --- |
| `classified` | 已有工作区，通过分支的 Jira ID 匹配 | 背景、目的、目标、注意事项、待办列表与范围约束 |
| `onboarding` | 一个工作区都还没有，且用户也没有拒绝过 | 初始设置流程 |
| `unclassified` | 其余情况 | 当前位置与分支、进行中的工作区，以及分类步骤 |
| `released` | 本会话认领的待办全部为 `done` | 提示把新请求作为新待办接收，而不是压在已完成的待办上 |

会话不再自行分类或登记待办 —— 待办关联由管理器完成。

### 钩子

所有钩子在任何失败下都静默 `exit 0`。绝不能因为看板出问题而导致会话打不开或文件改不了。
`exit 2` 只用在「拦截本身就是目的」的场景。

| 钩子 | 事件 | 作用 |
| --- | --- | --- |
| `hooks/dash_hook.py` | `SessionStart`、`UserPromptSubmit`、`Stop`、`SessionEnd` | 注册会话、追踪状态，并注入上面的上下文块 |
| `hooks/worktree_serve.py` | `Stop` | 改过的工作树若没有服务器在跑，则拦截并给出一个空闲端口(9081–9139) |
| `hooks/worktree_guard.py` | `PreToolUse`(`Write`、`Edit`、`NotebookEdit`) | 拦截 `~/work/` 主检出中的源码编辑。`ALLOW_MAIN_CHECKOUT=1` 可绕过 |
| `hooks/commit_scope_guard.py` | `PreToolUse`(`Bash`) | 拦截不带 pathspec 的 `git add -A` 与 `git commit -a`。`ALLOW_BROAD_COMMIT=1` 可绕过 |
| `hooks/md_lint.py` | `PostToolUse`(`Write`、`Edit`、`NotebookEdit`) | 用 `markdownlint-cli2` 检查本仓库中保存的 `.md` |
| `hooks/stale_base.py` | `UserPromptSubmit` | 当分支落后于 upstream 或基准分支时，每个会话提醒一次 |

`worktree_serve.py` 已经登记在本仓库的 `.claude/settings.json` 里，新克隆无需额外配置。
其余五个由 `./setup.sh` 以绝对路径登记到 `~/.claude/settings.json`，且路径要指向主检出而
不是工作树 —— 工作树在合并后会被删除。手工登记则是这个样子：

```json
{
  "hooks": [
    {
      "type": "command",
      "command": "python3 /绝对路径/work-dashboard/hooks/dash_hook.py SessionStart",
      "timeout": 2
    }
  ]
}
```

`dash_hook.py` 只接收事件名这一个参数，所以每个事件各加一条，只改最后那个参数即可。

### 状态栏

`~/.claude/statusline-command.js` 会调用 `dash.py statusline <会话> --cwd <路径>`，并把输出
画在用量条下面的第二行。

```text
Context ████░░░░░░ 42% │ Usage ███░░░░░░░ 30% │ Weekly ██████░░░░ 55%
[doing | tab-underline | :9092] 把看板的待办与工作树拆成子标签
```

方括号内固定为 **状态 | 工作树 | 端口**；缺失的部分会连同分隔符一起消失，三者都没有时
方括号本身也不出现。

### 开始待办

待办菜单里的 **开始** 会把该待办作为后台 `claude` 任务拉起。工作目录取该待办所在树里
工作次数最多的仓库；无法确定时用文件夹选择弹窗问一次，在那里拉起的会话会被记录，之后不再询问。

### 前置条件检查

`#id` 行按那条待办的状态判定；`确认:` 命令只能由详情弹窗里的 `确认` 按钮触发 ——
`POST /api/precondition-check` 只接收 `{todo_id, index}`，要执行什么由服务端从已保存的
条件文本里重新读取。

### 在弹窗里对会话说话

会话标签的输入框把 `{session_id, text}` 发到 `POST /api/session-message`。正在运行的
会话通过自己的 unix 套接字（`cc-socks/<pid>.sock`，与 Claude Code 跨会话 SendMessage
用的是同一条路）收到文字。pid 每次用 `claude agents --json` 查找，不保存 —— 守护进程的
spare 进程可能最终服务的是与注册时不同的会话。若 AskUserQuestion 选择框正打开，消息以
`now` 优先级送出，选择框像按了 Esc 一样关闭，这句话成为下一条输入；否则排在当前工作之后。
已结束的会话改用 `claude --bg --resume <session_id> "<text>"` 重新拉起。接收方把这句话
当作来自另一个会话的消息，所以在提交、推送等难以撤销的操作前会先确认一次。

### 在弹窗里回答决定

管理器持有的决定，会显示在提出它的会话当前所持待办的概览标签页、标题正下方 —— 选项按钮(键、标签、
说明、推荐标记)和意见输入框。会话没有持有待办的决定，在管理器标签页决定弹窗的「回答」里回答。
点选项只是选中，「发送回答」才把 `{id, choice, feedback}` 发到 `POST /api/decision-answer`。
服务器不经过 shell、以列表参数在后台运行 `manager.py answer-ui` 并立即返回 —— 唤醒已结束的会话并
确认送达最多需要 90 秒。弹窗随后轮询 `GET /api/decisions/<id>`，把管理器的 `answer_state` 用文字
显示(已送达、已交给管理器、未确认送达、原会话不存在)。与会话输入一样，只接受来自本机的请求。
已回答的决定折叠留在下方，可以重新回答。

### 在弹窗里回答权限请求

待办当前所属的会话卡在权限提示时，会显示在概览标签页的决定上方 —— 工具、命令全文(从会话 transcript
读取；管理器的预览遮蔽了机密并截断到 200 个字符)、目标路径、工作位置、已等待时间。管理器
`permission_gate` 钩子正在等待的请求(管理器 `state/perm/` 下的请求文件，最多 9 分钟)，选「允许」或
「拒绝」再点「发送回答」。`POST /api/permission-answer` 以列表参数调用
`manager.py perm-answer <id> yes|no`。只有会话、请求时间和(允许时)工具调用 id 与弹窗显示的一致才会
转交 —— 请求 id 只有 4 位，会被重复使用。显示的命令无法与请求对上时只能选拒绝。钩子已交给会话终端
提示的请求，显示在那里回答用的 `claude attach <id>` 命令；已结束的会话则说明权限提示也已消失。只接受
来自本机的请求，不会自动允许。

### 会话名称跟随待办标题

关联到待办的会话会得到与待办 **开始** 任务启动时相同的名称 `#<id> | <标题>`。关联待办时(`task link`,
或在网页上把会话归入工作区时)和修改标题时(弹窗、`task update`、摘要替换自动生成标题时),会给持有该
待办的所有会话重新命名:后台任务通过 `state.json`,存活的交互会话通过与消息相同的 unix socket 发送
`{"type":"control","action":"rename"}` —— 等同于在会话内执行 `/rename`。待办完成后名称变为
`#<id>(완료) | <标题>`,重新打开则去掉标记;只改最后关联的待办是它的会话。由其他进程关闭的待办由 `dash.py track` 在 5 分钟内同步。已经结束的会话会保留旧名称,直到重新打开并再次关联待办。

## 配置

| 项目 | 位置 |
| --- | --- |
| 数据库 | `~/.claude/work-dashboard/dash.db`，可用 `WORK_DASHBOARD_DB` 覆盖 |
| 主机与端口 | `server.py --host` / `--port`(默认 `127.0.0.1:9080`) |
| 界面语言 | 地球图标，或 `dash.py language`。保存在 `meta.language` |
| 显示偏好 | 明暗、看板列数、导航栏折叠 —— 保存在浏览器的 `localStorage` |
| 界面文案 | `static/lang/{en,ko,ja,zh}.json`，键完全一致，英语为兜底 |
| 设计 token | `static/css/app.css` 的 `:root` —— 间距、字号与圆角的唯一来源 |
| Markdown 规则 | `.markdownlint.json` |

## 数据模型

SQLite 由网页服务器、CLI 与钩子直接打开，中间没有进程代理。`connect()` 负责建表、开启
外键与 WAL。所有 `*_at` 列都是 ISO 8601 UTC 文本。

| 表 | 作用 |
| --- | --- |
| `workspaces` | 一个分支或 Jira 量级的工作，保存背景、目的、目标与注意事项 |
| `todos` | 待办。可以属于某个工作区，也可以不属于任何工作区 |
| `labels`、`todo_labels` | 标签描述待办的性质，一条待办可带多个 |
| `sessions` | Claude Code 会话，由钩子注册与更新 |
| `session_todos` | 会话认领的待办。会话所属工作区由此推导 |
| `worktrees` | 工作树历史，目录被合并或删除后仍保留 |
| `usage_samples` | 用量视图所依赖的限额与 token 采样 |
| `meta` | 单值设置与内部标志 |

## 项目结构

```text
work-dashboard/
├── dash.py               # CLI 入口 —— 只做解析、委派与输出
├── server.py             # HTTP 入口(http.server，无框架)
├── setup.sh              # 把钩子登记到 ~/.claude/settings.json
├── start.sh              # 后台启动、按日志分文件、保留七天
├── stop.sh · restart.sh  # 只处理本目录的服务器
├── serving.sh            # 服务器探测与停止的公共函数
├── app/
│   ├── constants.py      # 所有魔法数字都集中在这里
│   ├── db.py             # 连接、表结构、事务
│   ├── repositories/     # 按实体划分的存取与一致性规则
│   ├── sessions/         # Claude 会话的启动、消息、名称、对话与产出
│   ├── linking/          # 把请求和会话关联到待办
│   ├── tree/             # 待办谱系与树的组装
│   ├── worktree/         # 工作树、服务器、合并与释放
│   ├── manager/          # 管理器标签页及在页面上答复
│   ├── tasks/            # task 命令、开始、前置条件
│   ├── ranking/          # 队列、候选与下一个待办
│   ├── tracking/         # 关闭已完成的待办，整理搁置的待办
│   └── planner/          # 统筹单个待办的会话
├── hooks/                # Claude Code 钩子
├── static/               # ES 模块前端(无打包器)
│   ├── index.html        # 单页。不含文案，只带 data-i18n 键
│   ├── lang/             # en · ko · ja · zh，键集合一致
│   ├── css/              # app.css 定义 token，usage.css 只引用
│   └── js/               # boot、i18n、theme、layout、board、workspace、sessions、usage
├── tests/                # python3 -m tests
└── docs/superpowers/     # 设计文档与计划
```

## 测试

```bash
python3 -m tests
```

测试覆盖仓储层、服务层、CLI 与钩子，校验四个语言文件的键与占位符一致，并强制 CSS 的
间距与字号使用设计 token 而非裸像素值。界面行为检查在 `node` 下运行，由同名的 Python
测试调用。那些真正执行 `start.sh` 等脚本的测试会在 9900–9999 端口拉起服务器，界面不会
显示这一段端口。

## 设计文档

`docs/superpowers/specs/` 存放各阶段的设计与既定决策，`docs/superpowers/plans/` 存放实现
计划。

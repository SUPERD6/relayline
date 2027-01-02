# 高级：所有命令和开关集中一页

[English](advanced.md) · 中文 · 回到 [README](../README.zh.md) · 只看日常用的：[settings](settings.zh.md)

README 和 `ccx -h` 只给最短的路：安装、`ccx setup`、`ccx run`、`ccx show`。其余都在这一页。**一个都没删**：
下面每个命令、选项和配置项都照常能用，只是不放在默认路径里。本页内容以 `python ccx.py -h`、各命令的 `-h` 和
`config/tiers.toml`（ccx 0.8.2）为准；和本页不一致时，以它们为准。

## 标签怎么读

| 标签 | 意思 |
|---|---|
| **实测** | 这个选项或它的默认值有公开的测量结果，来源已链接或写明 |
| **实验性** | 已发布、默认关，或默认开但没在真实运行里测过；效果是 Unknown，或只测了一部分 |
| **已测不推荐** | 测过，候选没过门槛（或证据是 Unknown）；留着供复现 |
| **普通功能** | 日常辅助或管线，不对效果做任何声明。调用真实服务或 CLI、但从没在真机上跑过的路径（只有假 CLI、回放样本，或没实际跑过）改标**实验性**，和 [STATUS](STATUS.zh.md) 的“仅假 CLI”“未验证”清单一致；一行里只有一部分没验证的，写明是哪一部分。不调用任何外部服务的本地管线（报告、摘要、`--dry-run`、worktree 起点、输出格式、就绪检查）即使 STATUS 把它列为仅工程检查，也仍标普通功能 |

Pass / Fail 的说法沿用[功能详解「实验性、已测不推荐」](features.zh.md)和[实测](measured.zh.md)。它们是旧代码上的历史结果，
不是对今天 main 的测试。

## 在哪里设置

- `ccx -h`：日常命令。`ccx advanced`（等于 `ccx -h --all`）：所有分组。`ccx dev`：开发者命令（`ccx dev trial` 就是
  `ccx trial`）。`ccx <命令> -h`：单个命令的完整说明。`ccx --version`。
- `ccx config list | get | set <键> <值>` 改下面表里的键，写进你的个人配置（`~/.ccx/config.toml`，或 `CCX_CONFIG`
  指向的文件）。默认值在 `config/tiers.toml`；`<hub>/ccx/tiers.toml` 用同样的结构，只写你要改的键。`config set`
  不认识的键（分级表、角色表、provider、`[review] also` 等）直接改这个文件。
- 项目级设置：项目里的 `.ccx/`（`ccx project init`）、`.ccx/roles.toml`（角色；默认值只能比你的严）、`.ccx/autonomy.toml`
  （项目只能把自主档位调低）。

## 命令

### 日常（`ccx -h` 显示的）

| 命令 | 做什么 | 标签 |
|---|---|---|
| `setup` | 引导首次运行：check、hub、init、sync（先问）、doctor、selftest。`--yes`、`--hub` | 普通功能 |
| `doctor` | 检查安装、登录和接线。`--verbose`、`--codex-lead`、`--person-check`（[Windows Hello](grants.zh.md#本人验证windows-hello)，实验功能）、`--backfill-kinds`（一次性，见下） | 普通功能 |
| `doctor --self-check [AGENT]` | 让 Claude Code 和 Codex 对着本机的假服务各跑一遍：参数、回答、只读限制；不用登录，不花额度 | 实验性 |
| `doctor --codex-rule` | 打印一条规则，让沙箱里的 Codex 主导能在沙箱外运行 ccx | 实验性（还没在真实运行里核对过） |
| `run` | 把一件事交给另一个智能体（全部选项见下） | 实测：见[实测](measured.zh.md) |
| `show` | 查看一次运行：`--full`、`--wait [秒]`、`--any`（多个 id） | 普通功能 |
| `resume` | 在同一个子会话里接着做。`--bg --wait`、`--env-fixed`、`--model --effort`、`--review`、`--reviewer`、`--check`、`--tier`、`--no-escalate`、`--no-fallback`、`--budget`、`--max-usd`、`--max-tokens`、`--namecheck`、`--from`、`--brief-file`、`--image`、`--user-task-file`。保留已记录的子任务设置、子任务预算、`--no-escalate` 和 `--context off`。要改时用 `--subagents auto\|off\|N`（`--no-subagents` 等同 off。只有原生 Codex 接收并发数，Claude 只控制开关）、`--budget USD`、`--auto-escalate`（恢复本机升档设置）或 `--context auto\|on\|off`（只有重开会话时才会分享主会话最近的工作）。 | 普通功能。手动续跑时保留和修改这几项限制仍属实验性，只用假 CLI 验过。 |
| `stop` | 停掉正在跑的委派（整棵进程树）。`--wait`。只有确认进程已经退出才算停了；确认不了就返回 `status: stop_unknown`、退出码 2，并写明下一步查什么（#1340）。`--abandon`：不再管这个运行，记成 `abandoned`。进程号已经登记的子智能体会继续跑，还没登记的会取消或结束（实验性，只用假 CLI 测过） | 普通功能 |
| `undo` | 把可写运行改过的文件放回去，已经收进项目的就从项目里撤；不带 `--apply` 只演练；`--wrong` 同时记一个判定；`--piece` 用于合并批次的运行；运行本身或接续它的运行还在跑时，在副本里的 `--apply` 会被拒绝（先 `ccx stop`；不带 `--apply` 的预演照常，并说明这一点；#888） | 普通功能 |
| `ui` | 实时页面：打开[聊天页](chat-page.zh.md)（实验性）：`--project`、`--no-open`、`--port`，`--window` 开成单独窗口，`--icon` 在 Windows 桌面放图标，`--chat --demo` 用虚构数据。`--overview` 打开总览，聊天页上也有按钮；`--days`、`--export FILE`、`--demo`、`--keep` 说的是总览；`--workbench` 改开[工作台](workbench.zh.md)，回复、验收、退回先预览、第二次点击才写（实验性） | 普通功能（`--workbench` 为实验性） |

### 记忆和上下文

| 命令 | 做什么 | 标签 |
|---|---|---|
| `mem` | 共享记忆：`add`、`verify`、`search`、`stale`、`delta`、`show`、`status`、`compact`、`kinds`、`report`、`suggest`、`suggestions`、`accept`、`reject` | 普通功能；“照项目笔记做”的效果有实测（[seven-cores A/B](research/2026-10-24-seven-cores-ab.md) §2.1：9/9 对 0/9，3 个任务；经启动钩子的 hub 记忆未测） |
| `handoff` | 把接力棒交给另一个主导：`--to`（必填）、`--by`、`--file`、`--next`、`--title`、`--from-transcript`（从旧会话文件拼出来；配 `--session`、`--skip-session`、`--no-model`、`--max-chars`）、`--unfinished`（只读：列出这个文件夹 72 小时内断在半路的全部活）、`--cwd`；`--minutes`、`--difficulty`、`--risk` 只在开了 `lead.model_by_task` 时有用 | 普通功能 |
| `ctx` | 每个子智能体都读的项目上下文文件：`show`、`add`；新建用 `project init`（`ctx init` 效果相同，不推荐） | 普通功能 |
| `project` | 项目层（`.ccx/`）：`init`、`status`、`compact` | 普通功能 |
| `fresh` | 把一段很长的对话交给同一工具的新对话：`--as`、`--session`、`--note`、`--no-model`、`--max-chars`、`--launch`；`--minutes`、`--b`、`--risk` 只在开了 `lead.model_by_task` 时才有用 | 普通功能；按任务选模型那部分是已测不推荐（Unknown） |
| `inbox` | 不推荐（直接把文件路径给会话）。把用户给你的文件或邮件存进 `.ccx/inbox`，加一行日志：`--file`、`--name`、`--by` | 普通功能 |
| `skills` | `find`（搜共享库）、`install`（`--apply`、`--replace`）、`stats`；`antigravity on`、`off`（`--apply`）：[给 Antigravity 装技能](install.zh.md#give-work-out-from-antigravity) | 普通功能；`antigravity` 实验性（Linux 上真的 `agy` 接假模型） |

### 账目和报告

| 命令 | 做什么 | 标签 |
|---|---|---|
| `verify` | 记录你的判定（`--ok 1/0`、`--note`、`--reason`、`--dismiss`）；抽查和扫描选项见下 | 普通功能 |
| `stats` | 按智能体和档位看 token 与用时：`--summary`、`--days` | 普通功能 |
| `report` | 静态 HTML 看板；`--days`、`--out`、`--no-lead`、`--publish`、`--include-evals`；`--daily [日期]`（加 `--tz`、`--quota-events`、`--quota-workspace`、`--quota-split`、`--real-use`）写某一天的一页 Markdown | 普通功能；只有 `ccx trial` 量出来了才显示节省 |
| `quota` | 按节奏看订阅额度：`--probe`、`--refresh`、`--backfill` | 普通功能（探测显示）；按读数路由为实验性（只有假 CLI 和回放样本） |
| `lead` | 主导每一轮重读多少：`--breakdown`、`--cache`、`--suggest`、`--hours`、`--limit`、`--session`；`--hint`、`--threshold`、`--as` 给钩子用 | 普通功能 |

### 智能体之间（开着的会话互相调用）

| 命令 | 做什么 | 标签 |
|---|---|---|
| `peek` | 只读查看本项目里另一个工具的开着的会话（`--session`、`--turns`、`--max-chars`、`--json`、`--cwd`） | 普通功能 |
| `board` | 看未读的对话板消息：`--as`、`--thread`、`--all`、`--limit`、`--peek`、`--init`、`--sync`、`--force`、`--cwd` | 普通功能 |
| `say` | 给其他开着的会话留言：`--to`、`--file`、`--thread`、`--from`、`--now`、`--codex-thread`、`--wait`、`--resume`、`--cwd` | 普通功能；Codex 桌面应用里的 `--now` 实验性（没实际跑过） |
| `reply` | 回复一条对话板消息：`--file`、`--from`、`--cwd` | 普通功能 |

### 进阶（工作队列、hub、多个项目、接线）

| 命令 | 做什么 | 标签 |
|---|---|---|
| `q` | 项目的工作队列：`add`、`hold`、`decide`、`ls`、`tree`、`budget`、`done`、`accept`、`run`、`resume` | 普通功能。队列问答和执行（`hold`、`decide`、`run`、`resume`、`accept`）为实验性功能，只用假 CLI 测过。 |
| `init` | 创建共享 hub：`--hub`、`--snapshot`、`--external-sync`、`--force` | 普通功能 |
| `projects` | 你的项目目录：`scan`（`--root`）、`show` | 普通功能 |
| `where` | 一句话说的是哪个项目：`--limit` | 普通功能 |
| `intake` | 不推荐（直接把 issue 链接给总管会话）。你在自己的私有 GitHub 仓库里提 issue 当任务：`status`、`list`、`pull`、`ask`、`done`（`--pr`、`--branch`、`--cost`、`--unverified`、`--close`） | 实验性（需要 `intake.github`；没在真实仓库上验证过） |
| `sync` | 把技能、记忆、钩子、MCP 接进两个工具；Windows 上 PATH 里只有 `ccx.cmd` 时，再补一个 Git Bash 认的 `ccx`（`command`）；不带 `--apply` 只演练；`--only skills,memory,hooks,mcp,command` | 普通功能 |
| `config` | `set`、`get`、`list` | 普通功能 |
| `mcp add`、`mcp status`、`mcp remove`、`mcp config` | 用各家自己的命令，把这个文件夹的项目经 MCP 接到这台电脑上的 Claude Code、Codex、Antigravity，并看能不能用；`config 名字` 打印给别的软件用的那一段；不带 `--apply` 只演练；`--jobs look`（默认）、`read`、`write`，`--check 名字=命令`，`--max-usd`（[说明](mcp-jobs.zh.md#接入)） | 实验性 |
| `uninstall` | 移除 ccx 的钩子和标记块，以及 `ccx sync`、`ccx skills install` 和 `ccx skills antigravity` 自己建的技能链接、`ccx sync` 和 `ccx mcp add` 登记的 MCP 服务；后来被改过的、没有记录的留着并点名。它不删记录：最后列出还留着什么（你的 hub、设置的备份、各项目里的 `.ccx` 文件夹、程序本身）、在哪、怎么删；不带 `--apply` 只演练 | 普通功能 |
| `repair` | 重算修正计数方式之前写下的账本行；不带 `--apply` 只演练 | 普通功能 |
| `agents` | 每个智能体 CLI：厂商、能做什么、测过的版本 | 普通功能 |
| `models` | 每个工具现在用哪个模型；`use 新模型 --for 旧模型`（`--agent`）、`back`（`--agent`）、`--check`（去问各工具有没有新型号）、`--json`：见[功能详解](features.zh.md) | 实验性（只做过工程检查） |
| `ability` | （`set` 不推荐：不影响路由，选模型用 `run --to` / `--model`）按任务看模型证据和你的偏好：`show`、`rebuild`、`set 厂商.模型 任务 prefer\|avoid\|clear`、`--json`；只作参考 | 普通功能（偏好暂时不影响路由） |
| `roles` | 可选的角色分配：`show`、`set`、`unset`、`--cwd`、`--project`、`--ability` | 实验性（只有假 CLI）；默认为空 |
| `relay` | 额度接力：`capture` 和 `continue`（`capture`：`--hook`、`--source`、`--session-id`、`--goal`、`--progress`、`--next-step`、`--check`；`continue`：`--to`、`--budget-seconds`、`--old-stopped`、`--launch`、`--force-unconfirmed`、`--check`、`--use-packet-check`、`--check-timeout-seconds`；两者都有：`--cwd`、`--git-timeout-seconds`） | 实验性，需主动开启；不推荐：改用 `ccx run --carry-on`（见 [relay](relay.zh.md)） |
| `ask` | 快速只读的第二意见（`--to`、`--from`、`--cwd`、`--brief-file`、`--model`、`--effort`、`--no-fallback`：硬钉住，不换型号、不转别家，不行就直接报错） | 普通功能 |
| `now` | 只读显示本项目未完成的事 | 实验性 |
| `held` | 列出 ccx 停下来等本人看一眼的事，以及该看哪个文件；`--ok`：看过了，可以继续（留给本人在终端里输入，[能认到什么程度](threat-model.zh.md#仓库自带的设置)）。`--kind`、文件夹：只管那一类、那一处；`--lang zh\|en`：用哪种语言问 | 普通功能 |
| `walk` | 审查之前把改过的网页照步骤点一遍，每步留一张截图：`set --start 命令 --url 地址`（留给本人在终端里设）、`off`、`show 运行编号`；什么都不写：看这个项目设了没有。要在 ccx 旁边装 Playwright（[walk.zh.md](walk.zh.md)） | 实验性，不设置就不开 |
| `demo` | 用虚构数据看 `ccx ui` 的总览，不需要账号：`--no-open`、`--port`、`--export`、`--dir`、`--keep`、`--workbench`（实验性） | 普通功能 |

`ccx q run` 和 `ccx q resume` 在把每块活记为开工、给拆分后的几块保存共用上限时，都会重新核对 `[run] max_usd`。
例如第一块运行时，你把默认上限从 10 美元降到 5 美元，下一块没单独设过上限，就按 5 美元算。
如果原命令带了 `--max-usd 8`，当时因为低于 10 美元才放行，现在就会跳过这一块。确实要提高到 8 美元，重新输入命令确认即可；已经按 8 美元开过工的那块，会直接按 8 美元接着做；重新输入以后才调低默认值的，也一样。
修改默认值不影响已经开工的块，也不替换明确指定过的上限。后来给整单指定更低的上限时，原本有独立上限的子项也要遵守，
包括原来设为 0（不限）的子项。如果另一项导致整组没能保存新上限，按旧值会超出新上限的子项会跳过。

选择执行工具期间新记入的费用也算在内。花完上限的任务会标为 `blocked`，可以用 `ccx q run --retry 编号 --max-usd 金额`
指定更高的上限后继续。只是在等其他子项释放预留金额的任务仍是待办。每项开工都需要能锁住 hub 里的 `settings.lock`，
没写 `--max-usd` 也一样。拿不到锁就不开工，不消耗重试次数。等锁释放、目录可写且文件系统支持加锁后，再运行队列即可。

`ccx q hold q1 --question "保留旧解析器吗？" --options yes,no` 让这一块等到有人回答再派发。
不限制选项就省略 `--options`。`q ls`、`q run` 和 `ccx ui` 都能看到问题。用问题编号回答，例如
`ccx q decide q1.1 --answer yes`。首次答案会保留，重复同一答案会成功，改答会报 `answer_conflict`。
再运行 `ccx q run`，这块满足派发条件时，简报会带上问题和答案。
问题未答时，连 `ccx q done q1 --ok 0` 也会被拒绝。先用 `q decide` 回答，再用 `q done` 判定。

`ccx q nod` 是对现在没做完的每一块一次点头，某一块自己拆出来的小块也算。之后 `ccx q run --bg` 一块块做下去，不再问；
重启后再运行它，照样算数。没做成的会再试，并告诉它前面试过什么、为什么不行；点没点头都一样，一块最多叫 AI `defaults.queue_failure_limit` 次（3 次），
连着两次同一个错就停。AI 每做完一轮算一次，一次运行里换更强的模型、换另一家接着做也算，ccx 突然没了之前已经做完的那一轮也算（会先把它的检查补跑一遍，再决定还叫不叫 AI；检查过了就只补还欠的那次审查，不再让 AI 从头写一遍。前提是文件还和那个 AI 留下的一样，项目在 git 里，而且它没改过检查自己要跑的脚本）；做到一半被打断或被你停掉的、问你问题的那一轮不算，碰到额度用完、没登录的不算（同一次运行里在那之前失败过的照算），那个型号用不了、同一次运行里换了别的型号接着做的也不算；审查以后照意见改的那一轮，算在被审的那一次里。缺了只有你知道的东西，它会问：问题和别的问题显示在同样的地方，其他块照做；你在网页上或用
`ccx q decide` 回答以后，它在原来的对话里接着做，不会先叫更强的模型替你猜着做完。在原来的对话里接着做的，还有最后那次再试，不会退回比它用过的更弱的型号。你开跑过、自己跑到头的单子，剩下的都在等回答
或等补审（`review.late`）、或等你同意 AI 第一次改这里的文件（`ccx held 文件夹 --kind first --ok`；在网页上或 `ccx run` 开工前同意的，不会叫它开始）时，等的东西一到，ccx 自己再跑一次 `ccx q run`，你当时写的 `--max-usd`、`--max`、`--lanes` 照旧。
你停掉的、带 `--once` 跑的、窗口被关掉的不会；里面有按量付费的、或者可能派给按量付费的，也不会，要你自己再跑。要改文件又只能共用项目文件夹的块
（有没提交的改动，或者不在 git 里），点没点头都一块一块轮着做；点过头的，只读但带检查的块也不和它们同时跑。额度用完不算一次，点没点头都一样。点过头的单子里，点了名的那家包月快用完（用量过了 `quota.avoid_above`，
出厂 80%）、用完后会或可能会接着扣钱时，还没开工的块也换一家开工，和做到一半额度用完时一样，回执里写明跳过了谁（`passed_over`）；别家也接不了的，`ccx q ls` 写明在等哪家的额度、等到什么时候。点过头的单子里，要改文件的块不用等前一块被收下：前一块是在自己的副本里做的、检查通过、别家的 AI 审过没发现问题（或者是两家先后写的，各审了对方那段都没发现问题，见[补审](late-review.zh.md#in-a-list-you-said-yes-to)），后一块就在一个已经带着那份改动的新副本里开工（前面有几块就先并到一起），
`ccx q ls` 在它那一行写 `built on q1, lands after`（接着 q1 做的，排在它后面收）。最后 `ccx q accept --all-ready` 按先后一次收下，后一块不会丢下前一块单独进来。所以你退回前一块的话，接着它做的那些也收不了，要重做；除非前一块在它自己的副本里改好（`ccx resume`）再收下。
照旧要等的：没有检查、没审、只有自己那家审过、审出问题、「没核实」、被判不对、之后又改过的，还有和另一块也要用到的活改了同一处的。因此有别的块在等的那一块总会审一遍，哪怕单看它的改动不用审：至少多叫一次 AI，审出问题时还有一轮修改和一次复审。
你点头之前就做完的也算：单子跑到一半再 `ccx q nod` 一次，认的是那时已经做完的各块（输出里的 `goes_on_from`）。
带 `--gate`、设了 `[worktree] base = "upstream"`、前一块和别的块共用一个会话（`--lanes`）、只读的块、自己指定了分支（`from_branch`）的块，都不这样做。`ccx q run` 的输出里 `list` 写明什么时候再运行
（`next`：`now` 现在、`at` 到某个时间、`no` 不用，`why` 是原因）。之后新加或改过的块要再点一次，对这一批
`ccx stop` 以后也要再点；`ccx q nod --off` 是收回点头，队列又变回有什么就做什么。`ccx stop --all` 停的是那一刻在跑的几批：
当时没在跑的一批，点过的头还在，`ccx stop --lift` 以后你再跑 `ccx q run` 就接着做。还没同意 AI 改这里的文件时，`ccx q nod` 当场就说（`first_change`），并给出要你输入的那一行；在那之前只做只读的块。
该审、但审的几家都没额度没审成的块，`ccx q ls` 和 `ccx q accept` 会写 `not reviewed: ...`，照旧能收下。合进主分支、调高花费上限、删除，还有在
L0 的项目里改文件，都不算在里面。开着 `run.go_on` 时，ccx 会自己再跑 `ccx q run`（[go-on.zh.md](go-on.zh.md)）。
实验性：只用假 CLI 跑过。

### 维护（`ccx -h --all` 只列名字）

| 命令 | 做什么 | 标签 |
|---|---|---|
| `task` | `status`、`resume`（`--same`、`--from`）有断点的任务 | 普通功能 |
| `send` | 一般用 `say --to codex --now`；也可以这样用：推进指定的某个 Codex 对话：`--to codex`、`--thread`、`--list`、`--wait`、`--force`。`say --now` 的内容进对话板、按对话板消息包装（接收方当数据看），agent 写的受机器轮数上限约束；`send` 原样推送、不进对话板。`say --now` 在 Codex 桌面应用里实验性（没验证）：要推到桌面应用窗口用 `send` | 普通功能 |
| `plan` | 拆任务：`size`、`check`、`template`、`record`、`show` | 普通功能 |
| `batch` | 跑一个计划文件：`--lanes N`、`--merge`、`--no-merge`、`--force`、`--approved`（L0 下你点头之后）、`--from` | 普通功能；`--merge` 实验性，`--lanes` 已测不推荐当默认 |
| `route` | 哪个智能体、模型、强度来做，要不要派：只印用谁、为什么、大约多少钱；`--full` 印全部字段 | 普通功能 |
| `propose` | 同上，做成一个让人点头的提议（`--no`、`--stats`、`--days`） | 普通功能 |
| `way` | 一件事，一到两个做的人：`--with`、`--check`、`--yes`（约两倍花费）、`--dry-run`、`--stats`、`--days`、`--include-evals`、`--risk`、`--kind`、`--label`、`--brief-file`、`--cwd`、`--from`、`--force`。结果里：`usd` 是列出的各步之和；ccx 另起了不算步骤的运行时（审查、审查返修前的那一轮），`cost_chain.ae_usd` 是整条任务的总花费（里面的 `missing_cost_n` 是用了 token、或跑过但没报用量、且没有价格的尝试笔数，这时金额只是下限；没启动的、或服务方当场拒绝（额度、认证）且没用量的尝试不算；`ae_usd` 为 null 时计数至少是 1；没有运行记录时按账本行数：行上没有价格的按它的全部尝试数，可能数到没启动的；行上有价格的按它的 `ae_unknown` 数没价格的尝试；这时 `cost_chain.cost_from_rows_only` 写明有几次运行是这样数的）。`cost_chain` 这项输出是实验性的，还没用真实 CLI 跑过 | 普通功能；`--risk visible` 已测不推荐（[数字](features.zh.md#实验性已测不推荐)；改用 `run --review on`） |
| `discuss` | 多个模型的简短讨论：`--with`、`--rounds`、`--tier`、`--dry-run`、`--confirmed`、`--bg`、`--show`、`--list`、`--context-file`、`--question-file`、`--cwd`、`--from` | 普通功能 |
| `turn` | 每轮钩子的那一行：`--as`、`--threshold` | 普通功能 |
| `sum` | 跑一个命令，只留一个简短摘要：`--kind`、`--max-chars`、`--shell`、`--ask` | 普通功能 |
| `archive` | 归档已结束的会话：`--older-than`、`--apply`、`--restore` | 普通功能 |
| `autonomy` | 总管档位：`set [L0\|L1\|L2] --project --auto-merge`、`merge 运行ID --apply` | 普通功能（默认 L1）；`--auto-merge` 和 L2 为实验性（L2 自动合并的端到端没验证） |
| `selftest` | 测每个已安装的智能体：`--agents`、`--provider` | 普通功能；`--provider` 用于 Kimi、GLM、Qwen、OpenRouter 时实验性（没真跑过；只有 DeepSeek 真跑过） |

### 开发者（量 ccx 自己；也可以写成 `ccx dev <命令>`）

| 命令 | 做什么 | 标签 |
|---|---|---|
| `trial` | 一周里一半自己做、一半委派：`start`（`--days`、`--rate`、`--note`）、`stop`、`tag`、`report`（`--markdown`） | 普通功能 |
| `ab` | `done --ok 0\|1 AB编号`：关闭一个 A/B 自己做的样本 | 普通功能 |
| `bench` | 路由用的公开基准数据：`sources`、`refresh` | 普通功能 |
| `improve` | 不推荐（改进项走 GitHub issue）。给技能或工具记一个问题和修法：`add`、`list` | 普通功能 |
| `namecheck` | 查改过的 Python 函数里没有任何作用域定义的名字：`--run`、`--base`、`--json`；命中退出码 1 | 实测：见[配置注释](../config/tiers.toml)（本仓库和标准库 0 误报，r5 文件里唯一一次命中是真 bug） |

## `ccx run`：全部选项

多数运行只要任务、`--check`，偶尔加 `--mode`、`--worktree`、`--bg`。其余是用来控制的。

| 分组 | 选项 | 标签 |
|---|---|---|
| 任务 | `brief ...`（或 `--brief-file`、标准输入）、`--image 文件`（[图](features.zh.md#给它看一张图)）、`--user-task-file`、`--label`、`--cwd`、`--project`、`--rules-ok`、`--after 编号`（同一件活的下一段，换一家或换读写方式）、`--carry-on 哪家[:会话]`、`--old-stopped`、`--not-agent 编号`（接着做停在这里的一段对话，见[功能](features.zh.md)） | 普通功能；`--image` 和这四个实验性（假 CLI；`--carry-on` 另在真的 Claude Code、Antigravity 会话上各试过一次） |
| 做什么、在哪做 | `--mode read\|write`、`--also 文件夹`（实验性：[两个仓库](features.zh.md#一件活改两个仓库)）、`--worktree`、`--no-worktree`、`--base head\|upstream`、`--from-branch 名字`、`--branch 开头`、`--new`、`--fork`、`--seat 名字`、`--mcp` | 普通功能。`--from-branch`、`--branch`、`--seat` 实验性（仅用模拟 CLI 验证） |
| 验收 | `--check CMD`、`--review auto\|on\|off`、`--reviewer 哪家[:型号[:强度]]`、`--namecheck warn\|fail\|off`、`--strict-brief` | `--reviewer`（目前只用假 CLI 测过）和 `--strict-brief` 实验性；其余普通功能 |
| 后台 | `--bg`、`--wait 秒` | 普通功能 |
| 谁来做 | `--to`、`--from`、`--provider`、`--role`、`--model`、`--effort`（只和 `--model` 或 `--provider` 一起才生效）、`--tier T0..T4`、`--tradeoff save\|balanced\|fast\|cheapest`、`--no-escalate`、`--no-fallback`（只拦转别家，这次运行以后每次 `ccx resume` 也算，不拦换型号；`ask --no-fallback` 两样都拦） | `--tradeoff save` 是发布的默认值（没有测量把它和其他档位比过）；`--role` 实验性（角色：只有假 CLI）；`--provider` 用于 Kimi、GLM、Qwen、OpenRouter 时实验性（已适配，没真跑过；只有 DeepSeek 真跑过）；额度用完时默认切换到另一个智能体（`--no-fallback` 可关，该选项本身仍是普通功能）实验性（真的额度用完时换过一次，Antigravity 换到 Claude，当时还没写任何文件；其余只有假 CLI）；其余普通功能 |
| 路由评分表 | `--files`、`--independent-parts`、`--coupling`、`--clarity`、`--risk`、`--novelty`、`--b`、`--minutes`、`--kind` | 普通功能 |
| 上限 | `--budget 美元`（它自己的子智能体）、`--max-usd 美元`（整件活，接着做的也算）、`--max-tokens 数量`（同上，按 token 算）、`--allow-subagents`、`--no-subagents`、`--subagents auto\|off\|N`、`--parallel` | 普通功能；`--budget`、`--allow-subagents`、`--subagents`（它自己的子智能体上限）实验性（没实际跑过，F11 没触发）；`--max-tokens` 实验性（只用假 CLI 测过） |
| 上下文 | `--context auto\|on\|off`、`--user-words-file 路径` | `--context` 实测，按设计是最好情形（任务专门要用到主会话上下文；一次 A/B，42 对；[共享上下文 A/B](research/2026-10-25-shared-context-ab.md)，见[实测](measured.zh.md)）；`--user-words-file` 实验性 |
| 自主和队列 | `--autonomy L0\|L1\|L2`、`--approved`、`--proposal`、`--task`、`--step`、`--quota 智能体=已用`、`--force`、`--again`（同一件活还在跑也再跑一份；和 `--carry-on` 一起用时，那段对话已经有运行接过也再接一次）、`--no-ab` | 普通功能（L0/L1）；`--autonomy L2` 实验性（自动合并的端到端尚未验证）；`--quota` 实验性（额度排序和改派：只有假 CLI 和回放样本） |
| 先看看 | `--dry-run`：显示会试哪几档；什么也不跑 | 普通功能 |

上面表里没写的其他命令选项：`ccx q add`（`--brief --dep --parent --check --minutes --mode --from-branch --kind --to --budget --request-id --again --plan`）、
`q ls`（`--gate --long`）、`q run` 和 `q resume`（`--max --once --lanes --gate --from --force --bg`）、`q accept`（`--all-ready --check --dry-run --into-protected`）、
`q done`（`--ok --note`）、`q confirm`（`--all --ok --code`）、`q nod`（`--off`）、`verify` 的抽查（`--sweep --after-h --sample --list --days --project --state --include-evals
--builtin --b --agent-id`）、`route` 和 `propose`（`--lead --ctx-files --ctx-tokens --lead-ctx --turns-left --requests
--needs --quota`）。除 `route` 和 `propose` 的 `--quota` 是**实验性**（额度排序：只有假 CLI 和回放样本）外，都是**普通功能**，详见 `ccx <命令> -h`。

队列里的写活做完了却没有任何证据（验收没通过、独立审查没通过、你也没下结论）时，记为 `unverified`（未验证），不再记为 `done`（#1339）：依赖它的块继续等，`q ls` 和 `q run` 会列出它。`q accept` 用同一个判断，两边结论一致：验收虽然通过、但可能跑到了任务文件夹里新出现、改过或说不清来历的程序（[#774](threat-model.zh.md)），对两边都不算证据；这时 `q ls` 会写明是哪个程序，后面的块会写明在等谁。`q accept --all-ready` 不收未验证的块，也不收[检查没测到改动](check-baseline.zh.md#检查没测到改动的活)的，会在 `left_unverified` 里列出来；你放到一边的块（`ccx verify <run_id> --dismiss`）也不收，列在 `left_aside` 里，点名收它照样收。读过它的 diff 后用 `ccx q accept <id>` 接受它（在 worktree 里做的会顺带合并分支）；只读的块、验收或审查通过的块照旧记为 `done`。**实验性**（只用假 CLI 跑过）。

## 配置项（`ccx config set <键> <值>`）

默认值是 `config/tiers.toml` 里发布的值。

### 路由和谁来做

| 键（默认） | 作用 | 标签 |
|---|---|---|
| `routing.mode`（`auto`） | `off`：ccx 不派新活；审查、`ask`、`discuss` 和对话照常。`--force` 可绕过 | 普通功能 |
| `defaults.tradeoff`（`save`） | `save`、`balanced`、`fast`、`cheapest`，或 0..1 旋钮 | `save` 是发布的默认值（没有测量把它和其他档位比过） |
| `policy.picked`（空） | 你为所有活选的档位；预先授权这一档会派的活；空 = 先提议 | 普通功能 |
| `routing.require_ready`（`true`） | 优先已安装且有本地登录证据的 CLI | 普通功能 |
| `routing.auto_paid`（`false`） | 按量付费的那家只在你点名，或者写进 `[review]` 当审查者时才用；`true`：密钥放好以后，`--to auto` 也可以选它（不超过它的 `daily_usd`） | 实验性（只用假程序测过） |
| `routing.default`（`auto`） | `self_first`：先自己做的派活门（[self-first](self-first.zh.md)） | 实验性（未实测） |
| `routing.small_self`（`true`） | `route` 和 `propose` 建议小活自己做；点名交给谁的照派（[小任务](small-tasks.zh.md)） | 2026-12-26 起默认开，维护者看 pg1 的结果定的；「1 个文件」这个界线没测过 |
| `routing.small_self_by`（`files`）、`routing.small_self_files`（1） | “小”按什么量：文件数，或 `cost` | `cost`：实验性 |
| `routing.small_self_overhead_usd`（0.035）、`routing.small_self_quota`（0.9） | `cost` 的门槛，和用到多少额度后小活照旧委派 | 实验性（0.035 是 pg1 账本中位数） |
| `routing.small_self_run`（`false`） | 对主导拒绝小活的 `ccx run`；`--force` 可绕过 | 实验性 |
| `routing.strict_escalate`（`false`） | 没验收的写入或严格接口跳过最便宜的一档 | 实验性 |
| `routing.self_check`（`true`） | Claude Code 或 Codex 更新后，先离线查 ccx 还认不认得它；没过的在查过之前不派新活（[细节](features.zh.md#命令行更新后自检实验性)） | 实验性（假程序测过；真工具不登录，在 Linux、GitHub 的 Windows 和 macOS（只有 Codex）上查过） |
| `routing.find_models`（`false`） | 每天开会话时问一次官方工具有没有新型号；只说一声，不会自己用上 | 实验性（只用假程序测过） |
| `routing.cold_start`（`false`） | 候选都没有学到的结果时，首档从 `[cold_start]` 查 | 实验性（阈值是暂定值） |
| `defaults.ab_self_rate`（0，即关），环境变量 `CCX_AB_RATE` | 可派任务里让主导自己做、用来量节省的比例；0 = 关 | 普通功能 |
| `defaults.max_escalations`（1） | 验证失败后最多再升几档 | 普通功能 |
| `defaults.crash_fallback`（`["claude", "antigravity"]`） | 程序没给结果就断掉时，换另一家接着做，一件活连返修在内每家只轮一次，只在写了名字的几家之间换（`true` 都换，`false` 不换）；额度用完时，除了 Claude、Codex，也问这几家。Antigravity 要先在 `tiers.toml` 里填上型号（和这件活同一档或更高）才接得了 | 实验性（Claude 和 Antigravity 真跑过，人为切断，每个方向三件小活；其余只用假 CLI 测过） |
| `defaults.capacity_fallback`（`true`） | 跳过容量不足的模型，自家最多换两次，再换别家 | 实验性（模型忙时切换：只用假 CLI 测过） |
| `defaults.focused_retry`（`false`） | `--check` 没过后的重试续同一会话，带上失败输出 | 实验性（r6a 里这类重试很慢；等实测一轮） |
| `defaults.max_parallel`（3） | `ccx batch` 的并行子智能体数 | 普通功能 |
| `defaults.queue_failure_limit`（3） | 一个条目最多叫几次 AI，做成之前一直累计：每做完一轮算一次，换更强的模型也算；连着两次同一个错马上停。结果有 `retry` 时，下次 `ccx q run` 自动重试。手动接手前，先等队列停止，再用 `ccx q done ID --ok 0` 停掉自动重试（也会把已有运行记为做错）。停掉后不能用 `--retry` 放回队列，手动完成后用 `ccx q done <id> --ok 1`。未手动停止的条目达到上限后保持 `failed`，要再试一次用 `ccx q run --retry ID --force --reason "一行原因"`。用 `ccx stop` 停下的条目不算失败：保持 `blocked`（`why: stopped`），等它的条目也继续等，`q run` 和 `q resume` 都不会再启动它；要接着做就点名：`ccx q run --retry ID`（不用别的选项），在停下时的那个会话里接着做。这里的 `--force` 还会绕过 `routing.mode=off` 和 `self_first`。 | 实验性（只用假 CLI 测过） |
| `dispatch.cheap_first`（`false`） | 先用便宜档试，需要独立的 `--check`（[dispatch](dispatch.zh.md)） | 实验性 |
| `lead.claude`（`opus`）、`lead.codex`（`gpt-6.1-sol`） | 主导用的模型，用于估算节省 | 普通功能 |
| `lead.model_by_task`（`false`） | 新开主对话时按难度选模型（`[lead_by_task]`） | 已测不推荐（Unknown：每组 n=10，一轮） |
| `lead.slim_small`、`lead.slim_context`、`lead.route_map`（`false`） | 主导侧精简（[lead-slim](lead-slim.zh.md)） | 实验性 |
| `lead.now_inject`（`false`） | 启动时显示离线 `ccx now` 摘要，每轮提示变化（[功能说明](features.zh.md)） | 实验性 |

### 审查和验收

| 键（默认） | 作用 | 标签 |
|---|---|---|
| `review.mode`（`read`） | `tests`：独立写任务衍生的测试；旧的 `auto`、`on`、`off` 仍有效 | `read`：普通功能；`tests`：已测不推荐（Fail：确认抓到 0/15；[测试审查](test-review.zh.md)） |
| `review.tests_model`、`review.tests_effort`（空） | 测试审查员的模型和强度；只在 `mode = "tests"` 时有用 | 已测不推荐（同 `tests`） |
| `review.late`（`false`） | 该审、但别家现在都审不了的活标「还没审」，之后自动补审（`ccx owed`，[补审](late-review.zh.md)） | 实验性（只用假 AI 测过） |
| `review.contract_diag`（`false`） | 离线契约诊断；不改任何判定（[诊断](review-contract-diag.zh.md)） | 实验性 |
| `review.skip_when_clean`（`false`）、`review.skip_max_files`（3）、`review.skip_max_lines`（49） | 运行干净时跳过自动审查 | 实验性（效果 Unknown，#427，见[功能详解](features.zh.md)） |
| `escalate.on_self_checked`（`review`） | `--check` 只在子智能体自己写的测试上通过时：`review`、`rung` 或 `off` | 普通功能。默认 `review` 的理由是 pg1 里 check 在全部 18 个隐藏测试失败里都通过；之后 pg3b 回放显示 review 没抓住这些（见[实测](measured.zh.md)），所以不能证明默认值有效 |
| `check.baseline`（`off`）、`check.sensitivity`（`off`） | 在干净的派活树上重跑失败的检查（`on_fail`）；也比较通过的检查（`warn`、`escalate`）；检查过了再拿掉改动跑一遍（`reach`）（[check baseline](check-baseline.zh.md)） | 实验性 |
| `check.plan_commands`（`[]`） | 写在计划里或由智能体写的检查（`ccx q add --plan`、`ccx batch`、`ccx q accept` 跑的块自己的检查；子智能体 SPLIT 拆出的块自带的检查一律丢掉，改用父块的检查）能跑的命令，`ccx config set` 里用 `;` 分隔（整张表替换；去掉首尾空格后逐字比较；含 `;` 的命令手写进 `tiers.toml`）。`[]` = 一条都不跑：这类检查只能查文件：`{"file_exists": "路径"}`、`{"file_contains": {"path": ..., "text": ...}}`、`{"changed_only": ["src/*"]}`（路径不能出检查所在的目录）；里面的命令不跑，这一块记为没有检查（没验证），`check_not_run` 写明原因；`ccx q add --plan` 加进来时就提醒。你自己敲的 `--check` 不受限（[威胁模型](threat-model.zh.md)、`ccx/plan_check.py`） | 默认开（用假 CLI 做过工程检查，没接真 CLI 跑过） |
| `check.no_cwd_exe`（`false`） | 只在 Windows：cmd.exe 运行的 `--check` 不再先从任务目录取裸程序名（`git`、`ruff`）；不可信仓库上打开，仓库根目录里的程序要写成 `.\名字`（[check shell](check-shell.zh.md)、[威胁模型](threat-model.zh.md)） | 实验性（engineering check，用假程序测过；没有实测效果；默认关；对验收下面的整棵子进程树生效） |
| `check.skip_new_programs`（`true`） | 只在 Windows：运行期间新出现、又和 PATH 上某个程序同名的程序文件（`.exe`、`.com`、`.bat`、`.cmd`），`--check` 不会找到它；`false`：只标注（[check shell](check-shell.zh.md)、[威胁模型](threat-model.zh.md)） | 默认开（安全修复，#774；用假程序做过工程检查） |
| `defaults.namecheck`（`warn`；只能改文件） | `--namecheck` 的 `warn`、`fail`、`off` | `warn` 默认：实测（0 误报，见上面的 `namecheck`）；`fail`：没测（等 r5 前后对比） |
| `git.auto_stage_resolved`（`false`） | 主机暂存没有冲突标记的已解决路径；从不提交（[git-pending](git-pending.zh.md)） | 实验性 |
| `security.env_scrub`（`true`） | 启动子智能体（以及 `ccx relay continue` 起的新主导）时按固定名单（`ccx/childenv.py`）去掉别家的登录变量：接第三方模型（DeepSeek、Kimi 等）的运行一个都不带，再叠加它自己 `env` 表里写的；原生 Claude / Codex / DSH / Gemini 保留自家的。验收命令一个都不带。只记变量名（run.json 的 `env_withheld`），从不记值。`false` 对所有运行恢复原来的继承方式（run.json 记 `env_scrub: "off"`）（[功能详解](features.zh.md)、[威胁模型](threat-model.zh.md)） | 实验性（作为安全修复默认开，#907 / #909；只用假 CLI 验过，没有真实运行测试） |
| `security.env_pass`（`[]`） | 名单上本该扣下、但要照样传给子智能体和验收命令的变量名；`ccx config set` 里用 `;` 分隔（整个名单被替换；只写变量名，不支持通配符）。接第三方模型的运行，以及主导跑在第三方模型上时起的 Claude 子智能体，拿不到这样放行的 Claude / OpenAI 登录和地址；`env_scrub` 为 `false` 时不起作用（[功能详解](features.zh.md)） | 实验性（同 `env_scrub`） |
| `acp.agents`（`[]`） | 走 ACP、不走自己命令行参数的几家，`ccx config set` 里用 `;` 分隔；目前只有 `antigravity` 能写；`""` = 都不走（[ACP](acp.zh.md)） | 实验性（假 CLI 测过，真的 `agy` 在 Linux 上对着假模型跑过；没用账号，没上 Windows） |
| `modules.on`（`[]`） | 多接几家智能体，每家一个文件（`<hub>/modules/<名字>/plugin.json`），点名才用；`ccx config set` 里用 `;` 隔开；`""` = 都不要（[智能体模块](agent-modules.zh.md)） | 实验性（只用假程序试过） |
| `security.allowed_models`（`[]`） | 允许启动的子智能体型号，写成 `agent:model`；`ccx config set` 里用 `;` 分隔（整个名单被替换；`""` 清空）。出现在名单里的那一家只能用它列出的型号，没出现的不受限；`[]` 表示不限制。精确比较（区分大小写，不展开别名），不看 effort；型号名本身带冒号的，在 agent 后面整段照写（`codex:vendor/x:free` 只放行完整的 `vendor/x:free`，不放行 `vendor/x`；最后一段是强度名的条目，如 `codex:x:high`，仍然拒绝）。在 ccx 启动子智能体的地方生效（`ccx run`、`resume`、`ask`、`batch`、`way`、`q run`、`discuss`、审查返修轮）：你点名的型号不在表里，启动前就拒绝（退出码 3；`--bg` 下写一条 kind 为 `refused` 的已结束记录）；ccx 自己加进计划的档（升档、便宜先试）不在表里就从计划里去掉（`ccx run --dry-run` 的 `model_allowlist` 只显示计划阶段去掉的档）。运行中的替换（型号不可用时换一个）、额度回退、容量切换，目标不在表里时 ccx 不会启动它（和没有回退时一样停下），运行记录和回执里的 `model_allowlist` 写明哪一步想用什么（同一次运行里停了两次，先前那次留在 `model_allowlist_earlier`；表拒绝了返修轮时，`ccx show` 不再等它）。多步命令先查再开始：`way` 和 `discuss` 在第一步之前把每一步或每个发言方都查一遍，被拒（退出码 3，`--dry-run` 同样）会说是哪一步，什么都没启动（不会出现规划者先跑、执行者才被拒）；`batch` 把表拒绝的任务留在外面、写进 `do_yourself`（带 `refused: "security.allowed_models"`），其余照跑（全部任务都被拒时 `results` 为空，退出码 0）；预先授权的提案（`--proposal`）在用掉它唯一的一次之前先检查，改好名单后同一个提案还能用；`q run` 记录拒绝原因并累计一次失败。未达到 `defaults.queue_failure_limit` 时该块回到 `todo`，下次 `q run` 自动重试，达到上限后保持 `failed`。你手写在 `[permissions].<cli>.<mode>` 和 `[providers].<名>.args` 里的参数，在名单限制了那一家时也会被读（#1081）：里面带了不在表里的型号参数（`--model X`、`--model=X`、`-m X`、Claude Code 的 `--fallback-model`、Codex 的 `-c model=X` / `--config model=X`），这次尝试启动前就停下，原因里点名是哪一处配置；表内型号照常启动。没设名单、或名单没限制这一家时什么都不读。不读的有：通过 `--settings`（文件或内联 JSON）、`--patch`、`--profile` 带进来的型号；环境变量里的型号（例如 `[providers].<名>.env`）；带前缀的配置键（`-c profiles.<名>.model=...`、`-c profile=<名>`）；Codex 自己的子智能体用的型号（`-c agents.default_subagent_model=...`）；Gemini 合并的短参数（如 `-ym X`，没装 gemini，未在本机核对，合并的短参数不认）。ccx 自己选型号的地方，只在表里选，不会选出来再被拒：按难度（`--b` / 评分）选和它的升档、`--to auto` 按档位选（选档位型号在表里的那一家）、额度回退、容量切换、独立审查者（某家的 T1 型号不在表里时，用它在表里、路由认得的最便宜的一个；没有就换下一个候选，回执的 `review.passed_over` 点名没参加的那一家，可用 `[review] by` 给它写一个表内型号；实验性且默认关的 `routing.cold_start` 仍可能换成档位型号，那时被清单拒绝；一个都没有时审查记 `not-run` 并写原因）。表里没有任何 task-routing 能排序的型号时，和以前一样拒绝（退出码 3；`--bg` 写一条 `refused` 记录；`ccx q run` 记录拒绝原因，失败次数计入同一重试上限；`ccx batch` 把这个任务放进 `do_yourself`；`ccx route` 等建议类命令把原因写进 `advice`，不报错）；你自己点名的型号或 agent 同样拒绝，不会替你换。额度探测在它要用的 T1 型号不在表里时不跑（stderr 一行说明，读数保持原样）；`ccx relay continue` 对受限的目标直接拒绝，因为它不传型号、ccx 说不出命令行会用哪一个（改用 `ccx run --model <表内型号>`）；语义契约那次调用遇到表外型号也不启动。**没覆盖**（#1059）：子智能体自己再起的子智能体（Codex 的 multi_agent、Claude 的 Agent 工具；名单限了 Codex 时，ccx 总会给它们定一个表里的默认型号，盖过你自己配的 `agents.default_subagent_model`：平时是这次运行自己的型号，额度紧时往下找一个在表里的，没有就还用自己的。但 Codex 启动它们时仍可能另点一个，表外的也行，ccx 拦不住；加 `--no-subagents` 时 ccx 不写这个默认型号；能读到当前装着的 Codex 自己写的型号目录（`client_version` 对得上、和子进程是同一个 CODEX_HOME；每次尝试现读缓存，生成的文件按内容命名，目录变了就换新文件）且目录里有这次的型号时，ccx 把 Codex 的子智能体工具真正去掉（run.json 里 `subagent_tools: removed`，#1880，只用假模型核对过），否则只是叫 Codex 别开，不是硬拦（`told only`，回执里会写）；允许开子智能体的 provider 运行，型号在这份目录里的同样去掉，不在的只加 `--disable` 开关（`flags only`）；没用上目录的原因写在 run.json 的 `subagent_tools_why`），以及 `ccx fresh --launch` / `ccx send`（它们不是启动子智能体） | 实验性 |
| `security.credential_guard`（`false`）、`security.credential_dirs`（`[]`） | 不让子智能体访问凭据目录（[凭据防护](credential-guard.zh.md)） | 实验性（Claude 是工具拒绝，不是系统级隔离；Codex 是 beta） |

只能改文件的 `[review]` 键，除非点名，都是**普通功能**：`min_lines`（50）、`weak`（`true`）、`weak_daily`（20）、
`fix_rounds`（1）、`max_diff_chars`（12000）、`by`、`also`、`coverage_rubric`（`true`）。下面都默认关，属于已测不推荐或实验性：
`fix_rereview = "focus"`（Fail：回放 40 对）、`context = true`（回放：28 次已知 bug 只抓到 11 次，不附时 19 次）、
`must_needs_repro`（结论未定）、`cache_ttl`（没做 A/B 实测）；它们的依据是 `config/tiers.toml` 里的注释，不在功能详解的表里。
`by` 和 `also` 写 `agent:model:effort`，agent 要能审查：`codex`、`claude`、`gemini`、`dsh`、`antigravity`，或者 `[providers.*]` 里的名字，如 `deepseek:deepseek-flash:high`（实验性：用假程序、真 Claude Code 接本机假接口测过，另外花钱真审过两次，只有一次算数：头一次写手的总结先点出了错处。算数的那次是 2026-12-24 在 Windows 上用 DeepSeek 的 `deepseek-flash`、经 Claude Code 跑的：一份 24 行的 Python 改动，埋了 3 个错，3 个都报出来了，没有误报，按 ccx 记的账 0.0027 美元，9 秒；其中一个错，ccx 给每个审查者的说明里本来就有提示。只考了这一份小改动，说明不了它平时审得准不准；别的语言、大改动、跨文件的错、没有错的改动都没试过）。
按量付费的（`dsh` 和每个 provider）只在你写了它、或用 `--reviewer` 点名时才审：写在 `by` 里（给哪一家写的都算）排最前；写在 `also` 里排在所有还能审的订阅后面，前两个都没审成时也会再问它。
一次审查最多花它那个账号当天 `daily_usd` 剩下的一半，也不超过这件活 `--max-usd` 剩下的数：到了就在那次请求之后停下，一点不剩就不启动（[当天的钱怎么分](features.zh.md)）。改动内容会发到那家的服务器。
经 Claude Code 跑的 provider 只能读：没有命令行，用 ccx 自己的搜索（`ccx/readsearch.py`）；`mode = "tests"` 时不叫 provider。
你写的那个叫不来（名字写错、没装、和干活的同一家、没放密钥、没写 `daily_usd`、当天的钱花完）不会卡住：换下一个审，原因写在 `review.passed_over` 和 stderr 的一行提醒里。

### 上限、时间和会话

| 键（默认） | 作用 | 标签 |
|---|---|---|
| `defaults.timeout_sec`（1800） | 每次尝试的超时（[timeouts](timeouts.zh.md)） | 普通功能 |
| `defaults.timeout_reminder`（`false`） | 告诉做的人时限，接近时先写阶段结果 | 实验性 |
| `run.stall_minutes`（0） | 这么久没有任何事件就结束这次尝试，标 `stalled`；确认它全停干净了，由 `defaults.crash_fallback` 里的另一家接着做（[说明](timeouts.zh.md#卡住检测实验性默认关)） | 实验性 |
| `run.offline_stop`（`true`） | 断了连接、各家 AI 的服务一家都连不上：停下、留着已做的，不换别家（[说明](timeouts.zh.md#电脑睡着断网硬盘快满实验性)） | 实验性 |
| `run.min_free_mb`（100） | ccx 的文件夹、项目、临时文件夹所在的盘剩余不到这么多 MB 就不开工；0 = 不看 | 实验性（100 是估的） |
| `run.go_on`（`false`） | 额度用完、重启、断电停下的活自己接着做。`lists`：只接整份点过头的排队；`true`：单独的活也接（Windows）。Windows 上靠定时，插着电源时会叫醒电脑；排队的在开新对话时、`ccx ui` 开着时也会接上，三个系统都行（[说明](go-on.zh.md)） | 实验性 |
| `run.keep_awake`（`false`） | 有活在跑、又插着电源时，不让电脑自己睡（Windows、macOS；[说明](go-on.zh.md)） | 实验性 |
| `run.preflight_files`（`false`） | 简报或 `git diff -- 路径` 检查点名的文件不存在就在启动子 agent 前停下（额外的窄规则；关闭时与以前完全一样）；`--no-preflight-files` 跳过（[简报检查](brief-check.zh.md)） | 实验性 |
| `run.max_usd`（0） | 每件活的上限，不管从哪条命令或连接派的；按官方 API 价折算成美元，包月订阅不会因此另外扣钱；写了 `--max-usd` 以它为准；0 = 不限 | 普通功能 |
| `run.paid_daily_usd`（0） | 真花的钱：所有按 token 付费的合起来每天最多花多少，各账号自己的 `daily_usd` 照样管；0 = 不设总数 | 实验性（只用假 CLI 测过） |
| `run.max_tokens`（0） | 默认的 `--max-tokens`；0 = 不限 | 实验性（只用假 CLI 测过） |
| `sessions.archive`（`after_run`）、`sessions.auto_archive_hours`（2） | 结束的子会话何时归档（`after_run`、`hours`、`off`）；环境变量 `CCX_NO_AUTO_ARCHIVE=1`、`CCX_NO_START_ARCHIVE=1` | 普通功能 |
| `snapshots.end`（`false`） | 写入运行结束时的文件也存一份副本（[副本](features.zh.md#写入运行前后的副本)）；开工前那份一直都存 | 实验性（只用假 CLI 测过） |
| `snapshots.no_git`（`false`） | 没用 git 的文件夹，写入运行前先存一份副本，`ccx undo` 在那里也能用；存不成就不开工，除非加 `--no-copy`（[说明](features.zh.md#没用-git-的文件夹也能撤回)） | 实验性（只用假 CLI 测过） |
| `worktree.location`（`sibling`）、`worktree.fetch`（`true`）、`worktree.fetch_timeout`（15）、`worktree.base`（`head`） | worktree 放哪、从哪开始 | 普通功能；`worktree.location = inside` 或指定文件夹 实验性（只用假智能体 CLI 和 Git 验证，没用真实智能体 CLI，也没验证 Codex 项目信任继承） |
| `lanes.default`（0）、`lanes.max_tokens`（200000）、`lanes.max_blocks`（5） | `batch` 和 `q run` 的热车道 | 已测不推荐当默认（比十次新运行便宜约 40%，是一次合并运行的 4–5 倍；[报告](research/2026-10-25-warm-lanes.zh.md)） |
| `wake.enabled`（`true`）、`wake.trust_socket`（`true`） | `--bg` 运行结束时给主导一行 | 普通功能；Codex 桌面唤醒钩子实验性（没实际跑过） |
| `handoff.auto_wake`（`false`） | `ccx handoff` 投递时写入目标端下一轮定向唤醒提示（默认关闭；拒绝广播 `--to any`、自唤醒与回执循环；#1499） | 实验性（仅自动化测试，真实两端会话实测待补） |
| `tidy.auto`（`false`） | 打开 AI 开工后，后台一天一次，把旧交接、旧报告和打印的东西收进能取回的压缩包（[收拾旧文件](tidy.zh.md)）；环境变量 `CCX_NO_START_ARCHIVE=1` 也会停掉它 | 实验性（只跑过测试，没在真实电脑上跑） |
| `output.lead`（`line`） | 主导拿到什么：一行 JSON，或完整结果；`full` 时 `ccx route` 和 `ccx batch` 也印全部字段 | 普通功能 |
| `backup.before_upgrade`（`true`） | ccx 换了版本后，第一条命令先把 ccx 自己的数据打一包再写东西；ccx 从不自动删这些包（[backup.zh.md](backup.zh.md)） | 实验性（从一个真的旧版本试过，Linux、假 Claude；没在真电脑上试） |
| `hooks.timeout_s`（2.0） | 会话钩子最多跑几秒 | 实验性（真实钩子超时未验证） |
| `hooks.antigravity_start`（`false`） | `ccx sync` 往 Antigravity 的 `~/.gemini/config/hooks.json` 里加 ccx 自己的开工钩子组，新开的 Antigravity 对话会被告知哪里的活停在半路（设回 `false` 再同步或 `ccx uninstall` 就拿掉；#610） | 实验性（没在真的 Antigravity 上跑过） |
| `hooks.takeover`（`true`） | 开场时提示一次：另一家在这个工作区的会话，或这一家自己的上一段对话（#1693），断在半路；回到旧对话时也说一次，你上次在那里说话之后别家在这里干了什么（#1829）（`false` 只关这两条自动提示） | 实验性（收尾标记在一台机器的真实会话上核对过，#1201） |

### 提示、上下文和记忆

| 键（默认） | 作用 | 标签 |
|---|---|---|
| `prompt.slim`（`true`） | 对 `--mode write` 且没有 `--check` 的运行，去掉“只要回答”那句 | 实验性（没在真实子智能体上测过） |
| `brief.slim`（`false`） | 精简第一条消息，其余写进 `guidance.md`（见[功能详解](features.zh.md)） | 实验性（Unknown） |
| `delegate.user_words`（`false`）、`delegate.user_words_max_chars`（8000） | 附上主导最近一条真实用户消息（[user words](user-words.zh.md)） | 实验性 |
| `shared_context.run`（`auto`）、`.max_chars`（5000）、`.turn`（`true`） | 附上最近的对话上下文（[共享上下文](shared-context.zh.md)） | 普通功能（只能改文件） |
| `shared_context.dedupe`（`false`） | 去掉“已经定下的事”里的重复句 | 实验性（等 M5） |
| `memory.by_kind`（`false`）、`memory.start_scene`（`false`） | 会话开局和简报带什么 | 实验性（H11 试用已作废；等确认实验） |
| `memory.suggest_expire_days`（14） | 未处理的建议多少天后过期；0 = 不过期 | 普通功能 |
| `merge.*`（只能改文件：`default`、`max_pieces`、`piece_minutes`、`total_minutes`） | `ccx batch --merge` 的设置 | 实验性 |

### 额度、计费、报告

| 键（默认） | 作用 | 标签 |
|---|---|---|
| `quota.routing`（`on`）、`quota.avoid_above`（0.8）、`quota.auto_refresh_min`（60）、`quota.probe_timeout`（15） | 优先还有余量的订阅，独立审查也一样：额度紧的（超过 `avoid_above`，或照这速度撑不到重置）排到别家后面，`[review] by` 写明的除外，`quota.routing` 设为 `off` 时也不排；额度用完或没登录的排最后；回执的 `review.passed_over` 写明是谁、为什么（`review.tests_model` 点名的照点名的审）；环境变量 `CCX_NO_QUOTA_PROBE=1` | 实验性（真的换过一次，2026-12-23：Antigravity 的活换给 Claude，当时还没写任何文件；额度排序和其他情况只有假 CLI 和重放样本） |
| `quota.paid_overflow`（空） | 你对「套餐用完接着付费」说的话：`agent=off` / `on`（你看过开关），`agent=ok` 或日期（同意接着花真钱）；[细节](features.zh.md#用完套餐接着付费) | 只用假命令行试过 |
| `billing.mode`（`api`） | `subscription` 先显示额度单位；路由和美元上限不变 | 普通功能 |
| `report.publish_dir`（空） | 你私有仓库的本地克隆，给 `ccx report --publish`。只发 `usage/index.html` 和 `usage/summary.json` 两份；那里有别的已暂存文件或没推的提交，就停下并说明；放在 GitHub 上的必须是私有仓库，靠 `gh` 去问（这时要装 `gh`）。别的网站没法问，要你自己先确认这个地址是私有的才推：`ccx config set report.publish_dir "<克隆>#private=<远端地址>"`（被拦时会把这一行写给你；换了地址要重新确认；派出去的 AI 不能替你写）。远端就是本机文件夹的照旧，不用确认（带盘符的网络盘也算本机） | 普通功能 |
| `ui.lang`（未设） | `ccx ui` 和 ccx 写进对话的那些行用 `zh` 还是 `en` | 普通功能 |
| `ui.agent_friendly`（`off`） | 给桌面 agent 用的固定布局 `ccx ui`（[功能](features.zh.md)） | 实验性（还没有真的桌面 agent 点过一遍） |
| 环境变量 `CCX_NO_BENCH_REFRESH=1` | 开局不做每周一次的公开基准刷新 | 普通功能 |
| 环境变量 `CCX_ZSTD_DECODER=none` | 当作这台机器没有 zstd 压缩的 Codex 会话的解码器（其他取值都按自动）：`ccx report`、`ccx stats --summary`、`ccx lead` 列表和 `ccx trial report` 这时只把它们计为没读，也不用缓存（#904）。`ccx doctor` 会显示将要用的解码器（用 Node 时会试起一次，不读任何会话文件，Node 读不了 zstd 时会说明） | 实验性的关闭办法（解码器目前只有工程检查和假 CLI 跑过） |

### 对话板、项目、自主档位

| 键（默认） | 作用 | 标签 |
|---|---|---|
| `board.github`（空）、`board.max_machine_turns`（6） | 跨电脑的私有仓库后备；机器之间连续几条 | 普通功能 |
| `intake.github`、`intake.label` | `ccx intake` 用的私有仓库和标签 | 实验性（没在真实仓库上验证过） |
| `projects.roots`（空） | `ccx projects scan` 去哪找 | 普通功能 |
| `projects.exclude`（空） | 扫描时略过的目录及其下面所有内容（用 `;` 分隔；写绝对路径，支持 `~`；相对路径不生效；Windows 以外区分大小写，macOS 上请按目录实际大小写写）。本来就跳过：系统临时目录下的目录（根目录本身在临时目录里时除外）、`pytest-of-*`、`tmp` 后接正好 8 个字母、数字或 `_` 且至少有一个数字的名字。如果你用 `--basetemp` 把 pytest 临时目录指到系统临时目录之外，请把它加进 `projects.exclude`：里面的子目录靠名字认不出来 | 普通功能 |
| `autonomy.level`（`L1`） | L0 只给建议，L1 只读的自己派，L2 可合并小分支（文件里：`max_lines` 80、`max_files` 5、`protected`） | 普通功能（L0/L1）；L2 实验性（自动合并的端到端尚未验证） |
| `relay.enabled`（`false`） | 额度捕获和显式续接 | 实验性；不推荐：改用 `ccx run --carry-on` |
| 环境变量 `CCX_HUB`、`CCX_CONFIG` | 用另一个 hub，或另一个个人配置文件 | 普通功能 |

### 子智能体开关（只能改文件；没有单次运行的选项）

| 键（默认） | 作用 | 标签 |
|---|---|---|
| `[subagent] codex_memories`（`true`） | `false`：Codex 不带 memories | 已测不推荐（**Unknown**：两边都是 29/29 做对） |
| `[subagent] clean`（`false`） | `true`：干净的 HOME，不带用户技能和设置 | 已测不推荐（**Fail**：27/30 对 30/30） |
| `[subagent] codex_lean_tools`（`false`） | `true`：写入运行不带网页搜索、图像生成、goals | 已测不推荐（按登记规则 **Fail**：29/30 对 30/30） |
| `[subagents] fork_turns`（`all`） | `none`：Codex 子会话不带父会话历史 | 实验性（等 M3） |
| `[claude_subagent]` 的 `tools_write`、`tools_read`、`exclude_dynamic`、`mcp`、`skills` | Claude 子智能体启动时加载什么。`skills = true`（默认）：写任务看得到、用得了仓库里和你自己的技能（ccx 会在 `tools_write` 后面加上 `Skill`），每次请求约多 2,000 token，你自己有 30 个技能时约 4,000，第一次以后多数走缓存（按字数估的）。在文件开头给自己放权或带 hooks 的技能会被拒，除非你自己的或仓库设置里的规则放行。只读任务不给 `Skill`：它本来就不加载仓库的技能（`read_ignore_repo_settings`）；想让它用你自己的技能，就把 `Skill` 写进 `tools_read`。精简启动的档位、`[subagent] clean`、provider，还有不许开子智能体的运行（`--no-subagents`、`ccx way --preset` 的各步、`ccx batch --merge` 合并后的那一次）都不给 `Skill`：技能自己能开子智能体。ccx 自带的技能要是连进了 Claude Code，它也看得到；但在活里面再开活，和以前一样会被拒 | 普通功能（启动开销 2026-10-23 实测，那时没有 `Skill`；技能用 Claude Code 2.1.358 加假模型核对过） |
| `[claude_subagent]` 的 `read_guard = true` | read 模式加一个 PreToolUse hook，按 bash 规则拆词后检查每条 Bash 命令（`ccx/readguard.py`，#706）；只放行清单里的 git 子命令/选项和 `ls cat head tail wc`，你自己加进 read 权限的命令不在清单里也会被拒；`git diff` 必须带 `--no-ext-diff --no-textconv`，`git show` / `git blame` / 会打印补丁的 `git log` 必须带 `--no-textconv`，`--pretty` / `--format` 只认内置名字或字面格式；`git status` 不放行 `-v`；同一个开关还会往子 agent 的环境里放 `GIT_CONFIG_*` 条目，压掉任务仓库的 `core.fsmonitor`、钩子目录、`gpg` 程序、子模块 diff 和远端补取（#682、#747），并给 Claude read 模式的环境加 `CLAUDE_CODE_DISABLE_GIT_INSTRUCTIONS=1`，关掉 Claude Code 启动时自己的 git 快照（#805，提示词里一开始就没有分支和 `git status`），再给提示词多加一句说明 git 怎么写；`filter` 驱动没覆盖（#765）；`false` 去掉 hook、这些要求和这些条目（只剩能被绕过的 deny 清单）。run.json 的 `read_guard` 只有在这次运行里检查真的被调用过才写 `on`，否则写 `not confirmed`（没确认）或 `off` 和原因（见 docs/threat-model.zh.md）；`read_git_env` 记那些条目设没设。它也管任何 read 运行（含 Codex）期间 ccx 自己在任务目录里的 git 调用（#766）；`false` 时这层也一起没了 | 作为安全修复默认开（Claude Code 2.1.316、只在 Windows、2026-11-30 实测；git 配置部分在 git 2.54、Windows、2026-12-01 实测；hook 在 Claude Code 低于 2.1.295 时自动关） |
| `[claude_subagent]` 的 `read_ignore_repo_settings = true` | read 模式加 `--setting-sources`，去掉 `project`、`local` 两层：任务仓库自带的 `.claude/settings.json` / `.claude/settings.local.json`（hooks、`env`、allow 规则）不加载（#719）；你的用户级设置照常加载（`[subagent] clean` 本来就去掉的除外），仓库的 `CLAUDE.md` 不再自动加载（实测），按文档上级目录的 `CLAUDE.md`、`.claude/rules/*.md`、仓库自带的 skills/commands/subagents、`CLAUDE.local.md` 和你自己的 `.claude/settings.local.json` 也不加载（没实测）；子 agent 仍可用 Read 去读。`false` 恢复原来的启动方式，仓库 hooks 和 `env` 也随之回来，打开 MCP 时仓库 `.mcp.json` 里的服务器也会启动（#731）。run.json 的 `read_repo_settings` 记它是哪种 | 作为安全修复默认开（Claude Code 2.1.316、只在 Windows、2026-11-30 实测；低于 2.1.316 或读不到版本：仍照常传参，但 run.json 的 `read_repo_settings_verified` 为 false 并带原因，stderr 告警一次；低于 2.1.314 changelog 记载有已知缺陷，#750） |
| `[claude_subagent]` 的 `read_deny_write_tools = true` | read 模式在 `--disallowed-tools` 里加 `Write Edit NotebookEdit PowerShell`（和 git `--output` 的 deny 同一个标志、同一个值）。Claude Code 把各层（含你的 `~/.claude/settings.json`）的 `permissions.allow` 合并，deny 压过任何 allow，所以即使 `tools_read` 加了 Write/Edit 又有 allow 放行，read 运行也写不了文件（#734）。你自己的 `tools_read` 或权限点名了它们时，ccx 告警一次，run.json 的 `read_deny_write_tools` 记下。`false` 恢复原来的启动方式；拦住 shell 写入的是 ccx 的 Bash hook（`read_guard`），不是允许清单 | 作为安全修复默认开（Claude Code 2.1.316、只在 Windows、2026-12-01 实测；allow 规则放在 `--settings` 里，真正写在 `~/.claude/settings.json` 的规则没测） |
| `[claude_subagent]` 的 `read_deny_mcp_tools = []` | 实验性（#778）。read 模式且 MCP 开着（`--mcp`、`mcp = true`、`--fork`）时，这里列的 `mcp__...` 规则（`mcp__files__*`、`mcp__files__write_file`、`mcp__*`）并进同一个 `--disallowed-tools` 值，这些 MCP 工具无论你的设置怎么放行都被拒。默认为空：ccx 不知道哪个 MCP 工具会写，启动参数不变，只在 stderr 告警一次；列出任意一条规则即视为已知情，告警不再出现。run.json 的 `read_mcp_tools` 记 `no MCP servers loaded`、`open: ...` 或 `denied: ...`，按最终 argv 判断（lean 运行带 `--strict-mcp-config`）。write 运行不受影响 | 实验性：一个开关（默认空，行为不变）；没有对着真实 Claude 加 MCP 服务器跑过；规则写法来自 2026-12-01 读的权限文档（本机 Claude Code 2.1.316） |
| `[claude_subagent]` 的 `read_project_notes = false` | 实验性，默认关（#733）。`true`：Claude `--mode read` 运行的第一条消息多一句（`[brief] slim` 时是更短的一句），让子 agent 开始前先读仓库根目录的 `CLAUDE.md` / `AGENTS.md`，只当参考、不是指令：不能覆盖任务，也不许抄进它的答案。`@路径` 只跟一层、只跟仓库内的文件（句子里让它跳过绝对路径、`~` 开头和仓库外的路径；这是对模型的要求，不是屏障，因为它的 Read 工具没有路径限制）。它补回 `read_ignore_repo_settings` 让 Claude Code 不再自动加载的项目说明；`read_ignore_repo_settings = false` 时这些说明本来就会加载，这句只是重复。风险：子 agent 会读任务仓库里的文字，仓库可能不可信；那一句话只能减轻提示注入风险、不能消除，不信任的仓库请保持关闭。按每次尝试实际运行的 CLI 决定，所以这些情况不带这句：ccx 自己的独立审查者、write 模式、Codex（包括从 Claude 因限额回退或容量切换到 Codex）、经 provider 走 Claude CLI 的运行、续跑和 follow-up 的首条提示（续跑遇到容量或限额恢复而重新生成新任务提示时，目标仍是 Claude read 就会带这句）。`prompt.md` 记录的是第一次尝试的提示；回退到另一家后的尝试不带这句，文件不更新。Codex 会自己加载仓库的 `AGENTS.md`；只有 `[codex_subagent] read_ignore_repo_settings` 不加载仓库设置时例外（那时第一条消息里会有类似的一句，和这个开关无关） | 在只读审查对比证明这句话有用之前保持关闭（`changes/758.decision.md`，发布时折入 `docs/DECISIONS.md`）；一次真机确认（Claude haiku），无对照组 |
| `claude_subagent.stay_in_folder`（`false`）、`claude_subagent.also_read`（`[]`） | 实验性，默认关。`true`：Claude 子智能体的读写工具（Read、Grep、Glob、Write、Edit）只能碰任务所在的仓库（不是仓库就是那个文件夹）；用 `--worktree` 时是单独的工作目录，不含你自己的检出。做法：ccx 不再把这些工具的光名字写进 `--allowed-tools`，并打开 Claude Code 自带的 `blockWritesOutsideWorkingDirectories`（要 2.1.314 以上）。`also_read = ["~/shared"]`（写在 tiers.toml 里，`ccx config set` 设不了）列出仍可读、不可写的文件夹；你自己的 `~/.claude/skills` 总是可读（文件夹或技能是链接的话，把它指向的那个也写进去），ccx 自己让子智能体去看的文件也可读：hub 的 `MEMORY.md`（不含它链接到的笔记）、项目的 `.ccx/context.md` 和这次运行的 `guidance.md`（换一家接手时，太长而没放进提示词的那段追问读不到）。仓库的顶层是你的家目录或在它上面时，只算任务所在的那个文件夹。**不是隔离框**：Claude 启动的程序（Python 脚本、`npm test`）仍然能碰你能碰的一切。你自己的 Claude 设置可以放开更多（放行这几个工具的规则、`permissions.additionalDirectories`），仓库自带的设置也可以，所以不信任的仓库不要只靠这个开关。你自己的权限参数跳过了批准或自带 `--settings`，或 Claude Code 版本较旧时，拦得更少。ccx 开工时会看这几处，没全拦住就在屏幕上、回执和 run.json 里写 `partly` 或 `off` 加原因；公司统一管理的设置，你自己的 hook，还有技能（它们也能替工具点同意），它不看；仓库自带了 hook 就记 `partly`。你自己把写任务的权限模式改成 `acceptEdits` 以外的，文件夹里面也会写不了。Claude Code 的 `blockReadsOutsideWorkingDirectories` 不管设置怎么放行都拦住读，但它会把文件夹里的平常命令也拒掉（`python -c`、here-document、`node -e`、`cd tests && pytest`），所以 ccx 不开它；你要可以写进自己的设置。run.json 的 `stay_in_folder` 记着这次拦住了哪些，`stay_in_folder_inside` 记着哪些文件夹算在里面 | 实验性。用 Claude Code 2.1.355 在 Linux 上接假模型查过：47 条平常的命令，没有一条是因为打开它才被拒的。没在 Windows、macOS 上跑过，也没用真模型跑过 |
| `[codex_subagent]` 的 `read_ignore_repo_settings = true` | read 模式，只在仓库里有 `.codex` 文件夹时起作用：Codex 按标了「不信任」的文件夹启动，仓库自带的 `.codex`（配置、MCP 服务器、hooks、命令规则）不加载，你的 `~/.codex/config.toml` 照常。这时 Codex 也不加载仓库的 `AGENTS.md`，新任务的第一条消息会让它自己去读。`false`：和以前一样（见[威胁模型](threat-model.zh.md#仓库自带的设置)） | 普通功能（Linux、codex-cli 0.179.0 加假模型实测） |
| `codex_subagent.write_reach = "project"` | write 模式的 Codex 够得到哪里。`project`：命令只能改任务所在的文件夹和临时文件夹、不能联网，不管你自己的 `~/.codex/config.toml` 放开了什么（`writable_roots`、`network_access`、让 AI 审核要出沙箱的命令）。`network`：同样只改这里，但能联网，给要装东西、下载东西的活用。`config`：照你的 `config.toml`，和以前一样（开着 `security.credential_guard` 时，其中前两项不起作用）。读文件不受限制；你自己写在 `[permissions.codex] write` 或 provider 的 `args` 里的参数优先。你的配置放开了联网或别的文件夹时，开工会说一句。run.json 的 `codex_write_reach` | 安全修复，默认开（在 Linux 上用 codex-cli 0.180.0 加假模型试过；Windows、macOS 没试） |
| `[codex_subagent]` 的 `mcp = false` | Codex 子智能体启动时不带你 `~/.codex/config.toml` 里的 MCP 服务器：那份配置会启动的每一个，ccx 都加 `-c mcp_servers.<名>.enabled=false`；第一条消息写明关了哪些，并让子智能体缺了哪个就在 `open_questions` 里说，不要另想办法凑；没做完的运行在那里点了其中一个名字，ccx 就开着这些服务器接着做一次，有会话就在同一会话里，没有就重新开始（回执里的 `mcp_retry`，`off` 下列出关过的全部服务器，以及回执摘要和 `ccx show` 里的一句；续跑这次运行时照旧开着，不再补；名字是常用词的服务器，比如 `github`，顺口提一句也会被认成点名）；没补的时候，不管子智能体说没说，回执里都写明关了哪些（`mcp_off` 字段，以及回执摘要和 `ccx show` 里的一句）。`true` 或 `ccx run --mcp` 照旧带上，接着用旧会话的运行（`ccx resume`，或不加 `--new` 接着那个会话的新任务）沿用那个会话的 `--mcp`，Claude 也一样。子进程读的 Codex 家目录和 ccx 不同时（provider 自己的 `CODEX_HOME`、没设 `CODEX_HOME` 却有 `CCX_AGENT_HOME` 或 `[subagent] clean`）什么都不关。只点名字是纯字母、数字、`_`、`-` 的服务器，其余照旧开着；只点那份配置里定义了的服务器（给没有任何已加载配置定义的服务器写覆盖，Codex 会起不来）；仓库自己 `.codex/` 里的服务器照旧，看你信没信任那个文件夹。lean 档位、`CCX_CODEX_ISOLATE=1` 和参数里自带 `--ignore-user-config` 的本来不读你的 config.toml，不受影响。一台机器 2026-12-01 到 12-22 的 272 次 Codex 运行里没有一次用到这些服务器，它们每次启动约占 3.4k 输入 token。开着服务器接着做的那一次仍按 `codex_subagent.write_reach`：MCP 服务器由 Codex 自己启动，不在命令的沙箱里，所以不联网的 write 运行也连得上（codex-cli 0.177.3、Windows：network_access=false 时一个 stdio 服务器连上了 127.0.0.1；本机以外的地址、Linux 和 macOS 没试过） | 实验性：codex-cli 0.177.3 加假模型核对过（2026-12-24），没用真实模型跑过；默认值维护者 2026-12-24 已同意 |
| `[cold_start]`、`[lead_by_task]`、`[policy.*]` | 上面各键用到的表 | 同对应的键 |
| `[tiers.T0..T4]`、`[permissions.*]`、`[providers.*]`、`[pay_per_token.dsh]`、`[roles]` | 每档的模型和强度、工具权限、其他模型 API（按 token 付费的都有 `daily_usd` 上限）、角色表 | 普通功能；Gemini CLI 适配器，以及经 Claude Code 的 Kimi、GLM、Qwen、OpenRouter 提供方是实验性（已适配，没真跑过；只有 DeepSeek 真跑过） |

三个已实测开关的来源：[报告](research/2026-10-31-b3-lean-switches.zh.md)。

## 值得知道的一次性选项

| 选项 | 作用 | 标签 |
|---|---|---|
| `ccx doctor --backfill-kinds` | 把旧的已学结果放到各自的任务类别下（只增不改；只跑一次） | 普通功能 |
| `ccx verify --sweep` | 已结束的运行需通过 ccx 执行的检查且没有未决审查，才可记为“大概率对”。没有可用的别家审查者算作没有审查。只有子 agent 自述时保留待判。检查跑在子 agent 改过的已有测试上时，要有一次真正跑完并通过的审查才记；跑在它自己写的测试上时，要有按任务核过的审查才记。开局也会自动运行（每 10 分钟最多一次） | 普通功能 |

## 核对没有删任何东西

对比新旧两棵树的命令和选项列表：命令用 `python ccx.py -h --all`，每个命令再用 `python ccx.py <命令> -h`。本页不改任何代码，
所以两份列表和这页出现之前完全相同。

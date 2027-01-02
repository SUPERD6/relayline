# ccx 做什么、怎么做

[English](features.md) · 中文 · 回到 [README](../README.zh.md)

实验性、默认关闭：[把用户原话带给子智能体](user-words.zh.md)。
不推荐、默认关闭：[额度交接](relay.zh.md)；改用 `ccx run --carry-on`（也是实验性的）。

收据也会列出 [Git 未完成步骤](git-pending.zh.md)；可选的主进程冲突暂存功能是实验性、默认关闭。

## `ccx ui` 桌面助手模式（实验性，默认关闭）

运行 `ccx config set ui.agent_friendly on`，再运行 `ccx ui`：打开的就是这种布局的总览，不是聊天页。已经开着的首页刷新后生效。
也可以先打开终端打印的完整网址，在同一标签页保留主机和端口，把路径改为 `/settings`。
桌面助手模式的首页底部也有开关。改完后重新打开首页生效。
只能在终端运行 `ccx config set ui.agent_friendly off` 恢复普通首页。
`ccx config set ui.lang zh` 选中文，换成 `en` 选英文，不设置就跟随浏览器。

顶部显示等你决定的事、别的在等你的事（写明要输入哪一行）、最近的独立审查结论和每个已设上限的队列还剩多少预算（有哪步的花费不知道时写「最多还剩」）。
在中间选项目、填写只读任务，可以查看派给 Codex 和 Claude 的命令。
[本人验证](grants.zh.md#本人验证windows-hello)不可用时，敏感操作仅供复制，预算不能调高。
显示新任务或留言板回复的复制命令前，页面会向本机服务器核对项目目录。核对时只发项目编号，回复时再带上消息编号。
如果无法确认目录或回复目标，当前页面会保留草稿、收起命令。核对后目录仍可能变化，执行复制的命令前请在终端再确认一次。
回复草稿只跟随原消息。页面会核对发送人和包括首行后文字在内的完整内容。
聊天预览要求原项目目录保持不变。用同名文件夹替换原目录后要重新预览。
仍可执行的操作先核对预览，再点确认。回执留在原处直到下一步。
点底部「刷新任务和进度」会更新卡片、取消当前预览，页面不会自动重排。
某一块的数据读不到时，只有那一块显示「这一块暂时读不到」，其余各块和刷新按钮照常可用（任务的分片数据坏了时，读分片的任务、决定、审查、进度几块一起显示读不到）。
`/runs`、静态导出和 `--workbench` 保留原有界面。尚未用桌面助手实机验证。ccx 不读屏，也不操作键鼠。

## 看得见派活

`ccx ui --overview` 的“运行”（`/runs` 或 `/#/runs`）列出所有保存的运行，也包含正在跑的；支持按项目、状态、日期筛选，
显示谁派给谁、agent:model:effort、任务、API 等价费用、墙钟和收据摘要。列表与详情每 5 秒刷新。
`/runs/<id>` 每页五段，默认展开：

- 派了什么：brief 原文、共享上下文和可折叠的最终提示。
- 做了什么：解析 Codex exec JSON / rollout 和 Claude stream-json 的读文件、命令及已记录的退出码、改动和消息。
  exec 输出还在缓冲时，运行中的任务读取工具自己的会话文件（能找到才读）；没有的时间和退出码保持未知。
  最多显示最近 1200 条事件；材料过长会标注截断。
- 检查：命令、`covers`、`basis_changed`、`added_to`，以及输出尾部 800 字。
- 审查：审查方、结论、原文 `[must]` / `[should]` 和修复轮链接。
- 收据：请求数、首请求前缀、费用、已记录的 quota_units、墙钟和 `ccx show` 的 kind。
  快照 diff 复用判断卡；撤销与判定链接回原来的两步确认卡。

首页和对话页底部有输入框。自然语言先预览为只读 `ccx run`；命令只允许 `ccx run`、`say`、`review`、`discuss`、
`show` 的小范围参数。当前 CLI 没有 review 子命令，UI 的 `ccx review ID` 会预览为实际的只读 run。
原任务、结果和快照 diff 完整保存在原运行目录的审查材料文件中，argv 只传 `--brief-file <路径>`，避免大 diff 超过 Windows 命令行长度限制。
选定项目、读完确定的 argv 和费用估计（无法估计时写未知），再点第二次确认；nonce 60 秒过期且只能用一次。
改输入会清掉预览，最多 4000 字。输入不经过 shell；拒绝任意 cwd / 文件输入参数和 shell check。
stop / undo / resume 继续走判断卡。执行的账本审计行和 board 消息带 `via=ui`，不会重复累计费用。
演示中的付费动作确认后只模拟，不启动智能体。

UI 服务开着时，观察器把新的开始 / 完成状态写成 `kind: run` 的 board 消息，和普通话题一起展示并链接到详情；
不补写已经结束的历史运行。UI 关闭时不会生成新通知，派活核心流程未改。`ccx demo` 打开实时 UI 时补齐隔离的
演示材料；静态导出仍然只读。

## 七件事

| | 做什么 | 现在的状态 |
|---|---|---|
| **1. 互为主子** | Claude Code 当主、Codex 干活，或者反过来；DeepSeek 也能当主导（`dsh`，或跑 DeepSeek 模型的 Claude Code），也能接活（经 Claude Code、经 Codex 或 `dsh`）；Gemini CLI 可以接活（实验性，未实测）。每家一个适配器，`ccx agents` 列出每家能做什么、测过哪个版本、官方还是社区。 | 两个方向真机跑通；DeepSeek 当主导（dsh、跑 DeepSeek 的 Claude Code）和当子智能体（三条路）都真跑过；Gemini 实验性、未实测 |
| **2. 两个模型直接对话** | `ccx ask` 让另一家快速给个第二意见；`ccx resume` 在同一个子会话里追问；`ccx say --to codex --now` 把消息推进正在运行的 Codex 会话（Codex 桌面应用里还没实际跑过；`ccx send` 也可以）；`ccx say` / `ccx board` 让同一项目里开着的 Claude Code、Codex、DeepSeek 会话互相留言（每轮只看到给自己的新内容；Claude Code 桌面端只能下一轮看到，DeepSeek 会话要自己跑 `ccx board`）；`ccx discuss` 让 2–3 家不同厂商的模型把选错代价高的决定讨论清楚（出方案、挑错、裁判，最多 3 轮），在 `ccx ui --overview` 里显示成对话。从外面派活：手机用 Remote Control，或用 `ccx intake` 把你在私人仓库开的带标签 issue 当任务取走、做完在 issue 里回报（[说明](intake.zh.md)；`ccx intake` 不推荐，直接把 issue 链接给总管）。 | 前三个真机可用；`ccx discuss` 真跑过两次，先两家、后三家（Codex、Claude、DeepSeek；[记录](research/2026-10-25-discuss-three-vendors.zh.md)）；`ccx intake` 实验性：只用假 `gh` 测过，没对真实 GitHub 跑过 |
| **3. 共享记忆** | 个人层（你的 hub：记忆、技能、MCP、账本）和项目层（`.ccx/`：背景、日志、交接、断点）。开局 hook 只推对方新写的几行；`ccx handoff` 换主导接力，`ccx fresh` 把长对话交给同一工具的新对话。**共享工作上下文**（[说明](shared-context.zh.md)）：用代码从各家会话记录摘出“最近在做什么”，派活时附上（`ccx run --context`）、按需看（`ccx peek`）、每轮推一行——各家仍各有自己的上下文。 | 真机可用；共享工作上下文：在专门需要它的任务上一次做对 36/36，不带 7/36（[A/B](research/2026-10-25-shared-context-ab.zh.md)） |
| **4. 分工合作** | 5 个问题打出难度 → 选智能体、模型、强度并给出成功率；算下来自己做更划算或该先拆，就直接说不派。`ccx batch` / `ccx q` 并行（热车道是实验性、已测不推荐，见下方结果），长任务断了 `ccx task resume` 接着做。 | 选模型真机可用，但先验没校准；队列只有模拟测试 |
| **5. 省和高效** | 子智能体精简启动；另列的 B3 精简开关是实验性、已测不推荐（见下方结果）；`ccx lead` 看主导每轮重读多少（`--breakdown` 拆开看、`--cache` 找缓存断在哪、`--suggest` 给主导自己的档位建议）；`ccx sum` 只把大段输出里要紧的给主导。 | 工具都在，省多少取决于用法；另列的 B3 未证明可靠节省 |
| **6. 信任之前先检查** | ccx 自己重跑验收命令（`--check`）；另一家的模型独立审查改动（`--review`）；每次记对错（`ccx verify --ok 0 --reason wrong`），没人判的 12 小时后按证据记“大概对/错”；`ccx trial` 做一周正式对比。 | 检查机制真机可用；自动结论还没被抽查过。**不承诺质量不掉：**委派时质量可能下降（pg1：主导自己做 25/30，委派 12/30，子智能体是便宜的 luna-low，所以下降一部分来自模型选择，不只是 ccx；第 5 轮首次 ccx 17/20 对自己 19/20，那是该轮修复之前的结果，之后的 ccx 运行是 18-20/20；另外，B3 的精简开关 `clean = true` 对比日常配置输了 3 对，27/30 对 30/30，没过登记规则），检查通过也不等于做对了。数字见 [pg1](measured.zh.md#外部基准polyglot-pg12026-10-31)、[第 5 轮](measured.zh.md#第-5-轮开发集)、[B3 报告](research/2026-10-31-b3-lean-switches.zh.md) |
| **7. 不丢可控** | 改配置先预演、真改前备份；`ccx undo` 撤回某次运行的改动；`--worktree` 让 Codex 的改动（和 Claude 的 Edit/Write）不落在你的工作区，Claude 的命令行命令仍可能碰到别的文件夹（`--mode read` 在 Codex 上是沙箱，Claude 的不是写入屏障）；子智能体不能再派子智能体；`ccx ui --overview` 在本机显示谁在干什么、什么等你拍板，按钮（停下、记对错、再改一轮、改预算）先给你看要运行的 `ccx` 命令，再点一次才运行。 | 真机可用；总览在 Edge 和桌面端内置浏览器里开过 |

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/architecture-dark.svg">
  <img alt="架构图：Claude Code、Codex、DeepSeek 都连到 ccx，谁都能当主导或接活；主导把简报交给另一家在后台跑、交回 JSON；ccx 选模型、重跑验收、请另一家审查，每次派活写一张收据（花费、验收、审查、结论、撤回）进账本，并从各工具自己的会话文件读出共享工作上下文；下面是个人层（hub：共享记忆、技能、MCP、账本）、项目层（.ccx：context.md、日志、对话板、交接、断点、撤回快照、队列）和本机页面 ccx ui（收据、token 去向）。Gemini CLI 只有子智能体适配器，没真跑过" src="assets/architecture-light.svg" width="100%">
</picture>

## 一件活改两个仓库

```
cd server
ccx run --also ../client "把字段 user_name 改名为 login，这边的接口和调用它的客户端一起改"
ccx undo <run_id> --apply
```

一个任务、一个 AI、一次运行；它可以改所在文件夹里的文件，也可以改 `--also` 写的那个文件夹里的。

- **结果里写明两边各改了什么**，是 git 看到的，不是 AI 自己说的：回执和 `ccx show` 里有 `"folders": [{"folder", "changed", "new"}, ...]`。
  第二个仓库里的文件，用 `ccx show 文件` 也查得到是谁改的。
- **`ccx undo` 两边一起撤，要么都不撤。** 它先看两边；有一边撤不了，就什么都不动，并说明是哪边、为什么。只想撤一边用 `--only 文件夹`；另一边没撤之前，这件活算「撤了一部分」。
  网页上不撤这种活，只显示该敲的命令。
- **只有 Codex 和 Claude Code 能做**，不管是你点名还是 ccx 自己挑，额度用完换另一家接着做时也一样。各自只多放行这一个文件夹：Codex 的沙箱照旧开着
  （两边的 `.git` 都写不了；你自己写在 `[permissions.codex]` 里的参数照旧排在后面生效），Claude Code 用 `--add-dir` 加上它。
- **第二个仓库和第一个过同样的关**：第一次让 AI 改那里的文件，要等你点头（`ccx held`）；那边有别的活在干、那个项目的自主等级是 L0、
  或它自带的设置会启动程序，都不开工。那边的 git 设置变了、有人推了它的主分支，也照样报告。
- **第二个文件夹只能由你在派活的命令里写。** 项目里的文件写不了，ccx 派出去的 AI 也写不了。`ccx resume`、`ccx run --after` 和返工会自动带上它；
  如果它和上一次运行结束时不一样（你提交过或改过），就停下说明。上一次是半路断掉的（断电、被杀），ccx 只看得出那边有没有新提交，看不出改动是谁做的，会把这一点告诉接手的 AI。
  如果你只提交了第一个文件夹就接着做，撤回后一次运行时两边都只退到那个时候。
- **检查通过，还要真测到第二边才算。** `--check` 在第一个文件夹里跑。它过了、第二边又有改动时，ccx 会在两边的副本里拿掉第二边的改动再跑一遍：
  这时有测试失败，而带着改动的副本里能过，才算数（`reached_beside: yes`）；不然就写「没核实」，并写明原因。这要多跑一两遍检查，不问 AI。所以检查命令要走到另一边去，
  用从一个文件夹到另一个的相对路径（`../client`），别写完整路径，也别用装着完整路径的变量，比如 `pytest -q && cd ../client && pytest -q`。副本里没有的东西会让它停在「没核实」：
  `npm test` 要用的 `node_modules` 就被 git 忽略了，写进那个仓库的 `.worktreeinclude`，副本里就有。这件活自己在第二边写过或改过的测试、测试设置和检查脚本也一样，会点名让你看。审查的 AI 会拿到两边的改动。细节见 [check-baseline](check-baseline.zh.md)。
- 两边必须是两个独立的 git 仓库，谁也不在谁里面。暂时不能和 `--worktree` 一起用。队列（`ccx q`）、`ccx batch`、`ccx way` 和 MCP 派活工具暂时还不能写第二个文件夹。

**实验性**：在 Linux 上用真的 `codex` 0.180.0 和 `claude` 2.1.358 连替身服务试过：两家都改到了两个仓库，`ccx undo` 两边都撤回了；在 Codex 的沙箱里，
第三个仓库和两边的 `.git` 都写不了。Claude Code 在这里没有沙箱，要让它的读写工具只碰这两个文件夹，得开 `claude_subagent.stay_in_folder`（默认关）。其余用假 CLI 测过；
还没用真模型试过，也没在 Windows、macOS 上用真工具试过。

## 给它看一张图

```
ccx run --to claude --image shot.png "按钮像图里这样被切掉了，查出原因"
ccx run --to codex --image before.png --image after.png "改成第二张的样子"
ccx resume <run_id> --image now.png "还是不对，你看"
```

模型收到的是图本身，不只是文件名。可以是 PNG、JPEG、GIF、WebP，每张最多 5 MB，一件活最多 20 张、合起来最多 20 MB；是什么图看文件开头的内容，不看名字。
不是这几种、太大或文件不在，命令当场停下，什么都不开工。

- **Codex 和 Claude Code 能收图。** Gemini CLI、Antigravity、dsh 和各家 provider（DeepSeek 等）收不了，或者 ccx 不知道它们收不收得了：用 `--to` 点名它们时
  不开工，并说明谁能收。ccx 自己挑人干活时挑能收图的，额度用完换另一家接着做时也一样。审查的人里能收图的排在前面；一个都没有时，审查结果里会写明它没看到图。
- **图跟着活走。** 开工时先复制到这次运行的文件夹里，之后原文件可以挪走或删掉。重试、接手的另一家、审查的那个、`ccx run --after` 都拿得到；
  `ccx resume` 只发那段对话还没看过的。你点名把这样的活交给看不了图的 AI（`--after RUN --to gemini`）时，它照样接着做，但会被告知缺哪几张，好让它来问，而不是猜。图的副本没了时也会这样说明。
- **回执写明哪张图给了谁**：`"pictures": "shot.png; sent to codex, claude"`。`run.json` 里还有每张图的校验值。
- **图放在哪里都行**，不要求在项目里：截图多半不在。它会发给干活那家和审查那家的服务，所以只给它们可以看的图。
- 图是对方的服务拒收的（文件坏了、几千像素的长截图），就换一张小些的，加 `--new` 重新派：被拒的图可能还留在旧对话里。
- 队列（`ccx q`）、`ccx batch`、`ccx ask`、`ccx way`、`ccx discuss`、MCP 派活工具和聊天页暂时还不收图；`ccx relay continue` 不转交图。

**实验性**：用真的 `codex` 0.180.0 和 `claude` 2.1.358 连同一台电脑上的替身服务试过（两家都送到了图的内容），其余用假 CLI 测过；还没用真模型试过。

## 命令：日常的在前，一个不删

`ccx -h` 只列 8 个日常命令：`setup`、`doctor`、`run`、`show`、`resume`、`stop`、`undo`、`ui`。
`ccx advanced`（等于 `ccx -h --all`）列出所有分组：记忆和上下文（含 `mem`、`handoff`）、账本和报告（含 `verify`、`lead`）、
智能体之间（开着的会话互相调用的 `peek`、`board`、`say`、`reply`）、进阶（工作队列、hub、多个项目、安装接线：`q`、`init`、
`projects`、`where`、`intake`、`sync`、`mcp`、`config`、`uninstall`、`repair`、`agents`、`ask`、`now`、`demo`）、维护，开发者用的放最后。`ccx dev` 列出开发者命令
（`trial`、`ab`、`bench`、`improve`、`namecheck`）；`ccx dev trial ...` 就是 `ccx trial ...`。`ccx run -h`、
`ccx resume -h`、`ccx verify -h`、`ccx lead -h` 里不常用的选项放在 "advanced" 标题下。只改帮助排版：每个命令和选项
名字不变、照旧解析（`tests/data/cli_surface.json` 冻结了完整清单，有测试核对）。

## 能力表：按厂商、模型和任务积累证据

`ccx ability`（在 `ccx advanced` 的高级组可见）从 hub 账本和仍可读取的运行记录，按 `plan`、`code`、
`fix`、`test`、`review`、`docs`、`read` 七类分别统计。`review:` 标签的审查运行归 `review`；明确的只读模式
归 `read`；其余按任务文字里最先出现的中英文动作词判断，例如“修复错误再测试”归 `fix`，“添加测试”归 `test`。
显式任务类型优先于关键词。没有动作词时，已有五问记录的 `novelty = new` 提示 `plan`，否则归 `code`；
文件数、耦合和风险本身不能判断任务类型。

`ccx ability set` 不推荐：它不影响路由；要选模型，给 `ccx run` 加 `--to` / `--model`。

```bash
ccx ability show --vendor codex --task fix
ccx ability show --json
ccx ability rebuild                         # 回填旧账本，或修复缓存
ccx ability set claude.opus plan prefer
ccx ability set codex.gpt-6-luna code avoid
ccx ability set codex.gpt-6-luna code clear  # 移除用户设定
```

每格包含样本数 `n`、做对数 `ok`、`ok_self_checked`、其他未验证数、失败数、做对率 `ok / n`、已独立成功运行的
已知成本中位数、记录时长中位数、effort 分布和最近运行/verdict 的时间。`ok_self_checked` 表示**未独立验证**，
即使收据通过，也不计入 `ok`；证据缺失仍是未验证。**什么算一次：**只有带非 soft verdict 的运行才进入 `n`，
且排除 partial、仍在运行的任务，以及环境、配额或人为停止。计为做对还须同时满足 `kind = ok` 和正 verdict；
负 verdict 计失败。`ok_self_checked` 单列，始终不算做对。没有 verdict 或只有 soft verdict 的运行不进分母，
也不算失败；其未验证/自测数和 effort 元数据仍可在 `n` 之外显示。正 verdict 但 kind 未知仍是未验证。
停止类型与 UI 的 open 口径一致：`env`（含沙箱错误 1223）、`quota`、`user_stopped`、`over_budget`、
`policy`、`needs_write`、`timeout`、`no_answer`；这些停止即使带 verdict 也不算失败。
缺失成本/时长为 `null`，零仍为零，每个中位数附已知样本数。
API 等价成本 `ae_usd` 与实际计费 `cost_usd` 分开取中位数，显示时优先 API 等价成本；
这个指标不是“总花费 ÷ 成功数”。记录时长覆盖该 run 的各次尝试，不包含主导和审查员的整个工作流。
**本地 n < 5 显示“数据不足”**；`n = 0` 时做对率为空。评测、内部探针和 dismissed 运行不进入本地统计。
一个 run 只计一次，归最后实际执行的模型，成本/时长使用整次 run 的记录（含之前的尝试），effort 保留为分布。

`median_usd_per_success` 仍是已判成功样本的已知成本中位数；`cost_totals` 则按费用口径分别给出
`spend_all_usd`（该格全部观察的已知费用累计，含失败、未验证运行，以及配额/预算/超时/人为停止或
partial/running 运行已有的费用）、`right_n`（已判成功数）、
`missing_cost_n`（缺少该口径费用的观察数）和 `usd_per_success_all = spend_all_usd / right_n`，顶层同名字段
依次优先 `ae_usd`、`cost_usd`、`usd`，由 `spend_all_cost_basis` 标明口径（全部费用未知时累计为 `null`，成功数为零时比值为 `null`）。
仅有费用的记录不创建能力格子、不改变成功计数；缺失费用保留未知，因此比值可能不完整；
最终模型承担整条链的记录成本，这反映工作流，不等于模型固有能力。

`<hub>/ccx/ability.json` 是带版本的缓存：`cells` 存统计摘要，`entries` 存每个 run 的指纹和数值观察。
brief 仅用于判断类型，不复制进缓存。命令层的 verdict 路径（`verify`、队列完成/接受、undo 标错、启动 hook
的 sweep）会刷新；未变的 run 复用观察，只重算受影响的格子。短暂 `PermissionError` 不会缓存未读文件的指纹，
下次查询会重试。`q accept --dry-run` 不刷新，也不创建能力缓存或锁文件。查询还会补上 Python API 直接写入的 verdict。
`rebuild` 从整个账本重建，仍在时利用 run.json/brief.md 补齐资料；无法恢复的信息保留 unknown。
同一 run 的重复 verdict 替换旧观察，不增加样本。

也可直接编辑 `<hub>/ccx/ability-overrides.toml`：

```toml
[claude.opus]
plan = "prefer"
[codex.gpt-6-luna]
code = "avoid"
[codex."gpt-6.1-sol"]
review = "prefer"
```

带点的模型名要加引号。覆盖项优先于观察建议，标注**“用户设定”**（`preference_source: "user"`），不改统计证据。
`set` 保留其他条目和注释。provider 按配置的厂商归属处理，通过其他 CLI 调用的 DeepSeek 仍归 DeepSeek。

冷启动读取 `ccx/data/ability-seed.json`，以**带来源的独立工作流测量**显示，不伪造本地样本，也不混成一个模型胜率。
全部 16 条来自[实测页](measured.zh.md)，每条的 `source` 指向对应英文段落：hc1 的 self/builtin/ccx2 三行
（做对数、每成功总成本、墙钟中位数）；r5 的 self、builtin、r5d builtin2、r5f builtin 和
r5e/r5f/r5g/r5h ccx2 八行（同样三列；r5g 的成本和时长在表里，由已公开的结果行算出，见表下说明）；pg1 全部 30 题的 self/ccx2/direct 三行；
r4 只收录已公开的每成功成本 $0.595（ccx2）和 $0.567（self）。r4 的样本数、正确数、时长、模型，以及
builtin 的模型身份留空。这些数字测的是工作流（ccx2 含主导），任务集和版本不同；`code` 只是粗分类，
不能据此断言某厂商擅长某一类任务。冷启动本地 n 仍为零，本地中位数仍为空。

**本次不接入路由决策**：`ccx route` 仅增加 `ability` JSON 字段，显示推断类型和各候选摘要；原来的选择、
升级路径和字段不变。后续再把能力证据与角色表、配额一起接入。需要 token 的只读接口
`/api/ability?vendor=codex&task=fix` 提供同样数据，本次不增加页面或前端控件。

`ccx route` 只印答案：选谁（`rung`、`ladder`）、为什么、把握多大、大约多少钱，给了 `--lead` 还有 `choice`。`ability` 里只列这台电脑上有记录的、
或你说过偏好的型号。空的、重复的和算的过程不印；要看全部字段用 `ccx route --full`，或设 `output.lead full`。留下的字段，名字和值的类型都不变。

## 查看当前项目的未结事项：`ccx now`（实验性）

`ccx run --bg` 或 `ccx resume --bg` 返回编号时，后台可能还在准备工作副本。
在首条运行记录写出前，`ccx now`、`ccx ui` 的总览和工作台会显示编号并提示正在等记录，最多保留十分钟。
此时还不能确认任务是否已执行或进入队列。API 在 `starting` 里列出它，聊天页会说正在准备。
如果提示本机后台进程已退出，先核对编号再决定要不要重试。无法确定所属项目的近期启动只计入 `incomplete`，不显示编号。
启动成功后才写标记，网页启动和自动恢复也一样；网页按钮点的「接着做」还没有。标记不保存任务正文。单有日志不能证明启动成功。
正式运行记录一出现，列表就以它为准。

在项目里运行 `ccx now` 查看只读现状卡。先列等你的，再列卡住、在做、排队和已交付待验收的事项。
「等你的」有六种：智能体在留言板上问你的问题；AI 经 MCP 想派、要你先同意的活（[说明](mcp-jobs.zh.md)）；ccx 派出去的 AI 敲了只有你能办的命令（[说明](threat-model.zh.md)）；ccx 停下来等你看过的仓库设置或 AI 工具设置（`ccx held`）；
放到 GitHub issue 上问你的问题（`ccx intake`，每个项目里都会显示）；
工作队列里不是 ccx 写进去的内容（`ccx q confirm`）。后五种是同一份清单，`ccx ui` 的网页和开工时那句「有 N 件等你」也读它。
每次都重新读取本地运行、队列、留言板和未结束的断点任务，七天前的未结事项也保留。检查通过只说明当时那一版，
当前版本显示为未知。`incomplete` 统计读不了的工作记录条数，再加上会话列表读取不完整的工具数，每种工具只计一次。
在跑的活，行尾写它的 AI 还没跑完的那条命令，没有就写最近做的一件事（`running pytest -q`、`read a.py`，密钥遮掉），和 `ccx show <id>` 的 `doing` 一样：
每次现读它的程序打印的内容，那里看不出来、或 ccx 正在检查或审查时就不写（#1835）。
断点任务最后一条进度（`progress.jsonl`，没有时用计划文件的保存时间）比之后更新过的派活或 PR 早十分钟以上时，
会写“N runs or PRs updated since its last entry: may be out of date”（JSON 里是 `later`）。这些派活和 PR
不一定是同一件事。会话不算在内，因为发起查询的会话总是更新；正在跑的断点也不标。不会改写任何东西。
每行只写人用得上的：`check passed, no review`（检查过了、没人审）、`check failed`（检查没过）。一切正常的、还没轮到的、没法知道的不写，
全部状态在 `--json` 的 `facts` 里。没做成的，用 `why:` 写原因，用的是 AI 或 ccx 的原话，最多 160 个字符（JSON 里是 `why`）；行里已经说清的（如 `check failed`）不再写。

“Sessions in this folder” 涵盖当前目录或项目根目录下最近 24 小时内写过记录的本机主会话。本机看不到云端会话。
短卡用一行显示各工具的会话数和最近活动时间，优先展示待验收的交付。用 `--all` 时，会话组排在 “Running” 后面，
逐条显示工具、短编号、最后写入时间和“待关联”。两种视图都跳过 ccx 子任务，不展示或保存对话内容。
“有改文件的迹象”只表示发起过编辑调用，调用可能失败。JSON 用 `source: "session"`、`group: "active"`
和 `facts.edit_call` 表示。遇到读不了的会话（例如 Python 缺少内置 zstd 解码器，无法读取压缩的
Codex 或 DeepSeek 日志），`incomplete_sessions` 会列出受影响的工具，其余结果照常显示。
Antigravity 的对话（实验性，按 Antigravity CLI 1.6.1 核对过）来自它自己的索引：`~/.gemini/antigravity-cli` 和
`~/.gemini/antigravity` 里的 `conversation_summaries.db`，只读。工作区是当前目录或项目根目录、且索引记的修改时间在最近
24 小时内的才算。状态显示为 `not linked, idle|busy|stopped`；对话内容本身不读，所以卡片写“edits not read”，
JSON 里 `facts.edit_call` 为 `null`。子对话不列；有读不了的行时，Antigravity 记为读取不完整。

只有 GitHub 来源会联网。卡片只查询本项目的 GitHub.com 远端 `origin`（或唯一远端）。`gh pr list` 先查最多
100 个开放 PR，再查最近 7 天合并的最多 30 个 PR，每次最多等 4 秒。已合并的 PR 只在 `--all` 和 `--json` 中显示。
开放 PR 中，CI 失败的归入“卡住或失败”。已就绪且 CI 通过或没有检查（`facts.ci: "none"`）的归入“已交付待验收”。
其余草稿和仍在等检查结果的 PR 归入“进行中”。
检查都已结束、有取消且没有失败时，`facts.ci` 显示 `cancelled`。这类开放 PR 放在“卡住或失败”里，摘要单列取消数。
同名检查可能来自不同的工作流，验收前要看具体记录。有失败时先报失败，没有失败但仍有检查在跑时显示等待。

`ccx now` 只认仓库本地 Git 配置里为 `origin` 或唯一远端直接声明的第一个拉取地址。关联工作树使用仓库的公共配置。
选中远端的空 `url` 可能清空之前的地址。即使后面又写了新地址，卡片也会跳过 GitHub 查询和缓存，来源显示为
`not applicable`。遇到 `include` 或 `includeIf`、启用了 `extensions.worktreeConfig`、拉取地址匹配
`url.<base>.insteadOf` 改写规则，或无法可靠解析配置时，卡片也会跳过查询和缓存。只影响推送的规则
不改变拉取地址。识别远端时，卡片不运行 Git，不读取引用文件、`config.worktree`、用户或系统配置，
因此无法识别仓库配置之外的地址改写。

PR 正文的 `Fixes #N` 或 `Refs #N` 与本地事项提到的 issue 编号一致，或分支名含运行或队列编号，就会关联。
例如 `release/q1-report` 会关联队列事项 `q1`。`external, not linked` 表示没有匹配到明确引用，标题相似也不会关联。

JSON 顶层的 `github` 字段用 `live` 表示刚查询成功，`cached` 表示命中 hub 缓存，`not applicable` 表示没有识别到
本项目的 GitHub 远端。另有三种状态会让 `incomplete` 增加 1。`limited` 表示开放 PR 达到 100 条上限或已合并列表查询失败，
仍会显示已查到的开放 PR。已合并列表有意只取 30 条，按创建时间从新到旧（GitHub 搜索不能按合并时间排序）；这不算不完整，`github_merged_capped: true` 表示更早的合并可能没列出。`stale` 表示刷新失败时沿用旧快照，或离线时使用已过期的快照。`unavailable` 表示没有
可显示的快照。缓存快照必须是 JSON 对象，其中的 `pulls` 必须是数组。`--offline` 只读缓存。
即使原缓存已损坏，查询失败后也会等 5 分钟再重试。`--refresh` 跳过 5 分钟缓存和失败后的等待时间，立即重查。

短卡约 1200 字符，`ccx now --all` 列出全部事项，`ccx now --json` 输出全部事项（已合并 PR 受上面的条数限制）、分组和证据（留言没有运行证据）。因 git 设置停下的那次运行在里面带 `"told": true`：写着该输入什么的那一条说的是同一件事。
不调用模型、不标记已读。用虚构项目和模拟的 `gh` 做过离线测试；两条 `gh pr list` 查询也用 gh 2.106.1 对真实仓库只读跑过（2026-12-19）。

用 `ccx config set lead.now_inject true` 开启实验性提示（默认关闭，尚未在真实桌面应用中验证）。
会话启动时，`ccx mem delta` 附上最多 1200 字符的现状卡，开启 `lead.slim_context` 时只列各组数量。
每轮 `ccx turn` 只提示本会话上次看到卡片以来的变化，最多 300 字符。没有会话 ID 或没有变化时不加提示。
两项上限都计入实际输出的换行符。只有会话短编号的显示长度变化时，不会触发提示。
钩子拿得到会话号时，两个钩子都排除当前会话；GitHub 数据只读缓存。启动时先做维护，再用钩子剩余时间计算卡片（总时限默认 2 秒）。
每轮卡里第一条变化太长时会截短；用 `ccx now --all` 查看省略的事项。同一会话的另一个钩子在 100 毫秒后仍未释放锁时，本次跳过卡片，待提示的变化留到下一轮。
活跃会话即使没有变化，也会在记录满一天后刷新。定期启动维护会清理共享数据目录 `ccx/now-readers/` 下超过 7 天的会话记录和超过 1 小时的临时文件。
没有启动钩子的工具可用 `ccx sync --only memory --apply` 更新托管规则，提醒它在会话开始时运行 `ccx now`。
运行 `ccx config set lead.now_inject false` 关闭后，下次应用记忆同步时会移除这行提醒。

共享数据目录里的一条坏记录可能让所有项目的卡片都显示不完整，另设 `CHECKPOINT_ROOT` 或在子目录里建了
`.ccx/queue` 则可能让部分断点任务消失，且没有提示。
只有通过 `ccx.py` 或 `bin/` 下的启动脚本运行 `now` 时，才会禁止写入 `__pycache__`。

## 实时看：`ccx ui`

`ccx ui` 打开[聊天页](chat-page.zh.md)（实验性）：一个框说你要做什么，一屏看谁在做什么。这一节讲的是总览，在聊天页的「总览」按钮里，也可以用 `ccx ui --overview` 直接打开。

首页的**今天**一行保留本周汇总，增加派活记录的 API 等价费用（`[billing] mode = "subscription"` 时同时
显示配额单位）、各家配额用量和 `needsyou.waiting()` 返回的待判定条数（复用页面 Reader，只在账本或近期运行文件
变化时重算）。链接分别打开选中**全部项目**的今天 token 页、配额详情和
待处理总览。费用按所有项目中运行开始时的本机日期计入，包含该运行的审查；不含主导对话、评测和测试，
也不把一次跨午夜的运行拆到两天。

窗口宽度不超过 720 个 CSS 像素时，**总览**（`#/all`）先列待办，再显示**今天**的汇总。点**额度**可以看各家所有时段的读数，
包括暂时读不到的项。打开**菜单**可以找项目、任务、智能体对话和显示选项。输入搜索词也会展开菜单。
在菜单或搜索框里按 Esc 可以收起菜单，在回复框里按 Esc 则保留编辑焦点。
选择**总览**会把焦点移到正文标题，已在总览时再选一次也有效。有待办链接时，按一次 Tab 就能到第一条。
对话、用量或运行列表加载完成后，标题会保留焦点。如果你已移开焦点，页面不会把它拉回标题。

账本、留言板或队列里有读不出来的行时（坏了、不是 UTF-8，或缺了每行都该有的字段），首页和总览会写明有多少行没算进去
（`/api/data` 里的 `unreadable_lines`），工作台的提示也写出条数，`ccx now` 把它们计入 `incomplete`。留言板里有编号但缺话题、发送者或收件人的消息，首页照常显示，
所以不计；工作台和 `ccx now` 没法列出它，会计入。
队列命令因为这样的行拒绝读某个队列时，工作台仍列出它的条目，但不给「验收」「退回」；对这个队列的运行用 `ccx verify`，
也会在写入任何东西之前停下。

运行列表和详情显示 `max_usd` 预算停下及未跑的审查、`review.error` 原因，并从 `quota_fallback` 或 quota
尝试显示配额改派；原请求智能体取首个 attempt，实际智能体取最终 `to`，兼容已落盘的旧记录。
`substituted_for` 本身不证明配额原因，跨厂家也一样：没有显式原因或配额证据时保留 `unknown`。
原有状态筛选与预算、审查显示状态筛选均保留。
总览顶部的额度面板读 `GET /api/panel/quota`（见 [只读面板](panels.zh.md)），侧栏从 `/api/data` 获取配额；只读且需要认证的 `GET /api/quota` 返回同一批缓存读数，首次扫描不阻塞请求。
字段包含用量、重置时间、`read_at`、`freshness`（分钟）、`stale`、`auto_refresh_min`、`unknown`、`loading`、
`read_error`、`reader`、
`refresh_command`，以及最近探针的 `error` /
`probe_at`。超过 `[quota] auto_refresh_min` 的读数标灰并写“过期”（关闭自动刷新时用 60 分钟作为显示标准）。
没有读数或读数已跨过重置时间时保留 **Unknown**：Claude 提示 `ccx quota --probe`，Codex 提示
`ccx quota --refresh`；其他厂家显示 **no quota reader**，不给命令提示。首次扫描期间每家都保留占位行并显示
“读取中…”，扫描失败时显示错误短语；这两种状态不提示探针。打开页面不会调用探针。“今天”的窗口名与
配额面板使用同一本地化文案，配额单位最多显示两位小数。

角色按钮用结构化 JSON 的 `task`、`role` 和可选的 `mode` 传递请求，多行任务原样进入一个 argv 参数，不经
shell 拆分。编辑生成的角色包装草稿或切换项目后仍走结构化路径；改成 `ccx say` 等其他命令时恢复命令预览。
预览明确标出**只读（read）**或**写入（write）**并允许切换。角色配了 mode 时优先用配置；否则
复用 `modes.py` 推断写入请求，显示命中的操作词，意图不明时界面默认只读。切换后重新生成预览和 nonce。
I1 的白名单、同源检查、限长和一次性确认仍然有效，确认的 argv 就是执行的 argv；CLI 模式推断和原有命令
输入接口不变。

**首页是一个项目一张图**（P2-10）：中间是这个项目里的智能体和它们之间的往来（谁给谁派活、对话板话题、`ccx discuss` 讨论；被机器连续条数上限停下的话题、在问你的消息列为待办）；左边是共享记忆，连到说明里带了便签的那几次派活（从派活说明本身读出，不靠猜），以及这些派活最后对没对（你的判断；运行本身失败算错，被你停下、超预算、环境问题不算）；右边每次派活一张收据（谁派给谁、档位和实际用的模型档、花费、check 覆盖了哪些测试、这次派活有没有改自己的测试、审查结论、你的判断）；顶上是本周的 API 等价花费（记录里的 token × 价格表，不是账单；测试和评测不算），按实际用到的档位分开，其他做法只列已发布的实测表，不估算；底下是能力表（谁擅长什么），记过对错的活不够时显示“数据不足”。下面这些页面都还在原处：带全部待办和按钮的总览在 `#/all`。

<img alt="ccx ui 首页：一个项目一张图——顶上花费，共享记忆、智能体和对话、收据（演示数据）" src="assets/ui/map-zh.png" width="100%">

`ccx ui --overview` 在本机打开一个页面：有什么等你处理（红框 = 要你拍板，橙框 = 要你 review；不属于哪次运行的活、停下、issue 问题和等你认的队列内容也列在这里，写明要做什么、输入哪一行，网页上不能直接答）、谁在干什么（每个智能体一列，新加的自动多一列）、额度按现在的速度够不够。点任何一块，右边显示原因、依据和按钮（因本机环境停下的运行，`kind: env`，显示修复提示和 `ccx doctor`，不给“再试一次”；hub 还是空的时，首页说第一步该运行什么）。它也是总管看板：`ccx projects` 目录里的所有项目（项目里有工作队列，就算这里最近没派过活也会显示；没动静的项目只占一行；项目页摘出它规则文件里讲审批的原句），以及这个月子智能体花了多少；省了多少要等 `ccx trial` 实测之后才显示（到目前为止实测总花费基本持平，见 docs/measured.zh.md；和 `ccx report` 同一规则）。会改东西的按钮——停下运行、记对错、再改一轮、续跑、允许它改、改队列预算——先显示要运行的完整 `ccx` 命令，再点一次才运行；会启动子智能体的按钮会写明要花钱，并在后台跑。页面只告诉服务端“按了哪个按钮”，从不发命令；服务端只运行固定几条 ccx 命令，按参数列表运行（不经过 shell），只接受这个页面自己的请求（同源、口令、一次性确认）。“建议记下的事”每条有同意/拒绝按钮。显示页面只读 ccx 和各工具本来就写下的文件，不调用任何模型；只监听 127.0.0.1，页面关掉约一分钟后自己退出（若当时在后台标签页，最多 5 分钟）。要你 review 的卡片并排显示“它说”（它的总结、它说自己怎么验证的）和“ccx 实际跑了”（验收命令、退出码、最后约 800 字的输出），下面是实际改动的文件和 diff：用 ccx 自己给这次运行记的快照算（运行前的树 `undo.json` 到运行结束时的树 `end.json` 或 `undo.json` 里的 `after`），从不对着现在的目录算；它报的文件和实际改动对不上时，用红框列出差别。diff 太长会截断并写明“已截断”；没有这些快照的旧运行照旧只显示它自己报的文件，并加一句说明。运行本身或接续它的运行还在跑、或者已经结束但它的 AI 自己还在跑时，撤销按钮和终端里的 `ccx undo <id> --apply` 都会拒绝（#888）：先 `ccx stop`（进程已经没了、记录却停在“运行中”的，它通常也会收掉；收不掉的情形见 #1045）。撤销过的运行，卡片显示“已撤销”；`undone.json` 里记着没能放回或没挪走的文件时（旧版 ccx 留下的还会多几种）显示“部分撤销”并点名（文件多时只列前面的并给总数）；记录读不了时如实说明，不当成撤全了。旧版本写的记录不一定有这些项，这类卡片可能仍显示“已撤销”。总览（`#/all`）列出所有正在跑的运行（谁在跑、跑了多久、知道的话还有 token 数），每条带“停下它”按钮，同样要再点一次确认。页面在后台标签页时，“还开着”的信号会说明这一点，服务端这时等 5 分钟而不是 1 分钟才退出。待办小标签改成按钮（键盘可达），新待办会通过读屏播报。“智能体对话”页面显示各智能体在对话板上互相写的话（`ccx say`），最新的话题在前；被机器连续条数上限停下的话题、在问你的消息（`@person`）会出现在待办里，你可以直接在页面上回复：先给你看，再点一次才以你的身份写入（via ui），最多 4000 字，永远不会运行（[对话板](board.zh.md#在-ccx-ui---overview-里看和回复)）。`ccx ui --export 快照.html` 生成静态副本，像密钥、密码的字（和完整的提交号）换成 `[redacted]`，交给别人前自己再看一遍；`ccx config set ui.lang zh|en` 选语言。**实测与 token 去向**页面（只读）分三部分。(1) 已发布的数字（留出集和第 5 轮两张表：做法、做对、每次成功的花费、用时中位数；留出集里只看外部仓库的那几行是干净的，单独成一张小表；每张表的限制写成一行，并链接 [实测](measured.zh.md)；有测试按做法和轮次逐格对照 measured.md 和 measured.zh.md 里的表），下面是你自己账本里的数字（运行次数、成功率、每次成功的 API 等价花费，按模式和智能体分），标明“你自己的运行，不是对照比较”。(2) token 去向：Claude 和 Codex 记在同一本账上，按任务分组（没有任务按标签，再没有按单次运行）；每次运行显示新读入、读缓存、写缓存、输出 token 和 API 等价花费（日志里读得到时，还有它自己这段对话发了几次请求、首请求的输入、平均每次请求的输入——也就是每次重发的那段前缀，省 token 的改动要降的就是这几个数；这里不算子会话的请求，而 token 那几列含子会话；还有“重复付费”：这段对话以前送过、后来的请求却没从缓存读回来的部分，隔一阵再接着做的第一次请求也算，超过 5,000 token 且超过前一次请求输入的十分之一才计，比前一次短一成以上的当作压缩过、不算，是估计值，通常偏低；日志没写明，或接着做时读不到以前那次请求的，不显示），下面是它自己开的子会话（Codex 的来自运行记录里的 `codex_children`，Claude 的来自子运行的 `<session>/subagents/*.jsonl`）及其占这次运行的比例；一次运行的总数本来就含这些子会话。续跑或接着做的运行只显示它的子会话新增的部分（减掉前一次运行自己的记录，不受筛选和分组影响）；几次运行共用一个 Claude 会话时，每次运行只算自己那段时间里的子智能体轮次。比例不封顶：超过 100% 时页面会说明两边的数对不上。可按今天 / 7 天 / 全部和项目筛选（用了 `ccx ui --project` 时，“全部项目”也真的是全部）。按智能体的合计大的在前。只列最新的 40 个任务，并写明省掉了多少，以及它们的 token 和金额。(3) 主导对话：派过活的主导会话，最新的在前；打开一个时才读它的会话文件，用的就是 `ccx lead --breakdown` 和 `ccx lead --cache` 的函数：每一轮重读的内容按部分有多大、建议，以及提示缓存断开的那几轮和可能的原因。只读账本里点名的会话；返回内容有大小上限；所有标签和会话文字都转义；hub 为空时说明该先运行什么。每个项目页（以及任务的“经过”下面）有**谁在主导**：现在由谁主导、每段时间由谁主导（来自 `.ccx/handoffs/` 里的交接记录），以及“交给 Codex 继续”/“交给 Claude 继续”（装了 `dsh` 的机器上还有 DeepSeek）。按钮同样要再点一次才运行 `ccx handoff --to <另一个> --by <当前> --cwd <项目>`；当前主导在这个目录的对话文件存在时加上 `--from-transcript <当前> --no-model`（只用代码整理，不调模型）。结果是交接文件和一行给那个工具的话。Claude Code 和 Codex 在那里新开对话会自动显示这份交接，说一句“接着做”就行；DeepSeek 不会，要把这一行贴给它，让它去读那份文件。找不到那个对话文件时，交接是空白模板，页面在确认前和完成后都会说明：先自己填好。写给某一家、还没在它开工时显示过的交接，Claude Code 或 Codex 在这个目录开工时也会看到：没有写给自己的交接时整份显示，并注明“如果你在接手这份工作，它就是给你的”；有写给自己的交接时在下面加一行（这样突然停掉后，另一家能接上）。每一家只显示一次，写给的那一家照样会收到；开工这一家自己写的，只在新对话里显示（续接和压缩上下文时不显示），写给的那一家已经回了交接的也不再显示。DeepSeek、Gemini CLI 没有开工钩子，Antigravity 在 `hooks.antigravity_start` 关着时也没有：看不到这些，也记不了“已显示”，所以写给它们的交接会在 Claude Code 和 Codex 那里各显示一次。任务时间线标出任务开始时由谁主导、之后每次换主导。页面上没有别的新写入。**`ccx demo`**（或 `ccx ui --demo`）不用账号就能看到这些：它在系统临时目录新建一个文件夹，写入编好的数据（两个项目、各种状态的运行且带真实快照 diff、一次派活的完整收据——花了多少、ccx 跑的检查、另一家的审查——审查本身也记成运行、一个工作队列、一个被停下的对话话题和一个 `@person` 提问、一个月的花费，以及给 token 去向页用的每次请求数和一个 Codex 子会话），只让它自己的进程指向那里，用同一个页面显示并标明“演示数据”。离线可用，不启动任何智能体：会启动智能体的按钮只显示命令；记对错或交接只写进演示文件夹，页面关掉后文件夹会删掉（`--keep` 或 `--dir` 保留；`--export 文件` 生成静态副本，之后同样删掉文件夹）。`--dir` 只接受新的或空的文件夹，或以前的演示文件夹。评测和测试（eval-* 标签、`--no-ab`、ccx 自己的探针、在临时目录或项目 `.ccx` 目录里跑的）默认不显示，点“显示评测与测试”才出来；`ccx verify RUN --dismiss --note 原因` 把测试残留从“等你处理”里清掉，不算对也不算错，路由之后也不从它学习（运行结束时已记下的临时结果撤不回）。

确认「允许它改」后，页面会核对派发回执。派活被拒绝时，页面会显示原因。有运行记录后，可以点链接看进度。
如果暂时查不到结果，页面会重新查回执，保留已有的运行链接。请先查看「运行」再决定是否重试。查询不会重新派活。

截图：`ccx demo` 的数据，用 `python scripts/make_shots.py` 拍。

<img alt="ccx ui 总览：所有项目里等你处理的事（提问、要你拍板、看结果）、正在跑的（演示数据）" src="assets/ui/overview-zh.png" width="100%">

<img alt="ccx ui 任务页：一件任务画成组织图，每个干活的一列；右边是一次派活的收据：谁做的、花费、ccx 重跑的验收、审查、结论、实际改动的文件（演示数据）" src="assets/ui/task-zh.png" width="100%">

<img alt="ccx ui 总管看板：各项目、现在的主导、这个月的花费（实测省多少之前只显示花费）、谁在哪类活上更靠谱（演示数据）" src="assets/ui/k6-month-zh.png" width="100%">

<details><summary>英文界面（判断卡、token 去向）、深色</summary>

<img alt="ccx ui decision card in English: a run whose review still finds problems, what the agent says beside what ccx ran (demo data)" src="assets/ui/judge-en.png" width="100%">

<img alt="ccx ui, where tokens go, in English (demo data)" src="assets/ui/tokens-en.png" width="100%">

<img alt="ccx ui task page in English, dark theme (demo data)" src="assets/ui/task-en-dark.png" width="100%">

</details>

上面的截图用的是 `ccx demo` 编好的数据（`python scripts/make_shots.py` 拍）；`python scripts/ui_demo.py` 仍可生成临时 hub、用模拟命令行跑真实的 ccx 运行，不含任何人的真实工作。

## 静默桌面通知（`ccx notify`，实验性，默认关闭）

把下面这段加到自己的 `<hub>/ccx/tiers.toml`，然后在终端运行 `ccx notify`。按 Ctrl+C 停止。
要关闭功能，停止后改成 `enabled = false`。修改设置后重新启动才生效。

```toml
[notify]
enabled = true
hold_seconds = 300
hold_programs = []
hook_file = ""
```

首次扫描只记住已有事件。之后每 5 秒读取一次和 `ccx ui --changes` 相同的近期运行、看板和队列。
子智能体做完、检查失败、有事等你拍板或额度快用完时，桌面只显示固定短句和数量。一轮扫描里新提醒超过两条时，合成一行计数。
每 30 秒读取一次本地额度记录，用量达到 90% 时，每个额度窗口每轮提醒一次。
进程不联网、不查询账号、不标记已读、不派活，也不打开收件箱附件。

如果已经在记录 Claude Code 或 Codex 钩子摘要，把 `hook_file` 设为本地 UTF-8 JSONL 文件的绝对路径。
留空时读 `<hub>/ccx/notify-hooks.jsonl`。每条记录占一个完整行，包含 `who`（`claude` 或 `codex`，即适配器里有 `start_hook` 的工具，其他行跳过）、
`session`（匿名会话标识）、`t`（Unix 秒，整数或小数）和 `event`（`PermissionRequest`、`Stop`、`StopFailure`
或 `Notification`，最后一种还需 `kind` 为 `permission_prompt`、`elicitation_dialog` 或 `agent_needs_input`）。
这个命令不会安装钩子。请省略正文，并跳过已有 ccx 运行记录的子会话，避免同一件事从两处上报。

全屏或 `hold_programs` 里的程序在前台时先暂存。退出或等满 `hold_seconds` 秒后，合成一行发出。
Windows 填可执行文件名，macOS 填进程名，X11 填 WM_CLASS。Windows 用隐藏的 PowerShell 子进程发静默通知，
RemoteSigned 仅对该子进程生效，通知挂在系统为 Windows PowerShell 注册的程序标识下。macOS 走通知中心，检测全屏可能需要辅助功能权限。Linux 需要 `notify-send`
及支持静音提示的桌面，本地 X11 通过 `xprop` 检测全屏。Wayland 或无边框窗口可能漏判。Windows 11 上已真机发过一条（进了通知历史、静音）；「`ccx notify` 常驻时一个真子 agent 做完」这一整条，以及 macOS、Linux 的弹窗还没验。

`ccx notify --once` 只扫描一次。`<hub>/ccx/notify/` 按机器分开保存锁、运行时的进程号和启动标记，
以及重启后仍有效的事件摘要哈希和待发类别。已不在任何扫描里的事件哈希，七天后删掉。
这个记忆文件损坏时，会改名为 `state.json.broken-<数字>` 留档，打印完整路径，然后重新只记基线、不重放旧事件。
系统明确拒绝时会重试，连续失败一次等待时间翻一倍（10 秒起，最长 5 分钟），第一次失败会打印可能原因
（Windows 上：执行策略不允许脚本、脚本从 ZIP 解压后被标记为来自网络、或找不到 `powershell.exe`）。
其他错误（如文件读不了）打印一行后继续下一轮；加 `--once` 时直接报错退出。为避免重复，交给系统时若崩溃或超时，可能漏掉一条。

## 它怎么工作（一个例子）

你在 Claude Code 里说："把 `loader.py` 支持自定义分隔符，并补测试。"

1. Claude（主）按 5 项给任务打分（改 2 个文件、单模块、目标清楚、风险低、有现成写法），写一段不到 200 字的简报，只写目标、要看的文件、怎样算完成。
2. 执行 `ccx run --from claude --files 2 --coupling one --clarity goal "…"`。ccx 调用 task-routing 技能，算出每个“智能体:模型:强度”的成功率和每次成功的花费，挑出 `codex:gpt-6.1-sol:medium`。如果算下来自己做更划算、或者应该先拆开，就直接告诉主导，不派。`ccx run --dry-run …` 只看选档、什么都不跑（不起子智能体、不写账本、不抽 A/B 样本）：列出会试的各档、`planned_first_rung`（路由选的首档）、`first_rung`（实际从哪档开跑）和 `rung_why`——厂商、模型、强度各一句理由，只取这次选档真正用到的信号（你用 `--to` / `--model` / `--effort` / `--tier` / `--provider` 指定的、角色表、task-routing 的难度、学到的通过率和候选、分级表或关键词、额度）；开跑前首档被改动时另有 `changes`（`strict_escalate` 下限、便宜档先试、本账号没有的模型、每日预算）。不能和 `--bg` 一起用。和只显示路由选择的 `ccx route` 不同，它会走一遍真实运行开跑前的各步（strict 下限、便宜档先试、模型替换、provider 密钥、预算），所以 `first_rung` 就是现在开跑会从哪档开始。它不探测额度（用已保存的读数），但可能像 `ccx route` 一样更新本地的登录检查缓存。开了 A/B 自己做抽样（`ab_self_rate`）或 H11 trial 时，真实运行可能被抽成“自己做”；dry-run 显示的是不抽样时的选择。真实运行在账本里记同样的 `planned_first_rung` 和 `rung_why`，再加 `actual_first_rung`：第一个真正接手任务的档。因容量、额度或模型不可用被停下、由 ccx 换成别的档的尝试不算，所以这类切换或开跑前首档被改动后两者不同（没有任何档接手时为 `null`）；某档做失败后升档，两者仍相同，升档过程看 `escalated`。运行记录和 `ccx show --full` 三项都有；平时的回答只在两者不同时写出这两档，`rung_why` 只留 `changes`。在终端里看的人还会多一行 `Rung: …`。这些都不改任何默认，也不改选档本身。
3. ccx 在后台调用 `codex exec -m gpt-6.1-sol -c model_reasoning_effort="medium" …`。会话 ID 一出现就存盘。Codex 自己读文件、改代码、跑测试，这部分 token 花的是 Codex 账号的额度。
4. Codex 必须按 JSON schema 回报：`status / summary / files_changed / verification / …`。check 通过、审查通过或没跑、没有要主导看的东西（没有 hint、open question、next_step、审查 note、L2 合并或项目答复、弱的或覆盖未知的 check 等）时，主导只拿到一行 JSON（summary、改动文件、diffstat、check、recap；`"view": "line"`；`--worktree` 运行还带一个精简的 `commit_state`：状态、`next` 里的提交命令、前 5 个未提交文件和总数，recap 末尾加 "N files uncommitted, see commit_state.next"），而不是之后每轮都要重读的完整结果；要看完整结果用 `ccx show <run_id>`，`ccx config set output.lead full` 恢复成每次给完整结果。从这次（或它接着做的那件活）开工算起，git 看到改了、子智能体的 `files_changed` 里却没写的文件，列在 `changed_not_said` 里（最多 30 个，其余的数目在 `changed_not_said_more`；合着做的几件，数目在 `merged` 里），recap 点名前五个：“also changed, not in the agent's list: b.py”。几个人共用一个文件夹时，也可能是别人或检查命令写的；`__pycache__/` 这类缓存、git 忽略的文件、新名字已经报了的改名文件的旧名，都不算。它不改变 `ok` 和结论。完整结果（`ccx batch` 的每件也一样）里不打空的字段、只是重复别处的字段和选型号的理由（#1852）；检查没过或没跑、没审过、git 里有没收尾的事、各种提示都照样写。`ccx show <run_id> --full` 打印整份记录，什么都不省；`output.lead full` 也什么都不省。Claude 只读这一小段，再自己看一眼 `git diff`，确认测试真的跑过，然后 `ccx verify <run_id> --ok 1`。check 通过时会写明它是在什么上通过的：`check passed (covers: tests/test_x.py)` 列出 pytest / unittest 命令点到的测试文件（目录会展开；别的命令写"not known"），用了过滤或节点 id 只跑其中一部分时加 `(only -k …)`，`--ignore` 略过的写 `(without …)`，`conftest.py` 里有 `collect_ignore` 时写 `(a list in … may leave some out)`；子智能体改过其中某个文件或它们上层的 `conftest.py` 时标 `basis changed`（检查依据被改动），只往里加了测试时写"tests added by the sub-agent in …"，新写的测试文件写"written by the sub-agent"或"only tests the sub-agent wrote"。结果、recap 那一行、`ccx show` 和账本里都有。check 跑到的测试文件全是子智能体这次新写或改过的，就不算普通 ok：kind 记 `ok_self_checked`（退出码仍是 0；`check.basis` 和 `needs_lead` 写"未经独立验证"，`ccx ui` 请人确认，不会被自动判对）。`[escalate] on_self_checked` 决定还做什么：`review`（默认）交给审查、对照任务原文核对，`rung` 先升一档重做，`off` 只打标记。只读运行如果什么都没答（summary 为空），不算 ok：kind 记 `no_answer`，并提示换更强的档位再问一次。
   收据的 `agent` / `model` / `effort` 表示最终执行者（紧凑输出的 `model` 仍为 `model/effort`），原始选择另存
   `requested_agent` / `requested_model`。最后去的那家或型号和一开始派给的不一样时，紧跟在 `headline` 后面的 `who_changed`（终端里是 `Result:` 那一行）
   写明派给了谁、去了谁那里、为什么，例如 `given to claude sonnet, went to codex gpt-6.3-astra: claude was out of quota`。配额改派后的一行结果及 recap 加上 `reassigned claude→codex (quota)`，
   没有新字段的旧记录仍可读取。
   预算停止写 `stopped: budget $X reached, review not run`（审查已跑则写修复轮未跑），审查错误写
   `review not run (<原因>)`，这些摘要使用 `stopped` / `partial` 和 `ok?`，保留原有 `ok_self_checked` 措辞及命令退出码。
   序列化的一行 JSON 默认新增首字段 `headline`，例如 `{"headline":"DONE",...}`。
   `CHECK_FAILED` / `CHECK_BROKEN` 优先于完成状态；其他提示包括 `REVIEW_ISSUES`、`PARTIAL`、
   `STOPPED`、`SELF_CHECKED`、`UNVERIFIED`、`WAITING_FOR_YOU`（等你看过才开工，`ccx held`）。标签只概括已有证据，不新增判定；原生 line 模式仍把需关注的结果展开为完整 JSON。
   完整运行结果、`ccx show`（含 `--full`、`--wait`、`--any`）和 `ccx ui` 也显示 `headline`，
   与执行状态分开。执行结束但没有独立检查通过、也没有审查通过时显示 `UNVERIFIED`，不显示 `DONE`。
   自写测试仍标 `SELF_CHECKED`；仅有弱检查、覆盖未知或依据已改动的检查也不足以显示 `DONE`。
   `DONE` 只表示记录中的检查或审查通过，不证明一般意义上的正确性。
   **`ok=true` 只表示没有发现已知的问题，不表示做对。** 修改过已有测试或存在未定义名称命中时，不据此显示 `DONE`。“修改过”（`edited_tests`）也包括：给已有测试加上关掉它的一行（skip、xfail、`.only`），以及测试设置（`pytest.ini`、`pyproject.toml`、`conftest.py`、`package.json`、`jest.config.*` 等）里决定跑哪些测试、什么算失败的行变了（新建的设置文件只看会排除测试的：pytest 选项、`collect_ignore`、收集和报告的钩子、对所有测试生效的跳过，以及 `testIgnore`、`grepInvert`），还有新测试文件里的 `.only`，以及已有测试改了名、按这个项目自己的规则（`python_files`，检查命令里的 `-k`、`--ignore`、`--deselect` 或文件名样式，JavaScript 测试工具的设置或命令里选哪些、排除哪些）可能不再被收集，或者只有按这些规则才算测试的文件被删掉、被手工移走；这样的运行和改过测试的一样要审查。靠改动行里的字识别，写在别处的（Makefile、CI 文件、脚本）、跨多行的列表里增减一项、新文件 4000 字符以后的内容，都看不到。
   UI 任务卡片优先显示明确的人工结论；推测的 `soft` 结论保留“大概率没问题”提示。
   默认还会新增日志保存行为与字段 `stdout_path`、`stderr_path`、`stdout_truncated`、`stderr_truncated`、
   `failed_cases`：每次检查的 stdout/stderr 合计最多 2 × 256 KiB，基线比较关闭时也生效。
   已有 `tail` 含义不变，详见[检查记录](check-baseline.zh.md)。
   已知出了问题的，`ok` 一律是 false：检查没过（`kind` 为 `check_failed` 或 `check_baseline_failed`），以及审查问题、
   审查失败、检查无法执行、没有改动、没有回答、子智能体的 blocked/failed 状态和环境失败（见 `ccx/assessment.py` 的
   `receipt_ok()`）。v0.8.2 及以前，检查没过的运行仍写 `ok=true`。`ccx show`（含 `--full`）看旧的运行时也按现在的算法给 `ok`；
   存下来的 `run.json` 和账本里仍是原来的意思：子智能体有没有正常结束。子智能体自己说只做了一部分时，退出码仍是 0、JSON 里仍是 `"ok": true`，
   但最后一行写 `status=partial ok?`，不写 `ok=true`（#826）。`ccx run` / `ccx resume` 的退出码没变：检查没过也是 0，所以脚本要看 `ok` 或 `kind`，不能只看退出码。
   `status` 是子智能体报告加已有收据调整，也不代表独立正确性判定。验收须看 `check`、`kind`、审查和未完成事项，
   不能仅凭 `ok=true` 接受。P4 专用包装器也在执行成功的任务收据最前加入标签，见
   [8 单收据核查](research/2026-11-05-receipt-audit.zh.md)。
   所有回执（完整和一行的，含 `ccx batch` 的每条结果）、`ccx show`、`ccx autonomy merge`、`ccx q accept`（每个被拒或计划合入的块）以及
   `ccx q run` / `q resume` 的每行结果还带 `assessment` 字段（#1134）：显示时从运行记录现算，不写回记录，
   内容是 `{"version": 1, "execution", "delivery", "check", "review", "decision", "revision"}`，和
   `ccx/assessment.py` 里 `assess` 的七个键相同（只有已经读过工作树指纹的命令，比如合并预览，`revision` 才会是
   `same` / `changed`，其余为 `unknown`）。脚本要问「过没过」就读这一个字段；`ok`、`status`、`state` 和退出码含义不变。
   合并派发（`ccx batch --merge`）里的小块没有自己的运行记录，结果里不带 `assessment`，看它的 `ok`、`piece_state`
   和 `check`；单独重跑的小块（`spun_off`）带它自己那次运行的。
   队列、两种合并预览和 `headline` 除了看自己原来的字段，也从它取依据，两边取更严的，所以正常跑完的输出只多这一个字段。
   有意保留原样的：子智能体自己写或改过的测试跑出的检查，在队列和 `q accept` 里仍算数，改过已有测试的检查在自动合并里也仍算数。推测的（`soft`）结论显示为 `provisional`，不影响任何放行。
   要「上一步过了才跑下一步」时，用 `assessment.why_stop(assessment, ok=回执的 ok)`，返回 `None` 或停下的理由。
   角色收据、`route` 和 `ccx show` 紧凑输出保留 `effort=auto → xhigh: <依据>`，列出难度分数与触发的 rubric 项或关键词依据。
   已失败的运行即使带提示也保留原状态和 `ok=false`；只有本来成功报 done 的运行才因预算变为 `stopped`，
   或因配额改派、审查不可用变为 `partial ok?`（也包括没有 error 字段的 `verdict=not-run`）。
   同厂家换模型只加 `(model)` 提示，不改变成功状态；终端摘要与 recap 使用相同提示和状态，未确认的结果先引导查看，不建议直接记正 verdict。
   审查修复轮继承最初的 `requested_*` 和配额改派信息，中断恢复同步顶层执行者，紧凑收据改变显示状态时用
   `reported_status` 保留子智能体原状态；`ok` 和退出码仍表示执行结果，预算停下的 `ok_self_checked` 仍说明检查未经独立验证。
5. 如果 Codex 回报 `blocked`，ccx 会在**同一个 Codex 会话**里升一档（high）继续，不用重新喂背景。Codex 说做完了、但 ccx 自己重跑的 `--check` 没过，也会升一档（同一家时在同一会话里），并告诉它输出里看起来像报错的几行（结尾里没有时才加）和最后 400 字（[为什么](research/2027-01-01-check-errors.zh.md)）；例外（#827）：验收命令的第一个词是不在 PATH 上的程序时，验收根本没跑起来，说明不了代码好坏，结果记 `check_broken`（“check program not found: <名字>”），不升档，见 [check-shell.zh.md](check-shell.zh.md#验收命令的程序找不到)；`ccx config set defaults.focused_retry true` 之后，这一次会拿到失败的命令和输出的最后约 2000 字，只修失败处（默认关，等实测确认再开）。如果 Codex 额度用完，自动换 Claude 做（实验性：Codex 这边只有替身测试；真的换成过一次，是 Antigravity 换到 Claude）；账号用不了某个模型时：价目表里给它评过能力的，ccx 记住并换成同一 agent 里至少一样强的最便宜的可用模型（没有一样强的就换剩下最强的）；价目表里没评过的（新名字或写错的名字，来自 `--model` 或你自己的 tiers.toml），ccx 判断不了什么算一样强，所以什么都不换：这次运行失败（退出码 2，kind 为 `model`），写明哪个模型、CLI 回了什么、该 agent 有哪些评过能力的模型（#841）；价目表里在这个 agent 名下一档都没有时（`dsh`），同样不换，按 CLI 自己的报错结束（只用替身测过）；超时或崩溃，`ccx resume <run_id>` 接着做（有检查点的长任务用 `ccx task resume`），沿用原来的标签、验收命令和 review 设置（`ccx resume` 可以用 `--check` / `--review` 改；`ccx task resume` 总是沿用）。想让它停，用 `ccx stop <run_id>` 请求停止，再按下文核对结果。
   花费上限：`ccx run --max-usd 0.5`（或 `ccx resume --max-usd`；默认 `[run] max_usd`，不管从哪条命令派的都守它，0 = 不限）在这次派活的各次尝试、审查和修复轮合计花到这个数（API 等价美元）时停下，下一步不再开始。两步之间检查；一次尝试干活途中也每 5 秒看一次（#1616）：到数的那次模型请求结束后就停（kind 为 `max_usd`，`stopped_before: "rest of the attempt"`），它改过的文件不撤，`ccx resume` 给更高的上限就在原会话里接着做（见下），所以最多超出正在进行的那几次请求。已结束的请求用了多少，从哪里读：Claude Code 和 Codex 读会话文件（它们自己开的子 agent 也算；所以问 Codex 一句这类一次性的，比如 `ccx ask`，有上限时会留下会话文件），Antigravity 和 `dsh` 读输出。Gemini CLI 只在结束时报用量；没有价格的型号（Antigravity 大多如此）根本算不出金额：这两种 ccx 在开工前、`--dry-run` 和回执里都说明（`max_usd_late`、`max_usd_unpriced`），长的尝试只能靠时间上限（`defaults.timeout_sec`，30 分钟）结束。正在跑的审查会跑完（`ccx way --preset` 的审查段除外，它和别的尝试一样会停）。缓存读取按它自己较低的价格算。Claude Code 的子 agent 按各自型号的价格算（那个型号没有价时按这次尝试的型号），Codex 的按这次尝试的型号；自己正常结束的尝试也这样算（#1650）。上限管的是整件活：`ccx resume`、`ccx run --after`、换家接手和事后补审花在它上面的都算，不管是哪家做的。最后一次用 `--max-usd`、`--max-tokens` 点名给的上限跟着这件活走，接着做时不用再写；从设置里来的每次按当时的设置。用完了就不再开工，并写明用了多少：要接着做就给更高的 `--max-usd`（0 = 不限），这个只有你本人能给，AI 不行（[只有你能定的事](threat-model.zh.md#只有你能定的事)）。`ccx task resume` 沿用给那一步点名过的上限。把另一件任务交给一个做完了的会话（没写 `--new`）、发一条消息（`ccx send`），都从零算起。队列里的一块就是一件活：它的每次运行都算，没做成的也算。到了上限它变成 `blocked`，`ccx q run` 不会自己再开工，`ccx q run --retry 编号 --max-usd N` 才接着做（ccx 给出的命令还带 `--if-run 运行编号`：到时候那一块已经是另一次运行，或者那个文件夹里是另一份队列，就什么都不开始、什么都不改，#2301；`ccx q run --max-usd` 给这次开工的每一块设上限，那一块以后一直用它；它被拆开时，几个小块平分剩下的，上限只来自平常的 `[run] max_usd` 时也一样：前一块没用完的留给下一块，小块再被拆开也还是用这一份。之后的 `ccx q run --max-usd N` 是几个小块合用的一份，一直算到你再打一个为止：它代替平常的上限；原来那块自己有上限时，取低的那个；0 = 单子这边不限。小块用完那份停下以后，用 `--retry 那一块的编号 --max-usd N` 才接着做，N 从此是它自己的上限：不比它本来能用的多时，花的钱仍从合用的那份里出；以后给单子打的更低时，也管它）。`--max-tokens N`（实验性，只用假 CLI 测过；默认 `[run] max_tokens`，0 = 不限）是同一个上限，按 token 数算：新读的输入、缓存写入、缓存读取、输出，各算一次；没有价格的型号也管得住。两个都给时，先到的先停。结果还是 `max_usd` 这种停法，多一个 `unit: "tokens"`。CLI 自己报的总数可能更小：Antigravity 的不含缓存读取。给了任一个上限，回执里都有 `cap_used: {usd, tokens, cache_reads}`，其中 `usd` 只算有价格的部分；有尝试的 token 没读全时多一个 `unknown_attempts`，写明几次没算全（#1769）。`ccx run` 和 `ccx resume` 接受 `--max-tokens`，`ccx way`、`batch`、`q run`、`task resume` 不接受。`ccx way --preset`（实验性）用 `--max-usd`（没给就用 `[run] max_usd`），管整条流水线，每段开始前看；`batch`、`q run`、`task resume`、`discuss` 和不带 `--preset` 的 `way` 派出去的每一件（一块、一步、一个版本、一个发言者）各守一份 `[run] max_usd`，其中 `way` 不带 `--preset` 时拒绝 `--max-usd`。
   队列自己的预算（`ccx q budget USD`）：几块活并行时（`ccx q run --max N`、`--lanes N`），每块开工前先从预算里占住它还可能花的钱，做完再放开、换成实际花费（#1571）。占多少：先看这块自己的 `--budget` 还剩多少；没写就按本队列已做完的同模式（读或写）块里最贵的一块；还没有就按账本里最近 20 次同模式队列活里最贵的一次；再没有才按本队列另一种模式里最贵的一块；什么都不知道时，先单独跑一块，要是它的花费也算不出来（没有价格或没有用量），后面同模式的就不再等。放不下的块等正在跑的结束，并在 stderr 说一行。因为预算而轮流跑的写文件的块，也和并行时一样各有自己的 worktree。没有别的块在跑时，剩下的钱要是不够这样一块平常的花费，就不开工：平常的花费按本队列跑过的同模式块的中位数算（失败的也算，一块重试过的几次加在一起；花费为 0 的和被停下的不算），且不超过它自己的 `--budget` 还剩的钱。这时队列以 `stopped: "budget reached"` 结束，带上 `left_usd`（还剩多少）、`next_usd`（估计要多少）和 `ask`：值得做就调高预算。已经开工的不会因为预算中途停下，所以仍可能超出：每种模式的第一块（本队列还没有数可参考，只要还剩钱就开工）会超出它自己那部分；后面的块超出的是实际花费比估计多的部分；并行时是每块实际花费比占住的多的部分。预算设成 0 是不许花钱：一块都不开工（和 `--max-usd 0` 表示不限不同）。不是 `ccx q run` 开工、但也是做单子里这一块的，用的是同一份钱：单子或这一块的预算用完了，`ccx resume`、`ccx run --after` 或 `--carry-on`、补审都不开工（提示里写明是哪一份；单子的用 `ccx q budget N` 调高），花掉的也加到这一块上。在那里写 `--max-usd` 抬不高这份预算。拆开的小块接着做时拿的是它那一份上限，不是整件的。单子停着时补审也等着。这样开工的运行在做的时候，不会先从预算里占住钱。
   怎么一步步用预设：[pipeline](pipeline.zh.md)。
   `ccx way --preset` 的 docs 段（实验性，效果未知；例如内置的 `full`）在前面各段都通过后才启动。它拿到任务原文、方案、实现摘要和审查结论，只能改文档：默认 `*.md`、`*.rst`、`*.adoc`（不含 `.txt`），在 docs 段写 `paths` 换掉整张清单。ccx 在它前后各取一次整棵工作树比较（新建、删除、改名都算）。改了清单以外的文件就停下，点名是哪些文件、怎么撤（`ccx undo <docs 段的 run id> --apply`）；什么都没改记「没有要改的」，不算失败。这项检查看不到：`.gitignore` 掉的、`.ccx/` 和 `.git/` 里面、仓库外面、子模块或嵌套仓库里没提交的改动、段内改了又改回的文件。它跑着时你自己改的文件会算成它改的，照提示撤销会一起撤掉，它写对了的文档也会一起撤：它跑的时候别改这个目录。给了 `--check` 时，ccx 在它之后再跑一次检查。`--dry-run` 和回执都写出它可以改哪些文件、实际改了哪些。
    `ccx way --preset` 流水线的停和续（实验性，效果未知）：`ccx stop w-<id>` 请求停止正在跑的那一段，后面的段不再启动。和 `ccx stop <run id>` 一样，未确认退出时会返回 `status: stop_unknown` 和 `hint`，退出码 2；回执写明停在哪一段，没在跑就如实说。`ccx resume w-<id>` 从停下的地方接着跑：通过了的段不重跑、不重花钱；在运行中被断的段接着那次运行的会话、型号和强度；ccx 被断时那次运行其实已经结束的段，按那次运行自己的记录判断（审查结论、docs 段检查照查），不再重跑；方案、审查结论、已花的钱、预算上限和钉住的型号都接上。流水线的记录（`<hub>/ccx/ways/<id>/pipeline.json`）在每段开始和结束时就写，所以 Ctrl+C、关窗口、进程被杀之后也能续。接着跑之前先比对：工作树、HEAD 和分支是否和流水线离开时一样；还没开始的段现在由谁做，是否和你当初同意的一样。有不一样的（或 git 比对不了）就列出来，$0 停下。你自己把改动提交了的，按提交说清楚，文件没变时写明「文件和流水线离开时一样」。加 `--yes` 才接受这张清单（给过 `--check` 的先在当前工作树上跑一次检查，没过就不往下跑），回执记下接受了什么。续跑的任何时候都能 `ccx stop w-<id>`，先跑的那次检查也算；以前留下的停止请求不会拦住下一次续跑。预算上限（开跑时的 `--max-usd` 或 `[run] max_usd`）存进记录：`ccx resume` 默认沿用，并把已花的钱算进去；因到顶停下的，要用 `ccx resume w-<id> --max-usd <更高的数>` 才能接着跑，给的上限不高于已花的钱就 $0 停下。docs 段的「只改文档」按它各次运行自己改的文件累计，续跑不清零：两次运行之间你手改的不算，已经改回去的不再拦。它比对用的快照记在流水线自己的目录里（每个文件的路径、权限和内容哈希），不在你的仓库里留东西，git 清理也不影响，流水线结束后删掉；万一还是没了，会说清楚，加 `--yes` 可以让 docs 段不做这项检查就算通过。因额度用完停下的段，CLI 说了恢复时间就写出来，并给出续跑命令；ccx 不自动等、不自动换人。同一条流水线同一时间只有一个 ccx 在跑（用系统文件锁，进程不管怎么结束都会放开；文件系统不支持加锁时不加锁照常跑，回答和回执里写明 `lock_note`，那次续跑记 `no_lock`，这时 `ccx stop` 说没法确认还在不在跑，而不是说没在跑；最后一段刚跑完时按停，会说已经自己跑完了、结局是什么，什么也没停），第二处 `ccx resume` 会被拒绝。普通 run id 加 `--yes`，或流水线 id 加 `--yes` 和 `--max-usd` 以外的 `ccx resume` 选项，都报错。看不到：`.gitignore` 掉的和 `.ccx/` 里的文件；没用真实助手跑过。
6. 每次运行都写进账本。账本本身和 `ccx ability` 的证据不影响路由（见上文“本次不接入路由决策”）；真正影响路由的是：带难度（`--b`、打分参数或 `--minutes`）的运行，在明确失败、或成功且已被检查（ccx 的检查通过，或子 agent 自述的每一行都是“8 passed in 0.12s”这样的 pytest 通过摘要）且审查没有未决时，会写进 `ccx/routing-state.json`（`learn.record_outcomes`），`ccx verify` 会修正它；没人判的成功约 12 小时后由“大概率正确”判定补记（`verdicts._soft_verdict`），除非你先判；但只限 ccx 自己的检查通过、审查通过／跳过／因为没有可用的别家审查者而没跑的运行。只有子 agent 自述、检查跑在子 agent 改过的已有测试上又没有一次真正跑完并通过的审查、检查跑在它自己写的测试上又没有按任务核过的审查、或审查没跑完的，留给你判。之后 task-routing 选档读这份文件，所以这样的过去运行会改变下次的选择。没有难度的运行、被 `--dismiss` 的运行（从撤销起不再学；运行结束时已记下的临时结果撤不回）、以及 ccx 判定与模型能力无关或结果不可信的运行（如额度、容量、认证、超时、环境、检查本身坏了、没有改动、没有回答）不会教路由。 `ccx report` 生成看板网页：谁花了多少 token、什么类型的 token、额度用了多少，给出花费；`ccx trial` 实测之前不显示省了多少。

**停止整个 hub 的派活（#1353，实验性，只用假 CLI 测过）**

`ccx stop --all` 先暂停这个 hub 的新派活，再停止正在跑的委派和队列（Linux 和 macOS 上，互不相干的最多 8 个一起停）。JSON 按 `stopped` 和 `stop_unknown` 分组列出每项证据。有一项没确认就退出 2，按对应的 `hint` 检查。在 Linux 和 macOS 上，早先已经被停掉或中途断掉的运行，只要它启动的程序还在这台电脑上跑，每次再问也都会列在 `stop_unknown` 里（`left_running.others`，查不到的情形见下文，#2078）；会改文件的运行到了限额换另一家接着做的，前一家留下的程序也一样。运行自己正常结束时留下的服务不列。没能看全所有程序时，`note` 会说。`unreachable` 列出要手动停的四类工作。应用里的智能体线程和定时任务去对应应用停，ccx 没启动的会话去原来的终端或应用停，之前通过 `ccx relay continue <packet> --launch` 启动的智能体去运行它的终端停。

即使重启或有任务没确认停下，暂停仍然有效。续跑、队列、批量任务、接力启动、`ccx send` 和看板即时推送都不能再派活。`ccx say --now` 仍会把消息写入看板一次，返回 `now.paused: true` 和退出码 0，无需重发。仍可用 `ccx show`、`ccx q ls`、`ccx ui` 和 `ccx stop`。如果由子智能体执行 `--all`，为让它能返回结果，它自己和上级任务会保留在 `stop_unknown` 里。主会话要在这条委派链之外再运行一次 `ccx stop --all`。

暂停只对当前 hub 生效。这项检查用于防止误操作，挡不住有意改环境变量或切换 hub 的智能体。由本人在终端运行 `ccx stop --lift` 并确认，或用 `ccx stop --lift --yes` 解除。网页和被识别为子智能体的进程不能解除。解除后不会自动续跑。

只停一个父任务时，`ccx stop <run_id>` 也会停掉它通过 ccx 派出且还在跑的任务，在 `children` 里逐项列出结果。要停一整批队列任务，用 `ccx q ls --long` 里 `runner.run_id` 给出的 `q-...`。队列不再接新条目，已开工的每一块分别核实。这些关联是实验性功能，从当前版本启动的任务开始记录。

**如何确认停下来了（#1340）**

`ccx stop <run_id>` 请求停止运行，尝试结束记录里的子智能体和它启动的进程。子智能体还在跑时，只有确认退出才返回 `stopped: true`（退出码 0）。本机进程已退出、运行自己的 ccx 还没写完记录时，还会看到 `process_exited: true` 和 `state: running`。用 `ccx show <run_id>` 查看最终记录。共享 hub 上的子智能体在另一台机器运行时，命令会等对方把记录写成 `stopped` 或 `finished`，最多等 `--wait` 指定的秒数（默认 15 秒）。成功和超时都会保留 `requested: true`。

进程仍在运行、读不到状态、还有子智能体启动的进程存活，或等另一台机器写记录超时，都会返回 `status: stop_unknown`、`stopped: false`，退出码 2。按 `hint` 在运行所在的机器上查看记录和进程号。即使运行自己的 ccx 已经把子智能体记为 `stopped`，`left_running.others` 里列出的进程仍可能在跑。

在 Linux 和 macOS 上，不管 ccx 用哪种办法停子智能体，都先请它结束（向它的进程组发 `SIGTERM`），3 秒后还在组里的才强行结束。这样它的命令行程序有机会自己收掉另起会话跑的命令，发给进程组的信号到不了那些命令（#2037）。停完以后，ccx 最多花 2 秒找这次运行启动过、现在还在跑的程序：启动时的环境里带着这次运行的 `CCX_PARENT_RUN` 的，和停的那一刻正跑在子智能体下面的。ccx 只点名，不结束它们，因为有的（比如服务）可能本来就要留着。这时 `ccx stop` 返回 `status: stop_unknown`（退出码 2），进程号和名字在 `left_running.others` 里；以后再停同一次运行，或者去停一次自己已经结束的运行，也会这样说（运行自己的 ccx 当时已经不在的，以后只找得到环境里带这个编号的）。超时、到了花费上限或被停之后，它们记在运行记录里那次尝试的 `left_running`，回执的 `needs_lead` 也会提到。运行在另一台电脑上时，`ccx stop` 转述那份记录里写的。`ccx resume` 不会等它们。有的工具会留一个后台程序给下次用（比如构建工具的守护进程），这样的也会点名，因为从这里看不出它有没有害处。智能体自己起的 `ccx run` 不算在内：`ccx stop` 会把它当成单独一次运行来停，超时、到上限或 Ctrl-C 不会，要对它自己用 `ccx stop`。找不到的有：换了环境、父进程又已经退出的程序，别的用户的程序。macOS 不让看它自带程序（`/bin/bash`）的环境，所以这类程序只有当时正跑在子智能体下面才找得到。没能全部看完时，`note` 和那次尝试的 `tree_job` 会说明。还占着子智能体自己输出的程序，会让运行等到它结束才收尾。只用假的智能体试过，真的命令行程序收到 `SIGTERM` 会怎么做还没有测过。

Windows 上，子智能体和它启动的程序都放在一个 Job Object 里（#1885），和验收一样（#911）。ccx 用任何办法停它时（`ccx stop`、超时、花费上限、`run.stall_minutes` 内没有输出、Ctrl-C），父进程已经退出的程序也会一起结束，ccx 最多等 5 秒，等它们真的退出，不再占着文件夹里的文件。它启动的后台服务、用 `ccx run --bg` 派出去的活也算在内：用 `ccx stop` 停父运行时，后者的记录收成 `stopped`；别的停法由下一次 `ccx show <run_id> --wait` 或新会话开始时收成 `interrupted`，可以用 `ccx resume` 接着做。还在准备的要等 10 分钟才会收，这之前 `ccx stop` 对它报 `stop_unknown`（退出码 2）；连记录都还没写的，之后也不会有记录。子智能体自己正常结束时，它启动的程序照旧留着；但这样的服务如果还占着子智能体的输出，ccx 会和以前一样等到超时，然后把它结束。这个 Job 不允许进程脱离：主动要求脱离（`CREATE_BREAKAWAY_FROM_JOB`）、失败又不退回的程序会起不来（错误 5）。管不到的有三种：运行自己的 ccx 已经死了（Job 跟着没了，进程树仍会结束）；由别的系统服务代它启动的程序；在 Job 接住之前的一瞬间就离开进程树的程序。Job 建不起来、加入失败，或里面的进程 5 秒后还没退出时，运行记录里那次尝试的 `tree_job` 写明原因（Ctrl-C 之后没有这条说明）。

准备期间，`ccx stop <run_id>` 和 `ccx stop <run_id> --abandon` 都会取消启动。如果 ccx 已经创建了子进程，还没把进程号（PID）写进运行记录，ccx 会结束这个进程，不发送任务。如果那一刻进程号没能写进记录（记录被别的进程占住 5 秒，或磁盘满了），子智能体会先开工，等拿到会话编号时再补登进程号；在这之前停，带不带 `--abandon` 都会结束它。即使进程号已经登记，普通停止也会拦住尚未发送的任务。

`--abandon`（实验性，只接受运行 ID）把记录写成 `abandoned`。如果进程号已经登记，子智能体会继续运行，ccx 不检查它是否退出。负责这次运行的 ccx 仍会执行超时和费用限制。以后仍可用普通的 `ccx stop <run_id>` 结束身份能核实的子智能体，记录保持 `abandoned`。

**`ccx stop` 停在哪一步（#828）。** 子智能体做完之后，结局看 ccx 走到哪一步：（1）验收正在跑或已经跑过，或审查已经开始：运行以 `user_stopped` 结束（`state` 为 stopped，`ok` 为 false，`stop_requested: true`，退出码 2），验收之后不再审查、不起修复轮。正在跑的验收（以及基线对照）约一秒内连同它的进程树一起结束，没有结论：`check.passed` 为 `null`、`check.stopped` 为 `true`（停止早于它启动时根本不启动，另记 `check.started: false`），已经打印的输出留在日志里。已经跑完的验收结果照旧。审查不会被打断，结论留在记录里。在验收或审查期间，`ccx stop` 本身最多约两秒返回：那时运行已收尾就是 `stopped: true`，否则是 `requested: true`（退出码都是 0）。结束是硬杀：验收自己的清理步骤不会执行。Windows 上验收还放在一个 Job Object 里，所以停止或超时时，父进程已经退出的进程也会一起结束（#911）；验收自己正常结束时，它起的进程照旧留着。这个 Job 不允许进程脱离，所以验收里主动要求脱离 Job（`CREATE_BREAKAWAY_FROM_JOB`）、失败又不退回的程序会起不来（错误 5）；Git Bash 会退回，不受影响。Job 建不起来或加入失败时只按进程树杀，运行记录的 `check.tree_job` 写明原因。杀不到的进程（POSIX 上自己另起会话或进程组的，#959；Windows 上在 Job 接住之前就离开进程树的，或退回时的那些）会继续跑。这样的进程还占着验收的输出管道时，ccx 杀完约 5 秒后不再等：到那时为止验收打印过的内容留在日志里（#963），验收的 `tail` 写明可能还有进程在跑（超时时写在 `timed out after Ns` 后面）。Linux 上（#959）ccx 同样不结束这样的进程，但会说出来：每次验收的环境里多一个变量 `CCX_CHECK_TREE`（每次随机生成一个新值；ccx 跑在另一个验收里时保留外层的值，用冒号接上自己的）。超时或停止后，ccx 只读地查一遍 `/proc`，最多 2 秒，找验收开始以后起的、还带着这次值、又不在刚被杀的那个进程组里的进程，在 `tail` 里写有几个：`at least N process(es) it started are still running (ccx did not end them; pids and start times under tree_job in this check's record)`（一个都没找到、又没查完时写 `ccx could not finish checking for processes it started`）。这个数可能少算：丢掉了这个变量的进程（`env -i`、`sudo`、tox 这类只传部分变量的工具、用 `systemd-run` 起的单元）、ccx 没权限读的进程（别的用户的、不可 dump 的）、改写了自己初始环境区的进程，都会漏掉。进程号、启动时间和程序名（`comm`，最多 15 个字符）只写进这次验收的记录，不进 `tail`（`tail` 还会进子智能体的重试提示），也不进 ccx 的回执（只有原样打印整份运行记录的 `ccx show --full` 会显示）：普通运行在 `run.json` 的 `check.tree_job`（`ccx merge` 跑的验收也是），relay 在它的记录文件里的 `check_result.tree_job`（`ccx relay continue` 打印的结果里没有），`ccx q accept` 在账本 `q_accept` 事件的 `check.tree_job`（`ccx q accept` 打印的结果里没有）。名单里可能有不是这次验收起的进程（服务管理器、或验收起的服务端，带着验收的环境替别人起的），所以 `tail` 里的个数也可能多算；进程号也可能已经被别的进程用掉：结束之前先用 `ps -o pid,lstart,comm -p <pid>` 核对启动时间和程序名。代价：超时或停止时最多多等 2 秒；验收的环境里多一个每次值都不同的变量（会把环境拍快照、或拿整个环境当缓存键的工具会看到变化）；ccx 会读验收期间同一用户起的其他进程的环境（只读；开了 AppArmor 的机器上可能留下拒绝日志）。想故意不算进来，用 `env -u CCX_CHECK_TREE <命令>` 启动它（一整行 shell：`env -u CCX_CHECK_TREE sh -c '...'`）。`/proc` 不能当作 ccx 自己的来读时（属于别的 pid 命名空间、Linux 4.1 之前没有 `NSpid` 行、没有 `dir_fd`），什么都不查，`tail` 和以前一样，`check.tree_job` 每次验收（正常结束的也算）都写明原因。其他 POSIX 系统（macOS）和以前一样。（2）没有验收、审查也还没开始：已完成的工作照旧（`finished`、`ok`、退出码 0，结果不变），不启动审查，记录里写 `stop_requested: true` 和 `review_skip.stopped`。（3）本来就不会审查（`--review off` 或判定不用审）：同（2）。回执的 `hint`（以及 `ccx run` 的 `Next:` 行）会写明停止请求来得晚、什么被跳过了（#867），`ok`、`kind`、`state`、退出码不变；运行以 `user_stopped` 结束且验收已通过时，`ccx stop` 的返回在 `resume` 之前多一句 `why`（和回执相同的“先看结果再决定”），`resume` 键保留。三种情况下 `stop_requested: true`（或运行目录里有 `stop.request` 文件）都会让 L2 自动合并拒绝，由人决定。如果这次运行已经因为审查发现问题而结束、ccx 正在跑修复轮（那是另一个运行，有新的 id），对第一次运行的 id 执行 `ccx stop` 会按同样的标准检查这个修复轮是否已停止；回执里的 `run_id` 是修复轮的 id，`followed_from` 是你给的原 id，`why` 里也写明。修复轮自己的记录最多在第一次运行结束 30 秒后才出现，所以只要它还可能启动（它的 ccx 还活着），`ccx stop` 会在自己的等待时间内一直找它；一直没出现就回 `not running`（退出码 2）并提示它可能马上启动：稍后再停一次，或用 `ccx show <id> --wait` 看。没有在跑、也不会启动的修复轮时，仍和以前一样回 `not running`（#847）。

**运行自己的 ccx 进程还在不在（#1045）。** 以前只看记录里的进程号：这个号被别的程序占用后，`ccx stop`（以及 `ccx show`、`ls`、`stats` 背后的清扫）会一直等一个已经不在的 ccx，记录停在 `running`。现在运行还会记下 ccx 进程（`ccx_start`）和子智能体（`pid_start`）的启动身份：Windows 用进程创建时间，Linux 用开机编号、pid 和时间命名空间、启动 tick（只在 /proc 就是本进程自己的 pid 命名空间时才读，否则什么都不记）。只有两边都读得到、并且不一样，才算进程号被复用：这时 `ccx stop` 照常给记录收尾，也不会去结束那个进程。其余情况一律当作「还在」：没记录、读不到、别的平台。macOS 用系统内核记下的启动时间，精确到微秒（#1273，只在 CI 上验过）。这次改动之前写的旧记录没有这两项，行为也和以前一样：这样的记录要等占着进程号的进程结束（比如重启电脑）之后，`ccx stop` 才能收尾。别的机器上、超过 14 天的 `running` 记录，这里同样没有办法，这次改动不处理。`ccx resume` 的会话占用判断和修复轮的等待用的是同一个判断；别的机器写的记录仍只看进程号，和以前一样。还在准备的运行（记录已经写盘，但还没有 `ccx_pid` 和子智能体的 `pid`：它们在子智能体启动时才写）不再被当作已死（#1046）：`ccx stop` 写下停止请求，只要它的 `beat` / `run.json` 在 10 分钟之内有动静，就回 `requested: true`（退出码 0），不收尾。即使等待期间子智能体刚启动，也只确认已请求停止（退出码 0），不声称进程已退出。通常运行在启动子智能体之前看到请求，以 `user_stopped` 结束。准备阶段 ccx 就死了的运行（比如做快照时 Ctrl+C）在那之前会停在 `running`，要等 10 分钟没有任何动静，`ccx stop` 才把它收尾（或者 `ccx show` / `ls` / `stats` 背后的清扫到时已把它收成 `interrupted`；回执里写明了）。刚开始、记录还没写盘的运行（id 已经拿得到：`ccx run --bg` 会打印，`ccx q ls` 显示为 `live`）也能停（#1049）：`ccx stop` 写下请求并回 `requested: true`，它不会启动子智能体；这里不给任何记录收尾。记录一直不出现，就是它的 ccx 没写记录就结束了，什么都没在跑。目录里留下的 `stop.request` 还会让之后手动指定同一个运行号（`CCX_RUN_ID`）的运行一启动就停。`beat` 文件从记录写盘的那一刻起就写，准备阶段也写（#1050）：准备步骤（撤销快照、检查基线）再慢，只要心跳写得进去，也不会 10 分钟后被当成已死（机器睡眠超过 10 分钟时，醒来后清扫可能抢在下一次心跳之前把记录收成 `interrupted`；这条运行之后不会再启动子智能体）；上面说的「10 分钟没有任何动静」从最后一次心跳算起；心跳一直走到这次运行的账本行写完（#1132），ccx 进程结束或这次运行退出后就停。取舍：ccx 进程还在、但卡住了（比如 git 挂住）时，这条运行会一直算活着；要先结束那个进程，再过 10 分钟，`ccx stop` 或清扫才能收尾。准备期间已被清扫收尾的运行，不会再启动子智能体。

**结束了但没有账本行的运行（#1132）。** 给一条运行收尾，是先写最终记录，再写账本行。收尾的一方（运行自己的 ccx、清扫、`ccx stop`）如果死在这两步之间，`ccx stats` / `show` / `resume` / `q` 背后的清扫现在会把这一行补上，只补一次，`ccx stats` 和花费上限就能算到它。默认开启。只有同时满足这几条才补：这条运行的 `final.lock` 是这个版本写的（里面有 `host` 和 `start`）、抢标记的进程已经不在、运行目录里没有 `final.row`（账本行写完后留下的空文件）。所以手工从账本删掉的行、换掉的账本，不会自己回来。「进程已经不在」的判断：本机看进程号和启动时刻；别的机器看收尾标记（运行自己的 ccx 抢的，还看它的 `beat`）有没有超过 10 分钟没动。只看最近 14 天的运行；这次改动之前收尾的运行不补。如果用会丢掉空文件的工具把运行目录复制到另一个 hub，14 天内、新账本里没有的运行会被写进去。账本行写不出来时（`run.json` 里某个字段形状不对），清扫只跳过这一条，`ccx show <id>`（不带 `--wait` 或 `--full`）用 `ledger_row_missing` 说明。

**收尾的一方死在写最终记录之前的运行（#1132）。** 收尾的一方如果在抢到 `final.lock` 之后、写最终记录之前死掉，记录以前会一直停在 `running`。现在清扫和 `ccx stop` 用上面同样的办法判断抢标记的进程，已经不在就接手：在旧标记旁边建 `final.lock.1`（不移动也不删除任何文件，几方同时接手只有一方成功），接手的一方把这条运行收成 `interrupted`（`ccx stop` 下是 `user_stopped`），并写一次账本行。接手的一方也死了，还可以再接一次（`final.lock.2`）：每条记录最多接手 2 次。之后 ccx 不再试，记录停在 `running`，`ccx show <id>` 和 `ccx stop <id>` 会多一个 `closing_failed` 字段，写明可能的原因和出口：修好 `run.json` 里那个字段，删掉 `final.lock.2`，下一次清扫会再收一次（`ccx stop` 的 `closed_by` 含义不变）。`ccx stop` 在最终记录还没写成就失败时仍照旧回答（`stopped: false`，退出码 2），并用 `closing_failed` 写出错误类型、说明下次清扫或 `ccx stop` 还会再试；用掉最后一次接管的那条命令当场就显示「不再重试」那句。最终记录已写成、只有账本行失败时，`ccx stop` 照正常停止回答（`stopped: true`，退出码 0），另加 `ledger_row_missing`，下次清扫会补上这一行。代价：其实已经做完、检查也过了的运行会显示成 `interrupted`（检查和审查的结果在死掉的进程里，找不回来）。别的机器上的收尾者，在那台机器睡眠或卡住超过 10 分钟、两台机器时钟差超过 10 分钟、共享目录报告文件时间太慢、或它跑的是这次改动之前的版本且收尾超过 10 分钟时，可能在还活着时被接手；这时记录最后是 `finished`、账本里可能有两行，或者记录是 `interrupted` 而账本写的是成功。只有清扫会接手别的机器的运行，普通的 `ccx stop` 不会（它请那台机器自己的 ccx 去停）。

反过来，在 Codex 里用同样的命令加 `--to claude`，就是 Codex 当主、Claude Code 当子。
能不能用要看 Codex 的沙箱：ccx 要把运行记录写进 hub，子智能体要联网。`ccx doctor --codex-lead` 会检查这一点（“Codex as lead (sandbox)”那一行；普通 `ccx doctor` 里只占一行提示）。在 Windows 上真跑只有 `danger-full-access` 能用（codex-cli 0.164）：`workspace-write` 下命令用一个单独的沙箱账号运行，在里面启动的 Claude 子智能体每次改文件都被拒，把 hub 和 `~/.claude` 加进可写目录、打开网络也一样。**安全提醒：**完全访问意味着 Codex 主导跑的每条命令都带着你的全部权限、没有沙箱（你的文件、网络、凭据）；只在你愿意让它像你本人一样操作电脑时用。更窄的做法（按 Codex 官方文档可行，**还没真跑验证**）：保持 `workspace-write`，用一条 Codex 规则只让 ccx 派活的命令（`run`、`ask`、`resume`、`discuss`）在沙箱外运行：`ccx doctor --codex-rule >> ~/.codex/rules/ccx.rules`（Codex 的 rules 还是实验功能；装上后 `ccx doctor` 显示 Unknown 而不是 ok）。

**同一件活不小心派了两次会怎样？** 一个 `ccx run` 还在跑时，再来一个同样的（目录、任务原文、附带的用户原话文件名、智能体、服务商、模型、强度、档位、读写、角色、seat、标签、验收命令、是否用 worktree、`--task` 和 `--step` 都相同）不会再派一份：回答里给的就是先开的那个运行，格式和 `--bg` 一样（`run_id`、`state: running`，恰好在那一刻结束的是 `finished`、`next`），谁问的就接着用那一个；同时用 `"delegated": false`、`same_task` 和 `why` 写明「已在做，没重派」（#1588）。确实要再跑一份就加 `--again`（和别的同时跑的这一份，不会再挡住第三份）。先开的那个结束以后（以它的 ccx 进程退出为准，出结果后可能还要收尾一小会儿），同一件活照常可以再派，不用加；离它结束不到一小时的，stderr（`--bg`、`ccx batch`、`ccx q run` 和 MCP 工具的回答里是 `done_before`）会说一句这件活刚做过、是哪个运行、结果怎样（#1836；被掐断的，给出接着做用的 `ccx resume`；ccx 没了但它的 AI 还在跑的，也会说明），但不会因此拦下这一次。靠文件锁认出它还在跑，锁随它的 ccx 进程一起结束；文件系统加不了锁时，两份都照常跑。`ccx batch` 和 `ccx q run` 也这样问：别处正在做的那件不开工，那一行写 `skipped` 和 `same_task`；单子里的那块还留着，下次 `ccx q run` 再做（正在跑的这次不会回头再看它；点过头又开着 `run.go_on` 的，下一次会自己开始）。`ccx batch` 的计划里一字不差写了两遍的只做一遍（`done_once` 写明）；`ccx q add` 加的和单子里一块还没做完的一字不差，也不再加一份（`already_queued`）。确实要再做，就在计划里写 `"again": true`，或用 `ccx q add --again`。某一步正在做时，`ccx task resume` 也不会再开一份；反过来，`ccx task resume` 正在做的那一步，`ccx run` 和 `ccx batch` 的任务也不开工，除非写了 `--again`（计划里 `"again": true`）；`ccx resume` 接着做那一步的某个运行，也要等它做完（退出码 3）。同一步的两个 `ccx run` 算它的两部分，都照跑。

**子智能体知道你和主导聊过什么吗？** 不直接知道：把一长段对话塞给每个子智能体太贵，而且 Claude 和 Codex 本来就不能共享上下文。子智能体拿到的是简报（主导浓缩的结论）、项目背景、共享记忆和原文件。连续性靠**子会话**：同一个对话、同一个目录、同一个智能体，1 小时内的下一个任务会自动接回上一个子会话，它记得已经读过、做过什么（`--new` 强制新开）。如果那个子会话此刻正被另一个运行占用（并行派活），新任务会另起会话（要重新读仓库，和 `--new` 一样），stderr 和 `brief_warnings`（`continue_skipped_session_busy`）里各有一句说明；`ccx resume` 和 `--seat` 指定的会话忙时仍然报错退出（退出码 3），别的运行刚占了它、还在启动时也算忙；每个接着某个会话做的运行，从准备之前到结束都占着这个会话（#1216），所以同一瞬间发起的两个 `ccx resume`，后一个也以退出码 3 结束；占位随它的 ccx 进程一起结束（不管怎么结束的），崩掉的 ccx 不会把人卡住（续跑会等最多一秒，躲开只是看一眼的短暂占用；锁文件写不进去或文件系统加不了锁时照常运行，回执里写 `session_not_held`）。ccx 被杀后它起的子智能体还在这个会话里跑时，`ccx resume` 同样退出码 3（#1213）。对已经收尾的运行（清扫收成 `interrupted` 的）：进程号和启动时间都对得上时，`ccx stop <run_id>` 只结束那一个进程和它起的进程；启动时间比不了时（读不到、旧记录），ccx 只给出进程号和怎么查看它，`ccx stop` 不结束任何进程，确认不是子智能体后用 `ccx resume <run_id> --not-agent <pid>` 接着做（几个号码就写几次 `--not-agent`）。超过 14 天的记录不做这种猜测。清扫写的 `interrupted` 说明里也会提到。记录还是 `running`、ccx 已经不在的，`ccx stop` 也按这两档处理（#1233；以前读不到启动时间时会把这个号码结束掉）；无法核实存活进程的身份时，命令行保留原来的 `running` 记录，不结束进程，返回 `status: stop_unknown`、`stopped: false`（退出码 2），不给 `resume`。ccx 不判断的记录（没有 `host`、超过 14 天）号码还在跑时，也这样点名（所以旧格式记录的 ccx 不在了，就只点名、不结束）。回答里的 `left_running` 写着进程号、记录里的命令和 `ended: false`，`why` 和 `hint` 里写怎么查看。子智能体自己已经结束、它起的进程还在跑时，也算还在跑（#1236）。Linux：看它的进程组；主进程没人回收、启动时间对得上的，`ccx stop` 连同这个进程组一起结束，主进程已被回收的只点名、不结束。macOS（实验性）：同一个进程组，经 libproc 读（没有 Mac 可跑，写好后只在主线 CI 上第一次运行）。Windows 没有进程组可查，所以 ccx 顺着每个进程记着的「父进程号」找（父进程结束后它仍记着）：从记录里的子智能体往下，经过还活着的父进程，只留下比父进程晚启动的进程；记录里没有子智能体的启动时间就不判断。进程号会被复用，所以 Windows 和 macOS 上这些进程只点名、绝不结束：`ccx resume` 退出码 3 并列出它们（进程号、程序名、启动时间），`ccx stop` 不结束任何进程，回答里的 `left_running.others` 列出它们，看过之后用 `--not-agent <子智能体的进程号>` 接着做。如果这些进程的父进程也已结束，它们就和子智能体连不上了，找不到。没有会话就结束的运行（被打断，或开会话之前就失败），续跑时开新会话，发给它最初的任务（`brief.md`）、后来追加的要求和这次的话，回执里写明（`fresh_session`）；读不到最初的任务就拒绝，并说明怎么重新派；这样重开过一次以后，再续旧的那个会指向新的那个（#1215）。项目当前检出的分支和上次运行时不同时，回执里说一句（`branch_note`），ccx 不切换分支（#1217）。加 `--bg` 时，`resume` 自己就以退出码 3 结束；`run --seat` 仍打印 `started`、退出 0，运行记录以 `refused` 结束。从 Claude Code 派给 Claude 子智能体时，还可以用 `--fork` 让它从你整段对话的副本开始。

## 共享的东西放在哪

全部放在你自己的 hub 文件夹里（第一次运行 `ccx init --hub <路径>` 指定，记在本机 `~/.ccx/config.toml`；不指定就用 `~/.ccx-hub`；也可以用环境变量 `CCX_HUB` 临时改）。仓库里不放任何个人内容。
那个文件里写的文件夹找不到时（移动硬盘没插，或者挪走了），ccx 不开任何 AI，也不改设置，会说清在找哪个文件夹。放回去就照常；或者用 `ccx init --hub <路径> --force` 另指一个；`ccx init --hub <原来的路径>` 会在原处新建一个空的。挪走以后，原来开着的网页（`ccx ui`）和连着的程序要重新打开。

| 内容 | 位置 | 两边怎么读到 |
|---|---|---|
| 记忆快照"1" | `memory/MEMORY.md` | Claude：`~/.claude/CLAUDE.md` 里 `@导入`；Codex：`AGENTS.md` 里的托管块 |
| 记忆增量"+2" | `memory/journal.jsonl` + `ccx/cursors.json` | 两边的 SessionStart hook 运行 `ccx mem delta --as <自己>`，只推送对方新增、自己没见过的条目 |
| skill | 一个 skill 只放一份（Codex 的 `skills/`、Claude 的 `skills/` 或 `hub/skills/`） | 另一边用目录链接（junction）指向它 |
| MCP | `mcp/servers.json` | `ccx sync` 用 `claude mcp add-json` / `codex mcp add` 分别注册；命令里像是带着密钥或密码的、某一家自己连 ccx 用的，只提示名字，不注册 |
| 项目背景 | `<项目>/.ccx/context.md` | 每个子任务的简报都会指向它，子智能体开局自己读 |
| 运行记录/账本 | `ccx/runs/`、`ccx/ledger.jsonl` | `ccx show` / `ccx stats` / `ccx report` |
| 学到的参数 | `ccx/routing-state.json`、`ccx/split-state.json` | 两边共用；带难度（`--b`、打分参数或 `--minutes`）且结果明确或已检查的运行结束时更新，`ccx verify` 和“大概率正确”判定也会更新。`routing-state.json`、`cursors.json`、`context-hints.json` 损坏时，原件改名留成 `<名字>.bad-<时间>`，再新建一份 |
| 设置 | `ccx/settings.toml` | `ccx config set ...` |
| 待办队列 | `<项目>/.ccx/queue/`；以 ccx 自己存在 `<hub>/ccx/queues/` 的那份为准（见[威胁模型](threat-model.zh.md)） | `ccx q tree`；开局会提示还没做完的活 |

**什么记忆放哪里。** 用户提出的长期要求（比如“每次修改都提交”）写进用户自己的共用规则文件，要等用户同意才写。项目里的事实用 `ccx mem add --project` 记下（用 `--source` 写明从哪来的）。不再成立的记忆要替换（`--supersedes N`），不要和新的并排留着；30 天没人核对的会标成“待核对”（`ccx mem stale`、`ccx mem verify N`）；更早的记忆用 `ccx mem search` 找；开局时新增的记忆最多带约 600 token。两个工具各自的自动记忆归各自所有，ccx 不会把一边的复制到另一边。

**找记忆和分类。** `ccx mem search` 按 BM25 排序：少见的词比常见的词分量重，也不要求每个词都出现（`--all-words` 保留旧的“每个词都要有”，`--limit N` 限条数）。每条记忆属于五类之一——偏好、约束、事实、坑、事件（preference / constraint / fact / pitfall / event），都不是就算“其他”：`ccx mem add --kind` 指定；旧记录读取时按 topic 或关键词自动归类（`ccx mem kinds --list` 查看；不改写日志）。打开 `[memory] by_kind = true` 后：开局只推新的偏好和约束，子智能体简报按 BM25 挑相关的坑、事实和其他，事件只能搜到。默认关闭，开局和简报的内容不变；开不开由实测（确认实验）决定，一周的 H11 试用已于 2026-10-26 作废。`ccx mem compact --by project` 给每个项目写一小段场景块到 `memory/scenes.md`；`[memory] start_scene = true` 让开局再带当前项目那一块（默认关：开局的记忆本来就封顶约 600 token）。

**处理记忆建议。** `ccx mem suggestions` 显示前三条待处理建议，`--all` 显示全部待处理建议。
可以一次处理多条：`ccx mem accept 15 16 18` / `ccx mem reject 15 16 18`。单 id 的输出字段不变；
多 id 的输出放在 `results` 列表中。不存在或已经处理过的 id 会列出错误，其他 id 照常处理，命令退出码非 0。
`accept --text` / `--topic` 只允许配一个 id；配多个时整体报错，不改任何建议，也不写入任何记忆。
未处理建议超过 `[memory] suggest_expire_days` 天（默认 14，0 = 不过期），读取建议时会标成 `expired`，
开局读取也会检查，不需要后台任务。用 `ccx config set memory.suggest_expire_days N` 调整。
记录会保留，仍用于去重；已过期的建议不再算待处理，不再在开局或 `suggestions --all` 中显示。
`suggestions` 输出增加 `expired` 计数；调整天数不会恢复已经标记过期的建议。

**hook 不拖住每一轮。** 开局 hook（`ccx mem delta`）和每轮 hook（`ccx turn`）最多跑 `[hooks] timeout_s` 秒（默认 2 秒；
`ccx config set hooks.timeout_s N`，最少 1，0 = 不限）：每步保存完整提示，预算用完就跳过后续步骤，退出码仍为 0。
读取卡住时，硬超时会输出最后保存的完整提示（没有才不输出）。时间用完的这两种情况都在 `ccx/hook-timeouts.jsonl` 记一行：命令、
是哪家的（`as`）、用时、停在哪一步、少了哪几段（`left_out`；少的那段也可能本来就没话说）、是不是自己先发现的（`by_itself`）。
`ccx doctor` 显示最近 7 天的次数，并写出最近一次少了哪几段。开局和每轮要说的内容（共享记忆、项目笔记、留言板、跑完的活、
共享文档的改动、别家刚做了什么）都先存进会输出的内容，才标成“看过”，所以被切断时下次会再说一遍，不会丢（除非这时同一家的另一个对话已经说过了）。
每轮里标不上的（文件被占着或写不了）留到以后的轮次再说，免得每轮都念一遍。开局归档改由脱离钩子的无窗口后台进程执行；
重叠进程用 OS 锁，遇忙跳过，失败不影响提示。开局收尾里要读全部历史的两步（给没人判的旧运行记“大概率对”，
以及 `ccx ability` 的表）每个 hub 最多每 10 分钟做一次（#1288）：它们的耗时随账本增长。唯一看得见的差别：刚过 12 小时线的运行，会比以前多算 10 分钟以内“等你处理”
（开局那句“N 件等你处理”和页面里），要马上判就跑 `ccx verify --sweep`。从 #1689 起，这两步（连同清理过期的 `ccx now` 读取记录）、跑分、项目目录和新型号的检查，
以及开局的两个数（等你处理的件数、目录里的项目数）改由另一个带自己锁的小后台进程做，hook 一开始就启动它；
hook 只读它写的文件（等你处理件数的缓存和 `ccx/start-summary.json`），每个数都标明是几点算的（“14:05 统计”），
所以数字可能晚一次开工。和 #1520 一样，账本变过、或者超过 10 分钟，等你处理的件数当场重算（后台进程每次开工后都会重算，
所以很少过期；从 #1746 起，在这次开工之后有后台进程接着算、而且以前算过的情况下，当场重算最多占 2 秒里的 0.6 秒，超了就显示上一次的数和它的时间，新数由后台进程写给下一次；2026-12-22 在真实 hub 的副本上真跑过，数字见 `changes/fix-1746-waiting-share.decision.md`）；项目目录变过、或者摘要超过 6 小时，项目数当场重算（收尾仍在后台进程里做）。进程还在算时，下一次开工不另起、
不打扰它。它最多跑 5 分钟就自己退出；上一次开工起的进程没写出结果就退了时，hook 像以前一样自己做收尾。这三种情况下开局会
用一行说明原因，以及这次当场统计了哪些数。进程的出错和写不进的文件都记进 `ccx/hook-errors.jsonl`
（“start summary”，`ccx doctor` 能看到）；第二个进程等半秒仍拿不到锁就直接退出，不算出错。
`CCX_NO_START_SUMMARY=1` 让这些全部留在 hook 里。`CCX_NO_AUTO_ARCHIVE=1` 只关闭运行后归档；
`CCX_NO_START_ARCHIVE=1` 关闭会话启动的归档 worker。设置、命令选项和 JSON 字段不变。
这些路径只有离线 engineering check，尚未验证真实客户端行为。用 `python scripts/benchmark_hook_report.py`
复现合成计时，见[结果](research/hook-report-speed.zh.md)。

**另一家断在半路时，换一家打开会被告知（实验性，#1201）。** Codex 在一个文件夹里做到一半停了（额度用完、出错、崩溃、
关了窗口），用户在同一个文件夹打开 Claude Code，或者反过来，开场钩子会提示一次，用户不用提 ccx。它只读另一家在这个工作区的
主会话文件的末尾，从新到旧最多看 12 段（Codex 看开始日期在 30 天内的 `sessions/`，Claude Code 看 `projects/<文件夹>/`；Antigravity 看 `brain/<对话>/.system_generated/logs/transcript.jsonl`，靠它的对话索引知道哪段对话属于哪个文件夹（#1220，按记录格式写的，还没在真的停下上见过）；ccx 派出去的和
没有窗口的后台运行不算，只认 ccx 自己写的开头标记和 Claude Code 写的 `entrypoint`，不看第一句话像不像派活，#1790；这一家是被另一家直接启动的也不算）。工作区是当前文件夹本身，在仓库里时再加上这个工作树的顶层：不跳到
worktree 的主检出或别的 worktree，不算上层别的仓库，家目录不算；会话要正好开在其中一个文件夹（记录里的 `cwd`）；开在上级文件夹（最多到家目录）的，断掉的那一轮最后在这个工作区里干活才算：看停下时站在哪个文件夹；还站在打开时那个文件夹、或站在它外面的，看改过的文件在哪（#1790）。新的一家也开在那个上级文件夹时，提示会写出当时在做哪个项目（写完整的那段文件夹，不只写到上一层）；不会从上级往下翻各个项目里开的会话。判断部分最多 1 秒，不起模型、不联网（在一个文件里往前找一次最多读 16 MB）；时间先用完（或整个钩子到了时限）时，会用一行说没查完（已经找到一段的，提示后面再加这一行），并给出只读的 `ccx handoff --from-transcript ... --print` 命令去看（每条都能直接复制运行），而不是一声不吭（#1741）；看这一家自己上一段对话的那条会加 `--skip-session <这段对话>`，读到的是上一段，不是刚开的这段。只有会话的最后一轮
改过文件或跑过命令（Codex 读文件也靠跑命令，所以读过文件的 Codex 轮次也算），并且以额度用完或出错
结束（「断在半路」：读进度，和 `git status` / `git diff` 核对，用户说继续就接着做），或者根本没有收尾标记（「崩了、关了，
也可能还在跑」：只读，先问那个会话是不是停了，确认前不改文件；额度用满会写进提示，但没有收尾标记永远不当作已停）时才提示。那一轮之后又说了话、但没动过手就停了的（马上又撞到额度），不挡住它；中间有一轮答完了、或用户按停过，就不再往前找（#1790；Codex 分不清按停和关窗口，所以照提示、先问）。有两段这样的活时各列一行，让用户选；看到更多时会说还有几段（没往前看完时说可能还有），并给出 `ccx handoff --unfinished`（只读，不改「提示过」的记录），列出 72 小时内的全部；没列的下次开场也会接着提示。两个名额先给在这里动过手、最近断的；几分钟内一起断了好几段的，停下时正好站在这个文件夹的排前面。更旧又没有收尾标记的、开在这里但命令、读的和改的全在别处的（提示会写明在哪；临时文件夹不算），有空位才列。之后这里还有更新的对话时，提示会说这件活可能已经接着做了。更旧的对话没有收尾标记的，安静满 30 分钟才算。说完话停下、但自己起的后台命令、子 agent 或定时器（从上次做完或被按停之后算起）还没看到结束的，也算没做完；这时撞到额度或出错停下的，提示会把这一点也说出来、先问：那段对话要是还开着，等那个结束，Claude Code 和 Antigravity 会自己醒来接着做（#1842；Codex 不会醒，所以它的不提示）；这一条提示只看记录最后的 256 KB，`ccx run --carry-on` 会看整份。正常做完的、用户自己按停的（Esc / Ctrl+C；Codex 把关窗口也写成一样，所以提示会说分不出来、先问）、
在等用户回答的、只读过文件的、停了超过 72 小时的都不提示。提示里引用用户在那边最后说的一句（去敏、压成一行、标明是数据），
并给一条只读命令：`ccx handoff --from-transcript <那一家> --session <id> --to <这一家> --print`（拼出目标、计划、最后几句话、改过的文件和
git 状态，以及用户要求交回时怎么交，#1828；什么都不写，也不起模型；那个会话第一句只说了「继续」时，目标从它接着做的那个会话里取，#1694）。同一家自己上一段停在半路的对话，新开对话时也提示：按钩子传来的会话 id 排除正在开的这段，所以手动跑（没有钩子输入）只看别家；自己那段没做完的，要它的文件 2 分钟没再写入才算（可能是另一个还开着的窗口），提示里也这样说（#1693）。所以崩了以后 2 分钟内重开的那段不会被提示；崩掉的那段安静满 30 分钟后，再开新的就会提示；额度用完或出错停下的，马上就会提示。一段停下的活，给停下的那一家提示一次，给别家也提示一次（#1827），谁先开都行。先看到的那段对话当时只被告知这一段时，有两种情况后一家不再提示：先看到的那一家后来用 `ccx handoff` 交过东西给后一家（不看交的是什么）；或者那段对话自己也断在半路，那就只提示它，它的那一页会指到前一段。只在新开对话时（`resume` / `compact` 不算）；
真的显示了才记成已提示（这次已有写给这一家（或写给 any）的交接或接力包提示时不显示，留到下次开场）；ccx 派的子智能体看不到（在会话里手动起的 CLI 不算子智能体）。这会把一家会话里用户的话交给另一家的模型；用
`ccx config set hooks.takeover false` 关掉（`[relay]` 那套另算，不变）。关掉的只是自动提示：用户说「继续」时，task-checkpoint
技能仍会让模型跑读进度的命令。Claude Code 靠插件自带的钩子或 `ccx sync`；Codex 靠
`ccx sync`（Codex 插件里的钩子要用户手动信任才会跑，所以插件不带 Codex 钩子）；Antigravity 不能当主导，靠它自己的
SessionStart 钩子，要用户打开才装（`ccx config set hooks.antigravity_start true`，再 `ccx sync --apply`：ccx 只往
`~/.gemini/config/hooks.json` 里加自己的 `ccx-takeover` 一组，设回 `false` 再同步或 `ccx uninstall` 就拿掉；实验性，#610，还没在真的 Antigravity
上跑过）。这个钩子只给接手提示、写给 Antigravity 或 any 的交接，以及写给别家还没看的交接一行提示，用 `injectSteps` 输出，没有可接的活时什么都不输出；它的输入里
没有 `source`，所以见过的对话 id 算续接（见下一段）。没有钩子时，task-checkpoint 技能让模型在
用户说「继续」时跑同一条命令。

**旧对话也会被告知**（#1829，实验性：只用编出来的会话记录试过）。你在 Claude Code 里做了一半，换到 Codex 在同一个文件夹接着做，第二天又回到 Claude Code 的旧窗口说话：
它回答之前会先被告知，你上次在这段对话里说话之后是哪一家在这里干过活、你在那边说的是什么、在这个工作区里改了哪些文件（写出六个，其余报个数；照那边的记录算，没改成的也会算进去），
以及那边是做完了、断在半路，还是可能还在干，并给出同一条只读命令去看细节。ccx 要它第一句先把这件事告诉你，并重新读那些文件；那一家只跑过命令、已经收尾的，只在有关时才提。
Claude Code 和 Codex 两个方向都行；窗口一直没关、或关了再打开都行；项目里有没有 `.ccx/` 都行。那一家留下的交接、对你的交接的答复（接下了，或接不了和原因）也会一起说。
每家一次最多说六个会话（可能还有更多时会说明）。那一家的每个会话，在一段对话里只说一次；只有你离开这段对话满 30 分钟、那边又接着干了，才再说一次，把还没说过的都补上。那一家只是说了话、或只改了别处的文件，就不提；子智能体也看不到。
这一家自己在这期间做的事（后台任务结束把它叫醒、一轮跑很久）不会盖掉别家的活。这个版本之前就开着的对话，头一次按记录里的时间，从这一家自己最后写下的东西算起。
这一步最多用半秒；没查完的，下一次你说话时再查，还查不完就直说没查完。
Antigravity 靠它的开场钩子，连同这之后写给它的交接一起说；重新打开旧对话时这个钩子会不会跑，还不知道。同一家的另一个窗口、没有读取器的一家（DeepSeek）不看。
这也会把你在一家说的话交给另一家的模型；`hooks.takeover false` 一起关掉。

分两层：上面这些规则在 `ccx/takeover.py` 里只写一份；每一家只说明自己在这个文件夹的会话记录在哪、
最后一轮停在哪（适配器里的 `takeover` 指向它的读取器，见 `ccx/agents/_template.py`）。现在 Claude Code、Codex 和 Antigravity 有读取器；
没有读取器的一家直接跳过，接新的一家只加它的读取器（有测试注册一个编出来的第三家来验证）。读进度的命令能读适配器里填了
`sessions` 的一家，或只填了 `handoff` 的一家（Antigravity：它的用量还不读）。Antigravity 的读取器还分不出「在等用户批准」
「用户自己取消了」和「没做完」，也没见过真的停下的记录，所以它只给「可能还在跑，先问」那种只读提示；在一台机器的 51 段记录上
只读地数过（2026-12-22，只数数），用户自己开的对话一段都没被提示。收尾标记按真实记录认：2026-12-16 在一台机器上只读地查过本机会话（只数数，不改文件）：Codex Desktop 额度停写的是带
`error.codex_error_info = "usage_limit_exceeded"` 的 `task_complete`（26 个会话里 7 次），Claude Code 的接口出错记录带
`error: "rate_limit"`。在这台机器最近 14 天的主会话上跑一遍：Codex 10 个，判成断在半路 1 个（它的收尾正是那次额度停），
正常做完 9 个；Claude Code 563 个，断在半路 0 个，没有收尾标记 1 个（超过 72 小时，不会提示），正常做完 527 个，其余是没动手
或用户自己按停；每个会话不到 6 毫秒。提示能不能到模型、模型会不会照着做，还没在真实会话里试过。从另一家会话里开出来的终端
（它的命令行启动的窗口）算作被它启动，不提示。

**让另一家接着做 ccx 派的一件活（实验性，只用假 CLI 测过）。** `ccx run --after <run_id> --to codex "现在要做什么"`（同一家换读写方式也行）。它拿到最初的任务、后来追加的要求和一页「现在做到哪」，
在同一个文件夹里做。始终算同一件活：名字、检查、审查和读写方式不另写就沿用，审查和 `ccx undo` 管整件活的几次运行，和 `ccx resume` 一样；原来点名的审查者现在自己动手做了，就换一个审。
在 `ccx ui` 的聊天页上对这件活说过的话在这里也算数，`ccx resume`、用 `--carry-on` 接 ccx 在这件活里的那段对话、AI 用的 `ccx_run` 也一样：说了别用的那家不干活、不接手、也不审，直到你在页面上或在终端里用 `--to` 点名它（`ccx_run` 点名它会被拒绝，不写 `--to` 只写它的 `--model` 也会；AI 在你的终端里自己敲这条命令，ccx 没法确定那不是你，拦不住）；点名的审查者和检查留着，「不用审」也留着，直到你写 `--review on` 或点名 `--reviewer`。

**让另一家用一次运行接着做一段对话（实验性）。** `ccx run --carry-on claude --to codex` 把 Claude Code 在这个文件夹里断在半路的那段对话交给
Codex 当任务。任务由代码拼：先是你在那边提过的要求（密钥遮掉；超过约 24000 字符时省掉中间的，并写明省了），再是上面那条只读命令拼出来的那一页，只当参考；
你另外写了话（直接写、`--brief-file`，不带 `--bg` 时也可用 `-` 从标准输入读）也加在里面。它和别的运行一样（检查、审查、`--bg`、撤销都有）。
检查上的标记（`edited_tests` 这类）、审查和撤销，都只算接手以后的改动，前面那段对话改过的不在里面。那段对话改过或新写的测试文件和测试设置，会在结果里点名
（`edited_tests_before`，所以不会显示 `DONE`），ccx 决定要不要审查时当作改过测试，也会告诉读改动的审查者（`[review] mode = "tests"` 时不会）；
只认用编辑工具改的，用命令改的（`sed -i`）看不出是哪些文件。
前面那段里有 ccx 派的运行时，从其中最早一次开工到现在改了又没提交的文件，都在 `files_before` 里点名（最早那个运行、哪些文件；中间你自己改的也在内；git 说不清从何时算起时，列出所有没提交的），
要你自己看一眼。读改动的审查者会知道这些文件名；有它们在，只有审查通过不算 `DONE`，要验收命令通过才算（#1860）。`ccx resume` 也一样：上次停下之后有人在这个文件夹里提交或改过东西，这次的审查和撤回就只从自己开工算起，
前一次改过、到现在既没提交也没改回去的文件，会在 `files_before` 里点名；前一次已经是 `DONE` 而且审查通过，或你认可过（`ccx verify`），就不点。点了名的，同样要验收命令通过才算 `DONE`。认可被点名的那一次，下次恢复就不再点它的，还有别的几次留下的就接着点那些；用 `--carry-on` 接手的那次点过的，要认可接手的那次才不再点。ccx 说不清时，结果里会写 `files_before_error`，这时也不能只靠审查算 `DONE`。你恢复的这一次、它前面的，和后来在这个文件夹里从它们接着做的，都看（只在那段对话里回答一条留言的不算）。
接着做过的活，说的都是整件活，不只是最后一段；结果回执、`ccx show`、`ccx now`、各个网页、`ccx_show` 和 `ccx q accept` 都一样：

- 最后一次只是看看（比如问一句这件活）时，检查和审查仍然算最后一次改过文件的那次的，`work_run` 写着是哪次；这一问自己失败了的，照旧算失败，但前面审出来的问题还列着；对这件活表态（`ccx verify`）也要写那次的编号。
- 中间有人改过或提交过东西时，下一次审查只看新的那段。前面审出来的问题照旧算没解决（`open_issues`，`ok: false`），直到有审查重新看过那部分；你认可最新那次（`ccx verify`）也算了结，和平时一样。
  `files_before` 里点了文件、审查又通过的，写成 `assessment.review: "part"`（只审了后来那段），按整件没审过算。
- 审查者拿到的是最初的任务加上后来追加的要求，不只是最后一句；只审新的那段时，拿到的就是那段的要求。

原来那段只能看、不能改的（ccx 派的只读活、Codex 的只读模式、Claude Code 的计划模式），接手的也只看不改；不是，或者查不到的，接手的可以改文件。
开跑前会说清是哪种，`--mode read` 或 `--mode write` 由你定。
下面这些情况它不猜，什么也不启动，并说明缺什么：
- 这个文件夹里有人在干活：另一个 `--carry-on`（或对它的 `ccx resume`）、一次可能改文件的运行，或者 ccx 已经被结束、自己还在跑的 AI。一个文件夹
  同时只许一个接着做：仓库按工作树算（worktree 算单独一个），不在仓库里就按文件夹连同下面的一起算。占用随占着它的进程一起结束，所以崩了不会挡住后来的；
  锁不上时也不启动。留下的进程是不是这样的 AI 分不清时，会写出它的编号：看过不是，再加 `--not-agent 编号`；
- 不清楚是哪段对话：没有、有好几段，或者后面有更新的对话可能已经接着做了。回答里带着清单，用 `--carry-on claude:会话` 点名，编号要写全；
- 已经有一次运行接过这段了：对那次运行用 `ccx resume`，或者加 `--again`；
- 那段对话可能没停：没有写收尾（窗口被强行关掉也是这样），在等你回答，或者它起过的后台命令、子 agent、定时器（不管哪一轮起的）没看到结束
  （#1842：它可能还在改文件；Claude Code 和 Antigravity 要是还开着，它一结束就会自己醒来接着做。一直开着的服务也算；没有写下结束就没了的
  也算，比如程序被关掉时）。确认停了，再加 `--old-stopped`。看不出来的：Codex 的子 agent，命令自己留下的进程，以及这段对话自己就是子 agent 时，上级之后可能再发来的话。Antigravity 的 swarm 成员在被结束之前一直算，因为有人发帖它就会醒；
- 它是在别的文件夹里干活（同一项目的另一个 worktree 也算别的）：回答会写出是哪个，和在那边接着做的命令；
- 分不清它在哪一个文件夹里干活。看的是上一次做完以后改过的文件和跑过的命令，只看不改的（`cat`、`rg`、`git status` 这类）不算。它们必须都在同一个
  文件夹里，不提到别的仓库（`~/.nvm` 这类装工具的不算），去的地方也不能是已经没了的、或者只有命令行自己知道的（`cd $DIR`；同一条命令里给 `DIR` 设过一次固定的值、又一定会执行到的，会代进去看）；从那以后什么都没做的，也就无从判断。回答会列出最可能的一两个
  文件夹（你所在的这个在里面就排第一），各带一条可以直接粘贴的完整命令（原命令太长、带密码，或引号在 bash 和 PowerShell 里读法不同时，只给一条短的，并写明还要补什么；原来写了 `--project` 的，换成那个项目的自主级别，最高 L1；那个文件夹是 L0 的就写 L0）；写明会话和 `--cwd` 就表示你确定是那里。看不出来的：程序改了别处、命令里又没写；只写了路径、又不在任何仓库里的文件夹；子 agent 在交代之外做的事；
  别的会写文件的工具（比如 MCP 服务的）；写法里没有斜杠的去处（`cp a.py $OUT`）。所以也会把最后跑过的命令（只看不改的不列；全是只看的才列）和各自从哪个文件夹开始的交给接手的
  AI，叫它先看这些、再和文件夹里的东西对一遍，活在别处就什么都不改；
- 看不出要做什么。

普通的 `ccx run` 不占文件夹（同时开几个仍由主导决定），你自己打开的窗口 ccx 也不知道：旧窗口请关着，有的工具额度一恢复会自己接着跑。
不在仓库里时，在一个文件夹和它的下级文件夹里同一瞬间各开一个，分辨不出来。它不能和 `--worktree`、`--role`、`--seat`、`--fork`、
`--proposal`、`--grant` 一起用。用假 CLI 试过，真的 Claude Code、Antigravity 会话各试过一次，都是故意结束进程；没在真的用完额度时试过，
也还没试过真的 Codex 会话被打断。

**状态文件一步写完。** ccx 自己存的每个 JSON 文件，都先写在旁边，再一下子换上去；所以中途被杀、硬盘满，留下的要么是原来那份，
要么是新的那份，不会是半份。为防断电，换上去之前会等它真的落到硬盘；能重算的、丢了也不要紧的（缓存、通知）不等。
靠某个文件决定「准不准做」、而它读不出来时（被别的东西弄坏，或系统不让读），一律按最严算：项目目录读不出，
每个文件夹都按 L0 算，运行 `ccx projects scan` 重扫一遍就好；级别文件读不出，每个项目都按 L0 算，要把它修好；中断过的 `ccx q accept` 留下的记录读不出时不删，下一次往那个分支验收会停下，
并说明要看什么；等本人看过才放开的文件夹，继续不放开。别的文件读不出（留言板、猜是哪个项目、缓存）当作空的。
`ccx doctor` 有一行 `state files`，指出哪些读不出（有问题才显示，加 `--verbose` 总会显示；跑过的活只看最近 200 件，缓存不看）。
在 Linux 和 GitHub 的 Windows 上试过，没有真断过电。

**钩子里吞掉的错误有计数。** `ccx turn`、`ccx mem delta`、`ccx lead --hint` 里某一步出错被跳过，或跳过了坏记录，
会在 hub 的 `ccx/hook-errors.jsonl` 记一行：时间、钩子命令、步骤、异常类型名、条数；不记异常内容、记录内容或路径。
之后 `ccx doctor` 多一行 `hook errors`，统计最近 7 天（状态是 `info`，不改退出码；步骤里的 `whole turn` 表示那一轮
ccx 什么都没给出）。`ccx setup` 末尾会跑一次 `ccx doctor`，这一行在那里也可能出现。是不是钩子按命令行判断，所以手动跑
这几个命令出错也会记（会再计一次）。想看部分步骤打出的 stderr 行，跑 `ccx mem delta --as claude --peek`；
`ccx turn --as claude` 也行，但会把未读消息标成已读。`--peek` 不跑开局维护的四步（隐式评价、归档调度、项目目录刷新、
基准刷新）：要重现它们跑 `ccx mem delta --as claude`（会把未读笔记标成已读）；这几步不打任何东西，看日志有没有新行。文件到 1 MB 就不再写
（doctor 行会说次数只是下限），最后一次写入超过 7 天后从头写。写入用一把短时系统锁，0.2 秒拿不到就丢掉这一条；
钩子写到一半被掐断时，这一条和下一条可能一起丢。只做过离线检查，没在真实客户端里验证。

**共享技能用了没有。** `ccx skills stats [--days N] [--json]` 从 Claude Code 和 Codex 的会话文件里数每个共享技能（hub 的
`skills/` 加本仓库的）在两边各被加载几次、最近一次是什么时候，并列出从没加载过的技能、它们的描述每轮大约占多少 token
（按字符数估算，不是分词器计数）。只读：只给建议，不删任何东西。第一次 `ccx setup` 还会问一次（只在终端里）：要不要用
`ccx mem suggest` 的规则（不调模型）扫最近 7 天的会话，把找到的偏好和坑逐条问你，你说要的才写进记忆（走 `ccx mem accept` 的流程）。

## 两种口径

账本同时保留 **API 等价美元**（`ae_usd`，按 API 牌价折算；`cost_usd` 仍表示已知的实际账单金额）和
**配额单位**（`quota_units`）。在 `hub/ccx/tiers.toml` 中配置：

```toml
[billing]
mode = "api"              # 默认；"subscription" 让 ccx report 优先展示配额单位
quota_unit = 1.0          # 每个 token 对应的配额单位

[billing.vendors.anthropic]
quota_unit = 1.0
models = { opus = 2.0 }   # 精确模型名；替代基础权重

[billing.providers.codex]
quota_unit = 0.5
```

默认新输入、缓存写入、缓存读取、输出每个 token 各算 1 单位；1 小时缓存写入子集和推理输出子集不重复算。
订阅限制没有稳定公开的 token 换算，所以默认采用中性的 token 代理量；单位不代表订阅剩余额度或实际账单。
权重必须是有限的非负数。优先级：provider 的模型权重 > provider 基础权重 > vendor 的模型权重 > vendor
基础权重 > `billing.quota_unit`。vendor 名用 `anthropic`、`openai`、`google` 等；provider 名用 `claude`、
`codex` 或自定义 `[providers.NAME]` 的名称。模型键精确匹配记录中的模型名，包括别名；`opus` 不匹配
`claude-opus-5-5`。

新运行按每次尝试自己的 provider/model 折算并记录总数，两种模式都记录双口径，既有美元字段的名称和含义不变。
旧账本缺少配额字段时按未加权 token 总数补算，没有 token 则为 0；只在读取时补，不重写文件，也不套当前权重。
已经存下的单位（包括 0）不会因改权重而变化。旧的跨厂商记录缺少分厂商 token 数，其补算单位归最后完成运行的一家。

`ccx report` 在 `api` 模式保留原有美元呈现；`subscription` 模式的主汇总、每日图和表格以配额单位为主、AE$
为辅。汇总 JSON 在总数、分流和运行中同时提供两种口径，并增加 `quota_days_series` 和 `billing.mode`；
`ccx stats --summary` 包含新增的总数和分流字段。UI JSON 增加单位与模式供前端读取，页面结构不变。
本改动只涉及记账和展示，不改变路由、美元预算上限或实测节省的计算。

通过 `ccx config set billing.mode subscription` 切换，也可设回 `api`；其他值会报错。普通 `ccx stats` 在 API
模式保留原有列；订阅模式增加 `quota_units`，放在 `api_equivalent_usd` 和原有实际账单列 `cost_usd` 之前。
`ccx stats --summary` 的 `spend` 同时提供两种口径，把所选口径放在前面，并返回 `billing.mode`。
`ccx lead --breakdown` 的各项估算和建议同样随模式排列：订阅模式优先展示每 100 轮配额单位，API 模式优先展示
API 等价美元。原有美元字段和 API 模式建议文案保留。

**压缩的 Codex 会话（#904，实验性）。** Codex 会把旧会话记录压缩成 `rollout-*.jsonl.zst`。这台机器能解 zstd 时
（Python 3.14+，或带 zlib zstd 的 Node 22.15+：先用 `CCX_NODE`，没设就用 PATH 上的 `node`，再没有就用 dsh 自带的
Electron），四条命令会把它们算进数字里：
`ccx report`、`ccx stats --summary`、`ccx lead` 列表（不带 `--hint`、`--breakdown`、`--cache`、`--suggest`）和
`ccx trial report`（委派运行里主导的用量）。所以 30 天、90 天窗口的 token 和 AE$ 可能比以前大。

- 一个文件只解一次。它说的用量（数字、会话 id、模型名、时间；没有会话文字，没有绝对路径）存在
  `<hub>/ccx/codex-zst-usage/`。第一次读很多文件会慢，并在 stderr 说一声；这个文件夹随时可以删。
- `ccx report` 和 `ccx stats --summary` 还会算最近一次 trial，要一直读到其中最早那次委派运行开始的时间，所以第一次读的
  范围可能超出 `--days`。15 分钟的总时限按每次解码调用算，合计通常最多约两倍，个别情况更多。
- 关闭办法（实验性）：`CCX_ZSTD_DECODER=none`（见 [advanced](advanced.zh.md)）。没有解码器或开了这个开关时，这几条
  命令读到的和以前一样。Node 太旧、没有 zstd 时按没有解码器算；但这几条命令每次仍要起它一次才知道。以前用能用的解码器读过、缓存还在的文件这时
  照旧算进去，所以它和 `CCX_ZSTD_DECODER=none`（完全不读缓存）并不完全一样。
- 没能完整读完的文件（损坏、被截断、超过上限、超时、没有解码器）记在 `codex_compressed_unread` 里；被截断的文件已读到
  的部分照用。`ccx trial report` 还把主导会话没读全的那次委派运行列在 `unmeasured` 里（那个文件同时也算进 `codex_compressed_unread`）。
- 没压缩的会话文件，如果用量的写法这个版本的 ccx 不认识（比如新版 Codex 给字段改了名，#1564），上面这几个报告把它记在
  `codex_format_unread` 里：读得懂的部分照用，其余说明缺了，不当成 0。运行的用量读不懂时，这次运行的费用记为未知。
  如果只是这次运行自己开的子智能体读不懂，这次尝试保留已知部分、标 `usage_partial`，花费上限按已知部分算；运行记录里的
  `subagents_unread` 和运行中 stderr 的一行会说明哪个花费上限都没算进这些会话。
- Claude 会话文件里有一行坏了、嵌套太深，或写法这个版本的 ccx 不认识时，只少算那一行说的那一轮，不再丢掉整个文件或 Claude 的
  全部用量（#1026）。`ccx report`、`ccx stats --summary`、`ccx lead` 和 `ccx trial report` 用 `claude_format_unread` 说明所问时间内有几个
  文件里有这样的用量行；`ccx trial report` 把由这样的对话主导的运行列在 `unmeasured` 里，`ccx ab done` 和接力把其中 Claude 的用量记为未知。
  `ccx lead --breakdown`、`--suggest`、`--cache` 跳过这样的行并写明有几行（`unreadable_lines`）。没写完的最后一行不算：可能正在写。
  断得太早、看不出是一条回答的行也不算。Codex 文件里坏掉的用量行目前还不会说明：后面还有累计总数时会补回来，它是最后一条时就少算了。

下面这些输出会说有几个压缩文件没有完整读到（`codex_compressed_unread`）：

- `ccx report`（看板页另有一行）、`ccx stats --summary`、`ccx lead`：数报表时间窗口内改过的文件。按文件数：账本里
  记着的 ccx 运行不算。没有解码器时可能包括运行自己开出的子会话，而它们的用量已经记在那次运行里。
- `ccx trial report`：数每个委派运行开始以来（一直到现在）改过的文件（同一个文件落在几个运行的窗口里只算一次），只数
  Codex 主导的运行（Claude 主导的运行不读 Codex 文件）。只在数量大于 0 时才有这个字段，`--markdown` 才多一行。
- `ccx send --to codex --list`：数最近 48 小时改过的文件，包括无头的 `codex_exec` 运行。
- `ccx handoff --from-transcript codex` 和 `ccx fresh`（交接正文或“找不到会话文件”的报错里另有一句）：只数比选中那个
  会话新的文件（一个都没选中时数全部；给了 `--session` 时只数名字里带这个 ID 的）。有解码器时，它们现在可以选中压缩的
  会话（#904）：给了 `--session` 就选名字里带它的那个；否则在比最新明文会话还新的压缩文件里，最多看最新的 20 个，选第一行
  写着本文件夹的那个。解码器没法读完第一行就停，所以每个都整份解：每个文件最多 10 秒，一次交接的全部解压（挑会话和读它）
  共用 30 秒；一次交接里一个文件只解一次，结果只放在内存里，交接结束就清掉（读失败的结果从不留）。没看到的、读不了的都
  计数。坏了的行、写法这个版本的 ccx 不认识的行会跳过，Claude 的文件也一样，交接里写明有几行（`ccx peek` 也是，但还没写完的最后一行不算，#1026）。交接按读得到的部分写，在靠前的位置用「Not read in full」一节说明，旁边一行写明文件是 zstd 压缩的（按一页截断时
  不会被截掉）。找到了文件却一点都没读到时，报错写明是哪个文件、为什么（时间到了、文件坏了、太大）、下一步怎么办（先在
  别处解压一份）；退出码和以前一样。压缩文件交接后不给笔记建议。会话开始的钩子和其他找会话的地方不解码。

**归档的 Codex 会话（#961）。** Codex 归档一个对话时把它移到 `<CODEX_HOME>/archived_sessions/`。上面这些命令（以及读配额、
`ccx setup` 的扫描、按会话 ID 数请求）现在除了 `sessions/` 也看这里，都经过同一个找文件的函数（`usage.codex_rollouts`）：
同一个会话名只取一个文件，`sessions/` 优先于 `archived_sessions/`；明文和压缩各一份时取后改的那份（两者时间相差
2 秒以内算一样，取明文；明文的时间读不到时取压缩的，读得了就读，读不了就计入没读到）。ccx 自己运行的会话照旧按账本排除。
因此可能变大的数字：`ccx report`、`ccx stats --summary`、`ccx lead` 列表和 `ccx trial report`（窗口里有归档会话时，主导和
内置子智能体的 token、AE$、配额读数）。`ccx stats --summary` 和 `ccx lead` 列表多一个 `codex_unread_note`，用一句话说明
有几个文件没读到、所以 Codex 的数字偏少。会话开始的钩子和 `ccx send --to codex --list` 仍只看 `sessions/`。

其余读 Codex 会话文件的地方都不解码，照旧跳过压缩文件且不提示，例如钩子（`ccx turn`、`ccx mem delta`、
`ccx lead --hint`）、`ccx route --lead`、`ccx ab done`（主导用量）、relay 记账、`ccx verify` 对内置子智能体工作的
判定、`ccx lead --breakdown` / `--cache` / `--suggest`、`ccx mem suggest`、`ccx skills stats`、额度读数、`ccx say`
推送时找 Codex 会话、`ccx setup` 看最近的会话、给中途死掉的运行补记用量，以及 `ccx ui`。普通 `ccx stats` 读的是 ccx
自己的账本，不受影响。

### 一次运行的花费数字从哪来（#759）

每次尝试记两个数，它们不是一回事：

- `ae_usd` 是 **ccx 自己的估算**，按价格表（`skills/task-routing/data/priors.toml`）：新输入、缓存写入（5 分钟档
  输入价 1.25 倍、1 小时档 2 倍）、缓存读取、输出 token 乘以模型单价。`recap` 里的 `cost=~$...`、`--max-usd`、
  `ccx report`、`ccx stats` 都用它，这样各家用同一把尺子。
- `cost_usd` 是 **CLI 自己报的金额**（Claude 最后一个 `result` 事件里的 `total_cost_usd`；一条流里有多个
  `result` 时取最后一个）。Codex 和 DeepSeek 不输出美元金额，所以这一项为空，只有估算。走自定义 provider 的运行
  也为空，因为 CLI 会按它自家厂商的价格表计价。续用 Claude 会话时它是本次尝试自己的部分，不是会话累计（见下）。

**续用 Claude 会话（#817）。** `--resume` 之后（运行内的重试或升档、`ccx resume`、自动续用、`--seat`、`ccx task`
队列的步骤），CLI 报的 `modelUsage` 和 `total_cost_usd` 是**整个会话**的累计，把每次尝试的数字都当成本次，会在每一环
重复加上会话更早的部分（累计输出 1,145 / 1,823 / 2,594 的三连续用，曾记成 5,562；一条真实链是 CLI 最后累计的 2.1
到 2.5 倍）。现在尝试开始前，ccx 先从会话 transcript（`<CLAUDE_CONFIG_DIR>/projects/<文件夹>/<会话>.jsonl`，先按
工作目录找，找不到再按会话 id 在所有项目文件夹里找）读最后一行 `cost-state`，尝试结束后用 CLI 的累计减去它：
`usage`、`cost_usd`，以及由它们得出的 `ae_usd`、`--max-usd`、回执、账本、`ccx stats` / `ccx report` 和路由学习，
都只看本次尝试。凡是上一次累计没有把握，数字就**保持 CLI 报的原样**（即改动之前的行为，会话累计）：

- 找不到会话文件或 `cost-state` 行、读不开（含 Windows 路径太长打不开）、行被截断或损坏、格式变了（`cost-state`
  是 Claude Code 自己的内部记录，不是文档化接口；在 Claude Code 2.1.309 和 2.1.316 上，三条链共 8 次尝试里与 CLI 的
  结果 8/8 一致）；
- CLI 报告里任一 token 数或金额**小于**上一次累计（不是同一会话的累计）：不会压成 0，整个差值作废；
- CLI 的报告里没有 `modelUsage`（这时它的 `usage` 可能只是一轮，用会话累计去减会偏低），或报告的累计小于上一次累计
  加上报告自己的最后一次请求（逐项比较）；
- 这次是 `--fork`（复制出的会话怎么计数不清楚），或 CLI 回的会话 id 与续用的不同。

只有 `--fork` 不减。其他续用 Claude 会话的路径都用同样的方式减，因为它们续用的是同一个会话文件：修复轮、merge 修复、
`discuss` 第二轮，以及跑过内置子 agent 的会话（子 agent 的用量同时在 `modelUsage` 和 `cost-state` 里）。这些路径
**没有在真实运行上核过**；机制相同，上面的护栏对它们同样适用。同样没验证：同一个会话 id 在两个项目文件夹里各有一份
文件（先取工作目录下那份）、Windows 路径太长打不开（数字保持 CLI 报的原样），以及 2.1.309 和 2.1.316 以外的 Claude
Code 版本。同一会话被别的进程（比如交互式 `claude --resume`）同时续用不处理：累计只在 CLI 启动前读一次，中间别处花
的会算进本次。本改动之前写入的账本行不回写，旧行里续用过的尝试仍是会话累计。读不到上一次累计时，数字就是会话累计，
且没有标记说明这一点。

上限和账本用估算，因为估算对每一家都有、对 CLI 没跑完的运行也有（被杀掉的运行没有 `result` 事件），路由和
`--max-usd` 也需要跨厂商的同一把尺子。CLI 的数字是厂商自己的统计，保存在 `cost_usd`。CLI 报了金额、且显示出来
与估算不同时，`recap` 在估算后面附上它，例如 `cost=~$0.10 (cli $0.52)`；显示相同或 CLI 没报金额就不附。（修复轮
之后整条链的总数没有对应的 CLI 合计，也不附。）

当初差五倍的原因（#759）：Claude Haiku 5.5 按每次请求的提示长度计价；一次请求的提示（新输入 + 缓存写入 + 缓存
读取）超过 100,000 token，每一项都贵 5 倍（每百万 token：输入 $0.50、5 分钟写入 $0.625、1 小时写入 $1.00、读取
$0.05、输出 $2.50；价格页核对日期 2026-12-01）。`--mcp` 会把几百个 MCP 工具定义整份载入，一次请求就写入约 49 万
token：按旧的统一价算 490,000 x $0.20 = $0.098，按长提示档算 490,000 x $1.00 = $0.49（CLI 报约 $0.52）。那次运行确切的 token 搭配不知道；只要每个请求都超过 10 万 token，长提示档就正好是统一价的 5 倍，
与搭配无关。现在估算
按本次对话每个请求自己的提示长度分别计价（`learn.price_usd(requests=)`；`[prices.haiku] long_prompt_tokens /
long_prompt_mult`）。运行内部子智能体的请求没有逐条记录，仍按统一价算，所以带长提示帮手的运行估算仍可能偏低，
上面那句提示会指出来。表里没有这种分档的其他模型和厂商，计价和以前完全一样。

逐请求数据从哪读（#811）。stream-json 的 stdout 里每条 assistant 消息的输入各项是对的，但 `output_tokens` 是消息
开始时写的占位值（三条 Haiku 流里，流中输出是 264 / 309 / 364，`modelUsage` 是 65,852 / 54,227 / 66,769），所以长
请求的输出加价几乎全漏了，估算偏低（第一条约 17%；有请求超过 10 万 token 的 Haiku 运行里中位数约 23%，这是假设
输出平均分给各请求的估计）。transcript 里的行是最终值（906 份会话、59,338 条消息：同一消息 id 从没出现两个不同的
输出；78 次单次尝试的运行与 `modelUsage` 逐字一致），所以每次尝试一结束，ccx 就从会话 transcript 读这次尝试的请求，
只取时间戳不早于该次尝试开始的行（`reqstats.attempt_lines`，与 #813 同一个窗口，续用会话时以前的请求不算进来），
长请求按真实输出加价。transcript 的请求按消息 id 与 stream 的合并：两边都有的取 transcript 的，只在 stream 里有的
（transcript 最后一行还没写进去）保留 stream 的，这样不会丢掉任何请求和它的输入加价，估算不会比这次改动之前更低。读取发生在 `sessions.archive=after_run` 移走文件之前。另有一道检查：窗口里主对话各请求的
用量之和，每一项都不能超过本次尝试自己的总数（`modelUsage`，或它减去上一次累计的差值，#817）；超过了说明两边口径
对不上，就改用 stream 里的请求，与这次改动之前完全一样。检查通过时，加价不会超过本次总数统一价的 4 倍，估算仍在
「统一价」与「每个请求都按长档」之间。只有带有超过 10 万 token 请求的 Haiku 5.5 尝试会变，而且只会变大。不变的有：
没有 transcript 可读（`ephemeral` 运行如 `ccx ask`、独立审查、配额探测，它们带 `--no-session-persistence`；文件
不存在、读不开或窗口里没有行；Windows 路径太长、普通 `open` 打不开的，现在经 `usage._scan_path` 打开）、走 provider
的运行、Codex 和 DeepSeek、其他 Claude 模型，以及 10 万 token 以下的 Haiku 请求。仍有的限制：内置子 agent 的请求不
逐条加价（它们在别的文件里，按统一价算；Haiku 请求全是子 agent 的运行，如上面那三条流，不会因这次改动而变，#814）；
被截停（`over_budget`、超时、`ccx stop`、中途额度用完）或中途消失的尝试，用量只从 transcript 和它自己的子智能体的文件读回，不用 stream 的占位值（#1734）；
没有 transcript（ephemeral 运行、审查、`ccx ask`）时花费记「未知」，不记 0：这次尝试保留输出流里确定的部分（输入和
缓存数；输出记 0）作为已知下限，标 `usage_partial`；没有会话文件的 Codex 没有下限（自己的子智能体用量读不懂的 Codex 尝试也这样标，#1564）。花费上限（`--max-usd`、队列预算）
按这个已知下限算，不会因为花费未知就停下；回执里的 `max_usd_unpriced` 写明上限只按已知部分算。CLI 自己说明了原因
的失败（例如当场 API 400）照旧算没花钱（#818、#1214；账本行用 `ae_unknown` 记这类尝试数；`ccx stats` 的
`cost_unknown_runs` 是整本账里有花费未知的运行数，`--summary` 的 `runs_cost_unknown` 是 `--days` 范围内的同一计数）；用量没读到的尝试
（CLI 新版把字段改了名、被杀掉又没有 transcript 等）不会显示成 0 个 token 或 $0（#1564）：回执的 `tokens` 是 `null`（或已知部分），旁边有 `usage_unread`，
`recap` 写 `cost=unknown` 或 `cost=~$0.0026 + unknown`；`ccx stats` 不把它算进平均数，另记在 `usage_unread_runs`；花费未知的运行，`ccx report` 不拿它估省了多少，`ccx trial` 不拿它比；网页写「用量没读到」；进程被硬杀时 transcript 最后几行是否已写盘无法验证（没写盘的那条消息就漏算）；核对过的 Claude Code
版本是 2.1.308 到 2.1.316；长 Haiku 请求的真实输出没有对着留存的 transcript 核过（没留下）。

哪些路径按请求分档计价（#794）：正常结束的运行的各次尝试（包括在 ccx 进程还活着时被停掉的）、ccx 进程已经没了、
由 `stats`/sweep 或 `ccx stop` 收尾的运行（从会话 transcript 读回用量），以及 `ccx report`/`stats` 里的 lead 和内置子
agent 事件（每个事件就是一次请求）。`[subagents] max_usd` 花费监视也按每个内置帮手请求自己的提示长度计价（#814：提示超过 10 万 token 的 Haiku
帮手请求按长档算，截停时机不再偏晚），并且只算时间戳不早于本次尝试开始的帮手请求（#819：续用会话时，前几次尝试的帮手不再被算进来；
没有可用时间戳的行照旧保留，同 #813；同一条消息写了几行只算一次，取最后一行的输出）。没设 `max_usd` 时监视按默认 2 美元上限运行，所以同样适用。`ccx verify --builtin --agent-id`、`ccx ab done` 记的 selfrun 行、`ccx trial`、
`ccx lead`（每种用法）、token 页上帮手的花费、`ccx route` 的「自己做」估价、`ccx report` 的「低一档模型」也都按请求计价。
仍按统一价的，是因为拿不到逐请求用量：`ccx discuss` 预计一轮要花多少（`discuss.py`）、方案里每一档的花费估算（`plan.py`）、
`report.py` 里的节省（把子 agent 干的活按 lead 的价算）。配额探测只是一次远低于 10 万 token 的小请求，不需要分档。这些都不改变通过/不通过的
判定，只影响美元数字；#794 之前写入的账本行不回写。自 #813 起，补记被杀运行只算被杀的那一次尝试：读会话 transcript 里时间戳
不早于该次尝试开始时间（`current.t0`，本机 `time.time()` 秒）的行，续用同一会话时以前的请求不再算进来（时间戳缺失或
读不懂的行保留；没有 transcript、或窗口里没有行时没有用量）。仍有的限制：进程被硬杀时 transcript 最后几行
是否已写盘无法验证；`ephemeral` 运行没有 transcript；`sessions.archive=after_run` 在运行定稿后会把 transcript 移走，
所以只有被杀后立即补记才读得到。评测口径的 lead 成本
（`scripts/eval/p4_long_session.py` 的 `LeadCost`，#791）用的是 CLI 自报的 `total_cost_usd`，不经过 `price_usd`，
已含分档，不受影响；`ccx lead --breakdown` 里开工内容的各部分，按第一次请求的总长度算价。

`--mcp` 会把本机的 MCP 工具定义放进每次请求（#759 那次载入了约 351 个）。装了很多 MCP 服务器的机器上，一次请求
可能长达几十万 token，每次运行的花费都会明显上升；需要时清空 `tools_write`、用 `--new`，或换更窄的 MCP 配置。

### 交接计时（#392）

为了能量出交接开销，run.json 和账本还记几个时间。时刻用墙钟，UTC ISO 8601；耗时用单调钟算，改系统时间不影响。
每次尝试记 `started_at`（CLI 进程启动）、`first_event_at`（收到 stdout 第一行）和 `startup_seconds`（两者之差；
没收到任何一行时为 `null`）。第一行通常是 CLI 自己的启动事件（Claude 的 `system` init、Codex 的
`thread.started`），所以 `startup_seconds` 量的是进程启动，不含第一次模型请求的延迟；先打出的非 JSON 警告行
也算第一个事件。每次尝试上的每条检查记 `check_started_at` 和 `check_seconds`，通过的也记（以前只有
失败的检查有 `check_seconds`）。记下的审查加 `started_at`、`ended_at`、`seconds` 和 `background`（是否和检查
同时跑）。账本行把它们汇总成 `startup_seconds`、`check_seconds`，在 `check_timing` 里列出每条检查，并带上
`review_timing`。`scripts/eval/handover_overhead.py` 用这些算启动和检查/审查的墙钟；之前写的行没有这些字段，
仍标 `Unknown`。回执（一行和完整结果）不变，不改任何默认。

### 只读运行之后文件变了

只读运行（`--mode read`）靠各家命令行自己的设置拦着不让写，而不是每一家都保证得了。所以 ccx 自己也看一眼（#1228）：
命令行启动前和结束后各看一次，比较 git 知道的文件（已跟踪的，和未跟踪但没被忽略的）的大小和时间，以及 HEAD 在哪个提交。
有变化时，回执最后一行写 `N files were written or removed (…) while this read-only run worked: by it, or by someone else here`
（这次只读运行期间有 N 个文件被写过或删掉：是它干的，或是这里的别人干的），回执和 `run.json` 里的 `changed_meanwhile`
最多列八个名字。这只是提醒：你或别的会话可能正好在同一个文件夹里干活，ccx 分不出是谁，所以什么都不撤回，`ok` 也不变。
仓库自己的 git 设置和钩子（不含分支条目的 `.git/config`、
`config.worktree`、`info/attributes`、`info/exclude`、`hooks/`）也在内。改了钩子，或改了会让 git 启动程序的设置，就不只是提醒：和能改文件的运行一样，运行停在那里，等本人看过（见「安全边界」里 `.git/config` 那条）；普通设置、`info/attributes` 和 `info/exclude` 仍然只是提醒。
运行因此停下时，只再看一遍开始时已有的文件，那一行会写明没有看新文件和 HEAD（`known_only`）。
内容没变、只是重新保存过的文件也算写过；只是加进暂存区、提交了、或刚被忽略的不算。ccx 自己跑的检查在这之后，它写的不算进来。
看不到的有：`.gitignore` 忽略的文件、子模块或里面另一个仓库的文件、`.ccx/`、大小和时间都没变的改动或移进来的文件、放在被 git 忽略的 `core.hooksPath` 文件夹里的钩子、仓库外面的东西、不是 git 仓库的文件夹、ccx 自己发起的审查。
git 20 秒内没有回答时，什么也不说。

### 换厂商接手后，谁能独立审查？（#1475）

普通审查、确认审查和测试审查都会避开参与编写这份补丁的厂商。每次尝试会在 `run.json` 里记录当时配置的
`vendor`，以后改了代理别名指向的厂商，也不会改写过去的记录。续跑或自动返修时，如果无法确定全部参与厂商，
只读审查仍可进行，结果标为 `independent: false`。测试审查会返回 `unknown`，不启动审查者。
如果早期运行记录丢失或不完整，仍会根据已保存的作者信息，从独立审查候选中排除已知的参与厂商。
中断时若同一次尝试记录了两个不同的厂商，ccx 会保留双方。若代理名缺失，仍会排除已记录的厂商。
这两种情况都会标记作者记录不完整。
如果只读审查回退到作者所属厂商，同时作者记录又不完整，回执和合并预览都会写明这两个原因。
只读审查以最终采纳的答复为准，无法确认答复者时不算独立。如果实际答复者与请求的代理不同，`run.json` 和
完整结果中的 `by` 会写实际答复者，`requested_by` 保留原请求的 `代理:模型:推理强度`。实际答复者缺少的模型或
推理强度写为 `unknown`。采纳确认审查的结论后，`by` 也随之更新。测试审查会在 `reviewer_calls` 中分别记录
每次实际答复的助手、模型和推理强度。如果记录把成功答复归给失败的尝试，ccx 就无法确认答复者身份。
如果部分测试作者身份不明，另有作者和实现方来自同一厂商，ccx 会同时列出两个原因。
执行生成的测试前，ccx 会核对最终答复者和参与编写测试的所有厂商。
只要有用量或其他运行证据，即使缺少启动时间，这次尝试也仍可能是作者。
如果无法确认测试作者与实现方相互独立，测试审查会停止并返回 `unknown`。

交接时能确认没有留下改动的厂商仍可审查。审查后的返修轮例外：最后作答的那一家算作者，
哪怕它只是反驳审查意见、没有改文件。若能确认工作树已回到审查基线，后续续跑和返修只追溯此后参与的厂商。
查看差异和撤销仍使用原来的基线。原先就有的未跟踪文件最多只记了哈希，即使修改时间相同，也要保留可能改写过它的厂商。
Git 可能漏报带有 `assume-unchanged` 或 `skip-worktree` 标记的文件改动。交接时，审查范围内只要有这类标记，
就无法确认作者没有留下改动。暂存内容与当前提交和磁盘文件都不同时也一样。例如，新文件暂存后又从磁盘移除
（`AD`），下一位作者仍可从暂存区恢复它。如果这次尝试期间 HEAD 指向的提交变了，或快照缺少起始提交，
前后磁盘文件相同也无法证明没有留下改动。续跑时，即使快照齐全，也无法据此判断旧版是否核对过文件内容。
对已启动的尝试，只有 `contribution_check` 记下了内容核对依据，ccx 才采信 `contributed: false`。
对比交接前后的完整文件树只能排除这一次尝试。要停止追溯更早的运行，还要有完整的基线和对应的重置核对记录
`writer_base_reset_check`。确认未启动的尝试仍不算作者。

文件改写后，如果大小相同、修改时间也被还原，Git 可能报告文件没有变化。跨厂商交接时，ccx 会先用全新的
临时索引，核对磁盘内容是否与审查基线或交接快照一致，再决定能否排除作者。第一层本地子模块也要核对。
如果无法读取或检查超时，就保留可能的作者。只有一家厂商参与时，跳过这些额外检查。

子模块里有被忽略的文件时，父仓库仍可能显示干净。交接时，即使 `core.worktree` 指向别处，ccx 也会按父仓库
记录的路径检查第一层本地子模块。如果子模块有隐藏改动或被忽略的文件、尚未初始化、路径经过链接、Git 目录
无法确认，或含有更深一层的子模块，就保留可能的作者。每次检查文件覆盖范围时，所有 Git 命令共用 10 秒。
基线比较的每条 Git 命令各有 10 秒，生成完整工作树快照和复核内容各有 10 秒。子模块复核用的是文件覆盖范围
检查的时间。因此整个交接可能超过 10 秒。
作者追溯只用模拟 CLI 验证过。

## 分级（`config/tiers.toml`，可在 `hub/ccx/tiers.toml` 覆盖）

固定分级是后备方案；带打分参数时由 task-routing 按成功率和每次成功的花费来选，并且会根据实际结果自动校准（只用带难度、结果明确或已检查的运行，见“它怎么工作”第 6 步）。

`[routing] require_ready = true` 默认把明确未登录或未安装的 CLI 降序，再沿用原配额与成本排序；
设为 `false` 不做就绪排序。带难度参数的路由、关键词 `run` 和角色 `other` 使用此优先级。
显式 `--to X` 保持指定目标，并只刷新 X。`quota_routing.why` 写明缺失证据，例如
`codex: installed, not logged in`。没有登录文件且没有有效 doctor 结果时，就绪信息的 `state: "unknown"`
表示 Unknown，why 写 `no login file found; keychain or env login possible`。
Unknown 不降序，角色 `other` 仍照常跨厂家审查。一般路由中，所有登录结果均为否定时仍保留原回退顺序，
说明 `no login evidence for X, trying anyway`；配额规则仍适用。显式 CLI/模型选择仍保留。
路由新增的就绪信息只输出 `state`（`ready`、`unknown`、`not_logged_in`、`broken`）和 `why`，不输出缓存时间戳、
文件路径或探针元数据。已有配额字段和决策保持 main 的实时投影与过期判断；读数未变不代表不同时刻的配额数值相同。
角色 `other` 中，可用审查厂商均被 doctor 明确判为未登录时，使用已有的同厂家不同模型回退，
`why` 写明 `reviewer vendor claude: no login evidence → same-vendor other model`（替换为实际厂商）。
如果回退换了厂家，原角色中属于另一厂家的模型（如 `other:haiku:auto` 回退到 Codex）改用回退厂家的
tier 表模型，why 写明实际模型和对应 tier。
就绪检查只看文件是否存在：`CODEX_HOME/auth.json`、`CLAUDE_CONFIG_DIR/.credentials.json`、
`~/.gemini/oauth_creds.json`（实验性适配器）。DSH 只检查 `DEEPSEEK_API_KEY` 是否已设置，
其适配器没有已知的登录状态命令或凭据文件信号。
`ccx doctor` 已执行的登录检查也可提供带时间的布尔缓存，覆盖系统钥匙串登录；路由不读取凭据内容，
不执行登录请求。快照写在 `<hub>/ccx/agent-readiness.json`；只有 doctor 结果与规范化的工具 home 关联、
按 `quota.auto_refresh_min` 复用（0/false 时不复用）。文件存在性每次重新检查；文件 mtime 晚于 doctor
结果时立即使缓存失效，包括否定缓存。没有登录文件的工具（Antigravity），「没登录」最多算 5 分钟，之后又是不明。doctor 超时或启动异常记 Unknown，不缓存成未登录。
文件存在不保证令牌仍有效；provider 原密钥和预算门槛保留。

| 级 | 任务 | Codex | Claude Code | Gemini CLI（实验性） |
|---|---|---|---|---|
| T0 | 两三步就做完 | 不派 | 不派 | 不派 |
| T1 | 机械活 | gpt-6-luna · low | haiku · low（不加载 MCP） | flash-lite |
| T2 | 常规开发 | gpt-6.1-sol · medium | sonnet · medium | flash |
| T3 | 困难 | gpt-6.1-sol · high | opus · high | pro |
| T4 | 关键/研究级 | gpt-6-astra · xhigh | opus · max | pro |

Gemini 用的是 CLI 的别名，新型号出来不用改配置；Gemini CLI 没有推理强度参数。

**换新模型不用更新 ccx（实验性）。** `ccx models` 列出每个工具各级现在用哪个模型。
`ccx models use gpt-7-sol --for gpt-6.1-sol`：凡是用来启动模型的表里写着旧模型的，都改跑新的：上面的分级（你自己的
tiers.toml 也算）、按难度选模型用的那张表、`[review] by` 和 `also`、各 provider 的模型。`ccx models back` 退回上一次改动，再执行
一次就再退一步；`--agent codex` 只管这一个工具。这个选择单独存在 `<hub>/ccx/models.json`，和程序分开；没有这个文件时一切照旧。
- 新模型先按被它换掉的那个的能力估计起步，没有任何学到的结果。旧模型学到的东西留着，退回后继续算数。
- 价格先看 ccx 自己的表；没有就看你自己写的价格（`deepseek` 这类 provider 写在 `[providers.<名字>] prices`，`dsh` 写在
  `[pay_per_token.dsh] prices`，别的工具没有），再看 task-routing 本来就存着的公开价目（models.dev，每次刷新都会重新查）。
  都没有之前，它的花费显示为未知，只有两处先按旧模型的价估：选模型，和子 agent 自己再派 agent 时的花费上限。按 token
  付费的工具会拒绝运行它，按难度选时仍用旧的。Claude 的全名（`claude-opus-5-5`）在那之前按它的别名计价，和以前一样。
- 新模型用不了时（Codex 自己的清单里没有，或账号被拒绝过），按难度选和换模型都会退回旧的那个（`dsh` 没有自己的能力档，
  不会退回，看到的是它自己的报错）。
- 换上后有没有变差，从你判过对错的运行里看：换上以来「没有一次做对」的件数，和旧模型在换之前 90 天的比，同类的活、同样的强度
  才放在一起比。新的每判满 10 件，`ccx verify` 看一次，只看一次；旧的至少要有 20 件，最近 12 小时还没判的先等着；一样好的模型
  碰巧差这么多的机会不到 5% 才提醒（`model_note`，之后错的比例更高了才再说）。超过 12 小时还没判的，先照开新会话时的做法记成
  「大概做对了」（项目里别的运行也一起）。`ccx models` 显示最近一次看的结果和怎么退回；ccx 不会自己退回。新模型做的活都算，换之前表里就归它做的也算。下面是按只有一类活算出来的，不是实测：只凭运气，一样好的模型在
  200 件以内被说成变差的，旧的有 40 件时最多约一成，有几百件时约 15%；
  错的比例从 10% 变成 30% 的，60 件以内大约抓得到六成（旧的 20 件）到八成（旧的 40 件）。
- 你自己点名的模型（`--model`、角色）照点名的跑。设了 `security.allowed_models` 的，只有名单里的模型能换上，名单只有你能加；
  ccx 派出去的 AI 不能执行 `ccx models use` 和 `ccx models back`；你用来主导的 AI 执行了，下次开工会告诉你。
- 不跟着换的：`[lead]` 和 `[lead_by_task]`（你自己的对话用什么模型），以及 task-split 里每个模型的时长估计
  （`ccx plan size --rung` 不认识新模型）；还有你自己点名写了模型的 `[review] tests_model` 和 preset 里的各步。
- `opus`、`sonnet`、`haiku` 一直指 Claude Code 里最新的那个。想固定在某一版：`ccx models use claude-opus-5-5 --for opus`。

**发现新型号（实验性）。** `ccx models --check` 去问官方工具自己的程序，你的账号有哪些型号：Codex（`codex app-server` 的
model/list）和 Antigravity 1.6.1 起（`agy models`）。不调模型。之后 `ccx models` 在每个工具下面，把以前的型号表里没有的
（或当时还隐藏的）列为「to try」（待试），留 30 天，再列出其余 ccx 没在用的。找到的型号不会自己上岗：用 `--model` 试，或让它和
旧型号各做五道固定的小题（[bench/try_model.py](../bench/README.zh.md#新型号值不值得换实验性)），再用 `ccx models use` 换上。
- `ccx config set routing.find_models on`：每天第一次开会话时在后台问一次（会话不等它），下一次开会话时说一声有新型号，只说一次
  （开了 `lead.slim_context` 时不说，自己看 `ccx models`）。
  出厂是关的。
- 第一次问到的那张表是起点，里面的不算新。不能确定已登录的工具不问。Claude Code 和 Gemini CLI 没有这种表；`opus`、`sonnet`、
  `haiku` 和 `pro`、`flash` 自己就跟着最新的走。
- `ccx agents --now --refresh` 也会问型号表，一天一次。问到的表最多算 8 天：配置的型号一个都不在表里、也没在这里跑成功过的工具，
  在 `ccx agents --now` 里是 `unknown`，接手时排得靠后。
- 问到的表存在 `<hub>/ccx/agents-asked.jsonl`。Codex 的回答格式是照它公开的源码写的，用假程序测过，还没在真账号上跑过。

DeepSeek Harness（`--to dsh`）：T1–T3 用 deepseek-flash 的 low / high / max，T4 用 deepseek-v4-pro · max。

**按 token 付费的智能体**（`[providers.*]` 里的各家、`dsh` 和按量付费的模块）花的是真钱，所以每家都有 `daily_usd` 上限（默认 $1，你自己加的那家没写也是；只能写 0 到 10000，写成别的，那一家就不开工；`paid_daily_usd` 写错，按量付费的都不开工。ccx 和 `ccx doctor` 会说是哪一项写错了）。写在 `[providers.*]` 里的都按付费算，用登录账号的、用你自己服务器的也一样：型号要有价格（`prices."<型号>"`，免费的写 0），想多花就写 `daily_usd`。用同一把密钥的算一个账号：`deepseek`、`deepseek-codex`、`dsh` 一天合起来最多花一份 `daily_usd`（数写得不一样时，各自到自己那个数停）。是不是同一个账号，看密钥的变量名和它发往的地址，从不看密钥本身；要另外指定，就在那家的配置里写 `account = "名字"`，`ccx agents` 的 `daily_usd_shared_with` 会列出和谁合算。每件活开工前先占一份，这样几件同时跑也不会超：它自己写了 `--max-usd` 就占那么多，没写就最多占当天剩下的一半（MCP 连接、不带 `--retry` 的 `ccx q run --max-usd` 给每件活统一加的上限，不算它自己写的）。每个上限（`daily_usd` 和 `paid_daily_usd`）都留出四分之一给正在发的那次请求，因为它花多少要等它结束才知道：上限 2 美元，花到 1.5 就停下，也不再开新的。一次请求自己就超过这四分之一，或几件活同时都在发最后一次，还是可能超。问这类智能体一句（`ccx ask` 等一次性的）也会留下会话文件，ccx 要从那里读途中花了多少；`sessions.archive` 照常收走它。今天干过活的某次运行，记录一时读不到（被锁住或坏了），当天的钱就按占满算，按量付费的一件也不开工（坏了的到午夜为止），提示里会说是哪一次。占的那份用完，就在那次请求之后停下，改动留着，`ccx resume` 会重新占一份。没用完的在它结束时、或它的 ccx 进程没了时还回来。有一次的花费算不出来，或者 ccx 没了（或 `ccx stop --abandon`）而它派出去的 AI 还在干，它占的整份就算花掉了（模块按它的 `unknown_run_usd` 算），到当天午夜为止。下面几种途中停不住，所以那一次可能超过上限：只在结束时才报用量的（Gemini CLI、没写 `usage_log` 的模块，开工时会说明）；会话文件找不到、打不开，或里面的用量是 ccx 不认识的写法；ccx 没了而它还在干的。它结束时报了多少，就算多少；什么都没报、或它的 ccx 已经没了的，按它占的整份算，超出那份的部分不知道是多少，也没算进去。完全算不到的：在 ccx 外面用同一把密钥花的钱，以及另一个 hub 的 ccx（比如另一台电脑上的）花的钱。`[run] paid_daily_usd`（0 = 不设）再给它们全部定一个每天的总数，不管用的是哪把密钥；各账号自己的上限照样管。包月订阅不算在这里：`[run] max_usd` 管的是每件活的 token 按官方 API 价折算出来的数，不是你真付的钱。环境变量里没有密钥的 provider 不参与任何选择（`ccx agents` 里看 `ready`）。没有价格的模型会被拒绝运行，因为它花了多少算不出来，上限就守不住。它们不会被自动拿来在额度用完时接班，也不会自己被选为审查者；自动选模型出厂也不选它们；`ccx config set routing.auto_paid true` 之后只考虑经 Claude Code 的 DeepSeek（有标定和价格），其余几家标定之前要用 `--provider` / `--to` 指定。

`[run] max_usd` 只收普通的数字，0 是不限。写成别的（`"$5"`、`"5 USD"`、`[]`、`true`、`false`、空的引号、负数）就不开工，`ccx doctor` 和 `ccx config get run.max_usd` 会说原因。
只有自己带了 `--max-usd` 的新活（`ccx run`、`ccx way --preset`）还能开；队列和接着做的活要先把设置改对。某个文件里的 `[run]` 不是一张表、后面的文件又没写 `max_usd` 时也一样。
`[run] max_tokens` 对用它的两条命令（`ccx run`、`ccx resume`）也这样。AI 想把看不懂的那个数换成别的，和调高上限一样，要先问你。

每天的总上限写错时，`ccx config get run.paid_daily_usd` 会报错。`ccx config list` 仍会列出其他设置，在受影响的条目里用 `error` 说明原因。
`ccx agents --now` 会把受影响的工具标为不可用。如果 `settings.toml` 里的 `[run]` 写错了，先在原文件中修好这张表并写明需要的每天总上限。
在此之前，用 `ccx config set` 改这一组的选项会被拒绝，原文件保持不变。如果只有 `tiers.toml` 里的 `[run]` 写错了，可以修好原表，也可以明确设置 `run.paid_daily_usd`；只改同组的其他选项不会解除限制。
恢复付费和提高上限一样，需要本人确认。本机的总额没修好时，`ccx setup --restore` 会拒绝恢复备份。

**Antigravity CLI（`agy`，实验性）。** 只能当子智能体，不过你说一声，它[能用 ccx 往外派活](install.zh.md#give-work-out-from-antigravity)。用替身测过，也在 Linux 上用真的 `agy` 1.6.2 对着假模型跑过。用真账号在 Windows 上跑过旧接法的只读审查（#613），和几件可写的小活（派给它的和它接手的）；ACP 接法还没用真账号跑过。
也可以走 ACP 来接它，出厂是关的（[ACP 是什么、有什么不同、怎么打开](acp.zh.md)）。`agy` 由你自己安装和登录，然后
`ccx run "任务" --to antigravity` 就行：用账号里设的那个型号。`--model <型号名>`（从 `agy models` 里取）能另外指定；想固定用一个，就在自己的 tiers.toml 里给
`[tiers.T1]` 到 `[tiers.T4]` 加 `antigravity = { model = "<型号名>", effort = "default" }`。没加时 ccx 不会自己挑它
（`ccx way`、`ccx discuss`、`other` 角色、`ccx selftest`）；只加了 T1 一行时，它可能被请去审查、被 `ccx selftest` 跑到，还会接手 T1 的活（见下）。某一档填了它，原来那家没给结果就断掉或额度用完时，它也会接手这一档或更低的活，可写的也算（[在哪几家之间换](#配额感知)）；只想让它审查，就别把它写进 `defaults.crash_fallback`，`quota.routing` 也别关（`ccx config set defaults.crash_fallback false` 是突然断掉时一律不换）。点名一个价格表里没有评分的智能体（它，还有 `dsh`：它的型号按另一个名字评分）并给了难度（`--b`、量表参数或 `--minutes`）时，按难度在 `[cold_start]` 档位表里对应的那一档运行（不论 `routing.cold_start` 开没开都读这张表；界限是暂定值，见下），型号取 `[tiers]` 里给它配的；`route.unrated` 会写明原因。那一档它没配型号时，用离得最近、配了型号的一档；`security.allowed_models` 仍然限制型号（型号被挡的那一档跳过；都被挡就拒绝，退出码 3）。ccx 只找 `agy` 这个程序，从不用 `antigravity` 命令（可能是 IDE 的启动器）。
只读运行传 `--mode plan --sandbox`（plan 不保证只读；只读运行期间文件被写过，ccx 会说出来，见[下面](#只读运行之后文件变了)）。这个模式下 `agy` 会拒绝一切命令（连 `git status` 也算），用它自己的参数时还会不给答案就结束（1.6.1 上见到），
所以 ccx 会叫它只用读文件的工具：要跑命令才能做的任务请派给别的智能体。这些工具只能打开文件：`agy` 从 1.2.7 起默认不带搜索文字和列文件夹的工具，所以派只读任务时把要看的文件写出来；改动涉及大文件时，审查先交给 Claude：派可写的活时加 `--reviewer claude:sonnet:medium`，单独派一个只读的审查任务时用 `--to claude`。可写运行传 `--mode auto`：`accept-edits` 会拒绝一切命令（包括跑测试），
`--dangerously-skip-permissions` 是全部放行。`auto` 需要 CLI 的终端沙箱和个人账号，而且会改任务目录之外的其他 git 仓库；
想只让它改任务目录，设 `[permissions.antigravity] write = ["--mode", "accept-edits"]`。ccx 只看任务目录，
别处的改动它看不到、不审查、也撤销不了。可写运行什么都没改时，看运行目录里的 `stderr.<n>.log`：`auto` 用不了的警告会在那里。没获批准的工具调用会被拒绝，ccx 从不点同意，
所以可写任务请带 `--check`。用 API key（`GEMINI_API_KEY`）的话，要把这个变量名写进
`security.env_pass`。Antigravity 里的 AI 自己敲的 `ccx` 命令算 AI 敲的，和 Claude Code、Codex 里一样；它派出去的活，记录里写的是
`antigravity`（在 Linux 上用 `agy` 1.6.7 接假模型看到的；Windows、桌面版和 IDE 还没试过）。从 Antigravity 的命令里再开的别家工具，也会被认成 Antigravity，用 `CCX_LEAD` 点名就不会（`CCX_LEAD=claude`）。

## 实验性、已测不推荐

这些选项保留用于复现，但不推荐日常启用：已测候选没有过门槛，或公开证据不足（Unknown）。默认值不变，
下列实验行为仍须主动选择。这些是历史结果，不是对当前 main 的评测。
费用除来源另有说明外均为 API 等价美元；日期、pin 和限制见各行出处。
表中 Pass/Fail 仅用于有预登记门槛的项；无门槛的建议不记为 Fail。

| 开关 / 实验 | 测了什么 | 结果、数字与出处 |
|---|---|---|
| `ccx way --risk visible`（规划 → 实现 → 验收）；改用 `ccx run --review on` | 对比单个便宜模型，7 道说明清楚的中等任务 × 2 轮，2026-10-25，ccx 0.4.0 | **不推荐**（无预登记门槛）：做对 14/14 对 12/14，差别不显著；花费中位数 38.7 倍（$0.0916 对 $0.0024）。同一份报告的另一组实验（不是同一批运行上的直接对照）里，便宜模型加另一家最便宜的审查做对率一样，花费约是 `ccx way` 的 7%。[报告](research/2026-10-25-seven-cores-r2.zh.md) |
| B3：`[subagent] codex_memories = false` | 关闭 Codex memories 对比日常配置，2026-10-31 | **Unknown**：29 个有效配对，两边都做对 29/29；排除 1 对快照不一致的配对。prompt 总量比 1.082，未证明可靠节省。[报告](research/2026-10-31-b3-lean-switches.zh.md) · [预登记计划](research/2026-10-30-b3-lean-switches-plan.zh.md) |
| B3：`[subagent] clean = true` | 干净子智能体对比日常配置，2026-10-31 | **Fail**：30 对，做对 27/30，基线 30/30；输 3 对，最多允许 2 对。prompt 总量比 1.100。[报告](research/2026-10-31-b3-lean-switches.zh.md) · [预登记计划](research/2026-10-30-b3-lean-switches-plan.zh.md) |
| B3：`[subagent] codex_lean_tools = true` | 少给 Codex 工具对比日常配置，2026-10-31 | 按登记规则 **Fail**：30 对，做对 29/30，基线 30/30；事后解读未定（登记 50 对，只有 30 对干净）。prompt 总量比 0.882，未证明可靠节省。[报告](research/2026-10-31-b3-lean-switches.zh.md) · [预登记计划](research/2026-10-30-b3-lean-switches-plan.zh.md) |
| 修复轮复审聚焦：`[review] fix_rereview = "focus"` | 全量与聚焦复审回放，40 对，2026-10-28 | **Fail**（回放门槛没过）：配对中位仅省 2.4 秒，低于 10 秒门槛；保住 9/10 次救回。记录的 33 条 must 中 focus 漏 24 条、full 重跑漏 21 条；各只回放一次，分不出噪声。[决定及方法：2026-10-28 行](DECISIONS.md) |
| 主导选模型：`ccx2@auto` / `--lead-model auto`；`lead.model_by_task = true` | 按任务选主导模型对比固定模型，r6a | **Unknown**：每组 n=10、仅一轮，三组均做对 9/10；总费用 ccx2 $1.0126、ccx2@auto-medium $1.499、ccx2nc $0.9122；auto 比 ccx2 高约 48%，墙钟中位 187.2 秒。[原始汇总及配对对比](../bench/results/r5-dev-summary.json)；[数据说明](../bench/README.zh.md)未对 r6a 下公开结论，未找到预登记门槛。[2026-10-28 决定行](DECISIONS.md)及 [CHANGELOG](../CHANGELOG.md)说明：难度若来自参考答案改动档，只是理想上限（oracle），仅事先估时的任务可用于启用决定。它不同于正常的 `ccx route` 选择。 |
| 热车道：`ccx batch --lanes N` / `[lanes] default` | 2/3 车道对比十路并行和一次合做，2026-10-25 | **不推荐默认启用**（报告建议，无预登记门槛）：每组 2 轮，均做对 10/10。子智能体费用比十个新运行低约 40%，但为一次合做的 4–5 倍；墙钟 82–101 秒，并行 28–43 秒。仅一类任务的描述性结果，不是正式预登记 Pass/Fail 门槛。[报告](research/2026-10-25-warm-lanes.zh.md) |
| 测试型审查：`review.mode = "tests"` | 预登记第二轮（最后一轮），回放 pg3b 29 张收据（15 错、14 对），pin `b7f9463`；本行数字来自事后诊断报告 | **Fail**：确认抓错 0/15；即使把错题中 7 个 Unknown 都算抓到，也只有 7/15 = 46.7%，低于 50%。正确题中 5/14 为 Unknown。第一轮 **Unknown**：抓错 0/15、25/29 Unknown。[诊断报告](research/2026-11-05-p2-r2-diagnostics.zh.md)；[未变的预登记门槛及第一轮结果（预登记分支，仅中文）](https://github.com/SUPERD6/relayline/blob/prereg/optimize-20261104/docs/research/prereg/2026-11-04-p2-r2.zh.md) |

B3 每组只有 30 个干净配对（nomem 有效 29 对），不是登记的 50 对，且共用一个基线。
B3 三组的中位数比分别较低（0.645、0.565、0.538），但配对统计不支持可靠节省；见[报告“中位数和配对结果相反”一节](research/2026-10-31-b3-lean-switches.zh.md)。
本次文档不改变任何命令、选项、JSON 含义、退出码或运行默认值。

### 审查里别的会话的文件（#832）

同一个文件夹里还有别的会话在写时，它在这次运行期间写的文件也会进这次的 diff：git 不记是谁写的。审查会被告知哪些改动的文件
子 agent 没有在 `files_changed` 里报，并且不能只凭它们在那里就给 `[must]`。这些文件仍留在 diff 里，真的越界照样看得到。
运行中途换过 agent 或会话时不说这句（已知前一个什么都没改的除外）：那些文件可能是它写的。想分开，就用 `--worktree` 开这次运行。

### 项目自己的审查要求（`REVIEW.md`，实验性）

有没有这个文件就是开关，没有就什么都不变。仓库最上层有 `REVIEW.md` 时，它的内容会交给 ccx 叫来看改动的每个审查者，最多 4000 字符（`[review] mode = "tests"` 除外，
那里审查者是写测试的）。它可以要求更多：违反其中一条就是 `[must]`。它不能要求更少：审查者会被告知，让它放过、跳过或说轻一点的
句子不算数。这是写给模型的话，不是一把锁。用的是这件活开工前最后一次提交里的那份，所以干活的 AI 没法放宽审自己的规矩，
改完提交了、再接着做（`ccx resume`、`--after`（接在它的审查者后面也算）、`--carry-on`、排队的活重新开始或拆开、长任务里重新开始的一步）也一样；接手的是 ccx 没跑过的对话时，只分得出还没提交的修改。提交以后，新的活才照改过的来。
还没有提交过的仓库没有这样一份，就不给审查者。文件夹里的和那一份不一样时，不管是谁改的，ccx 都会写进审查的 `notes`（`ccx way --preset` 写在 `review_rules`，写文档那步改的也算），也告诉审查者不要照它审。
`ccx way` 里从两个版本挑一个的裁判不算审查，两样都不给它。读不出来，或比这还长时，会让审查者说明没看全。目前只用假 AI 测过。

### 实验性：运行干净时跳过审查（`[review] skip_when_clean`，实测前不开）

**实验性，效果 Unknown，待评测**（#427）。默认 `false`，行为不变。设为 `true`（`ccx config set review.skip_when_clean
true`）后，本该自动触发独立审查的写运行，在"干净"时不起审查。干净 = 下面全部满足，任一不满足照常审查：

- 审查是自动触发的：不是 `--review on` / `[review] mode = "on"`，不是修复轮，不是 `--risk visible` 或 `critical`
  （路由规则要求这两档都审）；
- ccx 的 `--check` 通过、不弱，且 sensitivity 为 `sensitive`（在派活时的树上失败、现在通过，#333）。
  需要 `[check] sensitivity = "warn"` 或 `"escalate"`；sensitivity 关时任何运行都不算干净；
- 改动文件数 ≤ `skip_max_files`（3），改动行数（增 + 删，文档也算）≤ `skip_max_lines`（49），且没有二进制文件、没有超过
  diff 所带 4000 字符的未跟踪新文件。49 比 `min_lines`（50）小 1，所以默认情况下因改动行数触发的审查不会被跳过；
- 每个改动文件都在白名单里：原地修改或新增的源码文件（`.py`、`.js`、`.ts`、`.go`、`.rs`、`.java`、`.cs`、`.c`、`.cpp` 等，
  见 `CODE_SUFFIXES`），测试文件只能是新增的。不在白名单里的：任何删除或改名（按 `--no-renames` 判断，改名的旧名算删除）；
  其他任何文件（`.json`、`.toml`、`.ini`、`.cfg`、`.yaml`、`.lock`、`.snap`、`Makefile`、`package.json` 等）；`conftest.py`、
  `noxfile.py`、`setup.py`；`testdata/`、`__snapshots__/` 下的文件；改动的既有测试文件（包括 `*.Tests/` 目录下的）。另外没改既有
  测试（`edited_tests` 为空），也没往既有测试里加行（加 skip / xfail 标记只有 + 行）；
- 验收不全是子智能体自己写的测试（`[escalate] on_self_checked = "off"` 时这条不查）；
- 子智能体没提 `open_questions`，报告了改动的文件且和实际改动对得上（没报告任何文件也不算干净），也没自己 commit：
  `--worktree` 运行看 `commit_state`，其他运行比较快照时的 HEAD 和现在的 HEAD。

跳过的审查记为 `review.verdict = "skipped"`，`review.skipped` 写为什么算干净，`review.reason` 写原本要审的原因；一行回执保留
`verdict` 和 `skipped`，recap 显示 `review=skipped`；`ccx ui` 用中性色显示"已跳过（干净）"并附原因。run.json 另存
`review_skip.unmet`（跳过时为空）供评测用；跳过的审查没有 `review_timing`，账本行写 `review_skipped: true`，和本来就不用审的运行
分得开。开关开且 sensitivity 开时，可能被跳过的自动审查改为等检查跑完再决定，不再与检查并行（`--review on`、修复轮、
`--risk visible` / `critical`、`[review] mode = "on"` 仍与检查并行）。省下多少、会漏掉什么，都还没测。

判断不了的：源码文件里的内联测试（Rust `#[cfg(test)]` 里加 `#[ignore]`、doctest）看起来就是普通源码改动；干净条件也挡不住对抗性的
源码或新测试改动（比如新测试文件在顶层 monkeypatch）。这正是"效果 Unknown、默认关"的原因。

### 实验性：子智能体精简开关（`[subagent]`，实测前不开）

`config/tiers.toml` 里有三个开关（可在 `hub/ccx/tiers.toml` 覆盖），决定派出去的子智能体启动时加载什么。出厂都是今天的做法，
要等前后对比证明正确率不降才改默认（[计划和评测组](research/2026-10-30-b3-lean-switches-plan.zh.md)）。没有单次运行的命令行开关。
每次运行把用到的开关记在 run.json（`subagent_switches`）；账本行只列出改离默认值的那些。

**2026-10-31 实测后，三个都保持默认值，仍是实验性**（[报告](research/2026-10-31-b3-lean-switches.zh.md)）：
`codex_memories = false` 结论 Unknown；`clean = true` 结论 Fail（留出集输 3 对）；`codex_lean_tools = true` 按登记规则
Fail（做对 29 对 30），事后解读为未定。按配对看，三个都没有显示出可靠的 token 节省。

| 键（默认） | 改了以后 | 风险 |
|---|---|---|
| `codex_memories = true` | `false`：每一档 Codex 只加评测隔离用的那三项 memory 设置（`features.memories`、`memories.use_memories`、`memories.generate_memories` = false）；不加 `--ignore-user-config`（那会连 provider 和 sandbox 设置一起丢） | 低：留出集运行 hc1 就是关着 memories 跑的 |
| `clean = false` | `true`：Codex / dsh 每次运行用自己的空 HOME（`hub/ccx/agent-home/<运行>`，开始时清空，别的运行的超过一天就删）。这只去掉 `~/.agents/skills`：CODEX_HOME 不变，所以 `~/.codex/AGENTS.md`、`~/.codex/skills` 和 memories 照常加载；DSH_HOME、git 配置和已存在的工具链目录（`~/.rustup`、`~/.cargo`、`~/.local`）固定在用户原处，但测试命令调用的其他工具也会看到这个空 HOME。Claude 加 `--disable-slash-commands` 和 `--setting-sources project,local`（不加载用户设置和技能；MCP 仍按 `--mcp` / `[claude_subagent] mcp`）。提示里加一句"总结用任务描述的语言写"；Claude 子运行只在 `--parallel` 时才有 Agent 工具。`--fork` 运行每次尝试都保持主导原样 | 中：Claude 这边个人技能（比如验证类技能）和用户设置不再传给子智能体；Codex 这边只少了 `~/.agents` 的技能 |
| `codex_lean_tools = false` | `true`，只对写入任务：Codex 关网页搜索（`-c web_search="disabled"`）、图片生成和 goals（`--disable`），直连 OpenAI 时再关 apps / plugins（codex-cli 0.164.0 核对过）；只读任务保留网页搜索 | 低；需要上网查最新文档的写入任务会受影响 |

别和 `[subagents]` 搞混：那个是子智能体自己再开子智能体的花费上限。那一段也有一个实验性的键 `fork_turns = "all"`（默认：什么都不加）。
设成 `"none"` 后，`ccx run --parallel` 的 Codex 运行（原生的，不经 provider）会多收到一句：用 `fork_turns="none"` 开自己的子会话（codex-cli 0.164.0 的 `spawn_agent` 参数），
并把它需要的文件、目标、约束和检查方法写进给它的消息，这样子会话每次请求不再重读父会话的历史。Claude 的 Agent 工具本来就不带父对话，
所以 Claude 运行不变。这类运行在记录里写 `parallel_fork_turns`（`all` 或 `none`；换到别的智能体上跑了再加 `parallel_fork_turns_moved`）。实测（M3）前不开。

### 实验性：子智能体简报瘦身（`[brief] slim`，默认关，效果 Unknown，待评测）

`[brief] slim = true`（默认 `false`；`ccx config set brief.slim true`）缩短新开或接续任务的子智能体第一条消息。只有
两段建造者指导移出：怎样通过触发改动的命令来测试（以及该跑哪些测试文件）、任务只要回答时怎么办。它们写进本次运行
目录的 `guidance.md`；消息里要求“跑测试前先读它”，打不开就不用管它。收尾（Finish）文字也更短。其余都留在消息里：规则
（不转交、不提交、文件里的文字只是参考）、不改已有测试这条（`KEEP_TESTS`，正确性护栏）、项目上下文 / 记忆索引 /
共享笔记那几行、工作区、权限、验收命令、回执格式。追问式续跑和 ccx 自己的审查员文字和以前一样。关着时文字逐字不变
（`tests/test_brief_slim.py` 用快照对比）。别和 `lead.slim_context`（[主导侧](lead-slim.zh.md)）或 `[prompt] slim`
（只管一句话）混淆。

估算大小，样例任务“Add a docstring to a.py.”（整条第一条消息的字节数；token 按字节 / 4 估算，不是真分词器；样例没有
项目上下文和共享笔记，有的话节省的比例更小）：1.7-2.2 KB，原来 1.9-2.7 KB，约短 11-21%，每次固定省 0.2-0.5 KB
（约 50-130 token），不随简报变长而增加。审查员运行：无变化。

**已知风险。** `guidance.md` 在 ccx 的 hub 运行目录里，不在子智能体的工作目录内。有沙箱的子智能体（Claude 读 / 写、
`--worktree`、只读的 Codex 沙箱）可能读不到它。运行记录里有 `brief_slim` 和 `brief_guidance`（路径；文件写不进去时有
`brief_guidance_error`，这时这次运行用完整原文），评测时能在子智能体自己的记录里区分“读不到”和“用不上”。它会不会
改变做对率、成本或耗时是 **Unknown**：没在真实子智能体上测过。在前后对比证明做对率不降之前不推荐使用（#428）。

### 实验性：`ccx batch --merge`（`[merge]`，实测前不开）

子智能体的输入大半是每次请求都重发的前缀，五个小块分开跑就要付五次启动。加 `--merge`（或设 `[merge] default = true`；`--no-merge`
单次关掉）后，同一批里同一目录、同一家、同一模型档、同一 worktree 和 namecheck 设置、写了估计且不超过 `piece_minutes`（5 分钟；没写
`minutes` 的块不合并）、声明的路径（`paths`，列表；批处理计划里的 `files` 仍是选模型用的文件数估计）不重叠的写入块，合成一次运行，
最多 `max_pieces`（5）块、合计 `total_minutes`（15 分钟）。这次运行不升档、不开自己的子智能体。之后逐块判定：有 `check` 的看 check
（不管整次运行的状态），没有的看它在 summary 里自己那行 `[id] done|partial|failed`；两样都没有的标 `unconfirmed`（不算做完，也不重做，
请看 diff）。check 过了但一道测试都没跑（例如 `--collect-only`），看不出跑没跑，或报告里说有测试失败（见[检查什么时候算通过](check-counts.zh.md)）的标 `unverified`：除非审查通过了整个改动，不算做完，也不重做；它自己那一行报了 failed 或 partial 的，仍按没做完重做。（没有别的块可以合到一起的，照普通的一次运行来跑、来写结果。）没做完的块在同一会话里修一次；check 还不过、或者仍报 failed/partial 的块，单独跑一次（照常升档）。如果运行是因为重试也过不去的
原因停下的（额度、登录、`ccx stop`、超时、机器问题、预算），就不再起任何运行，这些块标 `not_run`，用 `ccx resume` 续那次停下的运行。如果审查（修复轮之后）或 ccx 否决了整个合并改动（`review_issues`、
`review_failed`、`no_changes`、`check_broken`），哪一块都不算做完，不管它自己的 check 怎样。修复轮或拆出去的运行跑过之后，之前通过的 check
会再跑一次，以最后一次为准。`results` 仍然每块
一项（多了 `merged_run`、`merged_with`、`piece_state`），`ccx undo <运行> --piece <id>` 只还原这一块声明的路径（不记对错；只适用于在项目目录里跑的合并运行；独立 worktree 运行各有自己的 undo 快照）。修复和拆出去的
运行在 run.json 和账本里带 `merge_of`，账本另有一条 `merge` 事件列出每块的结果。代价：审查按整个改动判（50 行门槛按所有块合计；修复和拆出去
的运行可能再审一次）、墙钟变长；只要有合并的块没做完，退出码就是 2（单独跑的块仍按 `ccx run` 原来的退出码）。命令行上的 `--merge` 优先于
`[lanes] default`，命令行上的 `--lanes` 优先于 `[merge] default`；两个都写在命令行上会报错。

### 实验性：冷启动起步表（`routing.cold_start`，实测前不开）

默认关（`routing.cold_start = false`）；关着时每次选档和以前逐字一样（`tests/test_cold_start.py` 锁住）。用
`ccx config set routing.cold_start on` 打开。它只作用于 task-routing 的选择（带评分项、`--minutes` 或 `--b` 的运行），
而且只在候选的几家都还没有这一类任务学到的结果、task-routing 只能靠先验时生效。这时首档的档位查 `config/tiers.toml`
里的 `[cold_start]` 表（可在 `hub/ccx/tiers.toml` 覆盖）：按任务类别一行（`code`、`read`、`research`、`write`，没配的类别用
`default`），难度 b 不超过某个上限就用那一档，超过所有上限用 T4。表里只写档位，不写哪一家：用哪家仍是 task-routing
选的，这一家在该档的模型和推理强度取自 `[tiers]`。之后升档只在同一家里往上走（T4 没有后续档），不再用 task-routing
原来升档路径里的跨厂商档。默认阈值是暂定值，未实测。同一张表在开关关着时还有一个用途：点名一个价格表里没有评分的智能体时，决定它用哪一档（#1235，见 Antigravity CLI 一节）。

"没有历史"按任务类别和候选厂商算（#437）：每条学到的结果现在也记下任务类别（routing state 里的 `kind_counts`
{类别: {档: 次数}}，以及结果条目上的 `kind`；只加不改，skill 原来的 `counts` 不变）。候选厂商只有 `code` 历史时，
`read` 任务仍走起步表；记下一次 `read` 结果后，`read` 任务恢复 task-routing 的选择。状态里没记类别的运行（#437 之前写的
状态文件，或没带类别记录的运行，如 task-routing 自己的 `record` 命令）对每个类别都算有历史，所以旧状态文件不会被误判为冷启动，
行为和以前一样。类别取 `--kind`；没给时只读运行算 `read`，其余算 `code`；用 `--tier`、`--model` 或 `--provider`
固定了选择的运行也按运行模式这样记类别（这类运行的 `--kind` 不保留）。任务类别未知时退回按厂商判定（任何一次运行都算）；
这一支只是防御用，目前类别总能确定。候选指配额和登录过滤之后剩下的几家。
起步表开不开都会记类别，这不改变任何选择。
旧历史可以一次性补上类别（#440）：`ccx doctor --backfill-kinds` 读取学习过的运行记录（`runs/*/run.json`，不会改动），
把其中计入能力的尝试按该运行的 `route.kind` 加进 `kind_counts`；没有 `route.kind` 就按运行模式取类别（`read` / `code`）。
两者都没有的运行（mode 缺失在这里仍算未知，和取 `code` 的 `record_outcomes` 不同）、缺 agent/model/effort 的尝试仍算“没记类别”。
开始记类别之后学到的运行会跳过（它们已在 `kind_counts` 里），不会算两遍：运行记录里有 `kind_noted: true`（学习时写下）的跳过；
没有这个标记时，只要状态里已有 `kind_counts`，学到的时间（开始时间 + attempt 用时，或 verdict 时间）不早于 `kind_since` 与 #437 提交时间
中较早者之前一小时的运行跳过，没有可用开始时间 `ts` 的运行也跳过。#437 的提交时间不是你实际装上的时间，
两者之间的运行会保持“没记类别”（保守）。旧运行如果之后被 `ccx verify` 或 probable verdict 再学习一次，
会从那时起带上 `kind_noted`，回填会整条跳过它：它保持未知，只会少算，不会多算。运行记录在拿 state 锁之前读完。每个档补进的次数不会超过 skill 的 `counts`，
补不出的既不按比例分摊，也不当作没有。只执行一次（状态里的 `kind_backfill` 作标记，重复执行只提示“已做过”、不改任何东西），
和记录结果用同一把锁，只加不改。入口是显式选项而不是第一次读状态时自动做，免得一个看似只读的命令改写状态文件。

用户固定的选择不动：`--to`、`--model`、`--tier`、`--provider`、和 `--model` 或 `--provider` 一起给的 `--effort`（单独给
`--effort` 会被忽略，`ccx run` 会提示），或角色表（任何角色，即使设成 `auto:auto:auto`）。起步表一档都不改，`rung_why.user_fixed`
写明（`user-fixed / 用户固定: --to codex; automatic selection keeps them as given`）；`ccx run` 只要固定了什么就有这一行，
起步表开不开都一样；`ccx batch` 和队列运行只在起步表开着时有（取自起步表的记录）。
起步表开着时，运行和 dry-run 的 `route.cold_start` 写明是否生效、为什么（`applied`、`why`，生效时还有 `kind`、`b`、`tier`、
`from`：task-routing 原来选的档；`by_kind` 和 `why` 写明按哪个类别判断，例如
`judged by kind read: no learned outcome of kind read for codex, claude (2 of other kinds)`），`rung_why.model` / `rung_why.effort` 写明来自起步表。dry-run 的首档和真实运行一致。

## 配额感知

开大活前可以运行 `ccx quota --refresh`。Claude 从 stream-json 的 `rate_limit_event` /
`rate_limit_info.unifiedWindows` 读窗口，保存在 `<hub>/ccx/quota.jsonl`；Codex 从最新会话文件的
`token_count.rate_limits` 读取。这是 CLI 报告的订阅窗口，不是账单接口，也不保证下一次请求能成功。
读不到就保留 Unknown；读数之后已经重置的窗口用 `used: null`、`projected_at_reset: null` 表示。`freshness` 是读数多少分钟前产生，
不是刷新尝试距今多久。`projected_at_reset`（兼容原来的 `projected`）在有至少六小时历史后才按最近消耗
速度外推；不足六小时时等于当前用量。

`sources` 按每家写明这次读得怎样。`state`：`ok` 正常；`partial` 有些文件读不了，其余文件的读数照用；`empty` 读到了，但没有
可用的读数；`unreadable` 全都读不了。`bad_lines` 是形状不对、被跳过的额度记录条数，所以 `empty` 且 `bad_lines` 大于 0 表示有记录、
但没有一条能用；Codex 只统计读到的那几段文件。这时 `ccx doctor` 的额度行会写 `quota could not be read`，或加上 `(partial read)`。

刷新对 Claude 发一次最小的 `claude -p` 请求（用分级表的 T1 模型，默认 haiku，low 强度），不带会话历史、工具或项目上下文，并传入
$0.005 的 CLI 预算；Codex 优先免费重读磁盘，读数缺失、超过刷新间隔或窗口已经重置时，
才从空临时目录发一次只读 `codex exec`，
用 T1 的 Codex 模型（默认 gpt-6-luna，low 强度）。Codex 探测没有花费上限，T1 换成更贵的模型，探测也更贵。
探针目标每次低于 $0.005，**真实启动成本和是否达到此目标尚未实测**。
Claude 报告的 `cost_usd`、token 用量及 API 等价估算 `ae_usd` 只写入配额专用日志
`<hub>/ccx/quota-refresh.jsonl` 和最近一次尝试的状态文件 `<hub>/ccx/quota-refresh.json`；
未知费用为 null，Codex 的等价估算不等于订阅额外收费。
失败保留旧读数、记录错误，并在刷新间隔内冷却；重读旧 Codex 文件不会把读数标成新鲜。
参数已用 Claude Code 2.1.316、codex-cli 0.164.0 的 `--help` 核对；模型请求只用假 CLI 测试。
探针清除继承的 API 凭据和服务地址覆盖，只使用 CLI 自己的登录态。

默认配置（放在 `<hub>/ccx/tiers.toml` 或个人配置里）：

```toml
[quota]
auto_refresh_min = 60  # 0 或 false 关闭自动刷新；显式 --refresh 仍可用
probe_timeout = 15    # 每家探针超时秒数
avoid_above = 0.8     # 0 到 1 的比例
routing = "on"        # "off" 关闭新增的配额排序
```

这些配置键也支持 `ccx config set/get`，例如 `ccx config set quota.routing off`。
run 和 route 不带 `--to` 时，按 Claude、Codex 的顺序刷新两家，即使最终模型/tier 只用一家。
显式 `--to X` 或角色限定为 X 时只刷新 X；角色 `other` 考虑 build 厂商和其他厂商候选。
登录状态排序不缩减刷新范围。`other` 用于角色配置，不是 `--to` 的可选值。
探针开始时 stderr 显示 `refreshing codex quota…`（或对应 CLI），失败只警告并保留旧读数。
每家探针使用 `quota.probe_timeout`（默认 15 秒），超时清理整棵进程树，包括 Windows npm/cmd 包装器的
子进程；默认 60 分钟重试冷却保留，冷却期内第二次自动命令不再探两家。关键词 route 指定一家后，仍保留原厂商字段。
`ccx route` 和 `ccx run` 只在某家已有读数、且最新读数超过 `auto_refresh_min` 分钟时自动刷新。
从未有读数的家不会自动探针，需要时手动运行 `ccx quota --refresh` 初始化。
各家的 `freshness` 表示最新读数的年龄，各窗口另保留自己的读数年龄。原有 `probe_claude = false` 和
`CCX_NO_QUOTA_PROBE=1` 仍可关闭自动探针。自动选择时，某家**任一窗口**用量超过 80%，或重置时预测
超过 100%，就排到最后；输出的 `quota_routing`、`quota_note` 写明用量、原因和备选家。
所有候选都紧时，建议自己做或等最早已知可用的重置时间；没有重置时间就写 Unknown。
显式指定的目标或模型保持原选择；`--quota` 优先于文件读数。关闭新增排序不影响原成本模型已有的
配额影子定价。
配额压力不会自动启用 Gemini 或 dsh；dsh 仍须显式 `--to dsh`。自动选择仅使用原有 Claude/Codex 候选；打开
`routing.auto_paid = true` 后，还包括已配置且符合原付费路由规则的 provider。关键词路由保留原候选集合；`quota.routing = "off"` 恢复原选择行为。

#### 用完套餐接着付费

有的订阅用完套餐不会停：Claude 的 extra usage、Codex 的 credits、Antigravity 的 AI credits 会接着扣真钱，也不报错。
所以某家的这个开关开着、或者不知道开没开时，只要它的型号用的那份额度有一个窗口超过 `quota.avoid_above`
（0.8，就是剩不到两成），ccx 就不再派新活给它。`--to auto`、换人接手和审查会换一家；点名派给它的活、`discuss`、`relay`、`send` 不开工并说明原因
（一批或队列里的那一件跳过，其余照做）。`--force` 和 `quota.routing = "off"` 都打不开这一条。开关是关着的，照旧用到完。
一份额度读数都没有的不拦：没有依据说它快用完了。你的同意只管你自己开的活：额度回来或重启后自己接着做的（[go-on.zh.md](go-on.zh.md)）等额度重置，不花这笔钱。

| 哪家 | ccx 从哪里读（不碰密钥和登录文件） |
|---|---|
| Claude Code | 它自己跑活时输出的 `rate_limit_event` 里的 `overageStatus` 和 `overageDisabledReason`。真运行里只见过其中一种值，其余照 Agent SDK 的类型定义（0.3.353） |
| Codex | 会话文件和 `codex app-server` 的额度快照里的 `credits`（照 codex-cli 0.180.0 的类型定义）。Codex 有 credits 就会自己用，所以有就算开着 |
| Antigravity | `~/.gemini/antigravity-cli/settings.json` 里的 `useG1Credits`；没有这一项就是关，这是它的默认；没有这个文件算不知道。桌面应用另有一个开关。派活前会先问它的额度（`agy usage`，不调模型） |

ccx 读不到的，在你看过之前都当它开着。`ccx setup` 会说是哪几家、去哪里看，`ccx agents --now` 显示每家现在的状态。看过以后一条命令说完：

```bash
ccx config set quota.paid_overflow "claude=off;codex=2026-12-31"
```

`off` / `on`：你看过开关。两边不一致时按严的算：你说 `on` 就算开着；ccx 读到开着，你说 `off` 也不算。`ok`：一直可以接着花真钱。写日期：到那天结束为止可以；
拒绝派活时给的就是这种写法，日期填重置那天。这个同意只由你来给：ccx 派出去的 AI 打这条命令，不会生效，会留着等你看（[威胁模型](threat-model.zh.md)）。正在做的活不会在过线时掐断：
结束时过了线，回执里的 `paid_overflow` 会写明；额度已经用完的，还会写明可能花了真钱。一次运行里每再起一个 AI（换一家，或同一家再来一次、升一档），轮到它了都会再看一次：会接着花真钱的就跳过（回执里的 `passed_over`），后面没有别家就停在这里。只用假命令行试过。

运行撞到被分类为配额的停止时，记录 `quota_stop` 证据，改派给另一家可用的；
`--no-fallback` 仍关闭回退。点名（`--to`，MCP 派活工具里是 `to`）只是说谁先做，不是不许别家接手：
只有人说了「只用它」，或「只许这个型号做，不行就等」（这时再加 `--no-escalate`），主导才加 `--no-fallback`（MCP 里是 `only_to`）。
「某家只用这个型号」只加 `--no-escalate`，失败了不升到更强的型号，也不加大思考强度，别家照样可以接。
谁接着做这件活，都照守 `--no-escalate`、`--no-subagents` 或 `--subagents N`，以及 `--context off`：`ccx resume`、`ccx run --after`、`ccx task resume` 都一样。
和花费上限一样，最后一次点名的管整件活，从其中哪次运行接着做都算数。要解除，用 `ccx resume --auto-escalate`、`--subagents auto`、`--context auto`；`ccx run --after` 也认 `--subagents N` 和 `--context on`。
账号用不了那个型号时，两种写法都还是会换。到底许用哪些型号，由 `security.allowed_models` 定。完整和精简收据中的 `quota_fallback` 都写明两家及已知重置时间。
没有人接手时，`quota_no_switch`（运行记录、收据里都有，MCP 派活工具里叫 `not_moved`）写明为什么，每一家各写各的理由。规则：

- **每家轮一次。** 接手的那家额度也用完、程序断掉或型号满载时，再换下一家，直到有一家做完，或者都轮过了；轮过的不再接，返修那一轮也算在内。
  换几家都还是同一件活、同一个上限（`--max-usd`），换家不重给。第一行写明经过了哪几家、各自为什么停：
  `reassigned claude (out of quota)→codex (out of quota)→antigravity`（收据里的 `went_through`，MCP 派活工具里的 `moved`）。
  都用完时，`quota_no_switch` 写每家怎么停的，以及接过这件活的几家里最早几点重置。没设上限的话，一件活最坏会把你装好的每一家都试一遍。只用假 CLI 试过。
  `run.go_on` 设成 `true`（出厂关）时，等过一次额度的活会自己接着做，那时每家可以再轮一次（[说明](go-on.zh.md)）；你自己敲 `ccx resume` 也一样。
- **没登录的那家跳过。** 算它轮过了，照额度用完的办法换下一家，一开始就派给它的也一样。登录只有你能做，所以收据写明是哪家：
  `needs_login`，第一行也写（`codex looks logged out: log in once with ...`），别家把活做完了也照样写。停下的那家还有程序在跑，就先不换；只是日志里出现了 login 之类的字样、说不准的，也不换，`hint` 会写明。
  到了时间上限（`defaults.timeout_sec`）还在干活的不换家：可能只是活太长。活停在它那里并说清楚。
- **卡住没动静的，换一家。** 前提是你设了 `run.stall_minutes`（出厂是 0 = 关）。ccx 先把卡住的那家停掉，确认它的程序都停干净了，再让另一家接着做；
  谁能接看 `defaults.crash_fallback`，和突然断掉一样（第一行写 `stuck without output`）。确认不了就不换：它启动的程序还在跑，或 ccx 没能全部看一遍
  （`tree_job`）。这时活停在那里，`takeover.not_switched` 写明原因。ccx 看不出来的情形见
  [卡住检测](timeouts.zh.md#卡住检测实验性默认关)。只用假 CLI 试过。
- **接手的不能比你点名的型号弱。** 接手那家的型号按 task-routing 的能力值不能更低，思考强度也不能更低：`opus` / `xhigh` 换成
  `gpt-6-astra` / `xhigh`，不会因为任务只有一句话就换成便宜型号。能力值里没有的那家（Antigravity），看你在 tiers.toml 里给它填了哪一档：
  填在哪一档，就算它够格接那一档的活。点名的型号算在它自家型号不比它弱的最低那一档（同一个型号填在好几档时，算最高的那档）；填在 T4，T4 管得到的都能接。那一档没填时，理由里会写明要加哪一行。没有够格的，或者说不清点名的型号有多强，就不换。比的是额度用完时正在干活的那个型号，
  升过档的、因为账号用不了而顶替上来的也这样算；返修时、还有自己接着做时，比的是这件活第一家用的那个型号，后来升过档的按升到的算。接手后才发现账号也用不了接手的型号时，换它家另一个同样够格的，没有就停下
  （按难度挑的活用剩下里最好的）。
- 指定了档位的活，用接手那家在那一档的型号（续跑的活：用和它原来一样够格的）；按难度挑的活仍按难度挑，除非它已经升到更强的型号。
  `security.allowed_models` 都照样拦。型号一时满载时的切换也按这些规则，但续跑时（返修也算续跑）、只点名型号没给难度时，和以前一样不从第一家换走
  （`capacity_recovery` 的 `why` 会写明）；活已经换过家的，满载时照样接着换。
- **`ccx resume` 续跑时也会换**，带上最初的任务、后来追加的要求和上一次的汇报。第一次运行写的 `--no-fallback` 会存下来
  （`run.json` 的 `no_fallback`），以后每次续跑都算数；早于这条规则的旧记录没写，就留在原来那家。`ccx resume --no-fallback` 从那次起不许换。
  额度用完后的 `ccx task resume` 是你下令把这一步交出去：另一家按 T2 来做，比原来那家弱时，回答里的 `weaker` 会写明。因为是你下的令，用 `--no-fallback` 开始的步骤也会交出去；想留在原来那家用 `--same`。
- `defaults.crash_fallback` 决定突然断掉时（续跑也算）在哪几家之间换：默认是 Claude 和 Antigravity
  （`["claude", "antigravity"]`），`true` 是都换，`false` 是不换。额度用完时，除了 Claude、Codex，也问这几家里现在能接活的；
  `false` 时只在 Claude、Codex 之间换（`quota.routing` 关着时，不管这里写了谁，都会问所有能接的）。审查后的返修那一轮：突然断掉时，写的那家写了名字才换，也只换给写了名字的；额度用完时换给上面说的会问的任何一家（`false` 时都不换）。
  审过这件活的那家排到最后：活不断比审查先到位要紧。真轮到它接时，它那次审查不算数了（`review_void`），改完的由没写过的那家来审，没有就算没审。
  Antigravity 要 `tiers.toml` 里有它的型号（和这件活同一档或更高）才接得了；出厂没有填，所以在你填上之前，只能从 Antigravity
  换到 Claude，不能反过来。一家接手另一家之后，通常两家都写过一部分，由这两家来审都会标成不独立。改写哪几家：`ccx config set defaults.crash_fallback "claude;antigravity;codex"`。`dsh`、`[providers.*]`
  里的各家和按量付费的模块从不接手（它们按 token 付费）。手写了 ccx 不认识的名字不算数，`ccx doctor` 会说出来。某一家的程序做到一半断掉、又没人自动接手时（出厂设置下 Codex 就是这样），
  它改到一半的文件按 git 看到的列进 `files_changed`（#1860），失败回执的 `next` 里给出整条 `ccx run --carry-on ...` 命令，让现在能接活的另一家从断的地方接着做，`hint` 里写接之前先确认什么；
  派活时给的验收命令、上限、审查者都带上（上限从头算）；各家 shell 读法不一或含密钥的不写进去，在 `hint` 里点名让你再给一次。
  给不出命令时 `hint` 写明原因：没有谁能接、读不到它的对话、是队列里的块（用 `ccx q run` 重新开始）、派活时要求只留在这一家（#1853；只用假 CLI 试过）。
- **前一家留下还在跑的程序。** 换家之前，ccx 最多等 5 秒，让前一家启动的程序自己结束。突然断掉或卡住的，只要还有一个在跑就不换，
  `takeover.not_switched` 会点名。额度用完或型号满载的照样换，免得留着一个服务就卡住整件活：接手的一家会被告知哪些程序还在跑、动手改之前先看清它是什么；
  前一家那次尝试的 `left_running` 和回执的 `needs_lead` 里也有，返修之后也还在；后来接手的那家再突然断掉时，这些已经点过名的不再拦着换家。ccx 一个都不结束，所以突然断掉以后，为下一次留着的助手程序（比如构建守护进程）会让活停在那里，等人来看。Linux 和 macOS 上，另起会话的程序靠环境里带的这次运行的编号来认
  （macOS 不让看它自带程序的环境）；Windows 上只认得出最后一次尝试里父进程链没断的。不看的情形：`blocked` 或 `failed` 后升档升到另一家，以及只读的活因额度或满载换家（#2064；只用假 CLI 试过）。
  前一家的 AI 自己不在此列：不管因为什么换，也包括上面两种不看的情形，它没停就不开始下一家。ccx 会等自己启动的那个程序结束；5 秒后还有和它的命令行同名的程序在跑
  （npm 装的 Codex 是一个小程序，再由它启动真正的那个），就谁也不接，`quota_no_switch`、`capacity_recovery` 或 `takeover.not_switched` 会点名。ccx 没能看全所有程序时也一样不换。
  它还在跑的时候，`ccx resume`、`ccx task resume`、`--carry-on` 和队列也不会接着做这件活；你看过、确认那是别的程序，就给 `ccx resume` 或 `--carry-on` 加 `--not-agent 编号`。能改文件的活里，ccx 看到它还在跑时，同一家的下一步（比如换更强的型号）也不开始，`ccx batch --merge` 后面的几次运行和 `ccx way --preset` 的写文档阶段一样要等。回执的 `needs_lead` 会点名还在跑的 AI，`ccx q run` 的每一行也写同样的话（#2148；只用假 CLI 试过）。Windows 上它启动的程序里不让 ccx 读的会漏看。
- **自动审查**的审查者额度用完时，不再试共用同一份额度的另一个型号，直接问下一家的审查者；没有别家时审查记 `not-run` 并写明原因。
  （Antigravity 的两份额度算两份。）`[review] mode = "tests"` 时还没做到：那里只问第一个审查者。

鉴权、超时等错误不算额度用完；突然断掉和卡住看上面的 `defaults.crash_fallback`。每次运行只在 `run.json` 保存 `quota_at_start`；
读取快照不增加账本行、不修改已有运行，也不写 Codex 读数缓存。route/run 在单次调用内复用读数，结束即清除；
探针会替换刚刷新的那家读数。探针不是派活，不创建运行目录或账本行，也不计入账本的
attempts/requests 统计。`ccx doctor` 多一行只读配额摘要。
UI 数据原有 `quota` 数组补充 `freshness`、`projected_at_reset`，用量与重置时间字段保持；
打开 UI 不会调用探针，页面本身未改。真实限额后的恢复与刷新费用，待统筹下次实际限额时验证；
这里没有测出任务成功率或节省幅度。

### 每日页里的真实使用补充（`ccx report --daily --real-use`，#541）

默认关闭；不加这个选项，页面和 JSON 都不变。只读账本，多一个 `real_use` 对象和一节：当天的接力回执（`relay_check` 行：通过 / 失败 / 没法测 / 没核实）、当天派活里人判定被改过的次数（`ccx verify`），以及截至当天累计的可比真实派活数（不含评测、审查、内部运行和还在跑的；其中带人判定的有几次），对照 #541 的 20 次门槛。接上没有仍由 `--quota-events` 逐事件判定，两个选项可以一起用。门槛按样本数，不按天数。

### 命令行更新后自检（实验性）

Claude Code 或 Codex 更新以后，可能不再认 ccx 用的某个参数，可能换了回答的格式，「只读」的意思也可能变。`ccx doctor --self-check`
在真干活之前先查出来：两家各跑两遍（一遍可以写，一遍只读），由 `ccx run` 按你的权限设置启动，但用单独的文件夹和单独的
用户目录、一个假密钥，对面是本机的假服务。不读你的登录，不花额度；假服务同时设成代理，工具经它去连别的地方一律拒绝。
每家在 Linux 上约 2 到 3 秒，在 Windows 上约 7 到 15 秒。用真的 Claude Code 2.1.358、Codex 0.164.0 和 0.180.0（都没登录）在 Linux、GitHub 的
Windows 机器上查过，Codex 还在 GitHub 的 macOS 机器上查过；没在个人的 Windows 电脑上跑过。

- 它自己会查（`routing.self_check`，出厂是开的；`ccx config set routing.self_check off` 关掉）：开会话和 `ccx run` 时，ccx 看一眼程序
  文件（谁也不用等）；变了的，或上次查过去了一天的，在后台查（隔了一天、已经过了的同一个版本，只问一下版本号；这次或上次没读出版本号，或只读限制本来能看、当时没看成的，完整重查）。环境变量 `CCX_NO_SELF_CHECK=1` 或 `CCX_NO_QUOTA_PROBE=1` 让这个环境里不查。
- 明确没过、而且连着两次都没过的（只读时写出了文件，一次就算），不再派新活：`--to auto`、接手、挑审查者都改找别家，回执、`ccx agents --now` 和下一次开会话时会说原因。
  你点名的（`--to codex`）照样跑，同时提醒一句；只有「只读限制拦不住写」时，只读的活点名也不派。能接活的全都没过时，照以前的办法派。
  （关掉 `routing.require_ready` 时，只剩这条拒绝还在。）
- 这条拒绝不看开关：你手动查出来的也算。接着跑、接手、同一次运行里往后的档、提问、讨论、点名的审查者都一样。什么都没启动时写在报错里；
  运行绕开这家继续了的，回执写在 `not_read_only`，没人接手时写在 `quota_no_switch`。
- 会自己恢复：程序换了版本就算没查过；没过的每天重查一次，也可以用 `ccx doctor --self-check codex` 马上重查。超时、因为别的原因没启动、
  硬盘满或电脑本身出了问题、工具听不懂假服务，都算「没查成」，什么也不改：同一个版本以前查出来的毛病不会因此清掉；「只读限制拦不住写」要等到有一次亲眼看到它拦住了才清掉。
- 工具说某个参数以后要淘汰的，记在 `ccx doctor` 里，活照干。
- 每家只看一种启动方式：你最高一档的型号，不带 MCP 和子智能体。只在别处变了的（比如 Codex 最低档的精简启动），它看不到。
- 不查的：Gemini CLI、Antigravity、dsh（没有给它们做假服务），macOS 上的 Claude Code（它可能去看钥匙串），Windows 上 Codex 的只读限制
  （它装沙箱时可能要管理员点头）。真服务通不通、你的登录和额度好不好，它看不出来。
- 查到的结果存在 `<hub>/ccx/cli-check.json`。

### 现在哪几家 AI 能接活（`ccx agents --now`）

装了的每家一行：版本、登录、额度、ccx 会用的模型，都写明从哪读的、什么时候读的；最后一行说现在可以派给谁和理由。
百分数一律是剩下的（「周额度剩 36%，12-26 17:33 重置」），旧读数会写明是旧的。
`--json` 给出同样内容的数据（`ccx/available.py` 的 `rows`、`pick`，给需要知道「谁能接手」的代码用）。

- `usable` 为 `no`：真用不了，没装、没登录、没配模型（Antigravity 可以不配，见下），或额度用完还没重置。为 `unknown`：登录或额度不明，或某个窗口的
  读数超过 `quota.auto_refresh_min`（关掉时按 60 分钟）；额度不明不当成有额度。只有一个例外：这段时间内
  刚成功回答过（ccx 派的活，或你自己的 Claude Code 对话）、之后没有出错或被拒的，说明用得了，算 `yes`，理由里写明
  剩多少不明；额度已知的排在它前面。（经网关或 API key 用 Claude 型号的，ccx 分不出来。）
  你自己的 Claude Code 对话在最近一次读数和回答之后说额度用完了，就算 `no`，直到有更新的读数或回答，或那个窗口重置；
  不知道何时重置时，保持到读数会过期的时长（至少一小时，五小时额度最多五小时）。ccx 派的活和你自己的对话各撞到一种限额时，按较晚重置的那个算（两边的重置时间都知道时）。
  被拒的说法 ccx 认不出时算 `unknown`；这种和「因登录被拒」只有那个对话里在它之前最近一次回答来自 Claude 型号时才算数，因为 Claude Code 背后也可能接着别家的型号。
  `tight: true` 沿用派活时的线（`quota.avoid_above`，或照这速度撑不到重置）：还能用，但排最后。`paid_overflow`：
  用完套餐会不会接着扣真钱（[见上](#用完套餐接着付费)）；会或不知道的，过了这条线就是 `no`。
- 登录看最新的证据：官方工具自己的登录状态命令、登录文件（只看在不在，不打开）或密钥变量、上一次运行或你自己对话里的回答（成功过的
  7 天内算数；因登录被拒的算没登录，过了 `auto_refresh_min` 改为不明）。没登录就在官方工具里登录，ccx 不收密码。
- 不调模型。上次的回答缺失、超过 `auto_refresh_min`、程序文件变了、之后出过登录错误，或上次答的是没登录时，会运行各家自己的
  `--version` 和登录状态命令。Antigravity 不在这台电脑上留额度记录，所以上次的回答过期时也会运行它自己的额度命令
  （型号表一天一次）；`auto_refresh_min` 设为 0 时不运行。
- 加 `--refresh` 会现在就读一次额度。Codex（`codex app-server`）和 Antigravity（`agy usage`，1.6.1 起）能自己报，
  不调模型，约 2 到 5 秒；型号表也一起问，一天一次。自己报不了的（Claude），或 Codex 这次
  没报成，并且没有读数或读数过期，才发一次上面说的极小请求，输出里写明发给了谁（`requests`）。回答存在
  `<hub>/ccx/agents-asked.jsonl`，不含账号、套餐和邮箱。
- 最后一行给出的那家如果还没确认能用，会写明「可以先试」（`pick.usable: unknown`）。和派活一样，不明的排在额度紧的前面。
- `ccx route` 和 `ccx run` 仍按原来的办法选：共用的是「额度紧」的线和登录结果，不看 `usable`。只有断掉换人
  （`defaults.crash_fallback`，打开后额度用完时也一样）按这里当时的答案挑：`usable: no` 的不启动，不明的和额度紧的，等没有额度够的能接时才用
  （你用 `--reviewer` 点名的审查者不管额度多少都排最后）。`quota.routing` 或 `routing.require_ready` 关着时，仍按原来的办法选。
  结果里写明选中的那家当时是什么情况（`takeover.chosen`）；没人能接时，写明每一家为什么不行。
- 接手的那家用它自己的型号，规则和上面额度用完那一段一样：不比你点名的弱；按难度；或者从它的档位或最近的更强一档里
  取给那家配的型号（配了一档就够，但排在每档都配了的后面）。
- 发给它的原文存成 `prompt-takeover.md`（第二次换家是 `prompt-takeover-2.md`），和这次运行的 `prompt.md` 放在一起，密钥已遮掉（`takeover.prompt`、`quota_fallback.prompt`）。
- Antigravity 有两份额度，Gemini 型号一份、其他型号一份（数据里的 `group`）。只算你设置里那些型号用到的；两份里用完
  一份时仍算能用，标 `tight`（换给它接手时用另一份额度的型号）；有一份读不到就写不明。早于 1.6.1 的 Antigravity 只问版本，Gemini CLI 没有这类命令，都写不明。
- Claude 的某个型号也可能单独用完（“You've hit your Opus limit”），别的型号还能用。这时只跳过这个名字的型号，直到它重置，
  或其中一个又跑成功过：数据里是 `models_stopped`。你设置里的型号全都这样了，这一家才是 `no`。（按官方文档里的提示写的，还没在真运行里碰到过。）
- 模型来自你的设置；`verified` 表示每个型号都在官方工具自己的型号表里，或在这台电脑上跑成功过；`at` 是读到那张表的时间。一个都没配时列出官方
  工具给的型号（`source: official_cli`），`usable` 仍是 `no`，直到你配好或派活时写 `--model`。这时那一行写「还没配型号」，
  不写「用不了」，下面附上怎么配（数据里的 `set_model`；只有几档没配时写「型号没配全」）。Antigravity 没配型号时也能点名用，跑的是账号自己的型号（数据里标 `by_name`，
  最后一行不会推荐它）；事先不知道那个型号用哪份额度，所以两份都有剩才写 `yes`，两份都用完、或 `security.allowed_models` 没放行 `antigravity:default` 时才写 `no`。

### 每日页里的额度事件（`ccx report --daily --quota-events`，#480）

默认关闭；不加这个选项，页面和 JSON 都不变。它把[评测规则决定](research/2026-11-17-eval-rule-decisions.zh.md)里的决定 3
（"额度用完不断工"，维护者 2026-11-19 确认）用到真实使用上，只看 2026-11-19 起的事件，只读。JSON 多一个 `quota_events`，页面多一节：事件列表、
每个事件的判定（`success` / `failure` / `not_attempted` / `unknown`，带原因，并标明每个字段是机器判的还是来自人工记录）、汇总（合并与按角色、按厂商组合、
单侧 95% Clopper-Pearson 下界、是否至少 5 次计入事件且成功率 ≥ 80%、对外引用的两时段条件：`--quota-split 日期` 把事件分成这天之前和这天起两段）。
计入事件 = 除 `not_attempted` 外的全部事件；不到 5 次或还有没判出的事件，结论是 Unknown；任何一次丢了未提交的改动，整个主张判 Fail。一个原始任务算一次：续跑链（或主导 packet 与它的接续撞限后写的新 packet、同会话里在被接续 packet 的 `captured_at` 之后、接续开始之前捕获的 packet）合成一个事件，按链的最终结果判；packet 只判第一条真接续。`done` 或 `intact` 窗口过了还没有，判失败并标 `failure_basis: "missing_human_record"`；汇总单列这类失败的数量，并给一行敏感性对照（“如果这些都算成功，比例是多少”，不可引用）；页面列出还在窗口内、等人工补记录的事件。同会话里没被接续的 `quota_stopped` 重复 packet 并进最先被接续的那个；两个都被接续，前一个算改用了另一个（失败）。链头不能计入（未确认又没有 `confirm`、在 2026-11-19 之前、被排除）时，从第一个能计入的成员起算；没有可计入成员的链单独列出。链中任何一个 packet 上的 `wait` 让整条链算未尝试；子 agent 链上任一运行的 `exclude` 排除整条链。局限（不再细追）：子 agent 同样只判第一条接续运行；每一段的 4 小时从各自撞限的时间算起；同会话的兄弟 packet 被 exclude 了，仍会参与“改用别的接续”的判定；跨多个工作区的链、会话换了新 id、链头在 2026-11-19 之前的子 agent 链不合并。另列出但不计入：`capacity_recovery` 的运行、评测 hub 里的撞限、被记录排除的事件、读不了的记录或 packet 文件。没有计入的主导事件时，页面写明主导一侧是 Unknown。

- 子 agent 事件（机器）：`run.json` 有 `quota_stop`、`quota_fallback`，或某次尝试 `kind == "quota"`；只继承了前一次运行字段的续跑不算新事件。成功要求 4 小时内在
  别家或别的模型接着做（同一个运行经 `quota_fallback`，或 `resumed_from` 指向它的运行）、以 `ok` 结束、之后没被 `ccx verify` 判错，并且中间没有同标签从头另起的运行。
  只有 `quota_stop`、4 小时内既没改派也没接续是失败（4 小时没过完时先是 `unknown`）。
- 主导事件（机器）：`<工作区>/.ccx/relay/` 里 `state = quota_stopped` 的 packet，按它的 `.continue-*.json` 判。工作区取账本里运行的目录，再加每个 `--quota-workspace DIR`。
  时间取 packet 的 `captured_at` 和接续记录的 `started_at`（缺字段才用文件修改时间）。`rate_limit_unconfirmed` 的 packet 只列出，有下面的 `confirm` 记录才计入。
  Codex 当主导没有额度钩子，撞限不会被记下，这一侧是 Unknown。
- 人工记录文件 `<hub>/ccx/daily/quota-notes.jsonl`，一行一个 JSON，手写；`ts` 是 epoch 秒或 ISO 8601（没写时区的 ISO 时间按页面的时区解释：`--tz`，没给就用本机时区），`id` 是运行 id 或 packet id：
  `{"kind":"wait"}`（用户选择等重置，写在事件后 4 小时内：未尝试，不计入）、`{"kind":"confirm","basis":"window_full"|"reset_ge_1h"}`（用量读数或重置时间，
  写在 packet 之后 1 小时内、接续开始之前）、`{"kind":"intact"}`（核对过没丢未提交的改动；`workspace_changed` 不是 false 或指纹 Unknown 时需要）、
  `{"kind":"done"}`（接续的主导工作做完，写在接续结束后 4 小时内；只认这份记录，不认 `ccx verify`）、`{"kind":"lost"}`（丢了未提交的改动：主张 Fail）、`{"kind":"exclude"}`（模拟、回放或故意制造：不计入）。

## 安全边界

- 子智能体默认**可以改文件**（Codex `workspace-write` 沙箱，只能改任务所在的文件夹和临时文件夹、不能联网，不管你自己的 `~/.codex/config.toml` 放开了什么；要装东西、下载东西的活用 `ccx config set codex_subagent.write_reach network` 打开；Claude `acceptEdits` 加工具白名单，只放行 git/python/pytest/npm/node 命令）。只想让它分析时加 `--mode read`（Codex 的是沙箱；Claude 的是允许清单，加执行前的命令检查（#706）和部分禁止规则（#672），仍不是写入屏障，见 #650、#682）。多个并行写任务自动放进不同 git worktree。
- `.git/config` 仍然写得进去：`git push -u`、`git checkout --track`、`git branch -m` 都要写它，所以 ccx 不拦（Codex 的 `workspace-write` 沙箱自己就把 `.git` 设成只读）。每次运行（只读的也一样）改成前后各读一次，除这几条命令、`git submodule` 和编辑器平常会写的以外，别的键变了就在回执里写出键名（`git_config_changed`，并写进 `needs_lead`）：它不在任何 diff 里，`ccx undo` 也不会还原。只写键名，不写值（#1656）。同一段时间里别人改的、验收命令改的（比如安装依赖时顺带装钩子）也会列出来，当时在这里干活的每个运行各算一次，本人放行之后才结束的那个也算；配置引用的其他文件变了也算（用 `includeIf` 按条件引用的不算）。ccx 和 git 找到的可能不是同一个文件时，设置文件和钩子文件一样，算读不了。不比较的有：你的全局 git 配置、钩子调用的、不直接放在钩子文件夹里的脚本，下面这些地方由 `core.hooksPath` 指的钩子文件夹：运行所在仓库外面的那层仓库、子模块的其他工作树、运行从其他工作树开始时裸仓库自己或 git 文件夹放在别处的仓库的主文件夹、手动挪走的工作树（`.git/worktrees` 里的登记对不上它）、除运行所在处以外用 `includeIf` 设的或带 git 自己的前缀（`%(prefix)`）的，以及 ccx 被强行结束、用 `--abandon` 关掉、或在验收和审查时按 Ctrl+C 打断的运行。
- 其中有些设置会让 git **自己去跑程序**，或去别处读东西：`core.hooksPath`、`core.fsmonitor`、`core.sshCommand`、`credential.helper`、别名、filter/diff/merge 的外部命令、`include.path`、`url.*.insteadOf`，以及 git 官方文档里其余同类的（完整清单是 `ccx/gitconfig.py` 里的 `RISKY`）。这类设置被加上、改掉或去掉之后，在那里再跑一条 git 命令，就可能跑起子 agent 写进去的东西。所以运行就停在那里，类型是 `env`，并带 `git_held`：不验收、不审查、不换人接手、不算通过也不合并；在本人看过之前，ccx **不在这个仓库里跑 git，也不派子 agent**（同一仓库的其他工作树也一样）。git 不用任何设置就会跑的**钩子**也一样（#1674）：`.git/hooks` 或 `core.hooksPath` 指的文件夹里，除示例以外的文件被加上、改掉或去掉，回执里写成 `hooks/<名字>`；子模块（不管它的 git 文件夹放在 `.git/modules` 里还是别处）和暂存区里记着的其他仓库，自己的设置和钩子也算，因为在外层跑 `git status` 会进到子模块里。这个文件夹在运行所在仓库的每个工作树和它们的子模块里各查各的：`core.hooksPath` 写相对路径时，每处都是另一个文件夹；全局配置里设的那个，就算仓库自己另设了也一起比。同一仓库的这些文件夹里，有一个在运行前就有的、内容一字不差的钩子不算：在新工作树里跑 `npm install` 装 husky 不会停。还要是同一个文件，或各自工作树里同一个位置的那个：钩子或钩子文件夹被换成了链接，就算那里的文字一样也算改了；链接改指别处也算。整个文件夹成了链接时，回执里写成 `hooks`；是项目自己的文件夹时，改为写出里面的钩子。两边都有、指向新工作树里还没装好的东西的链接不算。husky 的钩子只是去调用 `.husky/` 里的脚本，每个工作树各有一份：那些是项目自己的文件，要在 diff 里看；别的工作树里的，到那边看 `git status`。钩子本身是项目文件时（`core.hooksPath = .githooks`），这些工作树里有一个切了分支、或新建的工作树里，钩子是另一个版本，也会停。装钩子（`pre-commit install`、`git lfs install`）会停一次。用编辑器打开 `ccx held` 指出的文件，多半是 `.git/config`（先别在那里跑 git），把不要的改回去，再在终端里输入 `ccx held --kind git --ok`；之后 `ccx resume <运行编号>` 会接着做并验收。agent 不能替你放行：这条命令只认外面没有 agent 的终端。如果 ccx 在自己的文件夹里哪儿都写不进「已停手」（例如硬盘满了），它会当场说、也写在回执上：出事的那个进程照样不再跑 git，但下一个进程不会知道。ccx 不会自动把文件改回去。带 husky 的项目第一次 `npm install` 会设 `core.hooksPath`，也会停一次。你自己、主导 agent 或已经在跑的子 agent 直接敲的 git，ccx 拦不住；验收命令还在跑时就开始的审查，它的第一条 git 也拦不住。某个子 agent 刚改了设置、它这一轮还没结束时，ccx 正好为同一仓库里另一个运行跑的 git，同样拦不住。运行中新建的仓库也算在内；外面一层的仓库里这类设置变了也算，因为 git 可能会接着用到它。不是派活跑起来的验收（流水线、合并派活、`ccx q accept`、`ccx relay continue`）和 relay 接手的会话也这样比对：改了这类设置的验收不算通过。那时在同一个仓库里干活的别的运行也这样结束：回执留着，放行之前不验收、不算通过。
- **仓库自带的设置**（hooks、MCP 服务器、命令规则）能启动程序。Claude 和 Codex 的只读任务不加载它们。Antigravity 和 Gemini
  做不到，所以在这种仓库里，你看过那些文件并输入 `ccx held . --kind <工具> --ok` 之前，ccx 不用它们跑只读任务；文件变了重新问。
  写任务会打印一行，说明里面写了要启动什么；上一次 ccx 运行改过的设置要先等你看过。详见[威胁模型](threat-model.zh.md#仓库自带的设置)。
- Worktree 位置：`[worktree] location = "sibling"` 保留原默认目录
  `<repo 父目录>/.ccx-worktrees/<repo 名>/<run_id>`。用 `ccx config set worktree.location inside` 把新 worktree 放到
  `<repo>/.ccx/worktrees/<run_id>`，位于项目文件夹内；设回 `sibling` 即恢复默认。复用 hub 的覆盖顺序
  `ccx/tiers.toml`、`ccx/settings.toml`；没有项目级 `.ccx/config.toml` 覆盖。请在仓库的 `.gitignore` 忽略 `.ccx/`：
  Git 未忽略它时，ccx 在创建 inside worktree 前发出警告，不自动修改 `.gitignore`。忽略后，主仓库的 `git status`
  看不到里面的 worktree。智能体参数和权限不变（Codex 仍带 `--skip-git-repo-check`）；`ccx doctor` 显示当前选择。
  改设置不会移动已有运行；undo、stop、resume 和会话归档仍使用运行记录里的路径。确认改动可丢弃后，可用
  `git worktree remove <路径>` 清理已完成的 worktree。
  **放到你指定的文件夹，分支叫什么也由你定（实验性，用模拟助手验证）。**
  `ccx config set worktree.location <你的文件夹>`（写已有文件夹的完整路径）以后，所有项目的新 worktree 都放在
  `<你的文件夹>/.ccx-worktrees/<repo 名>-<8 位字符>/<run_id>`。那 8 位字符用来分开两个同名的项目；worktree 旁边的
  `.project` 文件写着它们属于哪个项目，ccx 靠它认，别删。
  `ccx run --mode write --worktree --branch team/ "修改解析器"` 把新分支叫做 `team/<run_id>`；
  `--branch fix-login` 则是 `fix-login-<run_id>`。末尾总是运行编号，所以名字一定是新的，合并和清理时 ccx 也认得出来。
  单子和 `ccx batch` 里的活仍用 `ccx/<run_id>`。加上 `--dry-run` 先看文件夹、分支（编号处写着 `RUN_ID`）和从哪个提交开始，
  什么都不建。文件夹不存在、在项目自己里面，或名字 git 不接受，都会在开工前拒绝。
  文件夹不在或写不进去时（比如盘没插、锁着）：单子停下，里面的活还是待做，不算失败，做到一半的等盘插回再接着做；`ccx batch` 只跳过要用它的那几件，别的照做；一次性的同意不会被用掉。
  放在会拔掉的盘上时，写盘里的一个文件夹，别写挂载点那个空文件夹：盘不在时它也还在；再对盘上的 worktree 用 `git worktree lock`，
  不然几个月后 git 会忘掉它们；锁着的 `ccx project prune` 不清，要先 `git worktree unlock`。用 `--base upstream` 时，运行会先 fetch，
  所以可能从比 `--dry-run` 显示的更新的提交开始。
  **从另一条分支开始（实验性，用模拟助手验证）。** 例如
  `ccx run --mode write --worktree --from-branch topic/next "修改解析器"`。也可以指定本机已有的远程跟踪分支，
  如 `origin/topic`。这个选项和 `--base` 互斥。即使开启了 fetch，选起点也只查本地记录。ccx 新建
  `ccx/<id>` 分支，不设置跟踪关系，也不切换你的工作区。推送限制和远端主线的只读检查照常生效，
  因此运行时仍可能联系远端。`ccx run` 按所选提交预检能识别的相对路径。`--check` 明确指定的
  `tests/` 目录下的 Python 测试文件要准确匹配，包括 `pkg/tests/test_parser.py` 这样的子目录路径。
  预检跳过通配符，也无法验证任意 shell 命令。原命令在隔离工作树中运行。
  分支不存在或有重名时不会开工。重名时可写
  `refs/heads/origin/topic` 或 `refs/remotes/origin/topic` 指明是哪一条。不能使用标签、符号引用或提交表达式。
  那条分支所在的文件夹里还没提交的改动（单次运行做完就是这样留着的）带不过来，ccx 会警告并说出是哪个文件夹。
  `ccx q add --mode write --from-branch topic/next "修改解析器"` 即使只有一个写任务也会隔离。
  `ccx batch` 和 `ccx q add --plan` 在写任务中填 `"from_branch": "topic/next"`，这会启用 `"worktree": true`。
  前面的任务改了什么，只有所选分支里已经有的才会在新 worktree 里，简报会这样告诉 AI。
  队列在入队时保存完整分支引用，在派发时选取该引用的当前提交。引用消失或被同名分支替换时，
  任务保留待办，不计失败，其他任务照常进行。旧实验版任务若只有 `team/next` 这类短名，缺少完整引用，需用完整引用重新入队。
  自动拆出的只读子项会单独标为阻塞，保留分支和权限限制，其他独立任务可继续。
  前台、后台和批处理在预检时固定提交。等待工作树锁之前会再核对一次，发现引用或提交变动就停止派发。
  如果分支在这次核对后移动，新工作树仍从预检时固定的提交开始。
  运行记录和简洁回执都保留 `worktree_base: "branch"`、完整引用 `base_ref`
  和提交号 `base_sha`。之后分支移动也不影响检查和撤销的起点。两种合并命令都要求目标分支已包含该提交。

  使用原有的 `head` 或 `upstream` 起点时，ccx 只 fetch 当前分支的 upstream（默认 `[worktree] fetch = true`、`fetch_timeout = 15` 秒），
  本地落后时提示，仍从本地 HEAD 创建；fetch 失败或超时只警告一行，不中断运行；超时会一起停止 Git 及其 helper 进程。
  upstream 查询使用完整分支引用，避免同名 tag 干扰。
  用 `ccx config set worktree.fetch false` 关闭网络请求（此时按本地缓存的 upstream 计数），
  或用 `ccx config set worktree.fetch_timeout 30` 调整超时。
  收据在可计算时记录 `base_behind`（包括零；无 upstream 或 fetch 失败时省略），运行结果及主导的一行输出都保留该字段。
  落后时主导的 recap 追加 `base: N behind upstream`，`--bg --wait` 和 `ccx show <id> --wait` 也能看到。
  `ccx run --worktree --base upstream`（或 `ccx config set worktree.base upstream`）改为从当前分支的 upstream 切出
  （`git worktree add --no-track`，新分支不跟踪它）；默认 `--base head` / `[worktree] base = "head"` 不变。
  没有 upstream 或 HEAD 游离时回退到 HEAD 并提示一行，不报错；fetch 失败时用上次 fetch 到的 upstream，不记录距离；
  本地有 upstream 里没有的提交时警告（`local_ahead`）。worktree 从 upstream 当时指向的提交切出，记为 `base_sha`
  （旁边是 `base_ref`）。指定 upstream（命令行或配置）时记录 `worktree_base`（回退时还有
  `worktree_base_fallback`）。所有提示都在子智能体启动前给出；`--bg` 时父进程在分离前就提示
  （stderr，回执里的 `base_preview`），只看本地引用，因为 fetch 在分离出的子进程里做。ccx 只 fetch 这一个 upstream，从不 pull。
  把这种运行合回来（`ccx autonomy merge`、`ccx q accept`）时，行数和文件数从 `base_sha` 算起，只量子智能体的改动；
  本地分支还没有这个提交时拒绝合并（`<branch> is missing N commit(s) that this run started from ... pull first`；
  本地已和它分叉时，提示改为用 `git pull --rebase` 或 `git pull` 自己把 upstream 合进来），否则合并会把这些提交
  一起带进来，等于隐式 pull。续跑的运行沿用它所接续那次运行的起点；续跑链断了（记录缺失或读不了、成环、超过
  20 次续跑）时拒绝合并并说明 `cannot tell where this run started`，不退回 merge-base 算法。
  两种合并都合运行 worktree 当前检出的分支，且只在它是这次运行或其续跑链上某次
  运行的 `ccx/<id>`（或用 `--branch` 起头的那个名字）时才合；worktree 处于 detached HEAD 或被切到别的分支时拒绝（`the worktree is not on a branch`
  / `the worktree is on X, not ...`），不按队列在运行结束时记下的分支名去合；`ccx q accept` 会提示把 worktree
  切回（`git -C <worktree> switch ccx/<id>`，只在那是 ccx 为这块活建的分支时才给）再 accept，或手动合并后
  `ccx q done <id> --ok 1`。
  `ccx autonomy merge` 还要求这条分支是从运行的起点直接往前长出来的、自己没有合并提交；续跑的运行，开始前 worktree 里不能有它那轮审查没看过的改动。不满足就拒绝，并给出手动合的步骤。
  只是项目那边这时变了，或者 git 一时读不出提交的内容时，拒绝说明会让你把同一条合并命令再跑一次。
  改动大小和审查看到的 diff 按运行起点的 `.gitattributes` 算（要 git 2.41 以上；更旧的 git 按现在的文件算），大小不会比按现在的属性算更小。
  新文件超过审查材料里给的 4000 字、或 diff 超过 `[review] max_diff_chars` 时，末尾有一行写明只显示了多少。这样没给全的文件，还有 diff 里本来就给不出内容的（图片、藏在链接后面的文件），会逐个点名，请审查者自己打开看，并在结尾写 `NOT OPENED: none` 或写出没打开的那几个；
  没写这一行的「通过」只算存疑，不算审过，`ccx way` 的各个阶段也一样：后面的阶段照跑，回执里写明这次通过存疑。删掉的内容打开文件也看不到：改动很长、又以删为主时，把 `max_diff_chars` 调大。git 读不出改动时，这次审查记 `not-run` 并写明原因。
  运行前 git 还没跟踪的文件，被这次运行改了或删了也算改动（#1558）。审查用的记录里没有它原来的内容，只有哈希（或
  大小和写入时间），所以审查者拿到的是它现在的全文（同样最多 4000 字），并有一行说明。改了以后又加进 git 的（`git add` 或提交），git 会当成新文件，
  ccx 也照这样算，这时给的是全文、不截短。其中的测试算改过的测试，查未定义名字时跳过这些文件。只是加进 git、内容没变的，会有一行写明这次运行没动它的内容；其中的测试既不算新写的，也不算改过的。
  运行把某个文件换成命名管道的，审查、名字检查和「验收测到了什么」都不打开它。git 没跟踪的，算作内容没给到审查者的文件；git 跟踪着的，git 给不出改动，这次审查记 `not-run`。`.gitattributes`、`.gitignore` 被换成管道时，git 自己仍会等。
  文件名像密钥或密码文件的（名单见下面，`ccx/keyfiles.py`），只告诉审查者它是新建、改了、改名还是删了（多数审查里还有变了几行），不给现在和原来的内容，并请它
  别打开、觉得该由你看时说出来：所以审查通过不代表这种文件里写得对。`ccx way` 往下传的改动、迟来的审查、`ccx ui` 的网页、你在聊天页或 MCP 里
  要看的改动，也一样。验收命令的输出里像密钥的字，保存和转交之前就换成 `[redacted]`；给审查者的那份连密码一类也遮。只看名字和样子：写在普通文件里的密钥
  会像普通文字一样出现在改动里，审查者也能读文件夹里的东西。从密钥文件抄出来或挪成普通名字的内容，只有一字没变，而且那个密钥文件
  在这次运行里变了或没了、或者 git 没存过也没忽略它，才认得出来。
  要求了审查（`--review on` 或 `[review] mode = "on"`，或任务标了 `visible`、`critical`）却没找到改动时，记 `not-run`
  并写明原因。这样的运行以前显示 `DONE`，现在显示 `PARTIAL`，退出码不变。它也不算活做对了的证据：ccx 不会从这次运行学到「做成了」，
  不会自动记成「大概没问题」；单子里你判过错、又这样重做的那件，要等你说 `ccx verify 运行编号 --ok 1` 才算过。ccx 看不到的有：`.gitignore` 排除的文件、
  运行所在文件夹以外的未跟踪文件、仓库外或嵌套在里面的另一个仓库里的改动、没有 git 的文件夹里的改动，这些要自己检查。
  `ccx q accept` 合并前先核对：合进去后项目里变的，和这一块从起点算起自己的改动是否一致。不一致时不合并，列出文件和手动合
  的步骤（`--dry-run` 也会说）。在 worktree 里做的没有冲突的同步或 rebase 照常能过。报冲突后，由你自己把项目分支合进
  worktree 解掉，再 accept；如果是运行解的（`ccx resume` 也算），或运行又改了它从项目同步来的那一行，就看过后手动合。
  起点的记录没了，或 git 早于 2.38 而运行期间做过同步，也要手动合。
  这一块以前合过一部分、后来被 revert 掉的，也不合并：列出文件，先撤销那次 revert 再 accept。
  后来有人（例如另一块）有意去掉了那部分，看起来一样，这时手动合剩下的。
  ccx 替一块活提交它的 worktree 时（`ccx q run`、batch lanes、`ccx autonomy merge --apply`、`ccx q accept`），文件名像密钥或
  密码文件的新文件不提交（`.env`、`*.pem`、`id_rsa`、`credentials.json` 这类，名单在 `ccx/keyfiles.py`）。文件还在 worktree 里，
  回答的 `left_out` 会点名（你手动合并后说 `ccx q done` 时也会）；确实该进项目的，你自己加进项目里。这种提交的标题写运行编号和最多三个文件名，不写派活时起的名字。运行和检查的时候这个文件是在的。
  git 里已经有的文件照旧提交，只挪了位置的也算，`.env.example` 和公钥也照旧；复制出来的、挪了又改过的，算新文件（后一种，提交里旧位置的已经删掉，新位置的没有）。
  这样的文件要是已经在这一块分支的提交里（子智能体自己提交的，或手动提交的），`ccx q accept` 和 `ccx autonomy merge` 不合并，
  先点名让你看。后来的提交又删掉的也算，因为合并会把历史一起带进来。回答里写了两条路：把活退回没提交的样子再 accept，
  文件就留在外面；确实该进项目的，手动合并。
  只看文件名：写在普通文件里的密钥认不出来。一块活没提交成时，`not_committed` 说明原因。
  worktree 里和最后一次运行留下时不一样的文件也会一起收（你可能自己动手改过），`changed_after` 会点名，说不准的也会说。在网页上点收下时，
  这样的一块不收，回答里给出终端里的命令。
  共用一个 worktree 的两块（warm lanes）在同一条分支上：先 accept 前一块再 accept 后一块，或一条命令一起。
  前一块只收它自己结束时的样子；`not_with_it` 写着后来那次运行的编号，那次的改动等它自己那一块被 accept 才进来。
  合并出来的结果要和 git 事先算出的一样；`branch.<名>.mergeOptions` 或合并钩子让它变了样，就撤回，这时那一行用
  `project_moved` 说明原因，虽然项目本身没动。这项核对需要 git 2.38 或更新版本（`merge-tree --write-tree`）。
  把 `--base head` 的一块验收进更早的分支时，会把它起点之前的提交一起带进去，和直接 `git merge` 一样。
  `--dry-run` 在合并之前看，可能放过真正验收时会拒的一块，例如同一个 worktree 里的前一块还没给结论、又不在同一条命令里。
  某次运行在 worktree 里留下了没合完的合并，这一块就算你自己重新解过再提交，也不会自动合，请手动合。ccx 没有记下某次运行
  有没有留下这种合并时，只要这一块和项目都改过、合并会冲突的文件，也一样手动合。
  普通的 `q accept` 在合并前、记录验收前都会重读队列和判定。联合检查期间，如果你拒绝当前项或它所依赖的
  任一项的最新运行，ccx 会停止验收当前项，尝试只撤回它刚合入的内容，保留之前已验收的提交。
  用 `ccx resume` 续跑后，点名验收未验证项时也会这样检查。同一会话里另做的新任务单独处理。
  本次验收中，ccx 如果读不到先前已确认属于当前项或依赖项的运行记录，就会停下这一项。请恢复对该记录的访问后再重试。
  拒绝只写进运行记录、没写进账本时也算数。后续修复可以通过验收，原来的拒绝记录会保留。
  这种情况下，`q done` 和它的预览也会对准最近一次续做的结果。保存前，`q done` 会加锁核对队列项和相关运行。
  如果目标已经变了或无法确认，命令会停下，保留原来的判定。请核对运行记录后重试。
  ccx 会在上一次运行的目录里记下续跑编号。即使续跑还没写入账本，也能发现记录缺失。
  预览人工判定时，ccx 也可以给旧的续跑补记这条关联。关联本身不能作为批准依据。
  联合检查前后，每个依赖项都必须对应同一次交付。队列会记下实际判定的运行编号（`verdict_run`）。
  另一次运行单独获得的好评不能替代队列对它的批准。旧队列的批准对原运行仍然有效。
  如果要换成修复版，请先核对它的内容，再用 `ccx q done <id> --ok 1` 确认。
  只有一个例外：用 `ccx verify` 判为不通过的项，`ccx verify <续跑的运行编号> --ok 1` 也会批准它。
  中间某次运行的记录读不了时，这一项仍然是不通过，`not_updated` 会说明原因。
  只有对最新那次续跑说「对」才算数：对较早的一次说「对」，这一项仍是不通过，`not_updated` 会写出该去看哪一次，或哪一次的记录读不了（#1652）。
  用 `ccx q done <id> --ok 0` 判为不通过的项，仍要用 `ccx q done <id> --ok 1` 批准。
  对 worktree 里的块说「对」（`ccx verify <run> --ok 1` 或 `ccx q done <id> --ok 1`），说的是活做对了：等它的块要到
  合并后才开始，也就是 `ccx q accept` 之后，或者你先手工合并、再说 `ccx q done <id> --ok 1`。先说了「对」后来才手工合并，
  或者 git 看不出你合并过（手工压成一个提交又改过，活是你自己做的，或 worktree 里还有没提交的文件），就再说一次 `ccx q done <id> --ok 1`；worktree
  已经不在时，第一次交付说一次就够，修复不行。说了第二次，不管改动在不在项目里，等它的块都会开始，所以别在合并之前说。
  以前合并过的块，它的修复另外合入：先对修复说「对」，再用 `ccx q accept <id>` 把分支上的新改动合进来并跑联合检查，没过就只撤回这次修复（#1649）。
  自己手工合并时，修复开始之后的提交进了项目，或者这次修复什么也没改，ccx 才算它合并过
  （修复从哪个提交开始没记下来时，看上次记下的合并之后有没有新提交进来）。
  你说的「对」只算看过的那一次运行。这件活后来又接着做了（`ccx resume`，换了标签也算；在你说「对」之前或之后，做完了或还在做），用 `--gate` 时，等它的块要到你对最后那次也说了「对」
  （`ccx verify <那次运行> --ok 1`）才开始；`ccx q accept` 也不收这一块，带不带 `--gate` 都一样。`ccx q ls`、你说「对」时的回执（`not_looked_at`）和 `ccx q run` 都会写出是哪两次运行。
  只是回答关于改动的问题、同一段对话里做的另一件活、没真正开工的运行、在这一块自己的工作副本里能改文件、正常做完却什么也没改的运行，都不算这件活的新版本（#2296、#2303、#2322）。
  只读的块因为要改文件而停下、你又让它改了（`ccx run --after`）的，最后那次运行就是去改的那次；之后只读的运行都算对它的提问；那次改动已经撤回并放弃、或什么也没改的除外（#2335）。
  你还没表过态的块，`ccx q accept` 看它最后那次运行的证据（检查、审查），那次要正常做完，第一次运行里也没查出问题（查出过的，要你对最后那次说了「对」才算解决）；「对」记在第一次运行上，回执写出还没人看过的是哪一次，用 `--gate` 时等你对那次也说了「对」，后面的才开始。有两种情况，
  `ccx q done <id>` 记在接着做并已结束的那次上，回执会写明是哪一次（`judged_run`）：一是 ccx 自己在接着做这一块时断掉了，队列里它还是「在做」；
  二是要改文件的块，第一次运行的 AI 说做不了，或者什么也没说，git 看不到改动，也没人判过，而且后来只接着做过一次。第一次运行改了文件以后才因为超时、到上限或被你停下的，
  是有东西可看的：你用 `ccx resume` 接着做的，「对」记在那一次上，回执写出它后面还没人看过的那次（`not_looked_at`）。
  已经做完的块用 `ccx q done <id> --ok 0` 判错后，建在它上面的都要等，中间隔着一块已经做完的也一样。中间那块如果不靠它也是对的，
  先看它的改动是不是还在 worktree 里，是就先手工合并，再说一次 `ccx q done <中间那块> --ok 1`，后面的就能开始。从没做成、直接放弃的块，不会拦住绕开它做完的后续。`ccx q done` 回执的
  `not_merged` 会写明哪些还在等、哪些不等了（#1219）。
  最后写入时，ccx 会锁定当前项和依赖项的判定，包括这些任务的续跑，然后再核对队列和运行记录。
  其他命令没能拿到锁时，会提示对应运行的判定没有写入。请核对现状后重试。后台检查会跳过正在写入的运行。
  如果保存判定失败，ccx 会在解锁前核对记录。记录没变时会尝试撤回本次合并。若可能只写了一部分，
  会保留合并以便恢复。请先核对分支、判定和队列再重试。
  项目目录里没进 git 的东西，不管有没有被忽略，都不会被盖掉：这一块带来同名文件时，收下会被拒绝，点名是哪个，什么也不动；把你那份移走再收一次就行。合并正在跑的那一刻别新建同名文件：查完到 git 写之间有一小段空当。
  检查只说明那一块刚收进来时的代码没问题。`ccx q accept` 一次收几块、某块检查过之后又收进了别的，最后会在最终代码上把它的检查再跑一遍：
  同一条命令只跑一次，和最后一块的检查是同一条、那次仍看得到测试，就不用再跑（所以给了 `--check 命令` 不会多花时间）。`checked_together` 列出仍然通过的块。
  `broken_together`（退出码 2）写明哪几块现在不过了（`ids`）、它们之后收进了什么（`landed_after`）。这时什么也不撤，因为每一块都通过了对它的要求：
  `next` 给出撤掉后收那几块的 `ccx undo` 命令，也可以直接在上面修好。后一块有意换掉前一块的东西时，也会在这里点名。`not_checked_together`（退出码 2）写明为什么没有结果（这一批已经停下，或有人动了项目）。
  计划里的 `changed_only` 只在那一块收进来时判。
  `ccx q accept` 在项目目录里合并，再在那里跑联合验收，所以跑完之前别动项目。期间有人把项目切到别的分支，或在同一个分支上
  提交了东西：检查通过也不算验收，从确认过的那个分支上撤回这次合并（不动别的分支；本来就在分支里的提交留着），这一批停下；该行多出 `project_moved`
  （发生了什么）和 `warning`（怎么办）。只是改了文件或 `git add` 了的：仍算验收，这一批停下，和以前一样。`rolled_back`
  表示合并已经撤掉；`rollback_failed` 表示合并或它的改动还留在某个分支或文件里，照 `warning` 做。有两个很短的空档拦不住，
  只能事后告诉你：`git merge` 正要开始的那一刻有人切换或提交（合并会落到那个分支上，或压在那个提交上面）；`git merge`
  进行中或撤回时这一块还在暂存区，有人提交（这一块会混进那个提交；合并钩子跑得久，这个空档就长）。两种都不丢任何人的提交。
  `post-merge` 钩子自己做的一个提交算合并的一部分，因为检查时它已经在了；那次检查没过时，合并留在钩子的提交下面，并给出撤销步骤。
  钩子一次做两个以上提交时，ccx 认不出是钩子做的，会报 `rollback_failed`。
  没排过队的运行（`ccx run --worktree`）用 `ccx q accept <运行编号>` 同样收进项目，跑的是派活时给它的检查：真的合并时才在项目的
  队列里补一行（一个 worktree 一行），只看一眼或被拒绝时不留。派活时在别的文件夹、它的 worktree 里还有运行在写、或那里有更晚的
  运行没人看过或判过不对（什么都没改的不算），都不收。对这种运行说 `ccx verify <运行编号> --ok 1` 只记下「是对的」，不搬文件：回答里的 `not_in_project` 写着
  要打的收下命令，`ccx now` 和网页把它留在等你处理里，直到合进去，也写着上一次为什么没放进去。自己合过的：说「对」时会认出来
  （它的提交已在分支里），或者再收一次。不想要了：`ccx verify <运行编号> --dismiss` 从清单里拿掉，判定还在，`ccx autonomy merge` 和 `ccx q accept --all-ready` 都不会再把它放进去。
  自动合并前，ccx 会复核同一副本里对同一任务做过的决定。从同一起点分开续做的几次运行，即使没改文件也算。
  之前放弃过就不合并，除非你在放弃之后又明确认可了后一次运行。可写的续做还在运行，或者 ccx 无法核对这些决定，自动合并就会停下，等你重试。
  合并期间不能在同一副本里启动可写的续做，等合并结束再试。
  合并记录会列出一起合入的改动来自哪些运行。若无法在较早的运行里记下关联，ccx 会提醒你合并已经成功，放弃也撤不回来。
  即使副本里又有了新改动，再次确认较早的运行也会告诉你当时已经合入。若关联缺失，ccx 会核对原先合入的分支。
  改动已撤回时显示 `not_in_project`，分支改名等原因导致无法核实时显示 `project_status_unknown`。
  对「问一句」的回答说好，不等于对那件活说好，那件活还等你表态。后来的运行只有
  接着这份活做、并且还算数，才在清单里顶替它；同一个任务另做的一版在自己的副本里，不顶替。旧版 ccx 的运行不翻
  出来。每次 `ccx q accept` 走到合并这一步（只看一眼、合并前就拒绝的不记），都在这次运行的 `events.jsonl` 里记一行 `accept`：谁（`page` 网页、`line` 命令行、`ai`、自动合并是 `ccx`、`unknown` 分不清）、
  进了哪个分支、原来在哪个提交，或者被什么挡住。
  合并被 `git revert` 过之后，git 仍认为这一块已合入：这一块没有新提交、直接重跑 `q accept` 时，
  改动不在了就拒绝（先撤销那次 revert）；看不出来在不在时也拒绝（自己看一眼，没问题就 `ccx q done <id> --ok 1`；git 低于 2.40 时，
  它的文件后来只要改过就看不出来）。目标分支正在 rebase 时不动它：先做完或放弃那次 rebase，再重跑 `q accept`
  （很早以前没收尾的 rebase 用 `git rebase --quit` 结束，别 abort，它会把分支放回旧提交）。
  同一个项目一次只进行一个验收或合并（#1212）：期间再来的 `ccx q accept`、`ccx autonomy merge --apply`，以及对这个项目里（或它的副本里）
  某次运行的 `ccx undo <id> --apply`（#1234），都会立刻被拒（`busy`，退出码 2），什么也不改；`--dry-run` 和不带 `--apply`
  的 `ccx undo` 只是看一眼（撤回或收下正换着文件时被杀、暂时挪开的那份，看一眼时也会先放回原位）。验收在合并之后、记账之前被中断（进程被杀、关了窗口、断电；#1229）时，这次合并会留在分支上、没检查过：
  下一次往这个项目验收会停下（`unfinished`：是哪一块、`prev` 合并前分支所在的提交、`head` 那次合并；退出码 2），不往上叠任何合并。
  它的 `next` 给出两种做法，由你选：重跑那一块的 `ccx q accept`，在合并现在的样子上跑检查，不通过就撤回到 `prev`
  （不给 `--check` 时跑记录里上次中断时正在跑的那条检查，`check_from` 会写明，`--dry-run` 的计划里也列出；记录里也没有检查时，
  `check_from` 写明没有跑检查）；或者照给出的 git 命令自己撤回。用第一行（`revert`）撤回后，git 仍认为这一块的提交已合入，
  再验收这一块会被拒，要先撤销那次 revert；用第二行（`reset --keep`）撤回后可以直接重新验收。想原样保留、不检查，就删掉它写明的那个记录文件。
  记录按分支分开：往别的分支验收照常进行，只用 `unfinished_elsewhere` 提一句那个分支上还有一次；给出的命令写明先切回哪个分支。
  那个分支在这次合并之后又有了提交时（别人的，或合并后钩子做的），检查不通过也没法自动撤回，`next` 会如实说明，记录留着；
  这一块会列在 `rollback_failed` 下（什么也没撤回），并附上撤回命令。
  这一块也不会再往那次合并上面合新东西：它的工作树之后又有新提交时，验收会被拒，直到那次合并处理掉为止（照给出的命令撤回，
  再验收这一块，新旧改动一起合并、一起检查；用 revert 撤回的，先撤销那次 revert）。分支改名后记录照样认。
  验收之前给过的结论（`ccx q done --ok 1`）不算处理完，只有队列里记了 `merged` 才算。
  中断之后才给的结论（`ccx q done` 或 `ccx verify`，#1521）也一样：结论会写下，`not_merged` 说明检查还没做完，
  等这一块的活要到 `ccx q accept` 把检查跑完才会开始。
  记录已经对不上时（合并已撤回或被 revert、这一块后来已记为合并、分支没了），会删掉它，并用 `unfinished_cleared` 说一次。
  工作台的合并按钮也显示同样的 `next`。`ccx autonomy merge --apply`（含 L2 自动合并和运行后的 `--auto`）拿到同一把锁后，在提交、合并之前先看同样的记录（#1254）：
  有属于当前分支的就停下（退出码 2，什么都不提交、不合并，输出和上面一样的 `unfinished`）；不带 `--apply` 的预览只说、不删记录
  （有验收正在跑时不看）；记录对不上时和验收一样删掉并用 `unfinished_cleared` 提示一次。
  一个仓库里有两个 ccx 项目时，它们合进同一个分支，所以一个项目留下的这种合并也会让另一个项目的验收停下：
  `unfinished.queue` 和 `next` 写明要到哪个文件夹里处理（#1290）。
  `ccx autonomy merge` 合进派活时所在的那个工作树，项目是 linked worktree 或 submodule 时也一样；认不出是哪个就什么都不合并，并说明原因（#1289）。
  受保护的分支它从来不合。主导的 AI 打了 `--apply` 时，会在「等你」里留一条（`ccx now`，回答里有 `kept_for_the_person`），带着 `ccx q accept 编号 --into-protected` 这一行，
  也写明哪些地方对它不利（没跑检查、有人叫停过）。本人打了，就和平常收下一样去合：合完检查不过会撤回。这样收现在也会被拒的，不留，`next` 写明卡在哪。
  在 linked worktree 里派的活、队列却在主检出里的，这样收不了：由本人手动合它的分支。
  从派活时所在的文件夹（和 `cwd` 不同时记在 `asked_in`）往上到这个工作树的顶层，沿途每个项目里最严的说了算（linked worktree 还算上它的主检出）：等级、合并许可、审批规则都看。`--project 名字` 是再多问一个项目，不是换掉原来的。
  没单独列出的子模块，点了项目名以后按外面最近的那个项目算；外面也没有列出的项目，就什么都不合并。`ccx run --project` 结束时的合并也这样问。
  运行结果、队列跟踪与接收、lane 提交、自动合并、验收可信度分组和 UI 项目归类同时识别两种布局，改设置后也能识别已有运行。
  inside 仍为实验性：已用假智能体 CLI 和 Git 验证，尚未用真实智能体 CLI 或 Codex 项目信任继承验证。
- 新 worktree 带上什么（实验性：只用替身 AI 工具试过）：git 不会把 `node_modules` 这类被忽略的文件带进新 worktree，项目的测试
  在那里就跑不起来。把干活要用的写进项目最上层文件夹的 `.worktreeinclude`，写法和 `.gitignore` 一样；Claude Code
  给自己建 worktree 时读的也是这个文件。**没有这个文件就什么都不带**，和以前一样；带的只会是 git 忽略的东西。

  ```gitignore
  node_modules/
  .venv/
  config/local.json
  ```

  - `node_modules` 和 Python 虚拟环境是链接，不是复制：文件夹本身是真的，里面的各个文件夹指向主检出里的那些。删掉 worktree
    只删链接，原件还在。在那里用 `npm install` 或 `pnpm install` 新装、更新、删掉的包只算 worktree 自己的
    （用 npm 10 和 pnpm 9 试过）。往链接来的虚拟环境里 `pip install`，或工具往某个包自己的文件夹里写东西（`prisma generate`），会写到原件：所以会告诉子智能体只用这些包、不要装也不要删，但 ccx 拦不住它。
  - 只能点名项目文件夹里面的东西。链接只要不是指到项目的依赖文件夹里就不带；包里面更深的链接不检查。
  - 绕回主检出的依赖文件夹（npm 或 pnpm 的 workspace、`pip install -e .`）不链接：不然 worktree 里的测试跑的是主检出的代码，
    不是这次的改动。
  - 其他的都复制：最多 500 个文件，每个不超过 5 MB，合计不超过 50 MB。
  - **可能有密钥的留下不带**，看名字（`.env`、`*.pem` 等）也看内容：在那里干活的可能是别家公司的 AI。
    要用到这种文件的测试在 worktree 里过不了；收下以后，在你自己的检出里跑那一条。
  - 点了名但没带上的，开工时打印、告诉子智能体，并写进回执的 `not_brought`；运行照常进行。Windows 上建链接要开「开发者模式」
    （或用管理员身份）；没开就不链接依赖文件夹，并说明。
  - `[check] baseline` 和 `sensitivity` 用的干净副本也带上同样的文件，照干活之前的那份名单带。
- 新 worktree 里先跑一条准备命令，再让 AI 开工（实验性：只用替身 AI 工具试过）：`ccx project prepare "npm ci"`。
  `ccx project prepare` 看现在是哪条，`--off` 停掉。**没设就什么都不跑**，和以前一样。
  它管整个仓库：在一个 worktree 里设，每个新 worktree 都跑，裸仓库也行。
  - 这条命令记在 ccx 自己的文件夹里，不在项目里，所以仓库里的东西打不开它。子智能体设不了；和你说话的那个 AI 来设时，
    会先问你或告诉你，和别的「让更多事自己发生」的设置一样。
  - 它在新 worktree 里跑，和验收命令一个跑法：检查拿不到的密钥它也拿不到，最多 15 分钟，`ccx stop` 能停，`ccx stop --all` 会点名它被停时留下的还在跑的程序（到 15 分钟超时的不点；Windows 上连它们一起停；macOS 自带的程序，如 `/bin/bash`，以及 `ccx stop` 在 AI 之后也找不到的那些，点不出名）。它打印的东西留在这次
    运行的文件夹里：`prepare.stdout.log` 和 `prepare.stderr.log`。
  - 没跑成就不让 AI 开工，不花额度，并说出命令打印了什么。单子里的件留在原位等着。新 worktree 留在那里给你看，
    `ccx project prune` 会列出它。给这一次运行的同意到这时已经用掉了。
  - 命令改了 git 没忽略的文件，也一样不开工：不然会被当成 AI 干的活一起提交。`npm install` 可能改写锁文件，`npm ci` 不会。
  - 新 worktree 会落在这个项目的某个检出里面时不能用：设了 `worktree.location = "inside"`，或者你在主检出里面的 worktree
    （`.claude/worktrees/...`）里启动 ccx。`npm ci` 这类命令也会往上层文件夹找项目，分支里没有 `package.json` 时，会清空主检出的
    `node_modules`。这时不让 AI 开工；用 `ccx config set worktree.location` 指定一个外面的文件夹就行。
  - 直接写 `pip install`，装到哪里和你平时一样：装进当前打开的那个环境，不是装进 worktree。要在 worktree 里单独建一个，
    写成一行：`python -m venv .venv && .venv/bin/pip install -e .`（Windows 写 `.venv\Scripts\pip`）。这样写时，项目里任何脚本变了都会再问你一次。
  - 单子里接着「还没人收下的件」往下做的那一件（`ccx q nod`），命令在它们的成果上跑。它们改了依赖清单（锁文件、`requirements.txt`、
    `package.json` 里的依赖这类，或命令本身写到的文件），就不跑：先看过、收下那几件。只有这一件等着，别的件照做。
    用 `--from-branch` 时分支是你自己点名的，它的依赖清单不比。
  - 命令背后的东西和你设的时候不一样（它启动的脚本被改过，或这条分支上是另一个），就不跑，AI 也不开工。提示会写明哪里不同，
    以及怎样按那边的样子同意（`--cwd` 写那个 worktree）；你以前同意过的，在别的分支上照样算数。
  - `npm ci`、`yarn`、`pnpm install`、`uv sync`、`pip install -e .` 这类安装命令，只看它们会启动的项目自己的东西，项目里每个能安装的文件夹
    都算：`postinstall` 这类脚本、`setup.py`、`pyproject.toml` 里怎么构建、`.npmrc` 这类设置，以及这些里面写到的文件。这类脚本启动的
    工具可能再跑项目里别的脚本时（`turbo run build`），那些脚本也算。不看的：那些文件又加载了什么，setuptools 从哪个模块取版本号（`attr`），锁文件、依赖清单或 `requirements.txt` 改了以后装的是哪些包、从哪里下载（接着单子里还没人收下的件做时除外，见上面）。
  - 命令留下的还在跑的程序（比如构建用的后台程序），按 AI 自己留下的算：AI 被中途打断时，它没结束前，单子不会再开这一件。
  - 在那里会告诉 husky 和 simple-git-hooks 别装 git 钩子（`HUSKY=0`；用真的 npm 和 husky 9 试过）。别的装钩子的工具会让 ccx
    先停住这个仓库，等你看过，和验收命令改了钩子时一样。
  - 给 `[check] baseline` 和 `sensitivity` 用的干净副本里不跑它：检查在那里没过，就写 `unknown`。
  - 设了这条命令，`.worktreeinclude` 里点名的依赖文件夹就不链接了：`npm ci` 会顺着链接把主检出里的清空。其他文件照带。
  - `ccx run --worktree --dry-run` 会显示它。接着做的运行留在原来的 worktree 里，只有上次没跑成才再跑一遍。
- 子智能体不能再派子智能体（看 `CCX_DEPTH`，也看这条命令上面的进程）。`[defaults] max_depth = 2`（实验性：只用假智能体 CLI 核对过）允许它再派一层，这时任务开头会写明：只能用 `ccx run` 派，还能派几层。只读任务和带 `--no-subagents` 的，照旧写不许转派。别的权限 ccx 不会替你放开：按出厂设置，Claude 子智能体不许运行 `ccx`（要在 `[permissions.claude] write` 里加 `Bash(ccx:*)`），Codex 的沙箱也不让 `ccx run` 写 ccx 自己的文件夹、不让联网。被拒时，开头的话让它自己做那一部分。
- `ccx sync` 默认只预演。真改时每个被改的文件当天先备份一次。Codex 的 `config.toml` 只追加一个带标记的 hook 块，写入前先用 TOML 解析器检查。MCP 一律通过两边官方 CLI 添加。
- 不读取、不复制任何账号凭据。
- 子智能体启动时不带别家的登录：按固定的变量名单（`ccx/childenv.py`），默认开。原生 Claude / Codex / dsh / Gemini 子智能体保留自家的；接第三方模型的运行（以及主导跑在第三方模型上、且 ccx 认得出它的地址时起的 Claude 子智能体）一家的都不带。run.json 每次尝试记下用的哪条规则（`env_rule`）和扣掉的变量名（`env_withheld`）。
- 接第三方模型的运行（包括没有 `env` 表的自定义 provider）不从你的 Codex `config.toml` 取变量名：名单上的 key 名（别家 provider 的，或 `OPENAI_API_KEY`）只写在那里的，也要写进这个 provider 的 `env` 表（provider key 也可以用 `security.env_pass` 放行）。
- 名字在 `[providers.*]` 里就算第三方模型，有没有写 `env` 表都一样：怎么启动、给它什么、花费和额度记在谁名下，都只看这一条（#954）。`env` 和 `args`（走 `claude` 命令行的看有没有 `--settings` 文件）都没说用哪个服务器和密钥的，启动前就拒绝：把地址和密钥写进它的 `env` 表。走 `codex` 命令行的，服务器由 `args` 里的 `-c model_provider=...` 选（照 `[providers.deepseek-codex]` 写）；没有它、`env` 里也没有自己的 `CODEX_HOME` 的，同样拒绝。其实想用那个工具本身，就写 `--to claude` / `--to codex`。
- 走 `codex` 命令行的服务商，可以设成用 Codex 的 OpenAI 登录（写了 `requires_openai_auth = true` 又没有自己的密钥，或只给了 `CODEX_HOME`）。这是你自己选的，照常运行；启动前在 stderr 说一句用哪个文件夹里的登录（环境里有 `CODEX_API_KEY` 时它优先，就写它）、发到哪个服务器，`run.json` 里记在 `provider_login`（#954）。依据是 `args`、那个文件夹的 `config.toml` 和 `--profile` 点名的配置；`CODEX_HOME` 是相对路径时不读这些文件，可能没有这句。
- `ccx relay continue --launch` 起的新主导按同一个 CLI 的原生子智能体清理，启动记录里记同样两个字段（[接力](relay.zh.md)）。
- `security.env_pass` 写要照样传下去的变量名：`ccx config set security.env_pass "GEMINI_API_KEY;ZAI_API_KEY"`（整个名单被替换；只写变量名，不支持通配符；对所有子智能体生效；`env_scrub = false` 时 `env_pass` 不起作用，那时本来就按原来的方式继承）。接第三方模型的运行和第三方主导起的 Claude，拿不到这样放行的 Claude / OpenAI 登录和地址。子智能体里的任务或 MCP 服务器要别家的 key（比如在 Claude 子智能体里跑调 OpenAI 的测试）就写在这里；不写的话，这类测试可能静默跳过。
- 验收命令（`--check`）一家的 AI 登录都不带，干活那家的也不带：它跑的是子智能体刚写的代码。地址、`GH_TOKEN` 和名单外的变量照旧。验收没过、输出又提到登录，或者过了但输出点到其中某个变量名时，回执会说明这一点和怎么放行（`check.login_hint`），免得当成代码坏了；验收记录里有去掉的变量名（`env_withheld`）；输出点到变量名的，留存的输出里多一行，说是 ccx 去掉的。验收真要调 AI 服务的，把变量名写进 `security.env_pass`；没有密钥就跳过的测试，现在在这里也会跳过，验收可能少了它们照样通过。只用假密钥验过。
- 验收以你的权限运行。跑完后 ccx 自己的设置、暂停记录、批准记录或排队记录和跑之前不一样（比哪些文件见 `ccx/own_files.py`），这次结果就不算（`check_broken`，`check.own_files_changed` 点名文件）；活不用重做，只要再跑一遍验收；期间多出来的批准会提一句（`check.own_files_longer`）。这是发现得了，不是防得住（[威胁模型](threat-model.zh.md)）。同样这些文件，加上这台电脑上的主线和以前的活的记录，整件活前后也各比一次（`changed_outside`，[看哪些](threat-model.zh.md#只有你能定的事)）。不是 pytest / unittest 的验收，回执会列出子智能体写过或改过、验收又可能跑到的文件：命令里点名的、命令背后的 `Makefile` 或 `package.json`，以及测试。
- 原生 Codex 还会拿到你的 Codex `config.toml`（`CODEX_HOME` 下，没设则 `~/.codex`）里任一 provider 的、或它命令行上的 `env_key` / `env_http_headers` 指到的变量；选用 Amazon Bedrock 时拿到 `AWS_BEARER_TOKEN_BEDROCK`。不读：任务目录的 `.codex/config.toml`、相对路径的 `CODEX_HOME`、profile 文件，以及用 `--ignore-user-config` 启动 Codex 的运行（低推理强度）里的用户配置。解析不了的配置什么都不额外放行，并给一行告警。已知代价：只在单独的 profile 文件（`<名>.config.toml`，用 `--profile` 选）里选了 Bedrock 时，要自己把 `AWS_BEARER_TOKEN_BEDROCK` 写进 `security.env_pass`；回执不会点名它。
- 没做完的运行（额度、超时这类除外）在回执里点名扣掉的 Gemini 和各 provider 的 key，从不点名 Claude / OpenAI 登录：原生子智能体给出 `security.env_pass` 的完整命令；接第三方模型的运行在那个 provider 的 `env` 表里加 `NAME = "$NAME"`（它会发给该 provider 的服务器；别把你自己的 Anthropic 或 OpenAI 登录写进去）。`ccx config set security.env_scrub false` 对所有运行恢复原来的继承方式（run.json 记 `env_scrub: "off"`）。只用假 CLI 验过。

### 写入运行前后的副本

`ccx undo` 靠的是 ccx 在 git 项目里开工前存的一份副本。以前 git 大约两周后会把它清理掉，旧的运行就撤不回来了（#1872）。
现在不会：每份副本是项目自己 git 文件夹里的一个小包，旁边放一个 `.keep` 文件，`git gc` 和 `git prune` 都不碰它。没有分支或标签指向它，
所以 `git log --all`、推送和拉取都看不到。

- 一份副本是整个文件夹：git 管的文件按磁盘上的样子存，新文件也存。git 已经有的内容不另占地方；超过 50 个包会合成一个
  （已被 `git maintenance` 编进 git 自己包清单的除外）。
- 运行结束时，撤回要对照的那份状态也会留下：隔了几周再 `ccx undo`，还分得清哪些是运行之后*你自己*改的。
- **要么整件撤，要么一个字不动。** `ccx undo` 不会只撤一半。同一个文件后来又被你或后面的运行改过，只要改的是*别的行*，照样撤：只拿掉这次运行改的，后来改的一行不少，
  这样的文件列在 `joined`（留下的还能不能用没人检查过，自己跑一遍测试）。后来改到同一行或紧挨着的行、在它新建的文件里写过东西（只改了换行也算，`git diff` 看不出来；文件还没交给 git 时才比得出；`git stash -u` 再 `pop` 也可能改掉换行）、不是文字的文件、分不清换行是谁改的（原来两种换行混着、后来整份存成一种）、在 `.gitattributes` 里另设了规则的（`merge`、`filter`、`ident`、`working-tree-encoding`），或者有一个文件没法稳妥地放回去
  （现在的内容存不下副本、git 暂存区变了、文件读不了），它就什么都不动，点名是哪些文件、为什么（`changed_since`、`refused`），不记成已撤回，退出码 2。做到一半停下的（文件被别的程序占着、磁盘满了、按了 Ctrl+C），已经做的都放回去；有放不回的就点名，退出码 3。
  后面有运行接着它做的，会写明按什么次序撤才能都撤掉。别人改的、这次运行没碰过的文件不妨碍撤，保持原样（`left_alone`）。
  运行新建的文件，你后来只是放进 git（`git add`、提交）、内容没变的，一起撤；你在里面写过东西的不撤。`--wrong` 说的是活干得对不对，不是文件：因为后来又被改过、或没有东西可撤而没动时，照样记下；因为别的原因没撤成的、用 `--grant` 的不记（那时用 `ccx verify RUN --ok 0`）。
- 有两种文件只点名、不挡住别的，不然这次运行就永远撤不了：ccx 没有副本的（`cannot_undo`：像密钥的、超过 20 MB 的），和让 git 别看的（`hidden_from_git`）。退出码也是 2。
  项目里面的另一个 git 仓库也一样，运行新建的也算（`left_ignored`）：git 说不出里面有什么，所以撤回从不搬动它。确定是运行之后才有的，只列在 `left_alone` 里，不算没撤全。
- `ccx undo` 撤的是运行自己的副本（`--worktree`），回答里会写明（`only_its_copy`）。ccx 把改动收进项目以后（`ccx q accept` 或 `ccx autonomy merge`，单独收的或随同一副本里后来的运行一起进去的），
  `ccx undo <运行编号> --apply` 就从项目里撤：在收进去的那个分支上多一个提交，把那次合并带进来的全撤掉（同一件活的另外几次运行也在里面，列在 `with`），别的一点不动。
  之前和之后进来的都留着，历史不改，不推送，副本也不动。不加 `--apply` 时，回答列出会改哪些文件（`files`）。撤完不会替项目跑检查；`built_on_it` 点名队列里接在它后面做的活；`will_not_go_on` 点名同一份副本里会改文件、在等额度恢复的后几轮：到点时还没放回来，它们就不会自己接着做（docs/go-on.zh.md）。
  队列里这件活回到「没收下」，等它的活继续等；再收时 `ccx q accept` 会说怎么要回来（对新提交 `git revert`，编号在回答的 `commit` 里）。`--wrong` 等真撤掉了才记判定。有文件正被别的程序开着、没能删掉或改回去的，在 `left_on_disk` 里点名：分支上已经没有了，文件夹里还在。
- 这些情况不撤，`in_project` 说明原因：项目里有没提交的改动；后来又改过同样的地方；项目停在别的分支，或合并、变基、收下做到一半；有运行正在项目文件夹里写；收进去的只是它接着的前一次运行（会点名）；分支受保护（`main` 之类）；
  那次合并还带进了别的活或子模块；里面的文件后来改过、又在 `.gitattributes` 里设了自己的合并方式（`merge=`）；收进去过不止一次；带了 `--piece`；git 低于 2.40。git 自己做到一半停了（磁盘满、文件写不进）时，会点名哪些文件已经改了、怎么放回去，下次 `ccx undo` 也会说。认得出是哪一次合并时，`take_out` 给出手动撤的 git 命令。手动合并或手动拷过去的，ccx 没有记录（合并后说过 `ccx verify <运行编号> --ok 1` 的，会认出来记上）：照常退副本，项目文件夹里还和运行改完一样的文件在 `still_in_project` 里点名。
  不动的时候，`--apply` 的退出码是 2。带授权的和页面上的撤回从不动项目，只说要在终端里打 `ccx undo`。
- 放回的文件和开工时逐字节一样，不管 git 会写成哪种换行（`core.autocrlf`、`eol=`），放完再读一遍核对。说不准的也放回，并点名
  （`not_compared`）：内容回来了，换行是 git 写的那种。会这样的有：旧版 ccx 开的运行、由 git-lfs 这类过滤程序写的文件、项目太大 4 秒读不完时两种换行混用的文件；超过 20 MB 的文件；开工时让 git 当作没变的文件；里面套着的仓库；开工时没能存下整个文件夹的，全都说不准。
  只是换行被改了的文件也一样放回，`git diff` 看不出这种改动。运行结束以后换行才变的，保持原样（`line_ends_left`）。
  让 git 当作没变的文件（`skip-worktree`、`assume-unchanged`）不放回；运行改过它就点名（`hidden_from_git`），这时页面上不能撤，要到终端里撤。
  Windows 上有一种看不出来：CRLF 的文件只有一部分行被改成 LF，改它的程序又把修改时间设回了原来的。
  只有在项目文件夹里或副本里撤才这样；已经合并、靠新提交撤掉的（见上面），文件由 git 来写。
- 开工前就有、git 没管的文件，也从那份副本里放回来，被运行删掉的也一样（`untracked`）；放回之前，现在的内容先存进 `.ccx/undo/<运行编号>/`。
  只想自己取回其中一个：先把现在的内容另存一份，再在项目最上层文件夹里运行 `git --literal-pathspecs -c core.autocrlf=false restore --source=<tree> -- <文件>`。
  git 会改换行符的项目，原样的内容在副本的第二份里（`events.jsonl` 里的 `exact`），先试那一份。
- 接着另一次运行做下去的（比如审查后的修改），回执的 `earlier_runs` 里带着前面几次说过的。前面有一次中途断了的，会写明它在 git 以外动了什么没人看过。
- `ccx config set snapshots.end true` 以后，运行结束时整个文件夹的样子也存一份，并记下改了哪些文件、
  这期间进来了哪些提交、其中哪些是当场提交的。运行和你共用一个文件夹时，那只是「干活期间改的」，不能证明是谁改的。实验性，默认关。
- `ccx show 运行编号 --full` 的末尾列出整件活的经过，从第一次运行到最后一次：谁开的工（你在命令行、你在网页上、哪家 AI，审查、返工轮和它自己接着做的是 ccx 自己）、
  每次是哪家做的、每次检查、审查、谁叫停的、谁判的对错、谁放进项目、谁撤回的。用你给的批准做的，会写是哪一条批准。写着 `not known who` 就是真不知道：
  命令周围既看不出是人开的终端，也看不出有 AI。这只是记下来备查，不是证据：AI 也能在终端里打字。运行记录坏了，`ccx show 运行编号` 也还说得出经过（在 `what_happened` 里）。
  合并一批里单独重做的那一块，算它自己的一件活。
  旧版 ccx 做的运行没有这些；排队（`q-…`）和流水线（`w-…`）本身也没有，只有里面的每次运行有。
- 这些和两份副本都写在 ccx 自己目录里这次运行的 `events.jsonl`：这个文件只往后加，不放任务原文、回答和命令，只有名字、数字和代号，以及改动为什么没能放进项目（可能带 git 的原话）。
  崩溃写断的一行只丢它自己，`ccx doctor` 会说。一行里的名单最多 200 个，多出来的写有几个。
- 不存、只在运行记录里点名：像密钥的新文件（`ccx/keyfiles.py`）、超过 20 MB 的、不在这块磁盘上或读不了的、里面套着的另一个仓库
  （子模块里面不看）。开工前就点名；这次运行动了其中哪些，回执的 `copies` 会写，这些退不回去；`ccx undo` 会再点一次名。`.gitignore` 里写的，只点名像密钥的文件，
  整个被忽略的文件夹里面不看。项目自带过滤器在进 git 时会改写的文件（git-crypt、Git LFS），只存过滤以后的样子。
- 密钥文件已经 `git add` 但没提交时，它就在撤回要用的那份内容里。这时 ccx 不长期留那一份：回执会写明，撤回和以前一样大约两周内有效。
- 文件超过 5 万个，或 git 没有的内容超过 2 GB 时，不存整个文件夹，回执会写，撤回照旧。副本没存成的，回执也会写，活照干。
- **文件里写过什么，副本里就留着什么。** 把项目连 `.git` 文件夹一起打包、同步或复制（从本机路径 `git clone` 也算），旧内容会跟着走，从没提交过的文件也一样；推送不会。
  写在普通文件里的密钥认不出来，会照样存进副本。git 里已经有的文件，不管叫什么名字，也照样进副本、进 ccx 做的提交。
  像密钥的新文件两边都不进，但它的内容可能还留在 `.git` 里那些没人引用的
  对象中，等 git 自己清理（`git gc`，一般约两周后）才没有：ccx 要知道一次运行改了什么，得让 git 把整个文件夹收一遍。
  要把整个文件夹交给别人时，别带 `.git`，或从你推送的地方重新 clone 一份。
- ccx 从不删副本，总共超过 500 MB 时提醒你一次。想让 git 清掉：在 `git rev-parse --git-path objects/pack` 说的文件夹里，删掉内容以
  `ccx-snapshot` 开头的 `pack-*.keep` 文件，剩下的 `git gc` 会慢慢清。别删 `.pack` 文件：你自己提交的内容可能只存在那里面。
- 做不到的：开工时的那个提交后来被改写、又被 git 清理掉的，撤不回来；子模块里面和 Git LFS 的文件，只留 git 自己记的那些；
  没用 git 的文件夹见下一节。

### 没用 git 的文件夹也能撤回

出厂时，写入运行在没用 git 的文件夹里照样开工，但撤不回来。`ccx config set snapshots.no_git true` 以后，ccx 会先把整个文件夹存一份，
`ccx undo` 在那里就和在 git 项目里一样：运行改过、删掉、改了名的放回原样，它新建的文件挪到文件夹里的 `.ccx/undo/`；同样的地方你后来又改过，就什么都不动。
实验性，只用假 CLI 在 Linux 上测过。

- 副本不往你的文件夹里放东西，都在 ccx 自己的目录 `folders/<编号>/`，一个文件夹一处，里面的 `README.txt` 写着它是谁的。副本用 git 存
  （要装 git，不用把文件夹变成 git 项目），没变的文件只占一份地方。造出来的 2000 个文件（20 MB）：第一次存 0.6 秒，之后每次 0.3 秒，干 100 次活一共占 5 MB。
- **存不成就不开工。** 磁盘满了、没装 git、文件超过 5 万个或要存的超过 2 GB、ccx 的目录写不进去，都不会启动子智能体，并写明原因。给 `ccx run`、`ccx resume` 的一次性同意（`--grant`）不会因此用掉，过期前还能用，存到一半才出错的除外；给整个队列的那种照旧会用掉。
  `ccx run --no-copy`（`ccx resume --no-copy`）可以硬要开工：回执会写明这次退不回去，`ccx undo` 也会这么说。接着它做下去的（审查后的修改、续跑）同样不存。排队、批量和流水线没有这个选项。
- 像密钥的文件、超过 20 MB 的、读不了的、指向别处的链接后面的（Windows 的目录联接）、里面套着的 git 仓库，不存。开工前点一次名；做完后回执写明其中哪些被动过，这些退不回去；`ccx undo` 的回答和页面的撤回框里再写一遍。
- 工具能重新生成的文件夹不存，也不提：`node_modules`、`.venv`、`venv`、`__pycache__`、`.tox`，以及 mypy、pytest、ruff 的缓存。空文件夹不记。
  文件夹里的 `.gitignore` 写了要忽略的，运行新建出来的这类文件，撤回后还留在原处。
- `snapshots.end` 在这里不起作用。运行把一个文件写到超过 20 MB 的，撤回时放回它原来的内容。
- 文件夹里包着 ccx 自己目录的，不碰 ccx 自己的记录；就在那些记录的文件夹里，不开工。
- ccx 从不删这些副本；一个文件夹的超过 500 MB 时，回执说一次。
- 只读的运行和 git 项目里的运行，和以前一样。

### 这个文件被哪几件活改过

`ccx show src/app.py`（把运行编号换成文件）列出改过这个文件的活，新的在前：当时让它做什么、谁做的、什么时候、是哪几次运行，改动后来怎样了
（收进了哪个分支、还在自己的副本里、撤回了）。靠的是每次运行开工前和做完时这个文件的内容，不是干活的 AI 自己报的名单。实验性，只用假 CLI 在 Linux 上测过。

- 在自己的副本里干、做完时文件和开工时不一样的，写 `yes`。下面几种写 `maybe (可能)`，并在 `why_maybe` 里说原因：直接在项目文件夹里干的
  （那段时间你或别的程序也可能动过它）；干活期间有碰过这个文件的提交进了它的分支，或者留下一个没做完的合并；只剩 AI 自己说改过。
  打开 `snapshots.end` 后，ccx 分得清那些提交里哪些是这次运行自己做的；没打开就写「可能」。运行从别的分支拿来、既没提交也不是普通合并的内容
  （`git checkout other -- 文件`、压成一次的合并、没提交的 cherry-pick）算它改的：ccx 看不出是从哪来的。
- 已经看不出来的运行（中途断了，或者在 ccx 开始存副本以前、又被 git 清理掉了，或者是从项目外层的文件夹派的）列在 `not_checked` 里，还在干的列在 `still_running` 里。
- 只看经 ccx 派的活。你自己改的、在各家软件的对话里直接改的，看 `git log --follow -- src/app.py`。
- 只说到整个文件，不说到哪一行。改过名的文件有两个名字，旧名字要另查一次。只改了执行权限的不算。
  被 git 忽略的文件和 ccx 自己的 `.ccx/` 查不了，会直接说。查的时候不联网：只下载了一部分的仓库（partial clone）里，可能只答得出「可能」，也可能漏掉。在一个提交都没有的仓库里开工的活，文件夹搬走以后就查不到了。
- 文件已经删了、在子文件夹或副本里问、没用 git 但 `snapshots.no_git` 存过副本的文件夹，都能查。

## 角色表：一次指定，一句话派活

[English](features.md#role-table-assign-once-delegate-in-one-sentence)。默认 `[roles]` 为空，不带 `--role`
时继续使用原路由和原输出。角色名可自行增加，例如 `plan`、`build`、`review`、`test`、`lead`、`fix`、`analyze`。

```toml
[roles]
build = "codex:gpt-6.1-sol:auto"
review = "other:auto:auto"

[roles.defaults.build]
mode = "write"
worktree = true
review = "on"
check = "python -m pytest -q tests/test_parser.py"
```

全局写在 `<hub>/ccx/tiers.toml`；项目 `.ccx/roles.toml` 使用同样的 `[roles]` 格式，优先覆盖角色用谁；
它写的默认值只在更严时才算（见下）。
角色名以字母开头，可含字母、数字、`_`、`-`；`defaults` 为保留名。支持的默认值是 `mode`、`worktree`、
`review`、`check`，没有隐式开启项。显式旗标始终优先，包括 `--no-worktree`、`--review off`、`--mode read`、
`--check`。`--to` 显式指定另一家时，也解除原角色的模型限定；仍可用 `--model` 明确指定。
argparse 接受的缩写（如 `--che`）具有相同优先级，`route.explicit_flags` 保存完整旗标名。
`roles set/unset` 保持角色节之外的字节不变，包括 `[[tools]]`、`[[jobs]]` 等数组表。
ccx 派出去的 AI 不能执行 `ccx roles set` 和 `ccx roles unset`；你用来主导的 AI 执行了，下次开工会告诉你。

**项目文件只能让一次运行更严。** 它跟着仓库来，所以 `mode`、`review`、`worktree` 三项只采用不比你自己的默认值松的
（你没设就和 ccx 不设时比）：`mode = "read"`，把审查从 `auto`、`off` 改成 `on`，`worktree = true`。更松的不采用：
`ccx roles` 列在 `looser` 里；这次运行因此和它要的不一样时，stderr 和回执会说一句。你确实想要，就在命令里写明，或写进
hub 的文件。角色用哪家、哪个模型仍可以由项目定。

**check 的执行权限**：验收命令在 ccx 主机 shell 中执行，不在子智能体沙箱里。项目 `check` 保留在 `defaults`
中供查看，并注明来源，但不自动采用；`effective_defaults` 只保留已配置的全局 check。CLI 提示、收据和 UI
预览会标明被忽略的项目来源。审阅项目命令后，可显式传 `--check`，或把可信默认值放在 hub。模板只附实际采用
的 check，UI 的一般确认不会启用项目提供的验收命令。

- 格式 `agent:model:effort`，三段均可写 `auto`。固定模型、`effort=auto` 时，先用原五问、分钟估计或文本启发式
  给原任务定难度，沿用该 agent 选中的强度，再替换模型。按 tier 路由时读取配置中 T1–T4 的 effort。不带五问
  仍使用原文本启发式。收据标“按难度”；升档保留角色指定的模型，提升强度。
- `model=auto` 使用原模型路由和“自己做”建议，agent 段仍限定候选；明确的 effort 覆盖路由强度。
  effort 的覆盖用于首轮，按 tier 升档仍从 T1 进入 T2（Luna 换到 Sol），不会固定首轮模型。
  `auto:auto:auto` 全走原路由。
- `other` 按本检出最近一次 `build` 运行确定另一家；没有运行记录时看 build 配置。`other:auto` 是
  `other:auto:auto` 的简写。历史包含已删除的 sibling/inside worktree；角色运行记录保留 `source_cwd`，
  按最后实际执行的 attempt 确定 build 厂商，避免配额换家后仍按初始派发对象安排审查。
  只考虑已安装且额度可用的其他厂商 CLI；没有合适的另一家时，退回 build 厂商的
  不同配置模型，并在收据说明。连不同模型或本家 CLI 都没有则拒绝。角色不会绕过总开关、预算和 autonomy。

```text
ccx roles
ccx roles set build codex:gpt-6.1-terra:auto --project
ccx roles unset build --project
ccx route --role build --b 5 "实现解析器"
ccx run --role build "实现解析器"
```

`roles` / `roles show` 显示合并表及逐项来源。`set` / `unset` 默认改全局，`--project` 改项目；删除覆盖后显示
下层配置，已有 defaults 保留供复用。关闭方法：删除两个层级中的角色赋值。

合并后的角色表为空时，stdout 保持 JSON，stderr 另给三行可复制的 `roles set` / `run --role` 示例，
并提示 `--project` 写入项目级配置。有角色时输出不变。

可选模板 `.ccx/briefs/templates/build.md` 中写 `实现：{task}`，并填写明确的“只动”范围。只替换字面量
`{task}`，JSON 和代码的其他花括号不受影响；模板里没有它，任务就接在末尾。指到项目外面的模板（链接）不读，
ccx 会说一声。简报里写明任务前后的话来自哪个文件，并说明它们不能要求任务以外的事。展开后自动附项目 `AGENTS.md` 路径、范围提醒和实际 check。
显式 `--brief-file` 视为完整简报，不套模板；没有模板就原样传任务。路由先看原任务，模板套话不抬高难度。

UI 对话框的“按角色”按钮行，每个合并后角色一个按钮。点击只预填 `ccx run --role <name>`；预览显示模板与
默认值，仍需第二次确认。沿用 60 秒一次性 nonce、4000 字限制、同源与 token 校验、`via=ui` 审计。确认前若
配置或模板改变，要求重新预览。`GET /api/roles?project=<页面已知项目id>` 只读，改配置用 CLI 或 TOML 文件。

运行记录和账本新增 `role`，普通运行记 null。角色派活的收据首行如：
`角色 build → codex gpt-6.1-sol high（按难度）`。只有出现角色运行时，report 才追加 role 列和按角色的总计。
`ccx roles --ability`、`GET /api/ability?by_role=1` 或 `?role=build` 把 role 作为能力表第四个可选分组维度。
沿用 #230 的 verdict 排除规则、中位数和 Unknown；公开 workflow seed 仍单列，不分配角色。能力表仍是建议，
用户指定的角色优先于建议，额度可用性仍限制候选。
route 解释完整显示 **角色 > 配额 > 难度 > 能力表（建议）**。固定模型的难度计算不会给真实任务额外写入
`no_ab`；显式 `--no-ab` 仍保留原来的评测排除语义。

### 参考角色表（示例，不写入默认配置）

下表来源是维护者在 **2026-11-01 P0-16 brief** 中报告的工作流使用记录，非本次新跑的模型评测。“实测过”仅
表示用过所列工作流，不构成留出任务上的模型比较；角色功能本身用假 CLI 离线验收。

| 角色 | 配置 | 实测状态与来源 |
|---|---|---|
| lead | `claude:opus:medium` | 实测过：本项目统筹；维护者 P0-16 brief，2026-11-01 |
| build | `codex:gpt-6.1-sol:auto` | 实测过：T2/T3 档，[#230](https://github.com/SUPERD6/relayline/pull/230)–[#233](https://github.com/SUPERD6/relayline/pull/233)；同一 brief |
| review | `other:auto:auto` | 实测过：Claude 第二轮审查抓到真 bug；Codex 审 11-01 四单均找出 P1；同一 brief 的观察记录 |
| test | `codex:gpt-6-luna:low` | 实测过：T1 工作流；[已有测量](measured.zh.md)与同一 brief |
| fix | `claude:fable:high` | **未测**：brief 报输入/输出 $10/$50 每百万 token、占 Claude 配额 2 倍，建议只放升档最后一级；这些价格和倍率本次未独立核实 |
| analyze | `codex:gpt-6-astra:medium` | **未测**工作流；[官方模型页](https://developers.openai.com/api/docs/models/gpt-6-astra)，2026-11-01 核对：上下文 1,050,000 token，最大输出 128,000 |

Codex 接受 `gpt-6.1-terra` 模型名；已核实价格和验证边界见 [实测记录](measured.zh.md#角色模型来源核对2026-11-01)。

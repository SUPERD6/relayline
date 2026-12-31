# 文档目录

[English](README.md) · 中文 · 回到 [项目 README](../README.zh.md)

每页一句话，分三组：新用户要看的、只讲一个开关或一个功能的、内部和历史记录。每页都有英文版（`x.md`）和中文版（`x.zh.md`），
只有决策记录例外，它在一个文件里中英对照。本页不移动、不改名、不删任何文档，只负责指路。

## 一、新用户先看这些

| 页面 | 内容 |
|---|---|
| [install](install.zh.md) | 安装、最初几条命令，以及从克隆出发、不需要任何凭据的走查 |
| [faq](faq.zh.md) | 常见问题，以及 relayline 和名字相近的项目有什么不同 |
| [settings](settings.zh.md) | 日常用的设置，一个一行；以及实测后不推荐的开关 |
| [advanced](advanced.zh.md) | 所有命令、选项和配置键集中一页，每项标明普通功能、实验性或已测 |
| [features](features.zh.md) | ccx 做什么、怎么做，逐个功能讲，并写明各自的局限 |
| [pipeline](pipeline.zh.md) | 一句话流水线（`ccx way --preset`，实验性）：配自己的阵容、先预览、停和续、花费上限、撤回 |
| [split-and-dispatch](split-and-dispatch.zh.md) | 一句「分工去做」：两种用法，以及你会看到的分工表 |

## 二、单个开关或单个功能

这些开关大多默认关；哪些默认关见[高级页](advanced.zh.md)。

| 页面 | 内容 |
|---|---|
| [api](api.zh.md) | 命令行、MCP 工具、网页共用的一个口：调用、字段、固定的词（试用中，还没做出来） |
| [acp](acp.zh.md) | `[acp] agents`（实验性）：走 ACP 来接一家智能体，和它自己的参数有什么不同，怎么对比 |
| [agent-modules](agent-modules.zh.md) | `[modules] on`（实验性）：写一个小文件再接一家 AI，打开时会给你看什么，验证分哪三级 |
| [swap-official-review](swap-official-review.zh.md) | （实验性）把审查交给 Codex 自己的审查命令，再换回来，ccx 一行不改 |
| [brief-check](brief-check.zh.md) | 启动智能体之前，对任务简报里的明显矛盾做的廉价静态检查和提醒 |
| [capacity](capacity.zh.md) | 「模型已满载」失败怎样和额度、认证、传输错误区分开 |
| [check-baseline](check-baseline.zh.md) | `check.baseline` / `check.sensitivity`：失败的 `--check` 在干净的树上重跑，看是不是本来就失败 |
| [walk](walk.zh.md) | `ccx walk`：审查之前把改过的网页照步骤点一遍，留截图（实验性） |
| [check-counts](check-counts.zh.md) | `--check` 命令什么时候算通过：测试跑了、没跑、看不出 |
| [check-shell](check-shell.zh.md) | Windows 上 `--check` 命令由哪个 shell 运行，以及不可信仓库用的 `check.no_cwd_exe` |
| [dispatch](dispatch.zh.md) | `dispatch.cheap_first`：有独立 `--check` 时，写任务先从更便宜的一档开始 |
| [git-pending](git-pending.zh.md) | 每次运行都记录的 `git_pending` 字段：冲突、没暂存的已解决路径、没收尾的 merge 或 rebase |
| [lead-slim](lead-slim.zh.md) | `lead.slim_small`：小任务时给主导会话更短的指引 |
| [review-contract-diag](review-contract-diag.zh.md) | `review.contract_diag`：审查前的离线契约诊断，不改任何判定 |
| [self-first](self-first.zh.md) | `routing.default self_first`：优先在当前对话里自己做 |
| [small-tasks](small-tasks.zh.md) | 小任务由你正在用的 AI 自己做，不外派；`routing.small_self_run`：AI 自己直接跑的 `ccx run` 也拦；`routing.strict_escalate`：无检查的写任务跳过最便宜的一档 |
| [late-review](late-review.zh.md) | `review.late`：现在没人能审的活先标上，之后自动补审（实验性） |
| [test-review](test-review.zh.md) | `review.mode tests`：独立审查员根据任务写测试 |
| [timeouts](timeouts.zh.md) | 每次尝试的 `defaults.timeout_sec`，以及超时的运行留下什么 |
| [go-on](go-on.zh.md) | 额度用完、重启、断电停下的活自己接着做（实验性，默认关） |
| [user-words](user-words.zh.md) | 把用户的原话带给子智能体 |
| [credential-guard](credential-guard.zh.md) | `security.credential_guard`：不让子智能体访问凭据目录 |
| [intake](intake.zh.md) | 用手机给主导派任务，或把 issue 当收件箱 |
| [board](board.zh.md) | 同一项目里打开的 Claude Code、Codex 和 DeepSeek 会话互相写消息 |
| [shared-context](shared-context.zh.md) | 一份简短的「这个会话最近在做什么」摘要，不用读对方的窗口就能传给其他工具 |
| [relay](relay.zh.md) | 额度接力（实验性，不推荐：改用 `ccx run --carry-on`，也是实验性的）：一边用完额度，换另一边接着做 |
| [relay-demo](relay-demo.zh.md) | 手动触发的接力演示（不是真的撞到额度） |
| [quota-event-log](quota-event-log.zh.md) | 记录一次真实额度事件的模板和步骤 |
| [demo-script](assets/demo-script.zh.md) | 自己录一段真实派活用的 60 秒录屏脚本 |

## 三、内部记录和历史

给维护者和贡献者看。它们写项目的状态、计划和证据，不是使用说明。

| 页面 | 内容 |
|---|---|
| [STATUS](STATUS.zh.md) | 一页：现在到哪了、接下来三件、有多大把握 |
| [STATUS-archive](STATUS-archive.zh.md) | 从 STATUS 搬出来的旧内容，好让 STATUS 保持一页 |
| [ROADMAP](ROADMAP.zh.md) | 计划、各阶段和门槛，以及计划为什么改过的记录 |
| [DECISIONS](DECISIONS.md) | 决策记录：日期、决定、原因、落在哪里（中英对照在同一张表里） |
| [DESIGN](DESIGN.zh.md) | 机制，按层讲，不含个人路径和数据 |
| [engineering-standards](engineering-standards.zh.md) | 改动、评测、回执和对外说法的长期规则 |
| [engineering-regressions](engineering-regressions.zh.md) | 用假 CLI 的回归测试覆盖了哪些路径 |
| [maintenance](maintenance.zh.md) | 停了一阵后重新接手 ccx：状态写在哪、什么没验证、怎样老实地跑评测 |
| [map](map.zh.md) | 取舍地图：什么时候把活交给另一个智能体划算，什么时候不划算 |
| [measured](measured.zh.md) | 已发布的实测及其局限，另见[研究报告](research/README.zh.md) |
| [threat-model](threat-model.zh.md) | 能影响智能体的文字从哪来、ccx 做了什么、哪些留给你 |

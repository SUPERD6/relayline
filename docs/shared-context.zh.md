# 共享工作上下文

[English](shared-context.md) · 中文

Claude Code、Codex、DeepSeek 各有各的上下文窗口，谁也读不到别家的；ccx 不假装它们共用一个。ccx 做的是一份
**共享工作上下文**：用代码（不调模型）从各家自己的会话记录里摘出“这个会话最近在做什么”，让另外两家能读到。送达有三条路。

| 在哪 | 另一家拿到什么 | 开关 |
|---|---|---|
| 派活（`ccx run`） | 主导最近的工作：用户最近几条要求、定下来的句子、主导的计划、改过的文件、最后一条回复；每行带时间和来源；英文约 1–1.2k token（中文 5000 字约 2.2–3k token） | `--context auto\|on\|off`；auto（默认）= 只给可写任务；`[shared_context] run` |
| `ccx peek claude\|codex\|deepseek` | 只读地看这一家在本项目里最新的开着的会话（或 `--session ID`：没写明在本文件夹里打开的，比如文件夹改名以前的，只能这样点名） | — |
| 每轮 hook（`ccx turn`） | 自上次看过之后，另一家每家一行：它的用户要了什么、定了什么、改了哪些文件 | `[shared_context] turn = false` |

实验性，默认关：`[shared_context] dedupe = true` 时，“已经定下的事”里从上面某条“这个人要求”中切出来、且在那条里完整显示的句子不再重复；
主导后来说的决定即使字句相同也保留，别的不裁，大小上限不变。附上这个块的运行在 run.json 的 `shared_context` 里记它的估算大小 `est_tokens`，开了开关再记删了几句。显示几条按不去重的文本来定，所以开和关只差那几句重复（以及条目最少时仍超长、最后按字数截掉的那一截长短不同）。
等重跑 2026-10-25 那组 A/B 确认“一次做对”不降再开。

所有内容都标成**资料，不是指令**：块的开头这么写，子智能体的规则点名了它，主导的记忆块和项目 AGENTS.md（`ccx board --init`）
也再说一遍。子智能体做什么由它自己的任务和用户的指令决定，别的会话里的一句话不算数。

## 读什么

| 工具 | 文件 | 读的内容 |
|---|---|---|
| Claude Code | `projects/<文件夹>/<会话>.jsonl` | 用户消息、助手文字、Edit / Write / MultiEdit / NotebookEdit、TodoWrite 和桌面端计划工具；跳过旁支和压缩摘要 |
| Codex 0.164 | `sessions/**/rollout-*.jsonl` | UserMessage、AgentMessage、FileChange、update_plan、apply_patch |
| dsh 0.2.1-rc.3 | `~/.dsh/sessions/<文件夹>/<会话>/session.v4.jsonl.zstd` | user/message、assistant/message 文字、edit / write、todo_write |

每一行是这家的适配器用 `context` 指定的读取器（`ccx.context_share.Reader`），再加一家只要写它自己的读取器，这里不用改。
没有读取器的工具，`ccx peek` 会直说不支持，每轮 hook 不提它。

dsh 用 zstd 压缩会话文件，Python 3.11 标准库读不了。ccx 用 Node ≥ 22.15（`CCX_NODE`，或 PATH 上的 `node`）解，
或者用 dsh 自带的 Electron 当 Node 跑（从 `CCX_DSH_BIN` 指的启动脚本里找到）。两样都没有时，`ccx peek deepseek` 会直说。
Windows 上 dsh 的文件夹名重复整个项目路径，会超过 260 字符，ccx 用长路径名去读。
同一个 Node（Python 低于 3.14 时）也给 `ccx report`、`ccx stats --summary`、`ccx lead` 列表和 `ccx trial report`
解压缩的 Codex 会话（`ccx/zstdlines.py`，#904，实验性），所以 `CCX_NODE` 也影响它们；`ccx doctor` 会显示将选哪个解码器。

“定下来的句子”靠关键词挑：*decided, agreed, going with, from now on, never, must, instead of*，以及 决定 / 定了 / 约定 /
改成 / 不要 / 必须 / 以后。这是启发式：换个说法的决定可能漏掉，听着像决定的句子可能被挑进来。用户最近几条消息整条带上
（截到 500 字），所以漏掉的决定常常还在。密钥按 `ccx handoff` 的规则打码。

## 它不是什么

- 不是同一个上下文：每家仍只读自己的对话，加上这份摘要。
- 不是对话记录的拷贝：派活最多约 5000 字符，每轮 hook 约 400 字符。
- 不是指令：见上。
- ccx 自己派出的无头子会话不会被当成谁“开着的会话”（按运行账本排除；dsh 会话按开头的 ccx 子任务行排除）。

## 实测

见 [docs/research/2026-10-25-shared-context-ab.zh.md](research/2026-10-25-shared-context-ab.zh.md)。

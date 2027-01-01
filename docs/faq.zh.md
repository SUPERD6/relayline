# 常见问题和同类项目

[English](faq.md) · 中文 · 回到 [README](../README.zh.md)

**和同名项目不是一个东西：** relayline 原名 `claude-codex-bridge`，但不是 [CCB](https://github.com/SeemSeam/claude_codex_bridge)（`SeemSeam/claude_codex_bridge`，同时看、同时指挥多个代理的可见终端工作区），也不是 OpenAI 官方的 [codex-plugin-cc](https://github.com/openai/codex-plugin-cc)（只把活从 Claude Code 交给 Codex）。见[同类项目对比](#同类项目对比)。

## 常见问题

**多一个智能体，不是更费 token 吗？** 是的：实测的小任务里 token 是 3.3 倍；因为子智能体便宜，美元基本持平（比值 1.02），慢约 23 秒。派活省的是主导自己的请求（主导看到 ccx 验收通过就直接答复时，每个任务少 1 次）；只有主导每次请求都要重读很长的对话时这才值钱，而这一点目前是外推。主导如果再自己跑一遍测试，就是多花子任务的钱。很小的任务 ccx 会直接让你自己做（`delegated: false`）。钱主要花在主导每轮重读自己的对话上，所以 `ccx lead`、`ccx sum`、`ccx fresh` 管的是这一块。`ccx report` 用你自己的运行算差多少；`ccx trial` 做一周的正式对比。

**我用的是订阅，不是 API。** 花费按 API 价格折算，方便互相比较；看板也会显示每个工具的额度用在了哪里。一边额度用完了，任务会换到另一边（实验性：真的换成过一次，Antigravity 换到 Claude；其余只有替身测试）。

**让子智能体改文件安全吗？** Codex 的改动留在工作区沙箱内；Claude 的允许清单不是沙箱，它能跑的 `git`、`python`、`npm`、`node` 可以写到文件夹之外。不信任的仓库请用 `--worktree`（改动落在单独的检出里）或 Codex 子智能体。每次可写运行都会拍快照，可以 `ccx undo`（快照只覆盖任务所在的文件夹）。`--mode read` 在 Codex 上是沙箱；Claude 的只读是允许清单，加上每条命令执行前的检查（#706）和原来的部分禁止规则（#672），仍不是写入屏障（检查只按 bash 规则拆词，只在 Windows + Claude Code 2.1.316 上实测过，也盖不住仓库配置里会执行的程序，#682；见 [threat-model.zh.md](threat-model.zh.md)）。`--worktree` 能让 Codex 的改动（和 Claude 的 Edit/Write）不落到你的分支上，但 Claude 的命令行命令仍可能碰到别的文件夹，所以请看一遍 diff。详见 [SECURITY.zh.md](../SECURITY.zh.md)。

**第一件活停下了，给了一行带 `--kind first` 的命令，是坏了吗？** 不是。AI 会自己派活，要是派错了文件夹，就会改到你没打算动的文件。所以 AI 第一次在一个项目里改文件之前，ccx 要先问你本人；你答应过一次，这个项目以后就不再问。你在自己的终端里敲 `ccx run`，它当场问（`[y/N]`）。活是你的 AI 派的，那边没有人能替你答应，所以活不会开始，会给出一行命令，要你在自己的终端窗口里敲：

```bash
ccx held "文件夹" --kind first --ok
```

答 `y`，再让它把活派一次；这行命令三天内可以用 `ccx now` 再看到。只读的活不问；ccx 有这一问之前，就在那里做过能改文件的活的项目，也不问。（带别的 `--kind` 的 `held:`，那一行自己会说先看什么。）在网页上怎么问、怎样让它重新问，见[威胁模型](threat-model.zh.md)。

**怎么把 ccx 拿掉？** `ccx uninstall` 先列出会拿掉什么，`ccx uninstall --apply` 才真的做：钩子、标记好的那几段，以及同步时建的链接和 MCP 服务。它不删任何记录。输出的最后会列出还留着什么、在哪、怎么删：你的 hub 文件夹（每件活的记录和共享记忆都在里面，没另选过就是 `~/.ccx-hub`）和写着它在哪的 `~/.ccx/config.toml`、ccx 从 Claude Code 列表里收起来的对话（`~/.claude/ccx-archive`）、可能有现在的设置里没有的内容的备份、各项目里的 `.ccx` 文件夹，还有程序本身。记录都不要的话，列表里有一条命令能删掉（[一步步怎么卸](install.zh.md#怎么卸掉)）。程序最后删，用它写出来的那条命令（用 pipx 装的是 `pipx uninstall relayline`）。你自己放进 PATH 的 `ccx` 链接或小脚本认得出来的也会列出来，一起删掉：程序没了，它就打不开了。

**只读还是可以改文件？** 不加 `--mode` 时，ccx 按任务描述判断：说的是分析、解释、对比（analyze、review、explain……）就只读；要修复、添加、重构、改成（fix、add、refactor……）就可以改；判断不了时沿用原来的默认（可以改），并在结果里说明。`--mode` 永远优先。只读的子智能体发现必须改文件才能完成时，会停下并标成 `needs_write`，交回给你决定。它是清单（`ccx q`）里的小件时，你对后来那次改了文件的运行说没问题（`ccx verify RUN --ok 1`），这个小件就算完成。

**它操作的是聊天网页吗？** 不是。两边调用的都是工作模式（`codex exec`、`claude -p`），也就是你在终端里用的那个智能体，不是网页聊天。

**支持哪些工具？** **主导：Claude Code、Codex、DeepSeek（真机实测）。**DeepSeek 当主导有两种：DeepSeek Harness（`dsh` 0.2.1-rc.3，无头模式，派活给 Codex），或跑 DeepSeek 模型的 Claude Code（派活给 Claude）；ccx 从环境变量认出它，账本里主导厂商记为 deepseek。跑 DeepSeek 模型的 Codex 靠它的 config 或 `CCX_LEAD=deepseek-codex` 认出，没当主导实测过。Gemini CLI 和配置好的各家 provider 不能当主导。**子智能体：**Claude Code 和 Codex 两个方向；DeepSeek 经 Claude Code（真实任务校准过）、经 Codex（一个小的只读任务）、以 `dsh` 身份（只读、可写、续接都真跑过；Windows 上 ccx 也能自己找到 DeepSeek Harness 桌面版自带的 `dsh`）。Gemini CLI 已适配（社区），**实验性、未实测**；Antigravity CLI（`agy`，见[功能说明](features.zh.md)）是实验性的，用真账号跑过几次只读任务和几件可写的小活；Kimi、GLM、Qwen、OpenRouter 已配置，未实测。每家一个适配器（`ccx/agents/`），`ccx agents` 列出各自的能力（`unavailable` 写它在 ccx 里做不了什么，比如当主导、读额度）。只装了不能当主导的一家（只有 Gemini CLI 或 Antigravity CLI）时，`ccx setup` 照样走完，说明哪些用不了，派活在终端里用 `--to` 指定。加一家的方法见 [CONTRIBUTING.zh.md](../CONTRIBUTING.zh.md)（从 `ccx/agents/_template.py` 和 `tests/fakes/fake_template.py` 开始）。

**官方还是社区？** *官方*（Claude Code、Codex CLI）：每次发版都在适配器 `tested_version` 写的版本上真跑只读、可写和续接任务（发版检查）。*社区*（Gemini CLI、`dsh`、新加的适配器）：按命令行的 `--help` 和文档写成，用模拟程序测过；`dsh` 还真跑过（只读、可写、续接）。装的版本主次版本号和 `tested_version` 不一样时，`ccx doctor` 会给 WARN：官方的请先跑发版检查再用，社区的表示在这个版本上没验证过。

**我装了 OpenAI 官方的 [codex-plugin-cc](https://github.com/openai/codex-plugin-cc)，还需要 ccx 吗？两者怎么一起用？**
两个都留着。这里关于插件的说法是 2026-12-08 核对的（插件 v1.0.6），依据是它的 README 和源码；我们没有安装、也没有运行过它，所以两者一起用还没实测。

- **官方更省事或更好的三件事，直接用它：** Codex 原生代码审查（`/codex:review`、`/codex:adversarial-review`）、把整段对话转给 Codex（`/codex:transfer`）、安装简单。`/codex:review`、`/codex:adversarial-review`、`/codex:transfer` 只能人敲（命令文件里这么写，读源码得知），主导是 Claude 时只能建议你敲，自己调不了。
- **它不做的事：** 不跑你的检查（可选的审查闸门是读代码审查）；源码里没看到记 token 和花费的代码（没逐行读完）；不能撤销；只有 Claude Code → Codex 一个方向。
- **用 ccx 的时候：** 活要过了你的检查、出回执、记进账本（`ccx run --to codex --check "命令"`），要能 `ccx undo`，要反过来派或派给别家（其中一些还是实验性的，见上面的“支持哪些工具”）。
- **要知道的一点：** 装了插件后，Claude 可能自己把活派给 Codex（它的转发子智能体说明里要求主动使用；读源码得知，没实测）。这部分不经过 ccx：没有检查、回执和账本记录，`routing.mode off` 也管不到。`ccx report` 可能把它算成 Codex 主导的用量（推断，没实测）。

`ccx doctor` 发现装了插件时会说明什么情况用哪个。

**两个模型能直接讨论吗？** 能，有几种方式：`ccx ask` 问一次第二意见，`ccx resume` 在同一个子会话里追问，`ccx say --to codex --now` 把消息推进正在运行的 Codex 会话（在它两轮之间送到；桌面应用里还没实际跑过，`ccx send` 也可以），同一项目里开着的会话用留言板（`ccx say`）互相留言。选错代价高的决定可以用 `ccx discuss`：不同厂商的模型最多讨论 3 轮（一家出方案、一家挑错、一家裁判），轮与轮之间只传要点；主导开之前会先问你。

**在另一个项目里面的仓库里，我的队列、留言板、记忆或交接不见了。** 都还在。从 #1425 起，放在别的项目文件夹里的仓库用自己的一份；以前自己没有 `.ccx/context.md` 的，用的是外层项目的。
只要它自己还是空的，`ccx q`、`ccx board`、`ccx say`、`ccx reply`、`ccx mem add --project`、`ccx project`、`ccx inbox`、`ccx handoff` 和 `ccx fresh` 就会在标准错误输出里说外层项目的那份在哪，比如 `/work/outer/.ccx`。
以前在这里用过它的，到 `/work/outer` 里运行这条命令（有 `--cwd` 的也可以加 `--cwd /work/outer`）就能接着用；没用过的，什么也没少。

**运行记录 JSON 里的中文显示成 `���`？** 中文 Windows 上，Python 往管道打印时用代码页（cp936/GBK），读管道的工具按 UTF-8 解码就会显示成 `���`；ccx 写的文件本身是 UTF-8，没有坏。用 `ccx show <run>` 读，或者给跑你自己 Python 单行命令的 shell 设 `PYTHONUTF8=1`。ccx 读子智能体 CLI 的输出（stdout、stderr、Codex 的最后一条消息）时先按 UTF-8，不行再按本机代码页，解不开的字节保留成 `\xNN`，不替换掉（#335）。

## 同类项目对比

2026-10-24 查看（星数和日期来自 GitHub API，会变；自带子智能体一行的留出集数字是 2026-10-29 的）。细节、来源和哪些还没确认：
[docs/research/landscape.zh.md](research/landscape.zh.md)。

| 项目 | 做什么 | 星数 · 最近推送 · 许可证 | 和 ccx 的区别 |
|---|---|---|---|
| Claude Code 自带的子智能体（Task 工具） | Claude Code 把子任务交给自己的子智能体，用的是它自己的额度；不用装任何东西 | 自带 | 最接近的替代，第 3–5 轮在开发集上实测过，另有一次留出集实测（hc1，旧代码，2026-10-29）：做对的次数差不多；每次成功的花费第 3 轮内置 $0.069 对 ccx $0.071，第 5 轮内置 $0.114–0.202 对 ccx $0.116–0.135（精简做法的 builtin2 $0.114 比 ccx 的 r5h $0.135 便宜）；用时第 3 轮 41 秒对 63 秒，第 5 轮 276–316 秒对 236–267 秒。留出集（历史 hc1，旧代码；内置按默认用法，这次没有跑精简做法的 builtin2；10 题里有 5 题来自本仓库，可能对 ccx 有利，只看外部仓库的那一行见实测文档）：做对 27/28 对 29/30，每次成功 $0.103 对 $0.063，用时中位 123 秒对 61 秒；0.6.0 的复查（hc2）没有重跑内置臂（[实测](measured.zh.md)）。ccx 多给的：另一家的模型和额度、ccx 自己重跑你的 `--check`、另一家审查、账本、`ccx undo`。 |
| [openai/codex-plugin-cc](https://github.com/openai/codex-plugin-cc) | OpenAI 官方的 Claude Code 插件（2026-03-30）：让 Codex 审查、接活、把会话转给 Codex、管后台任务 | 3.45 万 · 2026-07 · Apache-2.0 | 只做 Claude → Codex，不选模型、不记花费。ccx 两个方向都做，另有按成本选模型、账本和主导成本。按设计可以一起用（命令和 hook 各是各的），但还没实测过一起用；装了它时 `ccx doctor` 会提示。 |
| [PAL MCP](https://github.com/BeehiveInnovations/pal-mcp-server)（`clink`） | MCP 服务器，把多家模型接进一个 CLI；`clink` 能启动另一个 CLI 当子智能体 | 1.18 万 · 2025-12 · Apache-2.0 | PAL 用 API key 接更多模型和工具；ccx 用两个 CLI 的订阅额度，按成功率和成本选，并用实际结果校准。 |
| [CCB](https://github.com/SeemSeam/claude_codex_bridge)（`SeemSeam/claude_codex_bridge`） | 可见的多智能体终端工作区，支持 16 类 CLI，代理间有消息队列，可随时接管 | 3,595 · 2026-10 · AGPL-3.0 | CCB 重在一起看、一起指挥多个代理；ccx 是无界面的派活工具，重在成本。名字相近，但是不同的项目。 |
| [sendbird/cc-plugin-codex](https://github.com/sendbird/cc-plugin-codex) | 跑在 Codex 里调 Claude Code 的插件（官方插件的反方向） | 226 · 2026-10 · Apache-2.0 | 只做 Codex → Claude。 |
| [umum-ai](https://github.com/umum-ai/claude-codex-bridge) / [Jayden-X-L](https://github.com/Jayden-X-L/claude-codex-bridge) 的 `claude-codex-bridge` | 在 Claude 里调 Codex 并可中途追加指令 / 双向互相审查 | 10 / 16 · 2026 · MIT | 各做一部分（插话、审查），不选模型、不记账。 |
| [claude-codex-memory-sync](https://github.com/DaizeDong/claude-codex-memory-sync)、[mycelium](https://github.com/conradomateu/mycelium)、[memorize](https://github.com/shakystar/memorize) | 在工具之间同步技能、指令、MCP 和记忆 | 1–31 · 2026 · MIT | 只管配置和记忆；ccx 的共享记忆是为派活服务的。 |

ccx 没有的：可见的分屏界面；子智能体干活途中追加指令（`ccx say --to codex --now` 或 `ccx send` 只能在一个开着的 Codex 会话两轮之间送到）；多家模型投票（`ccx discuss` 最后由一家裁判）；把整段对话搬进 Codex。ccx 还欠的：用真实的长对话主导测出来的节省
（见本页开头）。

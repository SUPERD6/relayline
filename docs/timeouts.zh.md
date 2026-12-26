# 单次尝试时限与阶段收据

[English](timeouts.md) · 中文

`ccx run` 和 `ccx resume` 已有 `defaults.timeout_sec` 配置，作用于每次 CLI 尝试（含重试）。
默认仍为 **1800 秒（30 分钟）**，不是所有尝试、检查和审查的累计时限。
通过现有配置命令调整；后续运行启动时读取配置：

```sh
ccx config set defaults.timeout_sec 2400
ccx config get defaults.timeout_sec
```

超时时，超时的那次 attempt 新增 `timeout_context`。只有运行最终 kind 为 `timeout`，运行记录和
`run`、`resume`、`show` 展示的收据才在顶层附上它。升级重试成功后，早先的超时证据留在原 attempt 内，顶层不带超时字段。
现有 status、kind、退出码、`result` 和 `files_changed` 含义都不变；原 `files_changed` 仍来自子智能体的结构化回报。
（因别的原因失败、没给出回报的运行，或中途换另一家做完的，`files_changed` 里还会加上 git 看到改了、回报里没提的文件，最多 30 个名字，其余只在 `files_changed_more` 里记个数；超时的运行不加，看这里，#1860。）

| `timeout_context` 内的新增字段 | 含义 |
|---|---|
| `files_changed` | 相对 Git 根目录的实际路径，通过针对原快照的 `git diff --name-only` 和 `git ls-files --others --exclude-standard` 获取，不读 diff 正文或未跟踪文件内容。含跟踪文件的修改、删除和新增未跟踪文件；排除运行前已有改动与 `.ccx/`。原目录和 worktree 都适用。没有 Git 快照或 Git 取证失败时为 `null`，表示 Unknown。 |
| `last_assistant_message` | 已捕获的 CLI JSON 事件流中，最后一条非空 assistant 文本。超过 4000 字符时保留末尾 4000 字符，以保留通常写在末尾的阶段结果。排除工具输出、推理和错误消息。未捕获到时为 `null`，表示 Unknown。 |
| `last_assistant_message_truncated` | 消息是否超过字符上限。 |

原有 `diffstat` 继续提供改动摘要。已有文件留在原处，供检查或用 `ccx resume <run_id>` 接续；
新增证据不把超时改判为成功。Git 证据沿用现有快照的限制（例如不含被忽略文件），不在 Git 之外递归扫描目录。

## 可选提醒（实验性）

```sh
ccx config set defaults.timeout_reminder true
# 恢复默认：
ccx config set defaults.timeout_reminder false
```

默认 **false**，派活文字保持原样。打开后，每次尝试的提示词写明时限（分钟与秒），要求接近时限时先写阶段结果，
包括改了什么、已经跑的检查和下一步。续接和重试也适用。这是**开始时的指令**，不是临近时限才发出的通知：
ccx 不向正在运行的 CLI 注入新消息。运行中注入支持情况为 **Unknown**；子智能体是否会遵从提醒也为 **Unknown**。
CLI 如果在输出 assistant 文本前被切断，就没有可恢复的消息。

证据等级：仅 **engineering check**，使用一秒时限和假 CLI；未真跑智能体，未测出收益。
保留所有命令、选项和原超时判定规则。

## 卡住检测（实验性，默认关）

```sh
ccx config set run.stall_minutes 5
# 恢复默认（关）：
ccx config set run.stall_minutes 0
```

`run.stall_minutes`（默认 **0 = 关**，可写小数）：子 CLI 这么多分钟**没有任何事件**（stdout JSON 事件流里没有新的一行），
就判定卡住，用与超时、`ccx stop` 相同的方式（`kill_tree`）结束整棵进程树。该次尝试和运行记为 kind **`timeout`**，
并带 `"stalled": true`，错误信息为 `stalled: no event from <agent> for Ns`。特意复用 `timeout`：现有超时规则全部照旧——
通常不升档（`dispatch.cheap_first` 下超时可能换下一档，卡住也一样）、不当作模型失败记入学习，照常留 `timeout_context` 并回收已花用量，`ccx resume <run_id>` 续接同一会话。
和到了时间上限只有一点不同：

**会换另一家接着做**，从现有的文件接，只在 `defaults.crash_fallback` 写了名字的几家之间换（出厂是 Claude 和 Antigravity），一件活每家只轮一次，
还是同一个花费上限；`--no-fallback` 时不换。要先确认卡住的那家真的停了：它的程序已经退出，它启动的程序都被结束或自己结束了（最多等 7 秒），
而且该看的 ccx 都看到了。确认不了就谁也不接，不换家也不升档，仍记为卡住的超时，`takeover.not_switched` 写明什么还在跑、什么没看到。
ccx 看不见的有两种：父进程早已退出，又换了环境变量、或环境不让 ccx 读的程序（macOS 自带的、别的用户的；Linux、macOS），以及由系统的别的服务代它启动的程序。
允许它自己再派活时（`defaults.max_depth` 大于 1），永远算确认不了：它派出去的活 ccx 没有逐个去追，所以不换。

设为 0（默认）时不启动任何新逻辑，收据与以前完全一样。

限制：只看子 CLI 的 stdout 事件流（各适配器都输出 JSON 事件流），不看会话文件（如 Codex 的 rollout）；
促成本功能的那次（#330）会话文件也停了。模型长时间思考、一直不出事件，看起来和卡住一样，
所以阈值要明显大于预期的最长静默（高 effort 的一步推理可能要几分钟）。一条很长的工具命令（构建、跑整套测试）
在结束前也不出事件，阈值还要大于任务可能跑的最长命令。设得太短，会把活从正在干的那家手里拿走，下一家跑到同一条命令时又可能被停。`ccx ui` 对卡住的运行仍显示通用的超时文案。

证据等级：仅 **engineering check**，使用三秒阈值和假 CLI；未真跑智能体，未测误停率。测出之前不要默认打开。

## 电脑睡着、断网、硬盘快满（实验性）

**睡眠。** 子智能体和 `--check` 的时间上限、卡住检测，都只在电脑醒着时计时：合上盖子一夜，既不会用掉上限，也不会被当成卡住。睡了多少秒记在
那次尝试（或验收）记录的 `slept` 里，是 `seconds` 的一部分。ccx 靠自己看钟晚了 30 秒以上来认出睡眠，所以电脑因为别的原因停住这么久，也同样处理。

**断网。** 一次尝试断了连接时，ccx 会去连一下各家 AI 的服务（直连，以及走这台电脑设的 http 代理），连上就关掉；只会发出服务的主机名，
不发登录信息，也不发任务内容。一家都连不上，过 5 秒再看一次（合起来最多 19 秒），还是连不上，这次运行就停下，
类别是 `env`：不换别家也不升档，因为换了也一样失败，也不会算成模型的失败。文件原样留着，网好了用 `ccx resume <run_id> --env-fixed` 接着做。
只有一家连不上时，和以前一样。Codex 没网时自己不会退出：它一直等，网好了就接着做，等不到就在时间上限处结束，回执里会写 `offline`。
这两种情况下，队列和 `ccx batch` 都不再开新的。
ccx 分不清时不会说「没有网」：用 SOCKS 代理时，派给别家服务商或[模块](agent-modules.zh.md)时，或环境变量让 Claude Code、Codex 去连你自己的地址（`ANTHROPIC_BASE_URL`、
`OPENAI_BASE_URL`：网关、本机的模型）时。防火墙只放行 AI 工具、不放行 Python，或代理、这类地址只写在工具自己的设置文件里时，
它可能说错，这时把它关掉。关掉：`ccx config set run.offline_stop false`。

**硬盘。** ccx 的文件夹、项目、临时文件夹所在的盘，剩余不到 `run.min_free_mb`（100）MB 就不开工，并说还差多少；这时什么都没发、没花，一次性的同意也没用掉。
0 = 不看。100 是估的，没有实测。

证据：只是**工程检查**。睡眠：让时钟跳 8 小时来测，没有真让电脑睡过。断网：在 Linux 上不登录、断开网络真跑过 Claude Code 2.1.358
（约 3 分钟后结束）和 Codex 0.164.0、0.180.0（一直等）；ccx 之后怎么做是用假 CLI 查的。Antigravity 没网时怎么说，还不知道（Unknown）。

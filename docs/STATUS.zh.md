# 进度

[English](STATUS.md) · 中文 · 更新于 2026-12-30 · 核对到 [60c4b8a1e](https://github.com/SUPERD6/relayline/commit/60c4b8a1ebff479230857eec0c557a50f6150323)

**已发布的仍是 0.8.2**（PyPI，tag `v0.8.2`；没有对应的 GitHub Release）。到 `60c4b8a1e` 为止，main 比这个 tag 多 2490 个提交
（[对比](https://github.com/SUPERD6/relayline/compare/v0.8.2...60c4b8a1e)），**都没有发布**。

**最近一次报告的真实运行：12 月 27 日，Windows。** 在 `b4081ee64` 上，ccx 把只读任务交给 Antigravity，收到了回复。
回执为 `UNVERIFIED`。这次没有验证另一端能否自动唤醒、接手写文件或通过独立检查。
当时的 Antigravity 版本和运行记录都查不到（12 月 30 日查了 `docs/`、`changes/`，以及提到 Antigravity 或这个提交的 issue 和 PR；没读那台电脑的账本）。
唯一来源是写这一页的人（[#2207](https://github.com/SUPERD6/relayline/pull/2207)），所以记下版本重跑一次之前，别拿它当依据。

供接手时读的一页，由统筹维护。历史见[归档](STATUS-archive.zh.md)；
改动见 [CHANGELOG](../CHANGELOG.md) 和[各 PR 记录](../changes/README.zh.md)；计划见 [ROADMAP](ROADMAP.zh.md)（追踪 issue [#528](https://github.com/SUPERD6/relayline/issues/528)）。

## 现在

- **已有能力。** 用 ccx 派活，运行选定的检查并查看回执和账本。手动接力仍是默认关闭的实验功能。
- **主线。** 队列拒绝形成循环的依赖（[#2173](https://github.com/SUPERD6/relayline/pull/2173)）。用量或耗时有缺项时，工作台会标出（[#2181](https://github.com/SUPERD6/relayline/pull/2181)）。
  快速入门说明了第一次改文件的确认、卸载预览和本地验收（[#2170](https://github.com/SUPERD6/relayline/pull/2170)）。这些是源码变化。运行状态见[主线检查](https://github.com/SUPERD6/relayline/actions/workflows/test.yml?query=branch%3Amain)。
- **额度接力。** 12 月 23 日的跨助手接力发生在写文件之前，缺独立审查。写到一半遇限仍待验证。
  [#541](https://github.com/SUPERD6/relayline/issues/541) 接续 [#526](https://github.com/SUPERD6/relayline/issues/526) 的对账工作。发布前的验证帖（[#554](https://github.com/SUPERD6/relayline/issues/554)）仍未定日期。
- **评测。** 第二轮共享上下文和记忆通过了原先的判据。先试低价助手的 B 组中断，结论为 Unknown。
  底线对照推迟。各项证据见[路线图](ROADMAP.zh.md)和[实测记录](map.zh.md)。

## 接下来三件

1. 在工作台上从选项目走到开工和复核。核对实际目标、启动中的任务、仍需修正时的提示（[#2174](https://github.com/SUPERD6/relayline/issues/2174)、[#2167](https://github.com/SUPERD6/relayline/issues/2167)、[#2175](https://github.com/SUPERD6/relayline/issues/2175)）。
2. 验证从指定分支开始（[#2176](https://github.com/SUPERD6/relayline/issues/2176)），以及任务忙时只排一次后续请求（[#2179](https://github.com/SUPERD6/relayline/issues/2179)）。重启后检查有无遗漏或重复。
3. 做完 [#1499](https://github.com/SUPERD6/relayline/issues/1499)。主线上 `ccx handoff --ack` 能记下交接已读、已接受或受阻及原因；`--wake`（默认关）给 Claude Code 或 Codex 会话的下一轮留一条提示，不会叫醒闲着的窗口。经 MCP 收到的回复从不算已接受（[MCP 交接](mcp-handoff.zh.md)）。还差两个真实客户端之间跑一次，目前只有自动化测试。锁定被测版本和验收条件，再比较结果。

## 验收清单

一个功能算做完，下面几项要分开写：
1. **测试全过**，其中有不改就失败的那条。
2. **CI 全绿：** PR 的必需检查（`ci-ok`、`personal-data`），合并后再看 main 的运行。
3. **独立审查：** 由没写过它的新 agent 审，每条意见都回复。
4. **真实环境跑过与否：** 跑过就写 CLI 版本和跑了什么；没跑就写明，并称为实验性。假 CLI 测试不算。

## 当前有效的决定和约束

- **2026-12-08 定下的**（维护者）：
  - 一句话流水线（[#917](https://github.com/SUPERD6/relayline/issues/917)）可以做：不主动要就不用，标实验性，检查命令不强制；方案是 issue 里的「定稿版第 3 版」评论；6 个 PR 都做（12-09 定），**不早于 12-13**。
  - 和 OpenAI 官方 codex-plugin-cc 并存，不换底层（[#930](https://github.com/SUPERD6/relayline/issues/930)）。
  - 安全和修 bug 不要一开始限制得太死，留出口。做宽的同时瘦身（[#919](https://github.com/SUPERD6/relayline/issues/919)）。（这两条由统筹转述。）
- **2026-12-11 定下的**（维护者）：
  - `ccx report`、`ccx stats --summary`、`ccx lead` 列表和 `ccx trial report` **默认**把 Codex 压缩过的旧会话算进去；用 `CCX_ZSTD_DECODER=none` 关闭；实验性；不加新选项（#904 选项 1，PR #1028；#904 下 12-11 的评论）。代价：30 天、90 天窗口显示的 token 和 AE$ 可能比以前多；升级后第一次运行可能很慢，之后读缓存，但每条请求仍逐条计价，历史多时仍比以前慢一些；「慢」提示要等第一个结果出来才打；Node 太旧时，缓存里已有的结果照旧算进去，没读到的文件按没读全上报（主导文件是其中之一的 trial 运行记 `unmeasured`），这和 `none` 不同。没通过内置两帧自检的 Node 算没有解码器（解码器自己按 zstd 帧走，因为 CI 上的 Node 22.23.5 只读第一帧；#995 决策行）。证据：决策文件写的是只有工程检查；那次只读实测的出处是 PR #1028 正文。
  - Linux 上验收超时或被停后，它起的、离开了验收进程组的进程**只报告、不结束**：验收 `tail` 里只写个数（可能偏少：丢了标记或读不到的进程会漏掉），进程号和启动时间写在记录的 `tree_job` 里；不加开关，因为什么都不结束（#959 三个选项里的第 1 个，PR #1024）。没选：结束它们（服务管理器替别人起的进程可能带着同一个标记）和只改文档。macOS 不变；Linux 上的行为只在 CI 里查过（PR #1024 正文）。
- **`ccx undo` 把运行结束之后才出现或改动的东西原样留下**（列在 `left_alone`；没有可用结束记录时同以前；2026-12-03 同意，#884），本次运行对这种文件的改动点名 NOT UNDONE。还原已跟踪文件前先备份（#869）；已跟踪路径变成目录（#872）或它的上级不再是真目录（#899）时拒绝执行。例外情形见[归档](STATUS-archive.zh.md#2026-12-05-的-statuszhmd2026-12-08-移到这里)。
- **12-09 到 12-11 合入的默认或行为变化**（`changes/*.decision.md` 里记着）：
  - `ccx undo <第一次运行>` 把只因多出未跟踪文件而断链的接续运行一并撤掉，不加开关（#942；维护者 12-05 同意）。代价：它现在也会碰到那个接续运行进行期间别的会话写的东西（新文件挪走，已跟踪文件先复制再还原）；运行**期间**别的会话写的内容和运行自己的改动分不出来。
  - Windows 上验收超时或停止时结束整棵进程树，含验收里起的构建守护进程；不加开关（#966；维护者 12-10 同意）。
  - `relay continue --launch` 和没有 `env` 表的自定义 provider 不再带别家登录；出口是 `security.env_pass` / `env_scrub = false`（#952；统筹按安全修复归类，沿用维护者 12-05 对同一开关的决定；这两条路径的行为变化维护者 12-10 已同意，由统筹转述；**决策文件里的六条代价没有逐条确认**）。
  - 没有决策行：要挪走的新文件在链接目录里时，`undo` 现在拒绝执行（#953）。
  - `ccx undo` 要读的未跟踪列表（本运行自己的）用不了时整个拒绝；只有之后运行的列表读不出时继续撤（这后半句：维护者 12-10 同意，统筹转述；前半句在决策文件里没有这样的记录）；代价：Linux 上本运行自己的列表里有非 UTF-8 文件名时仍撤不了（#964、#982；PR #985）。
  - `undo.json` 里的未跟踪列表改记真实名字；运行跨升级（旧版开始、新版续跑或结束）且仓库里有非 ASCII 或开头带空格的未跟踪文件时，可能一次性被判成「有改动」、chain_gap 为空（#980，PR #1004）。
  - 验收输出的管道由 ccx 自己的线程读；放弃等待后，Windows 读到 EOF 不留数据、POSIX 0.2 秒内关，同以前；「可能还有进程在跑」提示改看 `gave_up` 标记，读线程出错原样抛出，不伪装成放弃等待（#963，PR #984）。
  - `delegate.user_words`、`review.contract_diag` 只认常见的开关词；旧规则已存成 `true` 的值仍是 `true`（#975，PR #986）。`mem compact` 遇到坏行原样留下；`ccx reply` 的父消息没有发件人时报错（PR #989）。hook 的错误写进 `ccx/hook-errors.jsonl`，始终开启、不加开关（#971，PR #990）。带 ccx 标记的记忆分类名被拒绝，里面的换行变空格，空的记成 `general`（#1010、#1021，PR #1022）。
- **12-03 的默认行为：** 别的活进程刚占了会话时，`ccx resume` / `--seat` 退出码 3（#882）；账号用不了、价目表又没评过能力的模型如实报错，退出码 2（#883）；长对话提示的间隔每次翻倍（#881）。各自的限制见[归档](STATUS-archive.zh.md#2026-12-05-的-statuszhmd2026-12-08-移到这里)。
- **Claude read 模式收窄了，仍不是写入屏障**（#761、#767、#795、#768、#803、#806）。仍开着：`git` filter 驱动仍会运行（#765，只写明限制）；用户级 MCP 里能写文件的工具默认不在 deny 内（#778，可选开关 `read_deny_mcp_tools`）；#805、#777 没有真实运行验证；`git --output`（#650，真正的修复 #706）。`[claude_subagent] read_guard` **不在已发布的 0.8.2 里**。
- **花费分级线——超了先问维护者：** 每组超 $15 且每份预登记超 $50（两条同时超），或累计超 $450。出处：维护者批准的三层方案（2026-11-25），统筹转述。$450 是硬上限，到 $380 时统筹停下汇报（[ROADMAP](ROADMAP.zh.md)「预算」：截至 11-30 约花 $119）。
- 推送、合并、发版的授权，同机跑测试，改默认值，安全问题怎么报：见 [AGENTS](../AGENTS.md)。

## 把握有多大

- **真跑过（Windows，已登录的 CLI），在主线上、0.8.2 之后：** Claude Code 和 Antigravity 在突然断掉后互相接手，人为切断，每个方向三件小活；
  另有一次 Antigravity 真的用完额度，Claude Code 接着做完（12 月 23 日，`a43cb6ab`；[决定记录](../changes/crash-fallback-on.decision.md)）。
  Antigravity 做过只读审查和几件可写的小活（[功能说明](features.zh.md)「Antigravity CLI」）。更早的真实运行（部分写了版本）见[归档](STATUS-archive.zh.md#2026-12-11-的-statuszhmd2026-12-30-移到这里)。
- **只有假 CLI、测试和 CI：** 上面「主线」里点名的几项（#2170、#2173、#2181），和它们之前的两大轮修复
  （#2147、#2161，PR 正文写明没有对着真实 CLI 跑过）。测试通过不说明真实 AI 干活的质量。
- **未验证，以最近一次写下的为准**（12 月 23、24 日）：写到一半额度用完；Claude Code 额度用完换 Antigravity；接手之后的返修和续跑；
  Codex 突然断掉。12 月 11 日起就记着的：在 Linux 或 macOS 上用真账号跑 Claude Code 和 Codex。主导自己的对话在自己真的用完额度时换手：记录到 0 次。便宜先行和底线对照：**Unknown**。
- **这一页没有逐个看过** 12 月 11 日到 27 日合入的 PR。这里没点名的，不等于验证过。

已知问题见[未关闭的 issue](https://github.com/SUPERD6/relayline/issues)。

### 待本人验证

11 月 18 日到 12 月 11 日提出，这里没查到答复。原文见[归档](STATUS-archive.zh.md#2026-12-11-的-statuszhmd2026-12-30-移到这里)。其中 #888、#924、#954 已关闭（12 月 30 日查）。

- （11-18）选 2 到 3 个项目开始真实使用 ccx。
- （12-05）从 PyPI 做新手走查（#555）。验证帖（#554），要不要给 0.8.2 做 GitHub Release，下一次上传的日期。
- （12-05）桌面版里真的用完额度时，接力钩子会不会触发。在 Linux 或 macOS 上用真实 Claude Code 验证只读模式。
- （12-05）肥上下文诊断的预算，要不要跑底线对照。`PYTHONUTF8=1`（#335）。用你自己的 `~/.codex` 做 Codex 登录文件保护的真实检查（#289、#352；会在那里加持久 ACL）。
- （12-09）试一次 `/codex:rescue`（#930）。逐条看 #952 的六条代价。
- （12-11）决定 #976（`config set` 的范围检查），以及 CI 要不要加 Python 3.14。

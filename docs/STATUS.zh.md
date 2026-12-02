# 进度

[English](STATUS.md) · 中文 · 更新于 2026-12-01 · main 在 `d5f20d74`；**0.8.2 已上 PyPI**（tag `v0.8.2`；2026-12-01 `pip index versions relayline` 列出 0.8.2 和 0.6.0）；该 tag 之后 main 又合入 30 个提交，**未发布**；GitHub Release 页仍停在 0.7.0

供接手时读的一页，由统筹维护。历史见[归档](STATUS-archive.zh.md)；
改动见 [CHANGELOG](../CHANGELOG.md) 和[各 PR 记录](../changes/README.zh.md)；计划见 [ROADMAP](ROADMAP.zh.md)（追踪 issue [#528](https://github.com/SUPERD6/relayline/issues/528)）。

## 现在

**今天能做什么（PyPI 上的 0.8.2）：** 让 Claude Code、Codex 或 DeepSeek 把任务交给另一个，由 `ccx` 自己运行你选的检查，给回执、记账，共享上下文和记忆，运行可续跑。跨厂商手动接力（默认关、实验性）：手动保存的交接包带目标和明确的 `--check`；手动启动的新主导在 2026-11-29 双向都跑到了回执（[演示](relay-demo.zh.md)，#625；Claude Code 2.1.316、codex-cli 0.172.0）。它**不是**自然的额度事件：**真实额度事件至今 0 次。** 安装在 CI 里的 Linux 和 macOS 上走过，只用 fake CLI（#624）。

**已在 main、还不在 0.8.2（2026-11-30 到 12-01；细节见 `changes/*.md`）：**
- **Windows 不再到当前目录找程序**（#752）：agent CLI、`node`、`git` 只按 PATH 查找；`ccx sum` 和 `bin/ccx.cmd` 也是（#763）；验收命令的新开关 `[check] no_cwd_exe`，**默认关**（#760）。`.cmd` 垫片不再收到 cmd.exe 会重新解读的文本（#712、#721）。
- **Claude read 模式收窄了，仍不是写入屏障：** 不再加载仓库自带的 `.claude/settings*.json`（#730，版本门槛 #756）；执行前检查只放行清单内命令（#715）；默认禁 Write/Edit/NotebookEdit（#767）；git 运行时关掉仓库自带的钩子、fsmonitor、textconv、外部 diff、签名程序和协议（#768、#747）；带 `--check` 时由 ccx 运行检查，不靠子 agent（#743）；实验开关 `read_project_notes`（#758）。
- **其他修复：** brief 或 `--check` 点名的文件不存在时，`ccx run` 在启动前就停（#716）；`ccx setup` 把插件固定到与已装版本对应的 tag（#726）；接力指纹能读目录联接（#748、#720）；`sync` 不给没装的工具写配置（#714）。
- **评测脚本：** 成本规则 v2，把多个 `result` 事件加总（#757、#662）；崩溃清零的 result 判成本**未知**，不再算已知 $0（#783）；对 2 行试点的影响见 `changes/757.md`。

**read 模式仍开着的缺口（都在 issue 里）：** `git` 的 filter 驱动仍会运行（#765）；ccx 自己在任务目录里的 `git` 调用（#766）；开 `--mcp` 时，用户级 MCP 里能写文件的工具不在 deny 内（#778）；PowerShell 工具不受 hook 检查（#777）；**zsh 下的绕过写法（#780）：修复 PR #761 开着、未合并**；`git --output`（#650）及其真正的修复（#706）开着（路线图里在阶段 7）。`[claude_subagent] read_guard` 只在 main 上，**不在已发布的 0.8.2 里**。Linux 和 macOS 上还没有真实 Claude Code 运行验证（#706、#650）。

**结果（都是更早的；没有改任何默认值；其余每个开关的效果仍是 Unknown）。** 目标（[工程标准](engineering-standards.zh.md)）：默认不退化，且有一个可复现的正向场景。
- **统一测试，第一轮**（2026-11-11 至 11-13，约 $5.2，[报告](research/2026-11-14-unified.zh.md)）：G1 共享上下文 **Pass**（codex gpt-6-luna 4/21 → 20/21；42 对 b = 16、c = 0，p = 3.1×10⁻⁵）；G2 记忆 **Pass**（2/18 → 16/18，p = 1.2×10⁻⁴）；G3 便宜先行一轮 **Fail**；G4 长任务两对都 **Fail**（诊断性）。2026-11-19 更正（#468）：dsh 臂的 `off` 单元读到了答案，所以 dsh 的数字是 Unknown；Pass 结论不变。
- **第二轮**（2026-11-27，[报告](research/2026-11-27-round2.zh.md)）：A1、A2、A1x、A2x 经 Holm 校正全部 **Pass**（共享上下文和记忆，Claude `haiku` 与 Codex `gpt-6-luna` 子 agent；b/c 41–44 / 0；$1.45）；Claude 主导这一侧只有一轮。**B（便宜先行对自己做）是 Unknown**：两次运行都被机器上的其他工作打断（120 行里跑了 77 行和 9 行）；对便宜先行委派不下任何结论，问题移到底线对照。
- **底线对照（#556/#557）推迟到发布后**（[#705](https://github.com/SUPERD6/relayline/issues/705)）；底线格和[地图](map.zh.md)都写「没测」。2026-11-30 的试点（$4.98，10 对重复，只有 `self` 臂）估出功效 0.80 约需 $50–193（粗估；要先做一次至少 20 对的新试点）；预登记 #600 仍是草稿。发布前新增付费评测：**$0**；已花约 $119，上限 $450（[ROADMAP 预算](ROADMAP.zh.md#预算)）。
- **现有默认值：** 路由 auto，额度感知/审查开；`small_self`、精简开关、记忆去重、无历史子任务/批合并、复现闸门、`memory.by_kind`、`run.stall_minutes`、`routing.cold_start`、`review.skip_when_clean`、`brief.slim`、`lead.route_map` 关/实验性；worktree 用 `sibling`，`inside` 实验性；预算 0/不限，计费 `api`。

| 证据 | 结果与限制 | 来源 |
|---|---|---|
| hc2 回执 | 普通 `ok` 假阳性 0/19，95% 上界约 15%；`done` 只有 6 个，不够检验 2% 的线 | [hc2](research/2026-11-04-hc2-holdout.zh.md) |
| pg3b | 29 个 `ok_self_checked` 里 15 个没过隐藏测试，审查却全放行 | [pg3b](research/2026-11-03-pg3b-receipts.zh.md) |
| hc1，历史旧代码 | 自己做 29/30 $0.090 21 秒；内置 27/28 $0.103 123 秒；ccx 29/30 $0.063 61 秒；逐点比较，不是非劣效检验 | [hc1](research/2026-10-29-hc1-holdout.zh.md) |
| Polyglot pg1 | 自己做 25/30 对 ccx2 12/30；小而接口严格的任务 | [pg1](research/2026-10-31-polyglot-pg1.zh.md) |
| #158 之后、#223 之前的假「对」 | 8/209 = 3.8%，高于 2%；#223 之后没有足够的重测 | [审计](research/2026-10-31-verdict-audit.zh.md) |

## 接下来三件

按 [ROADMAP](ROADMAP.zh.md) 的阶段 2、4–6（日期是软期限：验证帖 12-22、信号闸门 01-09、公开发布 2027-01-19）。
1. **接力真跑通（阶段 2）：** 记录第一次真实额度事件（R1、R7 #526；真实事件 0 次；12-20 前没有就验证帖往后等），并跑 14 天的真实使用页（#541）。
2. **发布前收完审计：** 合并 #761（zsh，#780），再决定 #765、#766、#777、#778、#774 哪些必须在发布前落地；评测脚本类 issue（#770、#771、#775、#776、#779）建议在下一次付费评测前定（统筹提议，ROADMAP 尚未记录）。
3. **软发布（阶段 4–5）：** 维护者本人做新手走查（#555）并发验证帖（#554，12-22）；起草把底线写成「没测」的文章（#558）；发布前把下一个版本再传一次 PyPI。

## 把握有多大（简版）

- **real（Windows，已登录 CLI）：** 双向派活、检查/审查、停止/续跑/记账、归档、DeepSeek 主导、讨论、看板、共享上下文 A/B 与第二轮、hc1/pg3b/hc2、批量/worktree/撤销、非 ASCII 路径/隐藏控制台、Codex 钩子、临时 Claude marketplace 安装、手动触发的双向接力（2026-11-29）。在 Windows、Claude Code 2.1.316 上实测过（2026-11-30/12-01）：read 模式的改动 #715、#730、#767；#768 只用真 git 2.54 在 Windows 实测，没有走真实 Claude Code（用例和限制见 `changes/*.md`）。
- **只有 fake CLI / 工程检查：** 额度排序与接力、席位、角色、仪表盘、回执显示、卡住检测、worktree 基点、路由理由、评测脚本、Linux/macOS 安装走查（#624）、`no_cwd_exe`（#760）和 #727 的 PATH 查找（只在 Windows、Python 3.11.9 实测；3.12/3.13 是读源码）。Codex 侧凭据保护是部分真实的（`codex-cli 0.164.0` 加假的密钥文件）。
- **未验证：** 真实额度事件（0 次；钩子在真实额度用完时是否触发是 Unknown）；Linux/macOS 真机运行，包括真实 Claude Code 的 read 模式（#706、#650）；比 2.1.316 更旧的 Claude Code 在 read 模式下的表现（#750 会告警）；Gemini CLI；Codex 桌面版 `say --now`；GitHub 上的 Codex 插件安装；真实的额度停止改派；macOS 钥匙串就绪检查；共享上下文和记忆之外每个开关的收益（**Unknown**）；便宜先行委派（B 组，**Unknown**）；底线（没测，[#705](https://github.com/SUPERD6/relayline/issues/705)）；肥上下文格（只有冒烟，一个开发任务，$2.347，诊断性）。
- **已知问题（开着的，2026-12-01）：** 安全：#650、#706、#751、#765、#766、#774、#777、#778、#780（PR #761）、#782；成本/评测：#759、#770、#771、#773、#775、#776、#779；文档：#781；追踪：#528、#540（本页）、#541、#544、#526。2026-11-30 以来已关闭（GitHub，2026-12-01）：审计 issue #644–#649、#651–#661 及其后续 #681–#686，加 #719、#727、#732–#735、#741、#747、#750、#753、#754、#764；#650 开着。限制：评测任务集偏 Windows，不是所有 Python 项目的样本。

### 待本人验证（2026-12-01）

- 从 PyPI 用 pipx、插件和 `ccx setup` 做新手走查（#555；目前只有编码 agent 走过，约 1 分 08 秒，是下限）。
- 读并发布验证帖（#554，目标 12-22）；决定要不要给 0.8.2 做 GitHub Release，以及下一个版本何时传 PyPI（发布前传一次）。
- 额度接力：StopFailure 钩子对模拟事件有效（2026-11-10），手动触发的一次（2026-11-29）双向都到了回执；桌面版里真实额度用完是否触发，在真有一次之前是 Unknown（[docs/relay.zh.md](relay.zh.md)）。
- 在 Linux 或 macOS 上用真实 Claude Code（含 zsh）验证 read 模式（#706、#650、#780）：需要你自己有的机器。#761 的 CI 在 Linux/macOS 上用 bash 和 zsh 真跑过检查放行的输入，但没有跑真实 Claude Code。
- 决定肥上下文正式诊断的预算（$15–25，发布后），以及发布后要不要跑底线对照。
- 决定要不要设 `PYTHONUTF8=1`（Windows，#335），以及要不要用你自己的 `~/.codex` 做 Codex 侧凭据保护的真实验证（#289/#352；会在那里加持久 ACL）。
- 选 2–3 个项目开始真实使用 ccx（阶段 2；2026-11-18）。

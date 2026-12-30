# 路线图

[English](ROADMAP.md) · 中文 · 更新于 2026-12-30 · 追踪 issue [#528](https://github.com/SUPERD6/relayline/issues/528)

**这是一份活文档。** 它记录 relayline 往哪走、哪些已经证明、哪些还没有。结果改变了计划，就用 PR 更新本文件（和
[ROADMAP.md](ROADMAP.md)），并在文末「[调整记录](#调整记录)」加一行写明原因。每个任务和每个阶段的交接都走 GitHub
issue 或 PR；统筹会话在每个阶段结束时检查一次路线图。追踪 issue（[#528](https://github.com/SUPERD6/relayline/issues/528)）列出各阶段、里程碑和当前状态。证据标签沿用
[工程标准](engineering-standards.zh.md)：*实测*、*工程检查*（假 CLI 或回放）、*未运行*，另加*推算*表示由少量数据算出的数。
日期都是估计：过去的排期一直偏乐观，而最不可控的一项是真实额度事件什么时候来。

## 下次复核（2026-12-27）

先复查项目选择、后台启动和审查反馈（[#2174](https://github.com/SUPERD6/relayline/issues/2174)、[#2167](https://github.com/SUPERD6/relayline/issues/2167)、[#2175](https://github.com/SUPERD6/relayline/issues/2175)），再把指定分支和忙时续做放到同一次测试里（[#2176](https://github.com/SUPERD6/relayline/issues/2176)、[#2179](https://github.com/SUPERD6/relayline/issues/2179)）。
工作台显示的项目要和任务实际位置相符。启动中的任务要能找到，续做不能漏发或重发。随后锁定各工具的版本、初始权限和判据。
旧题只用来检查回归。比较不同工具要另用未见过的题。

[#1499](https://github.com/SUPERD6/relayline/issues/1499) 分开记录投递、已读、接手和受阻。只读任务有回复不能证明已接管。
真实额度事件和日页对账归到 [#541](https://github.com/SUPERD6/relayline/issues/541)。原有接力验收条件不变，仍需在写入中途遇限、由另一家完成并独立审查。

## 定位

> Claude Code 额度用完时，让 Codex 在同一个分支上接着把同一件事做完（反过来也行）。「做完」指你选的检查真的跑过并且通过。

这是**目标，还不是事实**。今天的接力要手工敲命令、默认关；包里可以带显式的 `--check`，交接后由 ccx 自己跑并出回执（R3，[#570](https://github.com/SUPERD6/relayline/pull/570)）；*真实*额度事件能不能触发它是*没测*。阶段 2
就是为了让这句话变成真的。

阶段 0 的竞品复核（[#534](https://github.com/SUPERD6/relayline/issues/534)，2026-11-25）有两处更正：

- 换一家接着干已经**不是独有**的了：Orca（约 138k 星）有手动的「一键在另一个 harness 续同一会话」，OpenAI 官方
  `codex-plugin-cc` 有手动的 `/codex:transfer`。还没人做的是这个组合：接力包里带检查命令、*真跑*检查、出回执、记进账本
  （R3 [#522](https://github.com/SUPERD6/relayline/issues/522)、R5 [#524](https://github.com/SUPERD6/relayline/issues/524)），以及「不把『做完了』当真」。
- Claude Code 自己在额度重置后会自动继续（默认开）。所以接力省下的不是「能不能续」，而是等的那几个小时。每个演示和每篇文章都要这样说。

OpenAI 官方插件已经能从 Claude Code 派活给 Codex。relayline 不和它比派活，补的是就我们读到的、它没有的：跑你的检查出回执、两家一本账、反方向和其他家
（[#930](https://github.com/SUPERD6/relayline/issues/930)，2026-12-08 定；账本记的是经 `ccx` 派的活；插件有什么是读它的 README 和源码（v1.0.6）得出的，没有安装运行）。

不承诺：每种任务都更快、更省、更准。哪类任务值得派出去，看下面的取舍地图，带实测数据。

**可选的本机交接**　[先试一次](mcp-handoff.zh.md)。两个 MCP 客户端可以先交换一条建议，断开后按原号找回。回复仍待验。正式派活另走已有流程。

## 三层

| 层 | 是什么 | 现在到哪了 | 目标 |
|---|---|---|---|
| 1. 可靠性常开 | 四件 agent 常出的事有人兜底：会忘、会卡、会谎报完成、互相踩 | 会忘：共享上下文和记忆在第一轮和第二轮 A 组都实测 Pass（Codex 两轮，Claude 子 agent 一轮）。会卡：只有工程检查。谎报：执行式检查有效，但回执假阳性还没过线。互相踩：worktree 在 Windows 上实测 | ≥ 5 次真实额度事件且 ≥ 80% 接上并做完；回执假阳性 ≤ 2%；共享上下文在 Codex 上凑齐第二轮 Pass（第二轮已达成，2026-11-26/27：A1x、A2x） |
| 2. 取舍地图 | 一张表：哪类任务用哪种做法能在哪一维赢、其他维最多输多少。分流器照表选，没证明的格默认「自己做」 | 12 格里没有一格已证明 | 发布时：底线格仍是「没测」（付费对照推迟到发布后，见阶段 5），肥上下文格只有冒烟结果（正式诊断在发布后），其余格如实标状态 |
| 3. 高级开关藏起来 | 默认路径只留安装、接力、检查与回执、共享记忆、账本；实验开关保留，但不出现在首屏和日常命令里 | `ccx -h` 只列日常命令（[#1916](https://github.com/SUPERD6/relayline/pull/1916) 起 8 条；[#927](https://github.com/SUPERD6/relayline/pull/927) 起 13 条，原 15 条），`ccx advanced` 列全部；安装要三步 | 一行安装加一条 `ccx setup`；不用记任何命令 |

「藏」不等于删（要删走 [CONTRIBUTING](../CONTRIBUTING.zh.md) 里「核心功能不丢」的四步），指不放在 README 前两屏、不放在日常命令列表里，集中到一页（[T4-2](https://github.com/SUPERD6/relayline/issues/551)），每个开关标一个标签。

## 取舍地图

**一格** = 一类任务 + 一种做法 + 想赢的那一维。同时满足三条才算*已证明*：在那一维上，对两种原始用法（主导自己做、工具自带子 agent）都明显更好；
其他维的损失不超过事先写死的上限；证据是当前版本、新题、预登记，并且跑过两轮（一轮只算信号）。按这个标准，**今天没有一格已证明**。
串行派活每次实测都更慢（2.7–5.5 倍），从没更准，所以现实目标是「每格赢一维」。

门槛都是提议，写进预登记后才生效。「顺序」是建议的先后，1 最先。

| 格 | 任务类型和做法 | 想赢的维 | 状态（证据） | 要证明的门槛 | 测法 | 花费 | 顺序 | Issue |
|---|---|---|---|---|---|---|---|---|
| 底线 | 装了 ccx、走默认路径 | 不比自己做差 | **没测。** 最近一次相关结果是 Fail（0/30 次派活，花费 1.27 倍，门槛 1.2）。2026-11-30 的试测显示现有预算判不了它，所以付费对照推迟到发布后（[#705](https://github.com/SUPERD6/relayline/issues/705)、[试测](https://github.com/SUPERD6/relayline/issues/557#issuecomment-7270043013)） | 做对率差的下界 > −0.10；总花费比上界 ≤ 1.1 | 先数装了不用的 token → 离线回放 → 混合题付费对照（发布后） | 发布前 $0；发布后 $50–193（推算，要先做至少 20 对的新试测：不足 20 对时 #600 §3.1 取 σ = 0.8，任何预算都到不了 0.80） | 1（付费部分在发布后） | [#531](https://github.com/SUPERD6/relayline/issues/531) [#544](https://github.com/SUPERD6/relayline/issues/544) [#556](https://github.com/SUPERD6/relayline/issues/556) [#557](https://github.com/SUPERD6/relayline/issues/557) |
| 1 | 小活（自己做 ≤ 3–4 次请求）派出去 | — | **已证伪**：25/30 对 12/30；交接花费约等于自己做 | 正确做法是自己做；要证明的是「判成自己做不多花钱」 | 并入底线 | $0 | 1 | [#545](https://github.com/SUPERD6/relayline/issues/545) |
| 2 | 中等活、短上下文、同家便宜档先试（第二轮 B 组） | 总花费 | **Unknown**（第二轮 B 组：两次运行被停，[报告](research/2026-11-27-round2.zh.md)）；问题移到底线对照（#556、#600），而它推迟到发布后 | 按预登记，四项全过 | 底线对照（#556），记录不停机（#603） | 约 $26.5（推算），B 已花 $8.64 | 发布后 | [#536](https://github.com/SUPERD6/relayline/issues/536) |
| 3 | 中到大活、短上下文、跨家便宜子 agent | 总花费 | **线索互相矛盾**：0.70 倍（旧代码）、0.55–0.62 倍（开发集）；也有更贵或做对率掉的 | 总花费比上界 ≤ 0.8；做对率下界 > −0.15 | 在已有数据上算神谕上界，不单开评测。回放脚本已合并（[#596](https://github.com/SUPERD6/relayline/pull/596)）；有结论的回放要等新评测的行（发布后） | $0 | 6 | [#544](https://github.com/SUPERD6/relayline/issues/544) |
| 4 | 长活 + 肥上下文 + 跨家 | 主导那家的额度 | **有线索，按真实条件没测**：主导自身花费 0.24 倍，主导 token −54%。见下面「225k 重读改变了什么」。2026-11-29 冒烟（开发题，n=1，只算诊断）：fatccx、fatself 都做对；fatnative 没测 | 主导那家花费的几何平均上界 ≤ 0.6；护栏：总花费 ≤ 1.2 倍、做对率下界 > −0.15、墙钟 ≤ 3 倍；并且不比自带子 agent 差 | 冒烟已做（2026-11-29，$2.347）；正式诊断（`--episode-size 4`）和新题确认移到发布后 | $15–25，然后 $30–55 | 发布后 | [#546](https://github.com/SUPERD6/relayline/issues/546) [#547](https://github.com/SUPERD6/relayline/issues/547) [#560](https://github.com/SUPERD6/relayline/issues/560) |
| 5 | 一批说明清楚的机械小活，打包成一次便宜运行 | 省，也可能更快 | **有线索**：十块一次做完全对，$0.004–0.005，68–83 秒。对「自己做」没测 | 总花费比上界 ≤ 0.8；做对率下界 > −0.15；墙钟照报 | 10–15 批，两臂；移到发布后 | $5–8 | 发布后 | [#548](https://github.com/SUPERD6/relayline/issues/548) |
| 6 | ≥ 4 块互不相关的大块并行派 | 更快 | **有线索**：10 路 29–31 秒对 1 路 68–83 秒，token 7.4 倍；对照不是自己做，块也都很小 | 墙钟中位比 ≤ 0.7，做对率不降；token 倍数照报，不设 1.2 倍护栏 | 等真实使用显示确有可拆的大活 | $15–25 | 发布后 | [#564](https://github.com/SUPERD6/relayline/issues/564) |
| 7 | 高风险改动 + 别家阅读式审查 | 更准 | **已证伪倾向**：29 张自检回执 15 张错，审查全放过 | 从地图上划掉 | 不测 | — | — | — |
| 8 | 高风险改动 + 执行式敏感检查 | 更准（回执可信） | **没测**（B 组最终是 Unknown，没有可用的行） | 回执假阳性点估计 ≤ 2% 且上界 ≤ 5% | 用新评测的行（#600 之后，即发布后，[#705](https://github.com/SUPERD6/relayline/issues/705)） | $0 | 3 | [#538](https://github.com/SUPERD6/relayline/issues/538) |
| 9 | 派活时带共享上下文和记忆 | 派出去不掉准确率 | **实测 Pass**：第二轮新题（Codex 与 Claude 子 agent）和第一轮都过：上下文 4/21 → 20/21，记忆 2/18 → 16/18（第一轮，Codex）；第二轮每组 b/c 41–44 / 0。Codex 有两轮，Claude 一侧一轮。比的是带不带上下文，不是比自己做更准。见[地图](map.zh.md) | 精确 McNemar，Holm 校正后显著 | Claude 子 agent 再做第二轮 | 约 $2 | 还差一轮 | [#536](https://github.com/SUPERD6/relayline/issues/536) |
| 10 | 额度用完，换一家接着干 | 更快（少等） | **没测。** 主导自己的对话到目前真实事件 0 次；派出去的活真碰到过一次，换另一家做完了（2026-12-23）。原始做法是等重置后自动续。发布前的演示是手动触发的，明确标注，不计入这 5 次（[#620](https://github.com/SUPERD6/relayline/issues/620)） | ≥ 5 次真实事件，≥ 80% 接上并做完；另报少等了多久 | 记自然事件（不可能有对照臂） | $0 | 一直在攒 | R1–R8（[#520](https://github.com/SUPERD6/relayline/issues/520)–[#527](https://github.com/SUPERD6/relayline/issues/527)）、[#541](https://github.com/SUPERD6/relayline/issues/541) |
| 11 | 主导上下文太肥时接力到新会话 | 省主导额度 | **没测。** 线索：主导花费的 99% 是重读 | 只能做前后对比，最多到「有线索」 | 每周重算「每次请求重读多少」 | $0 | 5 | [#532](https://github.com/SUPERD6/relayline/issues/532) |

### 分流器（草案，没有格过线之前全部默认关）

分流器不是新模型，而是主导开工前看得到的一小段规则，加上 `ccx` 里现成的几个判断。三条硬要求：判成「自己做」必须零成本（主导自己判断，不调
`ccx`）；拿不准就自己做；先用阈值规则，不用学出来的模型。草案规则：额度事件 → 第 10 格；主导上下文超过阈值 → 提示接力（只提示）；长活 + 肥上下文 +
有能看见新要求的检查 → 第 4 格；≥ 5 个说明清楚的机械小活 → 第 5 格；≥ 4 块互不相关的大块 → 第 6 格；高风险 → 自己做加敏感检查；其他情况或任何输入拿不到 →
自己做。阈值（约 10 次请求、上下文多大、5 个、4 块）是暂定值，由离线回放和诊断（正式诊断在发布后，发布前只有冒烟）来定。底线的道理：所有格都关着时，分流器就等于「自己做」，底线只剩装了不用的开销。

## 阶段 0 实测数据（2026-11-25）

所有美元都是 **API 等价美元**，不是账单。详细报告由统筹本地保存，结论写在对应的已关闭 issue 里。

| 数 | 值 | 取代 | 出处 |
|---|---|---|---|
| 评测累计花费 | **$101.92**：结果文件 $98.10 + 主账本带 `eval-` 标签的运行 $3.82 | 「约 $182」 | 账本核对，[#529](https://github.com/SUPERD6/relayline/issues/529) |
| 第二轮正式评测花费（截至 2026-11-25） | $0（只做过 dry-run）；之后：A 组 $1.45、B 组 $8.64，见[预算](#预算) | — | [#529](https://github.com/SUPERD6/relayline/issues/529)、[STATUS](STATUS.zh.md) |
| 真实主导每次请求重读（cache read 中位数） | **225,389** token；输入总量中位 228,362；p25 152,060、p75 358,902、p90 545,958；40,242 次请求、706 个会话，2026-10-23 至 11-25；每周中位 15.1 万到 28.4 万；本仓库主目录中位 304,944 | 35.2 万（10 月某一周） | [#532](https://github.com/SUPERD6/relayline/issues/532) |
| 装了不用的开销（主导第一次请求） | 全新默认安装约 710 token（600–1,310），维护者本机约 470；占 225k 的 0.31% / 0.21%；最坏约 1,700 = 0.75%（推算，±30%） | — | [#531](https://github.com/SUPERD6/relayline/issues/531) |
| 派活开销分解（26 个单元，推算） | 主导交接 花费 22.7% / 时间 5.2%；干活 37.3% / 62.5%；检查和审查 3.3% / 13.9%；修复或升档 36.7% / 18.0%（子 agent 启动占时间 0.4%，花费并入干活）。固定开销（交接 + 子 agent 启动 + 检查审查）只占墙钟约 19.5%；串行慢主要是子 agent 把活重做加重检，不是交接；花费占比被少数几次升档事件拉高 | — | [#530](https://github.com/SUPERD6/relayline/issues/530) |
| 日常 A/B 抽样（可派任务自己做；2026-12-22 前约 10%，现默认关） | 0 条 | — | [#532](https://github.com/SUPERD6/relayline/issues/532) |

**$182 为什么不对。** 它在仓库任何文件里都没有出处，账本也复现不出来。仓库里只有两个统筹估算（11-07 的 $154、11-16 的约 $165）。按评测口径账本是
$101.92（少 $80.08）；按「所有派活」口径是 $358.48（其中含按 token 估价的 Codex 子 agent $237.44，那不是账单）。两个都不等于 $182；从 $165 到 $182
的 $17 增量在账本里没有来源（Unknown）。以后按评测口径和脚本汇总的结果文件管预算。

**225k 重读改变了什么。** 原方案把肥上下文诊断设在 352k token。实测中位更低，而且每周都在变，所以诊断改为灌到**约 225k 的主档**（重读中位），再加一个约
360k 的可选重档（总输入 p75），并报告每周的波动。暂定的「装了不用的开销 ≤ 中位请求的 1%」判断线从约 3,500 token 变成约 2,250 token；实测开销在真实主导上下文里仍然过线，但在 1.1–2.5 万的薄评测上下文里同样的约 470–710 token 会超过 1%，所以底线对照必须先把这一点写在前面。
全新评测会话每次请求重读约 1.1–2.5 万，所以「评测里的『自己做』基线比真实使用便宜得多」这个判断仍成立，大约差一个量级。限制：一台机器、一个用户；窗口从
2026-10-23 起，352k 对应的那一周无法重算；Codex 主导的会话没有重算（Unknown）。

## 预算

| 项 | 评测花费（API 等价美元） | 出处 |
|---|---|---|
| 已花（2026-11-30） | 约 **$119**：$101.92（账本核对；原为「约 $182」）+ 第二轮 A 组四组 $1.45 + B 组两次 $8.64 + 肥上下文冒烟 $2.35 + 底线对照试测 $4.98（保守口径）= $119.34 | [#529](https://github.com/SUPERD6/relayline/issues/529)、[第二轮报告](research/2026-11-27-round2.zh.md)、[#547](https://github.com/SUPERD6/relayline/issues/547)、[#557 试测](https://github.com/SUPERD6/relayline/issues/557#issuecomment-7270043013) |
| 发布前新增付费评测花费 | **$0**：底线对照推迟（[#705](https://github.com/SUPERD6/relayline/issues/705)） | 2026-11-30 的决定 |
| 到发布累计 | 约 **$119**；距 $450 上限还剩 $331 | $119.34 + $0 |
| 发布后：底线对照（混合题） | $50–193（推算）：按试测点估计的波动约 234 题 / $50–75，按其上界约 630 题 / $125–193；这些按试测的波动算，不足 20 对时 #600 §3.1 取 σ = 0.8，任何预算都到不了 0.80，所以要先做新试测（#629 中性 self 臂，至少 20 对）；且只有维护者决定要跑才跑 | [#557](https://github.com/SUPERD6/relayline/issues/557) [试测](https://github.com/SUPERD6/relayline/issues/557#issuecomment-7270043013) |
| 发布后可选 | 肥上下文正式诊断两组 $15–25（需维护者批预算）；第 5 格打包实验 $5–8；第 4 格确认轮 $30–45，加选题约 $10；[#600](https://github.com/SUPERD6/relayline/pull/600) 里的「便宜先做」（H-B）探索约 $17，不设 Pass/Fail；并行格 $15–25；改默认前的确认 $20–40 | [#547](https://github.com/SUPERD6/relayline/issues/547) [#548](https://github.com/SUPERD6/relayline/issues/548) [#560](https://github.com/SUPERD6/relayline/issues/560) [#564](https://github.com/SUPERD6/relayline/issues/564) [#565](https://github.com/SUPERD6/relayline/issues/565) |

$450 是硬上限，只有维护者能提。累计到 $380 时统筹停下来汇报剩余计划。每次评测开跑前先用冒烟或开发题量出单价，超线就停。

## 阶段

工作方式：统筹只统筹，每件活开子会话；同类小修可以合成一个 PR；每个 PR 由新开的只读 agent 独立审查（分轻、中、重，见[审查分三档](engineering-standards.zh.md#审查分三档)）。
模型：实现和文档用中档；重档的审查、超过 300 行或动到 `ccx/delegate.py`、接力启动路径的审查，和花钱的评测用最强档；只读巡查用便宜档。评测窗口里评测机器不跑 pytest，所以实现类子会话白天做、评测夜里跑。
每个任务的 issue 写明模型、验收和依赖。

| 阶段 | 日期（估计） | 目标 | 验收 | 里程碑 |
|---|---|---|---|---|
| 0. 不花钱打底 | 11-25 – 11-30 | 先免费拿到后面决定要用的数；把方案拆成 issue | 六份只读结果；issue 和里程碑建好 | [阶段 0](https://github.com/SUPERD6/relayline/milestone/2) |
| 1. 第二轮照登记跑完（**2026-11-29 完成；B = Unknown**） | 11-27 – 12-06 | 五组都有判定 | 不改门槛和题；每组存档后才开下一组 | [阶段 1](https://github.com/SUPERD6/relayline/milestone/3) |
| 2. 接力真跑通，一行装得上 | 12-01 – 12-13 | 有一次完整记录的真实接力（等不到真实事件就用一次手动触发的，明确标注）；别人能一行装上最新版 | 一页真实额度事件记录，字段全部来自真实文件，或一页明确标「手动触发」的演示记录；0.8.2 可装（2026-11-30 起已在 PyPI） | [阶段 2](https://github.com/SUPERD6/relayline/milestone/1) |
| 3. 地图第一版 | 12-07 – 12-20 | 每格有今天的状态；分流规则 v0 有离线数字；第 4 格有冒烟结果 | 回放、神谕上界、冒烟结果和 `docs/map.md` 发布 | [阶段 3](https://github.com/SUPERD6/relayline/milestone/4) |
| 4. 简化、首屏、软发布 | 12-14 – 12-22 | README 首屏、高级开关一页、setup 一问、小范围验证、手动触发的接力演示、macOS/Linux 从零安装走查（CI） | README 链接仍是绝对地址；没删任何命令或开关；走查分钟数有记录；演示明确标「手动触发」 | [阶段 4](https://github.com/SUPERD6/relayline/milestone/5) |
| 5. 文章和信号闸门（底线对照推迟到阶段 7） | 12-28 – 01-10 | 诚实数据文章，底线格写「没测」；01-09 信号闸门 | 文章每个数字有样本量、版本、日期、限制和链接；底线格写「没测」并附试测事实 | [阶段 5](https://github.com/SUPERD6/relayline/milestone/6) |
| 6. 公开发布 | 01-11 – 01-24 | 01-19 公开发布（确认轮移到阶段 7） | README、文章、地图页一致；每个外部 issue 24 小时内有回应 | [阶段 6](https://github.com/SUPERD6/relayline/milestone/7) |
| 7. 发布后 | 01-25 – 02-28 | 付费底线对照（维护者决定要跑才跑）、肥上下文正式诊断、第 5 格和第 4 格确认轮、「便宜先做」探索、Gemini / Antigravity、技术报告、并行格、默认值决策、1.0 | 每次改默认都有决策记录和两份报告 | [阶段 7](https://github.com/SUPERD6/relayline/milestone/8) |

### 阶段 0：不花钱打底（已完成）
[#529](https://github.com/SUPERD6/relayline/issues/529) 花费对账 · [#530](https://github.com/SUPERD6/relayline/issues/530) 开销分解 · [#531](https://github.com/SUPERD6/relayline/issues/531) 装了不用的开销 · [#532](https://github.com/SUPERD6/relayline/issues/532) 真实使用现状 ·
[#533](https://github.com/SUPERD6/relayline/issues/533) 接力差距核对（R1–R8，[#520](https://github.com/SUPERD6/relayline/issues/520)–[#527](https://github.com/SUPERD6/relayline/issues/527)）· [#534](https://github.com/SUPERD6/relayline/issues/534) 竞品复核 · [#535](https://github.com/SUPERD6/relayline/issues/535) 本路线图。
T0-1 到 T0-6 建成已关闭的 issue 留痕，结论写在正文里，这样数字不依赖统筹的本地文件。

### 阶段 1：第二轮照登记跑完（2026-11-29 完成）
[#536](https://github.com/SUPERD6/relayline/issues/536) 登记正式 PIN 后按 A1 → A2 → A1x → A2x → B 一次一组跑 · [#537](https://github.com/SUPERD6/relayline/issues/537) 报告 · [#538](https://github.com/SUPERD6/relayline/issues/538) 用 B 组算回执假阳性（现改用新评测的行）·
[#539](https://github.com/SUPERD6/relayline/issues/539) 用 B 组的行回放两条规则（现改用新评测的行）· [#540](https://github.com/SUPERD6/relayline/issues/540) STATUS。
**结果（2026-11-29，[报告](research/2026-11-27-round2.zh.md)）：** A1、A2、A1x、A2x 四组 Pass；B 组 **Unknown**（第一次跑到 120 行里的 77 行、第二次 9 行，都被本机别的工作停下；用户决定不用最后一次重跑）。#538、#539 需要 B 组的行，现在没有：推迟到 #600（底线对照、记录不停机模式 #603）之后的新评测，而它推迟到发布后（[#705](https://github.com/SUPERD6/relayline/issues/705)），所以两项都在发布后做。#536（五组都有判定）、#537（报告，PR [#591](https://github.com/SUPERD6/relayline/pull/591) 和 [#605](https://github.com/SUPERD6/relayline/pull/605)）已完成；#540 的 STATUS 更新做过一次（2026-11-30），issue 仍开，等统筹按最新状态再更新。
结果怎么接（在看到任何结果之前就定下）：A1x/A2x Pass → 共享上下文和记忆在 Codex 上两轮 Pass，可带限制对外引用；A 组 Fail → 证据退回一轮，不加钱重跑；
B Fail（预计最可能：墙钟门槛 ≤ 2 倍，而以往每次都是 2.7–5.5 倍）→「同家便宜首轮」标「已测，不推荐」，功能保留，B 组的行拿去做回放和假阳性，
剩下的一次改进机会留给第 4 格的跨家版本；B Pass → 如实记录，按预登记进确认轮；普通 `ok` 回执不到 59 张 → Unknown，继续攒。

### 阶段 2：接力真跑通
八件事：[#520](https://github.com/SUPERD6/relayline/issues/520) 真实事件登记模板 · [#521](https://github.com/SUPERD6/relayline/issues/521) 目标自动带上 · [#522](https://github.com/SUPERD6/relayline/issues/522) 包里带检查命令并出执行式回执 · [#523](https://github.com/SUPERD6/relayline/issues/523) 另一家会话开场提示 ·
[#524](https://github.com/SUPERD6/relayline/issues/524) 接力路径记账 · [#525](https://github.com/SUPERD6/relayline/issues/525) Codex → Claude 方向（Codex hooks 文档里没有额度钩子，只能覆盖 `ccx` 启动的 Codex 会话）· [#526](https://github.com/SUPERD6/relayline/issues/526) 每日额度事件页与 R1 一致 ·
[#527](https://github.com/SUPERD6/relayline/issues/527) `docs/relay.md` 开头重写成三步。R1 现在就能开，只等事件；R2、R3 必须在验证帖之前完成；R4 最好完成；R5–R8 可以放到信号闸门之后。另有
[#541](https://github.com/SUPERD6/relayline/issues/541) 真实使用日页 · [#542](https://github.com/SUPERD6/relayline/issues/542) 发版准备（先备好 0.8.0、再备好 0.8.1；维护者 2026-11-30 把 **0.8.2** 发上了 PyPI，0.8.0 和 0.8.1 没有上传；agent 不碰凭据）· [#543](https://github.com/SUPERD6/relayline/issues/543) setup 与 Codex 插件走查。定这个计划时真实额度事件是 0 次，所以演示改用一次手动触发的真跑（见阶段 4）。这两周除了本表和真实使用里碰到的问题，不合入新功能；新的接力行为默认关。
**状态 2026-12-01：** R1 只等事件（真实事件 0 次）；R2–R6 和 R8 已合并（[#573](https://github.com/SUPERD6/relayline/pull/573)、[#570](https://github.com/SUPERD6/relayline/pull/570)、[#574](https://github.com/SUPERD6/relayline/pull/574)、[#576](https://github.com/SUPERD6/relayline/pull/576)、[#578](https://github.com/SUPERD6/relayline/pull/578)、[#579](https://github.com/SUPERD6/relayline/pull/579)）；R7（#526）等第一次真实事件；#541 的 `ccx report --daily --real-use` 已合并（[#577](https://github.com/SUPERD6/relayline/pull/577)），连续 14 天出页还没做；#543 已完成（[#597](https://github.com/SUPERD6/relayline/pull/597)）；手动触发的演示已完成（[#625](https://github.com/SUPERD6/relayline/pull/625)）。

### 阶段 3：地图第一版
[#544](https://github.com/SUPERD6/relayline/issues/544) 离线回放和神谕上界（脚本已合并，[#596](https://github.com/SUPERD6/relayline/pull/596)；有结论的回放要等新评测的行，在发布后） · [#545](https://github.com/SUPERD6/relayline/issues/545) 分流规则 v0（已合并，[#584](https://github.com/SUPERD6/relayline/pull/584)，`lead.route_map`，默认关，已证明格的清单为空） · [#546](https://github.com/SUPERD6/relayline/issues/546) 诊断评测臂（[#583](https://github.com/SUPERD6/relayline/pull/583)） · [#547](https://github.com/SUPERD6/relayline/issues/547) 诊断运行：**冒烟 2026-11-29 已做完**，$2.347，一道开发题（n=1），只算诊断：fatccx、fatself 都做对；灌入约 $0.88/臂/episode，所以正式诊断只能用 `--episode-size 4`（约 $1.2–1.9/题）；fatnative 没测。两组正式诊断（$15–25，需维护者批预算）移到阶段 7 ·
[#549](https://github.com/SUPERD6/relayline/issues/549) `docs/map.md`（PR [#602](https://github.com/SUPERD6/relayline/pull/602)）。移到阶段 7：[#548](https://github.com/SUPERD6/relayline/issues/548) 机械小活打包实验和 [#607](https://github.com/SUPERD6/relayline/issues/607) 它的评测臂（预登记 PR [#608](https://github.com/SUPERD6/relayline/pull/608) 保留为 draft）。

### 阶段 4：简化、首屏、软发布
[#550](https://github.com/SUPERD6/relayline/issues/550) README 首屏 · [#551](https://github.com/SUPERD6/relayline/issues/551) `docs/advanced.md` · [#552](https://github.com/SUPERD6/relayline/issues/552) setup 一问 · [#553](https://github.com/SUPERD6/relayline/issues/553) 真实事件的 60 秒演示 · [#554](https://github.com/SUPERD6/relayline/issues/554) 验证帖草稿（人看过并发出，agent 只起草）·
[#555](https://github.com/SUPERD6/relayline/issues/555) 新手走查（维护者本人做）。**状态 2026-12-01：** #550、#551、#552、#620、#621 已完成（PR [#598](https://github.com/SUPERD6/relayline/pull/598)、[#722](https://github.com/SUPERD6/relayline/pull/722)，[#582](https://github.com/SUPERD6/relayline/pull/582)，[#581](https://github.com/SUPERD6/relayline/pull/581)，[#625](https://github.com/SUPERD6/relayline/pull/625)，[#624](https://github.com/SUPERD6/relayline/pull/624)）。#555：只有一个编码 agent 照 PyPI 上 0.8.2 的 README 走过一遍（约 1 分 08 秒，只能当下限：没有 pipx、没装插件、没跑 `ccx setup`），它发现的问题开成了 #735–#741；真人走查还没做。#554：草稿由维护者看过再发（目标 12-22）。#553 等真实额度事件，没有事件就不剪「真实」版。演示必须录真实事件，写日期、两个 CLI 版本和提交号；不拿回放冒充真实。因为当时真实事件是 0 次，发布前新增两件：[#620](https://github.com/SUPERD6/relayline/issues/620) 手动触发的接力演示（一次真跑，明确标「手动触发」，不计入第 10 格要求的 5 次真实事件，也不冒充 #553 的「真实事件」版）和 [#621](https://github.com/SUPERD6/relayline/issues/621) macOS/Linux 从零安装到第一张回执的走查（用 CI 跑；目前只在 Windows 上走过）。

**2026-12-08 新增，和各阶段并行，不进它们的验收：**
- 瘦身（[#919](https://github.com/SUPERD6/relayline/issues/919)，不删任何东西）：帮助文字缩短（[#927](https://github.com/SUPERD6/relayline/pull/927)）和模型名改从 `[tiers]` 读（[#929](https://github.com/SUPERD6/relayline/pull/929)）已合入；剩下不改行为的几条。
- 和 OpenAI 官方 codex-plugin-cc 并存（[#930](https://github.com/SUPERD6/relayline/issues/930)）：`ccx doctor` 指路已合入（[#931](https://github.com/SUPERD6/relayline/pull/931)）；给插件派出去的活补验收，要等维护者真机试过；换底层不做。
- 一句话流水线（[#917](https://github.com/SUPERD6/relayline/issues/917)，实验性，主动要才用）：不早于 12-13，和发布工作冲突时让路，不当发布卖点；对它的实测放到发布后。2026-12-12 统筹把开工顺序改排为：12-13 只开工头两个 PR；执行步骤的那个 PR 等第一批可靠性修复修完、统一判断（队列、审查、合并共用的一套「这件事做完没有、验过没有」的判断）有了方案再做，后三个顺延。这个顺序是统筹排的，维护者可以改（见[调整记录](#调整记录)）。

**2026-12-16 新增，同样和各阶段并行，不进它们的验收。除了写明已合入的，下面都是目标：还在做，没有合入。**
- 目标：两种用法。主动用：你点名怎么分、谁做什么。自动用：只说一句「分工做」，助手自己拆块、派出、收回、验收（[#1200](https://github.com/SUPERD6/relayline/issues/1200)，未合入）；在一家做到一半断了，换另一家打开同一个项目，它自己认出断点，读到进度再接着做（[#1201](https://github.com/SUPERD6/relayline/issues/1201)，未合入）。你不用提 `ccx`。合入后还要看真实助手会不会照着做，*未运行*。
- 目标：不写死哪一家。通用流程只写一份，每家助手是一个接口；谁做、谁审由你定，说过的偏好能记住；没有 Claude、用 Codex 配 Gemini 也要能用。现在还不是：审计查出约 40 处只认 Claude 和 Codex，分几个 PR 改（[#1199](https://github.com/SUPERD6/relayline/issues/1199)，未合入）。为此把 Antigravity 适配器（[#609](https://github.com/SUPERD6/relayline/issues/609)，未合入）从阶段 7 提前，这次只用假命令行做；真跑和 #610–#614 仍在阶段 7。
- 本地工作台：在页面里看任务，回复留言、验收、退回，写之前先预览再确认（[#1189](https://github.com/SUPERD6/relayline/pull/1189)，已合入）。只有*工程检查*，还没在真实记录上用过。
- 顺序：先把这些和剩下的流水线做完合入，再统一用真实助手测一轮（行为、速度、花费），开跑前先报预计花费。测完再决定发不发下一个版本；阶段 6 的公开发布日期不变。

### 阶段 5：文章和信号闸门（底线对照推迟）
[#556](https://github.com/SUPERD6/relayline/issues/556) 预登记 · [#557](https://github.com/SUPERD6/relayline/issues/557) 运行 · [#558](https://github.com/SUPERD6/relayline/issues/558) 文章初稿 · [#559](https://github.com/SUPERD6/relayline/issues/559) 信号闸门。
**推迟（2026-11-30 决定，[#705](https://github.com/SUPERD6/relayline/issues/705)）：** 付费底线对照（[#556](https://github.com/SUPERD6/relayline/issues/556) / [#557](https://github.com/SUPERD6/relayline/issues/557)）发布前不跑，#557 移到阶段 7。原因：2026-11-30 的[试测](https://github.com/SUPERD6/relayline/issues/557#issuecomment-7270043013)（目标 20 对、实得 10 个有效重复对，只有旧设置的 `self` 一臂，保守口径 $4.98）测得对数花费波动 0.164（单侧 95% 上界 0.27，两次对错不一致 0/10）；功效到 0.80，按点估计约需 234 题 / $50–75，按上界约需 630 题 / $125–193，$25 以内功效上界下只有约 0.18–0.25、点估计下约 0.27–0.47（[#600](https://github.com/SUPERD6/relayline/pull/600) §3.4）。这些数按试测的波动算；按 #600 §3.1 对不足 20 对的规定（σ = 0.8），任何预算都到不了 0.80，所以要先做至少 20 对的新试测。功效低时跑出来是 Fail，不是 Unknown，所以发布前便宜跑一次回答不了问题。底线格是「没测」。为它写的脚本保留，发布后若要跑再用（#629、#630、#631、#632、#633、#634）。
首屏可以说什么、不能说什么：可以说装了不用的开销是估计值（主导第一次请求约 710 token，±30%）、底线没测；不能写「不比自己做差」或「不比原始的差」。发布不再依赖底线判定。若以后跑了并且底线 **Fail**，这是最严重的结果：停所有新功能，先把默认路径改保守（需决策记录）。
预登记 PR [#600](https://github.com/SUPERD6/relayline/pull/600) 保持 draft、不冻结；以后要跑之前，先用中性 `self` 臂（[#629](https://github.com/SUPERD6/relayline/issues/629)）做新的试测、至少 20 对，再做新的独立审查和 PIN。因此 issue 里写的一个条件已经过期：#561 的验收「底线对照有判定」。#558（文章）的依赖 T1-2（#537，已完成）和 T3-4（#547）：正式诊断要到发布后才有结果，文章相应部分写「没测」；文章和首屏把底线写成「没测」。评测脚本修复 [#616](https://github.com/SUPERD6/relayline/issues/616)、[#617](https://github.com/SUPERD6/relayline/issues/617) 留在发布前。#600 里的「便宜先做」（H-B）探索（约 $17，不设 Pass/Fail）在阶段 7。

### 阶段 6：公开发布
[#561](https://github.com/SUPERD6/relayline/issues/561) 公开发布 · [#562](https://github.com/SUPERD6/relayline/issues/562) 发布当天巡查。0.8.2 已于 2026-11-30 发上 PyPI（[#542](https://github.com/SUPERD6/relayline/issues/542)）；之后主分支又合并了一批修复，下一个版本还没发。发布前维护者本人还要发验证帖（[#554](https://github.com/SUPERD6/relayline/issues/554)，目标 12-22）并做新手走查（[#555](https://github.com/SUPERD6/relayline/issues/555)，真人部分没做）。日期不变（2026-12-01 时）：验证帖 12-22（2026-12-24 起不定日期，见调整记录）、信号闸门 01-09、公开发布 2027-01-19。移到阶段 7：[#560](https://github.com/SUPERD6/relayline/issues/560) 确认轮（仅当正式诊断过了进入条件：主导那家花费比 ≤ 0.7，做对数不少于自己做减 2，不比自带子 agent 臂差；没过就不跑，第 4 格写「诊断未见优势」，效率主张收到「不添乱」）。

### 阶段 7：发布后
[#563](https://github.com/SUPERD6/relayline/issues/563) 技术报告（主线：委派评测里的基线偏差；先做文献检索）· [#564](https://github.com/SUPERD6/relayline/issues/564) 并行格（有条件）· [#565](https://github.com/SUPERD6/relayline/issues/565) 默认值变更（每个一条决策记录）· [#566](https://github.com/SUPERD6/relayline/issues/566) 别家当主导的对照 ·
[#567](https://github.com/SUPERD6/relayline/issues/567) 1.0（要底线两轮 Pass 和 5 次真实接力事件）。
还在这里：[#538](https://github.com/SUPERD6/relayline/issues/538) 和 [#539](https://github.com/SUPERD6/relayline/issues/539)（要用新评测的行）、[#544](https://github.com/SUPERD6/relayline/issues/544) 的真回放、[#706](https://github.com/SUPERD6/relayline/issues/706)（Claude 只读模式拦 `git --output` 的真修：[#715](https://github.com/SUPERD6/relayline/pull/715) 的执行前检查已合并，Linux 和 macOS（含 zsh）的真机测试没做，Windows 也要用收窄后的清单重测；[#650](https://github.com/SUPERD6/relayline/issues/650) 保持打开，等它合入）。2026-11-30 移到这里：付费底线对照 [#557](https://github.com/SUPERD6/relayline/issues/557)（预登记 [#556](https://github.com/SUPERD6/relayline/issues/556) / PR #600 保持 draft；推算 $50–193，要先做至少 20 对的新试测；维护者决定要不要跑）。2026-11-29 移到这里：肥上下文两组正式诊断（[#547](https://github.com/SUPERD6/relayline/issues/547)，$15–25，需维护者批预算）· 第 5 格 [#548](https://github.com/SUPERD6/relayline/issues/548) / [#607](https://github.com/SUPERD6/relayline/issues/607) / 预登记 PR [#608](https://github.com/SUPERD6/relayline/pull/608)（draft 保留）· 第 4 格确认轮 [#560](https://github.com/SUPERD6/relayline/issues/560) · [#600](https://github.com/SUPERD6/relayline/pull/600) 里的「便宜先做」（H-B）探索（$17，不设 Pass/Fail）· Gemini / Antigravity 实现 [#609](https://github.com/SUPERD6/relayline/issues/609)–[#614](https://github.com/SUPERD6/relayline/issues/614)（调研已合并，PR [#615](https://github.com/SUPERD6/relayline/pull/615)；2026-12-16 起 #609 的适配器先用假命令行提前做，真跑仍在这里）。

## 闸门和退路

| 闸门 | 继续公开发布 | 含糊 | 没信号 |
|---|---|---|---|
| 明确说「我也要」「我也遇到」的独立用户 | ≥ 10 | 3–9 | ≤ 2 |
| 装上并跑通一次的外部用户 | ≥ 3 | 1–2 | 0 |
| 被追问的方向 | 多数在问接力本身 | 分散 | 多数说「我再买一个订阅就行」 |
| 星（只作参考） | ≥ 50 | 10–49 | < 10 |

这些线是统筹的提议，依据同类小项目的量级，不是外部基准。01-09 闸门：有信号 → 01-19 发布；含糊 → 只改包装（标题、动图、安装），在另一处再发一次，两周后再看，只做一次；
没信号且多数说「再买一个订阅」→ 停止为接力加功能，退回「个人工具 + 一份诚实的评测报告」；没信号但追问集中在别处 → 用被追问的那件事做下一个两周验证，最多换一次切口。

其他退出条件：到 12-20 仍没有真实额度事件 → 验证帖推迟（不拿回放冒充真实；手动触发的演示 #620 标明「手动触发」，不能顶替真实事件）；真实事件里钩子始终不触发 → 最多修两轮，然后改成半自动的「说一句接力」，并去掉「自动」两个字；
官方做了跨厂商接力 → 立刻重估；底线 Fail（只有发布后跑了对照才可能出现）→ 见阶段 5；发布前没有底线判定 → 首屏写「没测」，不写「不比自己做差」；任何一次真实事件出现两个 agent 同时写同一分支 → 把接力从 setup 推荐项里拿掉，直到修好并有测试；累计到 $380 → 停下汇报。
时间滑了一周以上就砍范围不砍纪律：机械小活实验和确认轮已经移到发布后（2026-11-29），最后才动发布日期。

关于第一条的真实额度事件：要写到一半撞上额度，另一家接着做完，审查也独立，才算。**还没达成：** 2026-12-23 ccx 在真实额度上换过一次家，另一家做完了，但当时还没开始写文件，审查也不独立；写到一半撞上额度仍没验证。（第 10 格的次数另有标准。）

## 交接规则

1. 每个任务和每个阶段的交接都走 GitHub issue 或 PR：issue 写明做什么、验收标准、用什么模型、依赖，并链到追踪 issue（[#528](https://github.com/SUPERD6/relayline/issues/528)）。
2. 结果改变了计划，就用 PR 更新本文件和它的英文版，并在调整记录里写一行原因。预登记、冻结的数据和已登记的 SHA 的修改走它们自己的规则，不在本文件里改。
3. 统筹会话在每个阶段结束时检查一次路线图，并在记录里写一行（没有变化也写）。
4. 对外说的话遵守[工程标准](engineering-standards.zh.md)：没有样本量、版本、日期、限制和报告链接的数字不说。

## 调整记录

| 日期 | 改了什么 | 为什么 | 在哪 |
|---|---|---|---|
| 2026-11-25 | 首个公开版本：定位、三层、12 格地图、阶段 0–7、issue 和里程碑 | 让方案能通过 PR 随时调整；追踪 issue [#528](https://github.com/SUPERD6/relayline/issues/528) | [#535](https://github.com/SUPERD6/relayline/issues/535) |
| 2026-11-25 | 已花改为 $101.92（原约 $182），剩余预算 $348.08（到发布累计 $196–264） | 账本核对：$182 没有出处 | [#529](https://github.com/SUPERD6/relayline/issues/529) |
| 2026-11-25 | 肥上下文诊断改为约 225k 主档（重档约 360k），原为 352k；装了不用的判断线约 2,250 token | 实测真实主导重读中位 225,389（2026-10-23 至 11-25） | [#532](https://github.com/SUPERD6/relayline/issues/532) [#531](https://github.com/SUPERD6/relayline/issues/531) |
| 2026-11-25 | 更正「换一家接着干没有高星项目」；差异化收窄为接力包 + 执行式检查 + 回执 + 账本 | 查到 Orca 和 `/codex:transfer`；官方更新日志里没有自动跨厂商接力 | [#534](https://github.com/SUPERD6/relayline/issues/534) |
| 2026-11-29 | 阶段 1 完成，B = Unknown。B 组的问题移到阶段 5 底线对照（[#556](https://github.com/SUPERD6/relayline/issues/556) / [#600](https://github.com/SUPERD6/relayline/pull/600)）；新评测用记录不停机，外部干扰只记录、不停机（[#603](https://github.com/SUPERD6/relayline/issues/603)）。依赖 B 组行的 #538、#539 改用新评测的行，推迟到新评测之后 | B 组两次运行都被维护者机器上别的工作停下（120 行里的 77 和 9 行）；用户 2026-11-29 决定不再重跑 | [第二轮报告](research/2026-11-27-round2.zh.md) · [#538](https://github.com/SUPERD6/relayline/issues/538) · [#539](https://github.com/SUPERD6/relayline/issues/539) |
| 2026-11-29 | 发布前范围收缩。发布前保留：底线对照 [#557](https://github.com/SUPERD6/relayline/issues/557)（预登记 PR #600 仍是 draft）、肥上下文冒烟（已做完，$2.347）、地图页 [#549](https://github.com/SUPERD6/relayline/issues/549)、脚本修复 #616 / #617、0.8.0 上 PyPI、验证帖 #554、新手走查 #555。发布前新增：手动触发的接力演示（[#620](https://github.com/SUPERD6/relayline/issues/620)）、macOS/Linux 安装走查（[#621](https://github.com/SUPERD6/relayline/issues/621)）。移到阶段 7：肥上下文正式诊断、第 5 格（#548 / #607 / PR #608）、第 4 格确认轮 #560、#600 里的 H-B 探索、Gemini / Antigravity #609–#614。预算：已花约 $114，到发布累计约 $129–139（原 $196–264）；$450 上限不变；日期（01-09 闸门、01-19 发布）不变 | 按原计划到 01-19 公开发布时，取舍地图没有一格正式证明、真实额度接力事件 0 次；发布前再塞评测只会挤掉发布本身。用户 2026-11-29 决定：「按建议收缩」 | [#619](https://github.com/SUPERD6/relayline/issues/619) · [#620](https://github.com/SUPERD6/relayline/issues/620) · [#621](https://github.com/SUPERD6/relayline/issues/621) · 本 PR |
| 2026-11-29 | 对外页 [map.zh.md](map.zh.md) 出第一版：12 格、无一格已证明。第 9 格改为实测 Pass（第二轮 A 组）；第 2 格表里没有报告可链的「4 道开发题」比值已去掉 | 第二轮报告：A1/A2/A1x/A2x Pass；对外地图不用没有报告链接的数 | [#549](https://github.com/SUPERD6/relayline/issues/549) |
| 2026-11-30 | 付费底线对照（[#557](https://github.com/SUPERD6/relayline/issues/557)）推迟到公开发布之后；底线格和地图写「没测」；发布前新增付费评测花费变为 $0（发布后推算 $50–193，要先做至少 20 对的新试测）；已花 $119.34（原 $114.36 加上 $4.98 试测） | 2026-11-30 的试测（$4.98，目标 20 对、实得 10 个有效重复对，只有旧设置的 `self` 一臂）测得对数花费波动 0.164（上界 0.27）；功效到 0.80 约需 234 题 / $50–75 到 630 题 / $125–193（按试测的波动；不足 20 对时 #600 §3.1 取 σ = 0.8，任何预算都到不了 0.80），$25 以内功效上界下约 0.18–0.25、点估计下约 0.27–0.47（#600 §3.4），功效低时跑出来是 Fail 而不是 Unknown。维护者在统筹建议发布前不跑之后说：「都按你推荐的来」 | [#705](https://github.com/SUPERD6/relayline/issues/705) · [#557 试测评论](https://github.com/SUPERD6/relayline/issues/557#issuecomment-7270043013) · 本 PR |
| 2026-12-01 | 各行改成 2026-12-01 的现状，计划和日期没动。0.8.2 已在 PyPI（2026-11-30）；阶段 0–4、6–7 补了状态行（R1 等事件、R7 等第一次真实事件、新手走查只有 agent 代走、12-22 验证帖、01-09 闸门和 2027-01-19 发布不变）；第一层写明 Codex 第二轮已过；接力包可带 `--check`；#544 的回放和 #538、#539 在发布后；#561 验收里「底线对照有判定」已过期（#558 只等 #547 的正式诊断，在发布后）；「第二轮花费 $0」那行标明是 2026-11-25 的快照 | 这些行没跟上第二轮结果（A1x/A2x）、0.8.2 发版、已合并的接力项 R2–R6 和 R8，以及底线对照推迟（[#705](https://github.com/SUPERD6/relayline/issues/705)）；[#558](https://github.com/SUPERD6/relayline/issues/558)、[#561](https://github.com/SUPERD6/relayline/issues/561) 的条件；#540 上的审计补充 | [#540](https://github.com/SUPERD6/relayline/issues/540) · [#538](https://github.com/SUPERD6/relayline/issues/538) · [#539](https://github.com/SUPERD6/relayline/issues/539) · [#544](https://github.com/SUPERD6/relayline/issues/544) · [#555](https://github.com/SUPERD6/relayline/issues/555) · 本 PR |
| 2026-12-08 | 计划里加入一句话流水线（方案 → 实现 → 审查 → 文档，做成 `ccx way --preset`）：主动要才用，标实验性，检查命令不强制，分 6 个 PR，它等的修复已齐（#920、#922、#921 已由 [#926](https://github.com/SUPERD6/relayline/pull/926)、[#925](https://github.com/SUPERD6/relayline/pull/925)、[#935](https://github.com/SUPERD6/relayline/pull/935) 修复并合入），仍不早于 12-13；阶段、日期和证据结论不变 | 维护者提出并在 2026-12-08 同意。不早于 12-13：阶段 2 到那天之前不合新功能。标实验性；相关的唯一一次对照（[2026-10-25](research/2026-10-25-seven-cores-r2.zh.md)，ccx 0.4.0，7 道说明清楚的题 × 2 轮）里，规划 → 实现 → 验收做对 14/14，单个便宜模型 12/14（差别不显著），花费中位数是后者的 38.7 倍 | [#917](https://github.com/SUPERD6/relayline/issues/917) · 本 PR |
| 2026-12-08 | 和 OpenAI 官方 codex-plugin-cc 并存，不把 `ccx` 的派活换到它上面；定位里写明 | 维护者按推荐同意：插件只有一个方向（Claude Code → Codex），也没有写进文档的对外接口（读它的 README 和源码得出，v1.0.6，2026-12-08；没运行） | [#930](https://github.com/SUPERD6/relayline/issues/930) · [#931](https://github.com/SUPERD6/relayline/pull/931) · 本 PR |
| 2026-12-08 | 做新功能的同时瘦身：盘点完成，什么都没删，帮助文字和模型名两项已做 | 表面铺得宽了（`75850eb7` 上的盘点：57 条命令、432 个选项、262 个配置键；重算方法在 issue 里） | [#919](https://github.com/SUPERD6/relayline/issues/919) · [#927](https://github.com/SUPERD6/relayline/pull/927) · [#929](https://github.com/SUPERD6/relayline/pull/929) · 本 PR |
| 2026-12-12 | Codex 把整个项目审查了一遍之后，统筹把可靠性修复排到流水线「执行」那一步前面（批次和流水线的先后是统筹排的，不是维护者定的，维护者可以改）。顺序：**第一批**挡住错误放行（队列里只做了一半的一项被记成完成、过期或只做了一半的检查结论仍放行合并、没审完记成审查通过、账本行丢失或读不出、返修轮丢掉首轮设置、队列上限漏算首轮）；**第二批**恢复、接力和统一判断（收尾卡死和漏进账本、交接包不记分支、统一判断和验收结论字段、型号清单和花费上限。统一判断指一个只读函数，对同一条运行记录回答执行结束没有、要求做完没有、验的是哪一版、证据全不全，先给队列、合并预览和回执标题用；验收结论字段指输出里新加的一项，直接写这次验收过没过，旧字段不动）；**第三批** `ccx way` 统计、版本来源信息、STATUS。一句话流水线（[#917](https://github.com/SUPERD6/relayline/issues/917)）的六个 PR，维护者 12-09 定的是都做、不早于 12-13 开工；统筹排的做法是头两个（固定每步用谁、预览；都不执行任何东西）12-13 起做，真正执行步骤的第三个等第一批修完、统一判断有了方案再做，后三个顺延。维护者 12-12 定的四件事（都按推荐）：一、加「只允许用这些型号」的清单，默认空即不限制；二、设了花费上限但型号没价格时继续跑、明确说明；三、现有花费数字含义不改，另加整条任务总花费，队列判断超没超上限用新数字；四、第一批里两个修复交给 Codex 写。统筹方案里写明这次不做：不重写运行主循环（只在做统一判断时拆出「怎么判断」那一块）、不改 `ok` / `state` / 退出码的含义、不动自检文本的判定规则、不为这次审查另做新的真实评测（路线图原有的照旧）、不发版也不改公共默认型号。现在走到哪：按这个方案已合入 18 个 PR（含修的过程中发现的同类问题）：[#1056](https://github.com/SUPERD6/relayline/issues/1056)（[#1062](https://github.com/SUPERD6/relayline/pull/1062)）、[#1058](https://github.com/SUPERD6/relayline/issues/1058)（[#1063](https://github.com/SUPERD6/relayline/pull/1063)）、[#1053](https://github.com/SUPERD6/relayline/issues/1053)（[#1064](https://github.com/SUPERD6/relayline/pull/1064)）、[#1054](https://github.com/SUPERD6/relayline/issues/1054)（[#1066](https://github.com/SUPERD6/relayline/pull/1066)）、[#1055](https://github.com/SUPERD6/relayline/issues/1055)（[#1067](https://github.com/SUPERD6/relayline/pull/1067)）、[#1069](https://github.com/SUPERD6/relayline/issues/1069)（[#1074](https://github.com/SUPERD6/relayline/pull/1074)）、[#1069](https://github.com/SUPERD6/relayline/issues/1069)（[#1075](https://github.com/SUPERD6/relayline/pull/1075)）、[#1061](https://github.com/SUPERD6/relayline/issues/1061)（[#1073](https://github.com/SUPERD6/relayline/pull/1073)）、[#1079](https://github.com/SUPERD6/relayline/issues/1079)（[#1083](https://github.com/SUPERD6/relayline/pull/1083)）、[#1077](https://github.com/SUPERD6/relayline/issues/1077)（[#1084](https://github.com/SUPERD6/relayline/pull/1084)）、[#1057](https://github.com/SUPERD6/relayline/issues/1057)（[#1085](https://github.com/SUPERD6/relayline/pull/1085)）、[#1087](https://github.com/SUPERD6/relayline/issues/1087)（[#1088](https://github.com/SUPERD6/relayline/pull/1088)）、[#1078](https://github.com/SUPERD6/relayline/issues/1078)（[#1094](https://github.com/SUPERD6/relayline/pull/1094)）、[#1095](https://github.com/SUPERD6/relayline/issues/1095)（[#1097](https://github.com/SUPERD6/relayline/pull/1097)）、[#1068](https://github.com/SUPERD6/relayline/issues/1068)（[#1091](https://github.com/SUPERD6/relayline/pull/1091)）、[#1096](https://github.com/SUPERD6/relayline/issues/1096)（[#1103](https://github.com/SUPERD6/relayline/pull/1103)），以及型号清单 [#1059](https://github.com/SUPERD6/relayline/issues/1059)（[#1072](https://github.com/SUPERD6/relayline/pull/1072)、[#1076](https://github.com/SUPERD6/relayline/pull/1076)）。型号清单的方案分 7 步，只做了这 2 步。没价格的型号那件事（[#1060](https://github.com/SUPERD6/relayline/issues/1060)，[#1116](https://github.com/SUPERD6/relayline/pull/1116)）在审，写这行时还没合入。第四件事里，账本那项（[#1062](https://github.com/SUPERD6/relayline/pull/1062)）由 Codex 写成；审查那项（[#1067](https://github.com/SUPERD6/relayline/pull/1067)）第一版由 Codex 写，Codex 额度用完后由 Claude 一侧返工完成（两处依据是这两个 PR 的正文）。第三件事里，队列自己记的花费已改为算整条链（[#1073](https://github.com/SUPERD6/relayline/pull/1073)），运行记录、回执和账本没动；`ccx way` 另加总花费（[#924](https://github.com/SUPERD6/relayline/issues/924)）还没做。另有一批在审或等 CI：写这行时 13 个（不含本 PR 和两份预登记草稿 #600、#608），现状用 `gh pr list --repo SUPERD6/relayline --state open` 查。阶段、日期和证据结论不变 | 这次审查的 20 条发现逐条对源码核对过（只读代码，没有重跑它的实验）：12 条是真问题、4 条是有意设计但容易误读、4 条是统计问题，核对时又多发现 3 处。不少是同一类：结论和它对应的那一版内容、那一个任务脱了钩；自动往下走的步骤（包括流水线）要靠这些结论，所以统筹把它们排在前面。维护者 2026-12-12 同意的是四件事（都按推荐）；流水线此前定过的是 12-09「六个 PR 都做、不早于 12-13」；批次顺序、流水线各 PR 的先后和不做的清单出自统筹的方案，维护者可以改 | [#917](https://github.com/SUPERD6/relayline/issues/917) · [#924](https://github.com/SUPERD6/relayline/issues/924) · [#1059](https://github.com/SUPERD6/relayline/issues/1059) · [#1060](https://github.com/SUPERD6/relayline/issues/1060) · 本 PR |
| 2026-12-16 | 加入四件：两种用法（点名分工；一句「分工做」或换一家打开就自动做）、不写死哪一家、本地工作台、全部合入后再统一真实测试。只有一处提前：Antigravity 适配器（#609）从阶段 7 挪到现在，先用假命令行做；其余阶段、日期和证据结论没有重排 | 维护者 2026-12-16 定：整个产品要能主动用也能自动用；用什么做、用什么审是个人偏好，不进默认；先做完再测，发版另定。工作台是之前已同意的，这里补记 | [#1199](https://github.com/SUPERD6/relayline/issues/1199) · [#1200](https://github.com/SUPERD6/relayline/issues/1200) · [#1201](https://github.com/SUPERD6/relayline/issues/1201) · [#609](https://github.com/SUPERD6/relayline/issues/609) · [#1189](https://github.com/SUPERD6/relayline/pull/1189) · 本 PR |
| 2026-12-19 | 本机 MCP 交接先用离线示例验证 | 允许不同客户端异步交流，又不让一条消息触发执行 | [#1442](https://github.com/SUPERD6/relayline/issues/1442) |
| 2026-12-22 | A/B 自己做抽样默认关（`ab_self_rate` 0.1 改 0），是统筹在 2026-12-22 瘦身方案里定的削减；维护者 2026-12-22 同意（回答的问题里写明了代价） | 省额度：没有新实测，也不声称有。代价：日常 A/B 样本（[#532](https://github.com/SUPERD6/relayline/issues/532)）不再积累，想要时用 `ccx config set defaults.ab_self_rate 0.1` 打开 | [#1530](https://github.com/SUPERD6/relayline/issues/1530) [#1557](https://github.com/SUPERD6/relayline/pull/1557) |
| 2026-12-24 | 命令和选项可以走四步删掉（原来是「什么都不删」）；目前一个都没删 | 命令只增不减；维护者 2026-12-24 同意 | [CONTRIBUTING](../CONTRIBUTING.zh.md)「核心功能不丢」 |
| 2026-12-24 | 「第一次真实额度事件」写清怎样才算：写到一半撞上额度，另一家做完，审查独立。仍算没完成 | ccx 自己在真实额度上换家只有一次（2026-12-23），当时还没开始写文件，审查也不独立；打勾会让人以为整条路都试过。原定 12-22 的验证帖不定日期：等写到一半撞额度也验证过、发新版本时再说 | [#526](https://github.com/SUPERD6/relayline/issues/526) [#1891](https://github.com/SUPERD6/relayline/pull/1891) |
| 2026-12-27 | 先联测工作台和续做，再用新题比较。[#528](https://github.com/SUPERD6/relayline/issues/528) 接续 [#540](https://github.com/SUPERD6/relayline/issues/540)，[#541](https://github.com/SUPERD6/relayline/issues/541) 接续 [#526](https://github.com/SUPERD6/relayline/issues/526) | 启动时可能拿到编号却找不到任务。收到回复也无法证明已接手 | [#2167](https://github.com/SUPERD6/relayline/issues/2167)、[#1499](https://github.com/SUPERD6/relayline/issues/1499)、[进度](STATUS.zh.md) |
| 2026-12-30 | 同类小修可以合成一个 PR，小毛病记进总单，独立审查分三档（原来是一个 issue 一个 PR，都审得一样细） | 同时开着的小 issue 和小 PR 太多；维护者 2026-12-30 同意 | [AGENTS](../AGENTS.md)「Rules」、[审查分三档](engineering-standards.zh.md#审查分三档) |

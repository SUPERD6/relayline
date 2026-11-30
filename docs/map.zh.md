# 取舍地图

[English](map.md) · 中文 · 状态截至 2026-11-29 · 计划：[ROADMAP](ROADMAP.zh.md)（格子定义、过线条件、顺序）· 追踪 [#528](https://github.com/SUPERD6/relayline/issues/528)

**一句话：** relayline 有一张地图，回答「什么时候把活派给别的 agent 划算，什么时候不划算」。今天**没有任何一格被证明**（共 12 格：底线加第 1–11 格）。
有两件事测过且结果好：给子 agent 传它需要的共享上下文或记忆（第 9 格，下面写了限制）；一件事测出来结果差（小任务派出去，第 1 格），
一件事倾向差（只靠阅读式审查兜底，第 7 格，只有一轮）。其余都是线索、空白或 **Unknown**，每一行都写了要什么证据才能改状态。

## 怎么读一格

一格 = 一种任务 + 一种做法 + 它该赢的那一个维度。只有同时满足才算**证明**：在那个维度上同时赢过两种原始用法（主导自己做、
工具自带子 agent），在其他维度上的损失不超过事先写好的上限，并且证据是当前版本、新题、预登记、重复两轮。完整规则见
[ROADMAP](ROADMAP.zh.md)。格子没证明之前，默认是**自己做**。

状态词：**实测 Pass**（预登记检验通过，带它的限制）· **已否定**（测出来方向相反）· **倾向否定**（第一轮方向相反，但不足以定论）· **线索**（有数，但不是真实条件或比较对象不对）·
**Unknown**（没有可用结果）· **没测**。下面每个数字都链到出处报告，没有链接的数不用。美元都是 API 等价美元，不是账单。完整报告只存在本地的地方，用 issue 链接代替（[#531](https://github.com/SUPERD6/relayline/issues/531)、[#532](https://github.com/SUPERD6/relayline/issues/532)），数字在 issue 正文里，issue 被改动时可能变。

## 地图

| 格 | 任务与做法 | 赢在 | 今天的状态 | 证据（链接） | 什么能让它变绿 |
|---|---|---|---|---|---|
| 底线 | 装上、走默认路径 | 不比自己做差 | **没测** | 安装开销是按字符数推算的估计（±30%），不是真 CLI 实测：主导第一次请求约 710 token（范围 600–1,310），按 710 算占真实 225k 请求的 0.31%；但在 11–25k 的薄评测上下文里同样的 token 超过 1%（[#531](https://github.com/SUPERD6/relayline/issues/531)）。没有跑过混合任务的对比 | 底线对比里正确率差下界 > −0.10，总成本比上界 ≤ 1.1（[#556](https://github.com/SUPERD6/relayline/issues/556) 预登记，[#557](https://github.com/SUPERD6/relayline/issues/557) 运行） |
| 1 | 小任务（自己做 ≤ 3–4 次请求）派出去 | — | **已否定** | Polyglot pg1：经主导派出去答对 12/30，自己做 25/30；派出去每个成功的成本是自己做的 3.1 倍。题小、接口严格、只有一套设置（[pg1](research/2026-10-31-polyglot-pg1.zh.md)） | 不用证明：正确做法就是自己做。剩下要证明的是「路由到自己做」不花钱，也就是底线（[#545](https://github.com/SUPERD6/relayline/issues/545)） |
| 2 | 中等任务、上下文短、同厂商便宜模型先做 | 总成本 | **Unknown** | 第二轮 B 组最终是 **Unknown**：两次正式运行都被维护者机器上的其他工作停下，第 1 次停在 120 行里的 77 行（派活那一臂还一个子 agent 都没启动，`WinError 206`），第 2 次停在 9 行，所以它们的比值说明不了便宜先做的问题。2026-11-29 维护者决定不用最后一次允许的重跑（[第二轮报告](research/2026-11-27-round2.zh.md)）。做法不同（跨厂商，Codex 子 agent）的小规模测试 G3（6 题）没过，只作背景：便宜先做答对 2/6，自己做 3/6，成本 0.60 倍，墙钟 2.72 倍（[第一轮](research/2026-11-14-unified.zh.md)） | 问题并入和「自己做」的底线对比（[#556](https://github.com/SUPERD6/relayline/issues/556)、[#557](https://github.com/SUPERD6/relayline/issues/557)），用记录不停机的模式跑（[#603](https://github.com/SUPERD6/relayline/issues/603)）；新研究的结果不算第二轮。B 组原来的条件：正确性非劣效边界 0.15，单题与总成本比 ≤ 0.8，墙钟中位数比 ≤ 2（[#536](https://github.com/SUPERD6/relayline/issues/536)、[#537](https://github.com/SUPERD6/relayline/issues/537)） |
| 3 | 中到大任务、上下文短、跨厂商便宜子 agent | 总成本 | **线索，互相矛盾** | 旧代码上 ccx 每个成功 $0.063，主导自己做 $0.090（0.70 倍），两边都答对 29/30；是逐点读数，不是统计非劣效（[hc1](research/2026-10-29-hc1-holdout.zh.md)）。相反，上面 pg1 派出去是 3.1 倍。离线回放脚本已有（[#544](https://github.com/SUPERD6/relayline/issues/544)，脚本在 [PR #596](https://github.com/SUPERD6/relayline/pull/596) 合入），还没有公布它的结果 | 在已有数据上算神谕上界和回放（[#544](https://github.com/SUPERD6/relayline/issues/544)）；要变成证明，还需要一轮付费、新题的测试满足：总成本比上界 ≤ 0.8，正确率下界 > −0.15 |
| 4 | 长任务 + 上下文肥 + 跨厂商 | 主导厂商的额度 | **线索，没在真实条件下测过** | G4 长任务诊断（8 道用过的题）：只算 Claude 自己的花费，ccxlong 是 self 的 24%（$0.25 对 $1.03），答对数相同（7 = 7）；但总成本 1.39 倍、墙钟 4.98 倍，正式判定是 Fail（[第一轮](research/2026-11-14-unified.zh.md)、[评测规则决定](research/2026-11-17-eval-rule-decisions.zh.md)）。主导真实每次请求重读的中位数是 225,389 token，薄的评测上下文会低估交接能省多少（[#532](https://github.com/SUPERD6/relayline/issues/532)）。肥上下文诊断在 2026-11-29 做了一次 2 个单元的冒烟（一道开发题，n = 1）：只算诊断，**不作为这一格的证据**，数字见 [#547 的一条评论](https://github.com/SUPERD6/relayline/issues/547#issuecomment-7267948522)。正式诊断和确认轮（[#560](https://github.com/SUPERD6/relayline/issues/560)）放在公开发布之后 | 肥上下文三臂诊断（[#547](https://github.com/SUPERD6/relayline/issues/547)，对比臂 [#546](https://github.com/SUPERD6/relayline/issues/546)），再用新题确认（[#560](https://github.com/SUPERD6/relayline/issues/560)）：主导厂商花费几何均值比上界 ≤ 0.6，同时总成本 ≤ 1.2 倍、正确率下界 > −0.15、墙钟 ≤ 3 倍，且不差于自带子 agent。进入确认轮的条件：主导厂商花费比 ≤ 0.7。排在公开发布之后 |
| 5 | 一批说明清楚的机械小任务，在一次便宜运行里做完 | 成本，也许速度 | **线索** | 十个小模块在一次 Codex 运行里：两轮都 10/10 答对，$0.0049 和 $0.0039，83 秒和 68 秒；让它用自带子 agent 的那一臂两轮都没有启动子 agent，也是 10/10（[seven-cores r2，2.4 节](research/2026-10-25-seven-cores-r2.zh.md)）。和主导自己做比：**没测** | 机械批量实验，带一个自己做的对照臂：总成本比上界 ≤ 0.8，正确率下界 > −0.15，墙钟如实报（[#548](https://github.com/SUPERD6/relayline/issues/548)，没跑；公开发布之后） |
| 6 | ≥ 4 块互不相关的大块并行 | 速度 | **线索**（真实场景没跑） | 十块：1 路 68–83 秒，3 路 47–52 秒，10 路 29–31 秒；token 为 172k / 132k（1 路，两轮）→ 296k / 316k（3 路）→ 977k / 981k（10 路），报告称 7.4 倍；全部 10/10 答对。基线是一次 Codex 运行，不是主导自己做，块也很小；每多一路约多 93k 启动 token（[seven-cores r2，2.4 节](research/2026-10-25-seven-cores-r2.zh.md)） | 在真实可并行的活上跑一轮并行格测试：墙钟中位数比 ≤ 0.7，正确率不更低，报告 token 倍数（不设 1.2 倍护栏）。上线前不排期（[#564](https://github.com/SUPERD6/relayline/issues/564)） |
| 7 | 高风险改动 + 另一家的阅读式审查 | 更准 | **倾向否定**（从地图删掉） | pg3b，一轮、29 张自检回执，审查也没跑隐藏测试：15 张没过隐藏测试，审查却全部放行（[pg3b](research/2026-11-03-pg3b-receipts.zh.md)） | 不再推进，由第 8 格取代 |
| 8 | 高风险改动 + 执行式敏感检查 | 更准（回执可信） | **没测** | hc2：19 张普通 `ok` 回执里 0 张假阳性，但 95% 上界约 15%，只有 6 张是 `done`，判不了 2% 这条线（[hc2](research/2026-11-04-hc2-holdout.zh.md)）。B 组最终是 Unknown，没有可用的行可以跑它 | 在底线对比的行上，回执假阳性点估计 ≤ 2% 且上界 ≤ 5%（[#538](https://github.com/SUPERD6/relayline/issues/538)，等那个对比）；普通 `ok` 回执少于 59 张时这一格不能判 Pass |
| 9 | 派活时带共享上下文和记忆 | 派出去不掉准确率 | **实测 Pass，带限制** | 第二轮，新的更难的题，每组 47–48 个有效配对（Claude 一侧的 A1、A2 只有一轮：列出只为透明，暂不可引用）：共享上下文（A1 haiku、A1x Codex luna）不一致对 43/0 和 44/0，记忆（A2、A2x）42/0 和 41/0；Holm 校正后 p 全部 ≤ 9.1×10⁻¹³（[第二轮](research/2026-11-27-round2.zh.md)）。第一轮，用过的题，Codex：上下文 4/21 → 20/21，记忆 2/18 → 16/18（[第一轮](research/2026-11-14-unified.zh.md)）。Codex 一侧的结论已有两轮通过，Claude 一侧只有一轮 | Claude 子 agent 再做**第二轮**，之后才能引用它的数字。即便如此，这一格比的是「带信息 / 不带信息」，不是和自己做或自带子 agent 比，所以不满足完整的「证明」定义 |
| 10 | 额度用完，换另一家接着干 | 更快（少等） | **没测** | 目前**真实额度事件 0 次**（需要 5 次）。发布前计划做一次手动触发的演示（[#620](https://github.com/SUPERD6/relayline/issues/620)），它会标明是演示，不计入这 5 次。模拟事件能跑通，真实事件是否触发钩子是 Unknown（[relay](relay.zh.md)、[STATUS](STATUS.zh.md)）。原始做法是等重置后接着干 | ≥ 5 次真实事件，≥ 80% 接上并做完，同时报告少等了多久（[#520](https://github.com/SUPERD6/relayline/issues/520)–[#527](https://github.com/SUPERD6/relayline/issues/527)、[#541](https://github.com/SUPERD6/relayline/issues/541)） |
| 11 | 主导上下文太肥，接力到新会话 | 省主导额度 | **没测** | 只有上下文大小的测量：每次请求重读的中位数 225,389 token，样本 40,242 次请求，2026-10-23 到 11-25，一台机器一个用户（[#532](https://github.com/SUPERD6/relayline/issues/532)） | 前后对比每次请求的重读量；最多做到「线索」（[#532](https://github.com/SUPERD6/relayline/issues/532) 的每周重算） |

## 这张地图没说什么

- 它从不说「每种任务都更快、更省或更准」。串行派活在测过的运行里都更慢（G3 墙钟 2.72 倍，G4 4.98 倍，见[第一轮](research/2026-11-14-unified.zh.md)）；现实的目标是每格赢一个维度。
- 第 9 格是唯一有预登记 Pass 的格子，它的题是特意做成「这条信息必须有」的（基线按设计几乎全错）。它证明的是「信息需要时，这个机制管用」，
  不说真实任务多常需要它，效应大小也不能直接搬到真实工作上。第二轮只有 Claude Sonnet 主导、一台 Windows 机器、一个固定版本。
- 没分析的开发题运行结果，以及这里没有报告可链的数字，一律不引用；ROADMAP 里曾有过这类数字的地方，地图里不写。
- 这张地图背后的所有评测都在一台 Windows 机器、一个用户、一个工具版本上做。它们不说明在别的机器或别的用户那里会怎样。
- 分流器（`lead.route_map`）默认关（[配置](../config/tiers.toml)、[STATUS](STATUS.zh.md)）。所有格都关时它就等于「自己做」，所以底线只剩安装开销（[ROADMAP](ROADMAP.zh.md)）。

## 与 ROADMAP 的一致性

上面每格的状态沿用 ROADMAP，并按第二轮结果更新了第 2 和第 9 格，又按 2026-11-29 收缩发布前范围的决定更新了第 4、5、6、8 格。格子状态变化要走 PR，同时更新
[ROADMAP.zh.md](ROADMAP.zh.md)、本页和英文版。

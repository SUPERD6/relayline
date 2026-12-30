# P4 累计花费修正

[English](2026-11-04-p4-cost-accounting.md)

证据是工程测试和对已保留开发结果的只读重算，没有新增模型调用。题目、门槛、预算金额和产品行为不变。

Claude Code 2.1.316 恢复会话后的 result 事件中，`total_cost_usd` 与 `modelUsage` 是会话累计值，
`result.usage` 是本次调用值。原脚本相加累计值，重复计入了之前的轮次。
现在每局每组单独保留已校验的累计基准，初始为零。`lead_cumulative_usd` 保存本轮累计，
`lead_previous_cumulative_usd` 保存上轮可信累计，`lead_usd` 是二者差值。
`usd`、`known_usd`、每局累计、Budget 和 summary 都使用差值。

`lead_result_usage` 保留本次 result usage，`lead_model_usage` 汇总各模型的累计计数。
仅当逐轮相加的 `input_tokens`、`output_tokens`、`cache_read_input_tokens`、`cache_creation_input_tokens`
分别等于 `modelUsage` 的 `inputTokens`、`outputTokens`、`cacheReadInputTokens`、`cacheCreationInputTokens` 时，
`cost_cumulative_check=true`。字段缺失、非整数或负数也判校验失败，`cost_errors` 记录原因。
累计费用缺失、非有限数、负数、倒退、usage 校验失败或会话 ID 不符时，主导费用未知：
`lead_usd=null`、`usd=null`、`cost_complete=false`。已知子智能体费用仍入账。
保留最后可信基准，未知记账会停止运行；后续收据不能自动补平未知间隙。
任务失败但收据完整有效时，仍记入已观察到的费用。

再次核实了 `claude --version` 和 `claude --help`：版本 **2.1.316**。
help 只说明 `--max-budget-usd` 限制 print 模式 API 花费，没有说明 resume 下按单次还是整个会话判断，
计划中对此明确记为 **Unknown**。现有预算上界仍是调度政策，不是供应商账单保证。

可以从任意目录只读重算，旧行必须显式指定对应的 artifacts 运行目录：

```text
python /path/to/repo/scripts/eval/p4_long_session.py --recompute /path/to/p4dev-results.jsonl --artifacts-root /path/to/p4dev-results-artifacts/20261104-231406Z --tag p4dev --split dev
```

命令只向 stdout 输出修正行及全部行、干净行 summary，不写原始文件，不运行预检或模型。
新行已保存规范化计数，可以省略 `--artifacts-root` 重算。缺日志、缺轮次和校验不符均保留未知，不退回原先重复计算的数字。

附注（2026-12-01，#769）：`result` 的 `subtype` 不是 `success`（或 `is_error` 为 true），且四个 `usage` 计数和
`total_cost_usd` 全为 0，是崩溃清零的收据，判成本未知，不再算已知 $0（`lead_result_error` 会写明）。
规则的代价：在任何 API 调用前就报错（确实没花钱）的 result 也会判未知，该会话后面都变未知。没抓到、仍判已知 $0 的：没有
`subtype`/`is_error` 的全零 result、`is_error` 是字符串 "true" 的、`success` 且计数为 0 的。只凭行重放时用行里存的 `subtype`
（行里没有 `is_error`）。已发布的行不变。

附注（2026-12-01，#770）：一次调用打出多个 `result`（规则 v2）时，判定字段不再只读最后一个。行里的 `subtype` 取任一轮第一个
非 `success` 的 subtype（都成功则取最后一轮的，同以前），不新增行字段。`lead_cap_hit`（以及 `cap_hit`）在任一轮以
`error_max_budget_usd` 结束时为真。`env_failure` 扫描每个出错的 result 里的登录/额度文字；若它停下的这个单元的多个 result 无法求和
（`rc` 不为 0，或最后一个 result 之后流还在继续），lead 的花费未知，行保持 `cost_complete` 为 false、`usd` 为空，不记成 $0。
成本规则（计数求和、累计花费）和崩溃检查（#769）不变。只凭行重放时，崩溃检查拿到的是行里存的（最差）`subtype`，带流重放拿到的是
最后一轮的，前者只会更保守。本附注之前写的行存的是最后一轮的 `subtype`，多个 result 里第一轮的错误只有流里看得出。
`recompute_rows` 从不改写已存的 `subtype` / `lead_cap_hit`。已发布的 22 行（`p4dev` 6、`p4final` 16）都是单个 result 且全为
`success`，所以没有任何一行变化。

附注（2026-12-01，#779）：运行时因 `result` 的 `session_id` 不是 lead 的而判成本未知的行，只有当时那一行保持未知；
只凭行重放时，`recompute_rows` 拿行自己的 `session_id` 跟自己比，`lead_usd` 变成已知、`side_cost_status` 变成 `Pass`
（`usd` 仍为 null，因为原行 `cost_complete` 为 false）。这个判定已经以 `session_match` 存在行里，所以重放现在多要求
`session_match is not False`；不加字段、不加规则。没有 `session_match` 的行照旧。带流重放本来就判未知（流里的 id 和行里的不同）。
已公开的 22 行（`p4dev` 6、`p4final` 16）都存了 `session_match: true`，没有变化。

附注（2026-12-02，#775）：臂摘要里可以出现 `side_cost_status = Pass` 同时 `cost_unknown > 0`。这是可接受的，不是 bug。
`scripts/eval/p5_costs.py` 的 `costs()` 要求 `lead_usd` 和 `ccx_usd` 已知、账本归属一致，它不读行的
`cost_complete`。`cost_complete` 是在 `costs()` 之后才设置的，可能因为 `costs()` 看不到的原因变成 false（例如 `session_match`
检查，见 `p4_long_session.py` 的 `Episode.step`；只凭行重放时 `recompute_rows` 沿用原行的值），所以 Pass 和 `cost_unknown` 可以并存。`aggregate`
再把各行的 Pass 汇总（`p5_costs.py`）。Pass 不能替代 `cost_unknown`。每条判决路径各自按行挡住未知行：P4 总结的 `complete`
要求 `cost_unknown == 0`（`p4_long_session.py` 的 `summary`，由 `arm_summary` 统计）；预登记正文把 `cost_unknown > 0` 判 Unknown
（[G3](https://github.com/SUPERD6/relayline/blob/33ab84a39da04c358e47f97744eff0ec70ae4713/docs/research/prereg/2026-11-07-unified.md?plain=1#L70)、[G4](https://github.com/SUPERD6/relayline/blob/33ab84a39da04c358e47f97744eff0ec70ae4713/docs/research/prereg/2026-11-07-unified.md?plain=1#L85)）；`unified_summary.py` 的 `baseline_block` 中，`unknown_cost_units` 统计未知行并传给
`BS.baseline_verdict`；P5 门要求每行 `cost_complete is True` 且 `usd` 已知，另外还要求 `side_cost_status == "Pass"`
（`p5_costs.py` 的 `gates`）；配对分析要求 `valid()`，它要求 `usd` 已知（`unified_summary.py`），「全部行」分析把未知行按预留计。
有些路径还额外要求 Pass（`p5_costs.py` 的 `gates`、`unified_summary.py` 的 `claude_usd`、`handover_overhead.py` 的 `unit`）。`cost_known_usd`
名字上就是已知部分。所以要把 `cost_unknown` 和 `side_cost_status` 一起读。不改代码、字段和规则。已公开的 22 行（`p4dev` 6、
`p4final` 16）`cost_complete` 全是 true（对本机留存、未提交的 `.ccx/eval/p4dev-results.jsonl` 和 `p4final-results.jsonl` 逐行数过），没有影响。

附注（2026-12-02，#771）：行里 `lead_usage.output_tokens` 是主会话流里逐条消息计数之和（`r5_timeline.lead_stream`，由
`p4_long_session.py` 的 `telemetry` 调用），而流式消息的 `output_tokens` 多是占位值，所以系统性偏低。下面的数字是对本机留存、
未提交的 `.ccx/eval/p4final-results.jsonl`（16 行）逐字段数出来的：`lead_usage.output_tokens` 是 23 到 718；同一行本轮自己的
`lead_result_usage.output_tokens`（本轮 `result.usage`）是 472 到 12142。`lead_model_usage` 是整个会话到目前为止的 `modelUsage`
累计值（`p4_long_session.py` 的 `lead_result` 和 `LeadCost.observe`），所以只有第 1 轮能直接对比，第 2 轮及以后它包含了前面各轮。
四条第 1 轮的行，`lead_usage` 对 `lead_model_usage`（第 1 轮时等于 `lead_result_usage`）：642/4815、23/713、26/591、574/4337。
准确的数在哪：`p4final` 的 16 行看 `lead_result_usage`（本轮）；`p4dev` 的 6 行根本没存 result 用量字段，对不了；已发布的 22 行都没有
`lead_summed_usage`（只有规则 v2 之后写的新行才有）。谁在读 `lead_usage`：p4 里没有任何读取方；`r5.lead_mix`（读 r5 结果文件）用它估算
token 构成，给 `--dry-run` 估别的 lead 模型的价格比，没数据时回退 `LEAD_MIX_ASSUMED`；r5 时间线报告里 lead 的 `tokens` 用同一个函数
（`usd` 取自 result，不受影响）。没有任何判决读它。为什么不改：`lead_stream` 与 r5 时间线重算共用，改它会让重新生成的已发布 r5 数字变化，
且已有 JSON 字段保持原含义（engineering-standards 第 4 节）。代码里只加了注释。修法放到下一轮预登记再定（新 p4 行不再写 `lead_usage`；
r5 从 `result.usage` / `modelUsage` 取数，并把旧文件的 `lead_usage` 只当占位）。

附注（2026-12-02，#776）：用了原生子 agent 的单元，在「`usage` 四个计数必须等于 `modelUsage` 计数」的规则下会判 `cost_unknown`
（`p4_long_session.py` 的 `LeadCost`）：按代码，`LeadCost.observe` 里 `totals` 与 `expected` 只要有任何差值，检查就失败，
加上错误「modelUsage counters missing/invalid or differ from summed result.usage」，`lead_usd` 为 None，花费按预留记。这是按设计偏安全，
不是数据损坏。只有 fat-context 诊断里的 `fatnative` 臂会碰到：默认臂没有 `Agent` 工具（`r3.py` 的 `lead_argv` 只给 `builtin` 加；`fat_arms.py` 的
`with_native_tools` 给 `fatnative` 加）。已发布的 22 行（本机留存、未提交的 `.ccx/eval/p4dev-results.jsonl` 和 `p4final-results.jsonl`）
里都没有 `parent_tool_use_id`，所以没有用过子 agent；本机 `.ccx/eval/*-artifacts` 里的原始 lead 流这次没有重扫。发布前不改：没有真实带子 agent
的流可以拿来验证规则（流里子 agent 消息的输出计数大概率同样是占位值，如 #771；这是推测，没在真实流里验证），不新增未验证的规则。
下一轮预登记如果让 `fatnative` 进正式评测，必须先取一个真实小单元，量出 `usage` 与 `modelUsage` 的差值，以及它是否等于子 agent 的用量；
再在「按差值对账」和「照旧判未知」之间选。在此之前 `fatnative` 的花费一律按预留计。

保留的开发数据重算结果如下，全部行和干净行口径一致：

| 指标 | self | ccxlong | ccxlong / self |
|---|---:|---:|---:|
| 花费，美元 | 0.258323 | 0.397702 | 1.539553 |
| 做对 / 尝试 | 1 / 3 | 0 / 3 | 0 / 1 |
| 墙钟中位，秒 | 47.563 | 135.688 | 2.852806 |

每组只完成预登记四题中的三题，原门槛下结论仍是 **Unknown**。
派活和只读一行仍同时变化；这份不完整开发数据不能支持正效果说法。

统筹已授权更新共享假 CLI，使其符合真实收据协议：累计费用为 $0.10/$0.20/$0.30/$0.40，
modelUsage 逐轮累计，usage 只含本次；每次实际费用仍为 $0.10。原有断言全部保留。
新增独立回归测试检查两组的累计值和本次字段，本次跟进没有修改记账校验及其保护逻辑。

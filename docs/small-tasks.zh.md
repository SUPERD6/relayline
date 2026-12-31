# 小活由你正在用的 AI 自己做

[English](small-tasks.md)

出厂设置下，小活不派给别家，由正在和你说话的那个 AI 自己做：最多改一个源文件的活，`ccx route` 和 `ccx propose` 会回答
`do-it-yourself`（`routing.small_self`，默认开；`ccx config set routing.small_self off` 关掉）。原因：小题经主导派给最便宜的型号，
30 题做对 12 题，主导自己做对 25 题，每次成功的花费是自己做的 3.1 倍（[pg1](research/2026-10-31-polyglot-pg1.zh.md)）。
同样的题由脚本直接派、没有主导也没人检查，做对 9 题，每次成功的花费是自己做的 0.57 倍。
「一个文件」这个界线本身没有和别的数比过。

- **点名谁做就给谁**，不论大小：「让 Codex 做」，或者你自己敲 `ccx run --to codex`。你要求分工时拆出来的块（`ccx q run`）
  也照派。AI 替你点名也一样（`ccx run --to codex`，或 [MCP 工具](mcp-jobs.zh.md)里的 `to`），带 `--project`、`--autonomy` 也一样。
  只有很小又没点名的活才会被退回，回答里会说想照样派该怎么写：写明给谁，或者带 `--force`。
  角色（`--role`）不算点名。
- **每一档都是这一条规则。** `save`、`cheapest` 两档（`policy.picked`）以前连小活也派，`balanced` 以前会派简报很长的单文件活；
  现在只有关掉这个开关，或者碰上下面几种情况才派。
- 这几种情况不用这条规则，照旧选人派活：你的 AI 自己额度快用完、对话已经很长、需要只有 ccx 才给得了的东西（撤回快照、
  worktree、另一家）、要的是只读（`--mode read`）、估计要 45 分钟以上、不知道要改几个文件（任务里只提到一份文档，比如一份方案，
  不算知道）。回答里的 `small_self.why`
  写明是哪一种（不知道大小时没有这一项）。

这是给 AI 的建议，不是锁：AI 不先问就直接 `ccx run` 时，只有很小、又没用 `--to` 写明给谁的活会被退回。想让一个文件的活也退回，
用下面的 `routing.small_self_run`（你选了档位时它不拦）。

## 两个实验性开关

两个都默认 false。保留全部命令、选项、现有 JSON 含义及退出码。

| 配置 | 开启后的行为 |
| --- | --- |
| `routing.small_self_run` | 点了名的活也算：`ccx run` 启动或转后台前复用 `routing.small_self` 判断。已知主导（不是 ccx 子智能体、user 或 unknown）收到 `state="small_self"`、`delegated=false`、自己做的提示及 `--force` 提示。沿用路由拒绝的退出码 0，表示未派出。 |
| `routing.strict_escalate` | 在 `ccx/plan.py` 中，无 check 的写任务、命中严格接口规则的 brief 跳过最低 T1 档（也识别 Codex gpt-6-luna low）。较强起点不变；`--no-escalate` 仍执行这一起点下限，它不是失败重试。 |

文件数来自 `--files` 或 brief 中已存在的文件路径（只提到文档不算）；`routing.small_self_by=cost` 时复用现有实验性成本估算。
大小未知就继续派。保留已选档位、长上下文、额度紧张等例外；`--worktree` 也继续派。读任务跳过小活拦截。
`--force` 绕过小活拦截，不绕过独立的升档护栏。`routing.small_self` 仍然只影响建议。

严格接口采用不区分大小写的词法规则：`strict interface` / `strict-interface`，
`exact signature`、`exact output`、`exact match`（空格或连字符），`must return/raise/accept/match`，
或 `严格接口`、`精确匹配`、`必须返回`。可能漏掉改写，也可能匹配引文，不表示理解或验证了接口。
普通写任务有 `--check` 就不升档，除非命中上述规则。仅实际升档时，route 新增 `strict_escalate`，记录原档、新档和触发原因。

评测用 `scripts/eval/r5.py run --arms ccx2small` 显式选择。主导和命令措辞沿用 ccx2，追加遇到
`state=small_self` 自己实现的说明。独立 hub 在启动主导前设置并断言两个开关；结果行记录
`small_self_run.applied` 和账本判断，即使没有启动 ccx run 也记录。该组同时改两个因素，不能分别归因。本单未跑付费评测。

证据仅为 **engineering check**，效果 **Unknown**。保守保留 `small_self_files=1`、
`small_self_overhead_usd=0.035`，依据见[开发集报告](research/2026-11-04-small-calibration.zh.md)。

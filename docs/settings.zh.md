# 日常用的设置

[English](settings.md) · 中文 · 回到 [README](../README.zh.md)

这里只列日常用的设置，别的不用管：所有命令、选项和配置项在[高级页](advanced.zh.md)，随仓库发布的默认值和说明在
[`config/tiers.toml`](../config/tiers.toml)。

用 `ccx config set <键> <值>` 改（`ccx config get <键>` 查看）。这几个不能这样改：两个 `daily_usd` 上限、
`defaults.auto_escalate`、`subagent.clean`、`subagent.codex_lean_tools`、`review.fix_rereview`、`review.context`。
它们写在 `<hub>/ccx/tiers.toml` 里，只写要改的键。

在 Windows 上，另一条命令保存 `<hub>/ccx/settings.toml` 时，读取可能短暂受阻。打开文件被拒绝时，
ccx 每隔 10 毫秒重试一次，最多重试 3 次。若仍被拒绝，或 TOML 格式有误，正常加载配置时仍会报错。

## 日常用的

| 设置 | 干什么 | 默认 | 什么时候改 |
|---|---|---|---|
| `routing.mode` | 派活总开关 | `auto` | 设 `off` 就不再派新活；审查和 `ccx ask` 照常 |
| `defaults.tradeoff` | 按什么倾向选模型：`save`、`balanced`、`fast`、`cheapest`，或 0 到 1 | `save` | 宁可多花钱换速度 |
| `policy.picked` | 你固定选定的档位：`save`、`balanced`、`fast`、`cheapest` 或 `none`。该档要派的活直接算你已同意，不再先提议；[小活](small-tasks.zh.md)在每一档都由你的 AI 自己做。自主级别照样管用：带 `--project` 或 `--autonomy` 的运行在 `L0`、`L1`（默认 `L1`）时改文件前会停；普通 `ccx run` 只有 `L0` 会停 | 空 | 不想每次都确认 |
| `review.mode` | 改动的独立审查（见下） | `read` | `on` 每次改动都审，`off` 不审 |
| `autonomy.level` | 总管不问你能做多少：`L0` 只给建议，`L1` 只读的活自己派，`L2` 还能改文件、合并小分支（实验性） | `L1` | 想每件事都先批，或少批一点 |
| `run.max_usd` | 每件活的花费上限（API 等价美元），不管哪个命令、哪条连接派的，两步之间和干活途中都检查。可能超出一点：正在进行的请求会做完，正在跑的审查一般也会做完。没有价格的模型它算不进去；只在结束时才报用量的工具，一次尝试的途中它停不住（[功能](features.zh.md)）。只写普通的数字：写成 `"$5"` 这样的，除了自己带了 `--max-usd` 的新活（`ccx run`），别的都不开工，`ccx doctor` 会说原因。| `0`（不限） | 按 token 付费，或想设个上限 |
| `defaults.timeout_sec` | 每次尝试的时限（秒） | `1800` | 长任务老超时 |
| `security.allowed_models` | 只限制列表里点名的那一家：它只能用列出的模型（`agent:model`，用 `;` 分隔）。没点名的**不受限**：只写了 `codex:` 的项时，`claude`、`dsh` 用什么模型都行。子智能体自己再开的子智能体也不受这个名单限制 | 空（不限） | 有些模型不能用 |
| `projects.roots` | 去哪些目录找你的项目（用 `;` 分隔） | 空 | 想让 `ccx projects`、`ccx where` 找得到 |
| `ui.lang` | `ccx ui` 和 ccx 写进对话的话用 `zh` 还是 `en` | 不设（页面跟浏览器，写进对话的是英文） | 想要中文，或固定一种语言 |
| `providers.<name>.daily_usd` | 按量付费的模型来源每天最多花多少美元；dsh 用你自己的密钥时是 `pay_per_token.dsh.daily_usd`；0 到 10000 | `1.0` | 用了这类来源、想换上限 |

## 三个容易误会的

- `review.mode`：`read` 和 `tests` 触发审查的条件和 `auto` 一样，区别只在审查员做什么（读改动，还是写测试并运行）。
  `tests` **不推荐**：15 个错的结果一个都没确认抓到（[测试审查](test-review.zh.md)）。
- `review.skip_when_clean` 单开不起作用：还要把 `check.sensitivity` 设成 `warn` 或 `escalate`，因为只有确认过
  `--check` 在改动前是失败的，运行才算“干净”。
- `defaults.auto_escalate` 设成 `false`，运行就不会升到更强的模型，和 `defaults.max_escalations` 设成 `0` 一样。
  一处不同：挑第一个模型的路由只看 `defaults.max_escalations`。

## 实测过、不推荐

这些开关仍然保留、默认关着。每个都实测过，结果不够好：

| 设置 | 实测结果 |
|---|---|
| `dispatch.cheap_first` = `true` | **不推荐**：Fail，做对 2/6，自己做是 3/6（[实测](measured.zh.md#unified-round-1)） |
| `subagent.clean` = `true` | **不推荐**：Fail，做对 27/30，基线 30/30（[实测](measured.zh.md#experimental-switches)） |
| `review.fix_rereview` = `focus` | **不推荐**：回放门槛没过（[实测](measured.zh.md#other-experimental)） |
| `subagent.codex_lean_tools` = `true` | **不推荐**：按登记规则 Fail，做对 29/30，基线 30/30；事后解读为未定（[实测](measured.zh.md#experimental-switches)） |
| `review.context` = `true` | **不推荐**：回放里已知 bug 28 次抓到 11 次，不附时 19 次（[决策记录](DECISIONS.md) 2026-10-26；[维护](maintenance.zh.md)） |

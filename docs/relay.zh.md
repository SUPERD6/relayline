# 实验性额度接力（不推荐）

[English](relay.md)

**改用 `ccx run --carry-on`**，例如 `ccx run --carry-on claude --to codex`（[功能](features.zh.md)）。会话因为什么停的都可以，不用事先登记目标，也不用打开什么。换过去之前要知道：

- 它也是实验性的。真的 Claude Code、Antigravity 会话各接成过一次，都是故意结束进程，不是真的用完额度；Codex 目前只用假 CLI
  试过，再加一段真的旧会话空跑（`--dry-run`）。
- 它起的是另一家的一次运行，不是新的主导对话。
- 它会读旧对话。你在里面提的要求（遮掉密钥）和一页「做到哪了」（计划、最后的话、改过的文件、最后的命令）会交给接手的那一家。
  额度接力不从对话里取文字：交出的是登记过的目标、进度和下一步（ccx 自己起的 Codex 运行，则是交给它的任务）、git 状态（带文件名）和分支；
  会话文件只用来统计用量。
- 没写下收尾的会话（窗口被关、进程被杀）、在等你回答的、后台起过东西没看到结束的、看不出停没停的，先确认它停了，再加 `--old-stopped`。分不清是哪段对话、哪个文件夹时，它不启动，并说缺什么。

额度接力保持默认关闭，以后会去掉。

## 三步走

需要一个 Git 工作区，以及 Claude Code 或 Codex。接力**默认关闭**，且是**实验性**功能（见下面的细节）。

1. **开启**，只做一次：

   ```text
   ccx config set relay.enabled true
   ccx sync --only hooks --apply
   ```

2. **Claude Code 撞到额度上限时，你只做一件事：停掉旧会话**（以及它自带的自动恢复等待）。不用敲命令：钩子已经存好了交接包和一个通知文件 `.ccx/relay/<id>.notification.json`，里面有包 id 和第 3 步的命令骨架（`--budget-seconds` 要你自己填，真要启动再加 `--launch`）。如果钩子是在 Git 仓库外运行的（或 Git 查询超时），通知里给的是 `packet_path` 而不是命令，`continue` 要在 Git 仓库里执行。之后对同一会话的手动 capture，若其最新的包是“可能只是限速”，会沿用这个提示，直到出现已确认的额度包或加了 `--force-unconfirmed`。如果通知写的是“可能只是限速”，也可以选择等一等；仍要启动的话，第 3 步还要加 `--force-unconfirmed`。没有目标的包不能接续（`agent-delegate` 技能通常会替你记下目标）：自己运行 `ccx relay capture --session-id SESSION_ID --goal "要完成什么"`，它会存一个**新**包，第 3 步用新包的 id。

3. **到另一家继续**，包 id 取自通知文件：

   ```text
   ccx relay continue PACKET_ID --to codex --budget-seconds 300 --old-stopped --launch
   ```

   可以先不带 `--launch`，只预览 prompt，不启动模型。`--old-stopped` 表示你已经做完第 2 步；这只是你的声明，ccx 无法验证。Codex → Claude 用 `--to claude`，但只覆盖 ccx 自己启动的 Codex 会话（`ccx run --to codex`）；你自己打开的 Codex 会话不在覆盖范围内。

另一家的新会话开场还会多打印一行，提示有未处理的包和这条命令（#523）；它不会自己接续。

可复现的**手动触发**演示（真跑 Claude↔Codex，不是自然额度事件）：[relay-demo.zh.md](relay-demo.zh.md)。

## 细节

下面是完整说明。三步改写没有删任何一条，只是挪了位置。

证据等级：**engineering check**，只有假 CLI 检查和 Claude 已捕获事件回放。
默认 `[relay] enabled = false`。现有派活判定、JSON 字段、命令和退出码保持不变。
本功能保存交接包，再由显式命令在另一家启动新主导；不透明接管已打开的终端或桌面会话。

### 保存与接续

在 Git 工作区运行，`SESSION_ID` 换成源会话 id：

```text
ccx config set relay.enabled true
ccx sync --only hooks --apply
ccx relay capture --session-id SESSION_ID --goal "完成解析器" --progress "解析器已写一部分" --next-step "核对 diff 并跑解析器测试"
```

`capture` 按会话保存上下文供后续钩子读取。请在有意义的进展后更新；不从私有对话记录提取目标和进度。
`relay.enabled=true` 时，`agent-delegate` 技能会让主导在开工和每个里程碑处自己运行 `capture`（#521），`--session-id` 用它自己的会话 id（`CLAUDE_CODE_SESSION_ID`；钩子按事件里的 `session_id` 找上下文），这样钩子产生的包里就有目标，不用人手敲；relay 关着时技能什么都不做，也不读私有对话记录。
Claude 的 `StopFailure` 钩子使用 matcher `rate_limit`，执行 `ccx relay capture --hook`。
交接包和 `.notification.json` 通知原子写入工作区 `.ccx/relay/`。
包内有 `captured_at`（UTC ISO 8601，固定格式 `YYYY-MM-DDTHH:MM:SSZ`，即 capture 开始的时间，早于 Git 快照；旧包没有该字段，照常读取）。语义随保存者而异：`StopFailure` 钩子触发时近似额度事件时间（误差几秒）；手动 `ccx relay capture` 是人执行命令的时间；接续者撞限后再保存的交接包是接续者结束之后的时间。按“事件后 N 小时内接续”这类时限评判时，先按 `source` / `quota_signal.source` 区分再用。钩子写的包还带 `by_hook: true`。同一会话的 `StopFailure` 钩子在 30 分钟内再次触发、且旧包没被 `continue` 用过（没有 `.launch-lock`，没有 `.continue-*.json`）时，钩子更新那个包和它的通知，不再新写；包里多出 `repeats`（这个包代表几次触发，只触发一次的包没有这个字段）、`first_captured_at`（第一次触发）和 `last_seen_at`（最近一次触发）。`captured_at` 始终是它旁边 `git` 快照的时间：后一次触发的快照完整且 HEAD 相同，两者一起换成新的；快照失败或不完整，只动 `repeats` 和 `last_seen_at`。已确认的额度用完不会被后来的未确认限速降级。手动 capture 的包和没有 `by_hook` 的旧包不会被合并进去。所以包的文件时间和 `captured_at` 不再等于第一次触发的时间，要看 `first_captured_at` 和 `last_seen_at`。

钩子触发更新已有的包时，30 分钟从最近一次触发（`last_seen_at`，没有就用 `captured_at`）算起，不是从第一次。下面这些情况另写一个新包：旧包的快照不完整、新的也不完整；新捕获带来旧包没有的额度确认，或旧包里没内容的文字（goal/progress/next step），而它的快照又不完整；HEAD 不同；2 秒内拿不到文件夹锁；旧包写不进（钩子里替换重试合起来最多约 1.5 秒）。`continue --launch` 认领包之后会重读，发现钩子在 `continue` 读包之后改过它（只有 `repeats`、`last_seen_at`、`first_captured_at` 变了不算）就拒绝启动，重新运行 `continue` 即可。
包里还有显式目标、进度、下一步、源会话、Git HEAD、有上限的暂存与未暂存 diffstat、未提交文件清单和接手命令，不存全文 diff。包里的 `git` 还记当前分支 `branch`（detached HEAD 记成 `(detached HEAD)`；查不到时不写这个键，旧包没有它）。`relay continue` 输出 `branch_at_capture`、`branch_now` 和 `branch_changed`（`true` / `false`，任一边没有分支时为 `"Unknown"`），并在给新主导的提示词里写明两边分支；分支不同只写明，不拒绝继续（#1133）。
缺失上下文写 `Unknown`；目标未知时禁止接续。未跟踪文件只列清单、不复制；不读取私有 transcript。
capture 写入本地 `.ccx/relay/.gitignore`，避免交接包进入 Git。若仓库没有忽略 `.ccx/` 的其余内容，capture 还会按工作区提示一次（手动 capture：写到 stderr 并放进通知的 `warning` 字段；钩子：只放进通知，不消耗「只提示一次」的标记）。这些文件否则可能被误提交，也会占用交接包里未提交文件列表的名额。怎么忽略由你定：在项目 `.gitignore` 加 `.ccx/`，或加到 `git rev-parse --git-path info/exclude` 指向的文件里。ccx 不会改这两个文件，不在 Git 仓库里时保持静默；ccx 自己发起的运行（`capture_from_run`）有意不提示（#681）。已知：只有 `.ccx/relay/` 时仍会提示。文件清单最多 200 条、每条 512 字符；diffstat 与上下文摘要分别最多 4,096 字符。脏文件指纹在快照时限内读取最多 200 个路径、8 MiB 的内容，只存 SHA256。私有路径（`.ccx`、`.codex`、`.claude`）、仓库外链接和第 200 个之后的文件被跳过，一律不打开：私有路径只哈希名字，所以增删能看到、内容修改看不到（工具状态如日志在运行中本来就会变）；仓库外链接和第 200 个之后的文件还会哈希 `lstat` 的大小和修改时间（链接还会哈希它自己的目标字符串，只读链接本身、不打开目标；Windows 目录联接同样算链接；仓库内的联接同样只哈希目标字符串、不跟进目录），所以修改或改指向也能看到。指纹不再因此整体变成 Unknown（#647）。钩子保持每条 Git 命令两秒、快照总计六秒；手动 capture/continue 默认每条 30 秒、每次快照 120 秒，`--git-timeout-seconds 60` 可改为 60/240 秒。接续者再次保存交接包时也沿用该设置；不改变模型墙钟预算，也不新增配置键。超时先保存含 Unknown 快照、原因和重试方法的最小包再通知；Git 快照 Unknown 时禁止接续，需先看 `git status`，用更长超时手动重新 capture，再用该超时 continue。子智能体钩子（`CCX_DEPTH > 0` 或 `CCX_ROLE=subagent`）静默返回。

先停止旧会话、其子任务及额度自动恢复等待，再用 capture 输出的包 id：

```text
ccx relay continue PACKET_ID --to codex --budget-seconds 300 --old-stopped
ccx relay continue PACKET_ID --to codex --budget-seconds 300 --old-stopped --launch
```

上述停止旧会话的步骤适用于已确认额度耗尽的交接（`state=quota_stopped`）。裸 StopFailure
`rate_limit` 保存为 `state=rate_limit_unconfirmed`，通知“可能只是限速，可以等一下或手动接续”，
不建议停止旧会话。可用 `relay continue ... --to codex --budget-seconds 300` 查看准备结果，
无需强制确认或停止声明。真正启动必须显式带 `--force-unconfirmed --old-stopped --launch`；
force 不绕过工作区锁、已知写进程检查、Git 核对或预算。旧 StopFailure 和 rate_limit_event 包
缺少 `usage_confirmed=true` 时也要求 force。

**新主导的进程拿到什么（#910）。** 和目标 CLI 的原生子智能体做同样的清理（`ccx/childenv.py`）：保留自家的登录，去掉固定名单上别家的变量；`security.env_pass` 放行名单上的变量。`--to claude` 且调用方的 `ANTHROPIC_BASE_URL` 是某个已配置 provider 的时，去得更多，和第三方主导起的 Claude 子智能体一样：名单上的全部（所有 Claude / OpenAI 登录和地址，包括 `CLAUDE_CODE_OAUTH_TOKEN`，以及 Gemini 和各 provider 的 key），外加名单外任何以 `_API_KEY`、`_AUTH_TOKEN`、`_BASE_URL` 结尾的变量，让 Claude 连回 Anthropic；这时 `security.env_pass` 只能放回不属于 Claude / OpenAI 登录和地址的名字。如果你只靠 `CLAUDE_CODE_OAUTH_TOKEN` 环境变量登录 Claude，新主导就没有登录了：先用 Claude Code 自己登录一次（`/login`），或者在没设 `ANTHROPIC_BASE_URL` 和 provider key 的终端里运行 `relay continue`（这两个办法都未在真实 Claude 上验证）。`security.env_scrub = false` 恢复原来的继承方式。旧主导的 Claude Code 收件箱变量无论开关都不传。启动记录写用的哪条规则（`env_rule`）和扣掉的变量名（`env_withheld`，只记名字）。新主导自己的工具和子智能体从这份环境起，要用到被扣下的变量就写进 `env_pass`。

第一条只准备 prompt 和 argv，不调用模型。`--launch` 才显式启动受监督的 `codex exec --json --sandbox workspace-write`（带 `codex_subagent.write_reach` 的参数：默认不能联网、不能写别的文件夹；你的 `config.toml` 放开得更多时会提示一句）或 `claude -p --output-format stream-json --verbose --permission-mode acceptEdits --permission-prompts none`。Claude 的原生文件编辑权限不等于 Codex 的操作系统沙箱，其他工具仍可能被拒绝；不启用权限绕过。退出码零但没有观察到工作区改动时返回 `no_changes`，不报成功；验证仍为 `not-run`（除非人给了显式 `--check`，见下文）。每个 `<包>.continue-*.json` 启动记录带 `started_at`（格式同上；晚于抢工作区锁、早于子进程启动；旧记录没有），记录进入最终状态时（含监督进程被中断、超过时间预算）再写 `ended_at`（格式同上；接续还在运行时没有，#483 之前写的旧记录也没有，读取方退回文件修改时间）。
子进程退出后 relay 自己的后处理（额度信号解析、交接 capture、工作区快照）抛异常时，记录会写成 `state=postprocess_error`，附简短 `error` 和 `ended_at`（保留子进程的 `exit_code`），并重新抛出异常，记录不再停在 `running`；此时工作是否完成为 Unknown，每日额度页判 `unknown` 而不是失败（#487）。
子进程退出码零但改动检测为 Unknown 时，单独返回 `changes_unknown`，提示人工查看 `git status`，
ccx 命令退出码为 2。记录中的 `exit_code` 仍指子进程，所以可以保持零。

`ccx relay continue` 的退出码：

| 结果 | 退出码 |
|---|---|
| 包已准备好（没带 `--launch`） | `0` |
| 启动的子进程以状态 `exited` 结束、子进程退出码为零、没有检查失败 | `0` |
| 检查失败或 broken、`no_changes`、`changes_unknown`、`quota_stopped`、`rate_limit_unconfirmed`、`interrupted`（监督进程被中断、超过时间预算）、`check_interrupted`、`postprocess_error`、`main_moved`（期间有提交从这个仓库推上了远端主线），或子进程退出码非零 | `2` |

检查通过也不会把上面任何一个 `2` 的结果变成 `0`。用法错误（参数不对、缺少 `--old-stopped` 这类确认、`relay.enabled` 没开）是 CLI 在任何东西启动前就报错退出。
2026-11-05 重新核对 **Claude Code 2.1.316 --help**：即使使用 `acceptEdits`，
`--permission-prompts none` 也会自动拒绝需要询问的工具。没有显式 `--check` 时交接包没有可信的检查命令，有也
不增加 `--allowedTools` 授权。Claude 提示词说明原生编辑权限及 Bash/PowerShell/测试可能被拒绝，
要求无法检查时报告具体被拒绝的命令，并将测试标为 `not-run`。
预算必填，必须是有限正数，单位为**墙钟秒数**，不是美元上限。此新主导路径的美元记账和封顶 **Unknown / 尚未实现**；token 用量会记账（见下一段，#524）；不单独约束原生子任务花费。

**用量账本（#524）。** `--launch` 的子进程结束后，ccx 往 hub 账本追加两行 `relay_usage`（汇总运行的统计会跳过它们）：`side: new` 是新主导，`side: old` 是旧主导。新主导那行取 CLI 自己在 stdout 里打印的用量（Claude 的 `result` 事件、Codex 的 `turn.completed`），换算方式与子 agent 运行相同。旧主导那行从它自己的会话文件读，只有接力包写明会话 id 时才读（截至交接时刻往前 7 天；更长的会话会被截断，所以该行带 `window_days`，是下限）。读不到的写 `usage: "Unknown"` 并带 `reason`，不估算；写账本失败只会在记录里显示 `usage_ledger: failed: …`。`ccx report` 按 agent 分两边列出（`summary.json` 的 `relay`，看板里一张卡片）；同一个包启动两次时每边只算最后一行；不并入总计，因为主导的轮次本来就从各 CLI 的会话文件统计了。
准备和启动前都检查暂存与未暂存 diffstat、HEAD 和当前状态。HEAD 变化时需人工核对后重新 capture。未提交修改有变化时交给新主导检查，绝不 reset。
prompt 要求新主导先检查半成品和运行相关检查，再编辑；这不能证明模型遵守，`verification` 仍为 `not-run`，除非 ccx 自己跑了显式给的 `--check`。
监督器保存 argv、prompt、PID、退出码和 stdout/stderr 日志；到时终止子进程树并保留半成品。
新主导输出显式限额拒绝时，即使退出码为零，也会保存新的交接和通知；不会自动启动另一家。
持久包声明禁止同一包重复启动，工作区级锁阻止不同包同时启动。锁记录 PID 和时间，失效锁必须先人工核对孤儿进程；启动进程失败会释放两把锁。启动前检查同 Git 工作区（含子目录）的已知 ccx 运行 PID，并和 `ccx run --carry-on` 占同一把文件夹锁：那边有一个在干活、或文件夹锁不上时不启动。没有 ccx 记录的原生进程及自动恢复状态仍为 Unknown；`--old-stopped` 是必需的用户声明，不能证明所有写入者已停止。外部强杀监督器可能留下 CLI；没有 watchdog，也不自动恢复。

### 新会话开场提示未处理的接力包（#523）

`relay.enabled = true` 时，原来就在跑 `ccx mem delta` 的开场钩子（Claude Code 和 Codex 两边）会多补一行纯文本：本工作区里有一个来自**另一家**的包，状态是 `quota_stopped` 或 `rate_limit_unconfirmed`，且还没有 `<包号>.continue-*.json` 运行记录。这行写明包号、一句话目标和 `ccx relay continue ...` 命令，并提醒先确认旧会话已停、先问用户。两类包不会被提示（#646）：手动 `ccx relay capture` 的里程碑包（`quota_signal.source=manual`，它不是停机，要继续就显式运行 `ccx relay continue <包号>`），以及同一 `source_session` 里已有更新的包被接续过的旧包（视为已处理；没有有效会话号或没有 `captured_at` 的包不做这种匹配）。它只看不做：不会继续也不会启动，所以“旧会话已停”的声明和用户的同意都和以前一样。接力关闭、没有包、或包来自同一家时，钩子不多输出任何内容。
已按 hooks 文档核对（2026-11-26，Claude Code 2.1.316、codex-cli 0.164.0）：两边 SessionStart 钩子的纯文本 stdout 都会进上下文（JSON 形式是 `hookSpecificOutput.additionalContext`；ccx 沿用纯文本，和其他开场行一致，Codex 一侧由 `hook_text` 在前面加一行普通文字，免得输出被当成 JSON）。还没有在真实的 Claude→Codex 上录屏（只有假 CLI 测试）。

### 显式 `--check`：由 ccx 自己跑命令作证（#522）

默认：不给 `--check` 就什么都不发生，`verification` 和以前一样是 `not-run`。它在同一个 `relay.enabled` 开关里，没有第二个开关。

```text
ccx relay capture --goal "Finish the parser" --check "python -m pytest -q tests/test_parser.py"
ccx relay continue PACKET_ID --to codex --budget-seconds 300 --old-stopped --launch --check "python -m pytest -q tests/test_parser.py"
```

* 唯一接受的来源是人亲手给的 `--check`：capture 时（写进包里的 `check` = `cmd`、`source` 为 `capture-flag`、`sha256`），或 continue 时（`source` 为 `continue-flag`；会替换包里自带的，并标 `overrides_packet`）。包只是数据，不是授权：它放在工作区里，新主导（和旧主导）都能写，谁都能算出来的哈希或来源标签证明不了什么。所以包里存的 check **只显示、不执行**，除非人在 continue 时再加 `--use-packet-check`（或重新敲 `--check`）；加了之后，`source` 不认识、`sha256` 与 `cmd` 对不上、或格式不对，在准备和启动两步都会**说明原因并拒绝，什么都不跑**。检查以你的权限在新主导的沙箱外运行，跑的是新主导可能改过的文件（比如 `conftest.py`），命令行会告诉新主导并写进账本（前 200 字符）：别放密钥。命令会留在该会话保存的上下文里，之后同一会话的捕获会带上它，除非你另给一条。
* 不会告诉模型去跑它，也不给额外权限（不改 `--allowedTools`），提示词只说明 ccx 会自己跑。
* 子进程结束后（工作区锁仍持有，没有别的写入者），ccx 在同一个工作区用普通检查运行器（`workspace.run_check`，同样的 shell 规则和输出尾部）跑这条命令，把 `verification` = `pass` / `fail` / `broken` / `unconfirmed` 与 `check_result`（退出码、秒数、输出尾部、`timed_out`）写进启动记录，并往账本写一行 `relay_check`（hub 的 `ledger.jsonl`，汇总运行的读取方会跳过它）。超时算 `fail`（`check_result.timed_out` 为真）；`broken` 表示命令根本没法测（缺 Bash、pytest 用法错误、起不来）；`unconfirmed` 表示命令正常结束，但一个测试都没跑、从输出看不出跑没跑，或报告里说有测试失败（见[检查什么时候算通过](check-counts.zh.md)）。只要不是 `pass`， `ccx relay continue` 退出 2，不管子进程自己的退出码是什么。
* `--check-timeout-seconds`（默认 900）限制命令时长（Windows 上 `shell` 命令的挂死孙进程可能比超时活得久：共用检查运行器的已知限制，另行跟踪）。无论子进程是什么状态（正常退出、`no_changes`、到时间预算被停）都会跑，因为它评判的是工作区而不是子进程；监督进程自己被中断时不跑。不带 `--launch` 的准备只显示检查，不执行。
* 子进程因额度停下后写出的下一个交接包会带着实际跑过的那条检查。运行期间记录写 `state=checking`，被中断则写 `check_interrupted`。

### Codex → Claude：只覆盖 ccx 自己启动的 Codex 会话（#525）

2026-11-26 用 codex-cli **0.164.0**（`codex --version`、`codex exec --help`，没有运行模型）对照 [Codex hooks 文档](https://learn.chatgpt.com/docs/hooks) 核对：文档列出的事件有 `SessionStart`、`SessionEnd`、`SubagentStart/Stop`、`PreToolUse`、`PermissionRequest`、`PostToolUse`、`PreModelRequest`、`PostModelRequest`、`PreCompact`、`PostCompact`、`UserPromptSubmit`、`Stop`、`Interrupt`，**没有额度类事件**（没有 `StopFailure`，也没有 quota / rate limit 的事件或 matcher）。所以用户自己在应用或终端里开的 Codex 会话，ccx 收不到任何信号：**不覆盖**，ccx 也不装 Codex 额度钩子。

覆盖的是 **ccx 自己启动**的 Codex 会话（`ccx run --to codex`；不含 Codex CLI 上的 DeepSeek，也不含一次性的 `ask`/审查运行）：ccx 读它的 `codex exec --json` 事件；运行以确认的额度拒绝收尾、且没有改派给别家时（`ccx run` 能改派 Claude 时会自己改派，所以实际是 `--no-fallback` 或没有别的可用 agent），存一个接力包（`source: codex`，目标取原任务、没有就取简报，状态 `quota_stopped`）和通知，结果里带 `relay` 字段与 `ccx relay continue PACKET --to claude ...` 命令。只有 `relay.enabled` 打开才做；只认确认的额度（不算容量、认证、未确认的限速）；不会自己启动 Claude；这一步出错也不会让委派失败。用 `--worktree` 时包存在那个 worktree 的 `.ccx/relay` 里，要在那里执行接续命令。`ccx relay continue --launch` 启动的子进程撞额度，本来就会存下一个包（见上）。

真实形状：拒绝**文案**是实录（codex-cli 0.164.0 自己的日志，2026-11-25：`You've hit your usage limit. Visit https://chatgpt.com/settings/usage to purchase more credits or try again at <时间>.`），出现在 `error` 或 `turn.failed` 外层里就能识别（测试里的两种外层都是我们自己构造的）。`exec --json` 包在外面的 JSON **没有抓到**（文档只写了 `error`、`turn.failed` 事件名，没写字段）：真实拒绝录到之前记 **Unknown**，录到后替换合成样本。

### 信号与原生功能重叠

`ccx/quota_signals.py` 优先识别已知用量窗口被拒绝、显式 `usage_limit_reached` 或错误包中的明确额度文案。
StopFailure 和被拒绝的 rate_limit_event 缺少这些证据时保留 `rate_limit_unconfirmed`；
仅有重置时间或每分钟请求限制不能证明额度耗尽。认证、网络、账单错误、正常额度读数和任意工具/用户/模型正文
不算额度耗尽。原派活的历史限额分类逻辑不变。
`tests/data/real_signals` 中 Claude 样本来自脱敏实录；**Codex 限额样本是合成的**，只有拒绝文案是实录（见上）；`exec --json` 的外层 JSON 仍是 Unknown。

2026-11-05 核对：`claude --version` / `claude --help` 为 **2.1.316**；`codex --version` / `codex exec --help` 为 **0.164.0**。未调用真实模型。

* [Claude hooks 官方文档](https://code.claude.com/docs/en/hooks#stopfailure)：StopFailure 的输出和退出码不能让会话继续。实现的提示音使用文档允许的 `terminalSequence` 例外；`-p`/SDK 会忽略它，落盘通知仍可查看。
* [Claude settings 官方文档](https://code.claude.com/docs/en/settings-reference#autocontinueatusagelimit)：原生 `autoContinueAtUsageLimit` 等待同一账号恢复后自动继续，默认 true，要求 2.1.234 起。它与等待/恢复重叠，不提供跨厂商接力。ccx 不修改此设置；换家前需停止原生等待，避免双写。本轮抓取的官方页面未找到准确的 `quota_auto_resume_*` Notification matcher 名称，记 **Unknown**。
* [Codex 非交互模式官方文档](https://learn.chatgpt.com/docs/non-interactive-mode)：`codex exec --json` 可给独立监督器提供事件。抓取的 [Codex hooks 文档](https://learn.chatgpt.com/docs/hooks) 未确认对应的限额 StopFailure 钩子，记 **Unknown**；不安装 Codex 限额钩子。

### 桌面一分钟检查（2026-11-05，待本人验证）

1. 在一次性 Git 项目按上文开启并同步钩子。桌面 Code 标签页不支持 `/hooks`，用下面两种办法之一检查注册：(a) 在终端运行交互式 `claude`，输入 `/hooks`；(b) 直接看 `~/.claude/settings.json` 里的 `hooks.StopFailure`（ccx 写入的是 `~/.claude/settings.json`，Windows 上是 `%USERPROFILE%\.claude\settings.json`；桌面 app 是否读取同一个文件没有单独验证）。两种办法都要确认有 matcher `rate_limit` → `ccx relay capture --hook`。如果桌面会话没触发钩子，先重开会话再试。
2. 若正常使用的会话已经自然限额，发一个无害请求，查看 `.ccx/relay/*.notification.json` 是否新增，检查包里的桌面会话、HEAD 和脏文件。尚未限额时只检查钩子可见性，实际事件投递仍为 **Unknown**，不要为了验证耗尽额度。
3. 停止旧会话及其自动恢复。运行不带 `--launch` 的 `relay continue ...` 查看另一家的交接内容。

2026-11-10 已用模拟的 StopFailure 事件（经 stdin 喂给钩子命令）验证能写出 `.ccx/relay/*.notification.json`（状态 `rate_limit_unconfirmed`）；真实限额时桌面是否触发钩子、提示是否可见仍为 **Unknown**。一分钟可核对注册；实际限额事件需要已限额会话，不能承诺一分钟内验证。

真实额度事件发生时，按[事件登记模板和步骤](quota-event-log.zh.md)存证据；“钩子没触发”也是正常结果之一（可能是原生 auto-continue 接管了）。

关闭方法：`ccx config set relay.enabled false`，再 `ccx sync --only hooks --apply`。关闭时遗留 capture 钩子静默无操作。uninstall 只移除 ccx 的接力 handler，保留其他 handler。

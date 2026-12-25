# 手动触发的接力演示

[English](relay-demo.md)

额度接力已不推荐：改用 `ccx run --carry-on`（[relay](relay.zh.md)）。

> **这是手动触发，不是自然额度事件。** 没有任何人撞到额度：旧一方的接力包是手动用 `ccx relay capture` 存的，
> 新主导是手动用 `ccx relay continue --launch` 起的。它只证明**交接这条路能走通**（存包 → 另一家 → ccx 自己跑检查
> → 回执 → 账本两行）；**不**证明真实的额度事件会触发钩子，也**不计入**[路线图](ROADMAP.zh.md)第 10 格的
> "5 次真实事件"。真实事件请记在[额度事件登记](quota-event-log.zh.md)。

| | |
|---|---|
| 实跑日期 | 2026-11-29（本机时间，UTC-5） |
| relayline | 提交 `ef08fcd9`（当时的 main） |
| Claude Code | 2.1.316 |
| Codex CLI | codex-cli 0.172.0 |
| 方向 1 | Claude → Codex：**真跑，成功**（从 `--launch` 到回执 51 秒） |
| 方向 2 | Codex → Claude：**真跑，成功**（从 `--launch` 到回执 20 秒） |
| 花费 | 只用订阅额度，每个方向一个极小任务；没用 API key，没碰登录 |

这里的"旧一方"要说清：**并没有真实的旧会话**，只是在包里记了来源厂商（`--source`）。所以账本里旧一方那行是
`Unknown`（"old lead's session id is Unknown"），这是诚实的答案。有真实会话时，加 `--session-id`，ccx 才能从
CLI 自己的文件读出那个会话的用量。

## 任务

临时目录里一个三行的 Python 小项目：`calc.add` 误写成减法，`check_calc.py` 在它返回 `a + b` 之前一直失败。
旧主导没做完的状态是一个未跟踪的笔记 `OLD_LEAD_NOTES.md`。

一条命令搭好并打印要敲的所有命令（只用标准库，Windows / macOS / Linux 通用）：

```text
python scripts/demo/relay_manual_demo.py setup DEMO_DIR                  # Claude -> Codex
python scripts/demo/relay_manual_demo.py setup --source codex DEMO_DIR2  # Codex -> Claude（换一个新目录）
```

它还给演示单独的 hub 和配置（`DEMO_DIR` 里的 `CCX_HUB`、`CCX_CONFIG`），不碰你真实的 `~/.ccx`，只在这份私有配置里打开
`relay.enabled`。它不启动任何模型。先把它打印的两个环境变量设进你的 shell，再按步骤来。下面 `$D` 指 `DEMO_DIR`，路径已缩短。

## 逐步（Claude → Codex，真实输出）

下面的命令按 bash 写法展示（`\` 续行、`$D`）；脚本会把同样的命令打印成单行。

**0. 检查一开始就会失败（故意的）。**

```text
$ cd $D/repo && python check_calc.py
AssertionError: add(2, 3) = -1, expected 5
```

**1. 旧一方（Claude）：存接力包。** 记下包 id。

```text
$ python ccx.py relay capture --cwd $D/repo --source claude \
    --goal "Fix calc.add so that python check_calc.py passes (add must return a + b)" \
    --progress "Found it: add() in calc.py subtracts. Not fixed yet. sub() is correct, do not touch it." \
    --next-step "Edit calc.add, then run python check_calc.py" --check "python check_calc.py"
{
  "packet": "974709f60add463c8caabfa7b664a7f2",
  "state": "captured",
  "message": "Quota relay captured; stop the old session before continuing.",
  ...
}
```

**2. 预览（不启动模型）。**

```text
$ python ccx.py relay continue 974709f60add463c8caabfa7b664a7f2 --cwd $D/repo --to codex \
    --budget-seconds 300 --old-stopped --check "python check_calc.py"
{ "to": "codex", "state": "prepared", "verification": "not-run", "git_checked": true,
  "argv": ["codex", "exec", "--json", "--sandbox", "workspace-write", "-"], ... }
```

`--old-stopped` 只是你自己的声明："旧会话已停"。这里本来就没有旧会话，所以是真的。

**3. 新一方（Codex）：真正启动。** 同一条命令加 `--launch`。

```text
$ python ccx.py relay continue 974709f60add463c8caabfa7b664a7f2 --cwd $D/repo --to codex \
    --budget-seconds 300 --old-stopped --check "python check_calc.py" --launch
{
  "to": "codex", "state": "exited", "exit_code": 0,
  "started_at": "2026-11-30T03:27:12Z", "ended_at": "2026-11-30T03:28:03Z",
  "changes_observed": true,
  "verification": "pass",
  "check_result": { "exit": 0, "seconds": 0.1, "tail": "check ok\n", "timed_out": false },
  "usage_ledger": { "new": "known", "old": "Unknown" },
  "ledger": "written", ...
}
```

`verification: pass` 来自 **ccx 自己**在 Codex 停下后跑的检查，不是 Codex 自己说的。

**4. 仓库里改了什么。**

```text
$ git diff
-    return a - b          # BUG: should be a + b
+    return a + b
$ python check_calc.py
check ok
```

**5. 账本两行**（`python scripts/demo/relay_manual_demo.py ledger $D`，已精简）：

```text
{"type": "relay_usage", "side": "new", "agent": "codex",
 "usage4": {"input_tokens": 32137, "cached_input_tokens": 168448, "output_tokens": 811}, "quota_units": 201396.0}
{"type": "relay_usage", "side": "old", "agent": "claude",
 "usage": "Unknown", "reason": "old lead's session id is Unknown"}
```

从 `capture` 到回执约 56 秒（存包 22:27:07，回执 22:28:03，本机时间），其中 Codex 运行 51 秒。

## Codex → Claude（真实输出）

步骤相同，换成 `--source codex` / `--to claude`，用新目录。Claude Code 2.1.316 以 `claude -p`、
`--permission-mode acceptEdits --permission-prompts none` 运行。

```text
{ "to": "claude", "state": "exited", "exit_code": 0,
  "started_at": "2026-11-30T03:28:15Z", "ended_at": "2026-11-30T03:28:35Z",
  "changes_observed": true, "verification": "pass",
  "check_result": { "exit": 0, "seconds": 0.1, "tail": "check ok\n", "timed_out": false },
  "usage_ledger": { "new": "known", "old": "Unknown" } }
```

```text
{"type": "relay_usage", "side": "new", "agent": "claude",
 "usage4": {"input_tokens": 10, "cache_write_tokens": 46721, "cached_input_tokens": 182821, "output_tokens": 1216},
 "quota_units": 230768.0}
{"type": "relay_usage", "side": "old", "agent": "codex", "usage": "Unknown", "reason": "old lead's session id is Unknown"}
```

从 `capture` 到回执约 21 秒。改动同样是那一行修复。

## 这份演示证明什么、不证明什么

- **证明：** 在这台 Windows 机器、这两个 CLI 版本下，交接路径两个方向都能走通：包里带着目标、进度、下一步和未跟踪的
  笔记；新一家启动、改工作区、停下；ccx 自己跑检查并记 `pass`；账本写出两行 `relay_usage`。
- **不证明：** 真实的 `StopFailure` / 额度事件能触达钩子（仍是 **Unknown**，见 [relay.zh.md](relay.zh.md)）；旧一方的
  用量能被读到（没有真实会话 id 时是 `Unknown`）；更大的任务能扛过交接。只有一个极小任务、每个方向跑一次、没有重复，
  读不出成功率。
- 变数：当天的模型选择和 CLI 默认值；上面两个耗时都是单次测量。

回到 [relay.zh.md](relay.zh.md)。

# 用 ACP 来接一家智能体

[English](acp.md) · 中文

**实验性。** tiers.toml 里的 `[acp] agents` 写明哪几家走 ACP、不走它们自己的命令行参数。出厂是空的，都不走。目前只有 `antigravity` 能写：

```sh
ccx config set acp.agents antigravity      # agy 走 ACP
ccx config set acp.agents ""               # 换回它自己的命令行参数（出厂设置）
```

## ACP 是什么

ACP（Agent Client Protocol）是一套公开的约定，给「要指挥编程智能体的程序」用：通过智能体的标准输入输出，一行一条 JSON-RPC 消息
（[规范](https://agentclientprotocol.com)）。它由 Zed 编辑器的团队发起，不是三家 AI 公司定的标准。Google 把它做进了自己的命令行（`agy acp`）；
Claude Code 和 Codex 要靠另外的转接程序，ccx 没有用它们。

ccx 自己写了一个小客户端（`ccx/agents/acp_client.py`，只用标准库，没有搬别的项目的代码）。它只是一种可以替换的接法，ccx 并不建在它上面：
只有 `ccx/agents/acp.py` 和 `acp_client.py` 认得这套约定，派活、交接、检查、审查在两种接法下看到的都是同样的
`Invocation` 和 `Outcome`。用哪种接法看下面的对比结果，不因为它是公开约定就用它。

## 和旧接法有什么不同

| | agy 自己的参数 | 走 ACP |
|---|---|---|
| agy 要请求许可的操作 | agy 自己拒绝，然后这一轮就结束：状态写 `SUCCESS`，回答是空的 | ccx 拒绝，再告诉它哪一步被拒、请它不靠这一步做完（最多两次） |
| 拒了什么 | 最后才列出来（`denied_actions`） | 发生时就记下 |
| 模型 | `--model`，由 agy 检查 | 为这次会话设好再读回来核对；没有这个型号就在发出任何内容之前停下，点名的型号中途被换也停（没写 `--model` 时换了看不出来） |
| 模式（`plan`、`accept-edits`、`auto`） | `auto` 用不了时退回默认模式并给一句警告 | 用 `auto`，账号没有就用 `accept-edits`；两个都没有就不启动；途中模式变了就结束 |
| 结果格式 | `--json-schema` | 写在任务文字里要求 |
| 服务在报错里重复出来的密钥 | 程序怎么写，这次运行的日志里就怎么留 | 在这次运行的日志和报错里，多数密钥换成 `[key]`：ccx 给它的，和看着像密钥的 |

**权限请求从不点同意。** 回的是对方给出的「拒绝一次」，没有这一项就回「取消」；从不回「允许」，也不回「总是」。向用户提的问题一律取消；
`[permissions.antigravity]` 里写了全部放行的参数（`--dangerously-skip-permissions`、`--yolo`）就不启动。ccx 也不向它提供读写文件或终端的能力。
仓库自带给 agy 用的设置（`.agents/` 等）时，只读任务要等你先看过，走 ACP 也一样，见[威胁模型](threat-model.zh.md#仓库自带的设置)。
agy 有些事不问就做，那由它的模式决定，不由 ccx 决定，见下面的限制。
`security.allowed_models`、时限、`ccx stop`、`--check` 和审查都和别家一样照常起作用。

## 不用再写型号

`ccx run "任务" --to antigravity` 现在直接用账号里设的那个型号，两种接法都一样。运行显示为 `default/default`；走 ACP 时，agy 报的实际型号在这次运行自己的日志里
（`events.<n>.log` 的 `acp.session` 那一行），只有固定了型号的运行才写进运行记录。
`--model <型号名>`（从 `agy models` 里取）照样能指定，`[tiers.*]` 里配的型号也仍然优先，但只管自己那一档：任务落在没配的那一档时，用账号里的型号。`security.allowed_models` 限制了 antigravity
的型号时，不写 `--model` 会被拒绝，因为 ccx 事先不知道会用到哪个型号；要允许就把 `antigravity:default` 加进名单。没配型号时，ccx 仍然不会自己挑中 Antigravity。

## 两种接法怎么对比

```sh
python scripts/compare_ways.py             # 只说会启动什么，什么都不启动
python scripts/compare_ways.py --yes       # 每种接法跑一件小事，再跑一件中途停掉的，用你的账号
```

并排给出：有没有做完、文件对不对、用了几秒、进出多少 token、拒了几次请求，以及停掉之后还有没有进程留着。它会花额度，所以要加 `--yes`。

2026-12-22 的结果（每种 3 次，Linux，agy 1.6.2，取中位数）。模型是本机的替身、马上就答，所以量的是接法本身，不是模型，也说明不了质量和真账号的情况：

| | agy 自己的参数 | 走 ACP |
|---|---|---|
| 做完且文件正确 | 3/3 | 3/3 |
| 总秒数 / 会话打开前的秒数 | 1.0 / 0.5 | 1.0 / 0.5 |
| 第一次发给模型的字节数 | 51,939 | 50,764 |
| 另发一次给对话起标题（小模型）的字节数 | 2,659 | 2,665 |
| 停掉后没有进程留下 | 3/3 | 3/3 |
| 从喊停到交还控制的秒数 | 0.5 | 0.5 |

所以在快慢和多带的内容上，两种没有值得在意的差别：每次请求里大约 50 kB 是 agy 自己的说明和工具，怎么启动都一样。
差别在于，一次请求被拒之后，任务不再什么都没交就结束。

## 限制

- ACP 接法没用登录的账号跑过，也没在 Windows 上跑过（#613）；只在 Linux 上对着替身跑过。
- **额度用完时，走 ACP 的 agy 不会说出来。** 替身一直返回 HTTP 429 时，它不出声地重试了 280 多秒；用它自己的参数时约 22 秒就放弃。所以 ACP 出厂是关的。
  ccx 补了一手：一分钟没动静、也没有工具在跑，就去问 `agy usage`（不用模型、不花 token）；隔一分钟连问两次都说这个型号的额度用完了，
  就按「额度用完」结束，好让别家接着做，大约要两分钟，不是 22 秒。只是没动静、额度还有剩、或答案读不懂，都不会结束它；但正好用掉最后一点额度、又安静想了两分钟以上的那次回答会丢。这一手只用替身测过；
  用 API key 时 `agy usage` 用不了，那就只有时限能结束（`defaults.timeout_sec`，出厂 30 分钟；`run.stall_minutes` 出厂是关的；设成 2 或更小时会抢先按 `timeout` 结束）。
- agy 在任何模式下（包括 `plan`）写系统临时目录都不问。`plan` 不保证只读，ccx 也不检查只读运行有没有改文件。
- `accept-edits` 模式下，任务目录里的修改能做，命令一律被拒，包括跑测试。

## 还要用真账号看的（#613）

在仓库目录里跑，`agy` 要先登录。每次向模型发请求约带 50 kB，折合大约 13,000 token，大半是 agy 自己的文字，第一次之后多半走缓存。下面的数是照这个估的，没有实测。

| 步骤 | 看什么 | 大约进多少 token |
|---|---|---|
| `python ccx.py config set acp.agents antigravity`，再 `python ccx.py run --to antigravity --mode read "用一句话说明 README 讲什么"` | 不写 `--model` 也交回结果 | 40,000 |
| `python scripts/compare_ways.py --yes` | 打印的表：时间、token、停掉后有没有进程留下 | 110,000 |
| 走 ACP 的运行正好碰上额度用完时 | 它说没说、多久才结束 | 不另外花 |

看完执行 `python ccx.py config set acp.agents ""`。不用为最后一步专门把额度用光。

## 再接一家

在它的适配器里写一个 `acp.Spec`（怎么启动它的 ACP 服务、模式叫什么、怎么登录），设 `over_acp=True`，给测试配一个替身，再在
`tests/test_adapter_contract.py` 的 `WAYS` 里加一行。那里是每种接法都要答对的题：做完要交回结果、只读不改文件、中途断掉不算做完、
停掉不留进程、认得额度用完和没登录，等等。新接法答对了，就能换掉旧的，`ccx/agents` 以上不用改。

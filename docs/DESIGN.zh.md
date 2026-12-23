# 设计说明（通用版）

[English](DESIGN.md) · 中文

本文档只描述**机制**，不包含任何个人路径或个人数据。安装时由 `ccx init --hub <path>` 指定你自己的 hub。

## 分层

| 层 | 内容 | 位置 |
|---|---|---|
| 工具层 | ccx 代码、默认配置、五个技能（agent-delegate、task-routing、task-split、task-checkpoint、project-manager）、测试 | 本仓库 |
| 个人层（hub） | 你的技能、MCP 登记表、个人记忆、账本、学到的参数、设置、改进记录 | `ccx init --hub` 指定的目录（默认 `~/.ccx-hub`） |
| 项目层 | 项目背景 `context.md`、项目日志 `journal.jsonl`、`inbox/`、断点任务 `tasks/` | 每个项目的 `.ccx/` |

原则：**机制属于项目，内容属于个人**。任何人安装后都能得到相同的机制；具体内容只在自己的电脑上。

## 组成

1. **委派**（`ccx/delegate.py`、`ccx/runners.py`）：以无界面模式调用另一个工具：
   - Codex：`codex exec --json`。在 Windows 上，同一台机器的多个 CODEX_HOME 共用 Codex 的 elevated 沙箱账户（密码在各自 home 的 `.sandbox-secrets` 里）：最后跑过沙箱安装的那个 home 才能用（codex-cli 0.164.0 所见；评测里每个单元的 home 因此用 unelevated 沙箱）；
   - Claude Code：`claude -p --output-format stream-json --verbose`；
   - Gemini CLI：`gemini -p -o stream-json`。

   子智能体必须按 JSON schema 交回结果，主导只读这一段压缩结果，完整日志留在硬盘上。
   - 会话 ID 一出现就写盘，崩溃或超时后可以 `ccx resume`。
   - 失败分为 ok / quota / auth / timeout / error 五类：额度用完时换另一个智能体重试一次（续跑也算；不换成比点名的（或顶替它的）更弱的型号；没换时 `quota_no_switch` 写明原因）；打开 `[defaults] crash_fallback` 后（真 CLI 试过之前默认关），程序带错误退出、没给结果（不管它说的是什么原因），自己又没有可升的档时，换另一家接着现有文件做一次（结果里的 `takeover`；从现在能接活的几家里挑，`ccx/available.py`）：它启动的程序还在跑时不换，审过这件活的那一家不接（审查记录认不出是谁审的，就谁也不接），一件活连返修在内只换一次（返修时额度用完也算）。接手的一家会收到原任务和接力包（`ccx/relaypack.py`：git 查到的改动、上次检查、它最后说的话，最多 4000 字符；开关关着时，额度换家也带）；`blocked` 或 `failed` 时在同一会话里升一档。
   - “模型来源”（provider）＝同一个工具换一个 API，比如 DeepSeek 通过 Claude Code，或通过 Codex（用 `-c model_providers.<id>` 覆盖），密钥只从环境变量读取。
   - DeepSeek 自成一家，不管走哪条路：`dsh`（DeepSeek Harness：`dsh --profile headless --patch <run>/dsh.patch.yml --json -`，模型写在 patch 里，沙箱用 `DSH_PERMISSION_MODE`）、`deepseek`、`deepseek-codex` 的厂商都是 deepseek，所以审查和换边把它们当成 Claude、Codex 之外的“另一家”，`ccx report` 把它们算成一条 DeepSeek 线。
   - 按 token 付费的智能体（provider 和 `dsh`）有 `daily_usd` 上限；没有价格的模型拒绝运行；除非你在配置里指定，它们不会被选为额度用完时的接班者或审查者。
2. **选模型**（技能 task-routing，`ccx/learn.py` 接入）：
   - 按 5 项打分得到难度 b，用 IRT 公式 P = 1/(1+e^(−1.2(θ−b))) 算每个“智能体:模型:强度”的成功率。
   - 按“每成功一次的花费”和级联规则挑出起点和升级路线。
   - 每次结果按 Elo 方式更新 θ，并按实际花费修正成本系数。
   - 省钱↔快的旋钮 k∈[0,1]：成功率门槛 = 0.70 + 0.20k。
3. **拆任务**（技能 task-split）：
   - 按 METR 时间跨度 p(t) = 1/(1+(t/h50)^0.86)，每块定在 80% 成功率的长度。
   - 只在能检查的地方切；先分 3–5 个里程碑，失败了再往下拆（ADaPT）。
   - h50 按实际结果在线校准。
4. **断点续跑**（技能 task-checkpoint）：
   - 状态记录：`plan.json`、只追加且每次落盘的 `progress.jsonl`、心跳锁。
   - 代码快照：`git stash create` 存到 `refs/checkpoints/`，不碰当前分支。
   - `ccx run --task --step` 会自动登记开始、会话 ID 和失败原因；`ccx verify` 把这一步标成完成。
5. **增量记忆**（`ccx/memory.py`、`ccx/project.py`）：快照 + 追加日志 + 每个智能体一个游标。
   - 两边的 SessionStart hook 只输出对方新增、自己没见过的条目，还会提示未完成的任务；没有新内容就什么都不输出。
   - 子智能体（不论哪个工具）不收增量；它的任务说明里附上最多 4 条和任务有共同词的记忆（`memory.for_brief`，最多约 300 token），没有共同词就不附。
   - 每次用到（开局显示、搜索命中、放进任务说明）都记下谁看到、在哪个项目；`ccx mem report --days 14` 输出“谁写的记忆被谁用到”。
   - 项目层（`.ccx/`）同理；用户交给一边的文件或邮件，经 `ccx inbox` 存档（现已不推荐：直接把文件路径给会话），另一边只多读一行。
6. **同步**（`ccx/sync.py`）：
   - 技能只保留一份原件，另一边用目录链接（Windows 用 junction，其他系统用 symlink）；MCP 通过各自官方 CLI 注册。
   - 所有改动默认先预演，并自动备份；`ccx uninstall` 只删 ccx 自己加的东西。
   - 已有共享配置时用外部模式接入，不重复造。
7. **记账与看板**（`ccx/ledger.py`、`ccx/usage.py`、`ccx/report.py`）：
   - token 统一成 4 类（新输入、写缓存、读缓存、输出），按价格表折算成 API 等价美元（AE$）。
   - 主导自己的用量从工具自带的会话记录里读，并排除子智能体会话。
   - 节省有两个来源：每个任务的估算（附置信区间），以及 A/B 实测（默认关）。
   - `ccx report` 生成离线单文件看板；`--publish` 提交到私有仓库。
8. **读压缩的 Codex 会话**（`ccx/zstdlines.py` 解码，`ccx/rolloutcache.py` 缓存；#904；实验性）：
   - 谁解码：`usage.codex_events(compressed=True)`，只有 `ccx report`、`ccx stats --summary`、`ccx lead` 列表和
     `ccx trial report` 这样要。钩子、路由、A/B 和 relay 记账、判定、`ccx ui` 保持默认的 `False`：`.zst` 文件什么都
     不算，也不起解码器。只解窗口内改过的文件；明文文件旁边的压缩文件从不解；文件名里是 ccx 子运行会话 id 的整个跳过
     （明文文件是逐行过滤的，所以一个文件里还有第二个会话时两边会不同）。
   - 两种文件用同一套折叠（`usage.RolloutFolder`）：每条用量带上它上面那条 `session_meta` 的会话和父会话（一个 rollout
     可以有两条）；按时间和排除会话过滤放在折叠之后，所以一份缓存服务所有窗口。没有 `session_meta`（`no_meta`）或记录
     形状不对（`bad_record`）的压缩文件算没读。
   - 缓存：`<hub>/ccx/codex-zst-usage/<sessions/ 下相对路径的 sha1>.json`，路径、文件修改时间和大小、折叠版本、上限版本
     都对得上才用。只有数字、会话 id、模型名和时间：没有会话文字，没有绝对路径（条目里记的是 `sessions/` 下的相对路径）。
     逐个文件原子替换写入；条目损坏或 hub 写不了就重新解，从不报错。同一
     文件的结果不会被更差的覆盖（ok > partial > fail）。`file_timeout` 和 `crash`：第一次失败后，后面两条命令各重试一次；连续三次失败后每天一次；
     `no_decoder`、`total_timeout`、`unreadable` 不写。源文件删掉后的条目留着不清。一个进程里同一文件只查一次
     （`ccx trial report` 每个委派运行读一次用量）。
   - 一个结果都给不出来的解码器（Node 太旧、没有 zstd）按没有解码器算：这几条命令的输出和没有它时一样，本进程不再试；
     但每条新命令仍要起一次那个 Node 才知道。以前用能用的解码器读过、缓存还在的文件照旧
     算进去（这点和 `CCX_ZSTD_DECODER=none` 不同，那个开关完全不读缓存）；只要读到过任何压缩内容，之后没读到的文件也会
     报给 `trial report`，所以主导文件被后面某一批漏掉的运行仍记 `unmeasured`。解码层交回的结果和请求的文件对不上（应当一个一个、按顺序）时，剩下的算没读。
   - 没完整读到的（`partial` 或 `fail`）仍计在 `codex_compressed_unread` 里；主导文件属于这种的运行，`trial report`
     记为 `unmeasured`。要解的超过 20 个文件或 200 MB 时在 stderr 说一声。
   - 实验性 Rust 读取器（#1415）默认关闭。在 `rs/` 下运行 `cargo build --release --locked` 后，用 `ccx config set`
     将 `usage.rust_reader_path` 设为可信的 `ccx-rollouts` 可执行文件的绝对路径，再将 `usage.rust_reader` 设为 `on`。
     路径留空只找安装包内的程序，当前安装包还没附带它。仍需带 zstd 的 Node 22.15+ 或 Python 3.14+ 做后备。
     Rust 只对完整读通的文件给结果；其余（损坏、超限、JSON 或时间有歧义）回 `defer`，由 Python 用原路线重读并给出
     原因。回复出错或中断时尚未确认的文件、相对路径也走原路线。缓存仍由 Python 按原格式写入。Node 启动不了时，
     完好的文件仍能由 Rust 读出。`CCX_ZSTD_DECODER=none` 同时关闭两种读取方式。
     已知限制：它用的 zstd 库（ruzstd）比 zstd 本身少查几处，例如单条 Huffman 流是否正好在该结束的地方结束。
     Codex 写的文件不带校验和，所以 zstd 会拒绝的损坏文件偶尔会被它读出来：翻转一位的 25,736 个副本里有 1 个。
     （没有校验和时，zstd 自己也会读出约三分之一这样的副本，内容同样可能是错的。）完好的文件不受影响。
   - `iter_rollouts(paths, needles)` 对每个 `rollout-*.jsonl.zst` 按顺序交回一个结果，只含带 needle 的行；状态是 `ok`、
     `partial` 或 `fail`，并带原因码。它是生成器：调用方提前停下就关掉它，`finally` 会结束自己起的那棵 Node 进程树
     （`runners.kill_tree`）。
   - 路线 1，Python >= 3.14 且有 `compression.zstd`：一次一个文件，用 `ZstdFile.readline(limit)`。路线 2，任何带 zlib zstd
     的 Node（>= 22.15，找法同 `context_share._node`）：一个进程解一批文件，回传带长度前缀的块（`@@data <i> <n>`、
     `@@end <i> ...`），所以行里无论写什么都不会被当成协议。`decoder_available()` 不起任何进程；
     `CCX_ZSTD_DECODER=none` 让它回答“没有”。
   - 两条路线都把多个 frame 算同一个文件、只按 `\n` 切行、留下带 needle 的行，再在 Python 里过滤
     一遍，所以结果不取决于 Node 自己有没有过滤。超过 `max_line` 的行从不整行读入：前 4 KB 里有 needle 才算命中
     （`partial long_needle`），否则丢掉并计数。0 字节的文件是 `ok`、没有行；被截断的是 `partial truncated`，带截断前
     读到的整行（读到多少因解码器而异）；不是 zstd 是 `fail corrupt`；打不开是 `fail unreadable`。
   - 两条路线的差别：Node 路线每次给流喂一小段（frame 头、一个块）时检查单文件时限和大小上限，
     总时限由看门狗线程到点结束进程；超过大小上限之后命中的行不再保存，所以存下来的量被上限封住。两次检查之间流
     能解出多少取决于流自己的缓冲（约 16 KiB 排队等写的压缩数据，很重复的文件能膨胀到几百 MiB），不取决于单个块，
     所以这中间的内存不受这个限制约束；Python 路线在行与行之间检查两者。Node 按它的流给的块处理、回传的块最大 1 MiB；Python 路线一次读一行。只有 Node 会崩，所以只有那里对
     没收到 `@@end` 的文件换新进程单独再试一次（仍不行记 `fail crash`），它后面的文件换另一个进程继续；一个字节的有效输出
     都没有（第一个字节不是 `@@`、或 Node 没有 zstd）算 `no_decoder`。
     Python 路线只能在两次读之间看时钟，所以卡在一次读里永远不返回时总时限管不到（Node 的看门狗不管进程在做什么都能结束它）。
     哪些 Node 可用（#904，在 CI 上查出来的）：Node v22.23.5（Windows runner 镜像自带的就是它）的 zlib zstd 流只读
     文件的第一个 frame、对被截断的输入也不报错（探针：`scripts/probe_node_zstd.js`；两个 frame 只出了 12 字节里的 5 个，
     截断的 frame 没有错误），而 v24.22.3 和 v26.14.0 是对的。所以 Node 脚本两件事都不指望流：它自己按 frame 格式走
     （frame 头、块头、校验和、可跳过的 frame；从不搜魔数，数据里可能出现魔数），每个 frame 交给一个新的流，文件在
     frame 之间以外的任何地方结束就算 `truncated`；不是 frame 的字节算 `corrupt`，和 Python 路线一致（Python 3.14.4
     实测：截断的文件抛 `EOFError`，末尾多余字节抛 `ZstdError`，多个 frame 读成一个）。另外它先跑内置检查（一个两帧样本，再一个 16 字节、带校验和的 frame：原样要读通，最后一个字节翻转后必须报 `corrupt`）；
     没过的 Node 回 `@@nozstd selfcheck`，本进程里之后都当没有解码器，`describe()` 说明原因；这个检查有 5 秒
     时限。这个结论只记在跑过它的那个进程的内存里。`decoder_available()` 和 `describe()` 不起进程；`ccx doctor`（另一个进程；`ccx setup` 的健康检查那一步也会调用）会不带
     文件试起一次 Node（`zstdlines.probe_node`，等回应最多 8 秒，只在会用到 Node 时），所以它那一行能说出 Node 过没过检查、没过的原因。校验和不对、
     或块解不开的损坏 frame 会得到 `corrupt`；这只在 Node v22.23.5、v24.22.3、v26.14.0 和 Python 3.14.4 上见过（22.15–22.22、
     23.x、24.0–24.21、25.x 没有证据；上面的内置检查负责把吞掉这类错误的 Node 挡在外面）。没有校验和的 frame 内容被改坏后
     仍可能解出另一份合法的数据，任何解码器（两条路线都一样）都看不出来，ccx 也不例外。CI 的 `zstd-node` 作业在 Node 22、24 和 runner 镜像自带的 Node 上跑解码测试。
     Node 路线里，一个文件等调用方取走上一个结果的时间也算进它的 300 秒。
     Node 脚本避开 `"`、`%`、`!`，因为 `.cmd` 外壳会让脚本经过 cmd.exe（开了延迟展开时 `!` 会被改）；脚本被改坏时安全地失败：
     没有输出，算 `no_decoder`。
   - 内部常量（它们决定哪些文件被算进去，所以写在这里）：每个 Node 进程 200 个文件、单文件 300 秒、一次调用 15 分钟、
     单行 8 MB（只看前 4 KB）、一个文件留下的行最多 512 MB（限的是留下的量，不是内存）。`no_decoder` 和 `total_timeout` 说的是这一次运行，不是文件本身，
     调用方不能把它们记下来；其余原因说的是文件本身，可以连同文件大小和修改时间一起记。
   - dsh 自己的会话文件（`session.v4.jsonl.zstd`，`context_share.dsh_lines`，#994）由一个更小的脚本读（上面的限额对它不适用：
     没有关键词、没有行长上限、整个文件读进内存、总共 30 秒）：它同样按帧格式走帧边界，每帧单独解（对单个帧调
     `zlib.zstdDecompressSync`，不经过 Node 22 那个只读一帧的流），不再在整个文件里每遇到 `28 b5 2f fd` 就切一刀（这四个字节
     也可能出现在某一帧的数据里面）。只有出了错之后（不是帧的字节、帧头或块长度损坏、某一帧解不开、被截断的尾巴）才去找
     下一个魔数接着读，所以写了一半的帧后面又追加了新内容时，只丢那一帧、不丢后面所有内容；连着的失败只计一次（所以这个数是损坏段数，不是帧数）。坏掉的那段数据里如果恰好有 `28 b5 2f fd`，极少数情况下可能被当成一帧、解出无效内容（旧写法对每个这样的位置都会这样做）；这时计数已经至少是 1。丢掉的会被计数：
     `dsh_lines` 返回带 `.unreadable_frames` 的列表，`read_events` 往下传，`peek` 和共享上下文的 meta 里以 `unreadable_frames`
     给出（只有个数，没有内容）。Node 没有 zlib zstd 时脚本以退出码 3 结束，`dsh_lines` 返回 `None`（`peek` 说没找到
     Node >= 22.15）。计数依赖 Node 对坏帧报错；这个脚本没有 `zstdlines` 那样的自检，没有校验和的帧内容被改过时可能解出错的
     内容而不被计数（旧脚本也一样）。它不用 `zstdlines`（那个只留含关键词的行、还丢掉超过 8 MB 的行）。

## 自动校准的回路

```
ccx run（按打分选模型）→ 子智能体执行 → 结果写进账本
   → 明确失败 / 子智能体自己检查过的成功：马上记回 task-routing（θ、成本系数）和 task-split（h50）
   → 主导 ccx verify：以它为准；和之前的自动记录不一致时纠正，一致时不重复记
   → 下一次选模型、拆任务用的就是更新后的参数（两边共用同一份）
```

价格表超过 30 天没更新会提醒；Gemini 用模型别名，新型号不用改配置。

## 验收

在你自己的电脑上：

| # | 检查 | 怎么做 |
|---|---|---|
| A1 | 体检 | `ccx doctor` 全部 ok 或说明了原因 |
| A2 | Claude → Codex 委派 | `ccx selftest --agents codex`，再在 Claude Code 里真派一个小任务 |
| A3 | Codex → Claude 委派 | `ccx selftest --agents claude`，再在 Codex 里真派一个小任务 |
| A4 | 增量记忆只推新增 | 一边 `ccx mem add`，另一边新开会话只看到这一条 |
| A5 | 项目层两边可见 | `ccx inbox "…" --file 邮件.eml`（不推荐：直接把文件路径给会话），另一边新会话看到一行 |
| A6 | 技能两边可用 | 两边都能列出同一个技能 |
| A7 | MCP 两边可用 | 两边都能列出同一个 MCP 服务器 |
| A8 | 看板 | `ccx report` 打开后能看到主/子、Claude/Codex 的 token 和 AE$ |
| A9 | 断点续跑 | 跑一个 `--task --step` 的任务时关掉窗口，`ccx resume` 接着做 |
| A10 | 额度回退 | 用 `--to` 指向额度已用完的一边，自动换到另一边 |

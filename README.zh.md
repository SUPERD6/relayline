<p align="center">
  <a href="https://github.com/SUPERD6/relayo/actions/workflows/test.yml"><img alt="tests" src="https://github.com/SUPERD6/relayo/actions/workflows/test.yml/badge.svg"></a>
  <img alt="Python 3.11+" src="https://img.shields.io/badge/python-3.11%2B-3776AB">
  <img alt="dependencies: standard library only" src="https://img.shields.io/badge/dependencies-stdlib%20only-1f7a3a">
  <a href="LICENSE"><img alt="MIT" src="https://img.shields.io/badge/license-MIT-0f7c80"></a>
  <a href="https://github.com/SUPERD6/relayo/releases"><img alt="release" src="https://img.shields.io/github/v/release/SUPERD6/relayo"></a>
</p>

<p align="center"><a href="README.md">English</a> · 中文 · <a href="https://superd6.github.io/relayo/zh/">网站</a></p>

# relayo

**Claude Code 的额度用完了，Codex 还有，你只好自己把活抄过去重讲一遍。装上 relayo（命令叫 `ccx`），一家 AI 就能把活交给另一家做，做完先查过，再给你。**
不用换界面：在你平时用的 Claude Code 里说一句「让 Codex 做」就行。想看进度，有一个网页（`ccx ui`），不开也行。

### 活做到一半，额度用完了会怎样？

**额度用完，活不断。** 通过 ccx 派出去的活，会带着任务和已经写好的文件，换另一家 AI 接着做。有两条限制：

- **你自己开着的那个对话不会自动换。** 在同一个文件夹里打开另一家的工具，说「接着做」。在 Claude Code 和 Codex 之间，ccx 会在它开工时告诉它上一家停在哪（实验性；要先用 `ccx setup` 装好钩子，Codex 里还要点一次信任）。
- **只有两家 AI 时，独立审查要等。** 该来审的那家正好没额度。这时 ccx 会写明没有审，或者把同一家审的标成 `not independent: counts as not reviewed`（不算审过）。等额度回来，你再让它审。

<p align="center"><img alt="ccx demo 打印内容的示意图：你让 Claude Code 把写一个函数和测试的活交给 Codex；Codex 写完 slug.py，额度用完停下；ccx 把活交给 Claude Code，它写完 test_slug.py；ccx 自己跑验收，通过。AI 是假的，ccx 是真的" src="docs/assets/takeover-zh.svg" width="100%"></p>

默认在 Claude Code 和 Codex 之间换。Antigravity 要先在 `tiers.toml` 里填上型号才会加入。
**试到什么程度：** Antigravity 真的撞上额度上限、由 Claude Code 接手，有过一次，当时还没开始写文件；我们故意掐断的六件小活里，这两家也都互相接上了，都是在 Windows 上试的。
Claude Code 和 Codex 之间，目前只用假的 AI 试过，还没在真的额度用完时试过。

### 什么时候该用？

- 你有两家或更多的 AI 编程工具，常常其中一家先用完额度。
- 你希望改动先由另一家公司的 AI 看过，再决定要不要。
- 你想有一份总账：谁做了什么、验收过没过、用了多少。

### 什么时候别用？

- **你只用一家 AI。** 它自带的子智能体更合适。
- **你只是想省钱。** 我们不保证：小活派出去更慢，有几轮实测里还更贵（[全部数字](docs/measured.zh.md)）。
- **你的改动只有一两行。** 自己改更快。
- **你不能接受 AI 在自己电脑上跑命令。** 派出去的活会跑，见[安全边界](#安全边界)。

### 怎么先看一眼，怎么装？

不用账号，用假的 AI 看一遍：先演上面那一段，再打开放着编造项目的网页（按 Ctrl+C 结束；0.8.2 版只有网页）。不会改你的任何东西。要有 [uv](https://docs.astral.sh/uv/)，演那一段还要有 git：

```bash
uvx --from relayo ccx demo
```

安装（要有 Python 3.11 以上、git，和登录好的 Claude Code 或 Codex；以前装的是 `relayline`，就[改成新名字](docs/install.zh.md#from-relayline)，别再装一份）：

```bash
pipx install relayo      # 没有 pipx：python -m pip install relayo（系统自带的 Python 不让装的话，安装页有办法）
ccx setup     # setup 只问一个问题；完整步骤见下面「快速开始」
```

答「是」也会把你在 Codex 里配好的 MCP 服务器加到 Claude Code 里；想先看清每一处改动，安装页写了怎么做。
[安装页](docs/install.zh.md)一步步写了敲什么、应该看到什么、没看到怎么办，还有怎么拆掉。
也可以把下面这段贴给你的 AI：

> 照 https://github.com/SUPERD6/relayo/blob/main/docs/install.zh.md 里的「一步步装好 ccx」替我装 relayo。
> 改它自己文件夹以外的任何文件之前，先把那一页让你打印的改动清单给我看，等我说可以。

### 三条承诺，各带证据

| 承诺 | 证据 | 限制 |
|---|---|---|
| **便宜子智能体需要知道的事跟着任务走。** 主导对话里的约定或项目便签，会进到子智能体的派活说明。 | **实测**，[第二轮](docs/research/2026-11-27-round2.zh.md)（2026-11-26/27，Claude 主导）：子智能体是 Codex `gpt-6-luna`，带上时 48 题分别对 46 道（共享上下文，A1x 组）和 45 道（记忆，A2x 组），不带时分别对 2 道和 4 道（[四个 A 组的表](docs/measured.zh.md#unified-round-2)；两轮，另见[第一轮](docs/research/2026-11-14-unified.zh.md)）；Claude `haiku` 子智能体也 Pass，但目前只有一轮，只算信号，预登记规定第二轮之后才引用数字。 | 题是专门设计成必须有这份信息才能做对的合成题，每题一次，只在一台 Windows 机器上；不说明真实工作里这种情况多常见，也不声称省钱。 |
| **「做完」是验收通过，收据写明验过多少。** ccx 自己跑你的 `--check`，另一家审查改动，收据写明验收覆盖了什么。 | **代码和测试**（替身 CLI，[`tests/`](tests)）；限制有实测：[pg3b 审计](docs/research/2026-11-03-pg3b-receipts.zh.md)里 29 张自检回执有 15 张没过隐藏测试。 | 验收只有你写的那么好；通过不等于做对。 |
| **你能随时停，也能撤回。** `ccx stop`、`ccx resume`、`ccx undo`、`--worktree`、自主度 L0–L2。 | **代码和测试**（[`tests/test_stop.py`](tests/test_stop.py)、[`tests/test_adapters.py`](tests/test_adapters.py)）；`stop`、`resume`、`undo` 也在一台 Windows 机器上真机跑过（见 [STATUS](docs/STATUS.zh.md)），除此之外没有实测。 | `undo` 按 ccx 自己的快照还原，只在 git 仓库里（[细节](#你随时能停)）。 |

**不承诺：** 省钱或省时间（先用便宜模型是否省钱仍是 Unknown；[各轮实测](docs/measured.zh.md)里每一轮做过对比的评测里派活都比自己做慢，从约 2.5 倍（开发集）到约 5.5 倍（P4，它的验收有已知的污染限制），[逐轮列表](docs/measured.zh.md#wall-time)；小而严格接口的任务不值得派）；额度用完时你自己开着的对话会自动换过去（会换的只有派出去的活，[试到什么程度](#活做到一半额度用完了会怎样)）；
Claude 子智能体的沙箱（它只是工具白名单，见[安全边界](#安全边界)）；也不承诺验收通过就一定做对。
所有命令和开关按「实测 / 实验性 / 不推荐」标注，集中在一页：[docs/advanced.zh.md](docs/advanced.zh.md)。先配好一次「谁做方案、谁实现、谁审查、谁写文档」，之后一句话跑完的固定流水线，是实验性的、效果未知：[docs/pipeline.zh.md](docs/pipeline.zh.md)。

## 快速开始

需要 Python 3.11+（`python --version`），以及登录好的 `claude` 或 `codex` 命令行；DeepSeek（`dsh`，或 `DEEPSEEK_API_KEY`
里的密钥）可选。下面的示例派给 Codex：`--to codex` 把活交给 Codex，
`--to claude` 交给 Claude Code，写你装了的那一家（只装了一家时，下面第二个示例里的 `--review on` 也要去掉：审查需要
另一家的命令行）。

```bash
pipx install relayo                                         # ccx 本体
ccx setup                    # 向导：只问一个问题（推荐设置）；--advanced 逐步询问
ccx run --to codex --mode read "Summarise README.md in three lines for a new user: what this project does, how to install it, and the first command to try" --check "git diff --quiet -- README.md"
```

最后一行是只读的第一次试用：Codex 读当前文件夹里的 `README.md`，用最便宜的模型三行作答。请在自带 `README.md`、且它没有未暂存修改的 git 项目里运行。`--check` 只在这次运行没改动 `README.md` 时才通过，由 ccx 自己跑。

`ccx setup` 会改你项目之外的文件（hook、各工具规则里标记好的一段、技能的链接、MCP 服务器、它自己的文件夹 `~/.ccx-hub`）。你答应后它逐项打印改了什么，改每个文件前先备份；MCP 服务器是用各工具自己的命令加的，不留备份。安装页写了怎么[先看清单（第 4 步）](docs/install.zh.md)、怎么[全部拆掉](docs/install.zh.md#take-it-out)（`~/.ccx-hub` 里的记录会留着，要你自己删）。
提示找不到 `ccx` 时，写成 `python -m ccx`。[setup 改了什么、第一次运行逐条说明](docs/daily-use.zh.md)。

然后是 ccx 真正要做的事：一件有验收命令、能判断做没做完的杂活（在你的项目里，用你自己的测试命令；`--check` 里点名的测试文件必须已经存在，否则 ccx 在启动子智能体之前就会停下）：

```bash
ccx run --to codex --check "python -m pytest -q tests/test_dates.py" --review on "parse_date() rejects ISO dates that end in Z; make it accept them and add a case for it to tests/test_dates.py"
ccx undo <run_id>            # 不想要：先显示会还原什么；加 --apply 才真还原
```

在一个项目里第一次派能改文件的活时，ccx 会先问你，因为接下来 AI 要动你的文件；你答应过一次，这个项目就不再问。你自己在终端里敲的，它当场问（`[y/N]`）。
你的 AI 替你敲的，活会停下，写着 `held:` 和一行 `ccx held` 开头的命令：这行要你在自己的终端窗口里敲，答 `y`，再让它把活派一次。[细说](docs/install.zh.md#first-change)。

这些不用你自己敲：在 Claude Code 或 Codex 里说一句「让 Codex 做」，你的 AI 就会调用 ccx。不管活是怎么派出去的，要知道的就这几个：

| 你想 | 敲什么 |
|---|---|
| 看一件活的结果：验收、审查、花费 | `ccx show <run_id>`，或者 `ccx ui` 打开网页看 |
| 接着做 | `ccx resume <run_id> "接下来做什么"` |
| 停下、撤回 | `ccx stop <run_id>`、`ccx undo <run_id>` |
| 查哪里不对 | `ccx doctor` |

只有 ccx 自己跑你的 `--check` 通过了，这次运行才算过；`--review on` 让另一家的模型读改动。金额是 API 等价估算，订阅实际消耗额度。任务里有反引号、`$`、撇号或双引号？[写进文件再交](docs/daily-use.zh.md#任务里有特殊字符)，不然 shell 会先改掉它。

ccx 还能做的别的事：[全部命令和开关集中一页](docs/advanced.zh.md)。
还有两个不用账号的演示，其中一个是两份改动各自通过、合在一起出错：[更多演示](docs/daily-use.zh.md#more-demos)。

## 你随时能停

- `ccx stop <运行>` 停下一次派活和它的整个进程树；`ccx resume <运行>` 以后接着做（记录里有智能体的会话时）。
- `ccx stop --all` 停下这个 hub 的所有活，也不让新的开始，直到你本人用 `ccx stop --lift` 确认解除；没确认停下的会列出来。目前只用假 CLI 测过。
- `ccx undo <运行>` 先列出会还原什么，加 `--apply` 才还原（新文件移到一边，不删；只在 git 仓库里）。运行结束之后才改的文件不动，只有这次运行自己新建的文件例外：会连同你后来的修改一起移走。被杀掉的运行没有结束记录，会整个撤掉，后来的修改也在内，预览会写明。运行**期间**任何人在同一个文件夹里写的内容分不出来，会一起撤掉。
- `--worktree` 让一块活在自己的分支上做：合并之前，你的分支一点不动。
- 自主度，按项目设，只管项目派的活，不管普通的 `ccx run`：**L0** 只给建议；**L1**（默认）只读的活自己派，可能改文件的先停下；**L2** 也改文件，打开 `--auto-merge on` 时还可以在本机合并一个小的、验收和审查都通过的分支，但永远不合进 `main` / `master` / 发布分支，也不推送。
- `ccx ui` 上每个会改东西的按钮，先显示完整的 `ccx` 命令，再点一次才运行。

[每一个到底做什么、有哪些例外](docs/daily-use.zh.md#stop-and-undo)。

## 安全边界

- Codex 子智能体跑在 Codex 的沙箱里（`workspace-write` 或 `read-only`）；Claude 子智能体用的是工具白名单，不是沙箱
  （写模式下包括 python、node 和 git）。子智能体不能再经 ccx 往下派活（它自己 CLI 的子智能体受 `--budget` 限制）。
- 外来的文字（对话板消息、别的会话、你给的文件、从 GitHub 收来的 issue）只是资料、不是指令：每份派活说明都这样写，
  `ccx ui` 转义显示、从不运行。这能降低提示注入的风险，不能完全排除。
- ccx 不替你登录，不复制、不保存凭据。启动子智能体时按固定名单去掉别家的登录变量（保留哪些见 [SECURITY.zh.md](SECURITY.zh.md)）。从 Codex 导入 MCP 服务器时只复制命令和参数，不复制 `env` 的值；你自己写在 hub 注册表里的 env 值会在注册时交给各工具。只在先给你看过的前提下
  改各工具配置文件里它自己标记的那一段或那一条。`ccx ui` 只监听 127.0.0.1。
- 你的记忆、账本和学到的参数都在你自己的 hub 文件夹里；这个仓库没有个人数据，CI 会检查。ccx 运行什么、可能改什么、怎么报告问题：
  [SECURITY.zh.md](SECURITY.zh.md)；防什么、不防什么：[威胁模型](https://github.com/SUPERD6/relayo/blob/main/docs/threat-model.zh.md)。

**不用账号先试：** `ccx demo` 在临时文件夹里用编出来的项目、运行、便签和花费打开 `ccx ui`（离线可用，不用登录 Claude 或 Codex，
不碰你自己的设置）。

<table><tr>
<td width="50%"><img alt="ccx ui 首页：一个项目一张图；本周按实际档位分开的花费、共享记忆连到带了便签的派活、智能体和它们的对话、每次派活一张收据和它的 check 覆盖（ccx demo 数据）" src="docs/assets/ui/map-zh.png"></td>
<td width="50%"><img alt="ccx ui 任务页：一件任务画成组织图；右边是一次派活的收据：谁做的、花费、ccx 重跑的验收、审查、结论、实际改动的文件（ccx demo 数据）" src="docs/assets/ui/task-zh.png"></td>
</tr><tr><td align="center">一个项目一张图</td><td align="center">每次派活的收据</td></tr></table>

## 八层讲清它是什么

先并列历史实验和候选复查（[每个数字和它的局限](docs/measured.zh.md)）：

- **仓库任务，历史实验：留出集（hc1，旧代码，2026-10-29）：** 做 ccx 时没用过的 10 个任务 × 3 轮，Sonnet 当主导，隐藏测试。ccx 未见正确率
  更差（29/30，自己做 29/30，Claude Code 内置子智能体的默认用法 27/28：两行不干净剔除，算上是 28/30），每次成功花 $0.063，自己做 $0.090、内置 $0.103；
  用时约为自己做的 3 倍（[报告和局限](docs/research/2026-10-29-hc1-holdout.zh.md)）。
- **候选代码复查（hc2，2026-11-04）：** 全部行 28/30，`env_clean` 行 25/27，每成功 $0.088（干净行），墙钟中位 168 秒。**self 和内置子智能体本轮没有重跑**。成本和墙钟都比 hc1 高了，代码和沙箱环境的影响没有分开（[报告](docs/research/2026-11-04-hc2-holdout.zh.md)）。
- **小题，外部基准（polyglot pg1，2026-10-31）：** 30 道 Python 练习题，题目本身没有测试。经 Sonnet 主导派给最便宜档，
  ccx 做对 12/30，自己做 25/30，每次成功的花费是自己做的 3.1 倍，用时约 5 倍。小而接口严格的题别派；
  两次是不同的题和不同的 ccx 版本，不是配对比较
  （[报告和局限](docs/research/2026-10-31-polyglot-pg1.zh.md)）。

一次派活会走过全部八层。每行：ccx 做什么、一个出自 [docs/measured.zh.md](docs/measured.zh.md) 的实测数字、一个限制。

| 层 | ccx 做什么 | 一个数字 | 一个限制 |
|---|---|---|---|
| ① 对话 | 智能体直接对话：小组讨论让两三家对一个代价高的决定各给意见；对话板让开着的会话互相留言，话题聊太久会停下等你 | 还没有实测 | Claude Code 当主导时，要到下一轮才看到对话板消息 |
| ② 共享记忆 | 个人中心（hub）和项目层；跟任务有关的便签自动写进每个子智能体的说明；交接文件在主导之间传 | 项目便签被遵守 9/9，没有便签 0/9 | 3 个任务 × 3；经启动钩子注入的 hub 记忆没测 |
| ③ 拆分与流水线 | 持久的工作队列，每块一个 worktree，按依赖顺序合并 | 小任务交给 Codex 的对照：主导每个任务都少发一次请求，21/21 | 总花费基本持平（比值 1.02），token 3.3 倍，慢约 23 秒 |
| ④ 派活与选人 | ccx 给任务打分，选派给谁、什么模型和 effort，或者直说自己做更便宜；做失败了升一档 | 历史 hc1（旧代码，2026-10-29，没在当前代码上重跑）：$0.063，self $0.090；候选 hc2：$0.088 / 成功 | hc1 是线索，不是定论：它和 pg1 矛盾，hc2（没重跑 self）每次成功更贵，既不能证实也不能推翻它（见[取舍地图](docs/map.zh.md)）；hc2 self 和内置子智能体没有重跑；成本和墙钟高于 hc1，代码与沙箱影响未隔离；小题历史 pg1 贵 3.1 倍 |
| ⑤ 验收与收据 | ccx 自己重跑你的 `--check`，另一家审查改动，你给结论；收据写明 check 覆盖了哪些测试、这次派活有没有改它自己的测试 | hc2 隐藏测试 28/30（干净行 25/27） | [pg3b](docs/research/2026-11-03-pg3b-receipts.zh.md) 的 29 张 `ok_self_checked` 中 15 张隐藏测试不过，独立审查对 29 张全给 pass；这种 pass 不算做对 |
| ⑥ 控制与恢复 | `ccx stop`、`ccx resume`、`ccx undo`、`--worktree`、自主度 L0–L2（见下） | 只靠交接文件，下一个智能体说清进度 3/3（受控运行，其中一次中途被杀） | 一个真实长会话起初失败（读到了过期的计划），修后才对 |
| ⑦ 测量与诚实 | 跨厂商一本账、评测前查干净环境、公开基准、负结果也发布 | 一次真实运行上，API 等价花费和 Claude 自报花费差 1.5% | 价格是 API 等价价；订阅用户实际付的是额度 |
| ⑧ 界面与上手 | `ccx ui`：一个项目一张图（智能体和它们的对话、记忆连到收据、收据、本周花费）；`ccx demo` 不用账号；`ccx setup` 和 `ccx doctor` | 还没有实测（没做过用户研究） | 在 ccx 自己的测试之外，真实使用还很少 |

这些数字在 [docs/measured.zh.md](docs/measured.zh.md) 里的位置：②③在[单个功能的最好情况](docs/measured.zh.md#best-case-features)；④⑤在 [hc1](docs/measured.zh.md#hold-out-set-hc1-2026-10-29) 和 [hc2](docs/measured.zh.md#hc2)；⑥在 [2026-10-24 那张表](docs/measured.zh.md#measured-2026-10-24)；⑦在[省了多少，怎么算](docs/measured.zh.md#how-savings-measured)。

省钱不是单独一层，是 ③④⑤ 的目标：自己做更贵才派、能并行才拆、验收少重跑。

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/banner-dark.svg">
  <img alt="relayo（命令 ccx）：几个编码智能体互为主导和子智能体；一次真实运行：选了 Codex luna/low，一次完成，已验收，$0.0023" src="docs/assets/banner-light.svg" width="100%">
</picture>

旧横幅中的 $0.0023 是一个运行示例，不是平均成本或省钱结论；原始示例见横幅 SVG，日期、版本和完整收据在横幅中为 Unknown（[原件](docs/assets/banner-light.svg)）。

## 和自己做、和 Claude Code 自带的子智能体比

上面两个实测的完整数字（docs/measured.zh.md 里的[留出集](docs/measured.zh.md#hold-out-set-hc1-2026-10-29)和[开发集](docs/measured.zh.md#第-5-轮开发集)表），以及**开发集**（其余几行）：第 5 轮，本仓库 10 个真实改动 × 2，
sonnet 当主导，隐藏测试，子智能体是 Codex gpt-6-luna low。内置子智能体：每一轮都算，包括精简做法的 builtin2；ccx：第 5 轮修完之后的四轮（修之前的第一轮是
17/20、每次成功 $0.248）。

| | 主导自己做 | Claude Code 内置子智能体 | ccx → Codex |
|---|---|---|---|
| 做对 | 19/20（一轮） | 17–19/20（三轮） | 18–20/20（四轮，r5e–r5h） |
| 每次成功的花费 | $0.211 | $0.114–0.202 | $0.116–0.135 |
| 用时中位数 | 94 秒 | 276–316 秒 | 236–267 秒 |
| 历史实验 hc1（旧代码，2026-10-29），[留出集](docs/research/2026-10-29-hc1-holdout.zh.md)（10 个任务 × 3）：做对、每次成功、用时 | 29/30、$0.090、21 秒 | 27/28、$0.103、123 秒（默认用法） | 29/30、$0.063、61 秒 |
| [hc2 候选复查](docs/research/2026-11-04-hc2-holdout.zh.md)（0.6.0）：做对、每次成功、用时 | 本轮未重跑 | 本轮未重跑 | 28/30（干净 25/27）、$0.088（干净行）、168 秒 |

- **花费。** “每次成功比自己做低约 30%”（比内置默认用法低约 39%；外部任务低约 15% / 42%）仅指历史 hc1（旧代码，2026-10-29）。0.6.0 候选 hc2 为 $0.088，历史 hc1 为 $0.063；self 和内置子智能体本轮没有重跑，不能沿用历史节省结论，也不能说省钱没了。把 hc1 的节省当线索，不是定论：pg1 方向相反，hc2（没重跑 self）每次成功更贵，既不能证实也不能推翻它；[取舍地图](docs/map.zh.md)把它列为互相矛盾。历史开发集 builtin2 为 $0.114，ccx 为 $0.116–0.135（r5h：$0.135）。
- **速度：ccx 比自己做慢。** 每一轮做过和自己做的对比的评测里，ccx 都更慢，各轮是各自的题集（[逐轮表](docs/measured.zh.md#wall-time)）：seven-cores 第 1 轮约 3 倍（34 秒对 11 秒，7 道 Python 题，4 小 3 中），hc1 约 3 倍（61 秒对 21 秒），开发集 2.5–2.8 倍，第 3 轮约 4.5 倍（63 秒对 14 秒，10 道小包题，ccx 0.5.0），第 4 轮约 3.9 倍（75 秒对 19 秒，长主导会话），pg1 小题约 5 倍，统一评测第一轮 G3 2.72 倍、G4 4.98 倍，P4 5.5 倍（验收受历史换行符问题污染，最不可靠）。和 Claude Code 内置子智能体比，ccx 在 hc1（61 秒对 123 秒）和开发集（236–267 秒对 276–316 秒）更快，在第 3 轮（63 秒对 41 秒）和第 4 轮（75 秒对 44 秒）更慢。hc2 没重跑 self，因此这次没有新的 self 对比；候选版本墙钟中位比 hc1 更高（168 秒对 61 秒），代码和沙箱环境的影响没有分开。
- **ccx 比内置子智能体多给的：** 活跑在另一家的模型和额度上；ccx 自己重跑你的 `--check`，不只信报告；另一家审查改动；
  每次运行的花费进账本；`ccx undo` 撤回一次运行。
- **收据多常错：** #223 之前审计 8/209 = 3.8%。这 8 张收据说对，隐藏测试却没过，因为 check 通过了，但没有测到隐藏测试要求的内容。反过来，说错的 51 张收据里有 47 张实际是对的，多数是审查没过（[收据误报审计](docs/research/2026-10-31-verdict-audit.zh.md)）。hc2 这轮 19 张普通 ok 没有误报，95% 上界约 15%，只有 6 张 status=done，不能证明低于 2%。[pg3b](docs/research/2026-11-03-pg3b-receipts.zh.md) 的 29 张自检收据审查全 pass，其中 15 张隐藏测试不过，普通 ok 为 0 张、证据不足。
- **目前的真实使用：** 几乎没有。一周里真实 hub 记了 283 次运行，只有 5 次（3 到 5 个任务）是 ccx 自测之外的活
  （[dogfood](docs/research/2026-10-31-dogfood.zh.md)，真实使用，不是对照实验；[数字](docs/measured.zh.md#real-use)）。
- **跨厂商一本账：** 每次子智能体运行以及它自己开的子会话，Claude 和 Codex 记在同一本账上（[CHANGELOG](CHANGELOG.md) 记了 2026-10-30 用 codex-cli 0.164.0 做过一次实机核对；它的原始数字没有保存在仓库里，所以这里不引用任何数目，[状态](docs/measured.zh.md#one-ledger)）。Claude Code 自己有 `/context` 和 `/cost` 看它自己这个会话；ccx 多给的是两家共用的一本账，加上主导每轮重读内容的分部分明细（从主导自己的会话文件读，不在账本里；见 `ccx ui` 的“实测与 token 去向”页面）。
- **诚实测量：** 负结果也公开（所有和自己做对比过的轮次里 ccx 都更慢；小任务上没省；开发集上精简用法的内置子智能体比它便宜），每个数字带限制，基准可以重跑：题目、隐藏测试、脚本和我们脱敏后的结果行都在 [bench/](bench/README.zh.md)（公开之后，留出集就不再是留出集）；每个数字和它的限制见 [docs/measured.zh.md](docs/measured.zh.md)。
- **局限：** 留出集只有 10 个任务、只测了 sonnet 主导，金额是 API 等价价，“未见更差”不是统计意义上的非劣检验。开发集的
  任务也在修 ccx 时用过；主导自己做只跑了第一轮；第 5 轮早于干净环境检查。全部数字（包括不利的，
  以及单个功能的最好情况 A/B）：[docs/measured.zh.md](docs/measured.zh.md)。

**hc2 限制。** 19 张普通 `ok` 收据只能说这轮没有误报（95% 上界约 15%，不能说低于 2%），其中 `status=done` 只有 6 张。
#223 之前审计为 8/209 = 3.8%，之后没有 done 收据足够的重测。pg3b 普通 `ok` 为 0 张，按预登记“证据不足”，测不到 2% 门槛。
hc2 预登记第 3 条同时写“≤25/30”和“只算 env_clean 行”，存在歧义：全部行 28/30，干净行 25/27；
主统筹按比例（约 27.8/30）判不回归，只看数字 25 则会触发。3 行 `env_clean=False` 是运行期间本机别的 ccx 活动写了真实账本。
留出集 hc1 之后已被使用、已公开，不是完全没见过的题；只测一种任务类型、一种主导配置。
`undo-not-verdict` 两张收据外部 check 因 `cost_usd=None` 失败，**初步**看是旧测试写死日期（与 dd88517 同类），
只核对过提交标题和代码线索。API 等价总花费：pg3 $0.148 + pg3b $1.462 + hc2 $2.411 = **四舍五入 $4.02**。

## 换主导

前一半是 Claude Code 做的，后面想交给 Codex（或反过来）？在 `ccx ui` 的项目页点“交给 Codex 继续”/“交给 Claude 继续”，再点一次确认。在那里新开的对话会看到做完了什么、定了什么、下一步是什么，说一句“接着做”就行。[它怎么工作](docs/daily-use.zh.md#switching-leads)。

## 谁和谁配合

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/architecture-dark.svg">
  <img alt="架构图：Claude Code、Codex、DeepSeek 都连到 ccx，谁都能当主导或接活；主导把简报交给另一家在后台跑、交回 JSON；ccx 选模型、重跑验收、请另一家审查，每次派活写一张收据（花费、验收、审查、结论、撤回）进账本，并从各工具自己的会话文件读出共享工作上下文；下面是个人层（hub：共享记忆、技能、MCP、账本）、项目层（.ccx：context.md、日志、对话板、交接、断点、撤回快照、队列）和本机页面 ccx ui（收据、token 去向）。Gemini CLI 只有子智能体适配器，没真跑过" src="docs/assets/architecture-light.svg" width="100%">
</picture>

| | 当主导 | 接活 |
|---|---|---|
| Claude Code | 能 | 能 |
| Codex | 能 | 能 |
| DeepSeek（`dsh`，或经 Claude Code；接活也可经 Codex） | 能 | 能 |
| Antigravity CLI（`agy`） | 不能 | 实验性：用真账号跑过几次只读任务和几件可写的小活 |
| Gemini CLI；经 Claude Code 的 Kimi、GLM、Qwen、OpenRouter | 不能 | 实验性：已适配，没真跑过 |

所有“能”都在一台 Windows 电脑上真跑过。**实验性**的主要几项（没真跑过；各自的说明里都标了，怎么测的见 STATUS）：Gemini CLI、
真实的额度用完（真的换成过一次，Antigravity 换到 Claude）、macOS 和 Linux（只在 CI 里跑，没有真的智能体命令行）、装好的 Codex 插件在会话里用技能（安装本身 2026-11-28 真跑过；会话里使用需要登录，未运行）、H11（`memory.by_kind=false`，默认关；原试用已作废）、从真实 GitHub 收 issue；完整清单见 STATUS。
仍在开发中（版本号看上面的 release 徽章）：哪些验证过、怎么验证的，见 [docs/STATUS.zh.md](docs/STATUS.zh.md)。

Linux 还新增了独立的安装后 walkthrough job：先 `pip wheel`，再建干净虚拟环境，运行 setup、doctor、demo、UI 导出和假 CLI 第一次派活。
package job 也跑同一流程。这些是无凭据的工程检查，不是真实智能体的 Linux 实测；macOS 证据仍只有 CI。
复现方法见[安装后验证](docs/install.zh.md#无凭据的-wheel-安装后验证)。

## 更多

| 页面 | 里面有什么 |
|---|---|
| [做什么、怎么做](docs/features.zh.md) | 七件事（和八层分法不同）的细节、`ccx ui`、一个从头到尾的例子、共享的东西放在哪、分级、安全边界 |
| [安装和命令](docs/install.zh.md) | 从源码安装、接入你已有的配置、全部命令 |
| [高级](docs/advanced.zh.md) | 所有命令和配置开关集中一页，每个标上实测 / 实验性 / 已测不推荐 |
| [实测](docs/measured.zh.md) | 全部测量和局限（留出集运行、第 5 轮对比、单个功能的最好情况 A/B）、省了多少怎么估、核对过的外部事实 |
| [日常用法细讲](docs/daily-use.zh.md) | setup 改了什么、任务里有特殊字符、停和撤回的每个例外、换主导、更多演示 |
| [已测不推荐](docs/features.zh.md#实验性已测不推荐) | 没过门槛或证据不足的选项，带数字 |
| [公开基准](bench/README.zh.md) | 留出集和开发集的题、隐藏测试和我们的结果行：自己重跑这组对比 |
| [额度接力（实验性）](docs/relay.zh.md) · [取舍地图](docs/map.zh.md) | 额度用完时怎么办（实验性）；把活交给另一个智能体什么时候划算、什么时候不划算 |
| [共享工作上下文](docs/shared-context.zh.md) · [留言板](docs/board.zh.md) | 开着的会话之间共享什么、怎么共享 |
| [常见问题和同类项目](docs/faq.zh.md) | 花费、订阅、安全、哪些工具能用；和同类项目有什么不同 |
| [设计](docs/DESIGN.zh.md) · [决策](docs/DECISIONS.md) · [变更](CHANGELOG.md) | 内部 |
| [维护](docs/maintenance.zh.md) | 隔一段时间再接手：已知问题、实验性开关和为什么关着、怎么跑评测、怎么发版 |

**和同名项目不是一个东西：** relayo 原名 `claude-codex-bridge`，后来叫 `relayline`，它不是
[CCB](https://github.com/SeemSeam/claude_codex_bridge)，也不是 OpenAI 官方的
[codex-plugin-cc](https://github.com/openai/codex-plugin-cc)（[区别](docs/faq.zh.md#同类项目对比)）。

## 安全、参与贡献、许可

ccx 会运行什么、可能改什么、怎么报告问题：[SECURITY.md](SECURITY.md)。参与贡献（测试、规则、给别的智能体命令行加适配器）：
[CONTRIBUTING.md](CONTRIBUTING.md) 和[行为准则](CODE_OF_CONDUCT.md)。MIT 许可，见 [LICENSE](LICENSE)。

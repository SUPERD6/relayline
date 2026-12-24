# 维护模式：隔一段时间再接手 ccx

[English](maintenance.md) · 中文 · 回到 [README](../README.zh.md)

这一页写给停了一阵再回来的人：维护者、贡献者，或者一个编码智能体。它说清楚现在的状态写在哪、已知哪些有问题或没验证、
哪些开关默认关着以及为什么，还有怎么跑评测才不会骗到自己。

## 1. 从哪开始

按顺序读，够用就停：

| 读什么 | 在哪 | 为什么 |
|---|---|---|
| 在仓库里干活的规则 | [AGENTS.md](../AGENTS.md) | 每次提交前跑测试、不放个人信息、文档中英两份、每个 PR 一个 `changes/<PR>.md` |
| 现在到哪了 | [docs/STATUS.zh.md](STATUS.zh.md)（一页） | 现状、接下来三件、有多确定；旧页面在 [STATUS-archive.zh.md](STATUS-archive.zh.md) |
| 改了什么 | [CHANGELOG.md](../CHANGELOG.md) 和 [changes/](../changes/) 里的小文件 | `changes/*.md` 是上次发版之后合进来、还没折进 CHANGELOG 的 PR |
| 为什么是这样 | [docs/DECISIONS.md](DECISIONS.md) | 每个真正的决定一行，新的在上，带依据 |
| 测过什么 | [docs/research/README.zh.md](research/README.zh.md) | 每份报告一行：问题、结果、主要局限 |
| 上一个会话的笔记 | 你本机检出里的 `.ccx/handoff.md`（如果有） | 只在本机，从不进仓库 |

然后跑一遍测试（`python -m pytest -q tests`）；测试从不调用真正的智能体命令行。

## 2. 已知问题和没验证的路径

其中实验性的几条在各自的功能说明处也标了。完整清单是 [STATUS](STATUS.zh.md) 里"没验证"那一行。

| 问题 | 已知情况 | 在哪 |
|---|---|---|
| 用时 | 历史 hc1（旧代码，2026-10-29）中位 61 秒（self 21 秒）；0.6.0 候选 hc2 中位 168 秒。成本和墙钟高了，代码与沙箱影响未隔离 | [hc2](research/2026-11-04-hc2-holdout.zh.md) |
| 花费与比较范围 | 历史 hc1 每成功 $0.063、比 self 低约 30%（外部题约 15%）；候选 hc2 $0.088（干净行），全部 28/30、干净 25/27。self 和内置子智能体本轮未重跑，历史节省不描述当前版本 | [实测](measured.zh.md) |
| 选模型的先验 | 难度 → 模型成功率在评测任务之外没校准过 | [功能说明](features.zh.md) |
| 实验性：Gemini CLI | 按文档写的适配器，用替身测过，没真跑过；只能当子智能体 | [常见问题](faq.zh.md) |
| 实验性：Antigravity CLI（`agy`） | 有两种接法：用它自己的参数（出厂设置）和走 ACP；用替身测过，也在 Linux 上用真的 `agy` 对着假模型跑过，用真账号在 Windows 上跑过旧接法的只读任务（#613）和几件可写的小活；只能当子智能体 | [ACP](acp.zh.md)、[功能说明](features.zh.md) |
| 实验性：真实的额度用完 | 真的换成过一次：Antigravity 换到 Claude，当时还没开始写文件；其余只用替身测过 | [功能说明](features.zh.md) |
| 实验性：macOS 和 Linux | 只在 CI 里跑；所有真实运行都在一台 Windows 电脑上 | [README](../README.zh.md) |
| 实验性：在会话里用 Codex 插件的技能 | 从 GitHub 安装 2026-11-28 真跑过（codex-cli 0.164.0）；会话里使用技能需要登录，未运行 | [安装](install.zh.md) |
| 实验性：`ccx intake` 对真实 GitHub | 只对替身 `gh` 跑过 | [intake](intake.zh.md) |
| 没真跑过 | Codex 桌面端窗口里的 `ccx say --now`、`ccx doctor --codex-rule` 生成的 Codex 规则、排队归档后 dsh 应用自己后来的写入、子智能体自己的子智能体上限（F11）、`--review auto` 的触发率、真实会话里 hook 超时、L2 自动合并全流程 | [STATUS](STATUS.zh.md) |

收据口径：hc2 普通 ok 0/19 误报，95% 上界约 15%，只有 6 张 done，不能证明低于 2%；#223 前审计 8/209 = 3.8%，之后无 done 收据足够的重测。pg3b 普通 ok 为 0（证据不足）；29 张自检收据审查全 pass，其中 15 张隐藏测试不过，pass 不算做对。详见 [hc2](research/2026-11-04-hc2-holdout.zh.md) 和 [pg3b](research/2026-11-03-pg3b-receipts.zh.md)。

## 3. 实验性开关：哪些默认关、为什么

默认值在 [config/tiers.toml](../config/tiers.toml) 里；个人可以在 `<hub>/ccx/tiers.toml` 覆盖任何一个。只有一部分键
还能用 `ccx config set <段>.<键> <值>` 改（见最后一列）；其余只能改文件，`[subagent]` 是有意如此（没有单次运行的参数）。每个开关同一条规矩：只有前后对比证明做对的不减少，才改默认，并在
[DECISIONS](DECISIONS.md) 记一行。

| 键 | 默认 | 打开后做什么 | 为什么关着 | `config set` |
|---|---|---|---|---|
| `check.sensitivity` | `"off"` | `"warn"` 与派活时的干净 Git 树比较检查；`"escalate"` 还让不敏感的便宜首轮进入原请求档位（[详情](check-baseline.zh.md)） | 只有工程检查，额外基线耗时和真实模型影响尚未实测 | 能 |
| `defaults.focused_retry` | `false` | `--check` 没过时，重试续同一会话，带上失败的命令和输出 | "只修失败处"缩小了重试复查的范围，没法保证做对的不减少；等一轮实测（起因：r6a 里旧式重试中位 389 秒） | 能 |
| `defaults.namecheck` | `"warn"` | `"fail"` 让改动代码里的未定义名字直接判失败 | `warn` 离线 0 误报；`fail` 等前后对比（r6a 跑了 `ccx2nc` 组，结果还没发表） | 不能（单次用 `ccx run --namecheck`） |
| `lanes.default` | `0` | `ccx batch` / `ccx q run` 让几块活续在几个热会话里，不再每块开新会话 | 比每块新开会话便宜约 40%，但更慢，也仍比一次做完贵（[热通道](research/2026-10-25-warm-lanes.zh.md)）；由确认实验决定 | 能 |
| `memory.by_kind` | `false` | 开局只推偏好和约束；简报带相关的坑和事实 | 由确认实验决定；原本要决定它的 H11 试用已于 2026-10-26 作废 | 能 |
| `memory.start_scene` | `false` | 开局再带当前项目的场景块 | 同上 | 能 |
| `review.context` | `false` | 审查简报再附改动附近的代码 | 回放第 5 轮：用时和输出约减半，但已知 bug 28 次只抓到 11 次（不附时 19 次） | 不能 |
| `review.must_needs_repro` | `false` | ccx 的 check 已通过时，审查的 `[must]` 没写 `repro:` 就降为 `[should]`（`"downgrade"`），或先让更强的审查员确认（`"confirm"`） | r5 10 题 × 1 轮（关 / downgrade / confirm），加上回放记录里的 27 个 review_failed 单元和人工植入的真 bug | 不能 |
| `review.fix_rereview` | `"full"` | `"focus"` 让修复轮的复审对着首轮问题看 | 由用时决定：中位只省 2.4 秒，门槛是 10 秒（漏掉的 `[must]` 24 对 21，共 33，各跑 1 遍，分不出是不是噪声） | 不能 |
| `review.cache_ttl` | `""` | 设 Claude 审查者的提示缓存时长（`"5m"` / `"1h"`） | 没做 A/B | 不能 |
| `routing.small_self` | `false` | `ccx route` / `ccx propose` 建议自己做、不派（`ccx run` 不变）：`small_self_by = "files"`（默认，#200 的规则）对最多改 `small_self_files`（1）个源文件的活；`"cost"`（实验）在自己做的成本（请求数 × 你的会话，加读进的文件）低于派活在主导侧的固定开销时（`small_self_overhead_usd`，新会话的 Sonnet 主导 $0.035，按你的会话缩放） | pg1：派活花费 82% 在主导侧，所以要看自己做贵不贵；按文件数复算 r5 + 留出集一题不少（墙钟 -14%、成本 +5%）；两条规则都要等留出集一轮（self / ccx2 / ccx2+small_self） | 能 |
| `escalate.on_self_checked` | `"review"`（**默认开，pg3b 已重测**） | check 只在子智能体这次新写或改过的测试上通过的运行，一定送审并对照任务原文核对（`"rung"`：先升一档重做；`"off"`：只打 `ok_self_checked` 标记） | 上面规矩的例外，见 [DECISIONS](DECISIONS.md) 2026-10-31：标记只是更诚实的分类，pg1 里旧默认放过了全部 18 个这种通过；审查找出问题时，原来退出 0 的运行可能以 `review_failed`（退出码 2）结束。pg3b：29 张 `ok_self_checked` 审查全 pass，其中 15 张隐藏测试不过，pass 不算做对；普通 ok 为 0，证据不足 | 能 |
| `lead.model_by_task` | `false` | 新开主导对话时按任务难度选模型 | 阈值是暂定的，等 `scripts/eval/r5.py --lead-model auto` 和固定模型比过 | 能 |
| `subagent.codex_memories` | `true` | `false` 给子智能体关掉 Codex memories | B3：对着用户日常配置做完前后对比再改（[计划](research/2026-10-30-b3-lean-switches-plan.zh.md)） | 不能 |
| `subagent.clean` | `false` | 子智能体不加载个人技能和用户设置 | 同一个 B3 测量；个人技能带来的正确率可能丢掉 | 不能 |
| `subagent.codex_lean_tools` | `false` | Codex 写入任务关掉网页搜索、生成图片和 goals | 同一个 B3 测量 | 不能 |
| `policy.picked` | `""` | 按档位预先授权派活，不再先提议 | 是个人自己的选择，永远不当默认 | 能 |
| `routing.default` | `"auto"` | 实验性 `self_first` 只在主导额度紧、上下文大、明确指定派活或有独立并行工作时允许继续路由；建议和收据保留条件依据（[详情](self-first.zh.md)） | 只有工程检查，尚未实测 | 能 |

不是实验性、而是有意留空的（用 `ccx config set` 设）：`board.github` 和 `intake.github`（空 = 完全不碰网络，直到你填上自己的私人仓库）、`report.publish_dir`、`projects.roots`、`projects.exclude`。

## 4. 怎么跑评测

评测花真钱，数字会进 README，所以规矩很严。

1. **先写计划。**新建 `docs/research/<日期>-<名字>-plan.md`（和 `.zh.md`）：问题、各组、任务、判定规则和预算，跑之前就提交。
   跑完后的偏离写明，不藏。
2. **先估价不跑。**`python scripts/eval/r5.py run ... --dry-run` 打印排期和花费估算。
3. **用干净环境。**`scripts/eval/r5.py` 每个单元从零开始（新的仓库副本、hub、智能体 home、关掉个人 hook 和记忆的设置文件；
   见 `scripts/eval/preflight.py`），没有干净环境就拒绝开跑（`--force-unclean` 能强行开跑，结果行会记下来）。把要测的提交钉住（`--pin-commit`）。
4. **机器保持安静。**计时的评测在跑时，同一台机器上不跑全量测试和其他重活。启动时让日志记下结束，例如
   `python scripts/eval/r5.py run ... > run.log 2>&1; echo exit=$? >> run.log`。
5. **用脚本汇总，不手算。**`python scripts/eval/r5.py summary --tag <标签>` 只算干净的行，并在共同的单元上配对比较；
   `scripts/eval/r5_timeline.py` 看时间花在哪。
6. **把发现的都公开，包括对 ccx 不利的。**在 `docs/research/` 写报告并写明局限，在 [research/README.zh.md](research/README.zh.md)
   加一行，用 `r5.py export docs/research/data/<文件>.json` 导出去掉个人信息的数据（检查有没有本机路径：`tests/test_repo_hygiene.py` 会把这个目录里的任何盘符路径报出来）。

例子（根据脚本自己的说明改写）：

```bash
python scripts/eval/r5.py run --taskset holdout --rounds 3 --arms ccx2 --tag ho4 --dry-run
python scripts/eval/r5.py run --rounds 2 --arms ccx2,builtin2 --tag r5d --budget 25
python scripts/eval/r5.py summary --taskset holdout
```

留出任务（`scripts/eval/tasks_holdout.py`）是留给最终结论用的。这个文件就在公开仓库里，所以它们已经不再是留出集；新的结论需要新的没见过的任务。

### 已知的结构性限制：评测和开发共用一台机器、一个账号

2026 年 10 月下旬的几轮评测，都在开发会话用的那台机器上跑，用的是同一个登录、同一份额度。这不是加个参数就能修好的 bug，
而是工作环境本身的结构。2026-10-30，B3 的 r5 那一半连续启动失败四次；第五次跑完了（80 个单元，$10.01），但不能计入判定：

1. **checkout 被挪走。** 评测用的是主仓库的一个 `git worktree`。桌面 app 为新会话建 worktree 时把主目录切走，还清掉了
   评测的 worktree，评测在第一个单元后就停了。现在评测用的 checkout 改成独立的 `git clone`。
2. **脚本没了。** 启动脚本放在一个会话的笔记目录里，归档它的父会话时连带归档了这个会话，目录被删。现在运行要用的脚本都
   放进项目里。
3. **机器忙。** 单元之间检查到别的项目在跑测试，干净环境检查让评测停下。
4. **额度用完。** 加 `--force-unclean` 重新开跑后，评测和开发会话用的是同一份额度。额度用完后，每个单元 1 秒就失败、花费
   $0，全部作废；开跑的那个会话结束时，评测也跟着停了。
5. **整轮不干净。** 第五次开跑时别的会话正在跑测试，`--force-unclean` 让开跑检查放行，结果 80 行全部标成不干净，这一轮
   没能计入判定规则（见 [B3 报告](research/2026-10-31-b3-lean-switches.zh.md)）。

在同一台机器上能做的：

- 评测用的 checkout 是独立 clone；
- 脚本放在仓库里；
- 日志最后一行写 `exit=`（第 4 步）；
- `--wait-quiet <分钟>`（#201 起在 `scripts/eval/r5.py` 里）：开跑检查前和单元之间，最多等这么久，直到没有别的重进程。等完仍和别的工作重叠的单元照样标不干净，会显示在结果里，不会被藏起来；
- 不要带 `--force-unclean` 开跑：它只会把一次"机器忙、开不了跑"变成一整轮不算数。

这些都没法让数字完全不受同一台机器上其他工作的影响。

**搬迁方案：**

1. 评测换到第二台机器或云端会话，用单独的登录，额度和开发分开。
2. 用固定提交（`--pin-commit`）的新 clone，那里不跑别的东西。
3. 从那台机器自己的终端开跑，不从开发会话里开。
4. 跑完只把结果文件、日志和汇总拷回来。

在那之前，和别的会话同时开跑的一轮只作补充，B3 报告就是这么处理的。

## 5. 发版

1. `python scripts/collect_changes.py` 预览由 `changes/<PR>.md` 生成的 CHANGELOG 条目，以及由 `changes/<PR>.decision.md`
   折入 `docs/DECISIONS.md` 的决策行；加 `--version X.Y.Z --title "..." --apply` 写入两份文档并删掉已折入的小文件。
2. 在 `ccx/__init__.py`、`pyproject.toml`、`.claude-plugin/plugin.json`、`.codex-plugin/plugin.json` 里改版本号，
   [安装说明](install.zh.md)（中英两份）的插件命令里改 tag；更新
   [STATUS](STATUS.zh.md)（一页，中英两份）；把这一版新增的命令和选项补进 `tests/data/cli_surface.json`。
3. 打 `vX.Y.Z` 标签；标签会触发完整的 CI 矩阵。发不发布（GitHub Release、PyPI）由维护者决定。
   网站也要查：`.github/workflows/pages.yml` 在 main 上 `site/`、`docs/assets/`、`scripts/build_site.py`、`ccx/` 或 `tests/fakes/`（后两者生成 `/demo/` 示例看板）有改动时
   会自动重新部署。对外宣布前确认最近一次 `website` 运行成功（`gh run list --workflow pages.yml -L 1`），
   并确认线上安装命令和 README 一致；不一致就在 Actions 页手动跑一次这个工作流。
4. PyPI，维护者点头之后再做（先 TestPyPI；包名 `relayo`，命令 `ccx`）：
   - 在发版标签上（第 2、3 步已做：同一个版本号只能传一次），`dist/` 先清空：
     `python -m pip install -U build twine`，再 `python -m build` 和 `python -m twine check --strict dist/*`
     （CI 的 package 任务跑同样的检查）。
   - 在 https://test.pypi.org/manage/account/token/ 建一个 API token（TestPyPI 账号和 pypi.org 是分开的）。
     token 不进仓库：放在 `~/.pypirc`（Windows 上是 `%USERPROFILE%\.pypirc`）的 `[testpypi]` 下，写
     `username = __token__` 和 `password = <token>`；或者只在一个终端里设 `TWINE_USERNAME=__token__` 和 `TWINE_PASSWORD`
     （PowerShell：`$env:TWINE_PASSWORD = "..."`）。第一次上传只能用整个账号范围的 token；传完换成只限 `relayo`
     的，再删掉宽的那个。
   - `python -m twine upload --repository testpypi dist/*`，再到一台干净的机器或 venv 里：
     `pipx install --index-url https://test.pypi.org/simple/ relayo`（没有依赖，不用第二个源），跑 `ccx -h`。
   - 第一次用 `relayo` 这个名字发布时（[#1384](https://github.com/SUPERD6/relayo/issues/1384)）：先把 `relayo` 传上去，再让
     公开的文字叫人去装，因为在那之前谁都能注册这个名字。旧名字的最后一个包必须是完整的 ccx，不能是只依赖 `relayo`
     的空壳：pip 会先装 `relayo`、再删旧包的文件，而两边是同一批文件，`ccx` 就没了（用 pip 26.3 试过，2026-12-24）。
   - pypi.org 一样，换成 pypi.org 的 token 和 `--repository pypi`（或者用 GitHub Actions 的 Trusted Publishing，
     不用存 token；那是仓库设置，由维护者决定）。

## 6. 发布后候选（按 release-plan §13 / §14）

以下是候选，不是发布日期，也不授权付费评测。维护者本地 `release-plan` §13 / §14 优先保证每日可用；
下列预算来自其 §11 批次及 §9 / §10，是计划估算，不是实测花费或订阅账单。每项运行前先在
`docs/research/` 登记新计划；缺少判定规则时，先补规则，不能临场决定。

| 候选 | 前置 | 估多少钱 | 判定规则在哪 |
|---|---|---|---|
| P0-10 外部仓库基准 | 固定候选提交，选新外部 issue 与仓库隐藏测试，登记分组，使用空闲的独立 clone | 一轮约 $15 | 本地 release-plan §9 / §11 定范围；仍需公开的专门计划与判定规则 |
| P0-7 大任务五组 | 登记任务、独立块、隐藏测试与合并后检查，运行前冻结五组设计 | §11 约 $12（早期 §2 / §8 估 $8–10，§10 再加 $4） | 本地 release-plan §2（P0 追加）/ §8 / §10 列正确数、墙钟、花费、冲突、返工和主导轮次；最终五组仍需专门判定规则 |
| P0-13 discuss A/B | 登记设计题、有无讨论两组及独立判分，付费运行另行批准 | 约 $2 | 本地 release-plan §9 提出问题；仍需专门计划与正确性规则 |
| P0-14 档位矩阵 | 固定 save / balanced / fast 设置，登记留出集与大任务集、分组和检查 | 约 $10 | 本地 release-plan §10 / §11 列正确数、每成功成本和墙钟；运行前登记矩阵判定规则 |
| B3 开关测量 | 功能与每日快照冻结，核对开关实际生效及干净配对，机器空闲 | 约 $10，以开跑前登记为准 | [B3 已登记计划](research/2026-10-30-b3-lean-switches-plan.zh.md)的少跑几趟部分；保留[已有报告](research/2026-10-31-b3-lean-switches.zh.md)的 Unknown / Fail |
| P0-17 真实限额恢复 | 等自然限额，另一家已登录且可接手，保存停止、重置、改派和收据证据 | §13 分配 $0；实际改派及探针用量未知 | 本地 release-plan §13 / §14 要求真机恢复证据；先登记试验清单，假 CLI 检查与探针费用目标不算真机验证 |

# 收拾项目里的旧文件

[English](tidy.md) · 中文

交接、报告和子 agent 打印的东西，每跑一次就多一点。`ccx project prune` 把旧的收进压缩包（zip），要用时能取回来。
没进压缩包的东西它不删，只有活已经合并的工作文件夹除外（[哪些留着](install.zh.md)）。

```
ccx project prune                              # 只看：哪些会收、哪些留着和原因、已有哪些包
ccx project prune --apply                      # 旧交接和旧报告收进 .ccx/archives/tidy-<日期>.zip
ccx project prune --apply --run-output         # 连旧运行打印的东西一起收
ccx project prune --restore tidy-20261224-091500.zip
ccx project prune --restore <运行编号>          # 取回那次运行打印的东西
```

**收哪些**

| | 什么时候 | 收到哪 |
|---|---|---|
| 交接，连同它的 `.items.json` | 不在最新 50 份里（`--keep-handoffs`），而且对方真的收到了 | `.ccx/archives/` 里的一个包 |
| `.ccx/reports/` 里的文件 | 超过 30 天（`--keep-reports-days`） | 同一个包 |
| 已结束的运行的 `events.N.log`、`stderr.N.log`，合起来满 64 KB | 加了 `--run-output`，并且 30 天没动过（`--keep-output-days`）；这个项目的合起来超过 500 MB（`--max-output-mb`）时，从最旧的收起，最近 2 天的不收 | 那次运行自己文件夹里的 `raw-output.zip` |

运行记录、任务说明、审查、判定、花费和撤回用的备份都不动：`ccx show`、`ccx stats`、`ccx report`、选谁来做、`ccx undo` 都和以前一样。
工作台会写明这次运行的输出收起来了，并给出取回的命令。

**自动收**

`ccx config set tidy.auto true`（默认关）以后，打开 AI 开工时，后台会做同样的事（也收打印的东西），每个项目一天最多一次，开工不等它。
因为没人先看清单，它比手动更小心：进了 git 的不收，每两家之间最新的那份交接不收，能收的交接攒够 20 份才收，工作文件夹不碰（在自带 `.ccx/context.md` 的工作文件夹里开工，也不会触发）。
`ccx project prune` 的 `auto` 里写着开没开、上次收了什么。界限用 `tidy.keep_handoffs`、`tidy.keep_days`、`tidy.max_output_mb` 改。

**项目结束了，一键收尾**

```
ccx project close                    # 只看：有多少东西、什么没做完、什么收了就回不来
ccx project close --apply            # 收起来
ccx project close --apply --anyway   # 有没做完的也收；没做完的留在原处
ccx project reopen                   # 恢复
```

- **有活正在跑就不做**，ccx 自己没了、它派的 AI 还在干的也算在跑。有没做完的，不加 `--anyway` 也不做：断掉、没人接着做也没用 `ccx verify 编号 --dismiss` 放下的运行，队列里的活，没人回答的问题，有改动或没合并的工作文件夹，没人看过的交接。加了 `--anyway`，这些都留在原处，它们要用的工作文件夹也留着。
- **收进压缩包的**：看过的交接（最新一份留下）、全部报告、已经结束的运行打印的东西（断掉的也算），不等 30 天。进了 git 的留下。干完的运行的对话，放到 `ccx archive` 放的地方。
- **会清掉的**：已经合并、里面也没有别的东西的工作文件夹。**这一步收不回来：在里面干过的那几次活，以后不能再撤回，也不能接着做。** 清单一开头就写有几次；加 `--no-worktrees` 就不清。
- **由你决定的工作文件夹**列在 `worktrees_you_decide` 里（`ccx project prune` 也会列）：分支或位置不是 ccx 起的那些。ccx 一个都不清，只写每个多大、里面有什么；里面的东西 git 别处都有的，给出能删它的 git 命令。
- **里面套着的别的项目**（下面某个文件夹有自己的 `.ccx/context.md`）不动，要收尾就单独收。
- **不碰的**：你自己的文件、你的 git、`.ccx/context.md`、每次活的记录和花费、`ccx undo` 要用的东西（`.ccx/undo/` 和 git 里的快照只列出多大）。你的 git 里有没提交、没推送的，写在 `reminders` 里提醒。
- **你自己开的对话**只列出来，写明每个软件里怎么归档，ccx 一个都不归档。Codex 和 Antigravity 的没有数。
- `ccx projects` 不再列出收尾的项目（`--closed` 看它们）；`ccx project reopen`，或又在里面干活以后（在里面或它的工作文件夹里派了新的运行，或下次 `ccx projects scan` 看到更新的文件），它自动回来。
- ccx 从不删压缩包。要彻底删，自己删 `.ccx/archives/` 文件夹。
- `reopen` 把收尾以后打的包全部取回，从最新的开始。取不回来的会点名（原位置已经有另一个文件的也算，那个文件不会被盖掉；读不了的包之前打的那些先不取，免得旧的顶替新的），项目仍算收尾，方便再试；加 `--anyway` 就不管它，照样列回来。同一个项目一次只能有一个在收尾或恢复，后来的会叫你等会儿再试。

**怎么保证不丢**

- 先用别的名字写好压缩包，读回来和原件比对，再改成正式名字，然后才删原件；每个原件删之前再比一次，和包里一样才删。
  中途断在哪里，文件都在原处或在包里。
- 正被占用的、中途改过的、名字没法放进压缩包的（带冒号、问号、反斜杠，或在 `.git` 文件夹里）文件留着，写在 `errors` 里，别的照收。写包的时候对方刚好回了 `blocked` 的交接也留着。
- `--restore` 不会盖掉已有的文件，包也留着。取回来的都是普通文件，脚本会失去「可执行」标记。取回来的交接和报告 30 天内不再收；以前给人看过的交接，取回后不会又当成新的弹出来。按运行编号取回，在哪个文件夹里打都行。
- 压缩包坏了就整个拒绝，不删也不写任何文件。里面有交接和报告以外的东西（运行文件夹里的包，则是打印输出以外的东西），也整个拒绝：那不是 ccx 打的包。
- 两个同时跑，后一个不收交接和报告，在 `errors` 里写 `busy`。打印的东西是每次运行各有一把锁，所以加了 `--run-output` 时它可能去收前一个还没轮到的运行；工作文件夹照常检查。
- 包里可能有交接、报告里写过的内容，包括别人贴进去的密钥。Linux 和 macOS 上只有你自己能读；Windows 上和原件一样，能读项目文件夹的人就能读。
  `.ccx/archives/` 里自带 `.gitignore`，除非有人强行添加，不会进 git。

**做评测用的 hub 不要加 `--run-output`，也不要开 `tidy.auto`**：`scripts/eval/` 和 `scripts/research/` 里的脚本要读旧运行打印的东西。`ccx quota --backfill` 也会读，
收进包里的它会跳过。要用时先把那次运行取回来。

旧版本搬到 `.ccx/archives/handoffs/` 和 `.ccx/archives/reports/` 的文件，照原样留在那里。

还没在真的 Windows 电脑上跑过，在那边先算试验功能。

# 日常用法细讲

[English](daily-use.md) · 中文 · 回到 [README](../README.zh.md)

首页只教一种装法、一种用法。原来写在首页的细节都搬到了这里：第一次运行的细则、任务里有特殊字符怎么交、停和撤回到底做什么，还有日常那几个之外的命令。
全部命令和开关集中一页：[高级](advanced.zh.md)。

## `ccx setup` 会改什么

`ccx setup` 会改你项目之外的文件：`~/.claude/settings.json` 和 Codex 的 `config.toml` 里的 hook，`CLAUDE.md` 和
Codex 的 `AGENTS.md` 里的一段受管内容，技能的链接，经各工具自己的命令行加上的 MCP 服务器，以及它自己的 hub 文件夹
（默认 `~/.ccx-hub`）。想先看大部分改动，运行 `ccx sync`：不带 `--apply` 时它只打印会改什么，不写任何东西。setup 的那
一个问题不会列出这些文件；你答应后它会逐项打印并立刻改，改每个文件前先备份；MCP 服务器是用各工具自己的命令加的，不留备份。`ccx uninstall --apply` 能再撤掉 hook、那一段内容和 ccx 自带技能的链接，但不会拿掉你自己技能的链接和 hub 文件夹，也不会拿掉它替你加到另一家工具里的 MCP 服务器（用 `claude mcp remove -s user 名字` 拿掉一个）。
`ccx setup --advanced` 会打印同样的清单，并在改之前问「Make these changes?」；hub 文件夹和可选的插件在这之前就处理，各有单独的一问。

插件是可选的：`ccx run` 不需要它，`ccx setup` 也不会替你装（只有 `--advanced` 会提出代装，并且先问你）。Codex 也有插件
（见[安装说明](install.zh.md)）；插件已启用的工具，`ccx setup` 把技能（Claude Code 里还有 hook）留给插件。

在 Claude Code 里装（2.1.275+；`claude --version` 查你的版本）：

```bash
claude plugin install relayo --marketplace SUPERD6/relayo
```

## 第一次运行，逐条说明

首页「快速开始」里的第一条命令是只读的试用：Codex 读当前文件夹里的 `README.md`，用最便宜的模型三行作答。请在自带 `README.md`、且它没有未暂存修改的 git 项目里运行。换个地方，`--check` 会失败，或者在 Codex 总结的文件根本不存在时仍显示通过。`--check` 只在这次运行没改动 `README.md` 时才通过，由 ccx 自己再跑一遍。命令里的提示词保持英文，和英文版一致。你在自己的终端里用 `--to`
点名时（ccx 外面没有 Claude Code 或 Codex 会话），评分很小的任务也会派出去，只在 stderr 提示一句自己做更省，较大的任务没有这句；带 `--project` 或 `--autonomy` 时算总管派活，这么小的任务照样退回，除非你还写明了模型、provider 或 T0 以上的档位（`--tier`）；主会话调用时（agent 的子进程也算），太小的任务仍会被建议自己做：stdout 的 JSON 里是 `delegated: false`，stderr 没有输出。`ccx setup` 问到的 hub 是你自己的一个文件夹，放共享记忆、技能和每次运行的记录。

没有 pipx？`python -m pip install relayo` 效果一样（系统自带的 Python 不让装包时，用虚拟环境，见
[安装说明](install.zh.md)）。shell 提示找不到 `ccx` 时（pip 的脚本目录可能不在 PATH 里），把本页的 `ccx` 都写成
`python -m ccx`：是同一个程序，由你装它时用的那个 Python 运行。

## 带验收的运行会告诉你什么

只有 ccx 自己跑你的 `--check` 通过了，这次运行才算过；`--review on` 让另一家的模型读改动；JSON 结果里有运行 id 和 `check`，跑过审查时还有 `review` 结论；花费在
最后一个字段 `recap` 里（`... check=passed review=pass cost=~$0.0026`，API 等价估算；CLI 自己报了金额且显示不同时，`recap` 会附上 `(cli $0.52)`，见[花费数字从哪来](features.zh.md#一次运行的花费数字从哪来759)）。可能改文件、却没给 `--check` 的运行，会在 stderr 提醒一行。

## 任务里有特殊字符

**任务里有特殊字符时，写进文件。** 你在 `ccx run` / `ccx resume` 后面打的文字会先被 shell 处理，ccx 收到的是处理后的结果。Bash 里双引号内的反引号和 `$(...)` 照样会执行，`$NAME` 照样会展开；PowerShell 里双引号内的 `$name` 和 `$(...)` 会展开，反引号是转义符（`` `n `` 会变成换行）。单引号在两个 shell 里都不处理 `$` 和反引号，但撇号会提前结束字符串，而且 Windows PowerShell 5.1 把文字传给外部程序时，会丢掉里面的双引号（在 5.1.26100 上实测；PowerShell 7 没测）。所以文字里有反引号、`$`、撇号或双引号，就写进文件，用 `--brief-file task.md` 传入（`ccx resume <run_id>` 也支持）。Bash 用带引号的 heredoc、PowerShell 用 `@'...'@` here-string 写文件，每个字符都原样保留：

```bash
cat > task.md <<'EOF'
Don't run `git pull`; fix $HOME handling in "setup.py"
EOF
ccx run --to codex --brief-file task.md
ccx resume <run_id> --brief-file next-step.md
```

```powershell
$t = @'
Don't run `git pull`; fix $HOME handling in "setup.py"
'@
$t | Set-Content -Encoding utf8 task.md   # 5.1 会加 BOM，ccx 读取时会去掉；5.1 里别用 `>`，它写的是 UTF-16
ccx run --to codex --brief-file task.md
```

## 让 AI 直接有 ccx 的工具

**让 AI 直接有 ccx 的工具（实验性，要比 0.8.2 新的版本）。** 在项目文件夹里运行 `ccx mcp add`，看过它列的改动，再加 `--apply`。它替你的 AI 工具接上这个项目，并当场查一遍能不能用；`ccx mcp remove --apply` 拆掉。[说明](mcp-jobs.zh.md)。

## 找一个命令

`ccx -h` 只列日常命令；`ccx advanced`（等于 `ccx -h --all`）列出所有分组：智能体之间互相调用的（board、say、reply、peek）、进阶（工作队列 `q`、hub、多个项目、安装）、维护，开发者用的（trial、ab、bench 等）放在最后，也可以写成 `ccx dev <命令>`。一个命令都没删，旧写法照常能用（[命令](features.zh.md#命令日常的在前一个不删)）。

首页说到、但没写名字的命令：

| 做什么 | 命令 |
|---|---|
| 给做完的活下结论 | `ccx verify` |
| 共享记忆 | `ccx mem` |
| 两三家一起讨论一个代价高的决定 | `ccx discuss` |
| 开着的会话互相留言 | `ccx say`、`ccx reply` |
| 主导之间交接 | `ccx handoff` |
| 工作队列 | `ccx q` |
| 一个任务会派给谁、用什么模型 | `ccx route` |
| 主导每轮重读了什么，一部分一部分列 | `ccx lead --breakdown` |
| 一句话跑完的固定流水线（实验性） | `ccx way --preset` |
| 把 GitHub issue 收成任务（实验性，不推荐） | `ccx intake` |

<a id="stop-and-undo"></a>
## 停、接着做、撤回：每个到底做什么

- `ccx stop <运行>` 停下一次派活和它的整个进程树，正在跑的验收命令也一起结束（记成没有结论，不算失败；审查不打断）；`ccx resume <运行>` 以后接着做（记录里有智能体的会话时）。
- `ccx stop --all` 先暂停当前 hub 的新派活，再逐项停委派和队列。没确认退出的列在 `stop_unknown`，按提示检查。重启后仍暂停，只有本人能用 `ccx stop --lift` 确认解除。单独停父任务也会停它派出的子任务，停整批队列用 `ccx q ls --long` 里的 `runner.run_id`。[这些功能](features.zh.md)只用假 CLI 测过。
- `ccx undo <运行>` 先列出会按 ccx 自己的快照还原哪些文件；加 `--apply` 才还原（新文件移到一边，不删；只在 git 仓库里）。**运行结束之后**才改动的已跟踪文件和才出现的文件原样留下，列在 `left_alone` 里：共用目录里它们可能是别的会话的。运行改过、你事后又改的文件也整个留下（要撤自己用 git 取回）；运行自己新建的文件即使事后改过，仍会连同修改一起移走。运行**期间**任何人写的内容分不出来，照样撤掉；每个会被还原的已跟踪文件都先复制到 `.ccx/undo/<运行>/`，那里已有的东西绝不覆盖（同一运行再次 `--apply` 用里面的 `apply-2/`），大文件会多占一份磁盘（#833）。一个已有的限制（不是新的）：撤完一个运行后用 `ccx resume` 接着它再开一个运行，新运行建了一个和之前被撤掉的文件同名的文件，再撤一次时（例如 `ccx undo <第一次运行> --apply` 又把更早的接续运行一并带上），这个同名文件会被当成运行自己的挪进 `.ccx/undo/`（只挪不删）；只会在终端里碰到。没有可用结束记录的运行（旧运行、被杀掉的运行、仍在运行的运行）按原样整个撤，预览会写明；git 里已经没有运行结束时的树（被 gc）时，结束后的新文件仍留下，但改过的已跟踪文件全部还原（先复制）。运行改过、因为后来又变了而留下的文件，会点名写明 NOT UNDONE。没能接到原链上的接续运行（两次之间目录变过）算单独一次运行：先撤它，再撤前一次（回执会点名这些运行和顺序）。例外：接续运行**只是因为**两次之间多出了未跟踪文件才断链（没被忽略的工具缓存如 `__pycache__/`，或别的会话放的文件），它会在记录里留下 `chain_gap`，`ccx undo <第一次运行>` 默认把它和第一次一起撤（回执用 `also_undone` 点名；它也会写 `undone.json`；不会记成「错」）。两次之间多出来的文件原样留下；已有你下的结论的、已合并的、已单独撤过的、没有结束记录的接续运行不连带（#890）。撤接续运行时，只会连带后面以同样方式断链的接续运行。代价：那些运行进行期间别的会话写的东西，和它们自己的改动分不出来，所以 `ccx undo <第一次运行>` 现在也会碰到这些（新文件挪走，已跟踪文件先复制再还原），以前它不碰接续运行的改动。`.ccx/` 下的文件是 ccx 自己的，不会被算作新文件（#871）。git 同时列为要还原和要挪走的同一个文件（`git rm --cached` 之类之后）只做还原，当前内容先复制；回执里 `aliases` 列出这种文件的两种写法，`not_moved` 列出因为目标位置已经有东西而没挪走的文件（#880）。要还原的已跟踪文件现在是个文件夹（#870），或它的某一级上级目录不再是真目录（变成了文件、符号链接或 junction，#895）时，`--apply` 整个拒绝、什么都不改：回执点名是哪个路径；把它挪到仓库外（链接只删链接本身）再执行一次。要挪走的新文件，上级目录也同样检查，不会从链接后面挪走东西（#900）。只检查 `--apply` 会还原或挪走的路径：git 看不出变化的路径不在范围内。不要对同一个运行同时执行两次 `ccx undo --apply`：两次会选同一个文件夹放复制品。
- `--worktree` 让一块活在自己的分支上做：合并之前，你的分支一点不动。
- 自主度，按项目设（`ccx autonomy set`；管的是项目派活，即 `ccx run --project` / `--autonomy`，普通 `ccx run` 不经过它）：**L0** 只给建议；**L1**（默认）只读的活自己派，可能改文件的先停下；**L2** 也改文件，
  打开 `--auto-merge on` 时还可以在本机合并一个小的、check 通过、审查通过的 worktree 分支，但永远不合进 `main` / `master` / 发布分支，也不推送。
- `ccx ui` 上每个会改东西的按钮，先显示完整的 `ccx` 命令，再点一次才运行。

<a id="switching-leads"></a>
## 换主导

前一半是 Claude Code 做的，后面想交给 Codex（或反过来）？在 `ccx ui` 的项目页点“交给 Codex 继续”/
“交给 Claude 继续”，再点一次确认，就会为这个项目运行 `ccx handoff`：把做完了什么、定了什么、下一步写进项目（当前主导的
对话文件在的话就从它整理）。Claude Code、Codex 在那里
新开对话会自动看到，说一句“接着做”就行（别的工具要贴一行话，页面会给）。任务时间线会显示每段时间由谁主导。

<a id="more-demos"></a>
## 更多可以先试的演示

**验收能证明多少。** ccx 自己重跑你的验收（Windows 上验收里的裸程序名仍可能指到子 agent 留在任务目录里的同名未跟踪或被改过的文件，收据会标出，
见[威胁模型](threat-model.zh.md)），另一家的模型读改动，一本账记两家的用量（金额是 API 等价估算，订阅实际消耗额度）。只用 Python 标准库。

<!-- 演示占位：真实事件的 60 秒录屏是 #553，还没做。在那之前保留下面的动画，并标明是替身 CLI、编的花费。 -->
<p align="center"><img alt="15 秒演示动画：ccx route 选出 Codex gpt-6-luna low；ccx run 把活从 Claude Code 交给 Codex，一次做完；收据写着 ccx 自己重跑的验收（通过）、另一家的审查（通过）和花费；ccx ui 在页面上显示同一张收据（替身 CLI，花费是编的，不是真实录屏）" src="assets/demo.svg" width="100%"></p>

**先试一次交接，不用安装**（实验功能）。准备好可信源码和 Python 3.11 以上版本，在源码目录运行
`python -I -S -B scripts/demo/mcp_handoff.py`。Windows 也可双击 `scripts/demo/try-handoff.cmd`。
两个脚本客户端用 MCP 传一个问题。看发起端关掉再回来，能否用同一个编号找回回复。
全程无需登录或调用模型。[接入方法和限制](mcp-handoff.zh.md)。

**再试两份改动各自通过、合在一起出错。** 备好 Git 和 Python 3.11 或更新版本，运行
`python -I -S -B scripts/demo/joint_check.py`。Windows 也可双击 `scripts/demo/try-joint-check.cmd`。
两个助手由脚本扮演。看 ccx 在临时商店项目里保留币种改动，只退回标错的价格，改对后再验收。

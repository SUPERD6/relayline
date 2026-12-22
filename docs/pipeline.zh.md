# 一句话流水线（`ccx way --preset`）

[English](pipeline.md) · 中文 · 回到[文档索引](README.zh.md)

**实验性，效果未知。** 没有任何实测数据说明流水线比一个助手自己做、再加一次审查更容易做对，或者更省钱。唯一一次类似分工的
对比（2026-10-25，ccx 0.4.0，规格写清楚的中等任务）花了一个便宜模型单独做的 38.7 倍，做对 14/14 对 12/14，差别不显著。
预设本身只在测试里用假命令行跑过，没用真实助手跑过。大多数活用 `ccx run --review on` 更省。

## 它是什么

你先写一次每道工序由谁做，之后一句话就能跑完：**方案**（plan）、**实现**（build）、**审查**（review，有问题时在实现那次的
会话里修一轮）、**文档**（docs，只许改文档）。每段钉死一个 `agent:model:effort`：中途不换型号，也不兜底换人。某段没通过，
整条流水线就停下，回执写明停在哪、为什么、改了什么、花了多少、怎么接着跑或撤回。所有步骤都在你运行命令的文件夹里做，
这个文件夹必须是 git 仓库。

开始前：阵容里写到的每个助手都要在这台机器上装好并登录（`claude`、`codex`、`gemini` 等命令行）。`ccx way --dry-run`
会说哪些没找到登录记录。

## 配一份自己的阵容

下面会用到几个词：

- **hub**：ccx 存记录和你的设置的文件夹，默认是 `~/.ccx-hub`，`CCX_HUB` 或 `ccx init --hub` 可以改。
- **lead（主控）**：你正在对话、由它启动流水线的那个助手（Claude Code、Codex 等）。
- **档位表**：ccx 设置里的 `[tiers]` 表，写着每个助手做每种大小的活用哪个型号、哪个强度。
- **`[roles]`**：同一份设置里可选的一张表，写某类活由谁做，比如 `build = "codex:gpt-6.1-sol:medium"`
  （`ccx roles set build ...` 会写它）。
- **effort（强度）**：模型想得多深：`low`、`medium`、`high`、`xhigh`、`max`（各家命令行认的不完全一样），
  或者 `auto` / `default`，交给档位表或命令行自己定。

在 `<hub>/ccx/tiers.toml` 里加一个预设（和内置预设同名的会替换掉内置的）。段的顺序只能是 plan、build、review、docs；
build 必须有，其他可以省。每段有这些字段：

- `kind`：`plan`、`build`、`review` 或 `docs`；
- `use`：`agent:model:effort`，或几个这样的写法组成的列表（取第一个现在能开跑的）。不写时，用 `[roles]` 里同名的角色；
  也没有的话，build 交给和主控不同的一家，其余交给主控自己那家；
- `note`：加到这一段简报里的一句话；
- `paths`（只有 docs 段有）：它能改的文件，从仓库根目录写起（默认 `*.md`、`*.rst`、`*.adoc`）。

内置的 `code`（方案、实现、审查）和 `full`（再加文档）就是按上面的默认办法、照主控来选人。在普通终端里 ccx 不知道谁是
主控：要用它们得加 `--from claude`（或 `--from codex` 等）。像下面这样每段都写了 `use` 的阵容不用加 `--from`。

配了自己的阵容后，会话开始时 ccx 会把阵容名和该跑的命令告诉助手（一行，约 125–135 token；内置的和写坏的不提），所以说一句「照我的阵容做」就够了。

例 1，Claude 和 Codex 都装了：

```toml
[presets.mine]
stages = [
  { kind = "plan",   use = "claude:opus:high" },
  { kind = "build",  use = "codex:gpt-6.1-sol:medium" },
  { kind = "review", use = "claude:sonnet:medium" },
  { kind = "docs",   use = "claude:haiku:low", paths = ["*.md", "docs/**"] },
]
```

例 2，没有 Claude：用 Codex 跑 GPT 来写，Gemini CLI 来审和写文档。**Gemini 从没在真实机器上跟 ccx 跑过**（测试里只有
它的假命令行）；`ccx way --dry-run` 也会这样提示。

```toml
[presets.gpt-gemini]
stages = [
  { kind = "plan",   use = "codex:gpt-6.1-sol:high" },
  { kind = "build",  use = "codex:gpt-6.1-sol:medium" },
  { kind = "review", use = "gemini:pro" },
  { kind = "docs",   use = "gemini:flash" },
]
```

型号名写你的命令行认的；`gemini:pro` 没写强度，等于强度 `auto`。

## 先预览

```sh
ccx way --preset mine --dry-run "change x to 2"
ccx way --preset gpt-gemini --dry-run "change x to 2"
```

预览不花钱：列出每段谁做、这个选择从哪来、同样的型号以前在这台机器上花过多少（不够就写 unknown），以及为什么开不了
（助手没装或没登录、型号不在 `security.allowed_models` 里、不是 git 仓库）。

## 设花费上限

**默认没有上限。** 只管这一条流水线，开跑时加 `--max-usd`（0 = 不设上限）；想给所有流水线一个默认值，设 `[run] max_usd`；
两个都有时以 `--max-usd` 为准：

```sh
ccx way --preset mine --yes --max-usd 2 "change x to 2"
ccx config set run.max_usd 2
```

它是整条流水线的上限，按 API 等价美元算，每段开始前看一次，段内每一步之间也看，每段的 agent 干活途中（审查段也算）
每 5 秒再看一次：到顶就停，它改过的文件留着，`ccx resume w-...` 在原会话里接着做。只在结束时报用量的 CLI（Gemini CLI）
会跑到结束或时间上限，总数可能超出这一段。不知道价格的尝试
记为「未知」，不记 $0，上限也拦不住这部分。上限只能是 0 或一个正常的金额：负数、`nan`、`inf` 在任何东西开跑前就被拒绝。
不加 `--yes` 时，`--dry-run` 和「等你同意」的预览都会写出这次的上限和它的来源（`--max-usd on ccx way` 或 `[run] max_usd`）。
上限连同来源一起跟着流水线存下：续跑时沿用，并把已经花的算进去。因到顶停下的，要给一个更高的上限才能接着跑：

```sh
ccx resume w-<id> --max-usd 5
```

## 真跑

`--yes` 表示你同意这笔花费（有上面设的上限；`--max-usd` 和 `[run] max_usd` 都没设时就没有上限）：

```sh
ccx way --preset mine --yes --check "<your test command>" "change x to 2"
ccx way --preset gpt-gemini --yes --check "<your test command>" "change x to 2"
```

`--check` 由实现段跑一次，ccx 在它之后再跑一次，docs 段之后还会再跑一次。回答里有流水线的编号（`w-...`）、每段一行（谁做、
实际跑的型号、结果、花费）和总花费。

## 停下，以后再接着跑

```sh
ccx stop w-<id>
ccx resume w-<id>
```

`ccx stop w-<id>` 请求停止当前阶段，后面的阶段不再启动。无法确认进程已退出时，命令返回
`status: stop_unknown`（退出码 2）。续跑前，先按 `hint` 的提示查看进程。
`ccx resume w-<id>` 会跳过已通过的阶段，避免重复花费。中断的阶段沿用原会话继续。
按过 Ctrl+C、关了窗口、进程被杀之后也能接着跑。接着跑之前，它先看中间变了什么，
碰到下面这些就列出来，什么都不跑（$0）：

- 文件、HEAD 或分支和流水线离开时不一样，或者比对不了（你自己提交了也算，会说明是提交）；
- 还没开始的段现在会换别的助手或型号来做；
- 上一段因为机器的问题停下（kind `env`）：修好了再接着跑；
- docs 段检查要比对的快照没了，「只改文档」查不了。

看过之后：

```sh
ccx resume w-<id> --yes
```

给过 `--check` 的，先在现在的文件夹上跑一次检查，没过就不往下跑。因额度用完停下的段，会写出额度什么时候恢复；ccx 不自动
等，也不换别人来做。因为结论结束的（修一轮后审查仍有问题、方案没有步骤）不续跑：再跑也是同样结果。同一条流水线同一时间只
有一个 ccx 在跑（系统文件锁）。文件系统不支持加锁时，不加锁照常跑并写明（`lock_note`），这时 `ccx stop` 会说没法
确认它还在不在跑。最后一段刚跑完时按停，会说它已经自己跑完了、结局是什么，什么也没停。

停下时你改了文件、再用 `--yes` 续跑的话，接着做的那一段既不会因为这些文件被判失败，也不会把它们算成自己做的。ccx
会记下一段每次运行的起止：运行开始时文件夹是什么样、结束时是什么样（流水线 `pipeline.json` 里的 `progress.spans`）。
运行期间改的算这一段的，两次运行之间改的算你的。没开起来的运行（开跑前就被拒绝）不算一次运行。最后一次运行什么也没再改时，
只要这一段在各次运行里改过、且现在和它第一次开始时相比仍有不同的文件，就算通过（`this_run: changed nothing more`，这些文件
列在 `stage_changed`）；那次运行自己的记录照旧写它实际做了什么（`no_changes`）。它改过、又被你改回去的不算。你改的文件列在
`hand_edits` 里，审查会被告知这些是你改的；只有你改过的文件不放进给审查的 diff，两边都改过的留在里面并标出。只有确实开跑了、
而 ccx 没能看到它结束的运行（ccx 自己被强行关掉），改的文件才可能记为 `unclear`（分不清是它改的还是你改的）：那次运行自己的
记录写了结束时 git 跟踪的文件是什么样的，就按记录算，只有那时还没被跟踪的文件仍算分不清。只有分不清的文件时，流水线会往下走，
回执里会让你看一眼（`look_at`）；自己的和分不清的都没有，不管你改了什么，照旧失败。这一段改过、你也改过、且现在仍和起点不同的
文件，会有一条 `undo_note`：`ccx undo` 不会动这种文件，并在预览里说明，这一段在里面改的部分要你自己撤回。回执每张清单最多列
20 个文件（每个名字最多 120 字符），其余只写数量；完整清单在 `pipeline.json`（`progress.parts`）。

## 文档段看不到的

只有前面每段都通过了才开始，只能改 `paths` 允许的文件。ccx 比对它前后整个工作树，改了别的文件就停下并列出文件名。
看不到：`.gitignore` 掉的文件、`.ccx/` 和 `.git/`、仓库外面的东西、子模块里没提交的改动、在这一段里改了又改回去的文件。
它跑的时候你自己改的文件也算它改的：它跑的时候别动这个文件夹。

为了比对，ccx 在每段开始和结束时给工作树拍一次快照（每个文件的路径、权限和内容哈希），存在 hub 里流水线自己的目录，
不在你的仓库里留东西，流水线结束后删掉。文件很多的项目（几万个）每次快照要几十秒。量过一次，2026-12-16：Windows 11、
本地 NTFS 盘、一个新仓库里 3 万个还没提交过的小文件（每个文件的内容都要算哈希），拍一次快照 37 秒，写下的清单 2.2 MB，
写入 0.11 秒，比对两份 0.02 秒。

## 撤回

回执按要执行的顺序列出 `ccx undo` 命令（先文档段的运行，再实现那一串）。先看再执行：

```sh
ccx undo <run id>
ccx undo <run id> --apply
```

新建的文件会挪到一边，不会删掉。提交不会被撤回。只撤文档段的运行，实现段的改动会保留。

## 还不知道的

预设在正确率和花费上是否比「一个助手 + 一次审查」好：没有数据。跑到一半被断的段续跑时收到的那段话，只在假命令行上
验证过。各部分的细节：[features](features.zh.md) 里 `ccx way --preset` 的几条；全部选项：[advanced](advanced.zh.md)。

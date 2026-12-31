# 把一块换成官方的，再换回来

[English](swap-official-review.md) · 中文

**实验功能。** 官方工具在某一块做得比 ccx 好时，应该能直接换上去用，不用等 ccx 出新版。这一页拿“审查”这一块走一遍：先把 ccx 的审查交给
Codex 自己的审查命令 `codex exec review`，再换回来。`ccx/` 下的文件一个都不改，走的是接别家 AI 的那个口子：[智能体模块](agent-modules.zh.md)。

## 换上去

1. 把 [plugin.json](swap-official-review/plugin.json) 放进 `<hub>/modules/officialreview/`（`ccx doctor` 会说 hub 在哪）。
2. [official_review.py](swap-official-review/official_review.py) 放哪都行，把 `CCX_OFFICIALREVIEW_BIN` 设成它的完整路径。
   `codex` 从 PATH 里找；要用另一个，设 `OFFICIAL_CODEX`。
3. 打开它，看一眼打印出来的说明，再点名用：

```sh
ccx config set modules.on "officialreview"        # 写的是整份名单：原来有的也要写上，用 ";" 隔开
ccx run "任务" --to claude --worktree --reviewer officialreview:gpt-6.3-astra:high
```

型号只能选 `plugin.json` 里列出的（`args` 里的 `"--offer"`）。打开时会印一句“照说明书写的，从没跑过”：
[智能体模块](agent-modules.zh.md)要求走完一串步骤才能写得更好，这里没有全走（试到哪一步见本页最后）。登录用 `codex login`：只放在环境变量里的密钥[不会交给模块](agent-modules.zh.md)。

仓库自带 Codex 设置时，活会先做完，这次审查记作 `not-run`，并印出一行 `ccx held` 让你敲；敲过以后，
后面的审查才会做。

## 换回来

```sh
ccx config set modules.on ""                      # 或者写去掉它以后的名单
```

点名别的审查者，或者不点名。设置和换之前一样。它审过的记录还能看。

## 换上以后有什么不同

| | ccx 自己的审查 | 官方的 |
|---|---|---|
| 告诉它什么 | 任务、这次的改动、检查结果 | “审这里没提交的改动”，用 Codex 自己的提示词 |
| 可能漏什么 | | 任务要的、改动里却没做的：它看不到任务 |
| 看哪些改动 | 这一次的改动 | 文件夹里所有没提交的，所以要用 `--worktree` 或干净的文件夹。改动中途被提交了一部分，或那些文件开工前就改过，就算没有结论 |
| 名字像放密钥的文件 | ccx 只说它改了，不给内容，还叫审查者别打开 | Codex 没有这句叮嘱，里面的内容可能会发给它的模型。改动碰到这种文件时别用它 |
| 什么会拦下改动 | `[must]` | Codex 的 P0 和 P1、没写轻重的问题，以及 Codex 判“不对”的任何改动；其余的 P2、P3 只当备注。打开了 `[review] must_needs_repro` 时，它找到的问题也会变成备注，因为它不写 `repro:` |
| 改动长过简报（`[review] max_diff_chars`，或一个新文件超过 4000 个字符） | 审查者自己打开没显示的部分，并说明看过 | Codex 不说它打开过哪些文件，所以它的通过会标成 `not all seen`，不算明确通过；它找到的问题照样算 |

结论从 Codex 自己存的审查记录里读，因为它打印的文字没说改动对不对。没有记录、没额度、出错，都算没有结论，绝不当成通过。Codex
写的活由它来审，算同一家审的。有结论时会报用了多少，没有结论时报不出来。

## 试到哪一步

2026-12-31，Linux，Codex 0.180.0，背后是假模型：ccx 真的启动了官方程序，点名的型号和强度都传到了；它判“对”的改动回来是 `pass`，
判“不对”的回来是 `issues`。还没用过账号和真模型，也没在 Windows、macOS 上试过，所以这里说不了两种审查哪个找得更多。
`tests/test_swap_official_review.py` 用假的 Codex 把“换之前、换上、换回来”走了一遍。

这次演练看出来的：审查这一块可以从外面换。不会说 ACP 的工具，中间要加一个小程序，这里约 210 行。

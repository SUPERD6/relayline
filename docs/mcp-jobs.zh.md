# 通过 MCP 把活派给别的 AI

[English](mcp-jobs.md) · 中文 · 实验功能，不带 `--jobs` 接入就是关着的

你正在用的 AI（Claude Code、Codex、Antigravity 或任何 MCP 客户端）可以用这四个工具把一件活交给另一家、跟进它，再请第三家来审。
它们只是 `ccx run`、`ccx resume`、`ccx show`、`ccx stop` 外面薄薄的一层：选谁做、验收、审查、花费上限和记录都是同一套，
派出去的活在 `ccx ui` 里也看得到。

| 工具 | 做什么 |
|---|---|
| `ccx_run` | 开一件活，马上返回编号，并说明由谁做、为什么选这家、这个模型和这个思考强度。`to`、`reviewer` 可以自己点名，`after` 接着一件做完的活往下做（同一家、读写方式不变就沿用原来的会话，换一家就给它一份小结），`plan_only` 只说打算、不开工 |
| `ccx_show` | 给编号：状态、小结、改了哪些文件、验收、审查、花费；`wait` 等它做完；`part` 单独看完整的审查、改动、验收输出或回答。不给编号：没收尾的活和留给你的话 |
| `ccx_decide` | 记下这个 AI 的看法（接受或不接受），或叫停它自己开的活 |
| `ccx_note` | 给另一个 AI 留一句话 |

## 接入

在可信的源码目录里运行，`../private-state` 要放在项目外面：

```sh
python -I -S -B ccx/mcp_handoff.py init --project ./sample-project --state ../private-state --room work --members claude codex
python -I -S -B ccx/mcp_handoff.py config --state ../private-state --room work --actor claude --jobs write --check "tests=python -m pytest -q"
```

`config` 只打印给那个客户端用的配置，不改你的设置。每个客户端各用一份。`--actor` 是接入的那个 AI 在 ccx 里的名字。

| 选项 | 意思 |
|---|---|
| `--jobs look` | 只能看活、留话，不提供 `ccx_run` 和 `ccx_decide` |
| `--jobs read` | 还能开不改文件的活 |
| `--jobs write` | 还能开改文件的活 |
| `--check 名字=命令` | 派活时可以点名的验收命令，可写多次。AI 只能选名字 |
| `--max-usd 2` | 一件活最多花多少 |
| `--wait-limit 50` | 一次 `ccx_show` 最多等几秒。客户端自己也有工具超时（多为 60 秒），要加长就两边一起加 |
| `--rules-ok` | 你看过这个项目自己的审批规则，允许这个接入派活 |

## 它不让 AI 做的事

- 替你批准、用 `--force`、关掉审查、自己写一条命令当验收；
- 在一件活里面再派活。ccx 先看自己设的环境变量；有的程序不往下传，所以还看进程是谁启动的；看不清就不派。
  这能拦住照着工具用的 AI，拦不住存心绕过的程序：能跑命令的子 AI 要靠它自己的沙箱管；
- 看到或叫停别的项目的活，叫停不是它自己开的活；
- 同时开四件以上。第二件要改文件的活会在项目的另一份副本（git worktree）里做，回答里的 `own_copy` 写明在哪；不会自动合并。
  项目没有 git 提交，或者它要在那个文件夹里接着做，就让它等。

登记在 ccx 项目目录里的项目照它自己的级别来：默认 L1，会改文件的活先回答 `needs the person`，等你运行
`ccx autonomy set L2 --project 名字`。接着做一件旧活也一样。
`plan_only` 这时仍会说打算交给谁，AI 可以先告诉你再由你定。很小的活可能回答 `not started`，理由是自己做更划算。

在这里说的接受或不接受只是一个看法，会跟活一起显示，不算人的结论。

## 接着它要花多少

四个工具的说明约 3300 个字符，一次普通回答 200 到 600 个。结果只发一遍，是文字。等一件活每 `--wait-limit` 秒才用一次调用。

## 测到什么程度

用假的 AI 程序走真实的标准输入输出测过：完整的一件活、同一个请求发两遍、一边等一边叫停、取消、客户端中途退出、ccx 进程死掉、同一家和换一家接着做、
两件同时改文件的活，以及上面那些拒绝。还没用真模型或桌面客户端试过。各家客户端对长时间等待怎么处理，还不知道。

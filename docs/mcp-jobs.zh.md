# 通过 MCP 把活派给别的 AI

[English](mcp-jobs.md) · 中文 · 实验功能，不带 `--jobs` 接入就是关着的

你正在用的 AI（Claude Code、Codex、Antigravity 或任何 MCP 客户端）可以用这四个工具把一件活交给另一家、跟进它，再请第三家来审。
它们只是 `ccx run`、`ccx resume`、`ccx show`、`ccx stop` 外面薄薄的一层：选谁做、验收、审查、花费上限和记录都是同一套，
派出去的活在 `ccx ui` 里也看得到。

| 工具 | 做什么 |
|---|---|
| `ccx_run` | 开一件活，马上返回编号，并说明由谁做、为什么选这家、这个模型和这个思考强度。`to`、`reviewer` 可以自己点名，`after` 接着一件做完的活往下做（同一家、读写方式不变就沿用原来的会话，换一家就给它一份小结），`plan_only` 只说打算、不开工 |
| `ccx_show` | 给编号：状态、小结、改了哪些文件、验收、审查、花费；`wait` 等它做完；`part` 单独看完整的审查、改动、验收输出或回答。不给编号：没收尾的活和留给你的话；再加 `part: agents`：现在哪几家 AI 能接活（同 `ccx agents --now`，不调模型） |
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
| `--wait-limit 50` | 一次 `ccx_show` 最多等几秒。客户端自己也有工具超时。Claude Code 是 30 分钟没有回应才断（[官方文档](https://code.claude.com/docs/en/mcp)，2026-12-22 查），应当可以写 600，少问几次（没实测）；Codex [官方文档](https://developers.openai.com/codex/mcp)写默认 60 秒（`tool_timeout_sec`），Antigravity [官方文档](https://antigravity.google/docs/mcp)写默认 180 秒（`timeoutSeconds`），50 两家都够 |
| `--rules-ok` | 只有你能加，意思见下面 |

### 加上 `--rules-ok` 代表什么

有的项目在自己的规则文件里写着「改之前要主人批准」这类话。不加这个选项，在这种项目里派的每件活都会回答
`needs the person`，并把那句话引出来。加上它，等于你对这一个接入说一次：这个项目的规则我看过了，从这里派的活不用
每次再拿这些规则来问我。别的都不放松：项目的级别、花费上限、验收和审查照旧；接着做里面套着的别的项目的旧活时，仍要另问那个项目。
想收回，就从客户端的配置里删掉这个选项，再重开客户端。

有三处要知道。一，ccx 是按关键词找这类话的（审批、批准、授权、同意后、冻结、签字和对应的英文），而且只看登记过的项目
（`ccx projects scan`）：写成「先问我」，或项目没登记，这里都拦不住。二，新派的活只查接入的这个项目：ccx 从任务里看不出它会去改里面另一个项目的
文件，那个项目请单独接入。三，这四个工具都加不了这个选项，但能改你客户端配置
的 AI 有可能改到，别让它碰那个文件。

## 它不让 AI 做的事

- 替你批准、用 `--force`、关掉审查、自己写一条命令当验收；
- 在一件活里面再派活。ccx 先看自己设的环境变量；有的程序不往下传，所以还看进程是谁启动的；看不清就不派。
  这能拦住照着工具用的 AI，拦不住存心绕过的程序：能跑命令的子 AI 要靠它自己的沙箱管；
- 看到或叫停别的项目的活，叫停不是它自己开的活；
- 同时开四件以上。第二件要改文件的活会在项目的另一份副本（git worktree）里做，回答里的 `own_copy` 写明在哪；只有你给项目设了 L2 并打开 `auto_merge` 才会自动合并。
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

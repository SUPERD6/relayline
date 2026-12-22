# 通过 MCP 把活派给别的 AI

[English](mcp-jobs.md) · 中文 · 实验功能，不带 `--jobs` 接入就是关着的

你正在用的 AI（Claude Code、Codex、Antigravity 或任何 MCP 客户端）可以用这四个工具把一件活交给另一家、跟进它，再请第三家来审。
它们只是 `ccx run`、`ccx resume`、`ccx show`、`ccx stop` 外面薄薄的一层：选谁做、验收、审查、花费上限和记录都是同一套，
派出去的活在 `ccx ui` 里也看得到。

| 工具 | 做什么 |
|---|---|
| `ccx_run` | 开一件活，马上返回编号，并说明由谁做、为什么选这家、这个模型和这个思考强度。`to`、`reviewer` 可以自己点名，`after` 接着一件做完的活往下做（同一家、读写方式不变就沿用原来的会话，换一家就给它一份小结），`plan_only` 只说打算、不开工 |
| `ccx_show` | 给编号：状态、小结、改了哪些文件、验收、审查、花费；`wait` 等它做完；`part` 单独看完整的审查、改动、验收输出或回答。不给编号：没收尾的活和留给你的话；加 `since`：只说新变化；加 `part: agents`：现在哪几家 AI 能接活（同 `ccx agents --now`，不调模型） |
| `ccx_decide` | 记下这个 AI 的看法（接受或不接受），或叫停它自己开的活 |
| `ccx_note` | 给另一个 AI 留一句话 |

## 接入

在可信的源码目录里运行，`../private-state` 要放在项目外面：

```sh
python -I -S -B ccx/mcp_handoff.py init --project ./sample-project --state ../private-state --room work --members claude codex
python -I -S -B ccx/mcp_handoff.py config --state ../private-state --room work --actor claude --jobs write --check "tests=python -m pytest -q"
```

`config` 只打印给那个客户端用的配置，不改你的设置。每个客户端各用一份。`--actor` 是接入的那个 AI 在 ccx 里的名字，或者[你自己的程序](#接入你自己的程序)。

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

## 一件活有哪几种状态

`ccx_run`、`ccx_show` 和 `ccx_decide` 的叫停，回答里的 `state` 只会是下面这些词。以后可能加词，已有的词不改意思，程序可以照着判断。
（`plan_only` 回答 `plan`，那时还没有活。）

| 状态 | 意思 |
|---|---|
| `running` | 在做，或者已经要求叫停、还没停下（`stop` 会写明） |
| `needs the person` | 没开工：项目的规则或级别要问你。`why`、`rules` 是原因，`decide` 是要你定的问题，`only_the_person` 是只有你本人能做的那一步 |
| `done` | 做完了，验收和审查都没查出问题。有没有验收、有没有审，看 `check` 和 `review` |
| `partial` | 干活的 AI 说只做了一部分 |
| `blocked` | 干活的 AI 说做不下去；原因看 `questions` 和 `summary` |
| `failed` | 结束了，但没有能用的结果；原因看 `problem` |
| `check failed` | 验收没过 |
| `review found problems` | 审查找出问题，而且没改掉；看 `findings` |
| `stopped` | 按要求停了，开工前就撤回了，或者花到上限停下了（`cap_reached` 写明哪一步没做） |
| `interrupted` | 做到一半，它的 ccx 进程没了 |
| `not started` | 什么都没跑，原因看 `why`；同样的请求可以再发一次 |

要你定的活从那时起就有编号：`ccx_show` 的清单里看得到；`ccx_show` 带 `wait`，等到没有东西拦着就会返回；同样的请求再发一次，就用这个
编号开工；`ccx_decide` 用 `stop` 可以撤回。它不会自己开工，`ccx now` 和网页现在也还不显示它，要靠派活的 AI 告诉你。

`request_id` 是派活方自己取的编号。同样的请求带同一个 `request_id` 再发，得到的还是原来那件（回答里有 `repeated`），超时或重启以后也一样；
只想问这个编号后来怎样了，用 `ccx_show` 带 `request_id`，不用再发一遍任务。只有什么都没跑成的活，或者刚开工就被你取消的，再发才会重新开工。
要是同一个文件夹里正好有另一件活在做同样的任务，就不会再开工，回答里的 `same_as` 写着是哪一件，用 `ccx_show` 等它就行。

## 跟进度

活在做的时候，`ccx_show` 的 `step` 用一句话说现在在干什么（例如「codex is doing the task; last seen: ran pytest -q」「claude is reviewing the change」）。
这句话是从记录里拼出来的，不问任何 AI；AI 的输出里看不出最近做了什么时，就不写后半句。`usd_so_far` 是已经结束的步骤花了多少（ccx 估算），`usd_cap` 是花费上限。
一步要结束了才知道花了多少，所以第一步还在做时没有 `usd_so_far`。
`steps_without_price` 是不知道花了多少的步骤有几个，它们没算进总数。
换了一家 AI 接着做时，`moved` 写从谁换到谁；没人能接手时，`not_moved` 写为什么。

想一次跟住所有的活，就问「有什么新变化」：不给编号的 `ccx_show` 回答里有 `upto`，下次把它当 `since` 发回来，只会得到这之后状态变了的活
（`jobs`，先发生的在前，只限这个项目；用 `ccx run` 开的也算，可能晚 20 秒才出现）和留给你的新的话（`notes`）。带 `wait` 就一直等到有变化才返回。没有变化时只有很短的一句回答。
有 `more` 就表示还没说完，用新的 `upto` 马上再问一次。回答丢了，用旧的 `upto` 再问就行。ccx 不会主动去叫你的程序。

状态是有人来看的时候才记下的，所以两次查看之间一闪而过的状态不会说，只说现在是什么。
等你拍板的活列出并跟三天。「已经没有东西拦着」要等派活的那个 AI 来看时才记下，因为这取决于它是怎么接入的；只说一次。

## 接入你自己的程序

不属于 ccx 那几家 AI 工具的程序，比如家里的助手，接法一样，用它自己的名字（小写字母、数字、`-`、`_`；`user`、`ccx`、`ccx-review`、`unknown` 已有别的意思，不能用）：
写进 `--members` 和 `--actor`。它派的每件活，记录里都有 `asked_by` 写着这个名字；只列 AI 工具的页面上，这些活算作你派的。

对这些活、它们的审查和接着往下做的活，ccx 不加你的共享笔记，也不加「用户背景索引」的位置，记录里写 `shared_notes: left out`。
其余和别的活一样：项目自己的文件读得到；AI 工具有自己的全局说明文件的话，照样会读；任务原文留在本机的运行记录里；
另一家来审时看得到任务和改动。所以不该给出去的内容，那个程序要自己先从任务里去掉。返回的内容是别的 AI 写的，当资料看，不要当指令。

### 先不花钱试一遍

一条命令就能提供同样的四个工具，后面换成 ccx 自带的两个假 AI，名字还叫 `codex` 和 `claude`：

```sh
python -I -S -B ccx/mcp_handoff.py practice --folder ../ccx-practice --actor home-brain
```

把它当作 MCP 服务的启动命令交给你的程序。除了这两个 AI，其余都是真的 ccx：编号、状态、验收、审查、叫停、新变化。它只在你指定的文件夹里做事
（新的、空的，或者以前练习用过的那个），里面有一个自己的小项目；不登录、不用密钥、不联网，不碰你自己的 ccx 和 git 设置；其他几家 AI 工具一律当作没装。练完把文件夹删掉就行。
任务要写成一句话，太短的会和真的 ccx 一样回答「自己做更划算」；想要什么结果接在后面写，
例如 `{"task": "Add a file. practice: issues", "to": "codex", "mode": "write"}`：

| 任务后面接着写 | 假 AI 怎么做 |
|---|---|
| 不用特别写 | 写一个小文件，结果是 `done` |
| `practice: slow 30` | 做 30 秒，用来试跟进度、等待和叫停（不写数字是 20 秒） |
| `practice: partial`、`practice: blocked`、`practice: failed` | 以这个状态结束 |
| `practice: issues` | 审查找出一个问题，改掉以后第二次审查通过 |
| `practice: issues-stay` | 审查一直说有问题：`review found problems` |
| `practice: no-quota` | `codex` 没额度了，换 `claude` 接着做（`moved`） |

可以点名的验收有两个：`passes` 一定过，`fails` 一定不过。加 `--ask`，会改文件的活先回答 `needs the person`；再用同一条命令加 `--agree` 运行一次，
就等于你本人同意了。同意以后这个文件夹里就不再问；想再试一次被问，换个新文件夹。显示的花费是编的。它能看出你的程序会不会处理这些回答，看不出真 AI 的活做得好不好。

## 它不让 AI 做的事

- 替你批准、用 `--force`、关掉审查、自己写一条命令当验收；
- 在一件活里面再派活。ccx 先看自己设的环境变量；有的程序不往下传，所以还看进程是谁启动的；看不清，或者有件可能还在做的活读不出记录，就不派
  （后一种等到读得出来，或那件活的文件夹 10 分钟没有新写的东西，就又能派）。
  这能拦住照着工具用的 AI，拦不住存心绕过的程序：能跑命令的子 AI 要靠它自己的沙箱管；
- 看到或叫停别的项目的活，叫停不是它自己开的活；
- 同时开四件以上。第二件要改文件的活会在项目的另一份副本（git worktree）里做，回答里的 `own_copy` 写明在哪；只有你给项目设了 L2 并打开 `auto_merge` 才会自动合并。
  项目没有 git 提交，或者它要在那个文件夹里接着做，就让它等。

登记在 ccx 项目目录里的项目照它自己的级别来：默认 L1，会改文件的活先回答 `needs the person`，等你运行
`ccx autonomy set L2 --project 名字`。接着做一件旧活也一样。
`plan_only` 这时仍会说打算交给谁，AI 可以先告诉你再由你定。很小的活可能回答 `not started`，理由是自己做更划算。

在这里说的接受或不接受只是一个看法，会跟活一起显示，不算人的结论。

## 接着它要花多少

四个工具的说明约 3600 个字符，一次普通回答 200 到 600 个。结果只发一遍，是文字。每等 `--wait-limit` 秒才用一次调用，用 `since` 一次就能等所有的活。

## 测到什么程度

用假的 AI 程序走真实的标准输入输出测过：完整的一件活、同一个请求发两遍、一边等一边叫停、取消、客户端中途退出、ccx 进程死掉、同一家和换一家接着做、
两件同时改文件的活，以及上面那些拒绝。还没用真模型或桌面客户端试过。各家客户端对长时间等待怎么处理，还不知道。

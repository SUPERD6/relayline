# 通过 MCP 把活派给别的 AI

[English](mcp-jobs.md) · 中文 · 实验功能，接入之前是关着的；不带 `--jobs` 接入，只能看和留话

你正在用的 AI（Claude Code、Codex、Antigravity 或任何 MCP 客户端）可以用这四个工具把一件活交给另一家、跟进它，再请第三家来审。
它们只是 `ccx run`、`ccx resume`、`ccx show`、`ccx stop` 外面薄薄的一层：选谁做、验收、审查、花费上限和记录都是同一套，
派出去的活在 `ccx ui` 里也看得到。

| 工具 | 做什么 |
|---|---|
| `ccx_run` | 开一件活，马上返回编号，并说明由谁做、为什么选这家、这个模型和这个思考强度。`to`、`reviewer` 可以自己点名（`to` 说的是谁先做：它额度用完、没登录或中途断了，别家可以接着做，[规则同 `ccx run`](features.zh.md#配额感知)。`only_to: true` 就不换：人说了「只用它」「只准 Codex 做」时才加；光是点名哪家、点名型号不算。点了名的型号还是可能升到同一家更强的：不要它升就用 `ccx run --no-escalate`，别家照样可以接；再加 `--no-fallback` 就是停下等（账号用不了那个型号时还是可能换，回答里会写是哪个型号做的）。`plan_only` 和开工的回答里会写出来，用 `after` 接着做也一直算数，想再放开就另开一件活），`after` 接着一件做完的活往下做（同一家、读写方式不变就沿用原来的会话，换一家就把任务和一份小结给它；始终算同一件活：前面做过的也在它的审查里），`plan_only` 只说打算、不开工 |
| `ccx_show` | 给编号：状态、小结、改了哪些文件、验收、审查、花费；`wait` 等它做完；`part` 单独看完整的审查、改动、验收输出或回答。不给编号：没收尾的活和留给你的话；加 `since`：只说新变化，新留言给全文（列表里太长的会截短，并写明用哪个 `since` 看全文）；加 `part: agents`：现在哪几家 AI 能接活（同 `ccx agents --now`，不调模型） |
| `ccx_decide` | 记下这个 AI 的看法（接受或不接受），或叫停它自己开的活 |
| `ccx_note` | 给另一个 AI 留一句话 |

## 接入

先[装好 ccx](install.zh.md)（要比 0.8.2 新的版本），然后在你的项目文件夹里：

```sh
ccx mcp add            # 只列出会改什么
ccx mcp add --apply    # 真的改，改完把每一份接入都启动一次，看能不能用
```

它找到这台电脑上的 Claude Code、Codex 和 Antigravity，用各家自己的 `mcp add` 命令把这个项目接上，再逐家告诉你 `works, 2 tools (ccx_note, ccx_show)`，或者哪里不对。
全程不调模型。接好以后在这个文件夹里开一个新对话，就能看到工具。

| 命令 | 做什么 |
|---|---|
| `ccx mcp add --jobs write --check "tests=python -m pytest -q" --apply` | 让 AI 也能派活。不写 `--jobs`，它只能看活、留话。想改已有的接入，换个选项再跑一次；没写到的选项保持原样 |
| `ccx mcp add --only codex --apply` | 只接这一家（`claude`、`codex`、`antigravity`） |
| `ccx mcp status` | 再查一遍这个项目的接入能不能用 |
| `ccx mcp remove --apply` | 拆掉。`ccx uninstall --apply` 会把所有项目的都拆掉 |
| `ccx mcp config cursor` | 打印给[别的软件](#别的软件)用的那一段，拿去贴 |

- **一次只管一个项目。** 换一个项目要再做一次。Claude Code 只在这个文件夹里显示这些工具。Codex 和 Antigravity 所有文件夹共用一份清单，
  所以在哪儿开对话都看得见，名字里带着项目名；不过它们仍然只能管这一个项目（你用 `--also` 开的活，接着做时还带着第二个文件夹）。
- **你自己在那个工具的设置文件里写过的同名条目**它不动，`add` 会告诉你。
- **你在 ccx 那一条里改过的**，比如关掉它、只许用几个工具，也不动；你写明 `--jobs` 才重写那一条。重写时 Codex 会丢掉那一条里面的注释，上面的注释留着。
- **等待。** Claude Code 一次最多等 10 分钟，另外两家 50 秒，因为它们的 `mcp add` 设不了更长的超时。想在那两家也等得久，用下面[手工接](#手工接)里的 `config`。

### 怎么叫它派活

用 `--jobs write` 接好后，在新对话里直接说就行：「让 Codex 改一下页面标题，让 Claude 审」。你正在聊的那个 AI 会去调 `ccx_run`。
在 Claude Code 和 Codex 里，[ccx 的技能](install.zh.md)也会带它去终端里用 `ccx run`，所以那两家不接这个也能派。不支持 MCP 的软件，只能用[命令行](features.zh.md)。

### 别的软件

凡是自己会启动 MCP 服务的软件，都能用上同样的工具。在项目文件夹里：

```sh
ccx mcp config cursor                 # 也可以是 vscode、gemini、qwen、opencode、claude-desktop，或者你自己起的名字
ccx mcp config opencode --jobs write --check "tests=python -m pytest -q"
```

它按那个软件认的样子打印一段配置，说明该放进哪个文件，并且已经启动过一次，看过能不能用。ccx 不往那个软件的设置里写任何东西，
所以 `ccx mcp remove` 也不知道有它：想撤，就从你贴的地方删掉。它只在自己的记录（`<hub>/ccx/mcp`）里记一笔：这个软件可以接到这个项目。选项和不写 `--jobs` 时的权限都和 `add` 一样。这一段里有这台电脑的文件夹，别提交进仓库。

| 软件 | 放哪里 | 试过没有 |
|---|---|---|
| OpenCode（`opencode`） | 项目里的 `opencode.json`（[它的说明](https://opencode.ai/docs/mcp-servers/)，那页写的是第 2 版的样子，ccx 打印的是给 1.x 用的） | 1.19.6：派出一件活并收回来，检查和审查都有 |
| Qwen Code（`qwen`） | 项目里的 `.qwen/settings.json`（[它的说明](https://qwenlm.github.io/qwen-code-docs/en/users/features/mcp/)） | 0.35.1：同上。它可能先要你批准这个服务（`qwen mcp approve 名字`） |
| Cursor（`cursor`） | 项目里的 `.cursor/mcp.json`（[它的说明](https://cursor.com/docs/context/mcp)） | 没试 |
| 带 GitHub Copilot 的 VS Code（`vscode`） | `~/.copilot/mcp-config.json`，在那里打开的每个文件夹都会有（[它的说明](https://code.visualstudio.com/docs/copilot/reference/mcp-configuration)） | 没试 |
| Gemini CLI（`gemini`） | 项目里的 `.gemini/settings.json`（[它的说明](https://geminicli.com/docs/tools/mcp-server/)） | 没试 |
| Claude Desktop（`claude-desktop`） | `claude_desktop_config.json`（[它的说明](https://modelcontextprotocol.io/docs/develop/connect-local-servers)） | 没试 |

那两个是 2026-12-31 在 Linux 上试的：手写了同样样子的一段，软件里用的是假模型，干活的是[试用](#先不花钱试一遍)里的假 AI。
这只说明接得上，不说明真的模型会想到用这些工具。其余几个放哪里，是同一天照它们的说明写的。

### 手工接

在可信的源码目录里运行，`../private-state` 要放在项目外面：

```sh
python -I -S -B ccx/mcp_handoff.py init --project ./sample-project --state ../private-state --room work --members claude codex
python -I -S -B ccx/mcp_handoff.py config --state ../private-state --room work --actor claude --jobs write --check "tests=python -m pytest -q"
```

`config` 只打印给那个客户端用的配置，不改你的设置。每个客户端各用一份，`ccx sync` 也不会把它抄给另一家。`--actor` 是接入的那个 AI 在 ccx 里的名字，或者[你自己的程序](#接入你自己的程序)。

### 选项

| 选项 | 意思 |
|---|---|
| `--jobs look` | 只能看活、留话，不提供 `ccx_run` 和 `ccx_decide` |
| `--jobs read` | 还能开不改文件的活 |
| `--jobs write` | 还能开改文件的活 |
| `--check 名字=命令` | 派活时可以点名的验收命令，可写多次。AI 只能选名字 |
| `--max-usd 2` | 一件活最多花多少（按官方 API 价折算；不写就用 `[run] max_usd`，和别的派法同一个数，那里是 0 时按 2 算）；用 `after` 接着做的都算在这一件里，不管换成哪家 |
| `--wait-limit 600` | 一次 `ccx_show` 最多等几秒。每问一次，派活的 AI 都要把自己的整段对话重读一遍，所以少问几次、每次等久一点更省；活做完了、断了或中途要你拍板，马上就返回（本来就在等你拍板的，当场就答）。客户端自己也有工具超时，所以 `config` 只给叫 `claude`、`codex`、`antigravity` 的成员写 600（后两家需要的超时设置一起写进条目），别的名字写 50；你自己给了数字就用你的，也不另加设置。Claude Code 30 分钟没有回应才断，主对话里超过两分钟的调用会自己转到后台（[官方文档](https://code.claude.com/docs/en/mcp)）；Codex 默认 60 秒，用 `tool_timeout_sec` 改（[官方文档](https://learn.chatgpt.com/docs/extend/mcp?surface=cli)）；Antigravity 默认 180 秒，用 `timeoutSeconds` 改（[官方文档](https://antigravity.google/docs/mcp)）。都是 2026-12-23 查的，长时间的等还没用真程序试过。客户端中途取消了等待，活照样做，这条连接接下来十分钟每次最多等 50 秒；前一次同样的问话还在等时，新的一次也最多等 50 秒。以前打印的条目还是 50 |
| `--tasks` | 长活由客户端程序自己等，前提是它会。[见下面](#让客户端自己等--tasks) |
| `--rules-ok` | 只有你能加，意思见下面 |

### 让客户端自己等：`--tasks`

实验功能，条目里加上才有（[手工加](#手工接)；`ccx mcp add` 不会替你写，已经加了的会留着）。不加时，等一次最多占着这次调用 `--wait-limit` 秒，活更长，AI 就得一遍遍再问。MCP 官方有专门的办法，叫
[tasks 扩展](https://modelcontextprotocol.io/extensions/tasks/overview)。Codex 自己的调用时限短，想等得久也可以用它。加了 `--tasks`，对还在做的活用 `ccx_show` 等 50 秒以上
（`--wait-limit` 比 50 小就按它），ccx 马上回一张“取件单”，之后由客户端程序自己来问，头一分钟每 2 秒一次，往后每 10 秒一次；
活做完、断了或要你拍板时，它的 AI 只收到一次结果（最长试过将近 12 分钟）。带 `since` 等新消息也一样，每 10 秒问一次，一小时没有新消息就结束。
等得更短的，还有没说自己会用取件单的客户端，都和以前一样回答。

- 不等了不等于停活：客户端取消取件单，活照样做。要停用 `ccx_decide` 的 `stop`。
- ccx 不为取件单另存东西。活本来就不在客户端里跑，重启以后还能拿同一张单来问，
  回答的总是活当时的样子。活的记录连着 5 分钟读不出来，或者没了，等待就结束，并说明原因。
- Claude Code 2.1.358 在终端里可以接着聊，结果作为单独一条消息送到；Codex 0.180.0 会停在这次调用里等，超过它的
  `tool_timeout_sec` 也没断。两家用的都是真程序，接的是假模型和 `practice` 的假 AI，在 Linux 上（2026-12-31）；真模型、Windows
  和桌面应用都还没试。客户端表现不对，就把这个选项去掉。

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
| `needs the person` | 没开工：项目的规则或级别要问你。`why`、`rules` 是原因，`decide` 是要你定的问题，`only_the_person` 是只有你本人能做的那一步。也可能是仓库自带的设置要你先看一眼：这时 `for_the_person` 里是给你看的几行话。这种情况带 `wait` 也不会等：你处理完，把同样的请求再发一次，会用新的编号开工。如果是之前的活改了会让 git 启动程序的设置，要输入的命令在 `why` 的末尾，这件活就像等项目规则那样，留着自己的编号等 |
| `done` | 做完了，验收和审查都没查出问题。有没有验收、有没有审，看 `check` 和 `review`。验收过了以后，`check_reached` 说它有没有测到这次的改动：`yes`、`no`、`unknown`（没看也写 `unknown`，[怎么看的](check-baseline.zh.md#检查有没有测到这次的改动实验性默认关闭)）。没有别家的 AI 能审时，由干活那家另开一段对话来审（打开 `review.late` 后见 `not reviewed yet`）；这种情况，还有 ccx 不清楚这些文件都有谁写过时，写的是 `pass (not independent: counts as not reviewed)`，只能当没审过。`passed_over` 写着哪些审查者没去叫或排到了后面、为什么。活期间项目远端的主线动了、这里又看不出是谁动的，或者没人核对成，`main_branch` 里会写明；别人这期间在本机主线上提交过、或 ccx 自己的文件没比成，也写在这里；状态不是 `done` 的，有提交从这个项目推上去了也写在这里 |
| `partial` | 干活的 AI 说只做了一部分 |
| `blocked` | 干活的 AI 说做不下去；原因看 `questions` 和 `summary`。或者：活期间有提交从这个项目推上了远端主线，或者这台电脑上的主线、ccx 的设置、你的点头、旧记录变了而 ccx 没有对应命令的记录（[看哪些](threat-model.zh.md#只有你能定的事)），这时 `problem` 里写明，人先看，这件活不用再派 |
| `failed` | 结束了，但没有能用的结果；原因看 `problem` |
| `check failed` | 验收没过 |
| `review found problems` | 审查找出问题，而且没改掉；看 `findings`。之后只是问了一句，或接着做了一段、但没人重新审过前面那部分的，也还是这个 |
| `stopped` | 按要求停了，开工前就撤回了，或者花到上限停下了（这时 `cost_cap` 写明哪一步没做） |
| `interrupted` | 做到一半，它的 ccx 进程没了 |
| `not started` | 什么都没跑，原因看 `why`；同样的请求可以再发一次。带 `same_as` 时，这个请求已经换了新编号，用 `ccx_show` 问那个编号 |
| `not verified` | AI 做完了，也没查出问题，但检查说明不了什么，别家审过也一样：AI 改了检查自己要跑的文件，换回原来的就没过（[说明](check-counts.zh.md#活里改了检查本身)）；或者拿掉这次改动，检查照样过（`check_reached` 是 `no`，只有 `check.sensitivity = "reach"` 时才会看）。`not_verified` 写着接下来怎么办。这不是失败，只整理代码时很正常：不用再派，也不能说成做完了。有人看过、收下以后，同一个编号就写 `done` |
| `not reviewed yet` | 只有打开 `review.late` 才会出现（[补审](late-review.zh.md)）：AI 做完了，但别家没有一个能审。`waiting_for` 是在等谁，`since`、`until` 是时间（秒），`being_reviewed` 表示正有人在补审；这时 `stop` 只停补审，活还是原来那样；补审刚查出问题时，回复会说返工还可能开始，`next` 让你过一会儿再停一次。这不是终点：等有人能审，ccx 会补上，同一个编号随后变成 `done`、又回到 `running`（在改审出来的问题）或 `review found problems`，用带 `since` 的 `ccx_show` 能看到。带 `wait` 不会等它。不能说成做完了。之后 `review` 也可能写 `reviewed by each other`：两家都写过，各审了对方那段，所以只有你本人点头才放进主线 |

要你定的活从那时起就有编号：`ccx_show` 的清单里看得到；用编号问 `ccx_show`，带不带 `wait` 都马上回答，没有东西拦着了就说 `not started`；这时同样的请求再发一次，就用这个
编号开工；`ccx_decide` 用 `stop` 可以撤回。它不会自己开工。派活的 AI 会告诉你；在那个项目里运行 `ccx now`、
打开 `ccx ui` 的网页，也会把它列在「等你」里，写明要你做什么、输入哪一行。同意不是在网页上点，照那一行做完，再让同一个 AI 把活重发一次。
活开工了、撤回了（由那个 AI 用 `ccx_decide` 的 `stop` 撤）、被拒了，或者那个 AI 的连接看到已经没有东西挡着了，它就从清单里消失；
放了三天也会消失，和那条连接自己跟踪的时间一样。那个 AI 已经关掉的话，要等到三天，因为 ccx 从外面看不出你做没做过。旧版 ccx 留下的不会列出来。

`request_id` 是派活方自己取的编号。同样的请求带同一个 `request_id` 再发，得到的还是原来那件（回答里有 `repeated`），超时或重启以后也一样；
只想问这个编号后来怎样了，用 `ccx_show` 带 `request_id`，不用再发一遍任务。只有什么都没跑成的活，或者刚开工就被你取消、干活的 AI 也停下了的，再发才会重新开工。
要是同一个文件夹里正好有另一件活在做同样的任务，就不会再开工，回答里的 `same_as` 写着是哪一件，用 `ccx_show` 等它就行（两边正好同时来的，编号写在 `why` 里；那一件恰好在这时结束的，`why` 会写明）。同样的任务一小时内刚做完的，照样会跑，回答里的 `done_before` 写着是哪个运行。
不同的任务，如果也要改文件，这时会在项目的另一份副本里做（`own_copy`）。

`ccx_run` 报错时，`started` 说明活有没有可能已经开工：`no` 是没有；`unknown` 是 ccx 自己也说不准（那件活的记录这会儿读不出来、取消的那次还在停、这个 `request_id` 已经有活，而这次的请求被拒了：和当初不一样、写错了，或者这里不许派；还有 ccx 自己出错）。
是 `unknown` 就先用 `ccx_show` 带这个 `request_id` 去问；当初没带 `request_id` 的，先看 `ccx_show` 的清单再决定要不要重发。

## 跟进度

活在做的时候，`ccx_show` 的 `step` 用一句话说现在在干什么（例如「codex is doing the task; last seen: ran pytest -q」「claude is reviewing the change」）。
这句话是从记录里拼出来的，不问任何 AI；AI 的输出里看不出最近做了什么时，就不写后半句。`usd_so_far` 是已经结束的步骤花了多少（ccx 估算），`usd_cap` 是花费上限。
一步要结束了才知道花了多少，所以第一步还在做时没有 `usd_so_far`。
`steps_without_price` 是不知道花了多少的步骤有几个，它们没算进总数。`cost_cap` 在这几种情况下出现：花到上限了；上限没法在某个 AI 干到一半时叫停它；有的花费不知道价钱，没算进上限。
换了一家 AI 接着做时，`moved` 写从谁换到谁（换过不止一次时，按先后写经过的每一家和各自为什么停）；没人能接手时，`not_moved` 写为什么；`needs_login` 写哪家看起来没登录、怎么登。`not_confirmed` 说明 ccx 要的某层保护在这件活里没留下生效的痕迹（见 [threat-model.zh.md](threat-model.zh.md)）；活不会因此算失败。
接着别的活做的，`usd` 是这一段花的，`usd_whole_job` 是整件活花的；上限按整件活算。用完以后 `after` 不再开工，要不要加由你定（把那家配置里的 `--max-usd` 写高；配置里没写的，调高 `[run] max_usd`）。
配置里写高的 `--max-usd` 只对这类连接发起、后来没人另定过上限、也没经网页、API、队列或流水线接着做过的活算数。别的活要超过现在允许的数，得在你自己的终端里用 `ccx resume ID --max-usd N`。在那之前，如果有人给这件活点名过更低的上限，配置写得更高的连接就按那个数接着做；上限只是默认值的，它不会开工。拆开的一块里的小块，按它那时还能花的数接着做；配置里写的（没写就是平常的默认上限）更低，就按更低的。
`left_running`（Linux、macOS）点名 AI 起的、停它的时候还在跑的程序，或因额度、满载换了别家接手时还在跑的（这种 Windows 上也有）；ccx 不会去结束它们。
`before_it` 点名前面几段改了、这一段的审查却没看到的文件：中间有人在这个文件夹里提交或改过东西时才会有。这时审查通过会写成 `pass (only what this run changed: …)`，按整件没审过算。
带 `after`、没写 `mode` 时，会改文件的活接着还是能改文件，哪怕上一句只是问了个问题。
单子（`ccx q`）自己会接着做的那一件，这里不再接：两边都接，就做了两遍。回答里会写单子怎么接着做它，或者它在等什么。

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
如果文件夹里已经有其他文件，练习会报错退出，保留原文件。程序接收错误提示时请用 UTF-8 解码，Windows 上也一样。

用 `to` 写明给谁：没写给谁、又只有几个字的活，会和真的 ccx 一样回答「自己做更划算」；想要什么结果接在后面写，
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
就等于你本人同意了。这两样对这个文件夹一直有效，下次不加选项也一样；想从头试，换个新文件夹。显示的花费是编的。它能看出你的程序会不会处理这些回答，看不出真 AI 的活做得好不好。

## 它不让 AI 做的事

- 替你批准、用 `--force`、关掉审查、自己写一条命令当验收；
- 在一件活里面再派活。ccx 先看自己设的环境变量；有的程序不往下传，所以还看进程是谁启动的；看不清，或者有件可能还在做的活读不出记录，就不派
  （后一种等到读得出来，或那件活的文件夹 10 分钟没有新写的东西，就又能派）。
  分不清这个 AI 是不是正在做某件还没完的活时，也不派，回答里写明是哪一件；那件活完了（或你用 `ccx stop 编号` 停掉它）就又能派；在那之前「接受」和「不接受」也不收；停掉它自己开的活可以，带同一个 `request_id` 再问以前派过的活也照样回答。
  活还在做时才打开的客户端可能碰上，macOS 和 Linux 上比 Windows 上多；活开始前就开着的不受影响（Windows 和 macOS 上有两种少见的例外：旧版 ccx 开的活还没跑完，或者电脑时钟往回调了不少）。
  这能拦住照着工具用的 AI，拦不住存心绕过的程序：能跑命令的子 AI 要靠它自己的沙箱管；
- 看到或叫停别的项目的活，叫停不是它自己开的活；
- 同时开四件以上。第二件要改文件的活会在项目的另一份副本（git worktree）里做，回答里的 `own_copy` 写明在哪；只有你给项目设了 L2 并打开 `auto_merge` 才会自动合并。
  项目没有 git 提交，或者它要在那个文件夹里接着做，就让它等。

登记在 ccx 项目目录里的项目照它自己的级别来：默认 L1，会改文件的活先回答 `needs the person`，等你运行
`ccx autonomy set L2 --project 名字`。接着做一件旧活也一样。
存级别的文件读不出时，这些项目里的活都先等着，只读的也一样：`ccx doctor` 会指出要修好哪个文件。读不出的是项目目录时，或者设过项目级别、项目目录却不见了时，所有活都先等着，运行 `ccx projects scan` 重新扫一遍就好。
`plan_only` 这时仍会说打算交给谁，AI 可以先告诉你再由你定。仓库自带的设置会让选中的那家 AI 启动程序，
因此被停下的活也先回答 `needs the person`：只读的活派给不能不加载这些设置的那家，或者之前的活改过这些设置（见[威胁模型](threat-model.zh.md#仓库自带的设置)）。
这时 `for_the_person` 里是给你看的几行话，其中一行命令留给你自己输入。这样的只读活里，ccx 看不清设置时回答 `not started`：换一家 AI 做。活改了会让 git 启动程序的设置，
就以 `failed` 结束，要你输入的命令写在 `git_settings` 的末尾；之后的每件活都先回答 `needs the person`，命令写在 `why` 的末尾。很小、又没写 `to` 的活可能回答 `not started`，理由是自己做更划算；写了 `to` 就交给那一家，除非你开了 `routing.small_self_run`（出厂关着，见[小活](small-tasks.zh.md)）。

在这里说的接受或不接受只是一个看法，会跟活一起显示，不算人的结论。

## 接着它要花多少

四个工具的说明约 3600 个字符，一次普通回答 200 到 600 个。结果只发一遍，是文字。每等 `--wait-limit` 秒才用一次调用，用上 `--tasks` 时从头到尾只用一次，用 `since` 一次就能等所有的活。
每次调用在 `<hub>/ccx/mcp-calls.jsonl` 里记一行：时间、谁问的、哪个工具、活的编号、用了几秒、来回各多少个字符，不记说了什么。看它就知道一件活被问了几次；问所有活的（`since`、清单）没有编号。取件单记两行：开单时一行，交出结果时一行（这行的秒数是一共等了多久）；中间客户端程序自己来问的不记，结束以后再问的要记。
文件到 5 MB 就挪到一边，只留一份旧的。

## 测到什么程度

用假的 AI 程序走真实的标准输入输出测过：完整的一件活、同一个请求发两遍、一边等一边叫停、取消、`--tasks` 配一个会用取件单的和两个不会用的客户端、客户端中途退出、ccx 进程死掉、同一家和换一家接着做、
两件同时改文件的活，以及上面那些拒绝。`ccx mcp add`、`status`、`remove` 在 Linux 上用真的 Claude Code 2.1.358、Codex 0.180.0、Antigravity 1.6.4 跑过（没登录，2026-12-24），Windows 和 macOS 没跑过。还没用真模型或桌面客户端试过。不加 `--tasks` 时各家客户端对长时间等待怎么处理，还不知道。

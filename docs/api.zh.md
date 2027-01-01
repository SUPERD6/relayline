# 统一接口

[English](api.md) · 中文 · 第 1 版。**试用中**：命令行和 `ccx ui` 的网页服务已经会回答，它还可能改。

命令行、AI 对话里的 MCP 工具、网页，都要从这一个口问 ccx、叫 ccx 办事（现在接到哪，看「还没有的」）。同一件活做成什么样、谁做的、花了多少、有几分把握，
在三处看到的因此一样。界面坏了、过时了，换掉它，这个口不变。

| 做什么 | 调用 |
|---|---|
| 派活 | `plan`、`start`、`go_on` |
| 看进度 | `look`、`job`、`text` |
| 听变化 | `changes` |
| 停 | `stop` |
| 等你拍板 | `answer`、`accept`、`undo`、`confirm` |

| 从哪来 | 怎么叫 |
|---|---|
| 命令行 | `ccx api v1 look '{"lane": "doing"}' --trial`。参数写 `-` 就从标准输入读。成功退出 0，等你决定（`done.did` 为 `false`）退出 4，失败退出 1。2 和 3 表示命令层出错，不返回 v1 格式的回答 |
| 网页 | 同源发送 `POST /api/v1/look`，JSON 正文带上 `"trial": true`，`X-CCX-Token` 里带页面的钥匙。收到 HTTP 200 后看 `ok` 判断是否成功 |
| MCP | 还没接。四个工具不变（[mcp-jobs](mcp-jobs.zh.md)），以后底下走同一套调用：`ccx_run` 是 `plan` 加 `start`，接着某件活做时是 `go_on`；`ccx_show` 是 `look`、`job`、`changes`；`ccx_decide` 是 `stop`、`accept`；`ccx_note` 不走这里 |

## 现有读取接口兼容表

先对齐调用者、项目和时间范围。命令行和网页共用同一套 [v1 读取逻辑](../ccx/apiread.py)。
原有[命令](../ccx/commands/ui.py)、[网页返回](../ccx/ui.py)和 [MCP 工具](mcp-jobs.zh.md)各有自己的格式。
用 `ccx ui --workbench` 打开的工作台提供 `GET /api/workbench`，不提供面板和 v1 调用。

| 读什么 | 原有命令行和网页 | 现有 MCP | 与 v1 能比什么 |
|---|---|---|---|
| 项目列表 | [`ccx projects`](../ccx/commands/projects.py) 列本机项目目录，默认隐藏已收起的项目。`GET /api/data` 在 `projects` 里按项目列出任务，另在 `others` 里列出部分近期没活的项目。 | 没有项目列表。 | `look` 传 `only: ["projects"]` 还能从任务记录找到项目。有文件夹路径时按路径核对。工作台项目的 `key` 和 v1 的 `id` 不通用。 |
| 状态 | `ccx now --json` 的 `items` 列出当前项目的工作，包括断点、会话和拉取请求。总览和工作台都有 `asks`。 | `ccx_show` 列出绑定项目中仍需关注的任务和给调用者的留言。部分已停止或失败的任务也会列出。另一套[交接工具](mcp-handoff.zh.md)里的 `ccx_progress` 只统计未完成的断点任务。 | 可逐条核对 `look` 的任务和待答问题（`jobs`、`needs`）。统计范围不同。带 `id` 的 `ccx_show` 在没有独立审查时也可能回 `done`，v1 的 `job` 要有 `proof: reviewed` 才算 `done`。 |
| 变化 | `ccx ui --changes` 分页列出新增项和决定、检查、文件的变化。它和[工作台](workbench.zh.md)的 `tasks[].changed` 共用本机上次看到的位置。`--reader NAME` 使用单独的已读记录。 | 给 `ccx_show` 传 `since` 时，若任务状态有变化，就返回最近观察到的状态。还会列出给调用者的新留言。 | [`changes`](#changes) 返回任务的当前记录和要重读的部分（`again`）。两种调用都提供变化提醒，不保证列出完整的事件记录。同一任务连续变化多次，可能只返回一条。 |
| 读面板 | 没有读面板的命令。[`ccx quota`](../ccx/commands/delegation.py) 返回 `windows`。`GET /api/quota` 和总览共用 `quota` 行格式。只有 `GET /api/panel/quota` 返回[面板](panels.zh.md)格式。 | 没有面板。给 `ccx_show` 传 `part: "agents"` 看哪家能接活。 | 没有读面板的调用。对同一家的同一额度窗口，`used` 是已用比例，`look` 在已知时用 `agents[].quota[].left_pct` 给出剩余百分比。 |

查询单个任务时，[`job`](#job) 的 `data.steps` 只列出已记录的步骤。返回结果里可能没有这个字段。
MCP 和 v1 的游标不能混用。各自把上次返回的 `upto` 作为下次的 `since`，都不推进工作台的已读位置。

在 v1 里，AI 查项目和任务时只能看到自己的项目。本人调用时，`look.project` 筛选任务和待答问题，项目列表、额度和花费仍看全部。
接着查变化时，把 `look` 的 `upto` 传给 `ccx api v1 changes '{"since":"<upto>"}' --trial` 或带 `"trial": true` 的 `POST /api/v1/changes`，沿用同一项目筛选条件。工作台和 `--changes` 则用 `--project` 和 `--days` 限定范围。

| 情况 | 怎么判断 |
|---|---|
| 正常 | 命令行读取成功退出 0。v1 的 `ok` 表示调用成功。任务交付看 `state`，检查结果看 `check`，独立审查看 `review`，已记录的验收决定看 `taken`。本人和总控 AI 都能做这个决定，单看 `taken` 无法判断是谁做的。 |
| 空 | 还没建项目目录时返回 `projects: []` 和 `next`。没有变化时 v1 返回 `jobs: []`、`again: []`、`more: false`，MCP 可以只回 `upto`。额度来源全是 `empty` 时面板回 `ok: true`、`state: unknown`。 |
| 部分 | 保留可用记录。`now` 和工作台看 `incomplete`，总览看 `unreadable_lines`，`look` 看 `unread`，面板看 `data.sources` 里的 `partial` 或 `unreadable`。断点计数为 `counts: null` 表示无法读取。 |
| 过期 | v1 的读取位置失效时，按 `again` 重读。用 `--reader NAME --ack EVENT_ID` 确认过期事件时返回 `mark_error: UnknownEvent`，退出 1。从 `resets_at` 那一刻起，上一窗口的读数一律返回 `used: null`，`/api/quota` 和 `/api/data` 里缓存的行也一样。这两处的 `stale` 只看读数有多旧，所以 `used: null` 时 `stale` 也可能是 `false`。面板的 `stale` 表示沿用旧快照并保留原 `as_of`。旧快照里的 `used` 还是当时的数，过了 `resets_at` 就当作未知。 |
| 拒绝 | 命令行语法错误退出 2。v1 拒绝调用时返回 `ok: false` 和 `error.code`（命令行退出 1，网页 HTTP 200）。页面令牌不对返回 403，面板名未登记返回 404。`ccx_show` 拒绝调用时设置 `isError`，JSON 文本中有 `error`。 |
| 损坏 | 项目目录文件被截断时，`ccx projects` [退出 3](../ccx/cli.py) 并返回 `error`。`look` 可以在 `unread` 里列出 `projects`，同时保留任务。`baseline: unreadable` 时，`--changes` 按时间列出记录，不标为新变化。面板读取失败也可能回 HTTP 200，看 `state`（`loading` 或 `read_error`）和 `why_code`（`timeout`、`read_error`、`bad_shape`、`config`）。目前没有把这些原因转成 v1 错误码的规则。 |

## 照着写的人要守的

1. **没有就是不知道。** 标着「可能没有」的字段不在，意思是不知道或谈不上，别当成 0、「否」或「没问题」。
   `look` 的 `unread` 写着哪几块里有读不出来的东西：那几块可能少了活、少算了钱。刚派到后台的活在 `starting` 里，还不在 `jobs` 里。
2. **不认识的字段跳过，不认识的词当「说不准」。** 以后会加。不认识的 `proof`、`review` 一律不许显示成「审过了」。反过来 ccx 很严：
   传来不认识的参数就不办。
3. **画清单只要看 `lane`、`can`、`proof`**：归哪一栏、有哪些按钮、有几分把握。ccx 已经从记录里替问的这一方算好。只有 `proof` 能让一行变绿；
   `state`、`check`、`review` 是拿来解释的。检查过了，也可能根本没测到改的那几行；只有干活的 AI 自己说做完的，状态是 `said_done`，不是 `done`。
4. **会办事的调用都带 `request_id`**，每个愿望一个新的。没等到回答，或回了 `unsure`，拿同一个再发：不会做两遍，回的是现在的样子，办成了的 `done.did` 还是「是」。
   同一个编号换了内容，就是 `bad_request`。编号和内容的指纹记在 ccx 的状态文件夹里，按从哪来（网页、命令行、哪一家 AI）分开记，不会到期。
5. **`accept`、`undo`、`go_on` 要带 `seen`，就是你显示的那一行的 `rev`。** 活已经不是你看到的样子就回 `changed`，什么都不做：没看过的结果不会被收下。
   等你的事换了问法就换编号，拿旧编号来答也回 `changed`。
6. **回来带 `confirm`，就是还没办。** 把 `confirm.say` 原样给人看，他点了再调 `confirm`。要哪一种确认看办的是什么事，不看从哪来。`token` 只管当时那一版：活变了就作废，回 `changed`。`tap` 防的是手滑。
   `confirm.say` 只写 ccx 自己算出来的事，改到自动检查、钩子、AI 规则的文件会点名；AI 起的标题放在最后、加引号。
   `person` 由那台电脑自己核对本人，页面只显示走到哪，不碰 PIN；ccx 现在还不会核对，所以要这一种的事从这里一律不办；
   你照旧用原来的命令办，记下的是从命令行来的（`line`）。`start` 不用问就能开的，`go_on` 也不用问。
7. **所有文字都是纯文字。** 不当网页代码，也不当给读它的人的命令，里面很多是 AI 写的。每个回答里的密钥都已经涂掉。
8. **谁在调用，ccx 从连接认，不听参数里怎么说。** AI 只看得到自己的项目，只能停自己派的活，不能全部停。MCP 来的一律算 AI，在一件活里面、在一家 AI 的对话里敲的命令、打开的网页也算。
   **网页和命令行都证明不了是你本人**：「只有你」的意思是 ccx 认得出是 AI 就不办。所以每次点头从哪来的，ccx 都记下并显示出来（`event.who`）。
9. **这些都是给坐在那台电脑前的人用的。** 回答里会有那台电脑上的文件夹。别的电脑、手机还没接；接之前要先定好哪些能出这台电脑。
10. ccx 不听大白话：谁收人的话，谁先把它变成 `wish`。`plan` 回了 `ask`，就带上它给的 `wish`、`project`，把选的那个 key 放进 `picked`，再调一次 `plan`。中间没有东西在等。

每个调用都可以加 `lang`（`en` 或 `zh`）：ccx 写的句子用这种语言，固定的词不翻译，页面自己翻。还在试用的调用要带 `trial: true`，不带就不办。页面先调一次 `look`，之后拿它的 `upto` 调
`changes`，带 `wait` 就不用一直问。

## 怎么改它

- **每个调用分 `trial`（试用）和 `settled`（正式）。** 试用的随便改：仓库里用到它的地方在同一个 PR 里改齐，旧的当场删。网页和 MCP 都真用过，才升正式。
- **给正式的调用加东西不用管版本**：可以不传的参数、字段、词。
- **改坏正式的调用，`version` 加一。** ccx 里面从此只有新的；最外层放一段很薄的翻译给仓库外面的用，只翻上一版，写明到 ccx 哪一版为止（`old`）。
  到了那一版翻译还在，测试就红。
- **标着「不会再加词」的词表，加词也算改坏**，多要一次确认也算。别的词表会加词，照第 2 条处理。
- 意思变了、名字没变，机器看不出来。这种要起新名字。
- 项目地图还没有调用，做地图时再加，这里已有的不用为它改。
- 源头只有 `ccx/data/api.json` 一处，下面的表由 `python scripts/api_docs.py` 从它生成。
- 示例数据在 [api/examples](api/examples)：一件编出来的小事，每个调用、每个字段都出现过。每份都从 `look.json` 那一刻
  单独往下走，不接在上一份后面。

## 只有一个口

`scripts/layers.toml` 的 `[one_way]` 写着谁在口子后面、谁从前面进来，`tests/test_api_ways.py` 照着查：后面的模块只有 `ccx/api.py` 能用，
前面的只许用 `ccx/api.py`。新页面、新模块在那里加一行。

## 还没有的

- MCP 的四个工具还是自己去找答案。派活、停、接着做已经是同一段代码，说给 AI 看的内容还不是。AI 从这里调 `plan`、`start`、`go_on` 现在回 `not_built`。
- 队伍里还没开工的几块不在清单里；它们要问你的事在。
- 在副本里做的活，收下时放进项目文件夹的是没提交的改动，要你自己提交。
- `undo` 撤的是整件活，做了几轮、换过几家都算；在副本里做、收进来的，撤的是收进来的全部。中间有人提交过或改过文件的，只撤那之后的。
  撤之前的那句问话会写明哪些留着。同样的文件后来在别的行又改过的，后来改的也留着；改到同一处的回 `cannot`，什么也不动。
  收下以后又改过、又收下一次的，从最后一轮往回一起撤，要么全撤要么不动；`back` 会把几轮一起找回来。
  前面几轮已经收进来、收后一轮时 ccx 被强行关掉的（或者几轮一起找回来时），`can` 里只有 `accept`：先收完，再整件撤。
  前面收下时的那份记录坏了或不见了的，`in_folder` 是 `unknown`，`can` 里没有 `accept`、`undo` 和 `bring_back`，原因写在 `heed` 里；硬要做就回 `cannot`，并写明是哪份记录。
- 用 git 合并进项目的（队伍里的一块，或者用 `ccx q accept` 收的），这里撤不了：回答里会给出 `ccx undo 编号`，在终端里撤，多一个提交。
  撤完这一行就写 `undone`；想找回来，就撤销那个提交。
- `back` 只能找回从这里撤回的；用 `ccx undo` 撤的不行。找回来的改动不会重新放进 git 的暂存区。刚撤完那一下 ccx 被强行关掉，
  也不会给「找回」；文件还在 `.ccx/undo/` 里。在项目文件夹里直接做的活，「找回」到一半被关掉，这一行看不出来。
- 被 git 忽略的文件、项目里面套着的另一个仓库，不会从副本里收进来：套着的仓库会点名、不办；被忽略的文件留在副本里，不另外提醒。
- 收下队伍里的一块，会合并它的分支（就是一次提交），可能要几分钟：回了 `unsure` 就拿同一个再发一次。
- 「欠着审」「以后补审」还没有自己的词，现在都显示成 `not_reviewed`。

<!-- from ccx/data/api.json: python scripts/api_docs.py -->

## 调用

| 调用 | 种类 | 谁能用 | 阶段 | 意思 |
|---|---|---|---|---|
| [`look`](#look) | 问 | 谁都行 | 试用 | 第一屏：各家在干什么、额度、花费、清单、等你的事。不调模型 |
| [`changes`](#changes) | 问 | 谁都行 | 试用 | 从那以后有什么变化。先 look 一次，之后只问它，页面就一直是对的 |
| [`job`](#job) | 问 | 谁都行 | 试用 | 一件活的详情 |
| [`text`](#text) | 问 | 谁都行 | 试用 | 一件活的长内容，分段取 |
| [`plan`](#plan) | 问 | 谁都行 | 试用 | 把你要的变成开工前那一行，不会开工 |
| [`start`](#start) | 办 | 谁都行 | 试用 | 照开工前那一行开工，一样不差。那家现在不能用了、或过了时间，就回 changed，不开工。按规则要你点头时：你自己开的回 confirm，AI 开的先成一件等着的活，带 need |
| [`go_on`](#go_on) | 办 | 谁都行 | 试用 | 再改改、再说一句、换一家接着做。编号不变，后面几轮的编号也认得出是这件。换成会改文件、换人做、换人审、换检查，都照 start 的规矩。开工时说好的，整件活都算数：不用谁、指定谁审、用什么检查。现在另说的优先；在 to 里点名让谁接着做，它就又参加了。活正在干的时候回 `cannot`：话现在送不到它那里，不会假装送到了；先停下，再带着这句话接着做。以后的版本可能变成办得成 |
| [`stop`](#stop) | 办 | 谁都行 | 试用 | 停一件、停一个项目、全部停，在排队的也停，单子（`ccx q`）跟着项目停；停了的到点也不会自己接着做。从不要求本人确认。该停的每一件都在三张单子里的一张上 |
| [`accept`](#accept) | 办 | 谁都行 | 试用 | 收下或不收。在副本里做的，收下时放进你的项目文件夹；从不往外推。AI 来点只记成看法（views），不算收，也不搬文件 |
| [`undo`](#undo) | 办 | 只有你 | 试用 | 撤回一件活的改动。先存一份，带 back 就是找回来 |
| [`answer`](#answer) | 办 | 只有你 | 试用 | 回答一件等你的事 |
| [`confirm`](#confirm) | 办 | 只有你 | 试用 | 你确认刚才显示的那件事 |

<a id="look"></a>

### look

第一屏：各家在干什么、额度、花费、清单、等你的事。不调模型。

传什么：

| 字段 | 类型 | 意思 |
|---|---|---|
| `only` | `list:word:list`, 可能没有 | 只要这几块；不写就全要 |
| `project` | `id`, 可能没有 | 清单和等你的事只看这个项目；额度和花费还是全部的 |
| `lane` | `word:lane`, 可能没有 | 清单只看这一栏 |
| `before` | `text`, 可能没有 | 清单往后翻 |
| `limit` | `number`, 可能没有 | 最多几件活，不写是 30，最多 200 |

回什么：

| 字段 | 类型 | 意思 |
|---|---|---|
| `projects` | `list:project`, 可能没有 | 项目，最近用的在前 |
| `agents` | `list:agent`, 可能没有 | 各家 AI，现在最适合接活的在前，没装的在后 |
| `spend` | `spending`, 可能没有 | 今天的花费 |
| `jobs` | `list:job`, 可能没有 | 清单，按栏排，每栏新的在前 |
| `counts` | `counts`, 可能没有 | 每栏几件 |
| `more` | `text`, 可能没有 | 清单还有，翻页时传它 |
| `needs` | `list:need`, 可能没有 | 等你的事，等得久的在前 |
| `upto` | `text` | 之后问变化从这里起 |
| `unread` | `list:word:list`, 可能没有 | 这几块里有读不出来的东西，给出来的可能不全 |
| `starting` | `list:beginning`, 可能没有 | 刚派到后台、还不在 jobs 里的，最多写十分钟 |

可能回的错：`bad_request`, `not_allowed`, `unreadable`, `not_built`, `not_found`, `changed`, `cannot`。

<a id="changes"></a>

### changes

从那以后有什么变化。先 look 一次，之后只问它，页面就一直是对的。

传什么：

| 字段 | 类型 | 意思 |
|---|---|---|
| `since` | `text` | 上次的 upto |
| `project` | `id`, 可能没有 | 只看一个项目 |
| `wait` | `number`, 可能没有 | 没有变化时最多等几秒，不写是 0，最多 50 |

回什么：

| 字段 | 类型 | 意思 |
|---|---|---|
| `jobs` | `list:job` | 哪里变了都算，给现在的样子，先变的在前 |
| `again` | `list:word:list` | 第一屏还有哪几块变了，用 look 的 only 再要一次。里面有 jobs，就是有活不见了，或 since 太旧了，清单也要重新要 |
| `upto` | `text` | 下次传它 |
| `more` | `flag` | 还有，马上再问 |

可能回的错：`bad_request`, `not_allowed`, `unreadable`, `not_built`, `not_found`, `cannot`。

<a id="job"></a>

### job

一件活的详情。

传什么：

| 字段 | 类型 | 意思 |
|---|---|---|
| `id` | `id`, 可能没有 | 哪件 |
| `request_id` | `text`, 可能没有 | 你编的号，每个愿望一个新的；各个调用方分开记 |

回什么：

| 字段 | 类型 | 意思 |
|---|---|---|
| `job` | `job` | 清单那一行 |
| `asked` | `text`, 可能没有 | 当时那句话 |
| `said` | `text`, 可能没有 | 干活的 AI 自己怎么说，不算凭据 |
| `problem` | `text`, 可能没有 | 没做成的原因 |
| `heed` | `text`, 可能没有 | 还要知道的：可能扣了包月以外的钱、用了没拿真账号试过的 AI、有一道限制没管住、远端主线期间动过或没核对、收下的记录坏了或没了、旧版 ccx 收下时漏了几个文件 |
| `why_review` | `word:why_review`, 可能没有 | 为什么审，或为什么没审 |
| `acceptance_hint` | `word:acceptance_hint`, 可能没有 | 根据交付记录建议的下一步。可用操作仍以 job.can 为准。 |
| `review_gap` | `flag`, 可能没有 | 验收前是否需要补查复核情况。写任务要有复核通过、按规则跳过的记录，或在没有发起也没有要求复核时检查已通过。此提示不改变可用操作。 |
| `files` | `list:file`, 可能没有 | 最多列 200 个，总数看 job.files；没有是「不知道」，不是「没改」 |
| `files_from` | `word:files_from`, 可能没有 | 文件清单从哪来 |
| `check_ran` | `text`, 可能没有 | 跑的是哪个检查 |
| `reached` | `word:reached`, 可能没有 | 那个检查有没有测到改的地方；没去看就没有（`[check] sensitivity = "reach"` 打开后才看） |
| `findings` | `list:finding`, 可能没有 | 查出的问题，改好没改好都列。空的是看过、没查出；没有这一项是没人看过 |
| `reviewer_said` | `text`, 可能没有 | 审的人怎么说 |
| `views` | `list:view`, 可能没有 | 别的 AI 的看法 |
| `steps` | `list:event`, 可能没有 | 经过，按时间 |
| `folder` | `text`, 可能没有 | 它干活用的副本 |
| `sessions` | `list:session`, 可能没有 | 它干活的那几段对话，最近的在前 |

可能回的错：`bad_request`, `not_allowed`, `unreadable`, `not_built`, `not_found`, `cannot`。

<a id="text"></a>

### text

一件活的长内容，分段取。

传什么：

| 字段 | 类型 | 意思 |
|---|---|---|
| `id` | `id` | 哪件 |
| `what` | `word:text_of` | 要哪种 |
| `from` | `text`, 可能没有 | 上一段给的 next；不写就从头 |

回什么：

| 字段 | 类型 | 意思 |
|---|---|---|
| `text` | `text` | 最多 2 万字 |
| `next` | `text`, 可能没有 | 还有，下次原样当 from 传 |

可能回的错：`bad_request`, `not_allowed`, `unreadable`, `not_built`, `not_found`, `cannot`。

<a id="plan"></a>

### plan

把你要的变成开工前那一行，不会开工。

传什么：

| 字段 | 类型 | 意思 |
|---|---|---|
| `wish` | `wish` | 你要什么。ccx 照它办，不听大白话：能让你随口说的页面，先自己把话变成 wish。改主意时，把上次回来的 wish 改一项或删一项，整份送回来 |
| `project` | `id`, 可能没有 | 哪个项目，比活里提到的优先 |
| `open` | `id`, 可能没有 | 页面上开着的项目，活里没提项目时才用它 |
| `picked` | `text`, 可能没有 | ask 的选项里你选了哪个，连同那次回来的 wish、project 一起送 |
| `not_secret` | `flag`, 可能没有 | 你看过了，被当成密钥的那段不是密钥。AI 说的不算 |

回什么：

| 字段 | 类型 | 意思 |
|---|---|---|
| `wish` | `wish` | 你的要求，选过的已经改进去 |
| `project` | `id`, 可能没有 | 哪个项目，认准了才有 |
| `plan` | `plan`, 可能没有 | 要显示的那一行；没有就要先回答 ask |
| `ask` | `need`, 可能没有 | 照原样办不了（点的那家或型号这里没有、自己审自己），或认不准哪个项目：选一个，带 picked 再调一次 plan。它不进清单，也没有活在等它 |

可能回的错：`bad_request`, `not_allowed`, `unreadable`, `not_built`, `not_found`, `secret`, `cannot`。

<a id="start"></a>

### start

照开工前那一行开工，一样不差。那家现在不能用了、或过了时间，就回 changed，不开工。按规则要你点头时：你自己开的回 confirm，AI 开的先成一件等着的活，带 need。

传什么：

| 字段 | 类型 | 意思 |
|---|---|---|
| `plan` | `id` | 哪一份 |
| `request_id` | `text` | 你编的号，每个愿望一个新的；各个调用方分开记 |

回什么：

| 字段 | 类型 | 意思 |
|---|---|---|
| `done` | `done` | 带上这件活 |

可能回的错：`bad_request`, `not_allowed`, `unreadable`, `not_built`, `not_found`, `changed`, `secret`, `cannot`, `busy`, `unsure`。 可能要你确认：`person`。

<a id="go_on"></a>

### go_on

再改改、再说一句、换一家接着做。编号不变，后面几轮的编号也认得出是这件。换成会改文件、换人做、换人审、换检查，都照 start 的规矩。开工时说好的，整件活都算数：不用谁、指定谁审、用什么检查。现在另说的优先；在 to 里点名让谁接着做，它就又参加了。活正在干的时候回 `cannot`：话现在送不到它那里，不会假装送到了；先停下，再带着这句话接着做。以后的版本可能变成办得成。

传什么：

| 字段 | 类型 | 意思 |
|---|---|---|
| `job` | `id` | 哪件 |
| `seen` | `text` | 你看到的 rev |
| `say` | `text`, 可能没有 | 改什么；不写就从断的地方接着 |
| `not_secret` | `flag`, 可能没有 | 你看过了，被当成密钥的那段不是密钥。AI 说的不算 |
| `to` | `worker`, 可能没有 | 换谁、换哪个模型；不写就是原来那家、原来那段对话 |
| `reviewer` | `worker`, 可能没有 | 换谁审 |
| `mode` | `word:mode`, 可能没有 | 换成会改文件，或只看：先看后改时用；不写：最近那一轮在等回答，只看不改时要求改文件，只看不改时停在问题上被停下，或断了而且也没写 say，就照那一轮；不然照干活的那一轮 |
| `check` | `text`, 可能没有 | 换个检查，写它的名字 |
| `request_id` | `text` | 你编的号，每个愿望一个新的；各个调用方分开记 |

回什么：

| 字段 | 类型 | 意思 |
|---|---|---|
| `done` | `done` | 带上这件活 |

可能回的错：`bad_request`, `not_allowed`, `unreadable`, `not_built`, `not_found`, `changed`, `secret`, `cannot`, `busy`, `unsure`。 可能要你确认：`person`。

<a id="stop"></a>

### stop

停一件、停一个项目、全部停，在排队的也停，单子（`ccx q`）跟着项目停；停了的到点也不会自己接着做。从不要求本人确认。该停的每一件都在三张单子里的一张上。

传什么：

| 字段 | 类型 | 意思 |
|---|---|---|
| `job` | `id`, 可能没有 | 停这一件。三样只给一样；一样都没给就不办，绝不当成全部停 |
| `project` | `id`, 可能没有 | 停这个项目的 |
| `all` | `flag`, 可能没有 | 填 true 才是全部停 |
| `request_id` | `text` | 你编的号，每个愿望一个新的；各个调用方分开记 |

回什么：

| 字段 | 类型 | 意思 |
|---|---|---|
| `stopped` | `list:id` | 已经停了的 |
| `stopping` | `list:id` | 叫停了，还没停下来的 |
| `failed` | `list:cannot_stop` | 没停成的；你点名的那件本来就结束了，也写在这里；全部停的时候，早先结束了、但它启动的程序还在跑的，也写在这里 |

可能回的错：`bad_request`, `not_allowed`, `unreadable`, `not_built`, `not_found`, `cannot`。

<a id="accept"></a>

### accept

收下或不收。在副本里做的，收下时放进你的项目文件夹；从不往外推。AI 来点只记成看法（views），不算收，也不搬文件。

传什么：

| 字段 | 类型 | 意思 |
|---|---|---|
| `job` | `id` | 哪件 |
| `seen` | `text` | 你看到的 rev |
| `ok` | `flag` | 收不收 |
| `say` | `text`, 可能没有 | 原因，不收时要写 |
| `request_id` | `text` | 你编的号，每个愿望一个新的；各个调用方分开记 |

回什么：

| 字段 | 类型 | 意思 |
|---|---|---|
| `done` | `done` | 带上这件活 |

可能回的错：`bad_request`, `not_allowed`, `unreadable`, `not_built`, `not_found`, `changed`, `cannot`, `secret`, `busy`, `unsure`。 可能要你确认：`person`。

<a id="undo"></a>

### undo

撤回一件活的改动。先存一份，带 back 就是找回来。

传什么：

| 字段 | 类型 | 意思 |
|---|---|---|
| `job` | `id` | 哪件 |
| `seen` | `text` | 你看到的 rev |
| `back` | `flag`, 可能没有 | 填 true 就是把撤回的找回来 |
| `request_id` | `text` | 你编的号，每个愿望一个新的；各个调用方分开记 |

回什么：

| 字段 | 类型 | 意思 |
|---|---|---|
| `done` | `done` | 撤不回的写在 say 里 |

可能回的错：`bad_request`, `not_allowed`, `unreadable`, `not_built`, `not_found`, `changed`, `cannot`, `busy`, `unsure`。 可能要你确认：`tap`, `person`。

<a id="answer"></a>

### answer

回答一件等你的事。

传什么：

| 字段 | 类型 | 意思 |
|---|---|---|
| `need` | `id` | 哪件事 |
| `option` | `text`, 可能没有 | 选了哪个；不选就用 say 回答 |
| `say` | `text`, 可能没有 | 你自己的话 |
| `not_secret` | `flag`, 可能没有 | 你看过了，被当成密钥的那段不是密钥。AI 说的不算 |
| `request_id` | `text` | 你编的号，每个愿望一个新的；各个调用方分开记 |

回什么：

| 字段 | 类型 | 意思 |
|---|---|---|
| `done` | `done` | 有活就带上 |

可能回的错：`bad_request`, `not_allowed`, `unreadable`, `not_built`, `not_found`, `changed`, `secret`, `cannot`, `busy`, `unsure`。 可能要你确认：`person`。

<a id="confirm"></a>

### confirm

你确认刚才显示的那件事。

传什么：

| 字段 | 类型 | 意思 |
|---|---|---|
| `token` | `text` | 刚才给的那个。要本人确认时，第一次会让那台电脑开始问，之后再传就是问结果 |

回什么：

| 字段 | 类型 | 意思 |
|---|---|---|
| `done` | `done` | 现在怎样了 |

可能回的错：`bad_request`, `not_allowed`, `unreadable`, `not_built`, `not_found`, `changed`, `cannot`, `busy`, `unsure`。 可能要你确认：`tap`, `person`。

## 对象

### `envelope`

每个回答外面的一层。

| 字段 | 类型 | 意思 |
|---|---|---|
| `version` | `number` | 接口是第几版 |
| `at` | `time` | 什么时候做的 |
| `stage` | `word:stage`, 可能没有 | 这个调用还在试用还是正式。没有就是没这个调用 |
| `ok` | `flag` | 否：没办成，看 error |
| `data` | `out`, 可能没有 | 办成了，这里是结果 |
| `error` | `problem`, 可能没有 | 没办成的原因 |
| `made_up` | `flag`, 可能没有 | 练习用的假数据，要写明 |

### `asked`

每个调用都可以另外带上的。

| 字段 | 类型 | 意思 |
|---|---|---|
| `lang` | `text`, 可能没有 | en 或 zh，ccx 写的句子用哪种语言；不写就按你的设置 |
| `trial` | `flag`, 可能没有 | 调还在试用的调用要带上 true，不带就不办：这样谁用了试用的东西，在自己的代码里搜得到 |

### `problem`

没办成的原因。

| 字段 | 类型 | 意思 |
|---|---|---|
| `code` | `word:error` | 哪一种 |
| `say` | `text` | 一句话 |
| `next` | `text`, 可能没有 | 接下来怎么办 |

### `project`

ccx 认识的一个项目。

| 字段 | 类型 | 意思 |
|---|---|---|
| `id` | `id` | 文件夹不变它就不变 |
| `name` | `text` | 名字 |
| `folder` | `text`, 可能没有 | 它在这台电脑上的文件夹 |
| `last_at` | `time`, 可能没有 | 最近一次有动静 |
| `git` | `flag`, 可能没有 | 是不是 Git 仓库 |
| `open` | `number`, 可能没有 | 没结束的活有几件 |
| `here` | `flag`, 可能没有 | 网页就是在它里面打开的 |

### `worker`

谁来做、谁来审。

| 字段 | 类型 | 意思 |
|---|---|---|
| `agent` | `text` | 哪家 |
| `model` | `text`, 可能没有 | 哪个模型；没有就是它自己定的，或不知道 |
| `effort` | `text`, 可能没有 | 想多深 |

### `money`

折算金额：是估的，不是账单。

| 字段 | 类型 | 意思 |
|---|---|---|
| `usd` | `usd`, 可能没有 | 没有就是不知道，别当成 0 |
| `unpriced` | `number`, 可能没有 | 有几步的花费不知道或没读全，`usd` 里只有读到的那部分 |

### `quota`

一家的一个额度窗口。

| 字段 | 类型 | 意思 |
|---|---|---|
| `minutes` | `number`, 可能没有 | 多长一个窗口，300 是五小时，10080 是一周 |
| `models` | `text`, 可能没有 | 只管这一组模型 |
| `left_pct` | `number`, 可能没有 | 还剩百分之几；没有就是不知道，读完之后又重置过也算不知道 |
| `resets_at` | `time`, 可能没有 | 几点重置 |
| `old` | `flag` | 读数太旧，不能当准 |

### `agent`

那台电脑上的一家 AI。

| 字段 | 类型 | 意思 |
|---|---|---|
| `agent` | `text` | 在 ccx 里的名字 |
| `installed` | `flag` | 装了没有 |
| `version` | `text`, 可能没有 | 版本 |
| `signed_in` | `word:yes_no` | 它自己答了、或后来真跑成过才是 yes；只看到登录文件算 unknown |
| `usable` | `word:yes_no` | 现在能不能接活 |
| `last` | `flag` | 没别家能干时才用它：额度不多，或用得太快 |
| `why` | `text` | 一句话说为什么 |
| `fix` | `text`, 可能没有 | 你可以怎么办 |
| `back_at` | `time`, 可能没有 | 几点恢复 |
| `left_pct` | `number`, 可能没有 | ccx 会用的那些模型还剩百分之几，按最紧的那个窗口算；没有就是不知道 |
| `quota` | `list:quota` | 空的是「不知道」，不是「没额度」 |
| `models` | `list:text` | ccx 会用它的哪些模型 |
| `doing` | `list:at_work` | 手上的活，含在审的 |
| `handed_to` | `handover`, 可能没有 | 它停着的时候：最近一件转出去的活给了谁 |

### `at_work`

它手上的一件活。

| 字段 | 类型 | 意思 |
|---|---|---|
| `job` | `id` | 哪件 |
| `title` | `text` | 标题 |
| `part` | `word:part` | 在做还是在审 |

### `handover`

一件活换了人。

| 字段 | 类型 | 意思 |
|---|---|---|
| `job` | `id`, 可能没有 | 哪件活；没有就是带着它的这件 |
| `from` | `worker` | 原来是谁 |
| `to` | `worker` | 现在是谁。原来那个要是你点名的，要写明后半段不是它做的 |
| `named` | `flag`, 可能没有 | 原来那个是你点名的 |
| `at` | `time`, 可能没有 | 什么时候 |
| `why` | `text`, 可能没有 | 为什么 |

### `job`

清单里的一行。

| 字段 | 类型 | 意思 |
|---|---|---|
| `id` | `id` | 返工、换人都不变 |
| `rev` | `text` | 状态、文件、检查、审查、收没收、撤没撤一变它就变，时间、花费、额度变了不算；动手时当 seen 传回来 |
| `state` | `word:state` | 状态 |
| `lane` | `word:lane` | 归哪一栏 |
| `proof` | `word:proof` | 几分把握 |
| `title` | `text` | 标题，最多 80 字；什么都不知道时就是编号 |
| `can` | `list:word:action` | 问的这一方现在能做的，别的按钮不要显示 |
| `project` | `id`, 可能没有 | 哪个项目 |
| `proof_why` | `text`, 可能没有 | 为什么是这个把握，一句话 |
| `by` | `worker`, 可能没有 | 谁在做，或最后是谁做的 |
| `reviewer` | `worker`, 可能没有 | 谁审、审过，或打算让谁审 |
| `asked_by` | `text`, 可能没有 | 谁派的，照记录里的名字写，不是证明 |
| `mode` | `word:mode`, 可能没有 | 会不会改文件 |
| `check` | `word:check` | 检查 |
| `review` | `word:review` | 审查 |
| `spent` | `money` | 到现在花了多少，审查和它自带的小帮手都算 |
| `cap` | `usd`, 可能没有 | 花费上限 |
| `changed_at` | `time`, 可能没有 | ccx 最近一次发现这一行变了的时间。第一次看，或更新 ccx 后第一次看，可能每一行都算变过；要知道活什么时候做完，看 `ended_at` |
| `started_at` | `time`, 可能没有 | 开始时间 |
| `ended_at` | `time`, 可能没有 | 结束时间 |
| `step` | `text`, 可能没有 | 现在在干什么，从记录里拼的一句话，不另问 AI |
| `stopping` | `flag`, 可能没有 | 已经叫停，还没停下来 |
| `moved` | `handover`, 可能没有 | 最近一次换人 |
| `need` | `id`, 可能没有 | 等你的那件事 |
| `files` | `number`, 可能没有 | 改了几个文件 |
| `in_folder` | `word:yes_no`, 可能没有 | 改动是不是都在你的项目文件夹里；no 就是最近的还在副本里，你收下才放进来，或者已经撤回 |
| `taken` | `word:taken`, 可能没有 | 你收没收 |
| `undone` | `flag`, 可能没有 | 改动全部撤回了，别再显示成还在。有没撤掉的，这里就不写，in_folder 还是 yes，经过里写明剩下哪些 |
| `as_before` | `flag`, 可能没有 | 和 undone 一起出现：这件活什么都没留下，放回去的文件逐字节比过，和开工前一模一样；git 忽略的文件不看。没有它就别这么说，换行可能不同的文件，经过里会写 |

### `need`

一件等你的事。

| 字段 | 类型 | 意思 |
|---|---|---|
| `id` | `id` | 编号 |
| `kind` | `word:need` | 哪种 |
| `ask` | `text` | 问你什么，一句话 |
| `options` | `list:option` | 能选的答案，用 answer 回，只能从这里选；空的就看 in_words |
| `in_words` | `flag`, 可能没有 | 可以自己写一句，用 answer 回（只认你，不认 AI）。没有这一项、也没有 options：不能在这里回答，看 yourself |
| `project` | `id`, 可能没有 | 哪个项目 |
| `job` | `id`, 可能没有 | 哪件活 |
| `since` | `time`, 可能没有 | 从什么时候起 |
| `why` | `text`, 可能没有 | 为什么要问 |
| `yourself` | `text`, 可能没有 | 只有你能做的那一步，在哪做 |

### `option`

一个可以选的答案。

| 字段 | 类型 | 意思 |
|---|---|---|
| `key` | `text` | 选它就传这个 |
| `say` | `text` | 显示的字 |

### `wish`

你要的。

| 字段 | 类型 | 意思 |
|---|---|---|
| `task` | `text` | 活本身，不带「让谁做」这些话 |
| `to` | `worker`, 可能没有 | 谁做 |
| `reviewer` | `worker`, 可能没有 | 谁审。和做的是同一家时 plan 会反问，不会悄悄不审 |
| `no_review` | `flag`, 可能没有 | 不另请人审；AI 这么要求不算 |
| `not_these` | `list:text`, 可能没有 | 别用哪几家 |
| `split` | `flag`, 可能没有 | 拆，或不拆 |
| `pace` | `word:pace`, 可能没有 | 快、省，还是最好 |
| `mode` | `word:mode`, 可能没有 | 会不会改文件 |
| `check` | `text`, 可能没有 | 你登记过的检查的名字，不能是命令 |
| `tell_first` | `flag`, 可能没有 | 先说说打算，等你点头再动手 |

### `tests`

测这个项目的命令。本人点过才跑；背后写的内容变了，要重新点。

| 字段 | 类型 | 意思 |
|---|---|---|
| `state` | `word:tests` | 到哪一步 |
| `cmd` | `text`, 可能没有 | 命令原文 |
| `means` | `text`, 可能没有 | 这条命令背后写的是什么：package.json 里的脚本、Makefile 里的那几行 |
| `files` | `list:text`, 可能没有 | 它会整个用到的文件，比如它跑的脚本。哪个变了都要再点一次，被 Git 忽略的编译产物除外 |
| `all_scripts` | `flag`, 可能没有 | ccx 没法一路看到底：项目里现有的脚本全都算（shell 和批处理文件、Makefile、compose 和 Docker 的文件、package.json 一类里的脚本） |
| `moved` | `list:text`, 可能没有 | state 是 changed 时：哪些和点的时候不一样 |
| `where` | `text`, 可能没有 | 在哪个文件里找到的 |
| `ask` | `need`, 可能没有 | 点一条或自己写一条，用 answer 回，再调一次 plan。它不进清单。没有这一项：在这里分不清是本人还是 AI |

### `plan`

开工前说清楚的那一行。

| 字段 | 类型 | 意思 |
|---|---|---|
| `id` | `id` | 开工时传它 |
| `project` | `project` | 哪个项目 |
| `title` | `text` | 标题 |
| `mode` | `word:mode` | 会不会改文件 |
| `by` | `worker` | 谁做 |
| `why` | `word:why` | 为什么是它 |
| `why_say` | `text`, 可能没有 | 同一个意思，写成一句带数字的话 |
| `reviewer` | `worker`, 可能没有 | 谁审；没有就看 why_review |
| `why_review` | `word:why_review` | 为什么由它审，或为什么不审 |
| `check` | `text`, 可能没有 | 做完后 ccx 跑哪个检查，写它的名字；没有就是不跑，ccx 自己什么都不测 |
| `tests` | `tests`, 可能没有 | 测这个项目的命令；会改文件、又没点名检查时才有 |
| `cost` | `money` | 大概花多少，不算审查 |
| `why_cost` | `word:why_cost` | 这个数怎么来的，或为什么没有 |
| `cost_low` | `usd`, 可能没有 | why_cost 是 earlier 时：有四分之一的次数比这个少 |
| `cost_high` | `usd`, 可能没有 | why_cost 是 earlier 时：有四分之一的次数比这个多 |
| `cost_runs` | `number`, 可能没有 | why_cost 是 earlier 时：看的是最近几次；同一件活接着做算另一次 |
| `can_undo` | `word:yes_no` | 做完能不能撤回 |
| `notes` | `list:word:note` | 开工前要知道的 |
| `same_as` | `id`, 可能没有 | notes 里有 same_running 或 same_done 时：那件活。先问一句要不要再做一遍 |
| `until` | `time` | 过了这个时间要重新算 |

### `spending`

今天花了多少，那台电脑上所有项目加起来。

| 字段 | 类型 | 意思 |
|---|---|---|
| `day` | `text` | 哪天，按那台电脑的时间 |
| `spent` | `money` | 今天 ccx 派出去的全部 |

### `beginning`

派到后台、还没有第一条记录的活。

| 字段 | 类型 | 意思 |
|---|---|---|
| `id` | `id` | 有了记录后用的编号 |
| `project` | `id` | 哪个项目；可能还不在 projects 里 |
| `gone` | `flag`, 可能没有 | 进程已经退出，没留下记录：先看看有没有动过东西，再决定要不要重派 |

### `counts`

每栏几件，没传的也算。

| 字段 | 类型 | 意思 |
|---|---|---|
| `needs_you` | `number` | 等你 |
| `doing` | `number` | 在做 |
| `reviewing` | `number` | 在审 |
| `ended` | `number` | 结束的 |

### `file`

改动的一个文件。

| 字段 | 类型 | 意思 |
|---|---|---|
| `path` | `text` | 在项目里的路径 |

### `finding`

查出的一个问题。

| 字段 | 类型 | 意思 |
|---|---|---|
| `say` | `text` | 什么问题 |
| `found_by` | `worker`, 可能没有 | 谁查出的；没有就是检查查出的 |
| `must` | `flag`, 可能没有 | 是不是非改不可 |
| `fixed` | `word:yes_no` | 改好没有；后来的检查或审查说好了才算 yes |

### `event`

一件活里的一步。

| 字段 | 类型 | 意思 |
|---|---|---|
| `what` | `word:step` | 发生了什么 |
| `who` | `word:who` | 从哪来的 |
| `say` | `text` | 一句话 |
| `at` | `time`, 可能没有 | 什么时候 |
| `by` | `worker`, 可能没有 | 哪个 AI |
| `ok` | `flag`, 可能没有 | 顺不顺利；没有就是谈不上或不知道 |

### `session`

它干活的一段对话。

| 字段 | 类型 | 意思 |
|---|---|---|
| `agent` | `text` | 哪家的 |
| `id` | `text` | 在那家的编号 |

### `view`

一家 AI 对结果的看法，不是你的决定。

| 字段 | 类型 | 意思 |
|---|---|---|
| `by` | `text` | 哪家 |
| `ok` | `flag` | 赞成还是反对 |
| `say` | `text`, 可能没有 | 为什么 |

### `done`

一次动作的结果。

| 字段 | 类型 | 意思 |
|---|---|---|
| `did` | `flag` | 办了。只有带 confirm 时才会是否：还没办，等你确认。办不了的回 error |
| `say` | `text` | 一句话 |
| `job` | `job`, 可能没有 | 这件活现在的样子 |
| `confirm` | `confirm`, 可能没有 | 还差哪步确认 |

### `confirm`

还差的一次确认。

| 字段 | 类型 | 意思 |
|---|---|---|
| `token` | `text` | 确认时传它。只办一次，再传就是问结果 |
| `kind` | `word:confirm` | 点一下，还是要本人确认。从网页开工不会再要点一下，刚才点的就算 |
| `state` | `word:confirm_state` | 走到哪了 |
| `say` | `text` | 会发生什么，一字不差 |
| `until` | `time` | 过期时间 |

### `cannot_stop`

一件没停成的活。

| 字段 | 类型 | 意思 |
|---|---|---|
| `job` | `id` | 哪件 |
| `why` | `text` | 为什么 |
| `yourself` | `text`, 可能没有 | 你自己怎么停 |

## 固定的词

### `word:why`

为什么是它。以后可能加词。

| 词 | 意思 |
|---|---|
| `named` | 你点名的 |
| `small` | 小活 |
| `big` | 大活、要紧的活 |
| `read` | 只看不改 |
| `best_placed` | 有额度，这类活做得好 |
| `only_one` | 现在只有它能干 |

### `word:acceptance_hint`

验收交付前的建议。以后可能加词。

| 词 | 意思 |
|---|---|
| `ready` | 可以判断是否验收 |
| `verify` | 先核对验证结果 |
| `coverage` | 先核对测试覆盖了哪些改动 |
| `edited_tests` | 先核对已有测试的改动 |

### `word:why_review`

为什么由它审，或为什么不审。以后可能加词。

| 词 | 意思 |
|---|---|
| `named` | 你点名的 |
| `big` | 大改动要别家审 |
| `if_big` | 改动小就不另请人审，大了才由这家审 |
| `no_check` | 没有检查能说明做得对不对，所以小改动也审 |
| `always` | 你设了每次都审 |
| `small` | 小改动不另请人审 |
| `told_not_to` | 你说不用审 |
| `read` | 不改文件 |
| `no_git` | 项目没用 Git，ccx 没法把改了什么拿给别家审 |
| `none_free` | 现在没有别家能审 |
| `same_company` | 只有同一家能审，不算审过 |

### `word:why_cost`

大概花多少是怎么来的，或为什么没有。以后可能加词。

| 词 | 意思 |
|---|---|
| `expected` | 按这件活的难度估的 |
| `earlier` | 看这个模型最近几次花了多少 |
| `too_few` | 这个模型以前干过的次数太少，看不出来 |
| `no_price` | ccx 没有这个模型的单价 |

### `word:note`

开工前要知道的。以后可能加词。

| 词 | 意思 |
|---|---|
| `quota_low` | 你要的那家额度不多了 |
| `quota_out` | 你要的那家没额度了 |
| `signed_out` | 要干活的那家在这台电脑上没登录 |
| `first_change` | 这个项目还没让 AI 改过；你点开工就是同意，以后这个项目不再问。AI 被告知不往远端推；ccx 也会尽量挡住平常的 git push，干完再核对远端主线动没动，但堵不死存心绕过的 |
| `first_typed` | 这个项目还没让 AI 改过，从这里开工分不清是不是你本人同意：要先在终端输入开工时给你的那一行 |
| `no_undo` | 做完撤不回 |
| `cost_unknown` | 说不准要花多少 |
| `not_split` | 你要拆开做：ccx 还不会拆，由一家全做 |
| `says_first` | 这次它只说打算，不动文件；你同意了再接着做 |
| `same_running` | 同一句话的一件活正在做，看 same_as。开工就是在它旁边再做一遍 |
| `same_done` | 一天之内已经用同一句话派过一件，看 same_as。开工就是再做一遍 |

### `word:pace`

这次你最看重什么。以后可能加词。

| 词 | 意思 |
|---|---|
| `fast` | 快 |
| `cheap` | 省 |
| `best` | 最好 |

### `word:part`

在这件活里干什么。以后可能加词。

| 词 | 意思 |
|---|---|
| `does` | 做 |
| `reviews` | 审 |

### `word:state`

一件活的状态。以后可能加词。

| 词 | 意思 |
|---|---|
| `running` | 正在做 |
| `needs_the_person` | 还没开始，要你先点头 |
| `done` | 做完了，而且 `proof` 是 `reviewed` |
| `said_done` | 干活的 AI 说做完了，凭据还不够；缺什么看 proof |
| `partial` | 它自己说只做了一部分 |
| `blocked` | 做不下去，或者在等你回答（看 need） |
| `failed` | 没做成 |
| `check_failed` | 检查没过 |
| `review_found_problems` | 审的人查出问题，还没改好 |
| `stopped` | 被叫停，或到了花费上限 |
| `interrupted` | 中途断了 |
| `not_started` | 没跑 |
| `unreadable` | 记录读不出来，别的都说不准 |

### `word:lane`

清单里归哪一栏，也是清单的先后。不会再加词。

| 词 | 意思 |
|---|---|
| `needs_you` | 有事等你（带着 need） |
| `doing` | 在做 |
| `reviewing` | 在检查、在审 |
| `ended` | 结束了，不管你收没收 |

### `word:proof`

这个结果有几分把握。ccx 从记录里算，不听 AI 自己说；两个都合适时，算排在前面的那个。以后可能加词。

| 词 | 意思 |
|---|---|
| `not_yet` | 还没做完 |
| `unknown` | 记录里看不出来 |
| `unfinished` | 没做完就结束了：被停、断了、卡住、只做了一部分、没做成 |
| `failed` | 检查或审查查出问题，还没改好 |
| `not_tested` | 没核实：过了的检查，拿掉这次改动照样过（`reached` 是 `no`），别家审过也算这个。这不是失败，只整理代码时很正常：看过没问题就收下。或者检查的报告里有测试失败，命令却正常结束了（`check` 是 `unconfirmed`）：先看失败的那条。是哪一种，看 `proof_why` |
| `not_reviewed` | 这样的改动该由别家审，还没有算数的审查；检查过了、或者是你说不用审的，也算这个 |
| `reviewed` | 别家审过并通过。测试跑没跑过它不管，看 `check` |
| `own_word` | 没有别家审过，是它自己说做完。检查过没过看 `check`，有没有测到改的地方看 `reached` |

### `word:reached`

过了的检查有没有测到改的地方。ccx 在副本里把改动拿掉，再跑一遍看。以后可能加词。

| 词 | 意思 |
|---|---|
| `yes` | 测到了：拿掉改动它就不过 |
| `no` | 没测到：拿掉改动它照样过 |
| `unknown` | 没看出来 |

### `word:check`

ccx 自己跑的检查。以后可能加词。

| 词 | 意思 |
|---|---|
| `not_yet` | 有，还没跑 |
| `passed` | 过了 |
| `self_checked` | 过了，但测试是它自己写的 |
| `unconfirmed` | 没核实：没跑测试、看不出跑没跑，或报告里说有测试没过，要有人看过才算 |
| `weak` | 过了，但说明不了什么 |
| `failed` | 没过 |
| `broken` | 命令没测到东西 |
| `missing` | 没有安排检查 |
| `unknown` | 不知道 |

### `word:review`

另一家 AI 的审查。以后可能加词。

| 词 | 意思 |
|---|---|
| `not_yet` | 会审，或正在审 |
| `passed` | 别家审过，没查出问题。它有没有真跑，记录里没有 |
| `not_independent` | 通过了，但审的是同一家，或者审的人自己也写过一部分：不算审过 |
| `part` | 通过了，但只看了最后一段改动：中间有人改过或提交过，那之前改的没审到 |
| `issues` | 查出问题 |
| `skipped` | 按规则不用审（小改动、没改动） |
| `not_run` | 该审没审成 |
| `missing` | 没安排审，也不是按规则免的 |
| `unknown` | 不知道 |

### `word:yes_no`

是、否、不知道；「不知道」不许当成前两个。不会再加词。

| 词 | 意思 |
|---|---|
| `yes` | 是 |
| `no` | 否 |
| `unknown` | 不知道 |

### `word:mode`

会不会改文件。不会再加词。

| 词 | 意思 |
|---|---|
| `read` | 只看不改 |
| `write` | 会改文件 |

### `word:need`

等你的是哪种事。以后可能加词。

| 词 | 意思 |
|---|---|
| `look` | 项目里带的设置要先看一眼 |
| `question` | 干活的 AI 有事问你。答的话只带回给它，不等于批准什么 |
| `out_of_quota` | 没有一家有额度能接 |
| `sign_in` | 有一家要你登录或设好 |
| `cap` | 到了花费上限 |
| `only_you` | 有 AI 想做只有你能定的事。有 options 就从里面选；没有的话，同意就照 yourself 做 |
| `tests` | 只出现在打算的 tests 里：用哪条命令测这个项目，本人点一次 |
| `unclear` | 只出现在 plan 的回答里：照原样办不了，或认不准哪个项目 |

### `word:tests`

测这个项目的命令，ccx 知道到哪一步。以后可能加词。

| 词 | 意思 |
|---|---|
| `agreed` | 本人点过，做完就跑 |
| `changed` | 本人点过，但背后写的内容变了，再点一次之前不跑 |
| `found` | 找到了，还没人点，不跑 |
| `none` | 没找到，不等于没有 |

### `word:action`

问的这一方现在能对这件活做什么。以后可能加词。

| 词 | 意思 |
|---|---|
| `stop` | 停下 |
| `accept` | 收下或不收 |
| `go_on` | 再改改、接着做、换一家做 |
| `undo` | 撤回 |
| `bring_back` | 把撤回的找回来 |
| `answer` | 回答它在等的事 |

### `word:taken`

你收没收。不会再加词。

| 词 | 意思 |
|---|---|
| `yes` | 收下了 |
| `unreviewed` | 没审你就收了，后来审得怎样看 review |
| `no` | 没收 |

### `word:files_from`

文件清单从哪来。以后可能加词。

| 词 | 意思 |
|---|---|
| `record` | ccx 比过前后 |
| `now` | 按文件夹现在的样子，后来的改动也可能算进去了 |
| `own_word` | AI 自己列的 |

### `word:step`

一件活里的一步。以后可能加词。

| 词 | 意思 |
|---|---|
| `wrote` | 写 |
| `handed_over` | 换人接手 |
| `checked` | 检查 |
| `reviewed` | 审查 |
| `fixed` | 返工 |
| `stopped` | 停了或断了 |
| `taken` | 你收下了 |
| `turned_down` | 你没收 |
| `undone` | 撤回了；ok 是否，就是没撤全 |

### `word:text_of`

哪种长内容。以后可能加词。

| 词 | 意思 |
|---|---|
| `diff` | 改动原文 |
| `answer` | 完整回答 |
| `check` | 检查打印的 |
| `review` | 完整审查 |

### `word:list`

第一屏的几块。以后可能加词。

| 词 | 意思 |
|---|---|
| `projects` | 项目 |
| `agents` | 各家 AI |
| `spend` | 花费 |
| `jobs` | 清单 |
| `needs` | 等你的事 |

### `word:confirm`

怎么确认。不会再加词。

| 词 | 意思 |
|---|---|
| `tap` | 在显示的内容上点一下。防的是手滑，防不了这台电脑上的 AI |
| `person` | 电脑核对是你本人（PIN、指纹、脸） |

### `word:confirm_state`

确认走到哪了。以后可能加词。

| 词 | 意思 |
|---|---|
| `yours` | 等你点 |
| `asked` | 那台电脑的屏幕上正在问，拿同一个 token 再问结果 |
| `refused` | 没通过，什么都没做 |
| `not_built` | 那台电脑还不会核对本人，所以办不了，也没有命令能绕过去 |

### `word:error`

为什么没办成；除了 unsure，都是什么也没做。以后可能加词。

| 词 | 意思 |
|---|---|
| `bad_request` | 写得不对，或这个 request_id 已经用在别的事上 |
| `not_found` | 没有这个项目、活或事 |
| `not_allowed` | 这个调用方不能做这件事 |
| `changed` | 已经不是你看到的样子了，再看一次 |
| `cannot` | 照现在的情况办不了，原因在 say 里：文件后来又改过、没存过副本等等 |
| `busy` | 正有别的改动，过一会儿再试 |
| `secret` | 里面像是有密钥，没存也没往外传 |
| `unreadable` | 记录读不出来，或者刚派出去的活还没有记录，看 `say` |
| `unsure` | 说不准办没办成，拿同一个 request_id 再发一次就知道 |
| `not_built` | 写好了格式，还没做出来 |

### `word:who`

这一步从哪来的，按 ccx 看得到的说，不能证明是谁。以后可能加词。

| 词 | 意思 |
|---|---|
| `ai` | AI |
| `ccx` | ccx 自己 |
| `page` | 在 ccx 的网页上点的 |
| `line` | 那台电脑上敲的命令，可能是你，也可能是 AI |
| `unknown` | 没记 |

### `word:stage`

一个调用还会不会变。不会再加词。

| 词 | 意思 |
|---|---|
| `trial` | 试用：哪一版都可能变 |
| `settled` | 正式：有的不会变 |

<!-- end -->

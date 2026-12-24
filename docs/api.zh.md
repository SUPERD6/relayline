# 统一接口

[English](api.md) · 中文 · 第 1 版。**试用中，还没做出来**：照它写页面和模块可以，它还可能改。

命令行、AI 对话里的 MCP 工具、网页，以后都从这一个口问 ccx、叫 ccx 办事。同一件活做成什么样、谁做的、花了多少、有几分把握，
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
| 命令行 | `ccx api v1 look '{"lane": "doing"}'`；`ok` 时退出码是 0，否则是 1 |
| 网页 | `POST /api/v1/look`，正文是同一段 JSON，`X-CCX-Token` 里带页面的钥匙。只要 ccx 回答了就是 HTTP 200，办没办成看 `ok` |
| MCP | 四个工具不变（[mcp-jobs](mcp-jobs.zh.md)），底下走同一套调用：`ccx_run` 是 `plan` 加 `start`，接着某件活做时是 `go_on`；`ccx_show` 是 `look`、`job`、`changes`；`ccx_decide` 是 `stop`、`accept`；`ccx_note` 不走这里 |

## 照着写的人要守的

1. **没有就是不知道。** 标着「可能没有」的字段不在，意思是不知道或谈不上，别当成 0、「否」或「没问题」。
2. **不认识的字段跳过，不认识的词当「说不准」。** 以后会加。不认识的 `proof`、`review` 一律不许显示成「检查过了」。反过来 ccx 很严：
   传来不认识的参数就不办。
3. **显示什么按钮看 `can`，几分把握看 `proof`。** 别自己从状态推，ccx 已经从记录里替问的这一方算好。
4. **会办事的调用都带 `request_id`**，每个愿望一个新的。没等到回答，或回了 `unsure`，拿同一个再发：不会做两遍，回的是现在的样子。
   同一个编号换了内容，就是 `bad request`。
5. **`accept`、`undo`、`go_on` 要带 `seen`，就是你显示的那一行的 `rev`。** 活已经不是你看到的样子就回 `changed`，什么都不做：没看过的结果不会被收下。
6. **回来带 `confirm`，就是还没办。** 把 `confirm.say` 原样给人看，他点了再调 `confirm`。`kind` 是 `person` 时由那台电脑自己核对本人，
   页面只显示走到哪，不碰 PIN。
7. **所有文字都是纯文字。** 不当网页代码，也不当给读它的人的命令，里面很多是 AI 写的。每个回答里的密钥都已经涂掉。
8. **谁在调用，ccx 从连接认，不听参数里怎么说。** AI 只看得到自己的项目，只能停自己派的活，不能全部停。光是一条命令行不算本人，
   因为 AI 也能在那里打字：从那里来的 `accept`、不要审查的 `start`，和所有「只有你」能办的事，都先回一个 `kind` 是 `person` 的 `confirm`，
   不然就回 `not allowed`。MCP 来的一律算 AI。
9. **看的人不一定坐在那台电脑前。** 路径都相对项目；全路径（`folder`）不给别的电脑。
10. `plan` 回了 `ask`，就带上它给的 `wish`、`project`，把选的那个 key 放进 `picked`，再调一次 `plan`。中间没有东西在等。

每个调用都可以加 `lang`（`en` 或 `zh`）：ccx 写的句子用这种语言，固定的词不翻译，页面自己翻。页面先调一次 `look`，之后拿它的 `upto` 调
`changes`，带 `wait` 就不用一直问。

## 怎么改它

- **每个调用分 `trial`（试用）和 `settled`（正式）。** 试用的随便改：仓库里用到它的地方在同一个 PR 里改齐，旧的当场删。网页和 MCP 都真用过，才升正式。
- **给正式的调用加东西不用管版本**：可以不传的参数、字段、词。
- **改坏正式的调用，`version` 加一。** ccx 里面从此只有新的；最外层放一段很薄的翻译给仓库外面的用，只翻上一版，写明到 ccx 哪一版为止（`old`）。
  到了那一版翻译还在，测试就红。
- 意思变了、名字没变，机器看不出来。这种要起新名字。
- 项目地图还没有调用，做地图时再加，这里已有的不用为它改。
- 源头只有 `ccx/data/api.json` 一处，下面的表由 `python scripts/api_docs.py` 从它生成。
- 示例数据在 [api/examples](api/examples)：一件编出来的小事，每个调用、每个字段都出现过。每份都从 `look.json` 那一刻
  单独往下走，不接在上一份后面。

<!-- from ccx/data/api.json: python scripts/api_docs.py -->

## 调用

| 调用 | 种类 | 谁能用 | 阶段 | 意思 |
|---|---|---|---|---|
| [`look`](#look) | 问 | 谁都行 | 试用 | 第一屏：各家在干什么、额度、花费、清单、等你的事。不调模型 |
| [`changes`](#changes) | 问 | 谁都行 | 试用 | 从那以后有什么变化。先 look 一次，之后只问它，页面就一直是对的 |
| [`job`](#job) | 问 | 谁都行 | 试用 | 一件活的详情 |
| [`text`](#text) | 问 | 谁都行 | 试用 | 一件活的长内容，分段取 |
| [`plan`](#plan) | 问 | 谁都行 | 试用 | 一句话变成开工前那一行，不会开工 |
| [`start`](#start) | 办 | 谁都行 | 试用 | 照开工前那一行开工，一样不差。那家现在不能用了、或过了时间，就回 changed，不开工。按规则要你点头时：你自己开的回 confirm，AI 开的先成一件等着的活，带 need |
| [`go_on`](#go_on) | 办 | 谁都行 | 试用 | 再改改、再说一句、换一家接着做。编号不变，后面几轮的编号也认得出是这件 |
| [`stop`](#stop) | 办 | 谁都行 | 试用 | 停一件、停一个项目、全部停，在排队的也停，从不要求本人确认。该停的每一件都在三张单子里的一张上 |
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
| `fresh` | `flag`, 可能没有 | 让各家自己的命令再报一次额度 |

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
| `again` | `list:word:list` | 第一屏还有哪几块变了，用 look 的 only 再要一次。里面有 jobs，就是 since 太旧了，清单也要重新要 |
| `upto` | `text` | 下次传它 |
| `more` | `flag` | 还有，马上再问 |

<a id="job"></a>

### job

一件活的详情。

传什么：

| 字段 | 类型 | 意思 |
|---|---|---|
| `id` | `id`, 可能没有 | 哪件 |
| `request_id` | `text`, 可能没有 | 或者：你这个 request_id 开的那件 |

回什么：

| 字段 | 类型 | 意思 |
|---|---|---|
| `job` | `job` | 清单那一行 |
| `asked` | `text`, 可能没有 | 当时那句话 |
| `heard` | `heard`, 可能没有 | 它听成了什么 |
| `said` | `text`, 可能没有 | 干活的 AI 自己怎么说，不算凭据 |
| `did` | `list:text`, 可能没有 | 改了哪几处，它列了才有 |
| `because` | `text`, 可能没有 | 为什么这么改，它说了才有 |
| `problem` | `text`, 可能没有 | 没做成的原因 |
| `why_review` | `word:why_review`, 可能没有 | 为什么审，或为什么没审 |
| `files` | `list:file`, 可能没有 | 最多列 200 个，总数看 job.files；没有是「不知道」，不是「没改」 |
| `files_from` | `word:files_from`, 可能没有 | 文件清单从哪来 |
| `check_ran` | `text`, 可能没有 | 跑的是哪个检查 |
| `findings` | `list:finding` | 查出的问题，改好没改好都列 |
| `reviewer_said` | `text`, 可能没有 | 审的人怎么说 |
| `views` | `list:view` | 别的 AI 的看法 |
| `steps` | `list:event` | 经过，按时间 |
| `folder` | `text`, 可能没有 | 它干活用的副本；从别的电脑、手机来问的不给 |
| `sessions` | `list:session` | 它干活的那几段对话，最近的在前 |
| `expected` | `money`, 可能没有 | 开工前估的 |

<a id="text"></a>

### text

一件活的长内容，分段取。

传什么：

| 字段 | 类型 | 意思 |
|---|---|---|
| `id` | `id` | 哪件 |
| `what` | `word:text_of` | 要哪种 |
| `from` | `number`, 可能没有 | 从第几个字起 |

回什么：

| 字段 | 类型 | 意思 |
|---|---|---|
| `text` | `text` | 最多 2 万字 |
| `next` | `number`, 可能没有 | 还有，下次从这里起 |

<a id="plan"></a>

### plan

一句话变成开工前那一行，不会开工。

传什么：

| 字段 | 类型 | 意思 |
|---|---|---|
| `text` | `text` | 你说的话 |
| `wish` | `wish`, 可能没有 | 手点的要求，比话里听出来的优先。改主意时，把上次回来的 wish 改一项或删一项，整份送回来 |
| `project` | `id`, 可能没有 | 亲手选的，或上次回来的，比话里的优先 |
| `open` | `id`, 可能没有 | 页面上开着的项目，话里没提项目时才用它 |
| `picked` | `text`, 可能没有 | ask 的选项里你选了哪个，连同那次回来的 wish、project 一起送 |

回什么：

| 字段 | 类型 | 意思 |
|---|---|---|
| `wish` | `wish` | 听成了什么，整份 |
| `project` | `id`, 可能没有 | 哪个项目，认准了才有 |
| `plan` | `plan`, 可能没有 | 要显示的那一行；没有就要先回答 ask |
| `ask` | `need`, 可能没有 | 没听懂或认不准：选一个，带 picked 再调一次 plan。它不进清单，也没有活在等它 |

<a id="start"></a>

### start

照开工前那一行开工，一样不差。那家现在不能用了、或过了时间，就回 changed，不开工。按规则要你点头时：你自己开的回 confirm，AI 开的先成一件等着的活，带 need。

传什么：

| 字段 | 类型 | 意思 |
|---|---|---|
| `plan` | `id` | 哪一份 |
| `request_id` | `text` | 你编的号 |

回什么：

| 字段 | 类型 | 意思 |
|---|---|---|
| `done` | `done` | 带上这件活 |

<a id="go_on"></a>

### go_on

再改改、再说一句、换一家接着做。编号不变，后面几轮的编号也认得出是这件。

传什么：

| 字段 | 类型 | 意思 |
|---|---|---|
| `job` | `id` | 哪件 |
| `seen` | `text` | 你看到的 rev |
| `say` | `text`, 可能没有 | 改什么；不写就从断的地方接着 |
| `to` | `worker`, 可能没有 | 换谁、换哪个模型；不写就是原来那家、原来那段对话 |
| `reviewer` | `worker`, 可能没有 | 换谁审 |
| `mode` | `word:mode`, 可能没有 | 换成会改文件，或只看：先看后改时用 |
| `check` | `text`, 可能没有 | 换个检查，写它的名字 |
| `request_id` | `text` | 你编的号 |

回什么：

| 字段 | 类型 | 意思 |
|---|---|---|
| `done` | `done` | 带上这件活 |

<a id="stop"></a>

### stop

停一件、停一个项目、全部停，在排队的也停，从不要求本人确认。该停的每一件都在三张单子里的一张上。

传什么：

| 字段 | 类型 | 意思 |
|---|---|---|
| `job` | `id`, 可能没有 | 停这一件。三样只给一样；一样都没给就不办，绝不当成全部停 |
| `project` | `id`, 可能没有 | 停这个项目的 |
| `all` | `flag`, 可能没有 | 填 true 才是全部停 |
| `request_id` | `text` | 你编的号 |

回什么：

| 字段 | 类型 | 意思 |
|---|---|---|
| `stopped` | `list:id` | 已经停了的 |
| `stopping` | `list:id` | 叫停了，还没停下来的 |
| `failed` | `list:cannot_stop` | 没停成的；你点名的那件本来就结束了，也写在这里 |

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
| `request_id` | `text` | 你编的号 |

回什么：

| 字段 | 类型 | 意思 |
|---|---|---|
| `done` | `done` | 带上这件活 |

<a id="undo"></a>

### undo

撤回一件活的改动。先存一份，带 back 就是找回来。

传什么：

| 字段 | 类型 | 意思 |
|---|---|---|
| `job` | `id` | 哪件 |
| `seen` | `text` | 你看到的 rev |
| `back` | `flag`, 可能没有 | 填 true 就是把撤回的找回来 |
| `request_id` | `text` | 你编的号 |

回什么：

| 字段 | 类型 | 意思 |
|---|---|---|
| `done` | `done` | 撤不回的写在 say 里 |

<a id="answer"></a>

### answer

回答一件等你的事。

传什么：

| 字段 | 类型 | 意思 |
|---|---|---|
| `need` | `id` | 哪件事 |
| `option` | `text`, 可能没有 | 选了哪个；不选就用 say 回答 |
| `say` | `text`, 可能没有 | 你自己的话 |
| `request_id` | `text` | 你编的号 |

回什么：

| 字段 | 类型 | 意思 |
|---|---|---|
| `done` | `done` | 有活就带上 |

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

## 对象

### `envelope`

每个回答外面的一层。

| 字段 | 类型 | 意思 |
|---|---|---|
| `version` | `number` | 接口是第几版 |
| `at` | `time` | 什么时候做的 |
| `ok` | `flag` | 否：没办成，看 error |
| `data` | `out`, 可能没有 | 办成了，这里是结果 |
| `error` | `problem`, 可能没有 | 没办成的原因 |
| `made_up` | `flag`, 可能没有 | 练习用的假数据，要写明 |

### `asked`

每个调用都可以另外带上的。

| 字段 | 类型 | 意思 |
|---|---|---|
| `lang` | `text`, 可能没有 | en 或 zh，ccx 写的句子用哪种语言；不写就按你的设置 |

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
| `folder` | `text`, 可能没有 | 文件夹；从别的电脑、手机来问的不给 |
| `last_at` | `time`, 可能没有 | 最近一次有动静 |
| `git` | `flag`, 可能没有 | 是不是 Git 仓库 |
| `open` | `number`, 可能没有 | 没结束的活有几件 |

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
| `unpriced` | `number`, 可能没有 | 有几步不知道价钱、没算进去 |

### `quota`

一家的一个额度窗口。

| 字段 | 类型 | 意思 |
|---|---|---|
| `minutes` | `number`, 可能没有 | 多长一个窗口，300 是五小时，10080 是一周 |
| `models` | `text`, 可能没有 | 只管这一组模型 |
| `left_pct` | `number`, 可能没有 | 还剩百分之几；没有就是不知道，读完之后又重置过也算不知道 |
| `resets_at` | `time`, 可能没有 | 几点重置 |
| `read_at` | `time` | 几点读的 |
| `old` | `flag` | 读数太旧，不能当准 |

### `agent`

那台电脑上的一家 AI。

| 字段 | 类型 | 意思 |
|---|---|---|
| `agent` | `text` | 在 ccx 里的名字 |
| `name` | `text`, 可能没有 | 给人看的名字 |
| `installed` | `flag` | 装了没有 |
| `version` | `text`, 可能没有 | 版本 |
| `signed_in` | `word:yes_no` | 登录了没有 |
| `usable` | `word:yes_no` | 现在能不能接活 |
| `last` | `flag` | 没别家能干时才用它：额度不多，或用得太快 |
| `why` | `text` | 一句话说为什么 |
| `fix` | `text`, 可能没有 | 你可以怎么办 |
| `back_at` | `time`, 可能没有 | 几点恢复 |
| `quota` | `list:quota` | 空的是「不知道」，不是「没额度」 |
| `no_new_work_below` | `number`, 可能没有 | 剩百分之几就不再派新活给它 |
| `stops_below` | `number`, 可能没有 | 剩百分之几就存好停下 |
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
| `asked_by` | `text`, 可能没有 | 谁派的，user 是你 |
| `mode` | `word:mode`, 可能没有 | 会不会改文件 |
| `check` | `word:check` | 检查 |
| `review` | `word:review` | 审查 |
| `owed` | `owed`, 可能没有 | 欠着审查时才有 |
| `spent` | `money` | 到现在花了多少，审查和它自带的小帮手都算 |
| `cap` | `usd`, 可能没有 | 花费上限 |
| `changed_at` | `time`, 可能没有 | 这一行最近一次变的时间 |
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

### `owed`

还欠着的审查。

| 字段 | 类型 | 意思 |
|---|---|---|
| `since` | `time` | 从什么时候起 |
| `waiting_for` | `list:text` | 在等哪几家 |
| `until` | `time`, 可能没有 | 最早几点恢复 |

### `need`

一件等你的事。

| 字段 | 类型 | 意思 |
|---|---|---|
| `id` | `id` | 编号 |
| `kind` | `word:need` | 哪种 |
| `ask` | `text` | 问你什么，一句话 |
| `options` | `list:option` | 能选的答案；空的就用话回答，或看 yourself |
| `project` | `id`, 可能没有 | 哪个项目 |
| `job` | `id`, 可能没有 | 哪件活 |
| `since` | `time`, 可能没有 | 从什么时候起 |
| `why` | `text`, 可能没有 | 为什么要问 |
| `pieces` | `list:piece`, 可能没有 | 打算怎么拆 |
| `yourself` | `text`, 可能没有 | 只有你能做的那一步，在哪做 |
| `meanwhile` | `text`, 可能没有 | 你没回之前先怎么办 |

### `option`

一个可以选的答案。

| 字段 | 类型 | 意思 |
|---|---|---|
| `key` | `text` | 选它就传这个 |
| `say` | `text` | 显示的字 |
| `means` | `text`, 可能没有 | 选了会怎样 |
| `recommended` | `flag`, 可能没有 | 推荐的，最多一个 |

### `piece`

分工表上的一块。

| 字段 | 类型 | 意思 |
|---|---|---|
| `key` | `text` | 编号 |
| `title` | `text` | 做什么 |
| `by` | `worker`, 可能没有 | 归谁 |
| `may_touch` | `list:text`, 可能没有 | 可以改哪些；没有就是没定 |
| `must_not_touch` | `list:text`, 可能没有 | 不许碰哪些 |
| `done_when` | `text`, 可能没有 | 做到什么样算完 |
| `after` | `list:text`, 可能没有 | 等哪几块做完 |

### `wish`

你说了的要求。

| 字段 | 类型 | 意思 |
|---|---|---|
| `task` | `text`, 可能没有 | 活本身，去掉「让谁做」这些话。带了它就是整份：plan 照它办，不再听 text |
| `to` | `worker`, 可能没有 | 谁做 |
| `reviewer` | `worker`, 可能没有 | 谁审。和做的是同一家时 plan 会反问，不会悄悄不审 |
| `no_review` | `flag`, 可能没有 | 不另请人审；AI 这么要求不算 |
| `with` | `list:worker`, 可能没有 | 拆开做时还有谁一起做 |
| `not_these` | `list:text`, 可能没有 | 别用哪几家 |
| `split` | `flag`, 可能没有 | 拆，或不拆 |
| `insist` | `flag`, 可能没有 | 不值得也要拆 |
| `pace` | `word:pace`, 可能没有 | 快、省，还是最好 |
| `mode` | `word:mode`, 可能没有 | 会不会改文件 |
| `check` | `text`, 可能没有 | 你登记过的检查的名字，不能是命令 |
| `tell_first` | `flag`, 可能没有 | 先说说打算，等你点头再动手 |
| `wait_for` | `list:id`, 可能没有 | 等哪几件做完再开工 |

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
| `pieces` | `list:piece` | 分工表；空的就是不拆 |
| `why_split` | `text`, 可能没有 | 为什么拆或不拆 |
| `cost` | `money` | 大概花多少 |
| `strongest` | `money`, 可能没有 | 全用最强的模型要多少 |
| `cost_from` | `word:cost_from` | 估价的依据 |
| `can_undo` | `word:yes_no` | 做完能不能撤回 |
| `notes` | `list:word:note` | 开工前要知道的 |
| `others` | `list:worker` | 还能换成谁 |
| `until` | `time` | 过了这个时间要重新算 |

### `spending`

今天花了多少，那台电脑上所有项目加起来。

| 字段 | 类型 | 意思 |
|---|---|---|
| `day` | `text` | 哪天，按那台电脑的时间 |
| `spent` | `money` | 今天 ccx 派出去的全部 |
| `cap` | `usd`, 可能没有 | 一天的上限，没有就是没设 |
| `left` | `usd`, 可能没有 | 上限里还剩多少，正在做的活可能要用的已经扣掉 |
| `job_cap` | `usd`, 可能没有 | 一件的上限 |
| `by_agent` | `list:share` | 各家各花多少 |

### `share`

一家花了多少。

| 字段 | 类型 | 意思 |
|---|---|---|
| `agent` | `text` | 哪家 |
| `spent` | `money` | 多少 |

### `counts`

每栏几件，没传的也算。

| 字段 | 类型 | 意思 |
|---|---|---|
| `needs_you` | `number` | 等你 |
| `doing` | `number` | 在做 |
| `reviewing` | `number` | 在审 |
| `ended` | `number` | 结束的 |

### `heard`

干活的 AI 开工第一句，说它听成了什么。

| 字段 | 类型 | 意思 |
|---|---|---|
| `say` | `text` | 它听成了什么 |
| `done_when` | `text`, 可能没有 | 打算做到什么样算完 |

### `file`

改动的一个文件。

| 字段 | 类型 | 意思 |
|---|---|---|
| `path` | `text` | 在项目里的路径 |
| `change` | `word:change`, 可能没有 | 怎么变的 |
| `added` | `number`, 可能没有 | 加了几行 |
| `removed` | `number`, 可能没有 | 删了几行 |

### `finding`

查出的一个问题。

| 字段 | 类型 | 意思 |
|---|---|---|
| `say` | `text` | 什么问题 |
| `found_by` | `worker`, 可能没有 | 谁查出的；没有就是检查查出的 |
| `must` | `flag`, 可能没有 | 是不是非改不可 |
| `fixed` | `word:yes_no` | 改好没有；后来的检查或审查说好了才算 yes |
| `how` | `text`, 可能没有 | 怎么改的；有记录才写，不编 |

### `event`

一件活里的一步。

| 字段 | 类型 | 意思 |
|---|---|---|
| `what` | `word:step` | 发生了什么 |
| `say` | `text` | 一句话 |
| `at` | `time`, 可能没有 | 什么时候 |
| `by` | `worker`, 可能没有 | 谁；没有就是 ccx 或你 |
| `ok` | `flag`, 可能没有 | 顺不顺利；没有就是谈不上或不知道 |

### `session`

它干活的一段对话。

| 字段 | 类型 | 意思 |
|---|---|---|
| `agent` | `text` | 哪家的 |
| `id` | `text` | 在那家的编号 |
| `open` | `text`, 可能没有 | 打开它的命令，在那台电脑上敲 |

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

为什么是它。

| 词 | 意思 |
|---|---|
| `named` | 你点名的 |
| `small` | 小活 |
| `big` | 大活、要紧的活 |
| `read` | 只看不改 |
| `best placed` | 有额度，这类活做得好 |
| `only one` | 现在只有它能干 |

### `word:why_review`

为什么由它审，或为什么不审。

| 词 | 意思 |
|---|---|
| `named` | 你点名的 |
| `big` | 大改动要别家审 |
| `small` | 小改动只跑测试 |
| `told not to` | 你说不用审 |
| `read` | 不改文件 |
| `none free` | 现在没有别家能审，先欠着 |
| `same company` | 只有同一家能审，不算审过 |

### `word:note`

开工前要知道的。

| 词 | 意思 |
|---|---|
| `not worth splitting` | 不值得拆 |
| `quota low` | 你要的那家额度不多了 |
| `quota out` | 你要的那家没额度了 |
| `no undo` | 做完撤不回 |
| `copy first` | 先替你存一份，才能撤回 |
| `can reach outside` | 它碰得到项目外面的文件 |
| `cost unknown` | 说不准要花多少 |

### `word:pace`

这次你最看重什么。

| 词 | 意思 |
|---|---|
| `fast` | 快 |
| `cheap` | 省 |
| `best` | 最好 |

### `word:part`

在这件活里干什么。

| 词 | 意思 |
|---|---|
| `does` | 做 |
| `reviews` | 审 |

### `word:state`

一件活的状态：MCP 工具的那套词，另加两个。

| 词 | 意思 |
|---|---|
| `running` | 正在做 |
| `needs the person` | 还没开始，要你先点头 |
| `done` | 做完了，没查出问题；有几分把握看 proof |
| `partial` | 它自己说只做了一部分 |
| `blocked` | 做不下去，或者在等你回答（看 need） |
| `failed` | 没做成 |
| `check failed` | 检查没过 |
| `review found problems` | 审的人查出问题，还没改好 |
| `stopped` | 被叫停，或到了花费上限 |
| `interrupted` | 中途断了 |
| `not started` | 没跑 |
| `not reviewed yet` | 做完了，还没审，或正在补审。这时叫停，停的只是补审，活还是做完的，审查照旧欠着 |
| `unreadable` | 记录读不出来，别的都说不准 |

### `word:lane`

清单里归哪一栏，也是清单的先后。

| 词 | 意思 |
|---|---|
| `needs you` | 有事等你（带着 need） |
| `doing` | 在做 |
| `reviewing` | 在检查、在审，或欠着没审 |
| `ended` | 结束了，不管你收没收 |

### `word:proof`

这个结果有几分把握。ccx 从记录里算，不听 AI 自己说；两个都合适时，算排在前面的那个。

| 词 | 意思 |
|---|---|
| `not yet` | 还没做完 |
| `unknown` | 记录里看不出来 |
| `unfinished` | 没做完就结束了：被停、断了、卡住、只做了一部分、没做成 |
| `failed` | 检查或审查查出问题，还没改好 |
| `read only` | 本来就不改文件，只有答案，没有改动要证明 |
| `mutual` | 互审：两家各写一半，各审对方那半；不算独立审过 |
| `not reviewed` | 这样的改动该由别家审，还没有算数的审查；检查过了、或者是你说不用审的，也算这个 |
| `checked` | 检查过了：别家审过并通过；或者 ccx 自己跑的检查过了，而且确实跑到了改的那几行，又不是干活的 AI 这次自己写的 |
| `own word` | 只是它自己说做完。检查是它自己写的，或者不知道有没有跑到改的那几行（ccx 现在还不记这个），也算这个 |

### `word:check`

ccx 自己跑的检查。

| 词 | 意思 |
|---|---|
| `not yet` | 有，还没跑 |
| `passed` | 过了 |
| `self_checked` | 过了，但测试是它自己写的 |
| `weak` | 过了，但说明不了什么 |
| `failed` | 没过 |
| `broken` | 命令没测到东西 |
| `missing` | 没有安排检查 |
| `unknown` | 不知道 |

### `word:review`

另一家 AI 的审查。

| 词 | 意思 |
|---|---|
| `not yet` | 会审，或正在审 |
| `passed` | 别家审过，通过了 |
| `not-independent` | 通过了，但审的是同一家，或者审的人自己也写过一部分：不算审过 |
| `mutual` | 互审：各审对方写的那半 |
| `owed` | 该审没人能审，先欠着，ccx 之后自动补 |
| `issues` | 查出问题 |
| `skipped` | 按规则不用审（小改动、没改动） |
| `not-run` | 该审没审成 |
| `missing` | 没安排审，也不是按规则免的 |
| `unknown` | 不知道 |

### `word:yes_no`

是、否、不知道；「不知道」不许当成前两个。

| 词 | 意思 |
|---|---|
| `yes` | 是 |
| `no` | 否 |
| `unknown` | 不知道 |

### `word:mode`

会不会改文件。

| 词 | 意思 |
|---|---|
| `read` | 只看不改 |
| `write` | 会改文件 |

### `word:need`

等你的是哪种事。

| 词 | 意思 |
|---|---|
| `start` | 能不能开工：是 AI 要派的，按规则要你点头；要拆开做时带 pieces |
| `look` | 项目里带的设置要先看一眼 |
| `question` | 干活的 AI 有事问你 |
| `told` | 它说了打算，等你点头 |
| `found late` | 补审查出问题，而你已经收下了 |
| `out of quota` | 没有一家有额度能接 |
| `sign in` | 有一家要你登录或设好 |
| `cap` | 到了花费上限 |
| `unclear` | 只出现在 plan 的回答里：没听懂你的意思 |

### `word:action`

问的这一方现在能对这件活做什么。

| 词 | 意思 |
|---|---|
| `stop` | 停下 |
| `accept` | 收下或不收 |
| `go_on` | 再改改、接着做、换一家做 |
| `undo` | 撤回 |
| `bring back` | 把撤回的找回来 |
| `answer` | 回答它在等的事 |

### `word:taken`

你收没收。

| 词 | 意思 |
|---|---|
| `yes` | 收下了 |
| `unreviewed` | 没审你就收了，后来审得怎样看 review |
| `no` | 没收 |

### `word:change`

文件怎么变的。

| 词 | 意思 |
|---|---|
| `added` | 新加 |
| `changed` | 改过 |
| `removed` | 删掉 |
| `renamed` | 改名 |

### `word:files_from`

文件清单从哪来。

| 词 | 意思 |
|---|---|
| `record` | ccx 比过前后 |
| `now` | 按文件夹现在的样子，后来的改动也可能算进去了 |
| `own word` | AI 自己列的 |

### `word:step`

一件活里的一步。

| 词 | 意思 |
|---|---|
| `wrote` | 写 |
| `handed over` | 换人接手 |
| `checked` | 检查 |
| `reviewed` | 审查 |
| `fixed` | 返工 |
| `stopped` | 停了或断了 |
| `taken` | 你收下了 |
| `turned down` | 你没收 |
| `undone` | 撤回了；ok 是否，就是没撤全 |
| `brought back` | 撤回的又找回来了 |

### `word:text_of`

哪种长内容。

| 词 | 意思 |
|---|---|
| `diff` | 改动原文 |
| `answer` | 完整回答 |
| `check` | 检查打印的 |
| `review` | 完整审查 |

### `word:cost_from`

估价的依据。

| 词 | 意思 |
|---|---|
| `records` | 这台电脑的记录 |
| `defaults` | 自带的估计数 |
| `unknown` | 估不出 |

### `word:list`

第一屏的几块。

| 词 | 意思 |
|---|---|
| `projects` | 项目 |
| `agents` | 各家 AI |
| `spend` | 花费 |
| `jobs` | 清单 |
| `needs` | 等你的事 |

### `word:confirm`

怎么确认。

| 词 | 意思 |
|---|---|
| `tap` | 点一下 |
| `person` | 电脑核对是你本人（PIN、指纹、脸） |

### `word:confirm_state`

确认走到哪了。

| 词 | 意思 |
|---|---|
| `yours` | 等你点 |
| `asked` | 那台电脑的屏幕上正在问，拿同一个 token 再问结果 |
| `refused` | 没通过，什么都没做 |
| `too late` | 超时了，什么都没做 |
| `not built` | 那台电脑还不能核对，say 里有可以去那里敲的命令 |

### `word:error`

为什么没办成；除了 unsure，都是什么也没做。

| 词 | 意思 |
|---|---|
| `bad request` | 写得不对，或这个 request_id 已经用在别的事上 |
| `not found` | 没有这个项目、活或事 |
| `not allowed` | 这个调用方不能做这件事 |
| `changed` | 已经不是你看到的样子了，再看一次 |
| `cannot` | 照现在的情况办不了，原因在 say 里：文件后来又改过、没存过副本等等 |
| `busy` | 正有别的改动，过一会儿再试 |
| `secret` | 里面像是有密钥，没存也没往外传 |
| `unreadable` | 记录读不出来 |
| `unsure` | 说不准办没办成，拿同一个 request_id 再发一次就知道 |
| `not built` | 写好了格式，还没做出来 |

<!-- end -->

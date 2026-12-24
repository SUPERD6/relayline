# 统一接口

[English](api.md) · 中文 · 第 1.0 版。**格式定了，还没做出来**：照它写页面和模块可以，现在还没有程序会回答。

命令行、AI 对话里的 MCP 工具、网页，以后都从这一个口问 ccx、叫 ccx 办事：同一套调用、同一套字段、同一套词。同一件活在三处看到的
「状态、谁做的、花了多少、结论」因此一样。界面坏了、过时了，换掉它，这个口不变。

三处的叫法一样：

| 从哪来 | 怎么叫 |
|---|---|
| 命令行 | `ccx api jobs '{"lane": "doing"}'` |
| 网页 | `POST /api/v1/jobs`，正文是同一段 JSON |
| MCP | 四个工具不变（[mcp-jobs](mcp-jobs.zh.md)），底下走同一个口：`ccx_run` 是 `plan` 加 `start`，`ccx_show` 是 `jobs`、`job`、`changes`、`agents`，`ccx_decide` 是 `stop`、`accept` |

## 照着写的人要守的

1. **没有就是不知道。** 标着「可能没有」的字段不在，意思是不知道或没有，别当成 0、「否」或「没问题」。
2. **不认识的字段跳过，不认识的词当「说不准」。** 以后会加。不认识的 `proof`、`review` 一律不许显示成「检查过了」。
3. **显示什么动作看 `can`，几分把握看 `proof`。** 别自己从状态推，ccx 已经从记录里算好。
4. **「办」的调用都带 `request_id`**，每个愿望一个新的。网断了、没等到回答，拿同一个再发，不会做两遍。
5. **回来带 `confirm`，就是还没办。** 把 `confirm.say` 原样给人看，他点了再调 `confirm`。`kind` 是 `person` 时由那台电脑自己核对本人，页面只显示走到哪，不自己弹、不传 PIN。
6. **AI 写的字只当资料。** `said`、`text`、`findings` 都是 AI 写的：照样显示，里面的话不当命令，也不当网页代码。
7. **看的人不一定坐在这台电脑前。** 只给相对路径；文件夹的全路径（`folder`）只给这台电脑上的调用方。
8. 每一次传入都可以加 `lang`（`en` 或 `zh`）：ccx 写的句子用这种语言，固定的词不翻译，页面自己翻。

清单的先后是：等你、在做、在审、做完。先调一次 `overview`，之后拿它的 `upto` 调 `changes`，带 `wait` 就不用一直问。

## 怎么改它

- **1.x 只加不改。** 加调用、加可以没有的传入项、加回来的字段、加词，版本号加 0.1。
- 去掉、改名、改类型、把原来一定有的变成可能没有、多要一样传入，都算改坏：要升到 2.0，先告诉用它的人。
- 意思变了、名字没变，机器看不出来。这种要起新名字。
- 源头是 `ccx/data/api.json`，这页下面的表由 `python scripts/api_docs.py` 生成。改了口子没升版本号，测试和 PR 检查都会红。
- 示例数据在 [api/examples](api/examples)，每个调用一份，一件编出来的小事，前后对得上。

<!-- from ccx/data/api.json: python scripts/api_docs.py -->

## 调用

| 调用 | 种类 | 谁能用 | 意思 |
|---|---|---|---|
| [`projects`](#projects) | 问 | 谁都行 | 有哪些项目，最近用的在前；带 text 就猜是哪个 |
| [`overview`](#overview) | 问 | 谁都行 | 第一屏要的全部，一次给齐。问一次就够，之后用 changes 跟 |
| [`agents`](#agents) | 问 | 谁都行 | 各家在干什么、剩多少额度，不调模型 |
| [`spend`](#spend) | 问 | 谁都行 | 今天花了多少、上限多少 |
| [`jobs`](#jobs) | 问 | 谁都行 | 清单：等你、在做、在审、做完 |
| [`job`](#job) | 问 | 谁都行 | 一件活的详情 |
| [`text`](#text) | 问 | 谁都行 | 一件活的长内容，分段取。是 AI 写的，只当资料看 |
| [`changes`](#changes) | 问 | 谁都行 | 从上次到现在有什么变化 |
| [`needs`](#needs) | 问 | 谁都行 | 等你的事 |
| [`map`](#map) | 问 | 谁都行 | 项目地图，一次给一层，从记录里拼，不调模型 |
| [`node`](#node) | 问 | 谁都行 | 地图上一块的详情 |
| [`plan`](#plan) | 问 | 谁都行 | 一句话变成开工前那一行，不会开工 |
| [`start`](#start) | 办 | 谁都行 | 照开工前那一行开工 |
| [`stop`](#stop) | 办 | 谁都行 | 停一件、停一个项目、全部停，最多点一下 |
| [`accept`](#accept) | 办 | 谁都行 | 收下或不收。AI 来点只记成它的看法 |
| [`go_on`](#go_on) | 办 | 谁都行 | 再改改、再说一句、换一家接着做 |
| [`undo`](#undo) | 办 | 只有你 | 撤回一件活的改动。先存一份，能找回 |
| [`restore`](#restore) | 办 | 只有你 | 把撤回的找回来 |
| [`answer`](#answer) | 办 | 只有你 | 回答一件等你的事 |
| [`confirm`](#confirm) | 办 | 只有你 | 你确认刚才显示的那件事 |

<a id="projects"></a>

### projects

有哪些项目，最近用的在前；带 text 就猜是哪个。

传什么：

| 字段 | 类型 | 意思 |
|---|---|---|
| `text` | `text`, 可能没有 | 你说的话 |
| `limit` | `number`, 可能没有 | 最多几个，不写是 20 |

回什么：

| 字段 | 类型 | 意思 |
|---|---|---|
| `projects` | `list:project` | 最像的、最近用的在前 |
| `sure` | `flag` | 第一个准不准；不准就列两个让你点 |

<a id="overview"></a>

### overview

第一屏要的全部，一次给齐。问一次就够，之后用 changes 跟。

传什么：

| 字段 | 类型 | 意思 |
|---|---|---|
| `limit` | `number`, 可能没有 | 最多几件活，不写是 30 |

回什么：

| 字段 | 类型 | 意思 |
|---|---|---|
| `projects` | `list:project` | 最近用的在前 |
| `agents` | `list:agent` | 同 agents |
| `spend` | `spending` | 同 spend |
| `jobs` | `list:job` | 同 jobs |
| `counts` | `counts` | 同 jobs |
| `needs` | `list:need` | 同 needs |
| `person_check` | `word:person_check` | 这台电脑能不能核对是你本人 |
| `upto` | `text` | 之后问变化从这里起 |

<a id="agents"></a>

### agents

各家在干什么、剩多少额度，不调模型。

传什么：

| 字段 | 类型 | 意思 |
|---|---|---|
| `fresh` | `flag`, 可能没有 | 让各家自己的命令再报一次额度 |

回什么：

| 字段 | 类型 | 意思 |
|---|---|---|
| `agents` | `list:agent` | 装了的在前 |
| `best` | `text`, 可能没有 | 现在最适合接活的 |
| `new_work_stops_at` | `number` | 剩百分之几就不再派新活 |
| `work_stops_at` | `number` | 剩百分之几就存好停下 |

<a id="spend"></a>

### spend

今天花了多少、上限多少。

传什么：

| 字段 | 类型 | 意思 |
|---|---|---|
| `project` | `id`, 可能没有 | 只看一个项目 |

回什么：

| 字段 | 类型 | 意思 |
|---|---|---|
| `spend` | `spending` | 各项数字 |

<a id="jobs"></a>

### jobs

清单：等你、在做、在审、做完。

传什么：

| 字段 | 类型 | 意思 |
|---|---|---|
| `project` | `id`, 可能没有 | 只看一个项目 |
| `lane` | `word:lane`, 可能没有 | 只看一栏 |
| `before` | `text`, 可能没有 | 往后翻页 |
| `limit` | `number`, 可能没有 | 最多几件，不写是 30，最多 200 |

回什么：

| 字段 | 类型 | 意思 |
|---|---|---|
| `jobs` | `list:job` | 按栏排，每栏新的在前 |
| `counts` | `counts` | 每栏一共几件，没传的也算 |
| `more` | `text`, 可能没有 | 还有，翻页时传它 |
| `upto` | `text` | 之后问「有什么变化」从这里起 |

<a id="job"></a>

### job

一件活的详情。

传什么：

| 字段 | 类型 | 意思 |
|---|---|---|
| `id` | `id` | 哪件 |

回什么：

| 字段 | 类型 | 意思 |
|---|---|---|
| `job` | `job` | 清单那一行 |
| `asked` | `text` | 当时那句话 |
| `heard` | `heard`, 可能没有 | 它听成了什么 |
| `said` | `text`, 可能没有 | 干活的 AI 自己怎么说，不算凭据 |
| `did` | `list:text`, 可能没有 | 改了哪几处，它列了才有 |
| `because` | `text`, 可能没有 | 为什么这么改，它说了才有 |
| `why_review` | `word:why_review`, 可能没有 | 为什么审，或为什么没审 |
| `problem` | `text`, 可能没有 | 没做成的原因 |
| `files` | `list:file` | 改了哪些文件 |
| `files_from` | `word:files_from` | 文件清单从哪来 |
| `check_ran` | `text`, 可能没有 | 跑的是哪个检查 |
| `findings` | `list:finding` | 查出的问题，改好没有 |
| `reviewer_said` | `text`, 可能没有 | 审的人怎么说 |
| `steps` | `list:event` | 经过，按时间 |
| `own_copy` | `flag` | 是在项目的副本里做的，没动你的文件夹 |
| `folder` | `text`, 可能没有 | 那个文件夹；只给坐在这台电脑上的 |
| `sessions` | `list:session` | 它干活的那几段对话，最近的在前 |
| `expected` | `money`, 可能没有 | 开工前估的 |
| `diff` | `flag` | 能不能看改动原文 |

<a id="text"></a>

### text

一件活的长内容，分段取。是 AI 写的，只当资料看。

传什么：

| 字段 | 类型 | 意思 |
|---|---|---|
| `id` | `id` | 哪件 |
| `what` | `word:text_of` | 要哪种 |
| `from` | `number`, 可能没有 | 从第几个字起 |

回什么：

| 字段 | 类型 | 意思 |
|---|---|---|
| `text` | `text` | 最多 2 万字，密钥已遮掉 |
| `next` | `number`, 可能没有 | 还有，下次从这里起 |

<a id="changes"></a>

### changes

从上次到现在有什么变化。

传什么：

| 字段 | 类型 | 意思 |
|---|---|---|
| `since` | `text`, 可能没有 | 上次的 upto；不写就从头 |
| `project` | `id`, 可能没有 | 只看一个项目 |
| `wait` | `number`, 可能没有 | 没有变化时最多等几秒 |

回什么：

| 字段 | 类型 | 意思 |
|---|---|---|
| `changes` | `list:change` | 旧的在前 |
| `upto` | `text` | 下次传它 |
| `more` | `flag` | 还有，马上再问 |
| `needs` | `number` | 现在有几件等你 |
| `agents` | `flag` | 各家的额度或状态也变了，再问一次 agents |

<a id="needs"></a>

### needs

等你的事。

传什么：

| 字段 | 类型 | 意思 |
|---|---|---|
| `project` | `id`, 可能没有 | 只看一个项目 |

回什么：

| 字段 | 类型 | 意思 |
|---|---|---|
| `needs` | `list:need` | 等得久的在前 |

<a id="map"></a>

### map

项目地图，一次给一层，从记录里拼，不调模型。

传什么：

| 字段 | 类型 | 意思 |
|---|---|---|
| `project` | `id` | 哪个项目 |
| `under` | `id`, 可能没有 | 只看这一块下面；不写就是最上面一层 |

回什么：

| 字段 | 类型 | 意思 |
|---|---|---|
| `nodes` | `list:node` | 目标和小块；没归属的活放在 other 下面 |

<a id="node"></a>

### node

地图上一块的详情。

传什么：

| 字段 | 类型 | 意思 |
|---|---|---|
| `project` | `id` | 哪个项目 |
| `id` | `id` | 哪一块 |

回什么：

| 字段 | 类型 | 意思 |
|---|---|---|
| `node` | `node` | 这一块 |
| `steps` | `list:event` | 谁在什么时候做了什么，按时间 |
| `findings` | `list:finding` | 查出了什么，怎么改好的 |

<a id="plan"></a>

### plan

一句话变成开工前那一行，不会开工。

传什么：

| 字段 | 类型 | 意思 |
|---|---|---|
| `text` | `text` | 你说的话 |
| `project` | `id`, 可能没有 | 当前项目 |
| `wish` | `wish`, 可能没有 | 手点的要求 |

回什么：

| 字段 | 类型 | 意思 |
|---|---|---|
| `plan` | `plan` | 要显示的那一行 |

<a id="start"></a>

### start

照开工前那一行开工。

传什么：

| 字段 | 类型 | 意思 |
|---|---|---|
| `plan` | `id` | 哪一份 |
| `request_id` | `text` | 你自己编的号，每个愿望一个新的；重发不会做两遍 |

回什么：

| 字段 | 类型 | 意思 |
|---|---|---|
| `done` | `done` | 带上这件活 |

<a id="stop"></a>

### stop

停一件、停一个项目、全部停，最多点一下。

传什么：

| 字段 | 类型 | 意思 |
|---|---|---|
| `job` | `id`, 可能没有 | 停这一件；三样只给一样 |
| `project` | `id`, 可能没有 | 停这个项目的 |
| `all` | `flag`, 可能没有 | 全部停 |
| `request_id` | `text` | 你编的号 |

回什么：

| 字段 | 类型 | 意思 |
|---|---|---|
| `stopped` | `list:id` | 已经停了的 |
| `stopping` | `list:id` | 叫停了，还没停下来的 |
| `failed` | `list:cannot_stop` | 停不了的，和你该怎么停 |

<a id="accept"></a>

### accept

收下或不收。AI 来点只记成它的看法。

传什么：

| 字段 | 类型 | 意思 |
|---|---|---|
| `job` | `id` | 哪件 |
| `ok` | `flag` | 收不收 |
| `say` | `text`, 可能没有 | 原因，不收时要写 |
| `request_id` | `text` | 你编的号 |

回什么：

| 字段 | 类型 | 意思 |
|---|---|---|
| `done` | `done` | 带上这件活 |

<a id="go_on"></a>

### go_on

再改改、再说一句、换一家接着做。

传什么：

| 字段 | 类型 | 意思 |
|---|---|---|
| `job` | `id` | 哪件 |
| `say` | `text`, 可能没有 | 改什么；不写就从断的地方接着 |
| `to` | `text`, 可能没有 | 换谁；不写就是原来那家、原来那段对话 |
| `request_id` | `text` | 你编的号 |

回什么：

| 字段 | 类型 | 意思 |
|---|---|---|
| `done` | `done` | 编号不变 |

<a id="undo"></a>

### undo

撤回一件活的改动。先存一份，能找回。

传什么：

| 字段 | 类型 | 意思 |
|---|---|---|
| `job` | `id` | 哪件 |
| `request_id` | `text` | 你编的号 |

回什么：

| 字段 | 类型 | 意思 |
|---|---|---|
| `done` | `done` | 撤不回的写在 say 里 |

<a id="restore"></a>

### restore

把撤回的找回来。

传什么：

| 字段 | 类型 | 意思 |
|---|---|---|
| `job` | `id` | 哪件 |
| `request_id` | `text` | 你编的号 |

回什么：

| 字段 | 类型 | 意思 |
|---|---|---|
| `done` | `done` | 带上这件活 |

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
| `token` | `text` | 刚才给的那个。要本人确认时，这一下会让那台电脑开始核对；再传一次问结果 |

回什么：

| 字段 | 类型 | 意思 |
|---|---|---|
| `done` | `done` | 这次真办了 |

## 对象

### `envelope`

每个回答外面的一层。

| 字段 | 类型 | 意思 |
|---|---|---|
| `api` | `text` | 按哪一版做的 |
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
| `folder` | `text`, 可能没有 | 文件夹；只给坐在这台电脑上的 |
| `last_at` | `time`, 可能没有 | 最近一次有动静 |
| `git` | `flag` | 是不是 Git 仓库；不是的话，先存一份才能撤回 |
| `open` | `number`, 可能没有 | 没结束的活有几件 |

### `worker`

谁来做、谁来审。

| 字段 | 类型 | 意思 |
|---|---|---|
| `agent` | `text` | 哪家 |
| `model` | `text`, 可能没有 | 哪个模型；没有就是它自己定 |
| `effort` | `text`, 可能没有 | 想多深 |

### `money`

折算金额，是估的，不是账单。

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
| `left_pct` | `number` | 还剩百分之几 |
| `resets_at` | `time`, 可能没有 | 几点重置 |
| `read_at` | `time` | 几点读的 |
| `old` | `flag` | 读数太旧，不能当准 |

### `agent`

这台电脑上的一家 AI。

| 字段 | 类型 | 意思 |
|---|---|---|
| `agent` | `text` | 名字 |
| `installed` | `flag` | 装了没有 |
| `version` | `text`, 可能没有 | 版本 |
| `signed_in` | `word:signed_in` | 登录了没有 |
| `usable` | `word:usable` | 现在能不能接活 |
| `tight` | `flag` | 额度不多了，排最后 |
| `why` | `text` | 一句话说为什么 |
| `fix` | `text`, 可能没有 | 你可以怎么办 |
| `back_at` | `time`, 可能没有 | 几点恢复 |
| `quota` | `list:quota` | 额度；一点都不知道就是空的 |
| `models` | `list:text` | ccx 会用它的哪些模型 |
| `doing` | `list:at_work` | 手上的活，含在审的 |
| `handed_to` | `handover`, 可能没有 | 它停了以后，活交给了谁 |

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
| `job` | `id` | 哪件活 |
| `from` | `text` | 原来是谁 |
| `to` | `text` | 现在是谁 |
| `at` | `time`, 可能没有 | 什么时候 |
| `why` | `text`, 可能没有 | 为什么 |

### `job`

清单里的一行。

| 字段 | 类型 | 意思 |
|---|---|---|
| `id` | `id` | 返工、换人都不变 |
| `project` | `id` | 哪个项目 |
| `title` | `text` | 标题，最多 80 字 |
| `state` | `word:state` | 状态 |
| `lane` | `word:lane` | 归哪一栏 |
| `proof` | `word:proof` | 几分把握 |
| `proof_why` | `text`, 可能没有 | 为什么这么说，一句话 |
| `by` | `worker`, 可能没有 | 谁在做，或最后是谁做的 |
| `reviewer` | `worker`, 可能没有 | 谁审，或打算让谁审 |
| `asked_by` | `text` | 谁派的 |
| `mode` | `word:mode` | 会不会改文件 |
| `check` | `word:check` | 检查 |
| `review` | `word:review` | 审查 |
| `spent` | `money` | 到现在花了多少，审查和小帮手都算 |
| `cap` | `usd`, 可能没有 | 花费上限 |
| `changed_at` | `time` | 状态最近一次变的时间 |
| `started_at` | `time`, 可能没有 | 开始时间 |
| `ended_at` | `time`, 可能没有 | 结束时间 |
| `step` | `text`, 可能没有 | 现在在干什么，一句话，不为它另问 AI |
| `stopping` | `flag`, 可能没有 | 已经叫停，还没停下来 |
| `moved` | `handover`, 可能没有 | 最近一次换人 |
| `owed` | `owed`, 可能没有 | 欠着审查时才有 |
| `need` | `id`, 可能没有 | 等你的那件事的编号 |
| `part_of` | `id`, 可能没有 | 属于地图上哪一块 |
| `files` | `number`, 可能没有 | 改了几个文件 |
| `taken` | `word:taken`, 可能没有 | 你收没收 |
| `can` | `list:word:action` | 现在能点的动作，别的按钮不要显示 |

### `owed`

还欠着的审查。

| 字段 | 类型 | 意思 |
|---|---|---|
| `since` | `time` | 从什么时候起 |
| `waiting_for` | `list:text` | 在等哪几家 |
| `until` | `time`, 可能没有 | 最早几点恢复 |

### `file`

改动的一个文件。

| 字段 | 类型 | 意思 |
|---|---|---|
| `path` | `text` | 路径 |
| `change` | `word:change`, 可能没有 | 怎么变的 |
| `added` | `number`, 可能没有 | 加了几行 |
| `removed` | `number`, 可能没有 | 删了几行 |

### `finding`

查出的一个问题。

| 字段 | 类型 | 意思 |
|---|---|---|
| `id` | `id` | 编号 |
| `say` | `text` | 什么问题 |
| `found_by` | `worker`, 可能没有 | 谁查出的，没有就是检查查出的 |
| `must` | `flag` | 是不是非改不可 |
| `fixed` | `word:fixed` | 改好没有 |
| `how` | `text`, 可能没有 | 怎么改的；没有记录就不写，不编 |

### `event`

一步，按时间先后。

| 字段 | 类型 | 意思 |
|---|---|---|
| `at` | `time`, 可能没有 | 什么时候 |
| `what` | `word:step` | 发生了什么 |
| `by` | `worker`, 可能没有 | 谁；没有就是 ccx 或你 |
| `say` | `text` | 一句话 |
| `job` | `id`, 可能没有 | 在哪件活里 |
| `ok` | `flag`, 可能没有 | 顺不顺利 |

### `session`

它干活的那段对话。

| 字段 | 类型 | 意思 |
|---|---|---|
| `agent` | `text` | 哪家的 |
| `id` | `text` | 在那家的编号 |
| `open` | `text`, 可能没有 | 打开它的命令 |

### `option`

一个可以选的答案。

| 字段 | 类型 | 意思 |
|---|---|---|
| `key` | `text` | 选它就传这个 |
| `say` | `text` | 显示的字 |
| `means` | `text` | 选了会怎样 |
| `recommended` | `flag` | 推荐的，最多一个 |

### `need`

一件等你的事。

| 字段 | 类型 | 意思 |
|---|---|---|
| `id` | `id` | 编号 |
| `kind` | `word:need` | 哪种 |
| `project` | `id`, 可能没有 | 哪个项目 |
| `job` | `id`, 可能没有 | 哪件活 |
| `since` | `time` | 从什么时候起 |
| `ask` | `text` | 问你什么，一句话 |
| `why` | `text`, 可能没有 | 为什么要问 |
| `options` | `list:option` | 能选的答案；空的就是要你自己去做，看 yourself |
| `yourself` | `text`, 可能没有 | 只有你能做的那一步 |
| `meanwhile` | `text` | 你没回之前先怎么办 |

### `piece`

分工表上的一块。

| 字段 | 类型 | 意思 |
|---|---|---|
| `key` | `text` | 编号 |
| `title` | `text` | 做什么 |
| `by` | `worker`, 可能没有 | 归谁 |
| `may_touch` | `list:text` | 可以改哪些 |
| `must_not_touch` | `list:text` | 不许碰哪些 |
| `done_when` | `text` | 做到什么样算完 |
| `after` | `list:text` | 等哪几块做完 |

### `wish`

你说了的要求；手点的比从话里听出来的优先。

| 字段 | 类型 | 意思 |
|---|---|---|
| `task` | `text`, 可能没有 | 活本身，去掉「让谁做」这些话 |
| `to` | `worker`, 可能没有 | 谁做 |
| `reviewer` | `worker`, 可能没有 | 谁审 |
| `no_review` | `flag`, 可能没有 | 不另请人审，只有你能这么要求 |
| `not_these` | `list:text`, 可能没有 | 别用哪几家 |
| `split` | `flag`, 可能没有 | 拆，或不拆 |
| `insist` | `flag`, 可能没有 | 不值得也要拆 |
| `pace` | `word:pace`, 可能没有 | 快、省，还是最好 |
| `mode` | `word:mode`, 可能没有 | 会不会改文件 |
| `tell_first` | `flag`, 可能没有 | 先说说打算，等你点头再动手 |
| `after` | `list:id`, 可能没有 | 等哪几件做完再开工 |

### `heard`

干活的 AI 开工第一句，说它听成了什么。

| 字段 | 类型 | 意思 |
|---|---|---|
| `say` | `text` | 它听成了什么 |
| `done_when` | `text`, 可能没有 | 打算做到什么样算完 |

### `plan`

开工前说清楚的那一行。

| 字段 | 类型 | 意思 |
|---|---|---|
| `id` | `id` | 开工时传它 |
| `wish` | `wish` | 从你的话里听出来的 |
| `project` | `project`, 可能没有 | 哪个项目；认不准就看 ask |
| `title` | `text` | 标题 |
| `mode` | `word:mode` | 会不会改文件 |
| `by` | `worker`, 可能没有 | 谁做 |
| `why` | `word:why`, 可能没有 | 为什么是它 |
| `why_say` | `text`, 可能没有 | 同一个意思，写成一句带数字的话 |
| `reviewer` | `worker`, 可能没有 | 谁审；没有就看 why_review |
| `why_review` | `word:why_review` | 为什么由它审，或为什么不审 |
| `split` | `flag` | 拆不拆 |
| `why_split` | `text` | 为什么拆或不拆 |
| `pieces` | `list:piece` | 分工表，不拆就是空的 |
| `cost` | `money` | 大概花多少 |
| `strongest` | `money`, 可能没有 | 全用最强的模型要多少 |
| `cost_from` | `word:cost_from` | 估价的依据 |
| `can_undo` | `flag` | 做完能不能撤回 |
| `notes` | `list:word:note` | 开工前要知道的 |
| `ask` | `need`, 可能没有 | 没听懂或认不准，先答这个，不会乱派 |
| `others` | `list:worker` | 还能换成谁 |
| `until` | `time` | 过了这个时间要重新算 |

### `confirm`

等你确认的一次动作。

| 字段 | 类型 | 意思 |
|---|---|---|
| `token` | `text` | 确认时传它，只能用一次 |
| `kind` | `word:confirm` | 点一下，还是要本人确认 |
| `state` | `word:confirm_state` | 走到哪了 |
| `say` | `text` | 会发生什么，一字不差 |
| `until` | `time` | 过期时间 |

### `done`

一次动作办成了没有。

| 字段 | 类型 | 意思 |
|---|---|---|
| `did` | `flag` | 办了；没办又带 confirm，就是等你确认 |
| `say` | `text` | 一句话 |
| `job` | `job`, 可能没有 | 这件活现在的样子 |
| `confirm` | `confirm`, 可能没有 | 还差哪步确认 |
| `again` | `flag`, 可能没有 | 这个 request_id 以前办过，这是当时的结果 |

### `change`

一件状态变了的活。

| 字段 | 类型 | 意思 |
|---|---|---|
| `job` | `job` | 现在的样子 |
| `was` | `word:state`, 可能没有 | 上次是什么 |

### `node`

项目地图上的一块。

| 字段 | 类型 | 意思 |
|---|---|---|
| `id` | `id` | 编号 |
| `parent` | `id`, 可能没有 | 上面一块 |
| `title` | `text` | 是什么 |
| `state` | `word:map_state` | 走到哪 |
| `by` | `list:text` | 哪几家做过 |
| `jobs` | `list:id` | 有哪几件活，新的在前 |
| `after` | `list:id` | 等哪几块 |
| `children` | `number` | 下面有几块，没传的也算 |
| `spent` | `money`, 可能没有 | 花了多少，下面的都算 |
| `at` | `time`, 可能没有 | 最近一次变 |

### `spending`

一天花了多少。

| 字段 | 类型 | 意思 |
|---|---|---|
| `day` | `text` | 哪天，按这台电脑的时间 |
| `spent` | `money` | 今天 ccx 派出去的全部 |
| `held` | `usd` | 给正在做的活留着的 |
| `cap` | `usd`, 可能没有 | 一天的上限，没有就是没设 |
| `job_cap` | `usd`, 可能没有 | 一件的上限 |
| `by_agent` | `list:share` | 各家各花多少 |

### `share`

一家花了多少。

| 字段 | 类型 | 意思 |
|---|---|---|
| `agent` | `text` | 哪家 |
| `spent` | `money` | 多少 |

### `counts`

每栏几件。

| 字段 | 类型 | 意思 |
|---|---|---|
| `needs_you` | `number` | 等你 |
| `doing` | `number` | 在做 |
| `reviewing` | `number` | 在审 |
| `ended` | `number` | 结束的 |

### `cannot_stop`

一件停不了的活。

| 字段 | 类型 | 意思 |
|---|---|---|
| `job` | `id` | 哪件 |
| `why` | `text` | 为什么 |
| `yourself` | `text` | 你自己怎么停 |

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
| `follows` | 接着它自己的活 |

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
| `many files` | 会动很多文件 |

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

一件活的状态，和 MCP 工具用同一套词。

| 词 | 意思 |
|---|---|
| `running` | 正在做 |
| `needs the person` | 还没开始，要你先点头 |
| `done` | 做完了，没查出问题；有没有查过看 proof |
| `partial` | 它自己说只做了一部分 |
| `blocked` | 它自己说做不下去 |
| `failed` | 没做成 |
| `check failed` | 检查没过 |
| `review found problems` | 审的人查出问题，还没改好 |
| `stopped` | 被叫停，或到了花费上限 |
| `interrupted` | 中途断了 |
| `not started` | 没跑 |
| `not reviewed yet` | 做完了，还没审 |

### `word:lane`

清单里归哪一栏，也是清单的先后。

| 词 | 意思 |
|---|---|
| `needs you` | 等你 |
| `doing` | 在做 |
| `reviewing` | 在审（含欠着没审的） |
| `ended` | 做完、停下或没做成 |

### `word:proof`

这个结果有几分把握，由 ccx 从记录里算，不听 AI 自己说。

| 词 | 意思 |
|---|---|
| `checked` | 检查过了 |
| `own word` | 只是它自己说做完 |
| `not reviewed` | 还没审 |
| `mutual` | 互审 |
| `failed` | 检查或审查没过 |
| `not yet` | 还没做完 |
| `read only` | 只看没改 |

### `word:check`

ccx 自己跑的检查。

| 词 | 意思 |
|---|---|
| `passed` | 过了 |
| `self_checked` | 过了，但测试是它自己写的 |
| `weak` | 过了，但说明不了什么 |
| `failed` | 没过 |
| `broken` | 命令没测到东西 |
| `missing` | 没有检查 |
| `unknown` | 不知道 |

### `word:review`

另一家 AI 的审查。

| 词 | 意思 |
|---|---|
| `passed` | 别家审过了 |
| `not-independent` | 同一家自己审的，不算审过 |
| `mutual` | 互审：两家各审对方写的那半，不算独立审过 |
| `owed` | 还没审，之后自动补 |
| `issues` | 查出问题 |
| `skipped` | 按规则不用审（小改动） |
| `not-run` | 该审没审成 |
| `missing` | 没有审查 |
| `unknown` | 不知道 |

### `word:usable`

这家现在能不能接活。

| 词 | 意思 |
|---|---|
| `yes` | 能 |
| `no` | 不能，原因看 why |
| `unknown` | 不知道，别当成能 |

### `word:signed_in`

登录了没有。

| 词 | 意思 |
|---|---|
| `yes` | 登录了 |
| `no` | 没登录 |
| `unknown` | 不知道 |

### `word:mode`

会不会改文件。

| 词 | 意思 |
|---|---|
| `read` | 只看不改 |
| `write` | 会改文件 |

### `word:confirm`

动手前要你做哪种确认。

| 词 | 意思 |
|---|---|
| `tap` | 点一下 |
| `person` | 确认是你本人（PIN、指纹、脸） |

### `word:need`

等你的是哪种事。

| 词 | 意思 |
|---|---|
| `start` | 能不能开工 |
| `look` | 项目里带的设置要先看一眼 |
| `question` | 干活的 AI 有事问你 |
| `accept` | 做完等你收 |
| `split` | 分工表等你点头 |
| `told` | 它说了打算，等你点头 |
| `out of quota` | 没有一家有额度能接 |
| `sign-in` | 有一家要你登录或设好 |
| `cap` | 到了花费上限 |

### `word:map_state`

项目地图上一块走到哪。

| 词 | 意思 |
|---|---|
| `done` | 做完（检查过，或你收下了） |
| `doing` | 正在做 |
| `needs you` | 等你 |
| `stuck` | 卡住 |
| `not started` | 没开始 |
| `unsure` | 说做完了但没凭据，不许显示成做完 |

### `word:step`

一块活里的一步。

| 词 | 意思 |
|---|---|
| `wrote` | 写 |
| `handed over` | 换人接手 |
| `checked` | 检查 |
| `reviewed` | 审查 |
| `fixed` | 返工 |
| `stopped` | 停了或断了 |
| `accepted` | 你收下了 |
| `rejected` | 你没收 |
| `undone` | 撤回了 |

### `word:action`

这件活现在能做的动作。

| 词 | 意思 |
|---|---|
| `stop` | 停下 |
| `accept` | 收下 |
| `go on` | 再改改、接着做、换一家做 |
| `undo` | 撤回 |
| `restore` | 把撤回的找回来 |
| `answer` | 回答它在等的事 |

### `word:error`

为什么没办成。

| 词 | 意思 |
|---|---|
| `bad request` | 请求写得不对 |
| `not found` | 没有这个项目、活或事 |
| `not allowed` | 这个调用方不能做这件事 |
| `too late` | 你看过之后已经变了，再查一次 |
| `busy` | 正有别的改动，过一会儿再试 |
| `unreadable` | 记录读不出来 |
| `unsure` | 说不准办没办成，先查再重发 |
| `not built` | 写好了格式，还没做出来 |

### `word:taken`

你对结果的态度。

| 词 | 意思 |
|---|---|
| `accepted` | 收下了 |
| `accepted unreviewed` | 没审你就收了，审查照样会补 |
| `rejected` | 没收 |
| `undone` | 撤回了 |

### `word:change`

文件怎么变的。

| 词 | 意思 |
|---|---|
| `added` | 新加 |
| `changed` | 改过 |
| `removed` | 删掉 |
| `renamed` | 改名 |

### `word:fixed`

改好没有。

| 词 | 意思 |
|---|---|
| `yes` | 改好了 |
| `no` | 还在 |
| `unknown` | 没有记录，不知道 |

### `word:cost_from`

估价的依据。

| 词 | 意思 |
|---|---|
| `records` | 这台电脑的记录 |
| `defaults` | 自带的估计数 |
| `unknown` | 估不出 |

### `word:confirm_state`

确认走到哪了。

| 词 | 意思 |
|---|---|
| `yours` | 等你点 |
| `asked` | 电脑正在核对是不是你，拿同一个 token 再问 |
| `refused` | 没通过，什么都没做 |
| `too late` | 超时了，什么都没做 |
| `not built` | 这台电脑还不能核对，say 里有可以自己敲的命令 |

### `word:person_check`

能不能核对是你本人。

| 词 | 意思 |
|---|---|
| `ready` | 能 |
| `not set up` | 在 Windows 里设好 PIN、指纹或脸就能 |
| `not built` | 还没做好 |

### `word:files_from`

文件清单从哪来。

| 词 | 意思 |
|---|---|
| `record` | ccx 比过前后 |
| `own word` | AI 自己列的 |
| `unknown` | 不知道 |

### `word:text_of`

哪种长内容。

| 词 | 意思 |
|---|---|
| `diff` | 改动原文 |
| `answer` | 完整回答 |
| `check` | 检查打印的 |
| `review` | 完整审查 |

<!-- end -->

# 再接一家 AI：智能体模块

[English](agent-modules.md) · 中文

**实验性。** 会说 [ACP](acp.zh.md) 的命令行智能体，写一个小文件就能接进 ccx，不用写代码。ccx 现在还没有自带的。所有模块都是关着的，
点名打开才用。

只想用别家的**模型**、不需要它的程序？那不用写模块：在设置里加一段 `[providers.<名字>]`，让 Claude Code 或 Codex 去连那家的接口
（[advanced](advanced.zh.md)）。

## 打开和关掉

```sh
ccx config set modules.on "demo"          # 整份名单，用 ";" 隔开；不在里面的就关掉
ccx run "任务" --to demo                  # 只有点名才用它
ccx config set modules.on ""              # 全关
```

打开时会列出：只读和能写各用哪条启动命令、怎么登录、怎么计费、试到哪一步、那家的条款怎么说。请看一眼：这个文件决定了用你的
身份启动哪个程序。按量付费的还会提醒：ccx 看不出它登录的是按量付费的密钥还是包月，请自己确认。

登录在那个程序自己里面做（`sign_in` 会写怎么做）。如果你把密钥放在环境变量里，ccx 认得的登录变量里（自带各家的、你的 provider 的、各个模块的），
只传文件里 `login_env` 写明的那几个；别家可能也在用的（`OPENAI_API_KEY`）最好别写在那里。
要传就自己写进 `security.env_pass`，而且密钥和它对应的地址（`OPENAI_BASE_URL`）要一起写，不然密钥会发错地方。
这份名单对所有子 agent 都生效，别家也会拿到这把密钥，所以最好还是在程序里面登录。

- 关掉或删掉文件夹以后，活就派不过去了。以前的记录照样能看、能验收、能统计；`ccx resume` 会说怎么再打开。
- 模块的文件后来如果改了启动命令、权限、计费或验证等级，就先不用它，并说一行，等你重新设一次名单。ccx 自带的模块，换了新版 ccx 后内容变了，也一样。
- **仓库里带着给那个程序的设置时**（打开时列在 `asks_first_in_a_repository_with` 里），先不开工（ccx 只在一个空文件夹里问一下它的版本），等你看过、在那里输入
  `ccx held . --kind demo --ok` 才行：这些设置能启动程序，也能放开 ccx 给的权限，所以要写文件的活也会问
  （[威胁模型](threat-model.zh.md#仓库自带的设置)）。文件改了会重新问。
  干活途中它一说要改这种文件，或者要改你同意过的设置里会启动的脚本（脚本现在还不存在也算，只要 ccx 能从命令里认出文件名），ccx 就结束这次运行：有的程序，文件一写下，同一次运行里就会启动
  里面写的东西。那个程序不会等 ccx，所以文件可能已经写下了；那样的话，下次开工前会先问你。这种改动请你自己做，或者交给别家。
- **如果你在那个程序自己的设置里点过「总是允许」**（打开时列在 `not_started_when_you_allowed_it_things_in` 里），它会盖过 ccx 给的限制，
  可能把文件写到项目外面。所以这时 ccx 不启动它，并说清是哪条规则、在哪个文件。把那条规则去掉，或者把活交给别家。只允许「读」的规则不算。
- 角色和 `security.allowed_models` 里可以留着关掉的那家的名字，用到它时才会拒绝。
- 坏掉的文件会被跳过并说一行，别家照常。已经在跑的程序（`ccx ui`、MCP 服务）要重启才看得到变化。

## 程序最后要回什么

ACP 最后一条消息应当是一个 [JSON 结果对象](../config/result.schema.json)。`status` 填 `done`、`partial`、
`blocked` 或 `failed`。把答案写在 `summary`，用文字写 `verification`（没检查填 `not-run`）和 `next_step`。
`files_changed`、`commands_run` 和 `open_questions` 都是字符串列表。要求回传 `task_id` 和 `dispatch_id` 时，原样返回。

仅对这些试用模块，如果程序正常结束一轮（`end_turn`）、退出码为零，最后只回了普通文字，ccx 会把原话留在
`summary`，并提醒缺少 JSON 格式。没有核实依据时，回执标题为 `UNVERIFIED`，交付状态保留为 `partial`。
只写一句“REVIEW: pass”不能让审查通过。检查、重试和审批沿用原规则。没有核实依据的只读和写入任务都会在队列里
标成 `unverified`，依赖它们的任务继续等。`ccx q accept --all-ready` 会跳过它们。看过答案、核实工作后再点名收下。

空回复、结构有误的结果对象、请求被拒后只回普通文字、提前停止、超时、退出码非零仍算失败。像登录、额度或模型
报错的文字也按错误处理。用 `error_marks` 标明程序自己的报错前缀。答案容易被误认成报错或损坏的 JSON 时，请按格式返回。

## 文件怎么写

放在 `<hub>/modules/demo/plugin.json`，用公开的 [Agent Plugins](https://agent-plugins.org) 格式。ccx 只读 `extensions` 里自己那一段，
别的程序会忽略它。ccx 从不读你正在干活的仓库里的模块。

```json
{
  "$schema": "https://agent-plugins.org/schemas/1.1.0/plugin.schema.json",
  "name": "relayline-agent-demo",
  "version": "0.1.0",
  "description": "Lets relayline hand work to the Demo CLI.",
  "extensions": {
    "io.github.superd6.relayline": {
      "requires": ">=0.8",
      "agent": {
        "name": "demo",
        "vendor": "demo-co",
        "command": "demo",
        "args": ["acp"],
        "permissions": { "read": ["--mode", "plan"], "write": ["--mode", "default"] },
        "login": "demo login",
        "billing": "per_token",
        "repo_files": [".demo", ".mcp.json"]
      }
    }
  }
}
```

| 键 | | 意思 |
|---|---|---|
| `name` | 必填 | 和文件夹同名；小写字母和数字；不能和 ccx 已有的重名 |
| `vendor` | 必填 | 模型是哪家公司的。「请另一家来审」比的就是它，所以要和 ccx 别处的叫法一致（`qwen`、`kimi`） |
| `command` | 必填 | 程序的光名字，从 PATH 里找（或用 `CCX_DEMO_BIN`）。不收路径；不收 `python`、`npx`、`bash` 这类给什么就跑什么的 |
| `args` | 必填 | 怎么启动它的 ACP 服务。里面写 `"{permissions}"` 表示下面那些参数放在这里；不写就放最后 |
| `permissions` | 必填 | 只读和能写各用什么参数，里面的 `{project}` 代表干活的文件夹。`--mode X` 是会话模式，经 ACP 去设；那个程序没有这个模式，就不开工。`read` 不能空 |
| `login` | 必填 | 人要敲什么来登录 |
| `billing` | 必填 | `per_token`：按量付费，每天最多花 `[pay_per_token.demo] daily_usd`（不改就是 1 美元），而且只跑查得到价格的型号（ccx 没有的，写在 `[pay_per_token.demo] prices."<型号>"`）。程序没报用量的一次，按花完当天上限算；想换个数，在同一段里写 `unknown_run_usd`。这笔也算进 `run.paid_daily_usd`。它干活时先占住这么多钱，所以不改的话一次只能跑一件；想同时跑几件，就把 `unknown_run_usd` 写小。写了 `usage_log` 的模块，中途花到上限会停；没写的只在开工前看。`plan`：包月，没有上限 |
| `repo_files` | 必填 | 仓库里有哪些文件和文件夹会被这个程序自己加载，并且能启动程序（hooks、工具服务器、插件）、放开权限，或改掉密钥发往的地址（`.env`）；主人信任过的文件夹里也要算。`[]` 表示试过，没有 |
| `label` | 可不填 | 给人看的名字 |
| `login_env` | 可不填 | 有这些环境变量就算登录了；只传给它，别家从此拿不到（ccx 自带的那几家里，本来就用这个变量登录的除外），所以别写 `GITHUB_TOKEN` 这种大家共用的。只写变量名，绝不写密钥：参数里像密钥的、或让程序什么都不问就做的（`--yolo`），一律不收 |
| `usage_log` | 可不填 | 程序经 ACP 报的用量不全时，去读它自己记的账（一行一个 JSON）：`files`（以 `~/` 开头，`{session}` 代表这次会话）、`session`（`files` 里没写会话时，行里哪个键是会话号）、`line_type`（只看 `type` 是它的行）、`object`（数字在行里的哪一层），以及各个数字叫什么：`input`、`output`、`cached`、`cache_write`、`thinking`、`total`。有它，ccx 在程序干活时每隔几秒读一次，`--max-usd` 就能在中途停下；没有就只能等到结束 |
| `settings` | 可不填 | 会话里这些选项必须是这个值，例如 `{"allow_all": "off"}`，只能用来关掉这类东西，不能关掉防护：`"sandbox": "off"`、`"approval_policy": "never"` 不收。ccx 只看名字，认不全所有的防护。程序会启动，但设不上就不把任务给它；干活途中变了，就结束 |
| `env_off` | 可不填 | 会让程序放开手脚的环境变量名；ccx 不传给它 |
| `own_rules` | 可不填 | 主人「总是允许」过的东西，那个程序记在哪里。是一个列表，每项写：`file`（`~/` 下面的文件）、`moved_by`（能把文件夹换到别处的环境变量）、`keys`（在文件里的位置，例如 `permissions.allow`；`*` 代表这个项目或它上级文件夹那一项）、`harmless`（分 `read` 和 `write`：`permissions` 已经拿掉、允许了也没用的工具；你用 `[permissions.demo]` 改过那些参数，就不再算数）。除此以外，只要允许的不只是「读」，就不开工 |
| `error_marks` | 可不填 | 最后一条消息以什么开头时，是程序自己报错、不是回答 |
| `terms` | 可不填 | 一句话说那家的条款允许什么，打开时给人看 |
| `proof` | 可不填 | 试到哪一步：`level`、`version`、`date`（见下） |

没写的一律当「不会」或「不知道」：不能当总管，读不到额度，`--to auto` 不会选它。型号和价格不写在这里。

## 验证分三级

| `proof.level` | 怎么算到了 | ccx 怎么对待 |
|---|---|---|
| `docs`（没写就当这级） | 只照文档写的 | 点名才用（`--to`、审查者、你要的角色，也包括仓库的 `.ccx/roles.toml` 里写了用它的角色），结果里会写明 |
| `stand-in` | 真程序接假模型试过：只读时硬要写、能写、中途停、没登录、额度用完 | 同上：拦得住，不等于审得好 |
| `real` | 用真账号做过同一套 | `[tiers.*]` 给它配了型号以后，ccx 可以自己选它；按量付费的（`per_token`）永远要点名 |

没写的一律当 `docs`。文件里写 `stand-in` 之前，要看清这几件：

- 写不到项目外面：改文件和跑命令都要试，在 Git 仓库里和没有 Git 的文件夹里都要试。ccx 留下的东西里没有密钥（它会遮掉自己经手的密钥和样子像
  密钥的文字；只有那个程序自己知道、样子又很特别的密钥，它认不出来）。
- 仓库里提交了指到外面的链接、或 Git 列不出文件时，ccx 不把要写文件的活派给模块。这项检查管的是提交过的内容；没有用 Git 的文件夹、
  你自己放的链接，请先自己看一眼。
- 只在新文件夹里看到「什么都没启动」还不够：在主人信任过的文件夹里再试一次。
- 主人「总是允许」过的，可能盖过 ccx 要的模式。能在启动时拿掉的工具就拿掉，并把记规则的地方写进 `own_rules`。
- 额度用完：程序报告「额度用完被拒」时，ccx 马上结束这次（只是「请求太快」就等到 90 秒都没通过），好让别家接手。

## 防不住什么

ccx 会拒绝对方提出的每个权限请求，也不给它文件和终端的额外入口，但那个程序是用你的身份在跑。「只读」是它自己说的。不收的程序名单也
不可能列全。只打开你自己也愿意跑的。

- 它找设置只找到仓库顶层；模块写明了要看 `.env` 时，会一直往上找（你的主文件夹本身除外）。顶层以上的其他设置不看。
- 它靠程序自己报「在改哪个文件」来结束运行，管的是程序报成「改文件」的动作；所以能不给命令的，写描述文件时就别给。
- 你「总是允许」过的东西，它只看 `own_rules` 里写的那些文件；整台电脑共用的设置文件，和你自己装的工具服务器做了什么，它不知道。

文件里写不出来的有两样：怎么问它的额度，怎么读它以前的对话。需要这些的，要写 Python 适配器（[CONTRIBUTING](../CONTRIBUTING.md)
的 "Adding an adapter"）。

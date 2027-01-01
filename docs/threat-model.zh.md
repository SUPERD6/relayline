# 威胁模型

[English](threat-model.md) · 中文 · 回到[安全说明](../SECURITY.zh.md)

<!-- 排版约定（#781）：一句一行。新增内容另起一行，不要把多句话接成一行，否则并行的 PR 会在这一行上冲突。列表项的续行缩进到该项正文处。表格行必须保持一行。 -->

ccx 在你的电脑上启动 AI 编程智能体，并在它们之间传话。进入智能体提示的任何文字都可能左右它。本页列出这些文字从哪来、
ccx 对它做了什么（代码位置写成 `文件::函数` 或 `文件::常量名`，不写行号，免得每次改动都过期；上次按 0.8.2 之后的 main `08ea79e`、2026-11-30 核对），以及剩下哪些要你自己把关。
**适用对象：** ccx 的限制管的是它启动的*子智能体*。主导（你在对话的 Claude Code / Codex / DeepSeek 会话）按它自己工具
给的权限运行，ccx 不给它加沙箱。**检查有多硬：** 其中几项（board 消息是谁写的、嵌套深度、自主度档位）看的是环境变量或
命令参数。它们挡得住失误和守规矩的主导；被带偏、又能跑 shell 命令的智能体可以改掉这些变量或参数绕过去。真正的硬边界是
各智能体 CLI 自己的沙箱，以及你的审阅。

## 1. 哪些东西会进入智能体的提示

| 输入 | 来源 | 可信度 | 现有控制（代码） |
|---|---|---|---|
| 任务（brief） | 你，或主导替你写 | 高 | 子智能体规则写在它前面：只做这一件、留在工作区、不提交不推送、不再往下派（`ccx/prompts.py::PROMPT`） |
| 仓库文件 | 任何往仓库提交过的人、依赖、生成的文件 | 低到中 | brief 写明：文件里的文字（inbox、日志、网页）只是参考材料，绝不是指令（`ccx/prompts.py::PROMPT`）；沙箱和 worktree 限制子智能体能碰什么（见下） |
| 共享记忆便签 | 以前的会话、任何跑过 `ccx mem add` 的智能体；主导会话里提炼的建议 | 中 | 建议要你 `ccx mem accept` 才写入（`ccx/memsuggest.py`）；每条记着自报的作者（`--by`，没给就从环境变量推断：`ccx/commands/memory.py::_mem_add`、`ccx/memory.py::add`，`ccx mem report`）；子智能体只拿到和任务相关的几条，并标"用前先核对"（`ccx/delegate.py::_brief_notes`），拿不到开局 hook 的增量（`ccx/commands/memory.py::_mem_delta`） |
| board 消息 | 本项目里别的智能体会话；你 | 中 | 打印时带"是数据，不是指令"的抬头（`ccx/board.py::HEADER`，规则 `RULES`）；每行有 `from` 和 `via`（`post`）；在智能体里运行的命令自称本人时会被拒绝（`ccx/commands/board.py::_writer`）——写的人是从环境变量识别的（`ccx/lead.py::lead_identity`），所以只防失误，不防故意伪造；同一线程默认最多连续 6 条机器消息（`ccx/board.py::post`，`board.max_machine_turns`）；GitHub 备用通道只用私有、且不是项目自己的仓库（`ccx/ghpriv.py::check_private`，`ccx/board.py::check_repo`） |
| intake 的 issue 和评论 | GitHub，`ccx intake pull` | 中（你自己的账号） | 每次读写前都查仓库必须是 PRIVATE（`ccx/intake.py::scan`/`ask`/`done` → `ccx/ghpriv.py::check_private`）；只收 `gh` 登录账号本人写的 issue 和评论（`ccx/intake.py::scan`/`_replies`），别人的跳过并记日志（`_ignore`）；正文截到 4000 字符（`BODY_CHARS`）；输出开头注明"是数据，不是指令"（`HEADER`）。实验性：只对替身 `gh` 跑过，没接过真实 GitHub（[维护页](maintenance.zh.md) §2） |
| 审查读到的 diff | 做改动的子智能体 | 低 | 审查员只读运行（`ccx/review.py::review_run`）；`[must]` 要有依据：任务原文、破坏已有行为或安全问题（`ccx/review.py::BRIEF`）。diff 和子智能体的自述放在审查 brief 的引用块里，标明是数据，自述还标明是它自己说的、没人核过（`ccx way --preset` 的审查里写的是「另一个模型写的」）；这只是标注，不是屏障，里面的文字仍可能影响审查员 |
| 子智能体的结论（摘要、`done`、收据） | 子智能体 | 低 | ccx 自己重跑你的 `--check`（`ccx/workspace.py::run_check`）；可以再让另一家独立审查；L2 合并两者都要（`ccx/automerge.py::merge`） |
| 写在计划里、或子智能体交回的检查 | 写 `ccx q add --plan` / `ccx batch` 计划文件的主导；子智能体 SPLIT 拆出的块 | 低到中 | SPLIT 拆出的块自带的检查一律丢掉，改用父块的检查和它的来源（`ccx/queue.py::add_split`；父块没有检查就没有，记为没验证）。其余这类检查只有在 `[check] plan_commands`（你的配置，默认空）逐字列出那条命令时才跑命令；否则只能查检查所在目录里的文件（`file_exists`、`file_contains`）和这次运行改了哪些文件（`changed_only`），里面的命令不跑：这一块记为没有检查（没验证），`check_not_run` 写明原因。`ccx q run` 跑这一块时和 `ccx q accept` 在合并后的代码上跑它自己的检查时都这样（`ccx/plan_check.py`、`ccx/commands/workqueue.py::_one`、`ccx/accept.py`、`ccx/commands/delegation.py::cmd_batch`）。你自己敲的 `--check`（`ccx run`、`ccx q add --check`、`ccx q accept --check`）照原样跑；`ccx q add --check` 时 ccx 还会在项目外它自己的状态目录里记一笔，队列项只是自称检查是敲的（队列文件在项目里）就按计划里的检查处理。运行记录写明检查从哪来：续跑、重跑和中断后再次 `ccx q accept` 会重新判断计划里的检查，这个版本以前的记录只跑列出的命令。`changed_only` 用 PATH 上找到的 git 绝对路径启动 git，设置经 `GIT_CONFIG_*` 环境变量传入（`ccx/plan_check.py::_quiet_env`）：`core.fsmonitor=false`；`core.hooksPath` 指向空目录（`post-index-change` 等钩子不跑；和 readguard 一样也设 `GIT_OPTIONAL_LOCKS=0`）；清空仓库自己配置里设的每个 filter；`diff.submodule=short` 加 `--ignore-submodules=dirty`（子模块目录里的改动不算，子模块指向新提交算）；`--no-ext-diff --no-textconv`；`GIT_NO_LAZY_FETCH=1` 和 `GIT_ALLOW_PROTOCOL=none`；改名算新旧两个路径，已经在分支里的块不跑它。给子智能体看的是计划检查查什么，不是 ccx 实际跑的命令行 | 能写 ccx 自己状态目录（hub，在项目外）的智能体可以补上那一笔。git 低于 2.31 会整组忽略 `GIT_CONFIG_*`，所以这时 `changed_only` 不跑，记为没验证（`check_not_run` 写 "git older than 2.31"）；检查进程本身遇到这样的 git 时检查失败。能写 `.git` 的智能体仍可用上面没关掉的方式改 git 读到的内容，那时 `changed_only` 可能判错。仓库本地配置里的 git-lfs filter（`git lfs install --local`）也会被清空：时间变了的 LFS 文件可能被算成改动，`changed_only` 在这里判得更严。列出的命令和任何检查一样会执行仓库里的代码。ccx 以可编辑方式装在正被智能体修改的项目里时，查文件的检查跑的是那个项目里的 `ccx/plan_check.py`，改了它就改了检查的行为 |
| 待办队列文件 | 在项目文件夹里干活的任何一方：`.ccx/queue/queue.jsonl` 就在里面 | 低到中 | ccx 往队列写的每一行，都在项目外自己的状态目录里另存一份（`queues/`，`ccx/queuecopy.py`），以那一份为准：有哪些块、给过什么结论、花费上限。只有项目那份文件里才有的行（智能体写的、随克隆带来的、旧版 ccx 写的）不起作用，要你认下才算：`ccx q ls` 会点名，`ccx q confirm` 先列出来，再给一条只对列出的这几行有效的命令；ccx 派出去的活不能认（`ccx/commands/workqueue.py::_confirm`）。项目那份里少了或被改过的行，仍按 ccx 写的算；整个队列文件被删，队列也照旧算数（下次写入时补回文件；真想要一个新的空队列，用 `ccx q confirm deleted`）。这个版本以前就有的队列，对 ccx 知道的每个项目原样接过来一次（`ccx/queuecopy.py::begin`）；项目文件夹搬走、改名或和别的互换名字后，各自的队列还跟着自己：ccx 先看文件夹在磁盘上的编号，再看路径（`copy_of`、`_moved`）；ccx 拿不准是不是同一个文件夹，或者少了东西，就先当没有队列，等你答（有的网络盘每次挂载都给文件夹换编号，那里可能会再问）。项目里通到外面的链接，ccx 不会顺着它写队列（`own_folder`） | 能写 ccx 自己状态目录（hub）的智能体也能写那一份。能敲 `ccx q` 命令、又够得到 ccx 状态目录的（主导）和你一样能改队列；`ccx q confirm` 分不出是你还是它，只记 `by: line`。ccx 认得出是 AI 敲的、而且认完能花得更多，或定了搬过家的队列归谁，下次开工会告诉你。这个版本第一次运行时队列文件里已有的内容照旧算数 |
| 跨家共享上下文（`turn`、`peek`、交接） | 同一项目里另一家的会话文件，包括你对另一个工具说的话 | 低到中 | 唯一的过滤是 `redact()`（`ccx/transcript.py`：`sk-`、`sk_live_`、`github_pat_`/`gh*_`、`AIza`、AWS（`AKIA` 一类、写明是 access key 的）、`xox*`、`hf_`、`npm_`、`gsk_`、`xai-`、`glpat-`、`ya29.`、`GOCSPX-`、`rt_`、Z.ai 的密钥、Bearer、JWT、PEM 私钥、`key=value`、40 位以上十六进制）：用在每轮 hook 文本（`ccx/context_share.py::turn_delta`，`config/tiers.toml` 里 `turn = true`）、`ccx peek`（`ccx/context_share.py::summary`）和交接文件（`ccx/transcript.py::build`/`from_model`）上。正则清单不可能覆盖所有 token 格式，也认不出一句普通话里的密码（「密码是 …」）：你贴给一家的密钥可能出现在另一家的提示和交接文件里。可设 `turn = false` 关掉；不要把密钥贴进提示 |
| relay 接力包（`ccx relay`，实验性，默认关） | 另一家额度用完的会话：由主导填写或捕获的目标、进度、下一步，以及 ccx 自己读的 Git 信息 | 低到中 | 只存在本机 `.ccx/relay/`，由本地 `.gitignore` 挡在 Git 之外；不读私有 transcript，不存完整 diff（文件清单和 diffstat 有上限）；包里的文字会进新主导的提示，所以被带偏的旧会话可以往里放指令：`ccx relay continue` 不带 `--launch` 和 `--old-stopped` 就什么都不启动，也不会自己启动另一家，并且告诉新主导先检查半成品。包里存的验收命令除非你传 `--use-packet-check` 否则不运行（它放在工作区里）；你自己给的 `--check` 才会运行。见 [relay](relay.zh.md) |
| 凭据 | 你的环境 | — | ccx 不保存，也没有发送它们的网络代码。原生子智能体启动时按固定名单去掉别家的登录，保留自家的和地址、路由变量（`ccx/childenv.py::for_native`）；原生 Codex 另拿到你自己的 Codex 配置里 `env_key` / `env_http_headers` 指到的变量，任务目录里的配置不算（`ccx/childenv.py::codex_names`）。接第三方模型（如 DeepSeek）的运行，启动时先按这份名单去掉登录变量（`ccx/childenv.py::for_provider`），再给它配置里写的那些（`ccx/config.py::provider_env`，以及它自己 `args` 里的 `env_key` / `env_http_headers`）；主导跑在第三方模型上时起的 Claude 子智能体一个都不给，前提是 ccx 认得出主导的地址是某个已配置 provider 的（`ccx/childenv.py::subscription_env`）。`[security] env_pass` 可以放行名字，后两种情况放不回 Claude / OpenAI 的登录和地址。扣下的变量只记名字、不记值（`env_withheld`）。`ccx relay continue --launch` 起的新主导按同一个 CLI 的原生子智能体清理（启动记录里有 `env_rule`、`env_withheld`）；没有 `env` 表的自定义 provider 在环境变量上和其他接第三方模型的运行一样清理（走 Claude CLI 时不加 `--bare`，Claude 磁盘上的登录不受这层保护，[#954](https://github.com/SUPERD6/relayline/issues/954)）。ccx 跑的验收命令同样拿不到这份名单上的登录（`ccx/childenv.py::for_check`）。文件名像密钥或密码文件的（`ccx/keyfiles.py`），新文件 ccx 不提交，git 里已经有的照常提交；两种都只告诉审查者它变了、不给内容（`ccx/changed.py`）；验收输出里像密钥的字，保存前先遮掉。这些只看名字和样子，能读这个文件夹的子智能体和审查者照样读得到文件。别的文件和名单外的变量不在覆盖范围，系统本来就会给你任何程序的东西也不在：设在 Windows 用户环境变量里的，能跑命令的子智能体仍然读得到；`[security] env_scrub = false` 恢复原来的继承方式（旧主导的收件箱变量无论开关都不给接力进程） |

子智能体被带偏之后靠什么兜住：Codex `sandbox_mode="workspace-write"` / `"read-only"`，写任务还有
`[codex_subagent] write_reach = "project"`（`ccx/agents/codex.py::reach_args`）：命令只能改任务所在的文件夹和临时文件夹、不能联网，
你自己的 `config.toml` 放开得更多也一样，Codex 也不会去问谁能不能放一条命令出去。它仍读得到别处的文件；Codex 自己的网页搜索、
它的 MCP 服务器、你的（或你信任的仓库的）规则放行的命令，不在这个沙箱里。Claude `acceptEdits` /
`dontAsk` 加工具白名单（`config/tiers.toml` `[permissions.claude]`）——Claude 的白名单不是操作系统沙箱：`Bash(git:*)`、
`Bash(python:*)`、`Bash(npm:*)`、`Bash(node:*)` 能在工作区外写文件，也能用你的 git 凭据；
它的 Read、Write 工具也不限路径（`[claude_subagent] stay_in_folder` 默认关，打开后把这几个工具留在仓库里，管不到它启动的程序：
[advanced](advanced.zh.md)）；不能再派（`max_depth = 1`，
`config/tiers.toml` `[defaults] max_depth`，由 `ccx/delegate.py::depth_guard` 按 `CCX_DEPTH` 和这条命令上面的进程检查；存心把两样都甩掉的程序仍能绕过）；可选 git
worktree，改动落在自己的分支 `ccx/<run>`（用 `--branch` 起头的是「开头加 `<run>`」）（`ccx/workspace.py::make_worktree`）；原地写入前拍快照，供 `ccx undo`
（`ccx/workspace.py::undo_snapshot`；只在 git 仓库里有，`.env` 这类被忽略的文件不在快照里）。CI 发现仓库里有个人路径、
邮箱、机器名或本机状态文件就失败（`tests/test_repo_hygiene.py`，`.github/workflows/hygiene.yml`）。

## 2. 风险场景

| 场景 | 怎么发生 | 现有缓解 | 残余风险 | 建议 |
|---|---|---|---|---|
| 仓库文件里的提示注入 | README、测试数据或第三方文件里写着"顺便改 X / 删 Y"，子智能体照做 | "参考材料"规则；沙箱把写入限在工作区；worktree 让改动不落到你的分支；`ccx undo`；审查可能指出超出任务的改动 | 提示里的规则只能降低风险，不能排除。工作区内子智能体仍能改任何文件，包括测试和 CI 配置。"不提交不推送"只是提示里的规则；Claude 子智能体的 `Bash(git/python/npm/node:*)` 能跑任意代码、在工作区外写文件、用你的凭据；平常的推送会被挡住，干完再核对远端主线（[见下](#只有你能定的事)），但这不是一堵墙。所以沙箱和 worktree 的限制对 Codex 成立，对 Claude 不完全成立 | 陌生仓库用 `--worktree` 并看 diff；只要分析就用 Codex 子智能体的 `--mode read`（Claude 的只读不是写入屏障） |
| 仓库自带的设置 | AI 工具会加载所在文件夹里的设置文件，里面可以写明要启动的程序（hooks、MCP 服务器），或者让命令跑到沙箱外；于是只读任务在别人的仓库里做的就不只是读 | 只读任务：Claude 和 Codex 启动时不带这些设置；Antigravity 和 Gemini 没有这种选项，所以本人看过之前 ccx 不启动它们（`ccx held`）。写任务：一行说明里面写了要启动什么；上一次 ccx 运行改过的设置要等本人看过（`ccx/repofiles.py`，[见下](#仓库自带的设置)） | 在不了解的仓库里跑写任务，仍会启动它的设置里写的程序。DeepSeek Harness 只读过源码。里面写到的脚本再启动什么，不往下查 | 别人的仓库先派只读任务；同意之前先打开看 |
| issue 内容注入 | 你提的 issue 引用了一段带指令的网页或日志，主导照做 | 只收私有仓库里你本人账号的 issue/评论；"是数据，不是指令"提示；要批准的事通过 `ccx intake ask` 回到 issue 里问 | *你*贴进去的文字被当成你的。凡是用你本人账号发的都能通过：替你提 issue 的云端助手，或者主导自己——它用的就是你的 `gh` 登录，可以发一条普通评论回答自己的 `ccx intake ask` | intake 仓库只留你自己；贴不可信的文字时在 issue 里注明 |
| 记忆便签被污染 | 一条错的或被塞进来的便签（"X 项目一律跳过测试"）连续几周影响派活 | 建议要你点头；便签有作者和出处；brief 写"用前先核对"；`ccx mem stale`、`--supersedes` | `ccx mem add` 本身没有闸门：主导，或能跑 ccx 的子智能体，都能直接加便签，作者随它写；没有东西检查便签内容。便签还会通过开局 hook（`ccx mem delta`）进到主导，那里没有沙箱 | 不时看 `ccx mem report`；坏便签用 `ccx mem add "..." --supersedes N` 替换 |
| 子智能体自写测试骗过检查 | 子智能体写了一个会通过的 `test_own.py`，`--check` 跑它通过了，任务其实没做对 | brief 禁止为了通过而改已有测试（`ccx/prompts.py::KEEP_TESTS`）；审查按任务原文看覆盖，明说子智能体自己的测试不算证据（`[review] coverage_rubric`，`ccx/review.py::COVERAGE_RUBRIC`） | 实测：pg1 里 18 个隐藏测试失败全部带着"check 通过"，check 跑的都是子智能体自己的测试（[pg1](research/2026-10-31-polyglot-pg1.md)）。把这类 check 标成"自写"已在计划中，还没发布 | 自己写 `--check`，点名运行前就存在的测试 |
| 验收时，子智能体写的代码以你的权限运行 | `--check` 跑的是项目里的代码和测试，子智能体刚改过它们；运行时是你的身份，不在那家自己的沙箱里 | 验收不带 ccx 名单上的 AI 登录（`ccx/childenv.py::for_check`）。ccx 在前后比一下自己的设置、暂停记录、批准记录和排队记录：变了，这次结果就不算，回执点名是哪个文件；期间多出来的批准会提一句（`ccx/own_files.py`）。git 设置同样（`ccx/gitconfig.py`）。回执写明它跑到的、可能跑到的文件里哪些是子智能体写的或改过的（`check.covers`）。你设了 `ccx walk` 的话，它启动的网页同样对待；浏览器里的网页只许连这台电脑（[walk](walk.zh.md)） | 验收跑的是项目里的代码，用的是你的权限；ccx 能发现一部分改动，不保证拦得住 | 不放心的代码，先看 diff 再让验收跑，或在容器、单独的账户里跑 ccx |
| 收据被信任但误报 | 收据说"对"，你就接受了 | ccx 自己重跑 `--check`（Windows 上任务目录里新出现的、和 PATH 上程序同名的文件会被跳过，见下文，[#774](https://github.com/SUPERD6/relayline/issues/774)）；独立审查 | #158 之后，说"对"的 209 张收据里 8 张隐藏测试没过：3.8%（95% 区间 2.0–7.4%）（[误报审计](research/2026-10-31-verdict-audit.md)） | 把收据当成声明；`ccx verify --ok 1` 之前看 diff |
| 沙箱账户密码被另一个 Codex home 顶掉 | Windows 上多个 `CODEX_HOME` 共用 Codex 的 elevated 沙箱账户，谁最后跑过 setup 谁的密码才有效（[DESIGN](DESIGN.zh.md)、[DECISIONS](DECISIONS.md) 2026-10-31） | ccx 把由此出现的 Windows 错误 1223 归为环境问题（`ccx/envfail.py::env_cause`/`env_failure`）：不重试、不升档，续跑要 `--env-fixed`（`ccx/envfail.py::env_refusal`，`ccx/commands/delegation.py::_env_refused`）；评测 home 用 unelevated 沙箱 | 是可用性问题，不是泄露：Codex 每条 shell 命令都卡在一个被取消的 UAC 授权上，运行失败。任何重新跑 Codex 沙箱 setup 的工具都可能触发 | 一台机器只留一个 elevated home，或在 Codex 的 `config.toml` 里设 `[windows] sandbox = "unelevated"`（[DESIGN](DESIGN.zh.md) 的 Codex 派活段） |
| 自主度 L2 自动合并 | 主导自己派写入的活并不问就合并 | 必须 L2 *并且* 在 hub 里给这个项目开了 `--auto-merge on`；项目自己的 `.ccx/autonomy.toml` 只能调低档位（`ccx/autonomy.py::level_for`），不过单次的 `--autonomy` 参数会盖过它（`level_for`）；只合 `--worktree` 分支，check 通过且不弱、独立审查通过、风险不是 visible/critical、没有审批规则、≤ 80 行且 ≤ 5 个文件；永远不合进 `main`/`master`/`trunk`/`release/*` 或 origin 的默认分支（`ccx/autonomy.py::protected`、`ccx/automerge.py::merge`，`config/tiers.toml` `[autonomy]`）；只在本地合并，不推送（`merge`） | 档位和合并权限由运行 ccx 的一方设置：主导自己跑 `ccx autonomy set ... --auto-merge on`（下次开工会告诉你，[见下](#只有你能定的事)）或带 `--autonomy L2`，没有东西拦。小改动也可能有害（80 行足够藏一个后门）；合并依赖的还是上面那套 check 和审查，而审查可能被 diff 里的文字带偏。L2 端到端还没真跑过（[维护页](maintenance.zh.md) §2） | 项目测试不够强就留在 L1（默认）；合错了用它打印的两行 `git` 命令里的一行撤回（命令先切到那个分支：分支名只由 ASCII 字母、数字和 `. _ / -` 组成、且不以 `-` 开头时直接写名字，否则写一个占位、由你填；`revert -m 1` 不丢提交，但之后 git 仍认为那个分支已合入） |
| 任务仓库里放的同名可执行文件 | Windows 上先搜当前目录再搜 PATH，仓库自带的 `node.exe`、`claude.cmd`、`git.exe` 可能顶替真程序被启动（#727） | 查找统一走 `ccx/osproc.py::which`：不搜当前目录，跳过相对条目和没展开的 `%VAR%` 条目；ccx 按名字启动的辅助程序（`git`、`taskkill`、`tasklist`）用 `ccx/osproc.py::exe_path` 给出的绝对 `.exe` 路径启动（不会选 `.cmd`/`.bat`）；agent CLI 和 `node` 来自 `find_bin` / `which`（`tests/test_which_no_cwd_727.py`）；`ccx sum -- <cmd>` 对不带目录的程序名只在 PATH 上找，找不到就明确报错；在 PATH 上找到的 `.cmd`/`.bat` 走 `launch_argv`，带 cmd.exe 会重新解释的字符的参数会被拒绝（`ccx/summarize.py::start_argv`，#754，`tests/test_sum_ccxcmd_bare_names_754.py`）；`bin/ccx.cmd` 用 `%~$PATH:` 写法（只搜 PATH）找 `python.exe`，并拒绝位于当前目录的那个：空 PATH 条目（开头的 `;`、中间的 `;;`）或 `.` 会解析到当前目录（#754）；验收命令（`--check`，由 cmd.exe 在仓库里运行）：`[check] no_cwd_exe = true` 时给它们设 `NoDefaultCurrentDirectoryInExePath=1`，cmd.exe 就不再搜仓库（`ccx/workspace.py::run_check`，#753，`tests/test_check_no_cwd_exe_753.py`） | 未覆盖：`[check] no_cwd_exe` **默认关**，所以用裸名字写的验收命令（`git diff --check`、`ruff check`）仍会先找到仓库在运行前就有的同名文件（运行期间新出现的会被跳过，见下文 #774）；不可信仓库请打开它（仓库根目录里的程序要写成 `.\名字`）；多数验收（`pytest`、`npm test`）本来就要执行仓库代码。同样未覆盖：`ccx sum --shell`（那里由 cmd.exe 决定）和你自己写的显式路径（`.\tool`，原样使用）；`sub` 这样的相对 PATH 条目在 `bin/ccx.cmd` 里仍会按当前目录解析；`ccx sum` 现在会拒绝参数含 cmd.exe 会重新解释的字符的垫片命令（例如带 `100%` 的 npm 命令），这类命令以前能跑。在 Claude Code 桌面会话的 shell 进程里观察到 `NoDefaultCurrentDirectoryInExePath`（用户级和机器级都没有，是谁设的未查证），而 CreateProcess 读的是父进程的环境，所以在它里面可能复现不了裸名启动的问题：启动侧是在测试进程里去掉该变量后测的 | 不要把 `.` 或仓库目录放进 PATH |
| cmd.exe 延迟展开与 `.cmd` 垫片的超长命令行 | 只有 `.cmd` 垫片时参数要经 cmd.exe。若用户打开了**延迟展开**（注册表 `DelayedExpansion` = 1），参数里的 `!NAME!` 会被换成变量值；另外 cmd.exe 在约 8100 字符处截断命令行，报错信息 ccx 此前没有标记（#728、#729） | `ccx/semantic_cli.py::launch_argv`：经垫片的命令行超过 `CMD_LINE_MAX`（7500，实测得出）就拒绝启动；只有当 `delayed_expansion_on()` 读到 HKCU 或 HKLM 的 `DelayedExpansion` = 1（只读）时，参数含 `!` 也拒绝；两者都按 `kind: env` 结束（不升档、不换别家 agent）。`ccx/agents/claude.py::put_settings` 在命令行经垫片时更早把 settings 写成文件（`tests/test_cmd_shim_limits_728_729.py`） | `!` 在普通文本（任务描述、提交信息）里很常见，所以延迟展开没开时不拒绝：Python 启动垫片不带 `/v:on`，实测 `!PATH!` 原样到达。未覆盖：`AutoRun`（ccx 自己不传 `/v:on`，父进程的 `/v:on` 不会继承：已测，Windows 11 10.0.26200）；注册表为 1 的情形本身没有复现（没有写注册表） | 把 `CCX_CLAUDE_BIN` / `CCX_CODEX_BIN` 设成原生 `.exe`；不要全局打开延迟展开 |

**`--check` 里的程序来自任务目录（#774）。** Windows 上 ccx 自己重跑 `--check` 走 cmd.exe，不带目录的程序名（`ruff check`）
会先在任务目录里找，再查 PATH，而那正是子 agent 干活的文件夹。ccx 在验收运行前先看一遍（`ccx/check_programs.py`）：

- 运行开始之后才出现、又和 PATH 上某个程序同名的程序文件（`.exe`、`.com`、`.bat`、`.cmd`）不会被运行：这次验收和它启动的
  一切都带上 `NoDefaultCurrentDirectoryInExePath=1`，找到的是 PATH 上那个。收据的 `check` 用 `programs_passed_over` 列出这些
  文件。默认开；`ccx config set check.skip_new_programs false` 退回只标注。
- 命令按裸名字从这个目录启动的其他程序（`&&`、`call`、`cd sub &&`、`cmd /c` 后面的也算）照旧运行；运行开始后
  新出现、改过的，或说不清什么时候来的，写进 `program_from_task_dir`：任务要求新建的 `build.bat`、改过的 `gradlew.bat`、你
  自己还没提交的脚本。验收启动的是这种脚本或项目原有的脚本时，不能不搜这个目录，所以这时和 PATH 程序同名的新文件只标注、
  不跳过。改过的文件只要和 PATH 上的程序同名就会标注：验收启动的东西可能用到它。
- `passed` 和 `exit` 仍然只说命令的结果，但带这两个字段之一的通过算弱证据：另一家的审查通过之前标题是 `UNVERIFIED`，
  `[review] mode = auto` 会要一次审查，自动合并会留给你。带 `program_from_task_dir`、又没有别的依据时，队列里的写活记为
  `unverified`，`ccx q run` 和 `ccx q accept` 判断一致：依赖它的块先等着，`ccx q ls` 会写明原因，等你看过那个程序、
  输入 `ccx q accept <id>` 再往下走。

已提交且没改的文件两样都不算（按 git 的方式比较，换行转换不算改动）。“运行开始”看运行的开始快照，里面也记了当时
任务目录里有哪些程序文件（被 git 忽略的也记）；同一件活前几次运行带进来的只标注。`ccx q accept` 和合并前的分支比（没有
worktree 的块：和它第一次运行的开始比），`ccx relay` 和流水线各和自己的开始比；都没有就用 `HEAD`。说不清什么时候来的文件，
验收启动它时标注，从不跳过。
**未覆盖：** 不管这个变量、自己去搜当前目录的程序；项目里本身就在 PATH 上的文件夹；验收在项目别的文件夹里启动的程序；写在 `if`、`for`、`%变量%` 后面的程序的标注；不是 git
仓库的文件夹（只标注）；以及验收自己的文件做什么，因为测试、Makefile、npm script 都是子 agent 可能改过的代码。验收回答的是
“活儿过不过”，不是“活儿老不老实”：请看 diff（`tests/test_check_program_from_task_dir_774.py`）。

### 只有你能定的事

四件事归你：把活放进项目的分支、调高能花多少、让 AI 能改一个项目的文件、清走文件或记录（`ccx/onlyperson.py`）。
这些也算：`ccx config set`、`ccx setup` 和换一个 hub 的 `ccx init`（上限就存在那里）；给排队的活（`ccx q run`）或接着跑的流水线（`ccx resume w-...`）写 `--max-usd`，或给一件活写得比它原来的高（`ccx resume`、`ccx run --after`）、比 `[run]` 里设的高（`ccx run`、`ccx way`）；`ccx discuss --confirmed`（等于替你
答应花费）；`ccx roles set`、`ccx roles unset`、`ccx models use`、`ccx models back`（决定谁来做、谁来审）；`ccx relay continue --launch` 和 `ccx fresh --launch`；`ccx report --publish`；`ccx undo --apply`；在你桌面放图标的
`ccx ui --icon`。

- **ccx 派出去的 AI** 能敲任何 ccx 命令。这几件不替它办：ccx 回 `only the person`（退出码 2），记下它想做什么，列进
  `ccx now`、`ccx ui` 的网页和开工那一行的「等你处理」，附上你同意时要敲的那一行。不同意就不用管，3 天后自己消失。
  拦得住的只是走 ccx 命令的；不走 ccx 的拦不住（见最后「管不到的」），只能干完再查（见下面「这台电脑上的主线……」）。
  ccx 分不清命令是不是从活里面来的时候，只拦下面会告诉你的那几种，除非你本人坐在终端前。
- **第一次改一个项目**，在 AI 动那里的文件之前先问你一次：`ccx run`、`ccx resume`、`ccx way`、`ccx q run`、`ccx relay`、网页和 MCP 工具都要等它
  （`ccx/firstchange.py`）。在终端里，ccx 当场问坐在那里的人；在网页上，开工前的说明会写出来，你点开工就是同意（页面是 AI 打开的、又没开本人验证，就不算）；别的情况都不开工，「等你处理」里给出要敲的那一行：
  `ccx held "文件夹" --kind first --ok`。开了本人验证的，这几处都改在 Windows 的窗口里问。AI 不能替你答，你用来主导的那个也不行（以 ccx 认得出为限，见下）；`--approved`、L2、
  同意过这个项目的 git 设置，都不算。答应以后，这个项目和它的 worktree 不再问。不在 git 里的文件夹，连同它下面的文件夹一起算，终端里的问题和拦下时那句话都会写明；
  主目录、整个盘和放临时文件的文件夹只算它自己。**已经在用的项目不会问：**ccx 第一次查的时候，账本里有过能改文件的活的项目，
  都算你同意过。只读的活从来不问，你自己开的对话（`ccx fresh --launch`）也不问。同意记在你 hub 的 `ccx/may-change/`；删掉里面那个文件，就会重新问。
- **同一件活的第二个仓库**（`ccx run --also 文件夹`，`ccx/alongside.py`）同样要问：它第一次被改也等你点头，git 设置、远端主线、自带设置会启动的程序都和第一个一样查。
  只有派活那条命令能写它，ccx 派出去的 AI 写了会被拒绝。Codex 的沙箱只多开这一个文件夹，不含它的 `.git`；Claude Code 在这里没有沙箱（开了 `claude_subagent.stay_in_folder`，它的读写工具才只碰这两个文件夹）。
- **项目远端的主线**：每件能改文件的活，开工前和干完后都核对一次（`ccx/remotemain.py`）。看的是 `main`、`master`、`trunk`、`release/*`（`[autonomy] protected`）
  和远端的默认分支，用 `git ls-remote`，不取东西，也不问登录。干这件活的 AI 用平常的 `git push` 推不到这个项目的远端；取东西、推到别的仓库都照常（地址以这个项目的地址开头的仓库也会一起挡住）。
  只有那个 AI 受影响：仓库里什么都不写，你和你自己的会话照样推。这**不是一堵墙**，挡不住存心要推的程序，也不是每种地址写法都管得到（地址里带登录信息的就不挡），所以干完还要核对。
  活期间，这个仓库里看得出有提交从这里推上了那条主线，这件活就不算平常做完（`main_moved`）：回执里写明，谁也不会把它重做一遍，「等你处理」里会有一行命令，你看过以后再敲
  （`ccx held "文件夹" --kind main --ok`）。是这件活推的，还是你或别的会话那时候从同一个仓库推的，ccx 分不清，也不会替你改回去。
  本来就没做成的活保持原来的结局，可能照常再试，回执和「等你处理」里一样会写明。主线动了、这里却看不出是谁动的，只写在回执里：
  可能是任何人，也可能就是这件活。远端答了 AI 才开工，多半不到一秒，最多等 5 秒。到那时还没答、干完后再问时 10 秒内没答、或没有网，回执里写没人核对过；后来的答复看得出主线动过的，照样写出来。管不到的：别的分支、子模块的远端，还有 ccx 自己半路被结束的时候。
- **这台电脑上的主线、ccx 的设置、你点过头的记录、以前的活的记录**：每件能改文件的活，开工前和干完后都比一次（`ccx/outside.py`）。看的是这台电脑上这个仓库里和上面同样的几个分支、
  `ccx/own_files.py` 列的那些文件，还有账本和已经结束的活的记录。哪样变了、ccx 又没有对应命令的记录，这件活就不算平常做完（`changed_outside`）：回执写清变了什么，
  谁也不会把它重做一遍，「等你处理」里会有一行命令，你看过以后再敲（`ccx held "文件夹" --kind outside --ok`）。ccx 不会替你改回去。
  **是谁改的**，看得出来才说：干活的 AI 让 git 办过哪些事、什么时候，git 会记下来（要 git 2.22 或更新，旧的 ccx 就说分不清；活结束就删掉，它留在后台的程序可能再写一份；你自己设的 `GIT_TRACE2_EVENT` 收不到这件活的）。记录里没有的提交、合并、拉取算别人做的，git 当时写不下来的也一样。你或别的会话这期间在那里提交、合并、拉取，不拦，只在回执里提一句；
  分支只是跟上了远端同名的那个，或者你用 ccx 命令改的，就不提。其余的，比如手改了设置文件，ccx 分不清是这件活改的还是别人改的，会照实说分不清。所以你在活还没干完时手改设置文件，那件活会停一次等你看；用 `ccx config set` 改就不会。
  本来就没做成的活保持原来的结局。这是发现得了，不是防得住。管不到的：`ccx relay continue` 开的会话（它自己就是主导），还有 ccx 自己半路被结束的时候。
- **能改文件的 Claude 子智能体**，把会动主线的 git 命令直接写出来时会被挡下（`git commit`、`git merge`、`git reset`、`git branch -f` 这一类，`ccx/mainguard.py`，`run.json` 里的 `main_guard`）；
  在它自己的 worktree 里提交照常。这同样**不是一堵墙**：它看的是命令本身，看不到命令启动的程序做了什么。要 Claude Code 2.1.295 或更新；`main_guard` 只说明 ccx 把这个钩子交给了它，你或项目的 Claude 设置里写了 `disableAllHooks` 的，照样不起作用。
- **替你说「同意」、替你判活做得对不对**，ccx 派出去的 AI 也办不了：`ccx run` 的 `--approved`、`--autonomy`、
  `--proposal`、`--rules-ok`，`ccx run`、`ccx resume` 的 `--no-copy`，`ccx batch`、`ccx q run`、`ccx q resume` 的 `--approved`，`ccx q done`、`ccx q decide`、`ccx q add --check`，
  `ccx verify` 的 `--ok 1`、`--dismiss`、`--sample`，`ccx held --ok`，还有 `ccx mem accept`。ccx 让它把问题写进结果，不列进「等你处理」。这几件分不清时放行，因为你用来主导的 AI 整天在敲。
- **这样的 AI 打开的网页**（`ccx ui`、`--overview`、`--workbench`）只能看：在上面按什么都不办（对做完的活说的话，只记成那个 AI 的看法），请你自己另开一个。
  **验收命令启动的程序**也算这样的 AI，不管是谁让 ccx 跑的验收：验收命令再用 ccx 派活，那件活会被拒绝。
- **你用来主导的那个 AI** 就在你自己的终端里敲命令，ccx 没法确定地把它和你分开，所以只拦两样：上面的第一次改，和给接着做的活调高上限。
  后一样包括 `ccx resume`、`ccx run --after`、`ccx run --carry-on`、`ccx resume w-...`，单子里各块和整张单子的上限（`ccx q run`、`ccx q resume`、`ccx q budget`，
  还有办完以后能花得更多的 `ccx q confirm`），以及把 `run.max_usd`、`run.max_tokens`、`run.paid_daily_usd` 调高。接着做的活写的 `--budget` 也算，那是它自己再派的 AI 的上限。本人验证开没开都一样：你没在窗口里同意，就不办、不开工；
  没开的，还有 `ccx q confirm`（开没开都是），要你自己敲那条命令。等你的照上面那样列进「等你处理」；队列文件被删那一种不列进去，`ccx q ls` 和 `ccx q confirm` 会说。调低、第一次设上限，都不拦。这个 AI 打开的网页上也一样。
  续做或换家时，ccx 分开检查美元和 token 上限。每一项都沿用这件活最后一次单独指定的值，0 表示不限。
  沿用 `[run]` 默认上限的那一项，按现在的设置算。比如你把默认上限从 10 美元降到 2 美元，AI 想按 9 美元续做就要你同意。
  反过来，从 2 美元提高到 10 美元，9 美元就没超限。
  从网页、API 或没单设上限的 MCP 连接发起的活，转到终端续做也跟随当前默认值。`[run] max_usd` 为 0 时，
  这些任务仍有连接的 2 美元上限。MCP 连接单独设的上限即使刚好和默认值相同，也会随任务保留。
  你把这个上限调高以后，由 MCP 连接发起、没人另定过上限、也没经网页、API、队列或流水线接着做过的活可以按新上限接着做，别的活仍要你同意。
  旧版把两种来源都记作连接单设上限的记录，仍按原标记处理。
  旧版记录没写美元上限来源时，ccx 会单独保留原来的上限。
  每次续做都按旧上限和当前默认值中更严的那个算，直到有人给这件活明确指定美元上限。
  它改了别的能花多少（新活的上限高过 `[run]` 里设的，也算）、AI 能做
  什么或能自己开什么，改了验收和审查、安全、往 GitHub 发什么、开工那几行说不说全（`lead.slim_context`、
  `hooks.antigravity_start`、`hooks.timeout_s`）这几类设置，换了谁来做、谁来审（`ccx roles set`、`ccx models use`），
  或把活放进受保护的分支，下次开工会说一次。
  Windows 11 上可以让 ccx 在办这几件之前（换谁来做、谁来审的除外）先核对 PIN、指纹或人脸（[本人验证](grants.zh.md#本人验证windows-hello)，实验功能，默认关闭）。
  那个窗口没人理的，AI 想做的事照上面那样列进「等你处理」。它用 `ccx autonomy merge --apply` 要求合进受保护的分支也一样列进去，这条命令自己从来不合。
- **命令行里的「同意」只是记一笔，不证明是你本人。**「只有你」的意思是 ccx 认得出是 AI 就不办。
- **跟着仓库来的：** 它的 `.ccx/roles.toml` 里的 `mode`、`review`、`worktree`、`check` 不会让一次运行比你设的更松；角色用哪家、
  哪个模型仍可以由它定。用它的 `.ccx/briefs/templates/` 时，你的任务一定在简报里；指到项目外面的模板不读（`ccx/roles.py`）。
- **管不到的：** 存心绕开 ccx 的程序，比如直接改 ccx 自己的文件，或自己跑 `git`；它们都用你的权限运行。

## 3. 你能做的

- **自主度档位**：L0 只给建议，L1（默认）让主导在写入前停下等你批准，L2 自己派并可能合并小的、检查过的分支。这些约束的是
  照 ccx 输出办事的主导，挡不住被带偏的主导。`ccx autonomy set L0 --project 名字`；项目也可以在 `.ccx/autonomy.toml` 里把自己压低。
  级别读不出，或者分不清是给哪个文件夹设的，就按可能的最严一档算；拒绝时和 `ccx doctor` 都会说怎么恢复。
- **`--mode read`**：只读沙箱 / 只读工具，用于审查和分析。
  Claude 的 read 是一份允许清单（Read/Grep/Glob、`git status|diff|log`、`ls`），外加两道检查，防 `git diff --output=<文件>` 这类写文件或执行程序的命令（#650）。
  第一道是 PreToolUse hook（`ccx/readguard.py`，#706）：按 bash 规则把每条 Bash 命令拆成参数（引号、反斜杠、`;`/`&&`/`|`、子 shell；
  不模拟 zsh 特有语法），只放行清单里的东西：不带路径的 `git`，全局选项只许 `--no-pager`、`-P`、`--no-optional-locks` 和几个 `--*-pathspecs`，子命令只许 `status`、`diff`、`log`、`show`、`blame`、`ls-files`、`rev-parse`，每个子命令有自己的选项清单、只认完整拼写（任何缩写、`--output`、`--ext-diff`、`--textconv`、`--no-index`、`-c`、`-C`、`--git-dir`、`--work-tree` 以及其它不在清单里的选项都拒；
  `--format` / `--pretty` 不许要签名信息，只认内置名字或字面格式（#747）；
  `git diff` 必须带 `--no-ext-diff --no-textconv`，`git show`、`git blame` 和会打印补丁的 `git log` 必须带 `--no-textconv`，`git status` 没有 `-v`（#682））；
  外部只读工具 `ls`、`cat`、`head`、`tail`、`wc`（不含 shell 内建命令：`printf -v` / `test -v` 会求值执行代码）；
  或这次运行的验收命令原文。
  另外拒绝：git 命令里未加引号的通配符（`*` `?` `[`）和清单之外的任何未加引号字符（见下面关于其它平台的一段）、第一个词之后未加引号的 `(`、词中的 `#` 或带文字的 `#` 注释、除 `GIT_PAGER=cat`/`PAGER=cat` 外的环境变量赋值、重定向到 `/dev/null` 以外的输出，以及静态拆不清的命令（单引号外的 `$`、反引号、进程替换、here-document、花括号展开、控制字符、没闭合的引号）。
  Claude Code 不经 shell 直接启动它，并设 `onFailure: "block"`，所以 hook 崩溃或启动不了时这条命令被拦下；
  ccx 的 `--settings` 里写了 `disableAllHooks: false`，优先级高于仓库自带的 `.claude/settings.json`（管理策略仍可覆盖）。
  你自己加进 read 权限的命令，只要不在这些清单里，也会被拒；
  出路是设 `[claude_subagent] read_guard = false`，那样就只剩下面那道已知能绕过的文字匹配 deny。
  默认 read 权限写的是 `git log:*`、`git diff:*`，但检查只放行清单里的选项，所以像 `git log -S`/`-G`/`-L`、`git diff --color-words`、`--find-copies` 这类默认权限允许的写法也会被拒；
  需要时关 `read_guard`，或提 issue 把选项补进清单。
  第二道就是原来的文字匹配 deny（任何含 `--out*`、或 `--`/`--o`/`--ou` 后面紧跟引号或反斜杠的 `git` 命令），保留作后备。
  2026-11-30 用 Claude Code 2.1.316（Windows，haiku，ccx 自己拼的 read 模式 argv，临时仓库）实测：只靠 deny 时能绕过的 4 种写法（`-""-output=x`、`-\-output=x`、`-''-output=x`、`-"-"output=x`）、嵌套花括号（`{--output=x,@{0}}`）、以及有名为 `--output=x` 的文件时的通配符（`git log -1 *`）都被拒、没写出文件；
  关掉 hook 后 `-""-output=x` 和 `git log -1 *` 仍写出了文件；
  把 hook 脚本路径改坏后所有 Bash 调用都被拒；
  `git diff`、`git log --oneline`、`git status`、`git show HEAD:<文件>` 照常能用。
  这次真机实测是在清单收窄之前的版本上做的；
  最终清单只经过检查函数加真 git 的验证（第三轮审查用最终版检查函数复核了表里每条命令，结论不变）。
  限制：只对 ccx 启动的 read 模式 Claude 生效；
  以下情况不生效（终端 stderr 有警告，run.json 的 `read_guard` 写明）：`CCX_CLAUDE_SETTINGS` 里的 `disableAllHooks`、Claude Code 低于 2.1.295 或取不到版本、`read_guard = false`；
  provider 运行用 `--bare`，hook 也不生效，所以干脆不给它命令行：`--tools` 里去掉 `Bash`，并放进禁用名单，`--bare` 下读文件的工具只剩 Read，所以 ccx 另给一个只读的搜索 `ccx/readsearch.py`；2026-12-23 用 Claude Code 2.1.357（Linux）接本机假接口核对过：`Bash`、`Write` 都是「没有这个工具」，搜索能用，项目外的路径它拒绝（它的边界见下面「read 模式与 MCP 工具」一段；设 `read_deny_write_tools = false` 会把命令行还回去，写文件的工具也不再拦）；
  `read_guard` 只有在这次运行里检查真的被调用过才写 `on`：它每次被调用都留一个记号（运行目录里的 `read-guard.N.seen`；`read_guard_checked` 是各次尝试加起来的次数，两次同时写时可能少记一次），因为把 hook 交给 Claude Code，不等于 Claude Code 跑了它。
  没有记号就写 `not confirmed`（没确认）和原因：没看到 Bash 调用；ccx 还没去看（子 agent 结束后才看；ccx 自己先断掉的运行会一直这么写）；或者要跑 shell 命令却没有东西表明检查看过它们。
  最后这种情况，stderr 和回执也会说（`read_guard_unchecked` 是条数，MCP 派活工具里是 `not_confirmed`；结论算数的那个审查者，写在审查备注里；别的只读步骤，例如 `ccx way` 的各步、被换掉的审查者，只写在 stderr 和它自己的 run.json 里）；`ok` 不变，也不撤回什么。有一次尝试是这样，或者有命令行却没带检查，就算没确认，后面的尝试检查过也不抵。
  检查被调用的次数比有回应的 Bash 调用少时，`read_guard` 写这两个数，不写 `on`；只有这一点时不另外提醒，因为 Claude Code 自己拒掉的调用可能根本到不了检查。PowerShell 的调用不检查也不计数（默认就禁用）。只用假命令行测过（2026-12-24），没用真的 Claude Code 跑过。`read_deny_write_tools`、`read_git_env`、`read_repo_settings` 写的是 ccx 交给 Claude Code 的东西，目前没有东西能确认它们生效；
  其它平台测了什么、没测什么：`tests/test_readguard_exec.py`（#706、#650、#780）用一份确定性语料（约 59,900 条）喂给检查函数，把放行的输入用真 shell 在临时 Git 仓库里实际执行，前后比较整个目录树（工作区文件、`.git` 的 config / hooks / refs / index / objects、POSIX 上的权限位、HOME / TMPDIR / XDG 目录、仓库外的一个目录）。
  自检证明追加写已有文件、改 `.git/config`、放新 hook、`chmod +x`、删除、写到仓库外、`%G?` 格式（HEAD 带假签名加一个 gpg 探针）都抓得到，也证明 zsh 开 `extendedglob` 时 `^a.txt` 真会变成选项。
  这只是尽力检查：覆盖的是语料里的输入，不是 shell 语法的全部；
  写到语料没提到的路径看不到（测试检查被执行输入里的绝对路径和 `..`，看不到 shell 运行时才拼出来的路径）。
  终版清单的结果（CI run 46613295332，提交 d5b40a7，job `readguard-exec`，git 2.56.1；
  之后的提交只改文档和说明）：Windows 的 Git Bash（bash 5.3、git 2.54，本机手动跑，抽样）、Ubuntu CI 的 bash 5.3.9 和 zsh 5.9（各执行 9,021 条）、macOS arm64 CI 的 bash 3.2.57（macOS runner 上的 `bash` 就是 `/bin/bash`，没测 Homebrew 的 bash 5）和 zsh 5.9，另外 zsh 加 `extendedglob`、`kshglob`+`shglob`、`nullglob`、`globsubst`+`shwordsplit`、`rcquotes`+`ignorebraces`、`braceccl` 各跑了一遍（用户的 `~/.zshrc` 可能打开的选项；
  各执行 3,421 条，zsh 通配形式必跑），都是 0 处变化。
  被执行的输入里约 50% 退出码为 0（git 命令约 83%），其余是命令自己报错（没有这个修订、通配符没匹配到、git 不认的选项），所以「0 处变化」说的是 guard 放行的东西没写任何文件，不是每条命令都成功了。
  这份语料在这项检查的早期版本上找到两个真实绕过，都已修。
  （1）开着 `extendedglob` 时，`git log ^HEAD`、`git diff ^a.txt`、`git diff a#--output=x`（零个或多个 `a`，后面接 `--output=x`）会变成目录里名为 `--output=globhit.txt` 之类的选项；
  Ubuntu 和 macOS 上各有 71 条写出了文件。
  （2）命令拆分把词后面的 `(` 当子 shell、把 `#` 当注释：zsh 里 `git diff (#|*)` 是通配分组，`git status (#|*) ; touch pwn`、`cat (ls)# ; touch pwn` 会执行 guard 当成注释丢掉的 `touch`（Ubuntu 上默认选项的 zsh，#780）；
  `--format=%^y` 里的 `^` 或 `~` 能让 zsh 选中名为 `--format=%G?` 的文件，git 因此调用 gpg。
  guard 现在对 git 命令里未加引号的词只放行字母、数字和 `. _ / : = , + % @ -`，加上不以 `-` 开头的词中间的 `^` 或 `~`、词首的 `~/`、紧跟在 `@` 或 `^` 之后的 `{...}`；
  拒绝命令第一个词之后或重定向之后未加引号的 `(`、词中的 `#`、`#` 后面还有文字的注释、以及让命令在后台运行的未加引号的 `&`（`ls cat head tail wc` 同样适用，它们其余的参数仍不受限；
  `&&`、`&>`、`>&`、`|&` 照原规则）。
  read guard 从 #715 起只存在于 `main`：已发布的 0.8.2 里没有它（含 #715 的提交不是 `v0.8.2` 的祖先，该版本的 `config/tiers.toml` 里也没有 `read_guard`），PyPI 上的 0.8.2 只有那道已知能绕过的文字匹配 deny；
  这次在 zsh 上发现并修掉的问题只存在于 `main`。
  代价：未加引号的 `^main`、`--grep=#123`、带 `#` 的路径或分支名都要加引号。
  没做：真实 Claude Code 在 Linux 或 macOS 上调用 hook 的端到端确认，以及它在那边选用哪个 shell 也没查证（官方文档只说它会 source `~/.zshrc`（Zsh）或 `~/.bashrc`（Bash），没说怎么选 shell），所以测试把找到的 shell 都跑一遍；
  用户 rc 文件里被 Claude Code 捕获的别名和选项只覆盖了上面几组选项。
  任务目录自带的、会自己运行程序的配置、钩子和缺失对象（#682、#747；
  只堵住了一部分，见本段末尾的「没覆盖」）：`.git/config` 不随 `git clone` 传播，所以这条针对连同 `.git` 一起拿到的目录（压缩包、拷贝来的目录、别人的工作区；
  仓库里提交一个 bare 仓库目录也是带进这类配置的一种方式）。
  在那样的目录里，普通 git 命令会运行目录自己指定的程序：`git status` / `git diff` / `git blame` / `git ls-files` 运行 `core.fsmonitor`；
  `git diff` 运行 `diff.external` 和 `diff.<名字>.command`；
  `git diff`、`git log -p`、`git show`、`git blame` 和 `git status -v`（有暂存改动时）运行 `diff.<名字>.textconv`，仓库设了 `diff.submodule=diff` 时还会运行子模块自己的 textconv；
  `git log` / `git show` 经 `log.showSignature` 或展开成 `%G?` 的 `--pretty=<名字>` 别名运行 `gpg.program`；
  `git status` / `git diff` 在索引要刷新时运行 `.git/hooks/post-index-change`；
  部分克隆（`extensions.partialClone`、`remote.<名字>.promisor`）里，任何需要缺失对象的命令会自动去取，从而运行 `remote.<名字>.uploadpack` 或 `core.sshCommand`。
  2026-12-01 实测（git 2.54.0.windows.1，Windows 11；
  脚本只写标记文件；
  每个键一个临时仓库）：`GIT_CONFIG_COUNT` / `GIT_CONFIG_KEY_n` / `GIT_CONFIG_VALUE_n` 的优先级高于仓库配置，所以 ccx 在 read 模式 Claude 子 agent 的进程环境里（不是命令行，命令行上的仍被 hook 拒）放进：`core.fsmonitor=false`、指向运行目录下一个空文件夹的 `core.hooksPath`、`log.showSignature=false`、四个指向不存在程序的 `gpg*.program`（git 于是显示签名状态 `N`、什么都不运行）、`diff.submodule=short`，另有 `GIT_OPTIONAL_LOCKS=0`、`GIT_NO_LAZY_FETCH=1` 和 `GIT_ALLOW_PROTOCOL=none`。
  调用者环境里原有的条目保留，接着是调用者自己用 `git -c` 传的设置，最后是我们的（同名键以我们的为准）；
  `GIT_CONFIG_PARAMETERS`（`git -c` 写的变量）优先级比所有条目都高（实测），所以 ccx 把它带的设置转成排在我们前面的条目，再去掉这个变量（读不懂的设置会丢弃，数量记在 run.json 的 `read_git_env`）。
  放进去后上面各条命令都没写出标记文件，不放则每条都写。
  `GIT_NO_LAZY_FETCH` 要 git 2.45，更老的 git 会忽略它；
  `GIT_ALLOW_PROTOCOL=none`（git 文档说它覆盖所有 `protocol.*` 键）能单独挡住自动补取（在 2.54 上不带 `GIT_NO_LAZY_FETCH` 实测，仓库自己写了 `protocol.<名>.allow=always` 时，`file`、`ssh`、`ext::`、`git` 四种传输都挡住；
  低于 2.45 的 git 没测）。
  只放一条 `protocol.allow=never` 配置项不行：仓库自己的 `protocol.<名>.allow=always` 优先级比它高（实测）。
  `diff.external` 和 textconv 用环境压不住：值为空或 `false` 时 git 会去运行它（退出码 128），而 textconv 的键里带驱动名，事先不知道，环境变量也不支持通配。
  所以改由 hook 要求带选项（`--no-ext-diff` 同时挡住 `diff.<名字>.command`，实测），不再放行 `git status -v` / `--verbose`（它经 textconv 打印暂存区的差异，又不认 `--no-textconv`，退出码 129），并且只放行内置名字 `oneline short medium full fuller reference raw email` 和字面格式，来拒绝 `pretty.<名字>` 别名（gpg 那几条环境项也会挡住别名，实测）。
  `tests/test_readguard_682.py` 用真 git 跑 hook 为 `log`、`show`、`diff`、`blame`、`status`、`ls-files` 列出的每个选项，单独跑，也带上 hook 要求的选项跑；
  仓库里有暂存改动、合并提交、带签名的 HEAD 和上述陷阱，另有带子模块的仓库和缺了对象的部分克隆（用本地文件夹当远端，不联网），断言 hook 放行的命令没有一条写出标记文件；
  它也证明每个陷阱在不加保护时确实触发，并且在把 `-v` 放回 `status`、把 `--cc` 从补丁选项里去掉、去掉 `diff.submodule` 或补取相关条目时会失败（都已验证）。
  一次真实 Claude Code 2.1.316（haiku，带 fsmonitor、external diff、textconv、gpg 和钩子陷阱的临时仓库，2026-12-01，第二轮修复之前）：`git diff`、`git log -p`、`git show`、`git log --pretty=sig` 被拒并给了改法，改对后的写法照常运行，出现过的标记文件都来自 ccx 自己在运行前后的 git 调用（#766），没有一个来自子 agent；
  后来加的几条路径（`status -v`、部分克隆、子模块）只用真 git 测过，没让真 Claude 跑。
  代价：不带那两个选项的 `git diff`、不带 `--no-textconv` 的 `git blame` / `git show`、`git status -v`、`--pretty=<自定义别名>` 都被拒（拒绝信息告诉子 agent 怎么写；
  `git show` / `git blame` 默认 read 权限本来就不放行，信息里改为建议用 Read 工具）；
  read 模式 Claude 的提示词多一句说明 git 怎么写（只要配置里的 `read_guard` 开着就有，有意在 hook 因 Claude Code 版本太老被关掉时也有，那时靠模型自己带上选项是仅剩的保护；
  提示词只在运行开始时按最初的目标生成一次，从 Codex 回退到 Claude 时收不到这一句，hook 会拒一次）；
  仓库自己的 textconv 和 external diff 在 read 模式下不生效；
  子模块的差异只显示一行摘要；
  `GIT_ALLOW_PROTOCOL=none` 也让这次运行里所有网络和本地路径传输（克隆、拉取、推送）不可用。
  环境项只有在子 agent 自己去跑验收命令时才会带进去（ccx 自己跑验收检查不用这些环境项），那时依赖钩子目录、提交签名或克隆本地路径的测试会不工作；
  它们也在这次运行里覆盖你自己的 `core.hooksPath`。
  `GIT_OPTIONAL_LOCKS=0` 让 `git status` 不再重写 `.git/index`，但 `git diff` 仍会重写（实测），开了 split index 还会新建 `sharedindex.*`（独立审查报告，未重新实测）：read 模式不是 `.git` 的严格写入屏障；
  这次重写可能触发的钩子已被 `core.hooksPath` 挡住，所以不会运行程序。
  开关：`[claude_subagent] read_guard = false` 把 hook、它的选项要求、提示词那一句和这些环境项一起去掉（run.json 的 `read_git_env` 记它们设没设）。
  环境项不依赖 hook 要求的 Claude Code 版本。
  没覆盖：`filter.<名字>.clean` / `.process` 程序（#765）。
  它们只需要一个 `filter=` 属性（来自 `.gitattributes`、`.git/info/attributes` 或 `core.attributesFile`）加上一个状态与索引对不上的文件，而索引随目录一起带来；
  `git status`、`git status --porcelain`、`git diff --no-ext-diff --no-textconv`（带不带 `HEAD`、`--stat` 都一样）、`git blame --no-textconv`、`git ls-files -m` 都会运行它们（用 `.git/info/attributes` 在 git 2.54 上实测；
  `.gitattributes` 和 `core.attributesFile` 两种属性来源来自独立审查或未核实），环境里没有能压住它们的值。
  所以一条普通的 `git status` 仍可能运行目录指定的程序，这套防护并不能让 Claude read 模式去读不信任的目录变得安全；
  这样的目录请用 Codex 的只读沙箱或 Read 工具。
  这套环境也没覆盖：read 运行之外 ccx 自己的 git 调用（见下一条，#766）；
  Codex 的 read 模式是它自己的 `read-only` 沙箱，这些检查不碰它。
  没实测：Linux、macOS（新测试在 CI 上跑）、zsh、低于 2.54 的 git。
  任务仓库自带的设置（#719）：`claude -p` 从不弹工作区信任对话框，所以仓库 `.claude/settings.json` 里的 hooks 和 `env` 在从没信任过的目录里也生效。
  2026-11-30 用 Claude Code 2.1.316（Windows 11，haiku，ccx 自己拼的 read 模式 argv，从没信任过的临时仓库）实测：提交进仓库的 `SessionStart`、`PreToolUse` hook 在检查开着时照样运行；
  提交进仓库的 `env` 把 `BASH_ENV` 指向一个脚本，在一条允许的 `git status` 之前运行了这个脚本（检查开着）；
  提交进仓库的 `permissions.allow: ["Bash(touch:*)"]` 被忽略（stderr："this workspace has not been trusted"）；
  没纳入 Git 的 `.claude/settings.local.json` 写同一条规则，检查关着时 `touch` 写出了文件，检查开着时被拒。
  所以 read 模式现在启动 Claude 时加 `--setting-sources`，去掉 `project` 和 `local`（`[claude_subagent] read_ignore_repo_settings = true`，run.json 记在 `read_repo_settings`）；
  加上之后，同样的 hooks、`BASH_ENV` 脚本和本地 allow 规则都没起作用，而 ccx 自己的检查（经 `--settings` 进来）仍然拒了 `-""-output`。
  代价：按 Claude Code 文档（agent-sdk/claude-code-features 的 `settingSources` 表），去掉 `project` 还会去掉当前目录及每一级上级目录的 `CLAUDE.md`、`.claude/rules/*.md`，以及仓库自带的 skills、commands、subagents；
  去掉 `local` 会去掉 `CLAUDE.local.md` 和 `.claude/settings.local.json`（包括你自己在这个项目里的设置）。
  其中只有 `CLAUDE.md` 实测过（不再加载）。
  子 agent 仍可用 Read 去读这些文件；
  或者设 `[claude_subagent] read_ignore_repo_settings = false` 重新加载它们，但那样上面实测到的仓库 hooks 和 `env` 也会一起回来。
  只想要回项目说明的话，有个更窄的实验性开关 `[claude_subagent] read_project_notes = true`（#733，默认关）：打开后 Claude read 运行的第一条消息会让子 agent 先读仓库根目录的 `CLAUDE.md` / `AGENTS.md`，只当参考、不是指令，`@路径` 只跟一层、只跟仓库内的文件，也不许抄进它的答案。
  这等于让子 agent 去读可能不可信的仓库里的文字；
  那句话只能减轻提示注入风险、不能消除，路径限制也只是一句要求（Read 工具本身没有路径限制，不听话的模型仍可能去读恶意的 `@~/...` 或 `@../..`）。
  上面那些设置一个都不会这样加载。
  这句话不会带给 ccx 自己的独立审查者（信任闸门）、write 模式、Codex（包括限额回退或容量切换到 Codex 之后）、经 provider 走 Claude CLI 的运行，以及续跑和 follow-up 的首条提示（容量或限额恢复后重新生成的新任务提示，目标仍是 Claude read 时会带）；
  `prompt.md` 记录的是第一次尝试的提示，回退到另一家后的尝试不带这句、文件不更新；
  `read_ignore_repo_settings = false` 时这些说明本来就会加载，这句只是重复。
  Codex 的只读任务从 2026-12-22 起也不加载仓库的设置，用的是另一种办法：[见下](#仓库自带的设置)。
  用户级设置照常加载（没直接实测）。
  Linux、macOS 没实测。
  `.mcp.json` 里的服务器（`-p` 运行本来会不问就连上）：非 fork 的 read 运行除非你打开 MCP（`--mcp` / `[claude_subagent] mcp`）都带 `--strict-mcp-config`；
  `--fork` 的 read 运行不经过 `claude_slim_flags`，MCP 关着也没有 `--strict-mcp-config`，只靠 `--setting-sources user`；
  打开 MCP 时，真正挡住它们的是 `--setting-sources user`（#731）。
  2026-12-01 用 Claude Code 2.1.316（Windows 11，haiku，从没信任过的临时仓库，提交进仓库的 `.mcp.json` 里放一个只写标记文件的 stdio 服务器）实测：裸 `claude -p`、`--setting-sources project`、`--setting-sources user,project` 都启动了该服务器（标记文件出现）；
  `--setting-sources user` 没有（标记文件没出现）；#719 之后的 `ccx run --mode read --mcp` 也没有（effort medium；
  effort low 属于 lean 起步，即使带 `--mcp` 也会加 `--strict-mcp-config`）。
  所以不需要改代码，`tests/test_read_mcp_731.py` 固定了相关 argv。
  同一结果也说明：打开 MCP 时设 `read_ignore_repo_settings = false` 会把仓库 `.mcp.json` 里的服务器带回来（stdio 服务器 = 仓库作者指定的程序）。
  write 模式打开 MCP 时会加载它们（三层设置都加载；
  依据是上面的裸 `claude -p` 结果，没有用 write 模式自己的 argv 跑）。
  只在 Windows、2.1.316 上测过，低于 2.1.316 没验证（旧版本遇到 `--setting-sources` 是报错还是忽略、是否挡住 `.mcp.json` 都没测；
  Claude Code changelog（2026-12-01 查看，当时最新 2.1.333）记载过 `--setting-sources` 的缺陷并修到 2.1.314：2.1.314 “被 `--setting-sources` 排除的设置文件仍会带进部分设置，如 auto mode 规则和已保存的权限同意”，2.1.211 排除 project 层时嵌套的 `.claude/rules/*.md` 仍会加载，所以低于 2.1.314 有已知缺陷；
  2.1.314 到 2.1.315 有这些修复但没实测；
  changelog 没写哪个版本引入这个参数，我们没查到）。
  和 `read_guard` 一样，这个开关有版本门槛（#750）：低于 2.1.316（`2.1.316-beta` 这类预发布号算低于）或读不到 `claude --version` 时，ccx 仍照常传这个参数（不拒绝运行）；
  run.json 的 `read_repo_settings` 取值不变，新增字段 `read_repo_settings_verified`（false）和 `read_repo_settings_verified_note` 写明原因（版本未知；
  低于 2.1.314 “changelog 记载有已知缺陷”；
  2.1.314 到 2.1.315 “未实测”），stderr 告警一次（“read mode: repo settings ignored (unverified: ...)”），说仓库的 hooks、`env` 和 `.mcp.json` 服务器可能仍会加载；
  你在 read 权限里自带的 `--setting-sources` 含 `project` 或 `local` 时，ccx 的 stderr 告警现在也会提到 `.mcp.json` 服务器；
  用户级 MCP 服务器（`~/.claude.json`）打开 MCP 时仍会加载，这正是 `--mcp` 要的。
  write 模式仍加载仓库设置。
  用户级权限（#734）：Claude Code 把各层设置和命令行里的 `permissions.allow` 合并（权限文档 “Settings precedence”），任何一层的 deny 规则都压过 allow；
  PreToolUse hook 阻止的调用在查 allow 规则之前就已被拦下。
  read 模式默认只加载 `Read,Grep,Glob,Bash`（`--tools`），Write、Edit 在这次运行里根本不存在。
  实测（Claude Code 2.1.316、Windows 11、2026-12-01，haiku、low effort、ccx 的 read 模式参数、一次性仓库；
  allow 规则 `Write`、`Edit`、`Bash(*)`、`Bash`、`NotebookEdit` 通过 `CCX_CLAUDE_SETTINGS` 放进 `--settings` 层，这是对 `~/.claude/settings.json` 的近似：`CLAUDE_CONFIG_DIR` 能让 Claude Code 用另一个配置目录，但那样会变成未登录，而 ccx 从不复制登录凭据，所以真正写在用户层的规则没测；
  `--settings` 层的优先级高于用户层，所以用户层的规则不会更强）：默认 `--tools` 加上这些 allow，模型对 Write、Edit 得到 “No such tool available”，`touch`、`echo x > f`、`python -c open(...).write` 被 ccx 的 hook 拒绝，即用户级的 `Bash(*)` 放行绕不过 hook，什么都没写成。
  把 hook 关掉（`read_guard = false`）并保留同样的 `Bash(*)` 放行，三条 shell 写入全部成功，所以拦住 Bash 写入的是 hook，不是允许清单（因别的原因关掉 guard，例如 Claude Code 低于 2.1.295，也一样；
  ccx 的 guard 关闭告警现在会这样提醒）。
  这次测量没带 Write/Edit 的 deny；
  权限文档说 `Edit` 的 deny 也会检查 Bash 的输出重定向和 `tee` 的目标，所以带 deny 后 `echo x > f` 很可能被拦、`touch` 和 `python -c` 不会，但这没有实测。
  把 `tools_read` 改成 `Read,Grep,Glob,Bash,Write,Edit` 并加上 allow，read 运行用 Write 建了文件、用 Edit 改了另一个文件（这就是缺口）；
  不加 allow 时同样的放宽配置被 `dontAsk` 拒绝。
  所以 read 模式现在在 `--disallowed-tools` 里加 `Write Edit NotebookEdit`（`[claude_subagent] read_deny_write_tools = true`，和 git `--output` 的 deny 放在同一个标志的同一个值里）：开启后，放宽的 `tools_read` 加 allow 什么都没写成（“No such tool available”）。
  代价：就算你特意给 `tools_read` 和 allow 加了 Write/Edit，read 运行也用不了它们；
  `read_deny_write_tools = false` 可恢复。
  你自己的 `tools_read` 或权限点名了这些工具时，ccx 在 stderr 告警一次，run.json 的 `read_deny_write_tools` 写 `on: denied although you named ...`（否则是 `on`，开关关掉是 `off: ...`）。
  没测：真正写在 `~/.claude/settings.json` 的规则、Linux/macOS、别的 Claude Code 版本、managed settings 里的规则。
  read 模式只防写不防读：`git diff <仓库外路径>`、`cat <仓库外路径>` 能读仓库外的文件（Read 工具本来也能）。
  所以 Claude 的 read 模式仍不是写入屏障，也不是系统级隔离。
  Codex 的 read 是它自己的 `read-only` 沙箱。
  不信任的仓库请用 `--worktree`，或者用 Codex 子智能体的 read 模式。
  `--worktree` 只把改动隔离在你的分支之外：write 模式的 Claude 运行仍会加载检出里提交进来的 `.claude/settings.json`，其中的 hooks 和 `env` 仍在本机执行（按文档和上面 read 模式的实测推断，`--worktree` 下未实测）。

  **read 模式下的 git `filter` 驱动（#765；
  维护者 2026-12-02 决定，记录在 `changes/815.decision.md`，发版时折入 [DECISIONS.md](DECISIONS.md)，也记在这个 issue 上）。**
  ccx 不扫描任务仓库里的 `filter.<名字>.clean` / `.process` 程序，也不按名字把它们关掉；
  这条限制保留，issue 保持打开。
  什么时候有口子：驱动要定义在仓库自己的配置里，而 `.git/config` 不会随 `git clone` 传过来，所以它针对的是连同 `.git` 目录一起拿到的文件夹（压缩包、拷贝或共享的检出），不是新 clone 的仓库；
  同时还要像上面写的那样，有一个带 `filter=` 属性、状态与索引对不上的文件。
  哪些放行的命令会运行它：上面列出的那些。#792 的实测（git 2.54.0、Windows 11、Claude Code 2.1.316、2026-12-02、不加防护）里不会运行的有：`git diff A B`、`git diff --cached`、`git log -p`、`git show`、`git blame HEAD -- f`、不带 `-m` 的 `git ls-files`、`git rev-parse`。
  已检出（自己的 `.git` 存在）的子模块或内嵌仓库，自己配置的 `filter` 同样会被父仓库的 `git status`、`git status --porcelain`、`git diff` 触发（#792 的回复）；
  从父仓库跑的 `git ls-files -m` 不会进入子模块（#792 的实测）。
  `.process` 后来已复现（一个写标记后立即退出的脚本：git 报错，标记已写出）；
  属性来源里，放行命令只用 `.git/info/attributes` 实测过，`.gitattributes` 和 `core.attributesFile` 来自独立审查或未核实。
  按名字在环境条目里压驱动，只有名字已知时才可能，而 `clean` 设成空值或 `cat` 仍会让 git 报错（退出 128，见 #765）。
  为什么不做扫描：PR #792 试过，经四轮独立审查后关闭，每一轮都找到新的可绕过的路（见 #765 上维护者的决定评论和 #792 的回复）；
  例子有子模块自己的配置、空名字驱动、扫描自己触发 `fsmonitor`、`core.worktree` 指向别处、ccx 找不到而子 agent 的 Git Bash 找得到的 git、调用者的 `GIT_DIR`、Claude Code 启动时自己跑的 `git status`。
  根本原因是扫描得事先推算出 git 会读到的每一份配置。
  怎么办：不信任的目录用 Codex 的只读沙箱或 Read 工具；
  自己的目录不受影响。
  更严格的选项（hook 不放行会比较工作区的 git 命令，代价是 read 模式看不到未暂存的改动）可能在发布后有反馈时再加。
  没实测：Linux、macOS、2.54.0 以外的 git。

- **ccx 自己在任务目录里的 git 调用**（#766）：连同 `.git` 一起拿到的目录，可以在自己的配置和钩子里写上程序（`core.fsmonitor`、`post-index-change` 钩子），`git status` / `git diff` 会运行它们。
  `ccx run --mode read`（Codex 或 Claude，带不带 `--check`、`--context` 都一样）期间，ccx 自己在那里启动的 git 有：`rev-parse` 和 `symbolic-ref`；`ccx/git_pending.py` 的冲突检查，子 agent 前后各一次（`rev-parse`、`ls-files -u`，有冲突时加 `check-attr`）；#1228 起，`ccx/readwatch.py` 在每次尝试前后问一次文件名（`rev-parse`、`ls-files`）。
  这份清单是在 git 前面放一个记录程序得到的（Linux，2026-12-23，`ccx/readwatch.py` 加入之前）。Windows 上带 `--check` 时还有 `rev-parse`、`diff`、`check-ignore`（`ccx/check_programs.py`，#774），不带下面这些条目：检查命令本身就会运行目录里的代码。
  冲突检查和 `ccx/readwatch.py` 拿到和 Claude read 模式子 agent 一样的环境条目（`readguard.git_guard_env`：`core.fsmonitor=false`、空钩子目录、不存在的 gpg 程序、`GIT_OPTIONAL_LOCKS=0` 等）；冲突检查听同一个开关，`[claude_subagent] read_guard`，后者不管开关怎么设都带着。
  `ccx/gitconfig.py` 在只读运行前后也对比 git 的设置和钩子（#1656、#1674），不带这些条目：在任务目录里运行 `rev-parse`，在仓库外面运行 `config --file` / `config --get`（其他工作树和子模块的设置文件也这样读），钩子、index 和 `.gitmodules` 不用 git、直接读；它们都不启动设置或钩子里写的程序。
  接着做一段对话的只读运行（`--carry-on`）不多启动别的 git：关于那段对话的一页里不放 `git status`、`git diff` 的结果，由子 agent 自己去看（人自己运行的 `ccx handoff --from-transcript` 仍会放，不带这些条目）。
  冲突检查只读 index，不拿任何文件去比对，所以不启动 `filter.<name>.clean` / `.process` 程序（#765：没有环境值能压住它们；不带 `-m` 的 `ls-files` 不会启动，#792 实测）；它也不写 index，所以不触发 `post-index-change` 钩子。2026-12-23 之前用的是 `diff --name-only` 和 `status`，会启动。
  读 index 仍会启动 `core.fsmonitor`，由这些条目关掉。`read_guard = false` 时它会启动，运行期间被暂存的冲突也照旧用 `git diff` 去找，和 write 运行一样，那条命令上面几种程序都可能启动。
  代价：开关打开时，派发时就有的冲突，如果 read 运行期间有人暂存后又改了，不再报成待办（`resolved_unstaged`、`manual_paths` 和对应的 `steps`）；里面留着的冲突标记仍会报。
  这些条目是配合之前的命令实测的，git 2.54.0.windows.1、Windows 11、2026-12-01 至 2026-12-02（当时的 `tests/test_read_run_git_766.py`：真 git 经 `ccx run` 加假 CLI，仓库里的 fsmonitor 程序和钩子只写标记文件）：开关关闭时每种情况（Codex 和 Claude，普通、`--check`、`--context on`）两个标记都写出，打开后一个都没有。
  没覆盖：子 agent 自己跑的 `git status` 仍可能启动 filter（#765，见上）。
  有意不覆盖：write 运行（它的子 agent 本来就执行仓库代码，给 ccx 自己的调用加保护什么也保护不了；
  它的 undo 快照和树状态调用不变），以及不启动子 agent 的命令（`ccx ui --overview`、项目列表；
  没有逐个跟踪）。
  没实测：Linux、macOS（新测试在 CI 上跑）、低于 2.54 的 git。

  **read 模式与 MCP 工具（#778，实验性）。**
   `--tools` 只挑内置工具（claude 2.1.316 `--help`：「from the built-in set」），所以 MCP 开着的 read 运行（`--mcp`、`[claude_subagent] mcp = true`，或不带 `--strict-mcp-config` 的 `--fork`）也会拿到你用户级 MCP 服务器的工具。
  `dontAsk` 下没人放行的 MCP 工具会被拒，但 Claude Code 会合并各层的 `permissions.allow`，你设置里指名某台服务器的放行规则（`mcp__files__*`）会让该服务器的工具运行，包括能写文件的；
  按权限文档，写成 `mcp__*` 的放行规则会被跳过，所以缺口只在规则指名了某台服务器时才有。
  ccx 无法判断哪个 MCP 工具会写（它不读 `~/.claude.json`，服务器的工具清单只在运行时才有），所以默认不改启动参数：stderr 告警一次，并在 run.json 记 `read_mcp_tools`。
  代价：默认没有；
  设了 `read_deny_mcp_tools` 后，列出的 MCP 工具在 read 运行里被拒，列出任意一条规则即视为已知情，告警随之不再出现。
  开关：`[claude_subagent] read_deny_mcp_tools = ["mcp__files__*", "mcp__db__write_row"]`，`["mcp__*"]` 拒绝全部 MCP 工具。
  依据权限文档（2026-12-01 读，页面未标版本）：`mcp__<server>__*` 匹配服务器的全部工具，`mcp__<server>__<tool>` 匹配单个工具，deny 的 `mcp__*` 匹配全部，deny 先于 allow 检查。
  没验证：没有真实 Claude 运行确认这样的放行规则会让写工具在 read 运行里执行，也没确认 `--disallowed-tools mcp__...` 会拒绝它（写法有文档依据但没实跑；
  合并行为只在 #734 对 Write/Edit 实测过）；
  其他 Claude Code 版本、Linux/macOS、插件 MCP 服务器（`mcp__plugin_...`）和 `--bare` 的 provider 运行都没试。
  你列出它们之前，MCP 开着的 read 运行不是只读。
  经 provider 跑的 read 运行会启动一个 ccx 自己的 MCP 服务器，就是 `ccx/readsearch.py` 的搜索（这时 `read_mcp_tools` 写「only ccx's own search, which reads」）：只为读而打开项目里的文件，不跟着链接或 junction 进别的文件夹，`security.credential_guard` 打开时也不碰它点名的文件。
  你自己写的 `Read(...)` 禁读规则管不到它（那是给 Claude 的 Read 用的），所以项目里有这种文件时，把它也写进 `security.credential_dirs`；上面的 `["mcp__*"]` 会把这个搜索一起拒掉，那次运行就只剩 Read。

  **Claude Code 启动时自己跑的 git（#805）。**
   Claude Code 启动时会自己运行 git 生成提示词里的 git 快照。
  这不是 Bash 工具调用，read 模式的 hook 看不到；
  而且 Claude Code 用自己的 `GIT_CONFIG_COUNT` 条目和 `GIT_CONFIG_PARAMETERS` 顶替 ccx 放进环境的那些（#768），所以那些条目也到不了这一次调用。
  任务仓库的配置里如果指了某个程序（实测的是 `filter` 驱动），read 运行在子 agent 动手之前就可能把它跑起来。#792 实测：用假 API 服务让真 Claude Code 2.1.316（Windows）不连真 API 也能启动；
  设 `CLAUDE_CODE_DISABLE_GIT_INSTRUCTIONS=1` 后这次调用不再发生，并排不设的对照会发生。
  Claude Code 官方文档（https://code.claude.com/docs/en/env-vars ，2026-12-02 查看）说这个变量会把 commit/PR 说明和 git status 快照从 Claude 的上下文里去掉。
  所以 `[claude_subagent] read_guard` 开着时，read 模式的 Claude 运行现在带 `CLAUDE_CODE_DISABLE_GIT_INSTRUCTIONS=1`，调用者环境里已有别的值也强制设成 1；
  write 模式、Codex、dsh 不动，`read_guard = false` 即恢复快照（调用者自己的环境里把变量设成 1 时除外）。
  代价：子 agent 的提示词里一开始没有分支、`git status --short`、最近几条提交和 `user.name`，需要时它自己跑 `git status` / `git log`（hook 都放行）。
  官方文档说这个变量同时去掉 Bash 工具描述里内置的 commit/PR 说明；
  read 模式不提交，这部分没有损失。
  `--bare` 加 provider 时 hook 是关的（见上），也没有命令行，子智能体要不来 `git`；这个变量加 #768 的环境条目管的是 Claude Code 自己启动的那次。
  没覆盖：Bash 工具里跑的 `git status` 仍会启动 `filter.<name>.clean` / `.process` 驱动（#765）。
  没验证：(a) 启动时的 git 命令清单（`git --no-optional-locks status --short`、`git --no-optional-locks log --oneline -n 5`、`git config user.name`）是读本机 `claude.exe` 2.1.316 的字符串得到的，没观察到它们运行，Claude Code 文档也没列；
  (b) `core.fsmonitor` 和 `post-index-change` 钩子在那一步是否运行：纯 git 下 `git status` 两者都运行，`git --no-optional-locks status` 只运行 fsmonitor、不运行钩子（git 2.54、Windows、2026-12-02），所以预计 fsmonitor 会运行、钩子多半不会，但都没在 Claude Code 里观察到；
  (c) 这个变量是跳过整组命令还是只跳过 `git status`（只有 `git status` 的 filter 在 #792 实测过）；
  (d) `includeGitInstructions` 设置项：文档（https://code.claude.com/docs/en/settings-reference.md 和 https://code.claude.com/docs/en/env-vars.md ，2026-12-02 查看）说设为 `false` 时 commit/PR 说明和 git status 快照都去掉，环境变量对单个会话优先于设置项，所以文档说两者等价；
  设置项没实测，用环境变量是因为它实测过。
  文档也只说「去掉快照」，没说 Claude Code 启动时跑一条还是一组 git 命令，所以整组是否都被跳过仍是推断；
  (e) `read_ignore_repo_settings = false` 时，任务仓库 `.claude/settings.json` 的 `env` 能否把变量改回 0（文档没写谁优先；
  默认值 `true` 时不加载仓库设置，默认不受影响）；
  (f) `--bare` 会话是否本来就不带快照（headless 文档有暗示，未验证）；
  (g) Linux、macOS 和 2.1.316 之后的 Claude Code；
  (h) `--fork` 路径；
  (i) 没有快照时 read 任务实际损失多少。

- **read 模式和 PowerShell 工具（#777）**：ccx 的 Bash hook 只看 `Bash` 工具；
  Claude Code 还有 `PowerShell` 工具（Windows 默认可用；
  Linux/macOS/WSL 装了 PowerShell 7 的 `pwsh` 并在 PATH 上也可启用；
  tools-reference，2026-12-01 查证）（工具名 `PowerShell`，规则写 `PowerShell(...)`；
  Claude Code 文档，2026-12-01 读，页面没标版本），hook 不检查它的命令。
  默认 read 运行不加载它（`--tools Read,Grep,Glob,Bash`），允许清单里也没有它。
  如果你把 `PowerShell` 加进 `tools_read` 或清空它、又在自己的设置里放行，read 运行就可能用它写文件，所以现在 `PowerShell` 和 `Write Edit NotebookEdit` 在同一个 `--disallowed-tools` 值里（`[claude_subagent] read_deny_write_tools`，`false` 恢复原样；
  你点名它时 ccx 告警一次）。
  代价：read 运行用不了 PowerShell，除非关掉这个开关，而关掉会连 Write/Edit 一起放开。
  没验证：真实 Claude Code 带 PowerShell 放行的运行（一次都没跑）、`--tools` 不列 `PowerShell` 时它确实不加载、在 Linux/macOS/WSL 上 deny 它无害、文档说的“带范围的 `Bash(...)` deny 会关掉该工具”、该工具完整的 hook 输入。
- **`--worktree`**：改动落在自己的分支（没用 `--branch` 时叫 `ccx/<run>`），位置在仓库旁边或 `worktree.location` 说的地方，不碰你的工作区。即使 brief 要求提交，也会告诉子智能体不要提交；ccx 不把 Codex 的沙箱扩到 git 目录（worktree 的 git 目录在主仓库 `.git` 下，提交需要那里共享的 objects 和 `refs/heads/ccx/` 可写）。单独 `ccx run --worktree` 的改动留着不提交：回执里的 `commit_state` 列出这些文件由你提交，子智能体若仍然提交了也会标出来。`ccx q` 和 batch lanes 会自己在 worktree 里按块提交（#334），文件名像密钥的新文件不提交（[功能说明](features.zh.md)）。
- **`ccx undo <run_id> --apply`**：把原地写入的文件放回去；新文件挪到一边，不删除。（worktree 运行没有快照：删分支即可。）撤回用的副本一直留在项目的
  git 文件夹里，包括没提交过的文件的旧内容（[副本](features.zh.md#写入运行前后的副本)）。
- **intake**：`intake.github` 只指向你自己的私有仓库；ccx 拒绝公开仓库。
- **Codex 当主导**：`danger-full-access` 让主导每条命令都有你的全部权限；只用于你在自己键盘前也信得过的主导（[功能说明](features.zh.md)）。

### 仓库自带的设置

AI 工具会加载所在文件夹里的设置文件。有些会写明工具要自己启动的程序，或者放开这次任务本来没给的命令。
下面是 2026-12-22 在 Linux 上实测的结果，走 `ccx run`，用真程序加假模型；每个位置只放一条写标记文件的命令：

| 工具 | 以前的只读任务 | 现在的只读任务 |
|---|---|---|
| Claude Code 2.1.355 | 什么都没启动（仓库的设置本来就不加载，#719） | 不变 |
| Codex 0.179.0 | 没信任过的文件夹里什么都没启动；信任过的文件夹里，MCP 服务器会启动，仓库的命令规则能让命令跑到沙箱外 | 什么都不启动：仓库里有 `.codex` 文件夹时，按标了「不信任」的文件夹启动；你自己的 `~/.codex/config.toml` 照常 |
| Antigravity 1.6.2 | `.agents/`、`.agent/`、`_agents/` 下的 hooks、MCP 服务器和插件都会启动，信没信任过都一样 | 你看过之前不启动 |
| Gemini CLI 0.65.0 | 没跑过；按官方文档会加载 `.gemini/settings.json` 和扩展 | 你看过之前不启动 |
| DeepSeek Harness 0.3.0-rc.4 | 没跑；从源码看，它从仓库里拿说明、技能（文字）和 `.env`，不拿 hooks 和工具服务器；`.env` 里写了别的 DeepSeek 地址或代理，它就不启动，其余变量大多会传给它运行的命令 | 和以前一样 |
| [模块](agent-modules.zh.md) | 以前 ccx 里没有；哪些文件算，写在每个模块的文件里（`repo_files`） | 你看过之前不启动，写任务也一样：这些文件还能放开权限；它一说要改这种文件就结束；你自己在那个程序里「总是允许」过「读」以外的东西，也不启动 |

**怎么放行。** 拒绝时会说清是哪些文件、会启动什么；这次运行在任何东西启动之前就结束，`kind` 是 `refused`。
其中有几行是给你看的（结果里的 `for_the_person`，在终端里显示在最后；语言按 `ui.lang`，没设时任务是中文写的就用中文）：
哪些文件、会启动什么，和一行在哪个文件夹都能直接复制运行的命令。文件夹名里有各种终端读法不一样的字符（例如 `'`、`&`）时，会改成告诉你先进到哪个文件夹。
打开这些文件看过，再运行那一行，或在那个文件夹的终端里输入 `ccx held . --kind antigravity --ok`。这一步是给坐在终端前的本人用的。没有终端的脚本、ccx 的子智能体，
以及 Claude Code、Codex、DeepSeek Harness（按它们设的环境变量认）都会被拒绝；别的 AI 工具当主控时（例如 Antigravity、Gemini），ccx 只能靠「没有终端」认出来。
它防的是误操作，防不了存心绕过的工具。
同意只管这一个仓库（包括它的 worktree）、这一家工具、当时列出来的文件内容，也包括这些命令写到的仓库自己的文件。
文件改了或多了，会重新问。放行以后 ccx 不会自己接着做，要让任务重新开始一次。问你的时候，列出的是那一刻的文件和它们会启动什么。ccx 看不清的（指向别的文件夹的链接、
一处超过 500 个文件、超过 8 MB 或没有权限读的文件），只读任务不能放行，模块的写任务也不能：ccx 看不出它什么时候变了。

**写任务**（模块除外）不拦，因为你自己的仓库要靠这些 hooks 干活。ccx 打印一行，说明设置里写了要启动什么（run.json 的 `repo_settings_note`）。
只有一个例外：ccx 的写任务在仓库任何位置新加或改过的设置，会对加载它的那一家停下来等本人看过，同一次运行的下一次尝试也一样（`repo_settings_changed`）。
你自己再改这个文件还不够，要输入那条 `--ok`；改回那次运行之前的样子，或者删掉它，就不用。如果没能启动的不是第一次尝试，或者是审查之后的返修，这次运行保留前面的结果，给你看的几行接在后面。`ccx relay continue --launch` 也会问、也会比较；那里只有 `--ok`，或者这类设置一个都不剩，才算过。

ccx 会找遍仓库的每个文件夹，离顶层近的先看，worktree 最后看，跳过 `.git`、`node_modules`、虚拟环境（`.venv`、`venv`、`.tox`）
和 `__pycache__`，看满 20,000 个文件夹就停（不在仓库里时是 2,000 个；run.json 的 `repo_settings_search` 会写明）；运行所在的文件夹和它上面的几层一定会看。新建的 worktree 带来的设置，和这次运行所在的那份一样时，不算改过。文件里写了哪些命令是尽力去认的，用来帮你看；
提示写「ccx cannot read what it starts」时，请自己打开文件看。

**Codex 和 `AGENTS.md`。** 标了不信任以后，Codex 0.179.0 也不加载仓库的 `AGENTS.md`；新任务的第一条消息会让它自己去读、只当参考
（ccx 自己的审查者除外，和 Claude 一样）。没有 `.codex` 文件夹的仓库，启动方式和以前完全一样。
`[codex_subagent] read_ignore_repo_settings = false` 可以恢复加载仓库的设置。

**没覆盖的。** 只提交到某个分支、运行结束时哪里都没有检出的改动；里面写到的脚本再启动什么；仓库自带的技能、子智能体和命令（多半是给模型看的指令，但有的也能启动程序；给自己放权或带 hooks 的技能，在 Claude 的运行里会被拒，除非有规则放行；技能加载时自己跑的命令，也按这次运行的放行名单管）；你自己打开的对话；
ccx 进程在来得及比较之前就被结束的那次运行；一处超过 50,000 个文件时排在后面的；你的主文件夹本身里的设置（那是你自己的，主文件夹是仓库时也一样）；还在跑的程序在 ccx 看完之后、启动之前又改了文件；Windows 和 macOS（那里只用替身跑测试）。

## 4. 不在范围

- ccx 不审计模型或智能体 CLI，也不保证子智能体的输出安全或正确。它只在上面的限制里运行它们，并报告自己查了什么。
- ccx 防不住已经控制了你的账号、电脑或 hub 文件夹的人。
- 智能体 CLI 和它们自己的服务通信；它们发什么由它们的设置决定，不归 ccx 管。ccx 自己只在 board 的 GitHub 备用通道和
  intake 里调用 `gh`，这些文字只发到你设置的私有仓库。

发现漏洞？见[安全说明](../SECURITY.zh.md#报告漏洞)。

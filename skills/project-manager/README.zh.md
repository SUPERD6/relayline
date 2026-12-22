# project-manager（中文说明）

[English: SKILL.md](SKILL.md)

**作用**：给“统筹其他会话的主会话”当项目总管。用户说一句话（包括只说「分工做」「几个一起做」），总管找到项目、拆块、亮分工表、派给 Claude / Codex / DeepSeek、验收、收尾，最后用一两句话汇报。用户不想被打扰：常规、能撤回的事直接做，档位不允许的和第 6 节那几类才问。

**和 agent-delegate 的分工**：agent-delegate 管“一块活怎么写简报、怎么派、怎么验收”；本技能管“派什么、派到哪个项目、用什么形状派”。目标已经定死的单次委派直接用 agent-delegate。

别为了做计划去读项目的 README、STATUS 或文档：`--project` 会把项目的规则文件放在简报开头。只有一个例外：用户让分工去做、
却没说做什么（第 7 节第 2 步）。

## 1. 听懂这句话

用一行复述：要什么结果、怎样算做完（一个测试、一条命令、一个文件）、用户有没有提速度或花钱。完全没法检查“做完”时，先问这一个问题（用户让分工去做、却没说做什么时先去看，
见第 7 节第 2 步）。

## 2. 定位项目

`ccx where "<用户原话>"`（只用代码，不花钱）。
- 只有一个 `pick` → 用这个名字；
- 几个候选或一个都没有 → 问用户是哪个（第 6 节），不要猜；
- 只有在需要路径或规则文件来做判断时，才 `ccx projects show <名字>`。
- 候选里带 `same_repo_as` 的，是同一个仓库的另一份检出（可能各有自己的改动）：问用户选哪份，最近在用的排前面。关联工作树不会当候选，它归在主仓库名下。

## 3. 选形状（先看默认）

依据是第 2 轮七个核心实测（2026-10-25，说明写清楚的中等任务；更难或更含糊的活没测过）：

| 形状 | 什么时候 | 为什么 |
|---|---|---|
| **一个便宜模型做 + 另一家便宜模型审**（默认） | 几乎所有时候 | 做对率和更贵的分工方式一样，花费约为 `ccx way` 的 7%（审查每个任务约 $0.006） |
| **并行** | 只有用户要快或要求分工（第 7 节）、而且活能拆成互不依赖的块 | 更快但不省：每多一路约多 9.3 万 token 输入（固定前缀每次请求重发、一次运行约 5 次请求，不是一次性启动开销），10 路的 token 是 1 路的约 4.7 倍。选它时要跟用户说“更快但不省” |
| **先出分工草案，再审草案** | 大活（很多文件、几个小时、边界不清） | 先把拆法定下来，再花钱做 |

默认命令：
```
ccx run --project <名字> --minutes <n> --tradeoff save --review on --check "CMD" "简报..."
```
`--review on` 让另一家的便宜模型看每一次改动（见 docs/DECISIONS.md；和 auto 不同，它没有每天的次数上限，L2 自动合并也需要它）。`--tradeoff save` 让路由选便宜的；那一轮里 15–30 分钟的任务路由仍选中档模型，而最便宜的模型在这类任务上做对 97%，所以说明写清楚的活可以直接用 `--model <模型> --effort low` 指定便宜档。

并行：每块一条 `ccx run --project <名字> --bg --worktree ...`（每块都带项目规则文件和审批停顿），再用 `ccx show <run_id> --wait` 等结果。`ccx batch plan.json` 和 `ccx q run` 也能并行，但每个任务只给普通的 `"cwd"`（路径来自 `ccx projects show`），不会附上规则文件，所以只在项目没有审批规则时用。不到 5 分钟的小块合并成少数几路：小块的花费主要是启动开销，不是活本身。

大活：自己用 task-split 技能出草案（必须先读代码时，用只读的 `ccx run --project <名字> --mode read`），再让另一家的便宜模型只读审草案：`ccx run --project <名字> --mode read --to <另一家> --tier T1 --brief-file draft.md`。改掉它标成 must 的问题，再按默认方式一块一块派。除非做错代价很高（agent-delegate 第 7 节），不要用 `ccx way` 或 `ccx discuss`：在这类任务上它们贵 20–39 倍，做对率一样。

共享工作上下文：`ccx run --context auto`（默认）会给每次写任务附上这段对话最近在做什么。只读任务（比如审草案）如果依赖这段对话，加 `--context on`。

## 4. 验收

按 agent-delegate 第 4 节（看多少、`needs_lead`、审查后的修改轮），每个看过的运行都 `ccx verify <run_id> --ok 1|0`。有好几块时，每块都验过才说做完。

## 5. 收尾和汇报

- 已结束的运行用 `ccx archive --older-than 1 --apply` 归档（不确定会动哪些就先不加 `--apply` 看一遍）；客户端有自己的会话列表时，自己开的会话在它的活合并后归档。
- 汇报一两句：现在什么成立了、在哪里（分支、PR、文件）、花了多少、哪些**没验证**。不讲过程。

其他工具：`ccx ui`（本机实时页面：谁在做什么、什么在等用户）、`ccx say` / `ccx board` / `ccx peek`（给本项目其他打开的会话留言、看它们在做什么）、`ccx intake pull`（取回用户在自己私有仓库里以 issue 提的任务；不推荐：直接把 issue 链接给总管会话；`ccx intake ask` / `done` 会以用户身份在这些 issue 上留评论，属于往本机以外发消息，按第 6 节先问用户）、`ccx stats` / `ccx report`（花费和节省）。要给某块活新开主对话：`ccx fresh` / `ccx handoff` 加 `--minutes`（用户开了 `lead.model_by_task` 时按难度选模型）；自带子智能体的模型见 agent-delegate 第 2 节。

## 6. 自动档位，以及始终要问用户的事

`ccx autonomy --project <名字>` 给出当前适用的档位（不花钱；默认 L1）。只有用户能调高（`ccx autonomy set L2 --project <名字> --auto-merge on`，或在用户要求的命令里带 `--autonomy`），总管自己永远不调高。`ccx run --project`（以及带 `--autonomy` 的运行）按档位行事；停下时返回 `delegated: false` 和 `plan`（派给谁、模型、读/写、`expected_usd`、验收命令、预算）。

| 档位 | 不用问直接做 | 停下来问 |
|---|---|---|
| L0 | 找项目、选形状、写简报 | 每次派活：用一句话把 `plan` 告诉用户；同意后同一条命令加 `--approved` |
| L1（默认） | 只读任务（`--mode read`，如审分工草案）、审查、已同意任务的改一轮、归档 | 可能改文件的任务：一句话说 `plan`；同意后加 `--approved` |
| L2 | 读写都直接派；带 `--worktree --check "CMD" --review on` 时由 ccx 自己合并分支（见下） | ccx 拒绝合并的：报告分支和 `autonomy.merge.why_not`，用户说合才合 |

L2 自动合并（ccx 全部检查；`ccx autonomy merge <run_id>` 只检查不合并）：用户允许了这个项目合并；运行正常结束；子 agent 没有报 partial（没做完）；`--check` 通过且没被标成弱；那次运行的检查之后 worktree 内容没变过（被忽略的文件不比较；没记下这个的旧运行不合并）；没被忽略的 `.ccx/` 下没有改动；运行分支上没有项目分支还没有的合并提交，并且仍然是从运行的起点直接往前长出来的（没被改接到别的提交上）；续跑的运行，开始前 worktree 里没有它那轮审查没看过的改动（比如中间有人改过或提交过）；独立审查 pass；改动最多 `max_lines` 行、`max_files` 个文件（默认 80 / 5）；项目没有审批规则；风险不是 visible / critical；项目当前分支不是受保护分支（`main`、`master`、`trunk`、`release/*` 和远端默认分支）。只在本机合进项目当前所在的分支；推送和任何进主分支的 PR 仍由用户决定。撤回：返回里的 `undo` 有两行命令，按它的说明二选一。续跑过的运行合的是最初那次运行的分支（`ccx/<最初 run_id>`，续跑沿用它的 worktree）；worktree 被切到别的分支时拒绝合并。

`ccx batch` 和 `ccx q run` 不读档位：L0、L1 下要用户同意了那份计划才启动。L1 下用户要求分工去做（第 7 节）的那句话，就是对你据此做出的分工表的同意；L0 下亮出表后等用户回话。

无论哪一档，下面这些都要问用户（`--approved` 不能代替）：

- 往本机以外发东西：邮件、聊天、issue、给别人的 PR 评论、发布；
- 合并进主分支（项目允许时，推功能分支、开 PR 不用问）；
- 花钱超上限：某家的 `daily_usd`、`--budget`，或 `ccx way --risk critical` / `ccx discuss`；
- 科研审批：`ccx run --project` 因 `approval_rules` 停下时，先读规则；明确允许这件事才加 `--rules-ok`，否则问。派出去不等于放宽项目的冻结或审批；
- 判断不出是哪个项目（第 2 节）。

档位允许的其他事——选形状、便宜的审查、改一轮、归档——都直接做，不用问。

## 7. 「分工做」：拆开、派出去、做完

**这句话算不算要分工？** 要的是拆开**并且**做出结果，不只是一份计划：
- 算，你来拆：「这个项目分工去做」「分工下去做」「几个一起做」「找几个人并行做完」「把这个文件拆成几个模块，分给几个人做」、
  "split this up and get it done"、"run it with a few agents in parallel"、"farm it out"；
- 算，用户点名怎么分：「拆成 4 个子会话，Codex 写后端，Claude 写界面，最后互相审」「全部给 Codex 写，Gemini 来审」、"split it in three: Codex does the
  API, Claude the UI"。块数、谁做什么、先后都照他说的；做不到的（某家没装、他点的两块改同一个文件、只钉推理强度没钉型号：
  第 5 步）当场说清楚，在表里写上换成什么；
- 不算：只问（「怎么拆比较好？」"how should I split this?"「先给我个分工表看看，别动手」：用 task-split，只出计划）；
  代码层面的拆（「这个函数拆成两个」"split this file into modules"）；普通小改。一个大任务、没提分工：agent-delegate
  第 0 节（`ccx propose`）；没提、活又小：自己做，不打扰。

说了这样的话，就算用户同意按你做出的分工表派活：亮出表，直接开工，不再问一次；只有第 2 步的那一问和第 7 步列的情况才停下。

**从一句话到汇报**（只用现有命令）：
1. `ccx config get routing.mode`：`off` → 一块都不派，按表的顺序自己做，说一句委派已关（打开是
   `ccx config set routing.mode auto`，由用户决定）。
2. 一行复述：要什么结果、怎么算做完。这句话和对话里都没说做什么（比如新对话里只说「这个项目分工去做」）：先别问，去看项目自己写的
   「还剩什么」：README、它指向的计划或状态文件、`ccx q ls` 里没做完的块（那些已经拆好，直接走第 8 步的 `ccx q run`，不再加一遍）。
   有一份清楚的，就按它做，代码或 `git log` 看得出已经做完的不算，它写的检查就是「做完」，在表上面用一行说明依据是哪份文件。哪里都没写，或几份说法不一致，才问这一个问题。点了别的项目：`ccx where`（第 2 节）。它的档位：`ccx autonomy --project <名字>`；
   审批规则：`ccx projects show <名字>`（当前目录就看已在上下文里的 AGENTS.md / CLAUDE.md）。
3. 在哪跑：`git status`（有没提交的改动时，并行的写块会共用这个目录，不再各进 worktree；不在 git 里就没有 worktree，
   也不能 `ccx q accept`：告诉用户），当前分支（在 main/master 上 `q accept` 合不进去：先开一个工作分支
   `git switch -c split/<主题>`，在表下面说一句），以及 `ccx q ls`（上次拆剩的块会一起跑；已有一个 runner 在跑；预算已经花掉多少）。
4. 拆（task-split），写进 `.ccx/split-plan.json`：ccx 判断目录干不干净时跳过 `.ccx/`，放在项目里别的地方，
   目录就算有改动，所有写块挤在一起跑。`pieces` 里每块写 `id`、`title`、`brief`（用户对这一块的原话、已知的路径、检查）、`minutes`、
   `depends_on`、`files`、`check`、`mode`。块的 `check` 只有在用户把那条命令列进 `check.plan_commands` 时才跑命令；
   否则写成查文件的检查（`{"file_exists": "路径"}`、`{"file_contains": {"path": ..., "text": ...}}`、
   `{"changed_only": ["src/*"]}`），不然它不会跑（`check_not_run`）。不到 10 分钟的块并到邻块。只剩一块：不出表，派一次（agent-delegate）或自己做。
5. 每块谁做，写进它的 `to`：没钉型号时，队列只记哪一家、在这一家里选型号，所以表里的「哪一家」作数，型号只是路由的预估
   （实际用的看第 11 步）。不给任何一种活固定配哪家；按下面的顺序定，先答上的算：
   1. 用户这次点名的：那一家，`"by": "person"`；
   2. 用户让你记下的偏好：`ccx roles`（项目的 `.ccx/roles.toml` 优先于 hub 的），一种活一个角色，名字由用户定（`build`、
      `review`、`ui`、`backend`、`docs` 等）；用角色里的那一家，`"by": "role"`；`other`（ccx 里指「不是最近一次 build 运行的那家」）在这里按「不是被审那块的那家」理解；
   3. 路由：`ccx route --minutes <n> --files <k> --mode write "<这一块>"`（按档位和本机记录）：取 `rung` 的那一家，`rung`
      原样保留，`expected_usd` 写成 `usd`，`"by": "route"`。它给的「自己做」建议这里不适用（用户要的就是分工）；
      `routing_mode: off` 适用（第 1 步）；
   4. 装了哪几家：`ccx agents`（`installed`，以及适配器的能力字段：一块活要 `can_work`；以后要续跑得 `can_resume`；
      `pay_per_token` 触发第 7 步）。按这些字段判断，不按名字判断。
   第 1、2 步选中的那家没装（或 `ccx route` 显示没登录）：说一句，按上面的顺序由下一个答案接手；不停下、不报错。只装了一家：
   所有块都给它（它自己的无头会话，检查和回执照旧）。连这一家 ccx 也起不来：用你自带的子 agent，按同一张表做，两个子 agent
   不碰同一个文件。组合随意，例如 Codex 写、Gemini CLI 审，或者 Claude 写界面、Codex 写后端、DeepSeek 审；哪一家当主导都一样走。
   - 用户说「以后审查都用 X」「写界面以后给 Y」：只记他明说的，`ccx roles set review X:auto`（X 用 `ccx agents` 里的小写名字，
     比如 `gemini`；`ui Y:auto`；他说「这个项目」就加 `--project`），并用一句话告诉他记了什么、`ccx roles` 能看（每行的 `source`
     说明记在哪）、`ccx roles unset review` 能删（当时加了 `--project` 的也要加）。只是从以往运行里看出的习惯：
     一句话建议，不自己去记；
   - 用户钉了型号（带不带推理强度都行）：写进这一块的 `"model"`（和 `"effort"`）。队列就用它跑，不让别的型号或别家顶上
     （#941、#1599）；用不了时这一块停下并说明，由你去问用户。他换了型号：`ccx q done <id> --ok 0`；
     用 `ccx q add --plan` 重新加这一块（计划里只写它，保留 `files`、`check`，换上新的 `model`；`depends_on` 写队列编号，如
     `q2`，就是 `ccx q ls --long` 里旧块的 `deps`）；新的验收后，旧块有 worktree、又没有别的未验收的块在用，就先删
     （`git worktree remove --force`），再 `ccx q done <旧 id> --ok 1 --note "由 <新 id> 完成"`，放行等
     旧块的那些。不要对旧块 `q accept`，不管 `not_merged` 怎么提示：那会把旧块的半成品合到新块上面。（拆出来的子块：父块也要
     同样 `q done --ok 1`。）这里只写用户钉的，不写路由的预估（那个是 `rung`）。
     只钉推理强度、不钉型号做不到；
   - 「互相审」：每个写代码的块后面加一个只读块（`"mode": "read"`，`depends_on` 指向被审的块，简报写「按 <那块的任务> 审
     <那块> 的改动，列出必须改的地方，带 file:line」）。谁来审也按上面的顺序（有 `review` 角色用它，否则另一家装了且
     `can_work` 的）。只有一家：同一家、新会话审，表里写明不是跨家审查。默认的审查（`--review` auto）不会每块都审。
6. 分工表：`python <task-split>/scripts/split_plan.py check .ccx/split-plan.json --lanes <N> --table zh`（英文用 `en`），原样亮给用户。
   `<task-split>` 就是本技能文件夹旁边的那个（从本文件看是 `../task-split`），不要在硬盘上搜，可能搜到旧副本。
   N 取下面几个里最小的：用户说的数；不共用文件的最宽一批（表里会打出来）；`defaults.max_parallel`（3）；route 显示选中的
   那家额度 `tight` 时取 1（`q run` 只有一个对所有家都生效的 `--max`）。花多少 token 由块数决定（每块一次运行约 9.3 万输入），
   N 只决定额度用得多快。
7. 只有这些情况才先问，问一次、带上表：某块落到用户没点名的按量付费的一家（DeepSeek、各 provider）；预计花费超过用户设的上限
   （`ccx q budget`、`--max-usd`、某家的 `daily_usd`）；有撤不回的事（数据迁移、删数据、往本机外发东西）；项目有审批规则或档位是
   L0；以及第 6 节那几类。否则直接开工。
8. 派出去：`ccx q add --plan .ccx/split-plan.json`；用户给了上限就 `ccx q budget <usd>`；`ccx q run --bg --max <N>`。有审批规则的项目不走
   队列（队列不读规则）：用户同意后每块一个 `ccx run --project <名字> --bg --worktree`（第 3 节）。
9. 收回来：这一批跑完时 ccx 会给你发一行。在 Claude Code 里它会开始新的一轮：照它接着做，不用反复查。别的工具要到你下一轮才看到，
   所以在这一轮里等：`ccx q ls`（`live` 是运行号），再 `ccx show <live ids> --any --wait`，直到没有 `live`。每块按 agent-delegate 第 4 节看。
10. 合进来：worktree 里的块用 `ccx q accept <ids>`（默认每块跑自己的检查；只有真有联合检查时才给 `--check`，它会替每块作证）；
    `--into-protected` 只在用户同意后用。没有检查（或检查没跑）的块：读过 diff 后 `ccx verify <run_id> --ok 1 --note "..."`
    （只给那次运行记结论），再 `q accept`。在当前目录跑的块：`ccx q done <id> --ok 1|0`。worktree 里的块合进来之前不要
    `q done --ok 1`，`ccx q ls` 提示的顺序也不照做：等它的块会从没有它改动的代码开始。runner 停了、还有块在等：
    再 `ccx q run --bg --max <N>`。
11. 汇报：同一张表加一列结果（已合入 / 失败 / 在等，实际用的型号：从 `ccx q ls --long` 拿每块的 `run`，再 `ccx show <run>`；
    花了多少），写明没验的。
    `ccx archive --older-than 1 --apply`。

**中途出事**
- 一次派发失败后，其他独立的块照跑，等它的块显示 `dep_blocked`。结果里有 `retry` 时，这块回到 `todo`，
  下次 `ccx q run` 自动重试。达到上限（默认 3 次）后保持 `failed`。要再试一次，用
  `ccx q run --retry ID --force --reason "改了什么"`，这也会绕过 `routing.mode=off` 和 `self_first`。拆过的块只重试失败的子块。
- 要手动接手，等 `ccx q ls` 显示没有 runner，再用 `ccx q done <id> --ok 0` 停掉自动重试（也会把已有运行记为做错）。
  停掉后不能用 `--retry` 放回队列。自己完成，或在有运行编号时用 `ccx resume <run_id> "缺什么"` 续跑，
  确认完成后用 `ccx q done <id> --ok 1`。先停再接手，避免队列同时派出同一份工作。
  worktree 里的块：续跑不会提交，先按回执里的 `commit_state.next` 提交（不提交的话 `q accept` 看不到新东西，
  会当成已经合过而拒绝）；然后等 `ccx q ls` 显示没有 runner，`ccx q done <id> --ok 1`，紧接着 `ccx q accept <id>`，
  再 `ccx q run --bg --max <N>`。或者自己做、再拆。你自己（在它的 worktree 外）做完的：先提交你的改动（后面的 worktree 从分支开始），
  `git worktree remove --force <它的 worktree>`（分支留着），再 `ccx q done <id> --ok 1 --note "done by the lead"` 放行等它的块
  （这也会把那次运行记成做对，要在 note 里写明）。不管 `not_merged` 怎么提示，都不要 `q accept` 这块：会把失败那次的半成品合到
  你的版本上。放弃：`ccx q done <id> --ok 0`。
- 额度或登录停了：`q run` 以 `stopped: backpressure` 结束，不再开新块。告诉用户是哪一家、几点恢复；恢复后 `ccx q run --max 1`
  （崩了或窗口关了用 `ccx q resume`）。单次运行撞额度会自动换另一家试一次，点名了型号的块除外。
- 用户改主意：`ccx q budget 0`（不再开新块），对每个还在跑的 `ccx stop <run_id>`，不要了的块 `ccx q done <id> --ok 0 --note
  "cancelled"`（队列没有删除；已经跑完的块这样做也会把那次运行记成做错，影响路由学习，要告诉用户）。还没合进来的 worktree 块不会进分支；已经合进来的是一个合并提交（`q accept` 输出里的 `head`），
  撤不撤由用户定。按新说法出新表；再跑之前把预算调到已花的之上（`ccx q ls --long` 里的 `spent_usd`）。

**队列还是固定流水线**：一件事拆成几块、并排或先后做，走上面的队列。固定的几道工序、每道一家（方案 → 实现 → 审查 → 文档），
用 `ccx way --preset`（#917，实验性，效果未知）。只在用户配了自己的阵容（内置 `code`、`full` 以外的 `[presets.<名字>]`）
并说要用它时用（「照我的阵容做」）：先 `ccx way --preset <名字> --dry-run "<任务>"` 看每段谁做（名字不对会列出已配的），
用一两句话告诉用户每段谁做、以往大概花多少、上限多少（这条命令加 `--max-usd 金额` 只管这一条流水线，不加就用 `[run] max_usd`）；没设上限（没给 `--max-usd` 且 `[run] max_usd` 是 0）或花费不知道时，先问用户一次再跑，
用户这次已经说清楚花费或说了直接跑就不再问。用户同意花费后，再把 `--dry-run` 换成 `--yes` 跑；项目有测试命令时（README、CLAUDE.md、CI 里找），这一条要加 `--check "<测试命令>"`，用户说了直接跑也要加，不加就没有任何测试被执行。停了或断了：照回执 `ccx resume w-<id>`；它列出的要先给用户看，
用户同意后才加 `--yes`。没配自己的阵容就不提它。

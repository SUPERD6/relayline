# 实验性短任务主导精简

[English](lead-slim.md) · 中文

`[lead] slim_small = false` **默认关闭**。用 `ccx config set lead.slim_small true` 开启。
运行 `ccx sync --only memory --apply` 更新已有受管块；正常的 `ccx turn` 钩子也会给出指令。
两处都调用 `ccx.lead_slim.guidance_for`（内部调 `small_guidance`），子智能体的钩子不输出它。
关闭时运行 `ccx config set lead.slim_small false`，再同步一次，移除受管块里的指令。
已经打开的对话可能仍保留旧指令；切换后用新会话核对。

开启后，主导已有信息能确认是小活时，直接实现并检查，不先调用 ccx、不写 brief、不加载派活技能。
沿用 `routing.small_self_files` 的文件数限制（默认 1 个实现文件）。这是给主导的指令，不增加硬性拒绝。
文件数不确定、需要 ccx 的 worktree/undo/resume/另一厂商支持、主导上下文大或已知额度紧张时，仍走正常派活。
上下文和额度阈值沿用现有配置。已选档位、按成本判断小活时不输出捷径指令，仍由原路由决定。
不会为这个捷径额外查额度或上下文；不知道大小不等于小活。

命令、选项、JSON 含义、退出码、拒绝绕过方式、验收、审查与升档规则均保留。
实际调用 `ccx run` 时仍按原行为运行。指令存在不能证明模型会照做，也不能证明路由决策完全相同。

证据为 **engineering check**，尚无省钱实测。r5 可选组 `ccx3cand` 开启阶段 3 的候选开关和本开关，
使用压缩指令，保留相同的派活命令及检查、审查、等待、验收行为。这是提示词与配置一起改变的实验。
小活捷径不会写 `small_self_run` 账本事件；没有事件时保持 null/Unknown，不伪造主导的判断。
`fresh2` 新题和历史开销分析见[交付报告](research/2026-11-05-lead-slim.zh.md)。

## 实验性最短启动上下文（#287）

新增独立开关 `lead.slim_context = false`，**默认关闭**。`slim_small` 改小任务指令，
`slim_context` 控制自动上下文。用 `ccx config set lead.slim_context true` 开启，再运行
`ccx sync --only memory --apply`，新开对话。关闭时用同样命令把值设为 `false`。
已打开的对话仍保留读过的内容。尚未做真实客户端节省实测。

受管快照模式下，Claude/Codex 及其他主导的记忆块只留两行：ccx 帮助 / agent-delegate 技能入口，
以及按需加载上下文的命令。块内帮助和上下文命令展开为实际 Python / ccx 路径，ccx 不在 PATH 也能使用。
不再导入或内联快照，也不自动输出 `slim_small` 指令。SessionStart（包括 Claude 插件）仍运行
`ccx mem delta`，受管快照模式省略重复的入口。只有外部快照模式在 SessionStart 输出两行入口，
两个命令与受管块一样展开为实际 Python / ccx 路径。UserPromptSubmit 的 `ccx turn` 不再推送记忆、
交接、未完成任务、留言板消息、共享上下文和建议，但**保留简短的后台运行完成通知**。
旧版 `ccx lead --hint` 不输出内容。被隐藏的上下文不推进读取游标。

如果同时开启 `lead.now_inject`（实验性，默认关闭），精简模式启动时仍会附上按组计数的 `ccx now` 短卡。
每轮钩子仍会提示本会话上次看到卡片以来的变化。

启动静默维护照常执行：概率判定与能力更新、会话归档、项目目录刷新和基准刷新保留原有开关、执行顺序和
失败隔离；`--peek` 和子智能体启动仍跳过这些维护。每轮钩子仍记录人类留言板轮次（读取留言板以重置机器
对话循环限制），并按原配置启动后台留言板同步，但不消费被隐藏的留言。

用 `ccx mem delta --as claude --full`（或 `codex` / 其他主导）主动加载完整启动上下文；
`--peek` 仍表示不推进游标。留言板用 `ccx board`，其他会话用 `ccx peek`，完成状态用
`ccx show` / `ccx q ls` 查询。交接和上下文需要主动加载；后台完成推送保留原来的开关和会话匹配规则。
现有命令、选项、JSON 含义、退出码和判定规则均保留。开关关闭时，受管文本与钩子输出保持原样。

**边界：**技能仍安装并可发现。技能名称和描述由客户端列入上下文，不是 ccx 钩子输出；
本开关不隐藏这些元数据，不改技能正文，正文仍按需加载。外部快照（`snapshot_mode = "external"`）
和个人/项目规则归原加载机制所有，不改写、不抑制。因此精简的是 ccx 受管块与钩子，并非客户端全部提示词。
已有 `layout.skills_include` / `skills_exclude` 可在安装时限制链接；本实验不移除技能链接，
也不接管插件的技能列表。

### 来源字数清单（工程检查，不是 token 或花费实测）

以下按 Unicode 字符计数，含文本内部换行，不含受管块标记及最后打印换行，另有说明除外。
快照路径统一为 `/hub/memory/MEMORY.md`，执行入口统一为 `python ccx.py `（现有尾部空格保留）。
真实字数随用户数据、执行路径和客户端包装变化；没有读取用户主目录或配置。

| 自动来源 | 当前/默认字数 | 开启 `slim_context` 后 |
|---|---|---|
| Claude sync 记忆块 | 306 + 导入快照；初始快照 202 | 180，两行，两个命令均展开 |
| Codex sync 记忆块 | 525，含 202 字初始快照 | 180，两行 |
| SessionStart / 插件 `mem delta` | 空 hub 为 0；单条 `on-demand-context-marker` 记忆格式化为 95（Codex 另加文本包装）；交接/建议等长度随状态变化，实际总量 Unknown | 受管块模式 0；外部模式 181，含末尾换行，两个命令均展开 |
| `turn` / 旧版 `lead --hint` | 没有新内容时 0；留言/上下文/完成/建议随状态变化，实际总量 Unknown | `turn` 只留简短完成通知（长度随状态变化，没有时 0）；旧提示 0 |
| 已有 `slim_small` 指令 | 默认 0；默认阈值开启后 381，进入受管块及主导每轮钩子 | 自动输出 0 |
| 技能描述 agent-delegate | 301 | 301（客户端元数据） |
| 技能描述 task-routing | 216 | 216（客户端元数据） |
| 技能描述 task-split | 209 | 209（客户端元数据） |
| 技能描述 task-checkpoint | 170 | 170（客户端元数据） |
| 技能描述 project-manager | 398 | 398（客户端元数据） |

五个描述共 1,294 字，不含名称、路径和客户端排版。测试固定默认 Claude/Codex 块的字节和钩子内容，
断言归一化后最短块少于 240 字、外部模式启动输出为同样两行加末尾换行；通过仓库外子进程测试配置、同步、
钩子和帮助，工具目录均为临时目录，并逐字节检查关闭后的恢复块，验证维护与完成推送。
这些是 **engineering check**；原生客户端加载、模型行为、
延迟和花费均 **not run**。

## 分流规则 v0（#545，取舍地图层）

`lead.route_map = false` 默认**关**。用 `ccx config set lead.route_map true` 打开，再跑
`ccx sync --only memory --apply` 并开新对话。它在和 `slim_small` 同样的位置加一段话（约 100 token）：
`ccx.lead_slim.guidance_for`，即受管块和主导的 `ccx turn` 钩子；子 agent 的钩子不带；`slim_context` 开着时照样被压掉。
v0 的内容：所有任务自己做，不调 ccx、不起额外进程，除非用户要求派活，或任务类型属于「已证明格」。已证明格列表
（`ccx.lead_slim.PROVEN_CELLS`，任务类型 -> 派给谁）**故意留空**：要等第二轮 B 组离线回放（#544）出结果才填。
拿不准就自己做。这段话写明它优先于同一块里其他派活建议，同开 `slim_small` 时以分流规则为准：`slim_small` 的例外（额度紧、上下文大、要 worktree/undo/resume/换别家）不再把活派出去，因为 v0 只在用户要求或已证明格时才派。其他 ccx 命令（mem、board、review、relay）不受影响。开关关着时，所有输出和以前逐字节相同。

token 估算：文本 398 字符 / 74 词，字符数除以 4 约 100，词数乘 1.3 约 96，所以**约 100 token（估算，误差约 ±30%，
没有跑分词器）**，估法和「装了不用」开销（#531）一致。钩子每轮主导都会重复它，要按每次请求计入该开销。

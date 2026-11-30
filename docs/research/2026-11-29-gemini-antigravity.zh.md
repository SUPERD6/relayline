# Gemini CLI 和 Antigravity 当子 agent、当主导（2026-11-29）

[English](2026-11-29-gemini-antigravity.md) · 中文

只做调研，没有实现。没装任何 CLI、没登录、没碰凭据：下面每条事实都来自 **2026-11-29** 读到的公开文档页
（`antigravity.google/docs/...`、`geminicli.com/docs/...`；页面没印"最后更新"日期的就不写日期）。页面是让一个抓取子 agent
读的，字段名按页面原样记录，但没有任何东西真跑过。接着 [2026-10-25-gemini-lead.zh.md](2026-10-25-gemini-lead.zh.md)
（当时列了 Gemini 当主导的五块）。"不知道"= 读过的页面没写。

## 1. 两个 CLI 现在各给谁用

| 问题 | Antigravity CLI（`agy`） | Gemini CLI（`gemini`） |
|---|---|---|
| 谁能用 | 所有个人套餐：Free、Google AI Plus、Pro（试用/付费）、Ultra；Workspace 账号只有受限的入门额度，要多用需 Cloud 项目或 Gemini Enterprise；Gemini API key 用 `modelProvider: gemini` + `GEMINI_API_KEY`（plans 页说"为了更高速率限制"不支持 BYOK / 自带 endpoint，install 页写了 key 的用法：可能不矛盾，说不清）。antigravity.google/docs/plans、/install、/workspace | Gemini Code Assist Standard/Enterprise 和旧的付费 API / Vertex key。README：免费个人使用和 Google AI Pro/Ultra（Google One）2026-06-18 起转到 Antigravity CLI；仍列出 Gemini API key。github.com/google-gemini/gemini-cli；geminicli.com 每页都有同样的横幅。`geminicli.com/plans` 表里仍列 Free/Pro/Ultra，和 README 矛盾，以 README 为准 |
| 是否还在维护 | 在快速更新（文档提到 CLI v1.2+，示例横幅 `1.2.14`，功能门槛到 v1.5.7）。没有印出唯一的当前版本：不知道 | 在维护，面向企业：最新 v0.71.1（2026-11-24），每天 nightly，2026-11-25 仍有提交。github.com/google-gemini/gemini-cli/releases |
| 源码 | 闭源（来自搜索结果里的新闻文章，没有官方页面；依据弱） | 开源 |
| 安装 | `curl -fsSL https://antigravity.google/cli/install.sh \| bash` / `irm https://antigravity.google/cli/install.ps1 \| iex`（docs/getting-started） | npm（这次没复核） |

对这位用户（个人 Gemini 账号）来说，**只有 `agy` 合适**；用 Gemini CLI 得有企业许可或 API / Vertex key。
Free 和 Plus 只有周额度、模型很少（docs/models）；模型表里 Free 和 Plus 只有 Claude Sonnet/Opus 4.6、GPT-OSS-120b、Gemini 4 Hydrogen / 3.8 Flash，而 Claude 4.6、GPT-OSS-120b、Gemini 4 Argon、3.8 Flash 会在 **2026-11-30 下线**，之后 Free/Plus 只剩 Gemini 4 Hydrogen；Claude 5.5 只给 Pro（付费，试用不算）/ Ultra。

## 2. 子 agent 需要什么（`ccx` 跑一个无头任务并解析 JSON 结果）

| 需要 | Antigravity CLI（`agy`） | Gemini CLI 对照适配器（0.65.0） |
|---|---|---|
| 无头调用 | `agy -p "<prompt>"`（`--print`、`--prompt`）；答案在 stdout，提示在 stderr。docs/cli/headless | `gemini -p`：没变 |
| 输出 | `--output-format text\|json\|stream-json`。`json`：一行 `{conversation_id, status, response, error?, duration_seconds, num_turns, structured_output?, usage{input_tokens, output_tokens, thinking_tokens, cache_read_tokens, total_tokens}}`；`status` 有 `SUCCESS/ERROR/CANCELED/INTERRUPTED/INVALID/WAITING/RUNNING`。`stream-json`：`init` → `step_update`* → `result` | `-o json\|stream-json`；事件类型 `init, message, tool_use, tool_result, error, result` 还在；字段名（`role`、`content`、`delta`、`stats.*`）**页面没印**，适配器的解析器是否还对得上：不知道。docs/cli/headless（2026-03-10） |
| 按 schema 校验最终结果 | `--json-schema <字符串\|文件\|类型>`，结果放进 `structured_output` | 没有 schema 开关（和以前一样） |
| 模型 / 强度 | `--model <slug>`（`agy models` 列出；不认识的直接退出码 1，不会悄悄换模型）、`--effort low..max`、`--agent` | `-m`（别名 auto/pro/flash/flash-lite）；没有强度开关 |
| 权限 | `--mode accept-edits\|auto\|plan`（文档明说 `--permission-mode` 是错的）；`--dangerously-skip-permissions`；`--sandbox`。`-p` 下没指定时：能用就 `auto`，否则 `default`。**需要批准的工具调用会被"软拒绝"：运行照样退出码 0**，只在 stderr 提示（docs/cli/headless）。`-p` 的默认值"自 v1.5.7 起"才这样，之前没写，所以要显式传 `--mode`；`auto` 还要终端沙箱。`auto` 要 v1.3.5+（macOS/Linux）/ v1.4.4+（Windows），商业/企业账号用不了。放行列表：`~/.gemini/antigravity-cli/settings.json` 的 `permissions.allow`。docs/cli/headless、/cli/modes、/permissions | `--approval-mode default\|auto_edit\|yolo\|plan` |
| 工作目录 | **没有 `--cwd`**：用启动目录；`--add-dir` 加更多目录 | 一样（`--include-directories`） |
| 续接 | `--continue/-c`（"最近一次对话"；按目录区分是推断，页面没写）或 `--conversation <id>`；**没列出能提前指定 id 的开关**（从开关列表推断）（适配器对 Gemini 靠这点） | `--resume latest\|序号\|uuid`；`--session-id` **不在 CLI 参考里**（适配器在用）：还能不能用，不知道 |
| 目录信任 | `-p` 下没提，只有设置里的 `trustedWorkspaces`：不知道 | `--skip-trust` 还在；环境变量 `GEMINI_CLI_TRUST_WORKSPACE=true`；开了文件夹信任而目录不受信，无头会报错。docs/cli/trusted-folders（2026-04-23） |
| 退出码 | `-p` 出错非 0 且 `"status":"ERROR"`；完整表：不知道 | 0、1、42（输入错）、53（超轮数） |
| 一个进程多轮 | `--input-format stream-json`（要配 `--output-format stream-json`；此模式下 `-p` 被丢弃），每行一个 `{"event":"user","message":{"content":..}}` | 没查 |
| 自带子 agent | 有（`invoke_subagent`，事件里有 `subagent_info`） | 有（扩展可带子 agent） |

## 3. 主导需要什么（hook、说明文件、技能、MCP、对话记录）

| 需要 | Antigravity CLI / IDE / App | Gemini CLI |
|---|---|---|
| 开局 hook 加上下文 | **有。** `SessionStart`，写在 `~/.gemini/config/hooks.json`（全局）、`.agents/hooks.json`（工作区）或插件的 `hooks.json`；stdout 输出 `{"injectSteps":[{"systemMessage":{"systemMessage":"..."}}]}`；第一次调模型前触发一次。docs/hooks。写在 `~/.gemini/antigravity-cli/settings.json` 里的 hook **不会加载** | **有。** `SessionStart`，`hookSpecificOutput.additionalContext`（非交互时拼在提示前面）；配置在 `~/.gemini/settings.json`；超时单位毫秒。docs/hooks/reference（2026-04-10） |
| 每轮 hook | **有。** `PreInvocation`（输入有 `invocationNum`、`lastUserInput` 等；输出 `injectSteps`）。注入的步骤会留在历史里，所以内容变了才注入 | **有。** `BeforeAgent`（`additionalContext`） |
| hook 格式 | stdin/stdout 都是 JSON，驼峰字段；`SessionStart/PreInvocation/PostInvocation/Stop` 用扁平的处理器列表；`timeout` 单位是**秒**，默认 30；退出码非 0、超时、JSON 不合法时会怎样：**不知道**（hooks 页只写了默认 30 秒） | `hooks.<Event>[].hooks[]`，`type: "command"`，JSON；退出码 2 表示阻止 |
| 说明文件 | `AGENTS.md` **或** `GEMINI.md`，在启动目录及其上级（不含子目录）、`.agents/` 下也读；全局 `~/.gemini/AGENTS.md`、`~/.gemini/GEMINI.md`、`~/.gemini/config/{AGENTS,GEMINI}.md`。单文件 24,000 字节。docs/rules | 默认 `GEMINI.md`，全局 `~/.gemini/GEMINI.md`；`context.fileName` 可加上 `AGENTS.md`。docs/cli/gemini-md（2026-06-18） |
| MCP 配置 | `~/.gemini/config/mcp_config.json`、`<工作区>/.agents/mcp_config.json`；根键 `mcpServers`；远程用 `serverUrl`（或 `url`），只支持 Streamable HTTP，不支持 `httpUrl`/SSE；工具懒加载。docs/mcp | `~/.gemini/settings.json` / `.gemini/settings.json` 里的 `mcpServers`；`url`（SSE）、`httpUrl`；`gemini mcp add`。docs/tools/mcp-server（2026-10-06） |
| 技能 | `SKILL.md` 文件夹（agentskills.io）：`~/.gemini/config/skills/`、`<工作区>/.agents/skills/`；CLI 还读 `~/.gemini/skills/`、`~/.gemini/antigravity-cli/skills/`；`description` 必填。docs/skills | `~/.gemini/skills/` 或 `~/.agents/skills/`、`<工作区>/.gemini/skills/` 或 `.agents/skills/`；`gemini skills ...`。docs/cli/skills（2026-04-30） |
| 插件 / 扩展 | `plugin.json`（可带技能、MCP、agents、rules、hooks）；`agy plugin install <名字\|git 地址\|路径>`；**`agy plugin import claude\|gemini`** 读 `~/.claude/plugins/` 和 `~/.gemini/extensions/`；用户级路径 `~/.gemini/config/plugins/<名字>/`。docs/plugins、/build-plugins | `gemini extensions install <git 地址>`（本地路径：未确认）；清单文件名和目录：不知道 |
| 对话记录 | `~/.gemini/antigravity-cli/brain/<conversationId>/.system_generated/logs/transcript.jsonl`；有个"最近对话缓存"文件是某次抓取报出来的，但复读页面**没能确认**：当作不知道；hook 输入里有 `transcriptPath`。**每行的格式：不知道**；保留期：不知道 | `~/.gemini/tmp/<project_hash>/chats/`；格式不知道（发布说明提到 JSONL 变动，未证实）；默认保留 30 天。docs/cli/session-management（2026-06-18） |
| 每轮 token 用量 | `json` 结果和 `step_update` 里有 `usage`；对话记录里有没有：不知道 | `result` 事件有"按模型的 token 用量"，结构不知道 |
| 配额可读 | 不知道（有 `/usage` 斜杠命令） | 读不到（和以前一样） |

### IDE 和桌面 App
三个入口（App、CLI、IDE，外加 VS Code、JetBrains、Zed 等的扩展）共用 `~/.gemini/config/`（规则、技能、MCP、hooks、
插件）和工作区的 `.agents/`；页面没有一句话明说，是从路径完全相同推出来的（docs/customization-discovery、
/features、/overview，以及 /hooks、/mcp、/rules 的 IDE 标签页）。所以给 `agy` 做的接入（hooks、说明文件、MCP、技能）
也会到 IDE，**不需要单独做 IDE 集成**，只要核对一遍。各入口的数据目录不同（`antigravity`、`antigravity-cli`、
`antigravity-ide`），IDE 的对话记录在别处：不知道。IDE 不支持商业账号（docs/workspace）。IDE 的 Workflows 标为已弃用，"新的 workflows 系统在路上"，页面给了手动迁到
技能（docs/ide/workflows）。

## 4. 对 ccx 意味着什么

合得来的地方：`agy -p --output-format json --json-schema` 一行就给出按 schema 校验的结果和 token 用量；
`SessionStart`/`PreInvocation` 和 `ccx mem delta`、`ccx lead --hint` 现在做的事一一对应；说明文件、技能（`SKILL.md`
格式和我们的一样）和 MCP 都有文档写明的共用位置。

要绕开的风险：
1. **软拒绝**：写任务在 `accept-edits` 下一跑命令就被拒绝，但退出码是 0，worker 看起来像做完了。在 ccx 的隔离 worktree
   里要用 `auto` / 放行列表 / `--dangerously-skip-permissions`，并检查文件真的变了（结果检查层对别的 agent 已经在做）。
2. 不能提前指定对话 id，`ccx` 只能从第一次结果里读 `conversation_id`；一启动就死的 worker 没法按 id 续（Gemini 适配器靠
   `--session-id` 避开了这点）。
3. Windows（维护者的机器）：`auto` 要 v1.4.4+ 和 Windows 11 24H2 的沙箱，得真机核对。
4. Google 文档有两处说不清（BYOK；Gemini CLI 套餐表仍列 Free/Pro/Ultra，和自己的横幅冲突）：两边都别依赖。
5. 模型目录变得快（多个模型 2026-11-30 下线）：不要写死模型名，用 `agy models`。

## 5. 建议

**先接 Antigravity CLI（`agy`），Gemini CLI 只做一次小刷新。** 用户的账号是个人账号，Gemini CLI 已不再服务这类账号。
顺序和大小（每块一个 issue、一个 PR）：

| # | 块 | 大小 | 要真机吗 |
|---|---|---|---|
| A (#609) | `agy` 子 agent 适配器（`ccx/agents/antigravity.py`、假 CLI 测试、模式映射、`--json-schema`、按 `conversation_id` 续接），标实验性 | 中，约 1 天 | 代码不用；去掉"实验性"要 |
| B (#610) | `agy` 当主导：`can_lead`，`ccx sync` 往 `~/.gemini/config/hooks.json` 写 `SessionStart` + `PreInvocation`，`--as antigravity` 输出 hook JSON，doctor 检查 | 小到中 | 代码不用 |
| C (#611) | 共用文件：`~/.gemini/AGENTS.md` 记忆块、技能链到 `~/.gemini/config/skills`、MCP 写进 `~/.gemini/config/mcp_config.json`（遵守 `serverUrl` 规则），可选插件 / `agy plugin import claude` 路径；IDE 和 App 也一并覆盖 | 中 | 代码不用 |
| D (#612) | 读 `agy` 对话：`transcript.jsonl` 读取器，接 `lead_events`、`ccx fresh`、接力、用量 | 中 | **要**：每行格式文档没写 |
| E (#613) | 维护者真机验证：装 `agy`、登录、把 A–D 各跑一遍，记版本，补上上面所有"不知道" | 小，只能维护者做 | 要（安装 + 登录） |
| F (#614) | Gemini CLI 0.71 刷新：核对 stream-json 字段和 `--session-id`，标"仅企业 / 付费 key"，可选主导 hook（`SessionStart` / `BeforeAgent`） | 小到中 | 可选 |

建议顺序：A → B → C（D 等 E 给出对话记录样本）→ E → D → F。A 做完就可以开始 E，好早点解开 D。

## 来源（均 2026-11-29 读取）
antigravity.google/docs/：`cli/headless`、`cli/reference`、`cli/modes`、`permissions`、`sandbox`、`hooks`、`mcp`、
`skills`、`plugins`、`build-plugins`、`rules`、`customization-discovery`、`settings`、`models`、`plans`、`install`、
`workspace`、`getting-started`、`overview`、`features`、`ide/workflows`。个别页面在约 4 万字符处被截断，截断后的部分是
模型摘要（`permissions`、`settings`、`build-plugins`）：只来自截断部分的事实是 CLI 标签页的权限细节、设置文件的键和
应用市场清单。geminicli.com：`plans`、`docs/cli/headless`、`cli/cli-reference`、`hooks`、`hooks/reference`、
`cli/session-management`、`extensions`、`cli/skills`、`tools/mcp-server`、`cli/gemini-md`、`cli/trusted-folders`；
github.com/google-gemini/gemini-cli（README、releases）。没读：Google 的公告博文、定价页、`/docs/enterprise`。

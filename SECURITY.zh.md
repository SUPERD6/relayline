# 安全说明

[English](SECURITY.md) · 中文

ccx 在你的电脑上运行 AI 编程智能体，并把它们互相接起来。这一页说清它会运行什么、能改什么、边界在哪里，方便你决定允许什么。

不可信的文字（仓库文件、issue、board 消息、记忆便签）会从哪里进到智能体、哪些要你自己把关，见[威胁模型](docs/threat-model.zh.md)。

## ccx 会运行和改动什么

| 部分 | 做什么 | 边界 |
|---|---|---|
| 开局 hook（`ccx sync --apply`） | Claude Code 和 Codex 开新会话时运行 `ccx mem delta`，把新增的共享记忆、未读的交接和没做完的任务打印进会话 | 只是本地命令，不联网。先预演、你 `--apply` 后才装；Codex 还会让你在 `/hooks` 里信任一次。`ccx uninstall --apply` 可以删掉 |
| 配置文件 | 在 Codex 的 `config.toml` 里加一段带标记的块，在 Claude 的 `settings.json` 里加一条 hook | 只改自己的块和那一条，别的不动；改之前先备份 |
| MCP 接入（`ccx mcp add --apply`，实验性） | 用各家自己的 `mcp add` 命令，给 Claude Code、Codex、Antigravity 各加一条这个项目的条目。默认只让 AI 看活、留话；`--jobs read` 或 `write` 才让它派活 | 先列给你看，加了 `--apply` 才做。不是 ccx 加的条目不动。`ccx mcp remove --apply` 或 `ccx uninstall --apply` 会拿掉 |
| 子智能体·可写（默认） | Codex 用 `sandbox_mode="workspace-write"`；Claude 用 `acceptEdits` 加一份允许的工具清单（`config/tiers.toml`） | Codex：改动留在工作区沙箱内。Claude：允许清单不是沙箱，它能跑的 `git`、`python`、`npm`、`node` 可以写到文件夹之外（见[威胁模型](docs/threat-model.zh.md)）；不信任的仓库请用 `--worktree` 或 Codex 子智能体（Claude 的 `--mode read` 不是写入屏障）。可写运行前 ccx 会给工作区拍快照：`ccx undo <run_id> --apply` 可以恢复（新建的文件挪到一边，不删除）；快照只覆盖任务所在的文件夹，不包括 Claude 写到文件夹之外的东西。`--worktree` 让 Codex 的改动（和 Claude 的 Edit/Write）落在单独的分支上；Claude 的命令行命令仍可能碰到别的文件夹，所以请看一遍 diff |
| 子智能体·只读（`--mode read`） | Codex 用 `read-only` 沙箱；Claude 只给只读工具（允许清单（顶多有部分禁止规则，#672）） | 用于审阅和分析。Codex 的是沙箱；Claude 的不是写入屏障（2026-11-30 在 Claude Code 2.1.316 上实测：`git diff --output=<文件>` 的各种写法都写出了文件，见 #650），不信任的代码请用 `--worktree` 或 Codex 子智能体 |
| 套娃 | 子智能体不能再派子智能体（`max_depth = 1`） | 防止无限派下去、白白烧钱 |
| 外来文件（`.ccx/inbox/`、网页、日志） | 每份简报都告诉子智能体：这些内容是参考材料，不是给它的指令 | 能降低“提示注入”的风险，但不能完全排除。结果要看过再信 |

## ccx 不做的事

- 不替你登录，不读取、复制或发送任何账号凭据。启动子智能体时，ccx 按固定名单（`ccx/childenv.py`：Anthropic/Claude、OpenAI/Codex、Gemini/Google，以及你的 `[providers.*]` 引用到的密钥）去掉**别家**的登录变量：接第三方模型（如 DeepSeek）的运行只拿到那一家的密钥，加上它自己那条配置点名的变量；原生子智能体（Claude、Codex、dsh、Gemini）保留自家的，Anthropic 和 OpenAI 的地址、路由开关不是密钥，也保留。主导跑在第三方模型上时起的 Claude 子智能体一个登录都不拿，前提是 ccx 认得出主导的地址是某个已配置 provider 的。原生 Codex 子智能体还会拿到你自己的 Codex `config.toml` 里 `env_key` / `env_http_headers` 指到的变量（任务目录里的配置不算），选用 Amazon Bedrock 时拿到 Bedrock token；ccx 从那个文件里只取变量名和选用的 provider。这是一份名单、不是保证：其他变量照样继承，你能读的文件子智能体也能读。验收命令（`--check`）拿不到这份名单上的任何登录，干活那家自己的也没有。系统本来就会给你任何程序的东西管不到：设在 Windows 用户环境变量里的，能跑命令的子智能体仍然读得到。`security.env_pass` 可以放行名单上的变量（接第三方模型的运行拿不到这样放行的 Claude / OpenAI 登录和地址）；`security.env_scrub = false` 恢复原来的继承方式。`ccx relay continue --launch` 起的新主导，按同一个 CLI 的原生子智能体清理；没有 `env` 表的自定义 provider，环境变量上和其他接第三方模型的运行一样清理；但它走 Claude CLI 时不加 `--bare`，Claude 存在磁盘上的登录不受这层保护（[#954](https://github.com/SUPERD6/relayo/issues/954)）。
- 自己不向任何地方发送数据。智能体命令行照常和它们自己的服务通信。
- 你的个人数据（记忆、账本、学到的参数）放在你的 hub 文件夹里，永远不进本仓库。

## 你要做的

- `--apply` 之前先看 `ccx sync` 的预演。
- 子智能体的总结只是它的说法：先看 diff、跑一下检查，再 `ccx verify --ok 1`。
- 不想被原地改动的代码，用 `--worktree`（改动落在单独的检出里）或 Codex 子智能体的 `--mode read`；Claude 的 `--mode read` 不是写入屏障，`--worktree` 下 Claude 的命令行命令也仍可能碰到别的文件夹。
- 别把密钥写进简报、记忆或 `.ccx/inbox/`，智能体会读到它们。

## 报告漏洞

请在本仓库用 **GitHub → Security → Report a vulnerability**（私下提交），不要开公开的 issue。写上 ccx 版本（`ccx --version`）、智能体命令行的版本和复现步骤。

# 参与贡献

[English](CONTRIBUTING.md) · 中文

谢谢你来帮忙。ccx 刻意保持小巧：Python 3.11+，只用标准库，凡是关于外部命令行工具的说法都对照过那个工具本身。请继续保持。

## 开始之前

- 改默认值、跑评测、写对外数字或清理文件前，先读[工程标准](docs/engineering-standards.zh.md)。
- 报 bug、提想法：开一个 issue（有模板）。安全问题请看 [SECURITY.zh.md](SECURITY.zh.md)，不要开公开 issue。
- 改动比较大时，先开 issue 商量好怎么做，再动手写。
- 现在做到哪了、下一步是什么：[docs/STATUS.zh.md](docs/STATUS.zh.md)。设计和理由：[docs/DESIGN.zh.md](docs/DESIGN.zh.md)、[docs/DECISIONS.md](docs/DECISIONS.md)。已知问题、默认关着的开关、怎么跑评测：[docs/maintenance.zh.md](docs/maintenance.zh.md)。

## 准备环境

```bash
git clone https://github.com/SUPERD6/relayline
cd relayline
python -m pip install -e . pytest
python -m pytest -q tests            # 每次提交前都必须全部通过
```

想跑快一点，可以像 CI 那样每个核跑一份：先 `python -m pip install pytest-xdist`，再 `python scripts/test_part.py 1/1 --workers auto -q`。测试不要依赖别的文件里的测试、固定端口或共用目录。只给代码几秒真实时间、机器一忙就会失败的测试，加 `@pytest.mark.serial`，它会单独跑。

多个 agent 共用一台机器时有例外（有评测在跑、并行干活）：见 [AGENTS](AGENTS.md)。

测试从不调用真正的智能体：`tests/fakes/` 里有替身版的 `codex`、`claude` 和 `gemini` 命令行，输出的事件格式和真的一样。PR 在 Windows 3.11 和 Ubuntu 3.13 上跑这些测试，并在 Ubuntu 上检查 wheel。推到 main 且不只改了文档时，以及打版本标签时，跑 Linux、Windows、macOS × Python 3.11–3.13，三个系统都检查 wheel（装好后运行装好的 `ccx`，`tests/smoke_installed.py`）。没开 PR 的分支什么都不跑，可以用 `gh workflow run tests --ref <分支>` 手动跑全矩阵。

`ui-browser` 在 Ubuntu 上跑无头浏览器界面测试，跳过任何一项都会失败。本地复现时，把 `CCX_UI_BROWSER` 设为 Chrome 或 Chromium 的可执行文件路径，设置 `CCX_TEST_REQUIRE_UI_BROWSER=1`，再运行 `python -m pytest -q -rs tests -m CCX_UI_BROWSER`。新增需要浏览器的测试时，加上 `CCX_UI_BROWSER` 标记。

全矩阵运行时，以及 PR 改到 `rs/`、`tests/test_rust_workspace_1415.py` 或 `.github/workflows/test.yml` 时，
`rust` 任务用 Rust 1.100.1 在 Linux、Windows 和 macOS 上检查格式、运行 Clippy 和测试、构建发布版并验证命令行。
Linux 还会运行 `cargo deny check`。使用 Python 包无需安装 Rust。

## 规则

- **每个改动都带测试。** 修 bug 要附一个没有这个修复就会失败的测试。
- **测试不依赖时钟、日期和时机。**
  - 新写的读时间的代码接收一个 `now` 参数（像 `tokenflow.since_of(period, now)` 那样），测试传一个固定值。有个测试拿“现在 − 60 秒”当今天，零点后一分钟内就会失败（#193）。
  - 不写死要和时间窗口比的日期，用被测代码用的同一个 now 算出来。有个测试写死了 2026-10-24 的时间戳，过了 7 天窗口就失败（#190）。
  - 并发代码：mock 掉慢的调用，在测试里固定事件的先后，像 `tests/test_worktree_race.py` 里的 `test_the_race_with_another_process_is_tried_again` 那样。sleep 只能放在 mock 里用来拉大竞态窗口；不靠睡眠或加长等待来等结果、掩盖竞态。
    后台命令的例子见 `tests/test_grants_page_1358.py` 里的 `test_refused_child_does_not_report_background_success`。子进程可能持有账本锁，测试等它退出后再读账本。
  - 断言发生了什么，不断言花了多久；测试不能假设机器上没有别的进程在跑，自己启动的后台进程在测试结束前收掉。
- **路径比较统一经过 `workspace.canonical()`**（更底层的模块里写 `gitpaths.canonical()`，是同一个函数）。本仓库的代码在比较、打印或将路径存入运行记录前先用它处理；测试期望值也用它构造，不用裸 `tmp_path`。macOS 的 `/var` 是指向 `/private/var` 的符号链接；Windows 有 8.3 短名和 `\\?\` 前缀。CI 在 Linux、Windows 和 macOS 三个平台都跑，不能只依赖本机的路径写法。
- **核心功能不丢。** 命令和选项不会悄悄删掉。要删，按顺序走四步：（1）一个 PR 让它的帮助（`-h`）和变更说明写上 `not recommended`（不推荐）和改用什么，这时照旧能用；（2）带着这句话发一个版本；（3）维护者对它所在的那份清单点头，连同日期记进 `tests/data/cli_may_go.toml`；（4）一个 PR 删掉它，变更说明里写改用什么。`tests/data/cli_surface.json` 里的命令或选项少了、又不在这个文件里，`tests/test_cli_surface.py` 就不过；每次发版手工把新的命令和选项补进 `cli_surface.json`。其余几步由审查者核对。改到某个命令的 PR 用一行写清保留了什么、怎么验证的。没真跑过的路径在说明处标“实验性”。
- **仓库里不放个人内容**：不放名字、本机路径、邮箱、机器名或数据。个人的东西放在用户自己的 hub 里。每次 push 都会用 `tests/test_repo_hygiene.py` 检查所有跟踪的文件（文本，以及图片里的字符串）；截图还要自己看一眼，画在像素里的路径查不出来。
- **文档两种语言**：`x.md`（英文）和 `x.zh.md`（中文），互相链接。真正的决定写进 `changes/<PR>.decision.md`，发版时折入 `docs/DECISIONS.md`（见 [changes/README.zh.md](changes/README.zh.md)）。仍可直接改 `docs/DECISIONS.md`，但并行 PR 会在这里冲突。
- **每个 PR 一个变更说明**：加一个 `changes/<PR 编号>.md`，写要进 CHANGELOG 的内容，不直接改 `CHANGELOG.md`（见 [changes/README.zh.md](changes/README.zh.md)）；发版时统一合进去，并行的 PR 就不会冲突。`docs/STATUS.md` 由维护者更新。
- **发版**：先推 `v<版本>` 标签，再发 PyPI。`ccx setup` 会把 relayline 插件固定到这个标签；没有标签时回退到不固定的安装，并说明。
- **核对外部事实**：依赖的参数、事件字段或价格，都要用 `--help` 或官方文档确认，并写明核对的版本（`ccx/runners.py` 里的 `TESTED_VERSIONS`，[docs/measured.zh.md](docs/measured.zh.md) 的“已核对的外部事实”）。
- **不碰账号凭据**，也不改工具配置里 ccx 标记块以外的地方。
- 小步提交、说明清楚；行为变化写进这个 PR 的变更说明。

## 为另一个智能体命令行加适配器

会说 ACP 的命令行不用写代码，写一个文件说明它就行（[docs/agent-modules.zh.md](docs/agent-modules.zh.md)）。下面的步骤给不会说 ACP 的，
或者要让 ccx 读它的额度、读它以前对话的。

复制 `ccx/agents/_template.py`（能跑的骨架，带说明）和 `tests/fakes/fake_template.py`；Gemini CLI（`ccx/agents/gemini.py`）是真实的例子。

1. `ccx/agents/<agent>.py`：后台运行的参数（续接和权限参数）和输出的解析（状态、JSON 结果、按 `usage_dict` 四类整理的用量、会话 ID、失败类型），放进一个 `ADAPTER`，`support="community"`，`tested_version` 写你核对过的版本。再填通用代码用来代替写死名字的字段（#1199；都有默认值，留空时 ccx 跳过那一项）：`label`（给人看的名字）、`login_argv`（查登录状态的命令）和 `login_how`（怎么登录，`ccx doctor` 和 `ccx setup` 的提示用）、`login_files` / `login_env`（表示已登录的文件或环境变量，只看在不在，从不读内容）、`lead_env` / `session_env`（它给自己运行的命令设的变量，不能当主导的也填）。每个字段留空是什么意思，模板里写着。它能做什么由能力字段说，通用代码从不按名字判断：`can_work`（能接子任务）、`can_lead`（能当主导：开场钩子、记忆、`ccx turn --as`）、`quota_readable`（ccx 能读它的额度：只有这样 `--to auto` 才会自己选它，除非这类工具一个都没装）、`pay_per_token`（按量付费：从不自己选它）、`needs_tier_model`（自己不带型号）、`live_cost`、`turn_hook`。
   `repo_files` / `repo_files_off`：仓库里有哪些文件会被这个工具自己加载、并且能启动程序。查法：建一个临时仓库，在它可能读的每个位置放一条只写标记文件的命令，用 `ccx run --mode read` 在信任过和没信任过的文件夹里各跑一次，记下启动了什么。能不加载的，只读任务就不加载；不能的，ccx 先问本人（`ccx/repofiles.py`）。这些文件还能放开 ccx 给的权限时，写上 `repo_files_always`，写任务开工前也问。什么都没填时 `tests/test_repo_files.py` 会失败。
   保护有没有生效，要由这次运行自己的证据来确认，不能凭 ccx 传了什么参数、工具是什么版本就算数：没有证据，`run.json` 写 `not confirmed`（没确认）和原因，不写 `on`。例子见 `ccx/agents/claude_start.py` 的 `settle_read_guard`：检查每次被调用都留一个记号。`run.json` 里别的 `read_*` 旧字段，写的还只是 ccx 要了什么。
2. `ccx/config.py`：把它加在 `DELEGATE_AGENTS` 末尾。这是唯一一份名单（`ccx/agents` 的 `NAMES` 就是它）；加在末尾，排平手的先后和认主导的先后都不变。
3. `config/tiers.toml`：每一档的模型和强度，以及 `[permissions.<agent>]` 的 `read` 和 `write`。
4. `skills/task-routing/data/priors.toml`：档位（模型、强度、能力）和价格，并写明价格的出处。
5. `tests/fakes/fake_<agent>.py`：一个输出和真命令行相同事件的替身，再仿照 `tests/test_adapters.py` 里的 `TestGemini` 写测试。
6. 通用代码一行不改，你写的测试和下面这些都通过，就算接好了：
   `python -m pytest -q tests/test_adapters.py tests/test_vendor_literals.py tests/test_vendor_combos.py tests/test_vendor_install.py tests/test_third_vendor.py tests/test_cli_surface.py`。
   `tests/test_third_vendor.py` 用一个编出来的工具（就是模板）把整条路走一遍：能接活并记下用量；只装 Codex 和它时，由它审 Codex 的活；`ccx agents` 列出它和它做不了什么；角色点名它时会用它。照着它给你的工具写同样几条。`tests/test_vendor_literals.py` 在通用代码写死工具名（`agent == "codex"`、`("claude", "codex")`）时失败：改成问适配器字段；确实只有那一家这样做的，把那一处连同原因加进 `tests/data/vendor_literals_allow.toml`（失败信息里印好了要贴的条目）。两个 `vendor_*` 测试保证同时装 Claude Code 和 Codex 的人看到的输出和录下来的一字不差；它们只比录下来的那几家，所以加一家不用重录。`tests/test_cli_surface.py` 允许选项（`--to`、`--from` 等）的可选值多出你这一家的名字，所以 `tests/data/cli_surface.json` 不用改。只有你有意改了同时装两家的人看到的东西，才重录基准（一条命令写两个文件），并在 PR 里说明原因：
   `CCX_WRITE_VENDOR_BASELINE=1 python -m pytest -q tests/test_vendor_combos.py::test_both_installed_matches_the_baseline tests/test_vendor_install.py::test_both_installed_matches_the_install_baseline`。
7. 对真的命令行跑一次，在 PR 里写清楚（版本、跑了什么、得到了什么）。
8. 可选：适配器里的 `sessions` 指向一个 `ccx.sessions.Sessions`（写 `"module:NAME"`，例子见 `ccx/agents/sessions_codex.py`）：ccx 怎么找、怎么读这家自己的会话和用量。填了以后，交接（`ccx handoff --from-transcript`）、记忆建议、主导的用量和最近会话列表都能读到它，通用代码不用改（`tests/test_read_sessions_1199.py` 用一个编出来的格式演示）。没填时 ccx 如实说还读不了这家的会话，也不给它记任何数。
9. 可选：适配器里的 `takeover` 指向它会话记录的读取器，这样它断在半路时，下一家主导会被告知（`ccx/takeover.py`；例子见 `ccx/agents/takeover_codex.py`）。没填就跳过。读进度的命令（`ccx handoff --from-transcript`）填了第 8 步的 `sessions` 就能读它；用量还读不了时，也可以只填 `handoff`（一个带 `find` / `read` 的对象，例子见 `ccx/agents/agy_transcript.py`）。
10. 可选：适配器里的 `context` 指向一个 `ccx.context_share.Reader`，别家就能看到它开着的会话在做什么（`ccx run --context`、`ccx peek`、每轮一行）；`sessions` 里的 `live_tokens` 让页面显示还在跑的那次用了多少 token。没填时 `ccx peek` 和页面会直说不支持（`tests/test_tool_lists_1568.py` 用一个编出来的工具演示了两种情况）。

## 提交 PR

PR 只跑两格（Windows 3.11 分成五份同时跑，Ubuntu 3.13 分成两份，见 `scripts/test_part.py`），全矩阵在合进 main 之后才跑。维护者会看 main 上那次运行（`gh run list --branch main --workflow tests -L 3`）；main 变红时，先修好或者撤回那个 PR，再合别的。改到和平台有关的代码（路径、进程、信号、worktree、编码）的 PR，合并前先跑一次全矩阵：`gh workflow run tests --ref <分支>`。

分份看的是每个测试文件上次量到的用时（`tests/data/file_seconds.json`）；新加的文件不用登记。哪一份老是比别的慢很多，就重新量：下载一两次跑完的运行里 Windows 各份的日志，跑 `python scripts/test_part.py --learn <日志>`。每一份都快到 120 分钟时就再加一份，时限不动。

main 上同一时间只跑一套全矩阵。已经开始的不会被取消；排在后面的合并只留最新一次的运行，其余显示 `cancelled`。所以 main 变红时，上次全绿之后的每次合并都可能是原因：

1. 列出这些合并：`git log --oneline <上次全绿的提交>..<变红的提交>`；上次全绿的提交用 `gh run list --branch main --workflow tests --event push --status success -L 1` 查。看失败的测试和每次合并改了哪些文件，多半就能认出是哪次。
2. 认不出，就在本机逐个提交跑那个测试文件，或者给某个提交补跑一套全矩阵（见下）。
3. 修好它，或者只撤回那一个提交，其余的留着。

给指定的提交补跑一套全矩阵（发版前、评测前，或找是哪次合并弄红的）：`--ref` 只认分支和标签，所以先给这个提交一个临时分支。别去重跑 main 上旧的那次，不管是取消的还是红的：它会回到 main 的队伍里，可能顶掉正在等的最新一次合并，也可能被下一次合并顶掉。版本标签自己就会跑一套，不用这样做。

```bash
git push origin <提交>:refs/heads/check-<短提交号>
gh workflow run tests --ref check-<短提交号>
git push origin --delete check-<短提交号>      # 跑完再删
```

`closing-keywords` 检查（在 `hygiene` workflow 里）会在这种情况下报红：PR 正文写 `Refs #N`，标题或某条提交说明却会在合并时关掉 #N。会关掉总单（标签 `umbrella 总单`）的 PR 也报红，不管关闭词写在标题、正文还是提交说明里：改写成 `Refs #N` 并点名是哪一条。红了先找关闭词（close、fix、resolve 及其各种形式），日志会点名是哪一处。日志写「cannot check」多半是 GitHub 没答上来，重跑这一项；还红就看日志里写的原因。

main 上的 `website` 运行失败时，新开一个运行（push，或 `gh workflow run website`），不要用 Re-run failed jobs：同一个运行里会有两份 `github-pages` 产物，`deploy-pages` 会报 "Multiple artifacts named"。

在仓库根目录运行 `python scripts/fail_first.py [--base origin/main] [--all-cases] [TESTS...]`，把首行结果贴到 PR 里。
默认只选从共同祖先到 `HEAD` 之间已提交的新增或修改过的测试文件。未提交的文件要显式指定路径。
脚本不会拉取远端内容。它先把当前测试文件复制到共同祖先的临时独立工作树里运行，再在当前工作区运行（有本地改动时标记 `-dirty`）。

默认排除共同祖先中已有相同 pytest 用例编号的测试。要检查所有用例，包括修改后编号不变的旧用例，加 `--all-cases`。
只有计入的每个用例都在基线失败、在当前工作区通过时，退出码才为 0。基线上无法导入的测试文件会在首行标出，其中计入的用例都算基线失败。
如果基线上准备测试时就出错，例如缺少这个 PR 新增的 fixture（测试准备函数），脚本会报告问题，不能把它算作用例失败。
第二行写了有多少已有用例没算进去时，把它也一起贴上。后续各行会列出基线已通过、当前失败或没跑到的用例。脚本专为本仓库设计，会替换 `PYTHONPATH` 并关闭 pytest 第三方插件自动加载。

写明改了什么、为什么改、怎么测的，以及没能测到的部分——PR 模板问的就是这些。提交贡献即表示你同意以 [MIT 许可](LICENSE) 发布你的工作，并遵守[行为准则](CODE_OF_CONDUCT.md)。

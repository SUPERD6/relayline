# 安装和命令

[English](install.md) · 中文 · 回到 [README](../README.zh.md)

## 一步步装好 ccx

给人看，也给替人装的 AI 看，是同一份。大约五分钟。每一步都写了敲什么、应该看到什么、没看到怎么办。这一节之后都是查阅用的细节。

**如果你是替别人装的 AI：** 第 1 到第 4 步只会多一个程序和一个 ccx 自己的文件夹。第 5 步之前，把第 4 步列出的清单给本人看，等他说可以；
第 7 步也会改项目之外的设置，做之前再问一次。登录让本人自己来，不要向他要密钥；第 9 步那行命令也留给本人敲。第 2 步的 `ccx setup` 要是问你，答 `n`。不要用 `ccx setup --yes`：它替本人对每一步都答「是」，
最后还会让每家 AI 真跑一件小活，要用掉他一点额度。

**0. 要有什么。** Python 3.11 或更新、git，还有登录好的 Claude Code 或 Codex。ccx 的大部分功能要有两家不同公司的 AI 工具才用得上。
ccx 用的就是这些工具自己的登录，不用另外注册，也不要密钥。

```bash
python --version
```

应该看到 3.11 或更高。提示找不到 `python`，试 `python3 --version`。
版本太旧或没有装：从 [python.org](https://www.python.org/downloads/) 或系统的软件包管理器装一个新的。

**1. 装程序。**
先看电脑上是不是已经有用旧名字 `relayline` 装的：直接再装一份，跑的还会是旧的那份。
[怎么看、有的话怎么办](#from-relayline)。从来没装过，就接着往下做。

```bash
pipx install relayo
ccx --version
```

应该看到 `ccx` 和一个版本号。
提示找不到 `pipx`：用 `uv tool install relayo` 也一样，或者用[虚拟环境](#安装)。
提示找不到 `ccx`：运行 `pipx ensurepath`，再开一个新终端。
第 7 步和 `ccx demo` 开头那一段要比 0.8.2 更新的版本。新版发布之前，可以用 `pipx install --force git+https://github.com/SUPERD6/relayo` 装（用 uv 的：`uv tool install --force git+https://github.com/SUPERD6/relayo`；用 pip 的：`python -m pip install --force-reinstall git+https://github.com/SUPERD6/relayo`，装在虚拟环境里的要用那个环境的 `python`）。
它显示的版本号也是 0.8.2；敲 `ccx mcp -h` 能看到帮助，就是装对了。

**2. 看这台电脑还差哪几步。** 在终端里，这条命令只问一个问题，答「是」就一口气替你做完第 3 到第 6 步。其中有一样你可能不想要：
你在 Codex 里配好的 MCP 服务器也会加到 Claude Code 里，对所有项目生效（详见第 4 步）。想先看清每一处改动，就答 `n`，自己做第 3 到第 6 步。

```bash
ccx setup
```

答「是」之后，应该看到它改了什么和检查结果，接着看第 7 步就行。不在终端里（AI 来跑通常就是这样），它不问也不改：应该看到这台电脑要做的几步，最后一行是 `Nothing was changed.`
看到 `NOT logged in`：本人打开那个工具登录，再跑一次。

**3. 建 ccx 自己的文件夹。**

```bash
ccx init
```

只会新增文件，放在 `~/.ccx-hub`（想换地方：`ccx init --hub 文件夹`）：共享记忆、技能、每件活的记录。应该看到几行字，里面有 `"hub"` 和这个文件夹。
看到 `this machine already uses another hub`：这台电脑已经有一个了，就用那个，接着往下做。

**4. 先看它会改外面的哪些文件。**

```bash
ccx sync
```

应该看到一行行以 `[dry-run]` 开头的字，每行写着是哪个文件，最后有 `(dry run`：这时什么都没改。
会改的有两样：

- ccx 技能的链接，和你装了的 AI 工具的设置、说明文件里的一小段，让它们知道有 ccx；
- **你在 Codex 里已经配好的 MCP 服务器。** ccx 会把它们记进自己文件夹里的一份清单，再加到 Claude Code 里，对你的所有项目都生效，这样两家用的是同一批。只抄启动命令和参数，所以写在参数里的密钥会跟着过去；`env` 里的值、超时和「只许用哪些工具」的限制都不会。
  清单里对应的是 `import MCP servers from Codex` 和 `register registry servers missing from claude/codex` 这两行。不想动你的 MCP 服务器，就在这条命令和第 5 步的命令后面都加上
  `--only skills,memory,hooks`。

里面有你不想让它碰的文件，就停在这里：不做这一步，`ccx run` 照样能用。

**5. 本人说可以之后，真的改。**

```bash
ccx sync --apply
```

应该看到同样的几行，没有了 `[dry-run]`；最后一行换成每加一个 MCP 服务器一行，没有要加的就没有。ccx 自己写的文件，改之前会在旁边留一份，名字里带 `.ccx-backup-` 和日期。
MCP 服务器是用各家自己的命令加的（`claude mcp add-json`、`codex mcp add`），不留备份。

**6. 检查一遍。**

```bash
ccx doctor
```

大多数行应该是 `ok` 或 `info`。`WARN` 可以先放着。`FAIL` 后面写着怎么办，最后还会按顺序列一遍。
然后在你的 AI 工具里开一个新对话：已经开着的对话还不知道有 ccx。Codex 会问一次信不信任新加的钩子（`/hooks`）。

**7. 可选，实验性：用 MCP 接上一个项目。** 接上以后，和你说话的 AI 就直接有了 ccx 的工具。在你的项目文件夹里：

```bash
ccx mcp add
ccx mcp add --apply
```

第一行只列出会改什么，第二行才改，改完自己查一遍能不能用。每个装了的 AI 工具都应该显示 `works, 2 tools (ccx_note, ccx_show)`。
这两个工具只能看活、留话。想让 AI 也能派活（派出去的活用的是干活那家的额度）：

```bash
ccx mcp add --jobs write --check "tests=python -m pytest -q" --apply
```

应该看到 `works, 4 tools`。这只管一个项目，换一个项目要再做一次。看到 `but` 和一句原因：`ccx mcp status` 可以再查一遍，选项的意思见[说明](mcp-jobs.zh.md#接入)。

**8. 派第一件活。** 在一个有 `README.md` 的 git 项目里，对你的 AI 说「让 Codex 总结一下 README」，或者自己敲：

```bash
ccx run --to codex --mode read "Summarise README.md in three lines for a new user: what this project does, how to install it, and the first command to try"
```

只有 Claude Code 的，把 `codex` 换成 `claude`。应该看到几行 JSON，里面有 `"ok": true` 和总结。它不改任何文件，会用掉一点干活那家的额度。

<a id="first-change"></a>
**9. 第一件会改文件的活：ccx 先问你一次。** 接下来 AI 要动这个项目里的文件，所以 ccx 要先得到你本人的一句同意。你答应过一次，这个项目就不再问。只读的活不问；ccx 有这一问之前，就在那里做过能改文件的活的项目，也不问。

- 你自己在终端里敲 `ccx run`：当场问 `May AIs change it from now on?`（以后 AI 可以改这里的文件吗），答 `y` 就接着干；答别的，活就不会开始，下次还会问。
- 你的 AI 替你敲：活不会开始。应该看到 `held:` 和这样一行，引号里是你的文件夹路径：

```bash
ccx held "文件夹" --kind first --ok
```

这行要你在自己的终端窗口里敲，再答 `y`；AI 不能替你答应。看到 `send the job again` 就成了：活不会自己开始，让 AI 再派一次。这行找不到了，三天内用 `ccx now` 可以再看到。
不是 git 项目的文件夹，同意一次连里面的文件夹也算；里面要是有 git 项目，那个项目另外问；主目录、整个盘、放临时文件的文件夹，同意一次只算它自己。

<a id="take-it-out"></a>
**拆掉。**

```bash
ccx uninstall
ccx uninstall --apply
pipx uninstall relayo
```

第一行只列出会拆什么，第二行才从各个 AI 工具的设置里拿掉，所有项目的 MCP 接入也一起拿掉；第三行删掉程序本身。看到 `WARN`，说有个服务器还留在某个文件里，先再跑一次，再敲第三行；还不行，就关掉那个工具，在那个文件里手工删掉这个名字的条目。
（用 uv 装的，第三行换成 `uv tool uninstall relayo`；用 pip 装的，换成 `python -m pip uninstall relayo`；用虚拟环境装的，删掉那个文件夹。）
看到 `note:`，说的是某个项目的文件夹现在找不到，它的条目还留着。那个文件夹还会回来的话，等它回来再敲一次第二行，然后才敲第三行。
**你的记录会留下。** ccx 一样都不替你删；前两行输出的最后会列出它知道的、你电脑上还留着的东西，在哪、怎么删：

- `~/.ccx-hub`：每件活的记录（`ccx undo` 要用的备份也在里面）、共享记忆、放在那里的技能和 MCP 服务器清单、ccx 的设置。要留的先拿出来，再删这个文件夹，删了找不回来。（当初放在别处，或者里面还放了别的东西的，照命令打印的来。）`~/.ccx/config.toml` 只记着这个文件夹在哪。
- 各项目里的 `.ccx` 文件夹（笔记、交接），还有 ccx 为干活另建的项目副本和 `ccx/` 开头的分支，里面可能有你还没收下的改动。
- 设置的备份（名字里带 `.ccx-backup-`），和当初由 ccx 新建、现在已经清空的文件。
- 装过插件的，还有插件：`claude plugin remove relayo@relayo`，再 `claude plugin marketplace remove relayo`；Codex 的把 `claude` 换成 `codex`，也是这两条。

第 5 步加到另一家去的、你自己的 MCP 服务器，还和 ccx 加的时候一样的，也会一起拿掉。你后来改过的、旧版 ccx 加的会留着，`WARN` 那几行会点名（`claude mcp remove -s user 名字` 可以拿掉）。其中标着 `(codex)` 的是你自己原来的，别删。
旧版 ccx 建的技能链接也会留着，`WARN` 会点名；敲第三行之前先删掉，不然它们会指向不存在的地方。

## Windows 解压源码 ZIP 时中途报错

如果解压工具报 `scripts/eval/` 深处某个文件找不到，完整路径可能超过了该工具的限制。保留原来可信的 ZIP 和
解到一半的目录。在盘符下选一个**新建、空白、路径短**的目录，重新解压原包。ZIP 里的顶层文件夹名也占长度。
不用改系统设置。

在解压后能看到 `ccx.py` 的那一层打开 PowerShell。下面只读检查入口、程序包和
[#1444](https://github.com/SUPERD6/relayo/issues/1444) 中没能解出的深层文件。

```powershell
$files = @(
    'ccx.py'
    'ccx/__init__.py'
    'scripts/eval/round2_bc/cronlite/tasks/r2b-cronlite-4/hidden/tests/test_flapping_and_calendars.py'
)
Get-Item -LiteralPath $files -ErrorAction Stop | Select-Object -ExpandProperty Name
```

应该依次看到三个文件名，最后一个是 `test_flapping_and_calendars.py`。这只抽查当前版本的三个文件。
如果报缺文件，先核对所处目录和 ZIP 版本。只要解压工具还在报错，即使三个文件都在，也要等到解压完整
再运行安装向导。用 wheel 安装时不用做这项检查。

## 无凭据的 wheel 安装后验证

从源码检出运行 `python scripts/walkthrough.py --installed-wheel --allow-download`。
脚本用 `pip wheel` 构建 wheel，装到全新虚拟环境，再从仓库外的临时项目运行安装好的 `ccx` 入口：
setup 预览/应用、doctor、demo/UI 导出、README 第一次派活及查看收据。只用 `tests/fakes` 假 CLI、隔离的工具目录和
环境变量白名单，不传递凭据、不调用真实模型。构建或安装 wheel 失败就报失败，不回退源码。
日志和 `result.json` 保存在输出的临时目录。

只有显式传 `--allow-download` 才下载；离线可改传 `--wheelhouse <目录>`，其中准备好 setuptools>=77 和 wheel。
两个参数都不传就保持离线。不传 `--installed-wheel` 时，保留原来的 editable 安装 walkthrough。
CI 的 package job 在其操作系统矩阵上跑 wheel walkthrough，另有独立 Ubuntu job 每个 PR 用 Python 3.11 跑。
Linux 和 macOS 检查都用假 CLI，不是真实智能体；macOS 证据只有 CI。
这些是 **engineering check**，不能证明真实额度接力、省钱或提速。
`ccx setup` 开头与 README 一样只介绍三点：实验性额度接力、共享记忆/上下文、跨工具一本账；接线和可选 selftest 不变。

### Linux 和 macOS 上的新手走查（CI）

`python scripts/ci/walkthrough.py --allow-download`（或 `--wheelhouse <目录>`）从源码检出出发，用假 CLI 做新用户会做的事，
并给每一步计时：构建 wheel、装进干净 venv（不是 editable）、确认 PATH 上的 `claude`/`codex` 是 `tests/fakes` 里
可执行的假 CLI、在全新 HOME 下跑 `ccx setup`（先预览，再无终端的默认路径）、`ccx doctor`，然后在一个小 git 仓库里跑
**README 自己写的第一条 `ccx run ... --check`**（从 README.md 读出来），最后检查回执（`run.json`，check 通过）和账本行都在。
workflow `.github/workflows/walkthrough.yml` 在 ubuntu 和 macOS、Python 3.11 和 3.13 上跑它：手动触发、推送到 main、每周一次、
以及改到 setup、sync、doctor、`pyproject.toml`、README、走查脚本、假 CLI 或该 workflow 本身的 PR；每步分钟数写进 job summary。
已知因产品问题失败的步骤会标成「Known issue」并带 issue 号，不会悄悄跳过。

它**不证明**真实 `claude`/`codex` 的登录、额度或模型行为，也不证明从 GitHub 安装插件，也不管 Windows（tests job 覆盖 Windows）；
人工走查仍是 [#555](https://github.com/SUPERD6/relayo/issues/555)。它是对上面 `scripts/walkthrough.py` 的补充，不是替代。

## 安装

需要 Python 3.11+（只用标准库），并且 `codex` 和 `claude` 两个 CLI 都已登录；`dsh`（DeepSeek Harness）可选；`gemini` 可选，且只能当子智能体（适配器按它的文档写的，没真跑过）。

**不克隆仓库**（技能和配置都打在包里）：

```bash
pipx install relayo
ccx setup        # 向导：只问一个问题（推荐设置）；--advanced 逐步询问
ccx run --to codex --mode read "Summarise README.md in three lines for a new user: what this project does, how to install it, and the first command to try"
```

想用还没发布的最新代码，可以运行：`pipx install git+https://github.com/SUPERD6/relayo`。

最后一行是第一次派活（和 README、`ccx setup` 给的是同一条）。请在带 `README.md` 的项目文件夹里运行（用 README 里带 `--check` 的版本时还要是 git 仓库）；空文件夹里它没有可读的文件。不用向导、一步步来：`ccx init --hub <你的个人hub路径>`、
`ccx sync`、`ccx sync --apply`、`ccx doctor`。hub 是你自己的一个文件夹，放共享记忆、技能和每次运行的记录。
本机已经有 hub 时，`ccx init --hub` 换一个文件夹会停下并显示正在用的 hub，确实要换就加 `--force`（旧 hub 里的文件原样留着）。
`--snapshot` / `--external-sync` 要改掉内容不同的 `layout.toml` 时也一样。

没有 pipx？给它单独建一个虚拟环境一样能装：

```bash
python3 -m venv ~/.relayo
~/.relayo/bin/python -m pip install relayo
```

```powershell
python -m venv "$env:USERPROFILE\.relayo"; & "$env:USERPROFILE\.relayo\Scripts\python.exe" -m pip install relayo
```

然后从这个环境的 `bin`（Windows 上是 `Scripts`）文件夹运行 `ccx`，或者只把 `ccx` 一个文件链接到 PATH 里的某个文件夹
（把整个文件夹加进 PATH，会让它的 `python`、`pip` 排到前面）。

**从插件市场装**（仓库本身就是一个插件市场，名字 `relayo`）：

```bash
claude plugin install relayo --marketplace SUPERD6/relayo#v0.8.2     # Claude Code 2.1.275+，一步装好
# 旧版 Claude Code：claude plugin marketplace add SUPERD6/relayo#v0.8.2
# 再：claude plugin install relayo@relayo
codex plugin marketplace add SUPERD6/relayo@v0.8.2   # Codex 0.164
codex plugin add relayo@relayo
```

`#v0.8.2` / `@v0.8.2` 把市场固定在那个发布的 git tag 上，插件就停在你装的那份代码，不再跟着默认分支走
（[#686](https://github.com/SUPERD6/relayo/issues/686)）；换成你要的版本的 tag。去掉它就跟默认分支（包括未发布的提交）。
`ccx setup --advanced` 会自动填上已安装 ccx 的 tag。

<a id="from-relayline"></a>
**以前装的是 relayline？** 项目改名前叫 `relayline`（[#1384](https://github.com/SUPERD6/relayo/issues/1384)）。`ccx`
命令、你的 hub、设置和所有记录都不变，也不用马上处理。
要换的时候先换 ccx 本体，再换插件：0.8.2 及更早的 ccx 不认得新名字的插件，会在插件自带的 hook 之外再加一份自己的。

**怎么看有没有：** `pipx list` 或 `uv tool list` 里有 `relayline`。用 pip 装的，要用当时装它的那个 Python（常在 `~/.relayline` 里）跑
`python -m pip show relayline`。比 0.8.2 新的 ccx，`ccx doctor` 也会提醒。`ccx --version` 有回应不能说明有：Claude Code 里的插件、
已经装好的 `relayo` 也会让它有回应。找到了，就照下面对得上的那一条做，代替第 1 到第 5 步，再接第 6 步；没找到，回到第 1 步。

- **用 pipx 装的 ccx，按这个先后：** `pipx uninstall relayline`、`pipx install --force relayo`、`ccx sync`（先列出要改什么，见第 4 步；
  AI 来做的，把清单给本人看，等点头）、`ccx sync --apply`，再到 Codex
  里重新信任一次 hook（`/hooks`）。后两步不能省：ccx 写的 hook 和技能链接指向旧包的文件夹，pipx 会把它删掉。`--force`
  是给已经先装了 `relayo` 的人的：`ccx` 命令会跟着 `relayline` 一起没，普通安装找不回来。你自己从 `ccx doctor --codex-rule`
  或 `mcp_handoff.py config`（[MCP 派活](mcp-jobs.zh.md)）贴到别处的内容也写着那个文件夹，要重新打印一次；
  接过 MCP 的项目里再跑一次 `ccx mcp add --apply`。用 uv 装的，把 `pipx` 换成 `uv tool`，别的一样。
- **用 pip 装的 ccx**（`~/.relayline` 这样的虚拟环境也算），用那个环境里的 Python：`python -m pip uninstall relayline`，
  再 `python -m pip install relayo`。环境的文件夹不动、叫什么名字都行，所以 hook 照常能用。两个包里是同一批文件，装了
  `relayo` 再卸 `relayline`，`ccx` 会跟着没了；已经这样了就 `python -m pip uninstall relayline relayo`，再
  `python -m pip install relayo`。
- **从克隆装的 ccx**，`git pull` 以后照常能用，当时用哪个名字装的都行；克隆的文件夹别挪，hook 和技能链接指向它。想让
  pipx 里也显示新名字，按这个先后：`pipx uninstall relayline`、再跑一次安装脚本、照上面跑 `ccx sync` 和 `ccx sync --apply`，
  再到 Codex 里重新信任一次 hook；接过 MCP 的项目里再跑一次 `ccx mcp add --apply`。
- **Claude Code 里的插件** 照常能用。没固定 tag 的还能照常更新（插件市场里留着旧名字那一条），更新后技能名变成
  `relayo:...`；固定了 tag 的停在那个 tag。要换过来：`claude plugin marketplace remove relayline`（会卸掉插件，并删掉它存的
  选项和数据），再跑上面的安装命令。
- **Codex 里的插件** 照常能用，但没固定 tag 的不能再更新：插件市场的名字变了，Codex 会拒绝。要换过来：
  `codex plugin remove relayline@relayline`、`codex plugin marketplace remove relayline`，再跑上面两条。

真跑过的：Claude Code 2.1.358、codex-cli 0.180.0，没登录，Linux，隔离家目录，用本地 git 仓库代替 GitHub，
pip 26.3，pipx 1.22.0，uv 0.11.32，2026-12-24。没跑过：Windows、macOS、登录后的会话。

下面是改名前的实测记录，所以命令里写的是 `relayline`。

**2026-11-28 实测（T2-3，[#543](https://github.com/SUPERD6/relayo/issues/543)）**：两条都从 GitHub 真装过，
在隔离的家目录里（临时 `HOME`/`USERPROFILE`、`CLAUDE_CONFIG_DIR`、`CODEX_HOME`；没登录、没用任何凭据、没碰你自己的配置），
Claude Code 2.1.316，codex-cli 0.164.0，Windows 11：

| 步骤 | 结果 |
|---|---|
| `claude plugin install relayline --marketplace SUPERD6/relayline --json` | 能用，非交互，不用登录也不用 `-y`：`relayline@relayline 0.8.0`，作用域 user，已启用。 |
| `codex plugin marketplace add SUPERD6/relayline` | 能用：加上市场（git 克隆本仓库），读的是同一个 `.claude-plugin/marketplace.json`。 |
| `codex plugin add relayline@relayline` | 能用：`installed, enabled`，版本 0.8.0，五个技能已在 Codex 的插件缓存里。 |
| 之后在 Codex / Claude Code 会话里真正*用*这些技能 | 需要登录，未运行。 |

- **固定 tag，2026-11-30 实测（[#686](https://github.com/SUPERD6/relayo/issues/686)）**，从 GitHub 在隔离家目录里真装，
  Claude Code 2.1.316、codex-cli 0.172.0（Codex 的参数也对照了 `--help`；Claude Code 的写法见其文档 "Plugin commands reference"）：
  - `claude plugin install relayline --marketplace "SUPERD6/relayline#v0.8.2" --json` 能用：`known_marketplaces.json`
    记下 `"ref": "v0.8.2"`，`installed_plugins.json` 的 `gitCommitSha` 是该 tag 指向的提交。`marketplace add`
    也接受 `owner/repo@ref`（文档所述，这次没跑）。
  - `codex plugin marketplace add SUPERD6/relayline@v0.8.2` 能用（长写法 `--ref v0.8.2`，见 `--help`）；
    `config.toml` 记下 `ref = "v0.8.2"`，之后 `codex plugin add relayline@relayline` 装的是 0.8.2。
  - tag 不存在时两边都干净地失败（退出码非零，什么也没加）。
  - **之前已有一个没带 tag 的 `relayline` 市场，会挡住带 tag 的 add**（两边都是；Codex：“already added from a
    different source; remove it before adding this source”；Claude Code：“its source doesn't match its
    extraKnownMarketplaces entry”）。要换成 tag：先 `claude plugin marketplace remove relayline` /
    `codex plugin marketplace remove relayline`，再带 tag 加一遍。
  - **`ccx setup` 会退回：** ccx 版本是普通发布号时按 `v<ccx 版本>` 固定安装；tag 不在 GitHub 上（版本还没发布），
    或已经有一个没固定的市场时，会明说（“not pinned to vX (原因)”）并改从默认分支装（或保留已有市场）。
    开发版、预发布、`.post` 或本地（`+local`）版本（`0.9.0.dev1`、`0.9.0rc1`、`0.8.2.post1`、`0.8.2+local`）从不固定，
    从源码检出运行的 ccx 也不固定（包目录旁有 `.git`：版本号是上一个发布号，代码却更新），setup 会说明原因。所以发布时要先把
    `v<版本>` tag 推到 GitHub（再发 PyPI），否则插件装出来是没固定的。带 tag 的添加被拒时，提示只陈述事实
    （“the pinned marketplace add was refused: <原文>”）：同一个 tag 重复添加不会被拒（Claude Code 和 Codex 都答
    “already added”，退出码 0，已实测），所以被拒说明那里已有别的来源。
  - **`./` 是什么行为：** 市场条目 `"source": "./"` 表示插件就是市场仓库本身。市场来自 git（本项目就是）时，Claude Code 把插件复制到
    `~/.claude/plugins/cache/relayline/relayline/<版本>/`（实测 `.../0.8.2`），`${CLAUDE_PLUGIN_ROOT}` 指向那里；版本先取
    `plugin.json` 里的（`plugin.json` 写了版本，用户就停在缓存副本上，直到它变）；更新或卸载后，旧版本目录 14 天后清理
    （Claude Code 文档 "Plugin loading reference"，2026-11-30 读；没等 14 天验证清理）。只有从本地路径加的市场才原地加载、不复制。
    Codex 复制到 `$CODEX_HOME/plugins/cache/relayline/relayline/<版本>/`（实测 `.../0.8.2`）。
  - **把固定的插件换到更新的 tag（2026-11-30 用 `v0.8.1` → `v0.8.2` 实测，Claude Code 2.1.316、codex-cli 0.172.0）：**
    `claude plugin update relayline` 回答 “already at the latest version (0.8.1)”，`codex plugin marketplace upgrade relayline`
    保持 `ref = "v0.8.1"`：更新停在固定的 tag 上。不先移除就加更新的 tag 会被拒（见上）。可行的做法：
    - Claude Code，2 条命令：`claude plugin marketplace remove relayline`（这一步同时卸载插件，并删掉它保存的选项和数据），
      再 `claude plugin install relayline --marketplace SUPERD6/relayline#v0.8.2`。之后 `claude plugin list` 显示 0.8.2、
      已启用，`ccx doctor` 的 `plugin version` 警告消失。
    - Codex，3 条命令：`codex plugin marketplace remove relayline`（插件在 `config.toml` 里仍是启用状态，但市场没了，
      所以在装回之前 `plugin add` 会失败），`codex plugin marketplace add SUPERD6/relayline@v0.8.2`，
      `codex plugin add relayline@relayline`。之后插件缓存里是 0.8.2，`config.toml` 写着 `ref = "v0.8.2"`。
    - Codex 的第一、二条命令之间，插件仍启用但市场记录没了；`ccx setup` 和 `ccx doctor` 里的 `plugin marketplace` 一行会指出，
      并打印补完的两条命令（Claude Code 没有这个中间状态：它的 remove 会连插件一起卸载，已实测）。只对来自 `SUPERD6/relayline`
      的市场给建议：名字恰好叫 `relayline`、实际来自 fork 或本地路径的市场不管；ref 不是发布 tag（比如分支）时不声称“update 不前进”。
      `ccx doctor` 只在本机 ccx 对应发布 tag 时才建议换到哪个 tag（dev、预发布、`.post`、本地版本、源码检出都不建议）。
    - 源码检出指 `ccx` 包上一级有 `.git`（目录，或 worktree 里的那个文件）；两个工具插件缓存里的副本不算，虽然 Codex 的缓存副本带着
      `.git`（已实测：Claude Code 的缓存副本没有，Codex 的有）。
    - 插件已启用时 `ccx setup --advanced` 什么都不改，但市场固定在别的 tag 上时会打印这些命令，跟默认分支时打印一条可选的
      “要不要固定”说明；`ccx doctor` 的 `plugin version` 警告对已固定的插件给同样的 remove + add 命令（没固定的仍建议
      `plugin update`）。ccx 不会替你移除任何东西。
- **`ccx setup` 能替你装插件吗？** 能，作为 `ccx setup --advanced` 里的一个可选步骤（[#592](https://github.com/SUPERD6/relayo/issues/592)）：
  `claude` / `codex` 在 PATH 上且插件还没启用时，先把上面的命令列出来，回答 yes 才运行（默认 no；会从 GitHub 下载，不需要登录）。
  只问一个问题的默认路径和 `--yes` 都不会做这一步；不在终端里时 `ccx setup` 只列出命令。命令失败时 setup 打印
  让你手动运行的命令，然后继续 `ccx sync` 接线，接线不依赖插件市场。参数已对照 `claude plugin install --help`
  （Claude Code 2.1.316）和 `codex plugin add --help` / `codex plugin marketplace add --help`（codex-cli 0.164.0）
  核对；测试用假 CLI，这次改动没有真跑安装。插件启用后 `ccx sync` 会让开（见下面“不重复接线”）。
- **Windows 上 `CODEX_HOME` 路径很深：** Codex 在 `<CODEX_HOME>/.tmp/marketplaces/.staging/...` 下克隆仓库，
  新克隆没有长路径支持。`CODEX_HOME` 很长时（我们在前缀约 200 个字符时遇到）`marketplace add` 克隆后报 `Filename too long`
  失败（仓库里最深的文件路径 96 个字符）。默认的 `%USERPROFILE%\.codex` 没问题（前缀约 85 个字符）。遇到这个错误就缩短
  `CODEX_HOME`，或运行 `git config --global core.longpaths true` 后重新 add。
- **Windows 上的 `.cmd` 垫片：** ccx 把 JSON 或自由文本当参数传给 CLI 时（`ccx sync` 注册 MCP、`ccx send`），不会交给 `.cmd` 垫片，
  因为 cmd.exe 会重新解释 `&`、`|`、`%` 和引号。标准 npm 布局（垫片旁有 `.exe`，或旁边有
  `node_modules/@anthropic-ai/claude-code/cli.js` / `@openai/codex/bin/codex.js`）会自动找到。非标准布局下命令会停下并报错、
  点名环境变量：把 `CCX_CLAUDE_BIN` / `CCX_CODEX_BIN` 设成原生可执行文件。
  `ccx run` 是主路径，所以放宽一些：只有 `.cmd` 垫片时照常运行，只有某个参数（比如 `-C` 的项目路径）含 `&`、`|`、`%`、`^`、`<`、`>` 或换行时才拒绝（垫片自己的路径也算），同样点名变量。命令行超过 7500 字符也拒绝（cmd.exe 约 8100 字符就停；这条路径上 ccx 会更早把较长的 `--settings` 写成文件），参数含 `!` 只在注册表里打开了 cmd 延迟展开时才拒绝。出路一样：把 `CCX_CLAUDE_BIN` / `CCX_CODEX_BIN` 设成原生可执行文件（`.exe`），不要设成 `.cmd` 垫片。被拒的运行按环境问题结束（`kind: env`），不会升到别的模型或别家 agent。
- `CODEX_HOME` 在系统临时目录下时，Codex 会打印一条关于 PATH 别名的无害警告。

- **Claude Code** 得到五个技能（名字是 `relayo:agent-delegate`、`relayo:task-routing`、`relayo:task-split`、
  `relayo:task-checkpoint`、`relayo:project-manager`）和 ccx 的两个 hook：开局的共享记忆增量、每轮的留言板/共享
  文档提示。hook 运行插件里自带的 ccx（`bin/ccx`，经 `sh` 运行；Windows 上就是 Claude Code 跑 hook 用的 Git Bash），所以要有 Python 3.11+，但不用另装。
  没 `ccx init` 之前它们什么都不输出。
- **Codex** 只得到五个技能。它的 hook 仍由 `ccx sync` 写（Codex 的插件 hook 要用户手动信任，这里不提供）。
- **DeepSeek Harness（`dsh`）** 目前没有插件市场或技能安装方式（看的是它的 README，2026-10-25）；`dsh` 在 PATH 上时，主导说明照旧由
  `ccx sync` 写。只在已安装的桌面应用里找到的 `dsh` 默认不接入；sync 只提一次，说明是可选的（把它加到 PATH 后再跑 `ccx sync`）。
- **ccx 本体仍要装**（`pipx install relayo`，再 `ccx init` 或 `ccx setup`），才能在
  终端或 Codex 里派活。插件已启用、但 ccx 没单独装时，`ccx doctor` 会提示。
- **两份副本、两个版本：** 插件跟的是仓库默认分支（除非你按上面的命令固定到某个 tag；`ccx setup` 在该 tag 存在时固定到自己的版本），`pipx install relayo` 装的是 PyPI 发布版，两者版本可能不同。
  hook 和 Claude Code 的 Bash 工具跑插件那份，终端和 Codex 跑 pipx 那份，两份写的是同一个 hub。两者版本不同时 `ccx doctor`
  会给出 `plugin version` 警告，两个方向都查（在终端里跑，读插件那份的版本；在 Claude Code 的 Bash 工具里跑，那就是插件那份，
  会对 PATH 上单独装的 ccx 执行 `ccx --version` 来比，找不到就如实说明）：请一起更新（`pipx upgrade relayo` 和 `claude plugin update relayo`；`claude plugin --help` 在 Claude Code 2.1.316 里列有 `update` 子命令）。
  这个检查只比版本号，看不到默认分支上版本号没变的未发布提交；固定到 tag 的插件没有这个缺口（[#686](https://github.com/SUPERD6/relayo/issues/686)，是 [#661](https://github.com/SUPERD6/relayo/issues/661) 的剩余部分）。
- **不会接两遍：** 插件启用的工具里，`ccx sync` 把 Claude 的 hook 和这五个技能交给插件，并删掉它以前写的那份
  （`settings.json` 里 ccx 的 hook、各工具 `skills/` 里的链接）；Codex 的 hook 块不动。hook 仍有两份时 `ccx doctor` 会警告。

**从克隆的仓库装**（要改代码，或者想让 `git pull` 直接升级接进 hub 的技能）：

```powershell
git clone https://github.com/SUPERD6/relayo
cd relayo
.\install.ps1 -Hub <你的个人hub路径>     # Windows；macOS/Linux（实验性，只在 CI 里跑过）：./install.sh <hub路径>
```

安装脚本会：有 pipx 就 `pipx install --editable .`（之后直接用 `ccx`），没有就提示把 `bin\` 加进 PATH；然后 `ccx init`（只新建，不改已有文件；本机已经在用另一个 hub 时会停下并显示它，确实要换就加 `-Force`，macOS/Linux 是 `./install.sh <hub路径> --force`）和 `ccx doctor`（体检：CLI、登录、接线，不确定的写 Unknown；routing prior、tier policy、hub layout 这类 ccx 内部的行只在有问题时显示，`--verbose` 全部显示）。接着运行向导 `ccx setup`（每一步都说明、改东西前先问），或者一步步来：

```powershell
ccx sync            # 预演：列出将要做的改动，不改任何文件
ccx sync --apply    # 真改；被改的文件自动备份为 *.ccx-backup-YYYYMMDD
ccx selftest        # 每个已安装的智能体用最便宜的模型跑一个小任务：登录、解析、启动开销一次看清
```

之后在 Codex 里打开 `/hooks`，信任 "ccx: shared memory delta" 这个 hook（只需一次）。

已经有自己的共享配置（比如一个 AGENTS.md 两边都读、自己的同步脚本）？用 `ccx init --hub <路径> --snapshot AGENTS.md --external-sync "<你的同步命令>"` 接进去，ccx 不再改两边的说明文件，技能和 MCP 交给你的脚本。本机已经有另一个 hub，或 `layout.toml` 里是别的值时，它会停下说明，要替换就加 `--force`。

## 常用命令

```text
ccx run "任务" --from claude --files 3 --coupling cross --clarity goal   # 按打分自动选（推荐）
ccx run "任务" --model gpt-6.1-sol --effort high                       # 自己指定模型和强度
ccx run "任务" --tier T2                                               # 按固定分级
ccx run "任务" --check "pytest -q" --review on                        # ccx 自己重跑验收；另一家的模型独立审查改动
     [--mode read] [--check CMD] [--review auto|on|off] [--reviewer 哪家[:型号[:强度]]] [--worktree] [--task <id> --step <n>] [--minutes 60] [--no-fallback] [--force] [--no-ab]
ccx verify <run_id> --ok 1|0 [--note "说明"]  # 主导验收结论：校准选模型/拆分，并关掉 checkpoint 这一步
ccx resume <run_id> "追问"          # 在同一个子会话里继续；中断后也用它接着做
ccx stop <run_id>                   # 连同子任务一起停；停整批队列用 ccx q ls --long 中的 runner.run_id
ccx stop --all                      # 暂停这个 hub 的派活并停止正在跑的委派和队列（实验性）
ccx stop --lift                     # 本人在终端确认解除，也可加 --yes
                                    # （验收或审查期间：不再启动后续步骤，这一步结束后收尾）
ccx task status | resume <任务>     # 长任务：一条命令接着做中断的那一步（额度用完时自动换另一边）
ccx handoff --by claude --to codex "做完了什么/定了什么/接下来做什么" [--next "任务5" ...]   # 换主导接力；字多用 --file 文件
ccx lead                                     # 主会话每一轮要重读多少 token、花多少钱
ccx lead --breakdown | --cache | --suggest   # 每轮重读的东西逐项拆开 / 缓存断在哪 / 主导自己该用哪档
ccx sum -- python -m pytest -q               # 跑命令，只给主导看要紧的（测试只看失败），完整输出留在 .ccx/sum/
ccx fresh [--launch]                         # 长对话交给同一工具的新对话：从这段对话的文件生成交接
ccx propose --lead claude:opus:high --minutes 30 "…"  # 提议派活前：估算、一句话怎么说、记一笔（--no ID、--stats）
ccx trial start | stop | report              # 一周正式对比：一半可派的活主导自己做，一半派出去，同样口径量
ccx trial tag --arm native --session ID      # 把用了 Claude Code 自带子智能体 / workflow 的对话记为第三组
ccx agents                                   # 每家命令行：厂商、能做什么、测过的版本、官方还是社区
ccx way "任务" --risk low|visible|critical   # 按风险选合作方式：一家做 / 规划+实现+验收 / 两版比较（--yes）
                                             # visible 已测不推荐（花费约 39 倍，只测过说明清楚的中等任务）；改用 ccx run --review on
ccx way --stats [--include-evals]           # 每类活每家（分档位）的一次做对率和返工率，默认不算评测
                                             # 另有 first_right_strict（不算开头那次运行自己失败、被卡住、`ok` 为假或验收没过的，
                                             # 也不算同一次运行里更早某次尝试 `ok` 为假或验收没过的，原因不属于额度、登录、环境、
                                             # 超时这几类）和 first_right_dropped
                                             # （因此少算了几条）；first_right 和其他数字不变
ccx discuss "问题" [--dry-run]              # 2-3 家不同厂商讨论选错代价高的决定：出方案、挑错、裁判
ccx verify <run_id> --ok 0 --reason wrong     # 你的判断（没人判断的，12 小时后按证据自动记“大概率对/错”）
ccx verify --sample 5                        # 抽查本周 5 个自动判定：看改动，回答对 / 错
ccx verify --list                            # JSON：近 7 天已结束、还没有判定的运行（只读）
ccx verify --list --days 30 --project my-repo --state done  # 过滤待判运行；--days 0 = 全部历史
ccx handoff --from-transcript codex --to claude   # 原主导写不了（额度用完）：从它的会话文件生成交接
                                                  # （先用代码提取；格式认不出时交给自动选出的子智能体整理，--no-model 不用模型）
ccx undo <run_id> [--apply] [--wrong]   # 撤回某次可写运行改动的文件（新建的挪到一边）；--wrong 同时记成做错
ccx ask "问题"                       # 让另一个模型快速给个第二意见（只读、低强度）
                                    # [--model M [--effort E]] 指定型号，照 security.allowed_models 检查
                                    # [--no-fallback] 型号不可用或额度用完时直接报错，不换型号、不转别家
ccx archive                         # 预览待归档的子会话。默认在结果确定时自动归档。
                                    # sessions.archive = after_run | hours | off
ccx archive --apply                 # 执行归档，或重试归档失败的会话
                                    # Claude 的共享归档文件必须可读。文件缺失时，先把它放回提示中的路径再重试。
                                    # 复用和恢复时，按大小和首尾各 64 KB 的内容认归档文件。
                                    # 所以归档换了硬盘、复制过或从备份还原后，仍能恢复。较大的文件只有中间损坏时看不出来。
                                    # 被截断或换成别的文件会拒绝：留着它，把原件移回归档路径。
                                    # 旧版本留下的记录在下次清理前只有文件编号。这类记录如果只剩复制品，
                                    # 而且原来的路径没有文件，就把它复制回去，再运行 --restore。归档里的那份会留成 .bak 文件。
                                    # 原来的路径已有更新的对话时，不要用归档盖掉它。
                                    # 如果原路径又有文件，即使内容相同也暂停复用。要保留已有归档，
                                    # 先核对两份文件，把原路径的文件移到别处，再重试 --apply。
                                    # 新建归档时，如果归档目标已有不同内容，先把冲突文件移到别处。
                                    # Claude 归档和恢复通常直接移动原文件，不留额外备份。在 Linux 和 macOS 上，
                                    # 优先用禁止覆盖目标的重命名操作，其次用硬链接。两种方式都不可用时，
                                    # ccx 会停止并保留源文件。复制时先核对副本。移动完成后，ccx 还会检查文件是否能读。
ccx archive --restore <run>         # 部分恢复失败后，用同一运行编号重试，只恢复当时失败的会话，保留后来归档的会话。
                                    # 等待重试期间，启动清理会跳过这次请求涉及的所有会话，包括已经恢复的会话。
                                    # 其他运行即便共用了其中一个会话，也能继续重试无关的会话。
                                    # 续跑成功取回单个会话后，其他会话仍在归档中也不影响它之后按时归档。
                                    # 续跑时按工具和会话编号一起匹配，避免取回其他工具的同名会话。
                                    # Claude 会话文件冲突时保留两份。核对后把原路径的文件移到别处，再重试 --restore。
                                    # 如果用了硬链接、复制，或目标已有同内容文件，请检查原文件中后来追加的内容。
                                    # 原文件会保留为同目录下的 <id>.jsonl.*.bak。归档时在 projects 下，恢复时在
                                    # ccx-archive 下。命令会显示具体路径，后续归档和恢复会保留这份备份。
                                    # 备份或回退失败时，先核对提示中的路径，移开冲突文件，把原件放回源路径后再重试。
                                    # DSH 尝试归档后若 workspace.json 暂时缺失，共享该会话的运行都要等文件恢复。
                                    # 文件回来后，用 --apply 重试归档。恢复失败的那次运行用 --restore <run> 重试。
                                    # 从未用过桌面端的会话在缺少该文件时仍无需归档。
ccx batch plan.json                 # 互不依赖的任务并行；多个写任务自动分到不同 worktree（有未提交改动时共用项目目录：先提交）；
                                    # 不认 deps / depends_on（输出里 deps_ignored 会点名）：有先后关系用 ccx q add --plan
                                    # （队列不保留每个任务的 cwd / tier / model / effort / review，加进去时会警告；队列自己路由，审查按默认的 auto）
ccx q add "标题" --brief "..." [--dep q1] [--check CMD]   # 项目的待办队列；--plan plan.json 一次加整份计划
                                    # （{"tasks": ...} 或 task-split 的 {"pieces": ...}，认 depends_on、files）
ccx q add ... --request-id 编号      # 不确定上次 q add 成没成功？带同一个编号再发一次：已经排上的原样返回（失败或做完的也是，
                                    # 不会重跑），不会加两份；同一个编号换了内容、或计划文件改过，会拒绝
ccx q run [--gate] | resume | tree | done q3 --ok 1   # 就绪的块并行跑；多个写任务各开 worktree（仅限没有未提交改动时），依赖它们的块
                                    # 等你合并并 q done --ok 1；--gate（默认关）让所有下游都等你的结论（ccx verify 或 q done）；
                                    # 依赖失败的块标成 dep_blocked，不再一直卡着
                                    # 结果有 retry 时下次 q run 自动重试。手动接手前先等队列停止，
                                    # 再用 ccx q done ID --ok 0 停掉自动重试（也会把已有运行记为做错）。
                                    # 停掉后不能用 --retry 放回队列，手动完成后用 ccx q done ID --ok 1。
ccx q run --retry ID --force --reason "改了什么"  # 未手动停止且达上限后再试一次，也会绕过 routing.mode=off 和 self_first
ccx q ls [--long]                   # 一块一行：id、状态、智能体、秒数、$（worktree 里做完还没落地的块显示 `unmerged`，
                                    # 附 `next: read its changes, ccx verify RUN --ok 1, then ccx q accept qN`，先给结论
                                    # 再合并；已给结论的只附 `next: ccx q accept qN`；某次派发没做完却在
                                    # worktree 分支上留了改动的块，显示分支和接下来怎么办，`q run` 汇总把它列在
                                    # `unfinished`，不放进 `unmerged`）；--long 是完整 JSON
ccx q accept q1 q2 | --all-ready [--check CMD] [--dry-run]   # 把 worktree 里的块落地：按依赖顺序合并，每合并一块
                                    # 跑一次联合验收，失败就撤回这次合并；期间有人切走项目或提交了东西也撤回，
                                    # 检查通过也不算验收（见 features.zh.md「安全边界」）；没做完、no_changes 的块拒绝；没验证的块要
                                    # 点名才收，--all-ready 不收、只列出来；
                                    # 冲突的块停下；从不 push，没有 --into-protected（用户同意）不合进 main；
                                    # 你否决过的 run（verify --ok 0）拒绝；撤回失败或验收改动了已跟踪文件时整批停下；
                                    # 合 worktree 当前检出的分支，detached / 被切走时拒绝（见 features.zh.md「安全边界」）
ccx route --files 3 --coupling cross ... [--lead claude:opus:high --ctx-files 日志.txt]  # 只看推荐；加 --lead 还会比较自己做 vs 派出去
ccx plan size --minutes 240 --rung codex:gpt-6.1-sol:medium   # 大任务拆几块（task-split）
ccx show <run_id> [--full]          # 默认只显示压缩结果
ccx show <run_id> --wait [秒数]     # 等它（连同审查后的修改轮）跑完，默认 540 秒；跑完给出和 ccx run 一样的结果，
                                    # 没跑完返回 status=running，再调一次即可
ccx stats [--summary]               # 按 agent×级别统计；--summary 先给花费，再给带标签的节省估算、缓存占比
ccx report [--days 30] [--publish]  # 看板网页（离线单文件）；--publish 提交到你的私有用量仓库
ccx report --daily [日期] [--tz +08:00]  # 某一天（默认今天）真实使用的一页 Markdown：派活、做对/失败/未验证、花费、墙钟、额度事件、你标错的运行；只读，写到 <hub>/ccx/daily/日期.md
ccx report --daily [日期] --real-use   # 加上接力回执、改判次数和累计可比真实派活数（对照 20 次门槛，#541）
ccx report --daily [日期] --quota-events [--quota-workspace DIR] [--quota-split 日期]   # 加上额度事件一节（评测规则决定 3）：2026-11-19 起的事件、逐事件判定、汇总
ccx ui [--project 文件夹] [--no-open] [--export 文件]   # 本机实时页面（127.0.0.1，不调用模型；只写“建议记下的事”的同意/拒绝）
ccx demo [--no-open] [--keep] [--export 文件]       # 同一个页面，用临时目录里编好的数据：不用账号，离线可用
ccx config set ui.lang zh          # ccx ui 和 ccx 写进会话的提示用中文
ccx config set defaults.tradeoff 0.3   # 省钱↔快 的旋钮：save / balanced / fast，或 0..1
ccx config set routing.mode off       # 不派活：活都自己做；ccx ask / discuss / run --mode read（跨厂商审查）、mem、
                                      # board 照常；run / batch / q run / q resume / way 不带 --force 就拒绝（auto = 出厂）
ccx ab done <id> --ok 1             # 结束一次 A/B 抽样（抽样默认关）；账本行记下这次任务的规模信号
ccx run "任务" --to gemini --tier T2                       # 派给 Gemini CLI
ccx run "任务" --to deepseek      # 通过 Claude Code 用 DeepSeek flash（密钥放环境变量 DEEPSEEK_API_KEY），思考强度按难度选
ccx run "任务" --provider deepseek-codex   # 同一个模型经 Codex（用 -c 设 model provider，密钥从环境变量读）
ccx run "任务" --to dsh --tier T2          # DeepSeek 自己的智能体 DeepSeek Harness（无头模式）
ccx run "任务" --provider glm              # 较新的 API 经 Claude Code：kimi、glm、qwen、openrouter（要有密钥）
ccx run "任务" ... --bg             # 后台跑，马上返回 run_id；用 ccx show <run_id> --wait 等结果
ccx run "任务" ... --bg --wait 540  # 后台跑并在同一次调用里等：做完就打印最终结果；到时没做完就原样打印 --bg 的输出
                                  # （run_id 马上打到 stderr）。ccx resume ... --bg [--wait N] 同理
ccx say --to codex --now "消息"   # 发消息给正在运行的 Codex 桌面/交互会话（只有 Codex：Claude Code 的终端
                                  # 和桌面会话都没有接收外部消息的入口；Claude 子智能体用 ccx resume <run_id> 追问）
                                  # 也可以这样用：ccx send --list | --thread <id> "消息"，自己挑对话
                                  # say --now 进对话板、按对话板消息包装（当数据看；agent 写的受轮数上限约束）；
                                  # send 原样推送。Codex 桌面应用里 say --now 实验性（没验证）：推到桌面应用窗口用 send
ccx say --to codex|claude|deepseek|all "消息"   # 对话板：本项目开着的会话下一轮就能看到
ccx board [--thread T] / ccx reply <id> "消息"  # 看给我的新留言 / 回某一条（docs/board.zh.md）；字多用 --file 文件，say 也行
ccx peek codex|claude|deepseek        # 共享工作上下文：看另一家在本项目开着的会话最近在做什么
ccx run --context auto|on|off ...     # 派活时附上主导最近的工作（auto：只给可写任务）
ccx config set board.github owner/repo   # 可选：对话板同步到你自己的私人仓库（ccx board --sync）
ccx skills find pdf 表格             # 先在共享技能库里找，别重复写
ccx skills install [--replace] [--apply]   # 把仓库里的技能链接进 hub（默认先预演），以后 git pull 就是升级
ccx improve add <技能> "遇到的具体问题" --fix "怎么改"   # 不推荐：改进项走 GitHub issue
ccx mem add "一句话" --by claude     # 写入共享记忆
ccx mem delta --as codex            # 拿对方新增的条目（hook 会自动运行）
ccx mem compact                     # 把日志合并进快照
ccx mem search gradle 签名           # 最相关的排前面（BM25）；--all-words：只要每个词都有的
ccx mem add "..." --kind 坑          # 偏好|约束|事实|坑|事件；`ccx mem kinds --list` 看归类
ccx mem compact --by project        # 每个项目一小段场景块，写到 memory/scenes.md
ccx project init | status | compact | prune [--apply]   # 项目层（不推荐：`ccx ctx init`，用 `project init`；`ccx inbox`，直接把文件路径给会话）
ccx ctx add "…" | show              # 项目背景文件
ccx config set projects.roots "目录;目录" ; ccx projects scan   # 本机项目目录（只存在 hub，不进仓库）；
                                        # 填的可以是链接：按真实文件夹也找得到这个项目
ccx config set projects.exclude "目录;目录"   # 这些目录不扫（写绝对路径）；临时目录本来就跳过
ccx projects | projects show <名字>        # 列出项目 / 看一个：路径、简介、先读的规则、最近在做什么
ccx where "改一下那个桌宠"               # 一句话说的是哪个项目：只有一个明显的才直接给，否则列候选和理由
                                         # 关联工作树归到主仓库；同一远端的两份克隆仍是两个，标 `same_repo_as`；已删除的目录不再推荐
ccx run --project "桌宠" "简报"          # 派进那个项目（先读它的规则；有审批规则先原样列出，看过再加 --rules-ok）
                                         # 算总管派活：太小的活退回自己做，人写明了 --to 也一样（还写了 --model、--provider 或 T0 以上的 --tier 的除外）
                                         # --force 跳过「太小」这一关和别的选谁做的建议，自主档位照旧（L1 改文件前要 --approved，L0 只出方案）
ccx autonomy --project desk-pet         # 总管不用问能做多少：L0 / L1（默认）/ L2
ccx sync [--apply] [--only skills,memory,hooks,mcp]
ccx doctor
```

**硬盘与上下文防爆护栏（`#1500`）**：新会话开局时，未读交接展示最新 1 条外加最多 **5** 条较早未读的单行摘要（`HANDOFF_OLDER_MAX = 5`），超出条数只写省略计数并推进已读游标，避免下次开局再次刷屏。这些只报过数、没显示过，所以 `prune` 不动它们（回执除外：它说的内容在原交接的记录里也有）。`ccx project prune` 默认只读 **dry-run 预览**（`--cwd` 写在 `prune` 前后均可）；加 `--apply` 后：① 仅将超出 `--keep-handoffs`（默认 `50`，始终保留最新 1 条、所有未读交接，以及对方其实还没收到的：开局只报过数的、要了回执（用了 `--target-session`，或经 `--wake`、`handoff.auto_wake` 给能显示提示的工具留了唤醒提示）还没回的、回了 `blocked` 的、从没标成 `read` 的；`kept` 写原因、`handoff_id` 和在等谁，`kept_note` 写怎么放行。旧版本开局只报过数的，只有 `.ccx/handoff.receipts.json` 里还记着 `delivered` 才认得出）的已读旧交接移入 `.ccx/archives/handoffs/`；② 仅将超过 `--keep-reports-days`（默认 `30` 天）的 `.ccx/reports/` 旧文件移入 `.ccx/archives/reports/`；③ hub 的 `runs/` 仅做只读统计（`--keep-runs-days`，默认 `30` 天，不删除账本记录）；④ 仅对干净、已合入基线、未锁定、无活跃/启动中运行、无进行中 git 操作（如 rebase/merge）、无嵌套工作树的 `ccx/*`（或 detached）链接工作树执行不带 `--force` 的 `git worktree remove`（拒绝符号链接/Windows 联结越界，绝不静默删用户非 `ccx/` 分支或未合并改动）；里面有被 git 忽略的文件（例如 `.env`）的也留着，在 `ignored` 里列出名字，因为删掉就没有第二份了，只有工具能重新生成的（`node_modules`、`__pycache__`、里面没有别的东西的虚拟环境、带标记的缓存文件夹等）才跟着一起清。里面有让 git 别看的已跟踪文件（`assume-unchanged`、`skip-worktree`）的也留着，在 `hidden` 里列出名字。已经进了 git 的交接和报告照样归档，并列在 `tracked_by_git` 里：归档后 `git status` 会显示它们被删除。

**可控交接唤醒与回执状态（`#1499`）**：`ccx handoff` 在 `.ccx/handoff.receipts.json` 中严格区分四态：`delivered`（已投递）、`read`（已读）、`accepted`（明确接手）、`blocked`（受阻）；开局展示或只读查看最多只推进到 `read`，绝不算作 `accepted`，也不会将已接手/受阻回退为已读。自动唤醒**默认关闭**（可用 `ccx config set handoff.auto_wake true` 开启，默认 `false`，不启常驻后台服务），仅在显式传 `--wake [--target-session ID]` 或开启配置时，为目标客户端/会话写入按项目隔离的 `UserPromptSubmit` 下一轮唤醒提示（由目标会话下一轮钩子读取，按 `ccx/wake.py` 24 小时后过期，不会直接强推空闲窗口；未传 `--target-session` 时由同目录目标厂商下一个触发轮次的会话接收，同厂商自交接须指定不同 `--target-session` 防止唤醒自己；广播 `--to any` 或无 hook 能力的工具会保持可见待收状态，不静默丢弃）。传入 `--handoff-id ID` 可对同源同内容重投幂等防重，并对不同发送方/目标/正文/会话的冲突重投报错。接收方可用 `ccx handoff --ack ID --by AGENT --state read|accepted|blocked [--step ...] [--reason ...] [--write-receipt]` 回报状态，用 `ccx handoff --receipt-status [--handoff-id ID]` 只读查看；回执固定带 `transfer_lead: false`（不转移总主管权）、不覆盖 `.ccx/handoff.md`、绝不触发循环唤醒，且回执本身不可被再次 `--ack`。

`verify --list` 是经过工程检查的只读待判列表（`{"pending": [...]}`），按时间从新到旧排列。
它排除运行中、临时、已忽略、已有判定（包括自动判定）、内部和评测运行；`--include-evals` 可包含内部和评测运行，
但仍排除已忽略运行。`--days` 按运行时间戳过滤，默认 7 天，0 表示全部历史。窗口挡掉了符合条件的待判运行时，JSON 多出 `older`（几条）、`oldest`（最早日期）和一句 `note`；
没有被挡掉的就和以前完全一样。
`--project` 按项目目录名或路径精确匹配，`--state` 按结果状态匹配（如 `done`、`partial`、`blocked`、`failed`）。
这些过滤参数也可配 `--sample N`，其原有 `sample` JSON 和交互式 ok/wrong/skip 行为保持不变。
worktree 运行按 UI 相同的项目解析方式归到主仓库。按目录名选择时，会包含所有同名项目；需要区分时用完整项目路径。
Windows 下目录名和全路径比较都忽略大小写。工作路径为空或无效时不匹配。
`--list` 与运行 ID、`--ok` 或 `--dismiss` 同时给出会报错，避免判定被悄悄丢弃。
运行记录通过账本的重试读取函数加载。JSON 中的 `unreadable` 表示读不到的条数（全部可读时为 0），
大于 0 时另有提示。该计数覆盖所有扫描记录；无法读取的记录是否符合过滤条件为 Unknown。

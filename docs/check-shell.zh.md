# 验收命令的 shell

[English](check-shell.md) · 中文

Windows 的普通 `--check` 命令继续使用 `cmd.exe`，保留现有单引号与通配符兼容处理。
`&&` 本身在 cmd.exe 中有效，不会单独触发切换。不移除命令或选项，不改配置默认值和退出码约定。

命令含 shell 层的 `export`、前置 `NAME=value`，或 `$VAR`、`${VAR}`、`$(...)` 展开时，
使用 PATH 中的 Bash，或从 Git 安装目录找到 Git Bash。传给 Bash 的命令不经过 cmd.exe
引号和通配符改写，且不加载 profile/rc。单引号字面量、程序字符串里的 `export` 不触发切换。
PowerShell 的 `$env:NAME` 表达式、字面路径里的美元符不触发切换。
这只是语法识别，不是完整 shell 解析器；复杂脚本应写入文件并明确指定解释器。
`System32`、`SysWOW64`、`Sysnative` 和 `WindowsApps` 下的 WSL 启动器不当作 Git Bash。
查找 Git Bash 时也检查父目录，兼容 `mingw64/bin` 和标准 Scoop 目录。

需要 Bash 但找不到（包括查找后可执行文件消失）时，沿用 `check_broken`，给出原因和完整安装/改写办法，
其他操作系统错误保持原行为。
不会判为代码 `check_failed` 或触发升档。命令成功启动后出现测试失败，保持现有判定。
Linux/macOS 沿用原有 shell 路径。
选择 Bash 的命令含反斜杠路径时，检查结果新增 `shell_warning`，提醒使用正斜杠或谨慎引用
Windows 路径，因为 Bash 会解释转义符。

## 写了几行的验收命令

从上往下每一行都跑，直到有一行失败；这时验收就算没过，退出码是那一行的，后面的行不再跑。前一行换的文件夹、设的变量，后一行接着用。一条命令写了几行的
（循环、引号里换行、here-document、行尾是 `\`，cmd.exe 里行尾是 `^`）还是一条。POSIX shell 里这样的验收带 `set -e` 跑，所以循环或括号里的一行失败
也到此为止，`rm x; pytest` 里的 `rm x` 也一样。空行和注释跳过。允许失败的命令自己写明：`ruff check . || true`；在下一行再看 `$?` 就晚了。

下面这些不判，因为 shell 自己就不说：

- 循环、括号组、函数、`if` 里，或同一行后面还有 `;` 和别的命令时：`&&`、`||` 左边失败的（`pytest $t && echo ok`），和以 `!` 开头的命令
  （`! grep -q word $f`；写成 `if grep -q word $f; then exit 1; fi` 就算）；
- 后面接着 `&&`、`||`（`( ... ) || exit 1`：去掉 `|| exit 1` 就好），或当作 `if`、`while`、`until` 条件的括号组、循环、函数，里面除最后跑的那一条以外的命令；
- 管道里最后一段以外的程序（`pytest | tee log`）；`$( ... )` 是命令的一部分时里面失败的（`echo "$(pytest)"`）；单独的 `x=$( ... )` 算，
  Bash 里只看它的最后一条命令；
- 用 `&` 放到后台的程序；cmd.exe 里 `a & b` 两个都跑，只看 `b`，`for` 只看最后一轮；
- 自己结束验收的那一行（`exit 0`、`exec ...`）后面的行。

在意这些的，写成脚本文件。只有一行的命令和以前完全一样，所以写在一行里的循环还是只看最后一轮。全是空白的验收命令会被拒绝。

不能这样跑的，派活花钱之前就拒绝并说原因；到后面才遇到的（`ccx q accept --check`）记为 `check_broken`。POSIX shell 里，是 shell 自己读不完整的文字。
cmd.exe 能做的更少，还包括：引号或括号里换行（写成两行的 `python -c "..."`）、行尾是 `&&`、`|` 或空格加 `\`、`&` 后面的 `rem`、用到前面的行设过或改过的 `%名字%`（例如 `%ERRORLEVEL%`）：
cmd.exe 在第一行跑之前就把它们填好了（程序自己读到的是新值）。这样的步骤写进脚本文件，让验收命令去跑那个文件。ccx 只认得这几行自己 `set` 的名字：
批处理文件里设的 `%名字%`，在后面的行里还是旧值。

## 验收命令的程序找不到

`--check` 的第一个词是裸程序名（`node`、`ruff`）而且找不到时，验收根本没跑起来，失败说明不了代码好坏。
ccx 这时报 `check_broken`（“check program not found: node (not on PATH); fix the check or PATH, not the code”），
不记 `check_failed`，也不升档、不启动审查：多花钱变不出 PATH 里的程序。要改的是验收命令，或启动 ccx 的那个 shell 的
PATH（`ccx resume <run_id> --check "..."`）。

判断方式：跑之前先在验收的 PATH 上查第一个词（Windows 的 cmd.exe 另外查任务目录，除非设了
`NoDefaultCurrentDirectoryInExePath`，`[check] no_cwd_exe` 就是这么做的）。查不到、而且验收确实失败（退出码非 0）才标
broken；cmd.exe 的“不是内部或外部命令”退出码是 1、文字随系统语言变，所以那里靠“找不到这个词”作证据。POSIX sh 还要求退出码是 127。Windows 上走 Git Bash 的命令一律不判：Git Bash 会自己把 `usr/bin`（`sh`、`env` 等）加进 PATH，
Windows 的 PATH 查找看不到它们。

故意**不判**（仍是 `check_failed`；漏判比把真实的测试失败说成“跑不起来”代价小）：PATH 上找得到的程序测试失败
（任何退出码）；带路径的写法（`./tool`、`.\tool`、`C:\...`、`dir/tool`）；带引号的第一个词；PATH 里有不是绝对路径的项（`.`、`node_modules/.bin`、`C:sub`，POSIX 上还有空项），
因为 shell 会在任务目录里解析它，ccx 看不到；`NAME=value prog`；shell 自己的命令
（cmd.exe 的内部命令，见 `cmd /?`，如 `echo`、`dir`、`cd`、`set`、`if`、`for`、`call`、`type`、`rem`，连写如 `cd..`、`echo.` 也算；POSIX sh/bash 的内建命令和保留字，
如 `cd`、`export`、`exit`、`test`）；第一个词之后带 `|`、`||`、`&`、`;` 或换行的命令（`a && b` 只看 `a`）；
`python -m 缺的模块` 和缺脚本（`ModuleNotFoundError` 可能就是子 agent 的改动造成的）；程序只是命令后半段才找不到。

## 任务目录里的裸程序名（Windows，默认关）

cmd.exe 对不带目录的程序名（`git`、`ruff`）会先在当前目录找，验收的当前目录就是任务仓库或 worktree，之后才查 PATH。
所以仓库自带的 `git.bat` 会顶替真 `git` 运行。设 `[check] no_cwd_exe = true`（`ccx config set check.no_cwd_exe true`）后，
ccx 给验收命令的环境（传给 cmd.exe 的那份，不是 ccx 自己的）加上 `NoDefaultCurrentDirectoryInExePath=1`，cmd.exe 就不再搜当前目录。
不信任的仓库请打开。实验性：只有工程检查，没有实测效果。

这个变量会被验收命令下面的**整棵子进程树**继承，不只是第一个程序：验收里任何按裸名字启动程序的地方（`subprocess.run([...])`、
`shell=True`、批处理文件）现在都只在 PATH 上找。独立审查实测：变量设成任何值都生效，`=0` 也一样，所以下游没法再把它关掉。
代价，也就是打开后会坏的写法：

- 按裸名字调仓库根目录里的脚本或程序：`gradlew build`、`mvnw test`、`make html`（Sphinx 的 `make.bat`）、`build.bat`、`test.cmd`；
  要写成 `.\gradlew build` 等；
- `cd sub && tool`：第一个词是 `cd`，下面说的提示不会出现；
- 测试代码里按裸名字启动仓库根目录里的程序；
- npm script 按裸名字调包根目录里的 `.cmd`（`node_modules/.bin` 在 PATH 上，那里的程序不受影响）。

这样的验收失败、而且第一个词是目录里的文件、PATH 上又没有时，ccx 会在验收的 stderr 里加一行说明，文件名按磁盘上的实际大小写
显示（`.\MyTool.bat`），PATHEXT 取自传给验收的环境。只解释这一种情况：第一个词是内建命令、或是在进程树更深处启动的程序，都没有提示。
多数验收（`pytest`、`npm test`）本来就要执行仓库代码，所以开关主要对 `git diff --check`、`ruff check` 这类有意义。Linux、macOS 和
Bash 路径（`export ...` 类验收，用绝对路径找 bash）不变。

默认关，原因：README 和 `docs/` 里没有任何一句保证过验收不受仓库里同名程序影响，而上面的代价是实在的、没测过（见 [DECISIONS](DECISIONS.md)）。

**新出现的文件另算（默认开，[#774](https://github.com/SUPERD6/relayline/issues/774)）。** 运行期间新出现、又和 PATH 上某个程序同名的
程序文件，验收不会找到它：这次验收按 `no_cwd_exe` 的方式跑，收据里列出这个文件（`programs_passed_over`）。验收本来就要跑这个
新文件的（PATH 上有 `make`、又新建了 `make.bat`），要写成 `.\make`。项目原来就有的脚本（`gradlew build`）照旧。
`ccx config set check.skip_new_programs false` 退回只标注。管得到和管不到的见[威胁模型](threat-model.zh.md)。

证据等级：使用隔离测试与假 agent CLI 的 **engineering check**；真实 agent 评测：**not run**。

**Windows 上 Claude 的 write 子 agent（#834）。** `--check` 由 cmd.exe 运行，路径写反斜杠；子 agent 的 Git Bash 只能写正斜杠，而
Claude Code 用整条命令的原文去对 `Bash(<check>)` 放行规则。当 check 里每个反斜杠都在普通文件路径里（`.venv\Scripts\python.exe`），
ccx 会多放行同一条命令的正斜杠写法，并把这个写法给子 agent 看；含引号、转义、UNC 路径、通配符或运算符时按原样处理、不加规则。
没有对着真实 Claude 跑过；规则匹配只对照了官方文档（Claude Code 2.1.316）。

**复合 check 与 Claude 的 write 子 agent（#852）。** 含 `&&`、`||`、`;` 或管道的 `--check` 会被拆成子命令逐个匹配；ccx 不会为各部分单独加规则，只有整条文本的
一条 `Bash(<check>)` 规则（Windows 上也不加正斜杠写法）。带引号路径的单条 check 不会被拆分，同样只有整串那一条规则，
不会多加正斜杠规则。Claude Code 权限文档
（Claude Code 2.1.316，2026-12-02 读取）写明：它按 `&&`、`||`、`;`、`|`、`|&`、`&` 和换行把复合命令拆开，每一部分都被放行，
命令才不会弹确认。所以 write 子 agent 自己跑这样的 check 时可能被拦住：只要某一部分不在它本来的放行范围
（`git`、`python`、`pytest`、`npm`、`node` 前缀）内，比如完整路径的 `python.exe` 或 `make`。ccx 事后仍会自己再跑一遍 check，
所以验收结论不依赖这一点。**未对着真实 Claude 核实**：整条文本的规则是否能匹配复合命令；各部分含引号、反斜杠或重定向时
怎么匹配。想让子 agent 能自测，就把多步写进脚本，`--check` 只传一条命令：`--check "python scripts/check.py"`。
记在 #852；在用真实 Claude 核对匹配方式之前不计划改代码。

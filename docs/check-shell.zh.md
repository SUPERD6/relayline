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

## 任务目录里的裸程序名（Windows，默认关）

cmd.exe 对不带目录的程序名（`git`、`ruff`）会先在当前目录找，验收的当前目录就是任务仓库或 worktree，之后才查 PATH。
所以仓库自带的 `git.bat` 会顶替真 `git` 运行。设 `[check] no_cwd_exe = true`（`ccx config set check.no_cwd_exe true`）后，
ccx 给验收命令的环境（传给 cmd.exe 的那份，不是 ccx 自己的）加上 `NoDefaultCurrentDirectoryInExePath=1`，cmd.exe 就不再搜当前目录。
不信任的仓库请打开。代价：靠仓库根目录里的程序、直接写裸名字（`mytool`、那里的 `mytool.bat`）的验收会失败，要写成 `.\mytool`。
这样的验收失败、而且第一个词是目录里的文件、PATH 上又没有时，ccx 会在验收的 stderr 里加一行说明。多数验收（`pytest`、`npm test`）
本来就要执行仓库代码，所以开关主要对 `git diff --check`、`ruff check` 这类有意义。Linux、macOS 和 Bash 路径（`export ...` 类验收，
用绝对路径找 bash）不变。默认关：文档里没有任何声称保证过这一点，而上面的代价是实在的（见 [DECISIONS](DECISIONS.md)）。

证据等级：使用隔离测试与假 agent CLI 的 **engineering check**；真实 agent 评测：**not run**。

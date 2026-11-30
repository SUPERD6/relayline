# 实验性简报检查

[English](brief-check.md)

`ccx run` 启动智能体前（包括 `--bg`）会做便宜的静态检查，提醒明确冲突：
只读模式却明确要求改文件或建 PR；用 `Read`、`Inspect`、`Open` 明确要求读取的本地
输入不存在；`--check` 或以 Run 开头的反引号内联命令使用明显不适合当前原生平台的语法。
也识别部分中文读取、改文件指令。不调用模型、网络或命令，不读取文件内容。

默认只在 stderr 警告，并在收据和保存的运行记录中新增 `brief_warnings` 数组，
`ccx show` 和后台启动收据也保留它。不改变路由、权限、判定和退出码，不移除已有命令或选项。
后台子进程保留诊断，但不重复打印父进程已给出的警告。
**阻止派活默认关闭**；加 `--strict-brief` 后，有警告就输出拒绝收据
（`delegated: false`）、退出 2，不启动智能体或后台进程；无警告则正常运行。
`--strict-brief` 本身没有配置键。下面的开关关闭时，这里写的警告、退出码和 `--strict-brief`
结果与它出现之前没有任何差别。

检查使用最终确定的模式、原始简报和目标 `--cwd`，先于项目、角色与共享上下文包装。
这是保守启发式，未识别的说法和命令属于 Unknown。要创建的输出路径不必已存在。
修改建议、否定指令、可选输入、URL、通配符、占位符、其他平台的绝对路径和工具私有路径
会跳过，也跳过围栏代码块和引用块（即使里面包含真实指令）。
输入路径遇全角标点截断；没有目录分隔符的名称只识别 `.py`、`.md`、`.json`、`.txt`
等常见扩展名，避免把 `os.path`、`3.11` 当作文件。`写一个报告文件` 和
`Write the report to out.md` 会触发只读模式冲突；只要文字报告或否定写入的要求不会。
显式 `bash`、`wsl`、`powershell`、`pwsh` 包装不推测内部兼容性；不推测已安装工具
或 shell 版本。Windows 检查走原生命令 shell，因此单独出现 `&&` 不算平台冲突。

更窄、需自己打开：`ccx run --preflight-files`（或配置 `run.preflight_files = true`；`--no-preflight-files`
单次跳过）。只有打开时才会计算额外规则，它们用自己的警告码 `missing_named_file`（不会出现在默认警告里）：
`Summarise`、`Review`、`Analyse`、`Explain`、`Describe`、`Audit`（及中文“总结、审查、分析、解释”）后点名的
输入，以及 `git diff [选项] -- 路径` 检查里的路径（`git diff --quiet -- README.md` 在文件不存在时也会通过）。
这类文件或 `missing_input` 点名的文件不存在时，`ccx run` 在启动任何智能体、`--bg` 分离之前停下：
退出码 2，`delegated: false` 收据写明是在简报还是 `--check` 里点名的，不写运行记录。`--dry-run` 同样会停。
同时给了 `--strict-brief` 时它先说话（用它自己的拒绝收据）。`ccx resume` 不做这个检查。

为避免误停正常的运行，额外规则会跳过：句中说明文件是新建或输出的（`create`、`write`、`generate`、
`not yet`、`output of`、`new`、`which you`、`will be`、新建、生成、创建等）；`Node.js` 这类产品名和首字母大写的
裸 `.js`/`.ts` 词；简报正文自己提到的 `--check` 路径；带 `cd` 前缀的命令；`git log`、`git status`、`git show`
以及 `--` 前带版本的 `git diff`（已删除或改名的文件）；带引号路径、通配符、重定向、`test -f x` 和脚本。
由此产生已知漏判：简报换个说法点名的缺失文件（如 `look at a.md`）、脚本、在子目录里运行的检查查不到。
仍可能的误停：文件应由上一步产生、句中又没有“新建”类提示，且动词在名单里（如 `Review a.py`）。
默认关，保持实验性，真实简报上的误停率为 Unknown。

证据仅为假 CLI 工程检查；对真实简报的有效性与误报率为 **Unknown**。

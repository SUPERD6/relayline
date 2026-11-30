- Claude read mode now checks each Bash command on its shell-split arguments before it runs (#706): ccx adds a
  PreToolUse hook (`ccx/readguard.py`, exec form, `onFailure: "block"`) to the Claude sub-agents it starts in read
  mode. It refuses git's `--output` in any abbreviation or spelling (the four that split the leading `--` and got past
  the #672 deny included), `--ext-diff`, `--textconv`, `format-patch`, git's global `-c`/`--config-env`/`-p`,
  `GIT_*`/`PAGER` assignments, output redirection other than `/dev/null`, and anything it cannot split statically
  (`$` outside single quotes, backticks, here-documents, brace lists, `xargs`, unclosed quotes). Measured on Claude
  Code 2.1.316 (Windows, 2026-11-30): the four bypass spellings were refused and wrote nothing; `git diff`, `git log`,
  `git status` still ran. The #672 deny list stays as a backstop; write mode is unchanged. New switch
  `[claude_subagent] read_guard = true`; run.json records `read_guard` (off under `--bare` or `disableAllHooks`).
  Not covered: repo config that runs programs by itself (#682); not measured on Linux or macOS.

# Experimental brief checks

[中文](brief-check.zh.md)

Before `ccx run` starts an agent (including `--bg`), a cheap static check warns about
clear contradictions: read mode with an imperative to edit files or create a PR,
a missing local input explicitly requested with `Read`, `Inspect` or `Open`, and
obviously incompatible native-platform syntax in `--check` or `Run `-style inline
commands. Chinese input-reading and file-editing imperatives are also recognized.
No model, network request, command execution or file-content read is needed.

By default warnings go to stderr and an additive `brief_warnings` array in the
receipt and saved run record (`ccx show`), including the initial background receipt.
The detached child retains the diagnostic without printing the parent's warning again.
They do not change routing, permissions, verdicts or exit codes. No existing command
or option is removed. Blocking is **off by default**: opt in with `--strict-brief`.
With any warning, strict mode prints a refusal receipt (`delegated: false`), exits 2,
and starts neither an agent nor a background process. With no warning it runs normally.
There is no new configuration key for `--strict-brief`.

Narrower and opt-in: `ccx run --preflight-files` (or `run.preflight_files = true`; `--no-preflight-files` skips it
for one run) stops with exit 2 and a `delegated: false` receipt, before any agent starts and before `--bg` detaches,
only when a `missing_input` warning names a file that does not exist, and says where it was named (the brief or
`--check`). Besides `Read`/`Inspect`/`Open`, the verbs `Summarise`, `Review`, `Analyse`, `Explain`, `Describe` and
`Audit` (and Chinese `总结`, `审查`, `分析`, `解释`) name an input, and so does a git pathspec after `--` in a
`git diff/status/log/show` check (`git diff --quiet -- README.md` passes on a missing file). Not read, on purpose:
files after `Create`/`Write`, redirects, `test -f x`, scripts, quoted paths and globs; those are known misses.
Off by default: it stays experimental until real briefs show the false-stop rate (Unknown).

Checks use the resolved mode, the original brief and the target `--cwd`, before
project, role and shared-context text is attached. This is a conservative heuristic,
not a validator: unrecognized wording and commands are Unknown. Proposed output
paths need not exist. Advice about editing, negated instructions, optional inputs,
URLs, globs, placeholders, foreign absolute paths, tool-private paths, fenced code
and block quotes are skipped (including real instructions placed inside examples).
Input paths stop at full-width punctuation. Bare names without a directory separator
require a common file extension (such as `.py`, `.md`, `.json` or `.txt`); dotted API
names and version numbers are not treated as files. Report-file requests such as
`Write the report to out.md` or `写一个报告文件` conflict with read mode; prose-only
report requests and negated writing instructions do not.
Explicit `bash`, `wsl`, `powershell` or `pwsh` wrappers are not second-guessed;
installed utilities and shell versions are not inferred. Windows checks use the
native command shell, so `&&` alone is not a platform mismatch.

Evidence: engineering checks using fake CLIs only. Real-agent effectiveness and
false-positive rates on real briefs are **Unknown**.

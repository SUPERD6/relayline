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
`--strict-brief` itself has no configuration key. With the switch below off, none of the
warnings, exit codes or `--strict-brief` results described here differ from before it existed.

Narrower and opt-in: `ccx run --preflight-files` (or `run.preflight_files = true`; `--no-preflight-files` skips it
for one run). Only when it is on, extra rules are computed under their own warning code `missing_named_file`
(they never appear in the default warnings): the verbs `Summarise`, `Review`, `Analyse`, `Explain`, `Describe`
and `Audit` (and Chinese `总结`, `审查`, `分析`, `解释`) name an input, and so does a `git diff [options] -- PATH`
check (`git diff --quiet -- README.md` passes on a missing file). If such a file, or a `missing_input` one, does not
exist, `ccx run` stops before any agent starts and before `--bg` detaches: exit 2, a `delegated: false` receipt
saying where the file was named (the brief or `--check`), no run record. The same stop applies to `--dry-run`.
If `--strict-brief` is also given, it speaks first (its own refusal receipt). `ccx resume` does not run this check.

To avoid stopping a run that is fine, the extra rules skip: a clause that says the file is new or an output
(`create`, `write`, `generate`, `not yet`, `output of`, `new`, `which you`, `will be`, 新建, 生成, 创建 ...);
product names such as `Node.js` and capitalised bare `.js`/`.ts` words; a `--check` path the brief itself
mentions; any `cd` prefix; `git log`, `git status`, `git show`, and `git diff` with a revision before `--` (deleted
or renamed files); quoted paths, globs, redirects, `test -f x` and scripts. Known misses follow from that: a missing
file that the brief states in another way (for example `look at a.md`), scripts, and a check run in a subdirectory
are not caught. Known false stops that remain: a brief that wants a file to exist but says nothing of it being
new, with a verb in the list (`Review a.py` where a.py is to come from a previous step). Off by default; it stays
experimental until real briefs show the false-stop rate (Unknown).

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

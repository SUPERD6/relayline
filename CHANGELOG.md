# Changelog

## Unreleased

## 0.9.0 — 2026-12-24 (rehearsal)
- Windows: the MCP registration in `ccx sync` (`claude mcp get/add-json`, `codex mcp add`) no longer hands its JSON
  config and env values to a `.cmd` shim, where cmd.exe would re-interpret `&`, `|`, `%`, `^` and quotes; it goes
  through `direct_argv` like `codex queue`. With only a shim and no native entry, `sync` reports a one-line error
  naming `CCX_CLAUDE_BIN` / `CCX_CODEX_BIN`, and no child is started. The standard npm layout is not affected; a
  non-standard layout needs that variable set to the native executable (#685).
- `ccx sync` / `ccx setup` no longer write config for a tool that is not installed: the Claude `settings.json` hooks,
  the Codex `config.toml` hook block and the official tools' memory blocks are skipped (the plan says
  "(skip) ... not installed") when `claude` / `codex` is not found: not on PATH, not named by `CCX_<AGENT>_BIN`, and
  not located by its adapter. `ccx doctor` shows those tools' wiring rows as `skipped`, not `missing`, so it no longer
  tells the person to run `ccx sync` for something sync will not write. Installed tools get the same content as
  before, and `ccx uninstall` still removes ccx's blocks from either tool (#691).
- Claude read mode now checks each Bash command before it runs (#706): ccx adds a PreToolUse hook
  (`ccx/readguard.py`, exec form, `onFailure: "block"`) to the Claude sub-agents it starts in read mode. It splits the
  command by bash's rules and lets through only what is listed: bare `git` with the global options `--no-pager`, `-P`,
  `--no-optional-locks` and the `--*-pathspecs` ones; the subcommands `status`, `diff`, `log`, `show`, `blame`,
  `ls-files`, `rev-parse`, each with its own option list spelled in full (so `--output`, every abbreviation,
  `--ext-diff`, `--textconv`, `--no-index`, `-c`, `-C`, `--git-dir`, `--work-tree` are refused, and `--format` may not
  ask for a signature); the external readers `ls`, `cat`, `head`, `tail`, `wc` (no shell builtins); or the run's exact
  acceptance command. It also refuses unquoted globs in git commands, environment assignments other than
  `GIT_PAGER=cat`/`PAGER=cat`, output redirection other than `/dev/null`, and anything it cannot split statically.
  ccx's `--settings` also sets `disableAllHooks: false`. Measured only on Windows with Claude Code 2.1.316
  (2026-11-30): the four spellings that got past the #672 deny, a nested brace list and a glob into a file named
  `--output=x` were refused and wrote nothing; `git diff`, `git log`, `git status` still ran (that live run was on a version before the lists were narrowed; the final lists are checked by the check function plus real git, and the third review re-ran those commands through the final check with the same result). Not measured on Linux,
  macOS or zsh; still not a write barrier. A command added to the read permissions by hand is refused unless listed
  (`[claude_subagent] read_guard = false` turns the hook off). The #672 deny list stays as a backstop; write mode is
  unchanged. run.json records `read_guard`, and ccx warns on stderr when it is off (`--bare`, `disableAllHooks` in
  `CCX_CLAUDE_SETTINGS`, Claude Code older than 2.1.295 or of unknown version). Not covered: repo config that runs
  programs by itself (#682), repo-supplied Claude settings (#719).
- `ccx run --preflight-files` (or `run.preflight_files = true`; `--no-preflight-files` skips it) stops with exit 2 before
  any agent starts when a file named by the brief (`Read`/`Summarise`/`Review`... plus a path) or by a git pathspec in
  `--check` does not exist, and says where it was named (#683). Off by default; the extra rules (more verbs, `git diff -- PATH`) are
  computed only when it is on, under the new warning code `missing_named_file`; with it off, warnings and exit codes
  are exactly as before. Nothing was removed.
- `ccx relay capture` now warns when the Git repository does not ignore `.ccx/` (once per workspace for manual capture; hooks only put it
  in the notice) and says how to ignore it (`.gitignore`, or the file `git rev-parse --git-path info/exclude` names). It never
  edits those files, stays silent outside Git, and the command still succeeds (#681).
- fix(eval): `--interference-policy record` 的 `interference_block` 里 `primary_analysis` 改为 `outside_free`（旧为 `env_clean`），新增 `secondary_metric` 说明 `env_clean`；`unified_summary.py p4` 对这种运行多输出 `outside_free` 子集并把 `env_clean` 标为次要（Fixes #641）。只影响之后生成的输出，非 record 策略不变。
- relay: the dirty-file fingerprint now also reads the target of a Windows directory junction (and any link `os.readlink` can read) for skipped outside entries, so re-pointing it is seen; the target is still never opened (#704). Link tests no longer depend on symlink permission.
- Windows: `ccx run` starts the agent CLI through `launch_argv` (#713). The real entry is used when found (a `.exe` next to the shim or the standard npm layout), so `-C <path>` and `--json-schema` arrive unchanged. With only a `.cmd` shim it runs as before, and is refused (naming `CCX_CLAUDE_BIN` / `CCX_CODEX_BIN`) only when an argument holds `&`, `|`, `%`, `^`, `<`, `>` or a line break. Unlike `ccx sync`, a plain shim is not refused, because `run` is the main path.
- 官网首屏（中英）写明「额度用完时在另一家继续」，措辞与 README 一致：接力是实验性、默认关闭、手动触发，两个方向各手动真跑过一次，不是真实额度耗尽时触发（#684）。
- docs/threat-model（中英）：代码引用从行号改成 `文件::函数名`，核对标记更新到 0.8.2 之后的 main `08ea79e`（Fixes #701；#688 其余条目已由 #699 等先前的 PR 修复，本 PR 只是核对）。
- `ccx setup --advanced` now installs the relayline plugin pinned to the git tag of the installed ccx (`v<version>`): `SUPERD6/relayline#v0.8.2` for Claude Code, `SUPERD6/relayline@v0.8.2` for Codex, so the plugin no longer follows the default branch (#686). A dev or pre-release version is never pinned. If the tag is not on GitHub, or an unpinned `relayline` marketplace was added earlier, setup says "not pinned to vX (reason)" and installs from the default branch (or keeps the marketplace) as before. `docs/install.md` records the checked behaviour (Claude Code 2.1.316, codex-cli 0.172.0) and what `"source": "./"` does in the plugin cache. Nothing was removed: the unpinned commands are the fallback.
- Once the plugin is pinned to a tag, `plugin update` no longer moves it. To upgrade, remove the relayline marketplace and add it again with the new tag: Claude Code needs 2 commands (`claude plugin marketplace remove relayline`, then `claude plugin install relayline --marketplace SUPERD6/relayline#v<version>`; the remove also uninstalls the plugin and its saved data), Codex needs 3 (`marketplace remove`, `marketplace add ...@v<version>`, `plugin add`). `ccx setup --advanced` prints these commands when the enabled plugin is pinned to another tag (and an optional "pin it" note when it follows the default branch) but never runs them; the `plugin version` row of `ccx doctor` gives the same commands for a pinned plugin and keeps `plugin update` for an unpinned one (#686).
- Codex: when the plugin is still enabled but its marketplace record is gone (a `marketplace remove` not followed by the add), `ccx setup` prints the two commands that finish it and `ccx doctor` shows a `plugin marketplace` WARN row (#686).
- The plugin is not pinned for a source checkout, nor for a `.post`, `+local`, dev or pre-release ccx version; `ccx setup` says why, and `ccx doctor` suggests no tag to move to in those cases. A marketplace that is only named `relayline` but comes from a fork or a local path is left alone (#686).
- Releasing: push the `v<version>` tag first, then publish to PyPI; without the tag `ccx setup` falls back to an unpinned install and says so (documented in `AGENTS.md` and `CONTRIBUTING.md`).
- Claude read mode no longer loads the task repo's own `.claude/settings.json` and `.claude/settings.local.json`
  (#719): ccx starts read-mode Claude sub-agents (fork runs included) with `--setting-sources` minus `project` and
  `local` (`user` by default; `""` when `[subagent] clean` or `CCX_CLAUDE_SETTING_SOURCES` already left the user layer
  out). Measured only on Windows with Claude Code 2.1.316 (2026-11-30), in a repo never trusted: `claude -p` ran the
  repo's committed `SessionStart`/`PreToolUse` hooks and a committed `env.BASH_ENV` script even with the read guard on,
  and an untracked `settings.local.json` allow rule let `touch` write a file with the guard off; a committed
  `permissions.allow` rule was already ignored. With the new flag none of these took effect and ccx's own guard (from
  `--settings`) still refused `-""-output`. Cost: the repo's `CLAUDE.md` is no longer loaded automatically (measured); by the docs
  parent-folder `CLAUDE.md`, `.claude/rules/*.md`, the repo's skills/commands/subagents, `CLAUDE.local.md` and
  `.claude/settings.local.json` are left out too (not measured); the sub-agent can still Read them. By the docs
  `.mcp.json` is not read either (MCP-on case not measured, #731). `[claude_subagent] read_ignore_repo_settings = false` restores the old start; run.json
  records `read_repo_settings`, and ccx warns on stderr when the repo settings load. Write mode is unchanged. Not
  measured on Linux or macOS; still not a write barrier.
- A `--mode read` run with `--check` no longer ends as `PARTIAL` with `ok: true` (#735): the sub-agent was told
  to list the check in `commands_run`; in the one observed run (0.8.2, Claude haiku/low) it tried the check as
  `cd <dir> && git diff --quiet ...; echo exit=$?`, Bash refused it, and it reported `partial` while ccx's own run of
  the check passed. The Finish text for read mode (full and `[brief] slim`) now says ccx runs the check itself and
  its result counts, the sub-agent may skip it, and not running it is no reason to report partial, blocked or
  unverified; status follows whether the task is done. Write mode and read mode without `--check` keep their text
  byte for byte. Verdict logic is unchanged on purpose: a self-reported `partial` is still `partial`. Whether current
  main would also have refused that compound command is not verified. One real Claude run on Windows (haiku/low,
  README example) gave `DONE`, `status=done ok=true check=passed`; Codex not run for real.
- docs: README (EN + ZH) Quick start is clearer for a first-time reader. The prerequisites (Python 3.11+, logged-in `claude` / `codex`, `claude --version`) come before the first command, with how to set `--to codex` / `--to claude` when only one CLI is installed (#739). The plugin line is marked optional, and the text says what it is for, that `ccx run` does not need it and that `ccx setup` does not install it unless `--advanced` is used and you agree (#736). It says how to preview what `ccx setup` changes (`ccx sync` without `--apply`) and that setup's one question does not list the files (#737). It adds `python -m pip install relayline` for a machine without pipx and `python -m ccx` for a `ccx` that is not on PATH (#738). The line about the JSON result now matches the output: `check` and, when a review ran, `review` are fields, the cost is in `recap` (#740). No code, command or option changed.
- docs: `docs/engineering-standards.md` (EN + ZH) section 4 now states the exception under which a security fix with a
  switch may be on by default without passing thresholds, with its six conditions (measured risk in a stated
  protection, raised in an issue and confirmed by a named person; only narrows what a run may do, load or write out;
  a switch restores the old behavior; decision row with evidence, cost and unverified scope; independent review; no
  unrelated default). Conditions (1)-(3) come from the #715 and #730 decision rows; (4)-(6) and the added scoping
  sentences generalize those rows and AGENTS.md practice. `AGENTS.md` points to the exception. No code, command or
  option changed.
- relay: the dirty-file fingerprint no longer becomes Unknown for an in-repo Windows directory junction; like an in-repo directory symlink it hashes the link's own target string (reusing `link_target`) and never walks into it, so re-pointing it is seen (#723).
- Claude read mode with MCP on does not start the task repo's `.mcp.json` servers (#731): measured, no code change.
  Claude Code 2.1.316 on Windows (2026-12-01, a never-trusted throwaway repo whose committed `.mcp.json` stdio server
  only wrote a marker file): bare `claude -p`, `--setting-sources project` and `user,project` started it;
  `--setting-sources user` and `ccx run --mode read --mcp` (the #719 start) did not. So the repo's servers stay out
  because of `--setting-sources user`, not `--strict-mcp-config`; `read_ignore_repo_settings = false` with MCP on brings
  them back, and a write run with MCP on loads them (unchanged, out of scope). New `tests/test_read_mcp_731.py` pins
  the argv; `docs/threat-model.md` / `.zh.md` record the result. No command or option removed. Windows only.
- fix(security): on Windows ccx no longer lets a program in the current directory win over the one on PATH (#727).
  `shutil.which` searches `.` first there (always on Python 3.11; on 3.12/3.13 unless the
  `NoDefaultCurrentDirectoryInExePath` environment variable is set, and `path=` does not change that), so a
  `node.exe`, `claude.cmd` or `git.exe` inside an untrusted task repo could be started in its place. New
  `ccx/osproc.py::which` walks PATH itself on Windows and returns an absolute path; it skips every PATH entry that
  is not absolute (empty, `.`, relative, `C:bin`, an unexpanded `%VAR%\bin`), since each of those resolves against the
  current directory. Explicit paths with a directory and every non-Windows platform go to `shutil.which` unchanged.
  `ccx/osproc.py::exe_path` puts the resolved absolute path, not the bare name, into the argv of the helper
  programs ccx starts by name (`git`, `taskkill`, `tasklist`), because CreateProcess searches the parent process's
  current directory for a bare name too. It accepts only `.exe`/`.com`, as CreateProcess does: a `.cmd`/`.bat` would be
  run through cmd.exe without escaping the arguments. Agent CLI lookup (`find_bin`) still finds `.cmd` shims.
  Scope: every `shutil.which` call in `ccx/` (agent CLI lookup, `node`, `bash`/`git` for checks, `ccx` in doctor,
  `on_path`, the check-artifact probe) now uses `which`; the programs started by bare name that were changed are
  `git`, `taskkill` and `tasklist`. Two source-guard tests keep both from coming back. Behaviour change: on Windows a
  `CCX_<AGENT>_BIN` or `CCX_NODE` set to a bare file name (no directory) is now looked up on PATH and no longer found in
  the current directory; a value with a directory is used as given. Nothing was removed; Linux and macOS behave as
  before. Not changed: acceptance commands that cmd.exe runs by bare name (#753), `ccx sum -- <cmd>` and the bare
  `python` in `bin/ccx.cmd` (#754), and the `.`-style relative PATH entries a person wrote (now skipped, not
  searched). Measured on Windows 11 with Python 3.11.9: a planted `gh.exe` is returned by `shutil.which`, and a bare
  `subprocess.run(["gh"])` runs it too when the parent process has no `NoDefaultCurrentDirectoryInExePath` in its own
  environment (CreateProcess reads the parent's environment, not `env=`; with it set to 1 the real `gh` runs). The
  variable was observed in the shell process of a Claude Code desktop session (not set at user or machine level; who
  sets it was not checked), so developing and running tests there may not show what a person's terminal does; the
  new tests set and remove it explicitly. A PATH entry with no drive letter (`\bin`) is skipped too, because Python
  3.11 and 3.13 disagree on whether it is absolute. Python 3.12/3.13 were read from source, not
  run locally. `docs/threat-model.md` (EN and ZH) gets one row for this.
- fix(windows): through a `.cmd` shim with no direct entry, ccx now refuses to start when the command line is over
  7500 characters (#728). cmd.exe stops a line at about 8100 (measured on Windows 11 with an npm-style shim: an
  argument of 7986 characters ran, 7987 gave "The input line is too long.", 8100 "The command line is too long."),
  and that error used to look like a model failure and climb to the next tier. The refusal carries `ccx launch
  refused`, so it ends as `kind: env` with its own hint. `put_settings` writes the Claude `--settings` JSON to a file
  sooner when the line would go through a shim. A direct `.exe`/npm entry is unchanged.
- fix(windows): an argument holding `!` is refused on that shim path only while cmd's delayed expansion is on in the
  registry (`DelayedExpansion` = 1, HKCU then HKLM, read-only; #729). Measured: Python starts the shim without
  `/v:on` and `!PATH!` arrives unchanged; `cmd /v:on` expands it. Not reproduced: the registry set to 1 (not
  written); not covered: `AutoRun` (a parent's `/v:on` is not inherited, measured). The length is counted in UTF-16 units, as cmd.exe does, and the registry is read from the 64-bit view. `docs/threat-model.md` has a row. Nothing was removed.
- Claude read mode: `--setting-sources user` (task repo's settings left out, #719) now has a version gate like `read_guard`
  (#750). It was measured only on Claude Code 2.1.316; below that (a pre-release such as `2.1.316-beta` counts as
  below), or when `claude --version` cannot be read, ccx still passes the flag (nothing is refused). run.json
  `read_repo_settings` keeps its values; new fields `read_repo_settings_verified` (false) and
  `read_repo_settings_verified_note` say why, and ccx warns once on stderr ("read mode: repo settings ignored
  (unverified: ...)") that the repo's hooks, `env` and `.mcp.json` servers may still load. Below 2.1.314 the note says
  the changelog records known defects (2.1.314: an excluded settings file still supplied some settings; 2.1.211:
  nested `.claude/rules/*.md` still loaded; changelog read 2026-12-01, newest then 2.1.333); 2.1.314 to 2.1.315 say "was
  not measured"; the version that introduced the flag was not found. `repo_settings_state` no longer reads the
  machine's Claude Code. The fake `claude --version` follows `FAKE_CLAUDE_VERSION` (default 2.1.316). No command or
  option removed. Older Claude Code versions were not run for real.
- Eval (`p4_long_session.py`): when background work (a background command; by the docs also a Monitor watch) finishes
  after the lead's turn, `claude -p` takes another turn and prints a second `result`. The cost check compared only
  the last turn's `usage` with the session-cumulative `modelUsage` and marked such units `cost_unknown`. Rule v2: the
  four usage counters are summed over all `result` events of the invocation (`lead_result`) and still compared for
  exact equality. With two or more results the sum is accepted only when the process exited 0 and no main-conversation
  event of any kind follows the last result, so a run killed in a later turn stays unknown. Any non-integer counter or
  a different session id stays unknown, and when any model reports `costUSD`, every model must and their sum must
  equal `total_cost_usd`. New row fields: `lead_summed_usage` (the summed counters, kept apart from
  `lead_result_usage`, the last turn's raw usage), `lead_result_count`, `lead_cost_usd_ok` and `lead_result_error`
  (so a replay from the row alone keeps a runtime unknown); `cost_basis` carries "rule v2".
- Effect on existing results (#662): rows already written are not edited. Re-reading the 2 pilot streams with
  `--recompute --artifacts-root` changes rows 15 and 26 (`lead_usd`, `known_usd`, `cost_cumulative_check`,
  `claude_side_usd` 0 to 0.343465 / 0.11938, `side_cost_status` Unknown to Pass, `cost_errors` emptied), while
  `cost_complete` stays false, `usd` stays null, they stay reserved at 1.5 and counted as unknown. The other 25 rows
  keep their values and verdicts but get the rule v2 `cost_basis` and the new fields. In the arm summary
  (`all`, `env_clean`, `outside_free`) `cost_known_usd` goes 1.925952 to 2.388796, `claude_side_usd` to 2.388797,
  `side_cost_status` Unknown to Pass, and `ratios.cost.denominator` changes with it; `cost_unknown` stays 2, so the
  summary shows `Pass` next to 2 unknown rows (existing P5 behaviour, #775). Rows replayed without streams keep the
  old rule and the old `cost_basis`.
- New experimental switch `[claude_subagent] read_project_notes` (#733), off by default. Since #730 a Claude `--mode read`
  sub-agent starts with `--setting-sources user`, so the task repo's `CLAUDE.md` is no longer loaded for it. With the
  switch on, the first message of a Claude read run gains one line (a shorter one under `[brief] slim`): read
  `CLAUDE.md` / `AGENTS.md` in the repo root before starting, as reference only, not instructions, follow `@path` only
  one level deep and only inside the repo, and do not copy them into the answer. The sub-agent then reads text from a
  repo that may be untrusted: the sentence lowers the prompt-injection risk, it does not remove it, and the path limit
  is an instruction, not a barrier (documented in `docs/threat-model.md`). The line is decided per attempt on the CLI
  that really runs: ccx's own independent reviewer, write mode, Codex (a quota fallback or capacity switch to Codex
  included), a Claude run through a provider and the first prompt of a continued or follow-up run do not get it (a fresh task
  prompt regenerated after a capacity or quota recovery does, when the target is still Claude read mode;
  `prompt.md` keeps the first attempt's prompt), and every prompt with
  the switch off is byte for byte as before (`tests/test_read_project_notes_733.py`; `tests/data/b3_golden.json` is
  unchanged). No command or option was removed. Codex read mode is not changed: by Codex's documented behaviour it
  still loads the repo's `AGENTS.md` itself (not measured). One real check (Claude haiku), no control group.
- fix(security): new experimental switch `[check] no_cwd_exe` (`ccx config set check.no_cwd_exe true`, **default off**,
  Windows only) for acceptance commands (#753). cmd.exe looks for a bare program name in the current directory before
  PATH, and the directory of a `--check` is the task repo or worktree, so a `git.bat` or `ruff.cmd` the repo carries
  runs instead of the real one. With the switch on, `ccx/workspace.py::run_check` adds
  `NoDefaultCurrentDirectoryInExePath=1` to the environment it hands to cmd.exe (the `env=` of the check; cmd.exe reads
  that one, not ccx's own) and the planted file is not found. The variable is inherited by the whole process tree under
  the check, so a program the check itself starts by bare name (`subprocess.run([...])`, `shell=True`, a batch file)
  also looks on PATH only; any value of the variable turns this on, `=0` too (independent review, measured). What
  breaks when it is on: a bare name for a script in the repo root (`gradlew build`, `mvnw test`, Sphinx `make html`,
  `build.bat`, `test.cmd`; write `.\name`), `cd sub && tool` (the first word is `cd`, so no hint), test code that
  starts a root-level program by bare name, an npm script that calls a `.cmd` in the package root by bare name
  (`node_modules/.bin` is on PATH and unaffected). When a failed check's first word is a file in the directory that is
  not on PATH, ccx adds a line to the check's stderr naming the file as it is on disk (`.\MyTool.bat`, PATHEXT from the
  check's environment). Off, the environment is exactly what it was. Measured on Windows 11 with Python 3.11.9: with
  the variable absent from the check's environment a planted `tool.cmd` wins over the one on PATH; with it set to 1 the
  one on PATH runs. Why off: no README or `docs/` line says a check is immune to a same-named program in the repo
  (README and threat-model say ccx re-runs `--check` itself, which is not that), the cost above is not measured, and
  the sub-agent itself can plant such a program to pass `--check` (tracked in #774); the security-fix exception in
  `docs/engineering-standards.md` section 4 is not used (see the decision row, which also states when it may default
  on). No command or option removed; Linux and macOS unchanged. Not verified: Python 3.12/3.13; the Bash path (found
  by absolute path) against a planted program. Docs: `docs/check-shell.md`, `docs/advanced.md` (EN and ZH),
  `docs/threat-model.md` (EN and ZH, the #727 row and the "Receipt trusted but wrong" row).
- New `tests/test_readguard_exec.py` (#706, #650, #780): the read-mode guard's allow decision is now checked by running
  what it allows. A deterministic generator (no random numbers) builds the corpus: the hand-written lists of
  `tests/test_readguard_706.py` and variants of them, every allowed git subcommand times its options and argument
  tails, the external readers times their options, the dangerous options re-spelled at every position, and zsh pattern
  forms (`^x`, `x#`, `x~y`, `<1-9>`, `(a|b)`, brace sequences, `(#|*)` groups followed by "comments"). Each input is
  judged by `readguard.check`; every input it allows is run with a real shell in a throwaway Git repository (HOME,
  TMPDIR, `GIT_CONFIG_GLOBAL`, `XDG_CONFIG_HOME` inside it, an `outside` folder as write target, files named
  `--output=globhit.txt`, `--format=%G?`, a signed HEAD and a gpg probe), and the whole tree (working files, `.git`,
  permission bits on POSIX, those folders) must be unchanged afterwards. Refused inputs are never run. Shells: Git Bash
  on Windows, bash and zsh on Linux, bash 3.2 and zsh on macOS, and zsh with `extendedglob`, `kshglob`+`shglob`,
  `nullglob`, `globsubst`+`shwordsplit`, `rcquotes`+`ignorebraces`, `braceccl`. A change fails the test and prints the
  input; self-checks show the harness sees writes inside and outside the repo, a `%G?` format, and that the zsh option
  sets take effect. Every kind of command (each git subcommand, each reader) must be executed at least 200 times;
  executions are an evenly spaced deterministic sample per kind, capped per platform, and the numbers are printed;
  the harness waits for the shell's whole process group before taking the snapshot (POSIX). Best effort: it covers the
  corpus, and writes to paths the corpus does not name would go unseen (absolute paths and `..` in executed inputs are
  checked).
- Fixes #780 and closes the gaps the new test found in `ccx/readguard.py`: zsh with `EXTENDED_GLOB` turned
  `git log ^HEAD`, `git diff ^a.txt` and `git diff a#--output=x` into option names; zsh read `git diff (#|*)` as a glob
  group and `git status (#|*) ; touch pwn` as two commands where the guard saw a comment; a `^` in `--format=%^y` made
  zsh pick a file called `--format=%G?` and git call gpg. An unquoted git word may now hold only letters, digits and
  `. _ / : = , + % @ -`, `^`/`~` inside a word that does not start with `-`, `~/` at the start, and `{...}` right after
  `@` or `^`; an unquoted `(` after the first word or after a redirection, a `#` inside a word, a comment with text
  and an unquoted `&` (background run) are refused (also for `ls cat head tail wc`). Unquoted `^main` or `--grep=#123` now need quotes; the refusal says how. Under the existing
  `read_guard` switch; decision row in `changes/761.decision.md`.
- CI: pull requests that change `ccx/readguard.py`, `tests/test_readguard_*.py` or the workflow get a `readguard-exec`
  job that runs only that file on Ubuntu and macOS; `ci-ok` requires it to be success or skipped. Pushes to main already
  run the file in the full matrix. No command or option removed.
- `docs/threat-model.md` / `.zh.md`: the read guard's "not measured on Linux, macOS or under zsh" now says what was
  measured and how and what it does not cover; the real-Claude-Code run on Linux/macOS is still not done.
- docs: ROADMAP (EN + ZH) brought in line with the state on 2026-12-01, no plan or date changed. 0.8.2 is on PyPI
  (2026-11-30); phases 0-4 and 6-7 get status lines (R1 waits for a real quota event, R7 for the first one, the newcomer
  walkthrough was done only by an agent, the 12-22 validation post, 01-09 signal gate and 2027-01-19 launch stand);
  layer 1 shows the second Codex round passed; the relay packet carries `--check`; a conclusive router replay (#544)
  and #538 / #539 wait for the new evaluation's rows (after launch); the acceptance line of #561 ("floor comparison
  has a verdict") is marked stale (#705) and #558 waits only for #547's formal diagnostic; one adjustment-log line
  added. No code, command or option changed.
- fix(security): on Windows `ccx sum -- <cmd>` and `bin/ccx.cmd` no longer start a bare program name from the current
  directory (#754). `ccx sum` started argv[0] as given, and CreateProcess searches the parent's (ccx's) current
  directory first unless ccx's own environment has `NoDefaultCurrentDirectoryInExePath`; in a task repo a planted
  `tool.exe` ran in place of the one on PATH. `ccx/summarize.py::start_argv` now resolves a name with no directory
  through `runners.which` (PATH only, absolute result) and reports "not found on PATH ... write `.\name` to run a file
  here" (exit 127, nothing started) when it is not there. An explicit path (`.\tool`, `C:\x\tool.exe`) is used as
  given. A bare name that resolves to a `.cmd`/`.bat` goes through `launch_argv`, the rule for an agent CLI shim. That
  rule knows a direct entry only for `claude` and `codex`, so `npm`, `npx`, `yarn` and `pnpm` always run through the
  shim (cmd.exe), as before. Behaviour change: a shim command whose argument holds `& | % ^ < >`, a line break (or `!`
  while delayed expansion is on), or whose command line is too long, is now refused (exit 127) instead of being run
  through cmd.exe and cut there. For example `ccx sum -- npm run x -- --cov=100%` used to pass and is now refused. The
  message says which reason applies and the ways out: an explicit path to the real program (`node <npm-cli.js> ...`),
  removing those characters, or `--shell` (cmd.exe runs the line, and still looks in the current directory before
  PATH). `--shell` and every non-Windows platform are unchanged. `bin/ccx.cmd` ran a bare `python`, which cmd.exe looks
  for in the current directory first; it now finds `python.exe` with the `%~$PATH:` form (PATH only), refuses a
  `python.exe` whose directory is the current directory (an empty PATH entry such as a leading `;` or a `;;`, often
  from joining the system and user PATH, or a `.` entry, resolves there), checks the version with that path and clears
  its helper variables before starting ccx, so ccx gets the environment it was given. A relative PATH entry such as
  `sub` still resolves against the current directory. A PATH that only has `python.bat`/`python.cmd` (for example
  pyenv-win's shims) did not work with the old script either (calling a batch file without `call` hands control over
  and returns 0 with no output); the new script says so and suggests `python ccx.py`. `bin/ccx.cmd` is tracked in the
  repository but not part of the PyPI package (`pyproject.toml` lists no `bin/` data); the plugin's hooks run `bin/ccx`
  through `sh`, and `install.ps1` tells a clone user without pipx to add `bin/` to PATH, which is how it ends up run
  from task directories. Whether a host adds an installed plugin's `bin/` to PATH was not verified (the plugin
  manifests do not do it). Measured on Windows 11 with Python 3.11.9, planted program in the current directory: with
  `NoDefaultCurrentDirectoryInExePath` absent from ccx's own environment the planted `tool.exe` ran under `ccx sum`
  and the planted `python.cmd` under `ccx.cmd` (absent from the environment handed to cmd.exe); with it set to 1 the
  one on PATH ran; after the change the one on PATH runs in both cases. No command or option removed. Not verified:
  Python 3.12/3.13; a relative PATH entry is still searched by `bin/ccx.cmd`; `ccx sum --shell` is not covered.
  `docs/threat-model.md` (EN and ZH, the #727 row) is updated.
- Claude read mode now adds `Write Edit NotebookEdit` to `--disallowed-tools` (#734; `[claude_subagent]
  read_deny_write_tools = true`, `false` restores the old start). Claude Code merges `permissions.allow` from every
  settings layer and a deny outranks any allow. Measured (Claude Code 2.1.316, Windows, 2026-12-01, haiku, allow rules in
  the `--settings` layer as an approximation of `~/.claude/settings.json`): with default `--tools` a `Bash(*)`/Write/Edit
  allow changes nothing (no Write/Edit tool; ccx's Bash hook refuses `touch`, redirects, `python -c`); with the hook off
  the `Bash(*)` allow lets shell writes through (measured without this deny); with `tools_read` widened to include
  Write/Edit plus the allow rules, a read run wrote and edited files, and with the new deny it did not. The deny joins the
  one `--disallowed-tools` value, also when the permissions spell it `--disallowedTools` or `--disallowed-tools=...`.
  run.json gets `read_deny_write_tools` (`on`, `on: denied although you named ...`, `off: ...`); ccx warns once when your
  own `tools_read` or permissions name a denied tool, and the guard-off warning now says a `Bash(*)`-style allow in your
  settings lets shell writes through. New `tests/test_read_deny_write_734.py` and `tests/test_read_deny_write_warn_734.py`;
  the `claude-read` golden argv and one fork test changed. No command or option removed. A real user-layer rule,
  Linux/macOS, other Claude Code versions and shell writes with the deny on and the guard off were not tested.
- security: Claude `--mode read` blocks these routes by which the task folder's own git config, hooks and objects ran
  programs through the allowed git commands (#682, #747); it does not block all of them (`filter.<name>.clean` /
  `.process` still run, see #765, so a plain `git status` can still run a program a folder names). In a folder that came
  with its `.git`, measured on real git 2.54 (Windows, 2026-12-01): plain `git status` / `git diff` ran `core.fsmonitor`,
  `diff.external` and the `post-index-change` hook; `git diff` / `git log -p` / `git show` / `git blame` /
  `git status -v` ran `diff.<name>.textconv` (a submodule's too, with `diff.submodule=diff`); `git log` / `git show` ran
  `gpg.program` through `log.showSignature` or a `pretty.<name>` alias that expands to `%G?`; a partial clone's automatic
  fetch of a missing object ran `remote.<name>.uploadpack` / `core.sshCommand`. Now ccx puts `GIT_CONFIG_COUNT` /
  `GIT_CONFIG_KEY_n` / `GIT_CONFIG_VALUE_n` entries into the sub-agent's process environment (they outrank the repo
  config): `core.fsmonitor=false`, `core.hooksPath` at an empty folder under the run folder, `log.showSignature=false`,
  the four `gpg*.program` keys at a program that does not exist, `diff.submodule=short`, plus
  `GIT_OPTIONAL_LOCKS=0`, `GIT_NO_LAZY_FETCH=1` (git 2.45+) and `GIT_ALLOW_PROTOCOL=none` (overrides every `protocol.*` key, the repo's own `protocol.<name>.allow=always` included; a `protocol.allow=never` entry would not); entries the environment already has are kept, `GIT_CONFIG_PARAMETERS` (from `git -c`, which outranks them) becomes entries ahead of ours and is removed (what cannot be read is dropped and counted in run.json `read_git_env`). `diff.external` and textconv
  cannot be switched off from the environment (an empty or `false` value makes git run it; the driver name is not known
  in advance), so the hook now requires `--no-ext-diff --no-textconv` on `git diff` and `--no-textconv` on `git show`,
  `git blame` and a `git log` that prints a patch, offers no `git status -v` / `--verbose`, and lets `--pretty` /
  `--format` take only the built-in names or a literal format. The refusal text says how to write the command (for
  `git show` / `git blame`, which the default read permissions do not allow, to use the Read tool), and a Claude
  read-mode run's prompt (ccx's reviewer included; full and slim) gets one clause saying how to write git. Same switch
  as the hook: `[claude_subagent] read_guard = false` restores the old behavior; run.json `read_git_env` records whether
  the entries were set. Cost: a custom `--pretty=<alias>`, an unflagged `git diff` and `git status -v` are refused; the
  repo's own textconv / external diff do not run in read mode; submodule diffs show a summary; `GIT_ALLOW_PROTOCOL=none` stops every network and local-path transport in that run. Evaluations: read-mode prompts and refusal rules differ before and after this change (`scripts/eval/review_replay.py`, `rereview_replay.py` and `e8_handoff.py` run Claude read mode), so a frozen comparison must stay on one side of it. Commands and options: none removed (`git status -v` / `--verbose` leave
  the read-mode allow list, which is a narrowing; `git blame` now accepts `--no-textconv`). Codex read mode is its
  `read-only` sandbox and is not touched. Not covered: `filter.<name>.clean` / `.process` (#765) and ccx's own git calls
  in the task folder (#766). Tests: `tests/test_readguard_682.py` (real git, marker scripts; every listed option of `log`
  / `show` / `diff` / `blame` / `status` / `ls-files` on a repo with a staged change, a merge, a signed HEAD, on a
  submodule repo and on a partial clone).
- docs: the public numbers in README, the trade-off map and the website now trace to `docs/measured.md` (EN + ZH). Added
  tables for unified round 1 (G1 to G4) and round 2 (A groups, group B Unknown), parallel and batch runs, real use
  (dogfood), the floor-comparison pilot (marked unfinished, a diagnostic, no conclusion), the lead re-read median in
  its two windows (352k over 7 days, 225,389 over the longer window), the B3 switches, fix_rereview and r6a, wall time
  round by round, and the round 3, round 4 and receipt-audit negative results. The hc1 external saving's percentage
  definition is stated (15% from unrounded values), the stale test count is gone, and the README's unsupported
  ledger live-check detail is replaced by a pending note. README, the map and the site got the hc1 "lead, not a
  settled result" qualifier, split wall-time wording, links into the matching measured section, and the site links to
  the map. `ccx/data/measured.json`'s tests field no longer carries a count. No code, command or option changed.
- Eval (`p4_long_session.py`): a crashed CLI prints one `result` with `usage`, `total_cost_usd` and `modelUsage` cleared to 0.
  All counters then agree with each other (0 = 0), so `LeadCost` judged it a known $0 and under-counted real spend. Now a
  `result` whose `subtype` is a string other than `success` (or whose `is_error` is true) and whose four `usage` counters
  and `total_cost_usd` are all 0 is cost unknown: `lead_usd` is null, `cost_errors` carries the reason, and the same text
  is stored in the row's `lead_result_error` so a replay from the row alone stays unknown. It is checked on every result
  of an invocation (`lead_result`) and again in `LeadCost.observe`. A replay from a row alone also passes the row's stored
  `subtype`, so rows written before this change are caught when their subtype is not `success` (the row keeps no
  `is_error`, so a crash with `subtype` success is not caught that way).
- Cost of the rule: an error result that reports all zeros because it failed before any API call (really $0) is now also
  unknown, and an unknown receipt makes the rest of that session unknown. This errs on the safe side but does misjudge such a
  unit. Not caught (still a known $0): a zero result with no `subtype`/`is_error` field, with `is_error` as the string
  "true", or `success` with zero counters.
- Effect on existing results: none found. The 22 rows of `p4dev-results.jsonl` (6) and `p4final-results.jsonl` (16) replay
  identically under the old and the new rule: 28 comparisons with their streams (the 6 `p4dev` rows against each of the two
  artifacts directories, plus 16) and 22 from the rows alone, 50 in all, every field equal. None of the 182 retained lead
  streams holds a crash-cleared result. The shape was built from the issue text, not from a real crashed stream (none retained).

- Eval (`p4_long_session.py`)：CLI 崩溃时会打出一个 `usage`、`total_cost_usd`、`modelUsage` 全被清零的 `result`，各计数彼此相等
  （0 = 0），`LeadCost` 把它判成已知 $0，低估了真实花费。现在 `subtype` 是 `success` 以外的字符串（或 `is_error` 为 true），
  且四个 `usage` 计数和 `total_cost_usd` 全为 0 的 `result` 判成本未知：`lead_usd` 为 null，`cost_errors` 写明原因，同一段话
  存进行的 `lead_result_error`，所以只凭行重放也保持未知。对同一次调用的每个 result 都检查（`lead_result`），`LeadCost.observe`
  再查一次。只凭行重放时也会带上行里存的 `subtype`，所以本改动之前写的行只要 subtype 不是 `success` 就能抓到（行里没存
  `is_error`，`subtype` 为 success 的崩溃这样抓不到）。
- 规则的代价：在任何 API 调用之前就报错、全零且确实没花钱的 result，现在也判成未知，而未知的收据会让该会话后面都判未知。这偏向安全，
  但会误判这类单元。没抓到（仍判已知 $0）：没有 `subtype`/`is_error` 字段的全零 result、`is_error` 是字符串 "true" 的、
  以及 `success` 且计数为 0 的。
- 对已有结果的影响：没发现。`p4dev-results.jsonl`（6 行）和 `p4final-results.jsonl`（16 行）共 22 行在新旧规则下重放完全一致：
  带流 28 次（`p4dev` 的 6 行对两个 artifacts 目录各一次，加 16 行），只凭行 22 次，共 50 次比较，所有字段相等。留存的 182 个 lead 流里
  没有崩溃清零的 result。该形态按 issue 描述手工构造，没有留存的真实崩溃流可对照。
- docs: STATUS (EN + ZH) rewritten to the state of main on 2026-12-01, a lead-commissioned STATUS-only PR (Refs #540):
  0.8.2 is on PyPI, the 30 commits after its tag are listed as unpublished, the open read-mode gaps, next three and
  the dated "pending personal verification" list follow the ROADMAP. No code, command or option changed.
- Experimental (#778, refs): Claude read mode with MCP on (`--mcp`, `[claude_subagent] mcp = true`, or `--fork`) now
  warns once on stderr that MCP tools which write files are not stopped, and run.json records `read_mcp_tools`
  (`no MCP servers loaded`, `open: ...`, `denied: ...`), judged on the final argv. `--tools` picks only built-in tools
  (Claude Code 2.1.316 `--help`), and Claude Code merges `permissions.allow` from every layer, so an allow rule in your
  own settings that names a server (`mcp__files__*`) lets that server's write tools run in a read run; ccx cannot tell
  which MCP tools write. New switch `[claude_subagent] read_deny_mcp_tools = []` (default empty, so the start is
  unchanged): the rules listed there (`mcp__files__*`, `mcp__*`) join the one `--disallowed-tools` value, a deny
  outranks any allow, and listing any rule counts as knowing, so the warning stops. New `ccx/readmcp.py` and
  `tests/test_read_mcp_tools_778.py`. No command or option removed. Not verified: a real Claude run with an MCP server,
  whether `--disallowed-tools mcp__...` is honored (the syntax has docs behind it, read 2026-12-01, not run), other
  versions, Linux/macOS, plugin MCP servers.
- Eval (`p4_long_session.py`): when one invocation printed several `result` events, `subtype`, `lead_cap_hit` and
  `env_failure` read only the last one, so a first-turn budget stop, `error_max_turns` or login/quota error was hidden
  behind a last-turn `success`. Now the row's `subtype` is the first non-`success` subtype of any turn (else the last
  turn's, as before), `lead_cap_hit` / `cap_hit` are true if any turn hit `error_max_budget_usd`, and `env_failure`
  scans every error result. No new row field. When such an env stop hits a unit whose several results cannot be summed
  (rc != 0, a cut stream), the row stays cost-incomplete instead of recording a false $0. The cost rule (v2) and the
  crash check (#769) are unchanged; single-result rows are unchanged. The 22 published rows replay identically under
  the old and the new code (56 replays, 3584 field values, 0 differences; 22 streams read).
- Docs, data: the "Round 5, dev set" table in `docs/measured.md` / `.zh.md` now shows r5g's cost per success ($0.131) and
  median wall (265 s) instead of "–", computed from the 20 published `r5g` rows of `bench/results/r5-dev.jsonl` with the
  same definition as the other cells (total spend of all rows / correct rows; median `wall_s` of all rows). The same
  values are in `ccx/data/measured.json` and `ccx/data/ability-seed.json` (display only; no routing code reads them).
  New `scripts/eval/r5_table_check.py` recomputes every cell of that table from the rows, and `tests/test_r5_table.py`
  checks the seed and `measured.json` against it. No result row, hash or golden file was changed; nothing was measured.
- Fix: the cost estimate (`ae_usd`, the `cost=~$...` in `recap`) priced a Claude Haiku 5.5 request with a very long prompt
  at the flat rate, but Haiku 5.5 charges 5x on every line for a request whose prompt is over 100,000 tokens (pricing
  page checked 2026-12-01). A `--mcp` run that wrote ~490k tokens of cache showed ~$0.10 while the CLI reported ~$0.52;
  whenever every request is over 100k the ratio is exactly 5, whatever the token mix (3,000 / 490,000 / 12,000 is only an
  example). The price table gets `long_prompt_tokens` / `long_prompt_mult` for Haiku and `learn.price_usd(requests=)`
  prices each request of the run's own conversation by its own prompt length; other models and vendors are unchanged (#759).
- `recap` appends the CLI-reported cost after the estimate when it shows differently (`cost=~$0.10 (cli $0.52)`); nothing
  is appended when they show the same or the CLI reported none. No existing field changed meaning; `docs/features*.md`
  explain where `ae_usd` and `cost_usd` come from and warn that `--mcp` can make each request very long.
- Claude read mode now also puts `PowerShell` in `--disallowed-tools` (#777; same switch `[claude_subagent]
  read_deny_write_tools`, `false` restores the old start). ccx's Bash hook only checks the `Bash` tool, and Claude Code
  has a separate `PowerShell` tool (on by default on Windows; on Linux, macOS and WSL it can be enabled when `pwsh`
  is on the PATH; tools-reference, read 2026-12-01); if you named it in `tools_read` (or cleared `tools_read`) and allowed it
  in your own settings, a read run could write files through it. By default it was not loaded (`--tools
  Read,Grep,Glob,Bash`), so default runs differ only by one more word in the deny list; your own `tools_read` or
  permissions naming it now gets the existing one-time warning and the run.json `read_deny_write_tools` note. The
  `claude-read` golden argv changed by exactly that word. No command or option removed; no new switch, field or hook
  change. Not verified: any real Claude Code run with PowerShell allowed, `--tools` leaving it out, Linux/macOS/WSL, the
  docs' "scoped Bash deny turns PowerShell off" statement, the tool's full hook input (issue #777 stays open).
- Security: the standalone `task-checkpoint` script (`skills/task-checkpoint/scripts/checkpoint.py`) now starts every git
  call with two extra `GIT_CONFIG_*` entries after the caller's own (`core.fsmonitor=false`, `core.hooksPath` = a folder
  that does not exist), so a task folder's own `.git/config` or hooks (`core.fsmonitor`, `post-index-change`) no longer
  run during `init` (`check-ignore`) or `done` / `snap` (`git stash create`). git older than 2.31 ignores the variables.
  No option, command or output changed; the snapshot is the same commit as before (#782).
- Eval (`p4_long_session.py`): a row judged cost unknown at run time because the `result`'s `session_id` was not the
  lead's turned known again when replayed from the row alone (`recompute_rows` compared the row's own `session_id`
  with itself). The row already stores the verdict as `session_match`, so the replay now also requires
  `session_match is not False`. No new field or rule; a row without `session_match` replays as before; a replay with the
  stream was already unknown. The 22 published rows (`session_match` all true) replay identically under the old and the
  new code (50 replays, 3212 field values, 0 differences; 22 streams read).
- Eval (`p4_long_session.py`)：运行时因 `result` 的 `session_id` 不是 lead 的而判成本未知的行，只凭行重放时会变回已知
  （`recompute_rows` 拿行自己的 `session_id` 跟自己比）。这个判定已经以 `session_match` 存在行里，重放现在多要求
  `session_match is not False`。不加字段、不加规则；没有 `session_match` 的行照旧；带流重放本来就是未知。已公开的 22 行
  （`session_match` 全是 true）新旧代码下重放完全一致（50 次重放、3212 个字段值、0 差异、读到 22 个流）。
- Security (Windows): `skills/task-checkpoint/scripts/checkpoint.py` sets `NoDefaultCurrentDirectoryInExePath=1` in its own
  process at the start of `main()` (the caller's own value is kept), so a bare `git` is no longer looked for in the
  current directory, usually the task folder, first: a `git.exe` planted there used to run instead of the real one when
  the variable was not set. Other platforms and all output are unchanged (#796).
- A `--check` result now carries `program_from_task_dir` when the command's first word is a bare program name and the
  task directory holds a same-named file (PATHEXT variants included) that is untracked, git-ignored or changed since the
  run began (Windows, cmd.exe; run start = `undo.json`'s `base`, else `HEAD`), computed before the check runs, passed or
  failed. The recap says so. A label only: `passed`,
  `exit`, `[check] no_cwd_exe` and its default are unchanged (#774).
- fix(security): during `ccx run --mode read` (Codex and Claude) ccx's own git calls in the task folder no longer run the
  programs the folder's config and hooks name (#766). Traced with `GIT_TRACE`, with and without `--check` and `--context`:
  the only git calls ccx makes there are the conflict checks in `ccx/git_pending.py` (`rev-parse`, `diff --name-only`,
  `status`, `check-attr`, before and after the sub-agent), and in a folder that came with its `.git` they ran
  `core.fsmonitor` and the `post-index-change` hook (git 2.54, Windows 11, 2026-12-02). They now take the Claude read-mode
  sub-agent's git environment (`readguard.git_guard_env`), under the same switch, `[claude_subagent] read_guard`
  (`false` restores the old behavior). Cost: in a read run ccx's own `status` / `diff` no longer use your fsmonitor to go
  faster and do not refresh the index. Write mode is unchanged on purpose (its sub-agent runs the repository's code
  anyway), as are commands that start no sub-agent (`ccx ui`, the project list); see `docs/threat-model.md`. No command
  or option removed. Tests: `tests/test_read_run_git_766.py` (through `ccx run`, real git, marker scripts, a control per
  case).
- Claude read mode: with `[claude_subagent] read_guard` on, the sub-agent's environment now has
  `CLAUDE_CODE_DISABLE_GIT_INSTRUCTIONS=1` (#805). Claude Code builds the git snapshot in its prompt by running git
  itself at start-up, which is not a Bash call: the read-mode hook never sees it and Claude Code's own `GIT_CONFIG_*`
  replace the #768 entries, so a program named by the task repo's git config (a `filter` driver was measured, #792)
  could run before the sub-agent did anything. With the variable that call no longer happens. The value is forced to
  `1` even if the caller's environment has another one. Cost: the prompt no longer has the branch, `git status` and
  the last commits from the start. `read_guard = false` restores it (not when the caller's own environment sets the variable to 1); write mode, Codex and dsh are unchanged; no new
  switch and no new run.json field (`read_git_env` already says whether the environment part is on). Measured with
  Claude Code 2.1.316 on Windows only; whether `core.fsmonitor` and `post-index-change` run at that step, Linux/macOS
  and later versions are not verified (see `docs/threat-model.md`).
- `scripts/eval/r5_table_check.py` groups by `arm` plus `lead_pick`, so r6a's `ccx2` and `ccx2@auto-medium` groups (both written `arm: "ccx2"` in the result rows) count 10 + 10 instead of 20; no other group changes (#788).
- `docs/measured.md` / `.zh.md` say the two r6a groups share a name in the rows and are told apart by `lead_pick`, and that the quoted 201.1 s is the summary's upper median (ordinary median 187.2 s, #809; changed to 187.2 s in #816). No published number changed.
- Fix: Haiku 5.5's long-prompt tier (a request over 100k tokens pays 5x, #759/#790) now also applies where a run is closed after its ccx process died (`recover.close_dead`, usage read back per request from the transcript) and to the lead events in `ccx report`/`stats` (each event is one request). Other models, short requests and Codex/DeepSeek are priced exactly as before; a ledger row written earlier is not rewritten (#794).
- Docs: `docs/features*.md` list which cost paths price by request and which stay at the flat rate (the `[subagents] max_usd` spend watch, `ccx trial`/`context`/`tokenflow`/`lead` estimates), and say the evaluation's `LeadCost` uses the CLI's own `total_cost_usd` and is not affected (#794, #791).
- Docs: `docs/threat-model*.md` now say when and why Claude read mode can still run a repo's git `filter.<name>.clean` /
  `.process` program (#765): only a folder received with its own `.git`, since `.git/config` is not cloned, and which
  allowed commands do and do not trigger it; ccx does not scan for drivers (maintainer's decision 2026-12-02, PR #792
  closed). Use Codex's read-only sandbox or the Read tool for such a folder. No code or option changed.
- Correction of a published number (#809): the r6a auto arm's median wall is **187.2 s** (the ordinary median of its 10 rows), not 201.1 s. 201.1 s was the upper median (sorted index n // 2) that `bench/results/r5-dev-summary.json` `wall_med` takes; the other cells on the same page use the ordinary median. Changed in `README.md`, `README.zh.md`, `docs/features.md`, `docs/features.zh.md`, `docs/measured.md`, `docs/measured.zh.md`; the measured pages say which median it is and the date of the correction (this replaces the 201.1 s wording of the #810 note). No result row, no summary file and no number other than this one changed; `tests/test_r5_table.py` recomputes the median from the rows and compares every doc.
- A run killed while it continued an earlier Claude session is now closed with that attempt's own spend only.
  `recover.close_dead` read the session's whole transcript, so the earlier attempts' requests were summed in (and a
  Haiku request over 100k tokens counted 5x again). New `reqstats.attempt_lines(stdout, sid, cwd, since)` returns the
  transcript's assistant rows stamped at or after the attempt's start (`current.t0`), or `stdout`'s lines when there is
  no transcript or nothing in the window; `close_dead` also reads the transcript once instead of twice. A row with no
  readable timestamp is kept; no command, option, config key or ledger field is added or removed (#813, refs #811).
- Docs: `docs/threat-model.md` and `.zh.md` are now one sentence per line (layout only, no wording changed; `scripts/split_doc_lines.py`),
  so parallel PRs no longer conflict on one giant line (#781).
- Fix (#817): a resumed Claude session reports the whole session's `modelUsage` / `total_cost_usd`, and ccx booked each
  attempt's report as its own, so every later link counted the earlier part again (a real three-link chain: 2.1 to 2.5
  times the CLI's last total). Before an attempt that resumes a Claude session, ccx reads the session's last
  `cost-state` line from its transcript and subtracts it afterwards, so `usage`, `cost_usd`, `ae_usd`, `--max-usd`, the
  receipt, the ledger, reports and routing learning see only the attempt. Not subtracted (numbers as before): no
  readable `cost-state`, any field smaller than the earlier total, a report without `modelUsage`, a reported total
  smaller than the earlier total plus the report's last request, `--fork`, another session id. The fix round, merge fix
  and `discuss` second round subtract like any other resume (not checked on a real run). Non-resumed Claude runs and
  every other agent are byte-identical; no command, option or field removed or added. Old ledger rows are not
  rewritten. See `docs/features.md` "Where a run's cost figure comes from".
- A check whose first word is a bare program name that is not on PATH (on Windows cmd.exe also not in the task
  directory) and that then fails is `check_broken` ("check program not found: <name>"), not `check_failed`: no climb
  up the ladder, no review, the lead is told to fix the check or PATH. Paths, quoted words, `VAR=x prog`, shell
  builtins and cmd.exe internal commands (also written `cd..`, `echo.`), commands with `|`, `||`, `&` or `;`, missing
  modules, a PATH that has a non-absolute entry (the shell resolves it in the task directory), every check run by Git
  Bash on Windows, and a program found on PATH whose tests fail keep `check_failed`; a POSIX sh must also exit 127
  (cmd.exe's "not found" is exit 1 in the system's language). Refs #827.
- `ccx stop` after the sub-agent ended (#828). A check ran, or the review began: neither is interrupted and their results
  stay in the record, but nothing more starts (no review after the check, no fix round) and the run ends as
  `user_stopped` (`ok` false, `stop_requested: true`, exit code 2). No check ran and the review had not begun, or no
  review was going to run: the run ends as before (`finished`, `ok`, exit code 0, result unchanged), no review starts,
  and the record says so (`stop_requested: true`, `review_skip.stopped`). In every case `automerge.merge` refuses the
  run when `stop_requested` is set or a `stop.request` file is in the run's folder, so L2 auto-merge never merges a run
  the person stopped. The sub-agent's `pid` is cleared once it exits, so a late `ccx stop` cannot kill a reused pid.
  `ccx stop` no longer blocks about 15 seconds there: past the sub-agent it answers after a couple of seconds with
  `requested: true` (exit 0, `stopped: false`) and an accurate `why`. Nothing is removed. Interrupting the check's
  process tree itself is not done here (#828 stays open).
- A review no longer calls a change out of scope only because another session wrote a file in the same folder while the
  run worked. The reviewer is told which changed files the sub-agent did not name; they stay in the diff. For runs side
  by side, `--worktree` keeps them apart (#832).
- Fix (Refs #811): Haiku 5.5's long-prompt surcharge (a request over 100k tokens pays 5x, #790) used each request's
  `output_tokens` from the stream-json, where an assistant message's output is a placeholder (264 / 309 / 364 in three
  streams against 65,852 / 54,227 / 66,769 in `modelUsage`), so the output surcharge of the main conversation's long
  requests was nearly all missed and the estimate (`ae_usd`, receipt, `--max-usd`) came out low. The per-request usages
  now come from the attempt's window of the session transcript (final numbers; `reqstats.priced_requests`, built on
  `attempt_lines` of #813), merged by message id with the stream's (a message only the stream has, because the
  transcript's last row was not written, keeps the stream's copy), read right after the attempt, before
  `sessions.archive=after_run` moves the file. A check falls back to the stream's requests, as before, when the
  requests add up to more than the attempt's own totals on any field. `attempt_lines` also opens its file through
  `usage._scan_path` (Windows long paths, #820's review) and takes an optional `home`. Unchanged: no readable
  transcript, ephemeral runs, providers, Codex / DeepSeek, other Claude models, Haiku requests under 100k
  (byte-identical to main); only Haiku attempts with a request over 100k in the main conversation change, and only
  upward. The three Haiku streams that prompted #811 hold only built-in sub-agent requests, which are still priced at
  the flat rate (#814), so #811 stays open. No command, option, field or setting added or removed. See
  `docs/features.md` "Where a run's cost figure comes from".
- Docs: say that the task text typed after `ccx run` / `ccx resume` is processed by the shell first, and that a task with
  backticks or `$` should go in a file with `--brief-file` (README, README.zh, agent-delegate skill). No code change.
- Windows, Claude write sub-agent: when every backslash of `--check` sits in a plain file path (`.venv\Scripts\python.exe`), the
  allow list also gets the same command spelled with slashes (the original rule stays), and the sub-agent is shown that
  spelling, since its Git Bash cannot write backslashes and Claude Code matches the rule text exactly. Quotes, escapes,
  UNC paths, globs and operators change nothing; read mode, Codex, other platforms and runs without `--check` are
  unchanged. Not run against a real Claude (rule matching read from the docs, Claude Code 2.1.316). Compound checks: #852 (#834).
- `ccx run`: when the sub-session an automatic continue picked is being used by another run (tasks started in
  parallel), the new task now starts a new session instead of failing with exit code 3 or sharing it (#839). A note goes
  to stderr and to `brief_warnings` (`continue_skipped_session_busy`) in the receipt and `run.json`. Under
  `archive.lock`, the pick checks for a live run in the session and for a fresh claim file
  (`<hub>/ccx/session-claims/<session>`, pid + time: held while that pid is alive and no run record carries it as
  `ccx_pid` yet, at most 30 minutes; ignored when broken or owned by a dead pid; each process removes its own at exit,
  under the lock). If the lock cannot be taken or the state cannot be read, the task also gets a new session and the
  note says it could not tell. `ccx resume`, `--seat`, `--new` and the serial continue of an idle session are
  unchanged; a busy explicit session still exits 3. The task in the new session does not get the saved re-reading of the
  continued one. Tested with fake CLIs only (Windows): real Codex/Claude concurrent-write behaviour was not run.
- CI: the `website` workflow retries `deploy-pages` once after a 60 s wait when the first try fails, because GitHub's
  artifact listing sometimes does not show the just-uploaded `github-pages` artifact yet ("No artifacts named
  github-pages were found", about 35% of first tries in the last 40 runs; upstream actions/deploy-pages#451). A failing
  retry still fails the job. CONTRIBUTING (EN and ZH) says to start a new run, not Re-run failed jobs, after a failed
  website run (#857).
- Fixed: a BOM at the start of a hand-written input file (Windows PowerShell 5.1 adds one with `Set-Content -Encoding utf8`)
  is no longer passed on as the first character of the task. `--brief-file`, `--user-task-file`, `--user-words-file`,
  `discuss --question-file/--context-file`, `way --brief-file` and `handoff --file` now drop one leading BOM and read
  the rest unchanged. The README PowerShell example uses `Set-Content -Encoding utf8` again (#851).
- Tests only: the `traps` fixture in `tests/test_readguard_682.py` now turns off background git maintenance
  (`maintenance.auto=false`, `gc.auto=0`) in its own global config and skips `*.lock` when copying the repo, so a
  `git commit`'s auto-maintenance can no longer delete `.git/objects/maintenance.lock` mid-copy on macOS (#860). No
  assertion, product code or test case changed.
- On Windows, a Claude write run is shown the `--check` with forward slashes in its first prompt (#853); the prompt
  that follows a failed check (the escalation text, and the focused retry when `[defaults] focused_retry` is on) now
  shows it the same way instead of the backslash original. Codex, read mode, other platforms and a check that cannot be
  rewritten are unchanged, and ccx still runs the check as written (#856).
- A run ended by `ccx stop` now shows `STOPPED` in its receipt headline instead of `FAILED` (a failed or broken check still shows
  `CHECK_FAILED` / `CHECK_BROKEN`), and its hint says what the acceptance check had come to (passed / failed / not run); after a
  passed check it says to look at the result first instead of sending the person to `ccx resume`. `human_summary` no longer
  says "not done" for it. Display only: `ok`, `kind`, `state`, exit codes and the ledger are unchanged (#848). Nothing was removed.
- docs/check-shell: a `--check` with `&&`, `||`, `;`, a pipe or a quoted path gets only the one whole-text allow rule, so a
  Claude write sub-agent may be refused when it runs such a check itself (Claude Code splits a compound command and
  needs every part allowed, 2.1.316); ccx still runs the check afterwards. Advice: put the steps in a script and pass
  one command. What is not verified against a real Claude is stated as such. No code change (#852).
- `delegate.run` checks for a `ccx stop` request after `git_pending.finish` instead of before it, so a stop that lands during that
  step is in the record and in what the ledger row is built from, not only added to run.json afterwards. The ledger row's
  fields are unchanged (it never carried `stop_requested`). `ccx stop`'s `why` text now says what happens when nothing was
  left to run (finished with `stop_requested`, no auto-merge) instead of always "user_stopped" (#849). Nothing was removed.
- `ccx stop <run_id>` on a run that already ended because its review found problems, while ccx runs its fix round (a run of
  its own, new id), now stops that fix round and says in `why` which run id it stopped; before, it answered `not running`
  (exit 2) and the fix round went on. Only the run's own fix round (`review_round >= 1`, pointing back at it) is followed;
  the answer carries a new field `followed_from` (the id given) next to the fix round's `run_id`; while the fix round may still
  be about to start (its record appears up to 30 s after the first run ended) `ccx stop` looks for it for as long as it waits,
  and says so when none shows up; with none running or due, the answer is exactly as before. Behaviour change: exit code 2 -> 0 in that case (#847). Nothing was removed.
- A run that finished (`ok`) but had a `ccx stop` requested near its end now says so in the receipt: the `hint` and the
  `Next:` line of `ccx run` carry one sentence (a stop was requested near the end; the review and the fix round were
  skipped, or the review had already said X). `ok`, `kind`, `state`, the exit code and the headline are unchanged. When
  `ccx stop` ends a run `user_stopped` after a passed check, its answer adds `why` with the receipt's "look at the result
  first" sentence before `resume`; `resume` stays (#867). Nothing was removed.
- `ccx undo` now says which of the files it would touch are not this run's work: the preview's `warning` names the
  files that are new or changed since the run ended (from undo.json's `after`) and the files the agent did not list in
  `files_changed` (a hint), says what `--apply` does with them, and says that every tracked file it puts back is first
  copied; tracked files that are gone are said to be restored, and tracked paths that are folders now are said to be
  unsupported (#870). Long lists show the first 8 and the total. `--apply` first copies every existing regular tracked
  file it puts back to `.ccx/undo/<run>/` (where the moved-aside files go), through a temporary name; nothing already
  there is overwritten (a second apply of the same run uses `apply-2/`, `apply-3/`, ...). A file whose copy fails is not
  put back (`not_restored`). The apply answer gains `backed_up` and `not_restored` when they apply, and `moved_to` also
  names the folder when only copies were made. Undo's scope is unchanged. Copies use disk space (no size limit) (#833).
  Nothing was removed.
- `ccx undo <run> --apply` now refuses before touching anything when a tracked path it would put back is a folder now
  (before, `git checkout` deleted the folder and its untracked files, then moving them aside raised and nothing was
  recorded): no checkout, no copy, no move, no `undone.json`, no undo event or verdict; the answer has `applied: false`
  and a `refused` text naming the paths and saying to move the folder away and run it again; exit code 2. The preview is
  unchanged except one sentence of its warning (#870). Nothing was removed.
- `ccx undo` no longer counts files under `.ccx/` as new files: the copies it makes, the files it moves aside, their
  `*.ccx-tmp` names and ccx's own notes are not picked up and moved into nested folders by a later undo (the same
  `.ccx/` rule `diffstat` and the other run checks already use). Docs: do not run `ccx undo --apply` on one run twice at
  the same time (#871). Nothing was removed.
- `ccx verify --list` now says how many matching unjudged runs the age window hid: the JSON adds `older`, `oldest` and a
  `note` pointing at `--days 0`. The default window and the list are unchanged, and the output is byte-for-byte the same
  when nothing is hidden. The session-start line and `ccx ui` count are unchanged on purpose (#840).
- Speed: `ccx stats --summary` and `ccx report` read the price table and the merged config once per report call
  (in memory, through `readscope`; nothing is kept across calls) instead of once per event. A model that is not in the
  price table used to cost a second config read per event, and `summarize`'s one-rung-down estimate priced every lead
  event again. On synthetic data (39,293 events) `collect` went from 81.8 s to 5.5 s and `summarize` from 15.0 s to
  1.8 s; every event and every output is byte-identical (#844, reading the session files themselves is unchanged).
- Speed: the per-turn hook (`ccx turn`) no longer re-reads whole session files. The long-conversation hint and the
  "what the other tools did" lines read only what was appended since the last turn (state in the hub's
  `context-turns.json` and in the `.ccx/seen/` cursor, each with a file fingerprint; a cut, replaced or unreadable file
  is read whole, as before), a first look reads only the last half hour of a big file, and a turn that runs out of
  time keeps what it read, so the next one carries on instead of starting over. Notices of finished background runs
  are taken first and still shown after the other tools' lines, so a slow step no longer makes a turn lose them.
  Codex sessions not written in the last two hours are not even opened. On files written in time order the output is
  byte-identical; it can differ for an in-place edit in the middle of a file, for events written out of time order, and
  for an event stamped earlier than it was written in a file that had none newer than the window (#842).
- Default change: the long-conversation hint (`ccx turn`, `ccx lead --hint`) no longer repeats every 20 turns. The gap now
  doubles each time (20, 40, 80, 160 turns, per conversation), and a turn started by a background-task notice or by a
  message ccx pushed gets no hint and does not count (#838). Scheduled prompts and messages from other sessions cannot
  be told apart and still count as a person's turn.
  A conversation's entry in `context-hints.json` stays a turn number (the counts sit under a `#shown` key), so an older
  ccx sharing the hub still reads it (after a downgrade it hints every 20 turns again, and the doubling count stays
  where it was); a state file that is not a JSON object is now read as empty instead of failing.
- `ccx resume` and `--seat` now exit 3 when another run has just claimed the session and is still starting (they read
  the automatic continue's claim and write none). `ccx resume --bg` exits 3 itself; `ccx run --bg --seat` on a busy
  session still prints `started` and exits 0, and leaves a `refused` record (#855).
- A model this account can't use and the price table does not rate (a new or mistyped name) is no longer swapped for
  the cheapest rung. The run now fails (exit code 2, kind `model`) and says which model, what the CLI answered, what
  to do and which models of that agent are rated. Models the price table rates are swapped as before (#841).
- `ccx undo` now leaves what appeared or changed **since the run ended** as it is: new files are not moved aside and
  changed tracked files are not put back (in a shared folder they may be another session's). The answer lists them in
  `left_alone`; when nothing else is left to undo, no file is touched and the run is not marked undone (`--wrong` still
  records the verdict). A file the run changed and someone edited later is left whole, named as NOT UNDONE (and in
  `undone.json` as `not_undone`). Runs without a usable end record are undone as before. The `ccx ui` undo button
  refuses when something would be left. A resume that did not join the chain is a run of its own: undo it before the
  earlier one; the preview and the receipt name those runs and the order (#833).
- The eval grader (`scripts/eval/common.py` `score`) no longer leaves `__pycache__` in the repository it grades.
- Docs: `docs/STATUS.md` / `.zh.md` brought up to the state of `main` on 2026-12-04 (Refs #528).
- `ccx undo <run> --apply` now refuses before touching anything when something above a tracked path it would put back
  is not a real folder any more: a file, a symlink or a Windows junction (before, `git checkout` deleted the file in
  the way without a copy, or rewrote or created files outside the repository): no checkout, no copy, no move, no
  `undone.json`, no undo event or verdict; the answer has `applied: false` and a `refused` text naming the path and
  what to do; exit code 2. It looks again right before the checkout (then only the copies exist). The preview names the
  path in its `warning`. `--piece` refuses too, and the refusal for a tracked path that is a folder now (#870) also
  names `--piece` in its rerun command (#895). Only the tracked paths that are to be put back are looked at: a path
  git sees no change in is not one of them (a junction onto a file with the same content: the rest is undone as
  usual); for new files to be moved aside see #900. Nothing was removed.
- Docs only. `AGENTS.md`: records the maintainer's 2026-12-05 push/PR permission, the pytest exceptions on a shared
  machine (and ending only processes you started), `Refs #N` next to `Fixes #N` (also a line in the PR template) and
  when to run evaluations. `CONTRIBUTING` and engineering-standards section 9 (EN + ZH) point to those rules.
  `docs/STATUS.md` / `.zh.md`: last real run, decisions in force, spend lines, acceptance checklist, new next three;
  the shortened 2026-12-04 passages moved to the status archives (Refs #528).
- CI (this repository): a new `closing-keywords` job in the hygiene workflow fails a pull request whose body says
  `Refs #N` while its title or one of its commit messages has a closing keyword for #N, which would close the issue on
  merge (#903, `scripts/check_closing_keywords.py`). It runs on pull requests only, as its own job: it is not one of
  the required status checks. Editing the title or body runs the workflow again. A PR needs no closing keyword to pass.
- `ccx stop` now ends a running acceptance check, and the baseline comparison, with the process tree ccx started for
  it, within about a second; before, the check ran to its end (up to `defaults.check_timeout_sec`) (#828). The stopped
  check has no verdict: `check.passed` is `null` and `check.stopped` is `true` in the record and the receipt, and the
  ledger row says the same; it is not a failed check (no retry, no next rung, no `check_failed`). A stop that comes
  before the check starts means it is not started (`check.started: false`). Output printed before the stop is kept in
  the check's logs. A baseline run that is stopped is `Unknown`. The run's `kind` (`user_stopped`), `state`, `ok` and
  exit codes are unchanged; a check that had finished keeps its result; a review is still not interrupted; `ccx merge`
  and other checks outside a delegation run are unchanged. The kill is hard, so the check's own cleanup does not run.
  Known limit: on Windows a process whose parent had already exited is not found and keeps running (#911); on POSIX
  one that started a session or process group of its own is not killed. Nothing was removed.
- On Windows, a `--check` that timed out (or was stopped) while such a left-over process held its output pipes now
  returns about 5 seconds later instead of when that process ends (`timeout=5` took 40 s; the pipes are no longer
  closed under the reading thread). What the check printed is lost in that case, as before (#911, the kill itself is
  not fixed here).
- fix(undo): a file git lists both to put back and to move aside (it left the index and is still on disk: `git rm
  --cached`, removed and made again, a reset) lost its current content: the file put back was then moved over the copy
  just made (#880). It is now only a tracked file to put back (copied, checked out, not moved), also when the two names
  differ only in case or Unicode form on a file system that takes them for one. A move never overwrites anything
  already in `.ccx/undo/`. The answer gains `aliases` and `not_moved` (only when non-empty; `undone.json` gets
  `not_moved` too). A tracked file that became a symlink now has the link itself copied before it is put back (if the
  copy fails it is not put back), and something there that is neither file nor link is not checked out
  (`not_restored`). Symlinks, macOS and Unicode-form names were not run on a real machine of that kind.
- Security: a provider whose endpoint is written as `$VAR` (qwen: `$DASHSCOPE_ANTHROPIC_BASE_URL`) is now recognised. With
  such a lead, a native Claude sub-agent no longer inherits its endpoint and key, and the lead is recorded as that
  provider instead of `claude`. A lead whose environment lacks the variable is still not recognised (#908).
- Security (default on, `[security] env_scrub`): a provider run (deepseek, deepseek-codex, kimi, glm, qwen, openrouter)
  is now started without the other login variables on a fixed list (`ccx/childenv.py`: Anthropic/Claude, Bedrock,
  Vertex, Foundry, OpenAI/Codex, Gemini/Google and every `[providers.*]` key); it gets what its own config names. A
  Claude sub-agent of a lead ccx recognises as running on a provider, and the quota probes, drop the list and the suffixes
  they dropped before, and the probes no longer see the lead's inbox socket. `ccx config set security.env_scrub false`
  restores the old inheritance. A task in a provider run that needs one of these variables: add it to that provider's
  `env` table. run.json attempts record the withheld names (`env_withheld`, or `env_scrub: "off"`), and the receipt of
  a run that did not finish (quota, timeout and the like aside) names the withheld Gemini and provider keys, never a
  Claude or OpenAI login (for a Claude sub-agent of a provider lead only those it got before, so none with the shipped
  providers). Native sub-agents are unchanged (#909). Checked with fake CLIs and fake values only (#907).
- Security (default on, `[security] env_scrub`): a native Claude, Codex, dsh or Gemini sub-agent, a fallback from a
  provider included, is now started without the other vendors' login variables on the fixed list (`ccx/childenv.py`);
  it keeps its own vendor's, and the Anthropic / OpenAI address and routing variables. Native Codex also keeps what
  `env_key` / `env_http_headers` of your own Codex `config.toml` (never the task directory's) or its command line
  point to, and the Bedrock token when the selected provider is Amazon Bedrock. New `[security] env_pass` (`ccx config
  set security.env_pass "A;B"`, replaces the whole list) passes names on; a provider run, and Claude under a provider
  lead, never get a Claude or OpenAI login or address that way. A task or MCP server in a sub-agent that needs another
  vendor's key now needs it there. run.json attempts gain `env_rule` and, when the Codex config could not be used,
  `env_note`; the receipt of a run that did not finish prints the `env_pass` command for Gemini and provider keys.
  `ccx config set security.env_scrub false` restores the old inheritance. Checked with fake CLIs and fake values only
  (#909).
- `ccx way`: an attempt with no known cost is no longer read as $0 without saying so (#922). `usd` (per step and in all)
  stays the sum of the known costs; when some are unknown, that step and the total also carry `missing_cost_n`, and the
  `usd` beside it is only a floor. `usd` stays a number, so 0 with `missing_cost_n` means no cost above $0 is known
  (usually: every cost is unknown), not that the work was free. With every cost known the output is unchanged.
- `ccx way` starts nothing after a build or fix run that did not finish (failed, partial, blocked, quota, auth,
  timeout, over budget, or ended by `ccx stop`): no acceptance and no fix round (#920). The way's `state` is then
  `stopped` for a `ccx stop` and `failed` otherwise, `error` names the step and why, and the exit code is 1, also for
  `--risk low`; before, it said `done`. Stops during the other steps are tracked in #923.
  A partial run (`status: partial`) counts as not finished too, on purpose.
- Shorter help, same behaviour (#919): `q` and `lead` left the `ccx -h` first screen (now under advanced and
  accounting in `ccx advanced`); `q run` / `resume` / `accept`, `roles`, `intake` and `ccx run`'s `--seat`, `--role`,
  `--allow-subagents`, `--subagents`, `--budget` say experimental in `-h`; overlapping commands point to each other;
  `ccx config set -h` / `get -h` show `KEY` instead of every key name.
- The model names ccx's own code needs are now read from `[tiers]` (#919 B4): the lead's model ladder
  (`ccx lead --suggest`, `ccx report`, the Codex sub-agent model on a tight quota), the quota probe's model (T1, so its
  cost follows your table; the Codex probe has no spend cap), and whose model a bare `--model` name is. With the
  shipped table nothing changes; no command, option or config key was added or removed. A ladder model with no price
  gets a note from `ccx lead --suggest` instead of a made-up saving.
- `ccx doctor`, when it finds OpenAI's codex-plugin-cc, now says which to use for what: type `/codex:review` to review
  the current changes, `/codex:transfer` to take the whole conversation into Codex, and use `ccx run --to codex` for
  work that runs your check, leaves a receipt and is recorded; it also says Claude may hand work to Codex on its own
  through the plugin, outside ccx's ledger. A plugin list or settings file of another shape counts as not installed
  (some shapes used to raise). The agent-delegate skill has the lead suggest the two commands, and the FAQ has a
  question about using both. Based on reading the plugin's README and source (v1.0.6); it was not installed or run
  (Refs #930).
- Tests only: the helper that reads the fake CLIs' call log reads it again when it meets a writer (on Windows the
  fake's file lock makes the read raise `PermissionError`) or finds a half-written last line, for about 1.5 s at most,
  then fails as before (#916).
- Fixed (#921): with `ccx way --risk visible`, the planner's acceptance now sees the whole plan, `[accept]` items
  included, however long the task is. The plan no longer shares the 2000-character limit on the task text in the review
  brief; briefs without a plan are unchanged.
- Docs: STATUS and ROADMAP (EN and ZH) brought up to 2026-12-08: what merged since 12-05, the 12-08 decisions (a
  one-line pipeline, experimental and not before 12-13; live beside OpenAI's codex-plugin-cc; slimming), and the next
  three. `AGENTS.md`: a newly found, exploitable security problem goes to the maintainer before any public issue.
  No code, test, command or option changed (Refs #528).
- fix(way): `ccx way` now reads `[review] max_diff_chars` (default 12000) like the review of a plain `ccx run`, so the
  diff length in the plan_build acceptance brief and the two_versions comparison brief follows the setting. Default
  behaviour is unchanged (12000, output byte for byte the same). A value that is not a whole number does not stop the
  run: `ccx way` uses 12000 and adds a `note` to its output naming `[review] max_diff_chars`, the value read and the
  12000 used (the key appears only then). 0 and negative numbers are taken as they are, as in a plain run (#934).
- `ccx way`: a `ccx stop` on any step now starts nothing after it and sets the way's `state` to `stopped` (#923; #920 did
  this for the build and fix only): the planner (visible), the acceptance (visible, also after the fix), and the A or B
  version (critical: no B after a stopped A, no comparison after a stopped B). Before, the way went on and ended `done`.
  An acceptance recorded as `user_stopped` is `stopped` too (it was `done` with `acceptance.verdict: not-run`). A planner
  recorded as `user_stopped` is `stopped` instead of `failed`. For a stopped two_versions, `pick.slot` is `null` and `next`
  says nothing was picked or merged. Ways nobody stopped behave as before.
- fix(review): when the task is longer than 2000 characters, the review brief now says it was cut (its full length and
  what to do about the missing rest), the same way it already does for a cut diff. Before, the reviewer could not tell
  that later requirements existed and could answer `REVIEW: pass` on the part it saw. The 2000 limit is unchanged and a
  task that fits gives a byte-identical brief. Applies to `ccx run`'s review, `ccx way` acceptance and the focus
  re-review (#933).
- `ccx batch` now says when a plan's tasks name `deps` / `depends_on`: it does not read them (tasks still run
  together as before), so the output gets a `deps_ignored` entry (`ids` of those tasks + `why`, pointing to
  `ccx q add --plan`, which does wait for dependencies), next to `shared_folder` / `stale_base`. A plan without
  dependencies prints exactly what it did. The `ccx q add --plan` docstring no longer reads as if `batch` honoured
  `deps`; `docs/install*.md` and the agent-delegate skill say so too (#928).
- `ccx undo <first run>` now also undoes a later resume that broke away from the first run's chain *only* because
  untracked files appeared in between (a tool cache that is not ignored such as `__pycache__/`, another session's new
  file). Such a resume records `chain_gap` in its undo.json; the undo answer names it in `also_undone` and writes its
  `undone.json` too (never as wrong, `--wrong` stays about the run asked about). The files that appeared in between are
  left as they are. A resume with a verdict from the lead (a soft one does not count), a merged one, one already undone
  by itself or one without an end record is not taken along; later resumes follow one another until nothing more joins;
  `--piece` takes nothing along; the page's undo button refuses (the terminal dry run lists everything). The chain test
  itself, the resume's own review and `ccx undo <resume>` are unchanged, and records without `chain_gap` behave as before
  (Fixes #890).
- docs: the advanced page (English and Chinese) now lists `security.env_scrub` (default `true`) and `security.env_pass`
  (default `[]`), the two `ccx config set` keys it was missing (80 keys in `SETTINGS`); a new test
  (`tests/test_docs_advanced_keys.py`) fails when a `SETTINGS` key is not on both pages.
- docs: new `docs/README.md` / `docs/README.zh.md`, a one-line-per-page index of `docs/` in three groups (new users,
  one switch or feature, internal and history); nothing moved or renamed, no code or default changed (#919 A4, A5; #946).
- `ccx q add --plan` now warns when a plan task names `cwd`, `tier`, `model`, `effort` or `review`: the queue does not keep
  them (it routes each piece itself and runs it in the project folder), and the warning lists which task named which
  field, in the existing `warnings` of the output. A plan without these fields prints exactly what it printed before.
  The `ccx batch` `deps_ignored` hint and the docs now say the same, so following "use `ccx q add --plan`" no longer
  drops these fields silently. The queue itself still keeps nothing new (#941).
- `ccx undo`: a damaged `undone.json` (`undone_with` a list, dict or number) or a `chain_gap.added` whose items are not
  all names no longer makes the command fail; such a record is read as "says nothing" and the run is left as it is.
  The `undone.json` of a run undone together with the first run now carries `lists_scope: "group"` when it copies the
  group's `not_undone` / `not_moved` lists; a failing `chain_gap` check leaves `chain_gap_error` (error kind and a short
  message) in the resume's undo.json. README notes the known limit that a same-name file made by a later resume is moved
  to `.ccx/undo/` by a repeated undo (moved, never deleted). No command or option changed (Refs #890, Fixes #943).
- `ccx route -h`, `propose -h`, `way -h` and `handoff -h` list the common options first and the rest under one
  "advanced (...)" heading, as `ccx run -h` does. Help layout only: no command or option is removed, renamed or
  re-defaulted. Refs #919.
- Security (#910): the new lead that `ccx relay continue --launch` starts now gets the credential cleanup of a native
  sub-agent of its CLI (the other vendors' logins on the fixed list are removed), and never the old lead's Claude
  Code inbox variables. With `--to claude` behind a configured provider's `ANTHROPIC_BASE_URL` it removes more, as
  for a Claude sub-agent under a provider lead: every listed variable (`CLAUDE_CODE_OAUTH_TOKEN` too) and every
  `*_API_KEY` / `*_AUTH_TOKEN` / `*_BASE_URL`, with no Claude or OpenAI login given back by `env_pass`. A custom
  `[providers.*]` entry with no `env` table is cleaned up like any provider run (before: like a native sub-agent, so it kept its CLI's own login).
  `security.env_pass` passes a name on; `security.env_scrub = false` turns it off (the inbox stays removed). If such a
  provider's `args` read `env_key="OPENAI_API_KEY"` (or another Claude / OpenAI login), name it in its own `env`
  table: `[providers.<name>.env] OPENAI_API_KEY = "$OPENAI_API_KEY"`. The same goes for a listed key whose name
  is only written in your own Codex `config.toml` (`[model_providers.x] env_key`): put it in the `env` table too
  (a provider key can also use `env_pass`). Such a provider is still not started with `--bare` (#954).
- `ccx undo --apply` no longer moves files from behind a link: when a folder above a new file to move aside is not a
  real folder now (a file, a symlink or a Windows junction), it refuses as a whole and names the path, as it already
  does for tracked files to put back (#900). Stricter than before: a new file a run made inside a linked folder that
  was there before the run used to be moved from where the link points, and now refuses too; move the link out of the
  repository, or remove only the link (not what it points to), and run it again.
- Tests only (#950): the tests that read a background run's ledger row after the run record turned final, or after
  `ccx stop` returned, now wait for the run's own ccx process to exit first: it writes `run.json` and then the row,
  so a read in between found no row.
- Eval preflight (#955): the `stop` step of `scripts/eval/preflight_e2e.py` now waits (up to 60 s) for the stopped
  run's own `ccx` process to exit before reading the ledger, which it writes after `ccx stop` has already returned. The
  step records how the wait ended in a new `ccx_exit` field (`exited`, `timeout` or `no_pid`); its verdict rule is
  unchanged.
- `ccx undo --apply` no longer moves or copies a file through a link under `.ccx/undo/<run>/`: when an earlier apply of the
  same run moved a link there and a folder of the same name now holds a new file, this apply uses `apply-2/` (or the
  next free one) instead of writing where the link points, or stopping halfway when it points at nothing (#902).
  It also looks again right before moving, and refuses as a whole (nothing put back or moved) if such a link appeared
  there while the copies were being made.
- Codex session files that are compressed (`rollout-*.jsonl.zst`) are still not read, but some outputs now say so
  (#904), as `codex_compressed_unread`: `ccx report`, `ccx stats --summary` and `ccx lead` count the files changed
  inside the time window, `ccx send --to codex --list` those of the last 48 hours, and `ccx handoff
  --from-transcript codex` / `ccx fresh` only those newer than the session picked (all when none is), also in the
  handoff text or the "no session file found" error. Output is unchanged when the count is zero.
- The docs now lead with one entry for two duplicated ones: `ccx say --to codex --now` (rather than `ccx send`) and
  `ccx project init` (rather than `ccx ctx init`). `ccx way --risk visible` is marked not recommended in `ccx way -h` and
  the docs, with the measured cost and `ccx run --review on` as the replacement. No command, option or default changed
  (Refs #919).
- `ccx undo`: a `chain_gap.added` holding a C-quoted name that cannot be read back (not UTF-8, a broken `\x` escape,
  a trailing backslash) no longer makes the command fail. On the resume that broke the chain the record is read as
  unusable and the run is left as it is; on a later link of that resume's chain (only a damaged record has a `chain_gap`
  there) the bad item is ignored and the run is taken along as usual. No command or option changed
  (Refs #890, Fixes #949).
- On Windows, a `--check` that times out or is ended by `ccx stop` now also ends a process whose parent had already
  exited (an orphan `taskkill /T` cannot find): the check runs in a Job Object (#911). The check then returns about
  when the kill is done, with the output it had printed (before, such an orphan kept running and, if it held the
  output pipes, everything the check printed was lost). A check that ends by itself leaves what it started running,
  as before. If the job cannot be made or joined, the kill is the process tree alone, as before, and the run record's
  `check.tree_job` says why (not in the receipt). Programs inside a check that ask to leave a job
  (`CREATE_BREAKAWAY_FROM_JOB`) and do not fall back now fail to start; Git Bash falls back. Nothing was removed.
- A timed-out `--check` whose output was lost because a process outside the kill still held its pipes now says so:
  its `tail` is `timed out after Ns; some of its processes may still be running` (all platforms; on POSIX this is a
  process that started a session of its own, #959). `relay` still sees it as a timeout.
- Tests only: the `Sandbox` fixture in `tests/test_readguard_exec.py` now turns off background git maintenance
  (`maintenance.auto=false`, `gc.auto=0`) in its own global config and skips `*.lock` when copying the repo, the same
  guard #861 added for #860 (#893). No assertion, product code or test case changed.
- `ccx turn`: a long-conversation hint that fails now costs only the hint; before, with no finished-run notice, the
  whole turn's output was lost, including board messages already marked read. A later step that fails after
  messages were read keeps them too. One line on stderr names the error type. (#889)
- `ccx ui` no longer calls a partial undo "Undone" (#892): the run card says "Partly undone" and names the files
  `undone.json` records as left (`not_undone`) or not moved aside (`not_moved`), with the total when there are many;
  an unreadable or invalid record is said to be one, and no undo button is offered for it. Not covered, because
  `undone.json` does not record it: files not put back after a failed copy, and a run's new file `git add`ed later.
- Docs: STATUS (EN and ZH) brought up to 2026-12-10: what merged since 12-08, the default and behaviour changes
  among it, the next three, known issues and pending personal checks; replaced text moved to the status archive.
  No code, test, command or option changed (Refs #540, #528).
- Hooks: a damaged record (a board message or memory note with a missing field, a run notice with a bad folder) no
  longer takes the rest of its batch with it. The cursor had already moved when the lines were built, so the good
  entries were never shown again. The damaged one is now skipped, with one line on stderr per error type and batch (name and count only); a
  missing label (topic, writer, thread, sender) is shown as `?`. (#972)
- A board message with no recipient, or whose recipient or text is not a string, is dropped, not guessed at. A board
  line that is not an object or has no numeric `id` (`"id": "2"` too) is now left out wherever the board is read, so
  `ccx board --all` no longer prints it. Only damaged records are affected. (#972)
- refactor(config): what a `ccx config set` key accepts is now declared with the key in `SETTINGS` (`ccx/config.py`,
  `Setting(..., choices=, before=, after=)`) instead of a chain of per-key branches in `set_setting`. No key, default,
  accepted value, stored value, error message or output changed; a new test records every key's accepted and rejected
  values (#919).
- A `--check` that ccx stops waiting for (a process outside the kill still holds its output pipes: on POSIX one that
  started a session of its own, #959; on Windows one the Job Object fallback missed) now keeps what it had printed
  until then in `check.stdout.log` / `check.stderr.log` (before, both were empty); `stdout_truncated` can then be true.
  ccx reads the check's output with threads of its own instead of `communicate()` and no longer relies on CPython's
  private `Popen.stdout_thread` (#963). A normal end and an ordinary timeout give the same output as before, character
  for character; the `tail` and its "some of its processes may still be running" note are unchanged and appear in the
  same cases (now from an explicit give-up flag rather than from the output being missing). After such a give-up, POSIX
  closes the pipes within 0.2 seconds instead of at once. An internal error while reading the check's output (very
  rare on a local pipe) is now raised as it is, whichever pipe it is on: a delegate or accept run ends with that error
  and relay records the check as `broken`; before, on Windows, it turned the output into `None` (with the note on the
  timeout and stop paths, or a `TypeError` in `run_check` on a normal end). Nothing was removed.
- `ccx undo`: a list of untracked files in `undo.json` that cannot be used (a name that cannot be decoded, or not a
  list at all) now gets a refusal that names the run and the field and says what to do by hand, with no file touched,
  instead of a traceback or a decoding error. A string or an object in `untracked` used to be read character by
  character, and files that were there before the run were moved aside; an `after` of the wrong shape was read as "no
  end record", which also put back edits made after the run. Both are refused. The same unreadable name in a later
  run's record no longer stops the undo: only the sentence about that run changes. On Linux ccx itself writes such a
  name for a file name that is not UTF-8. The page's card says the record cannot be read. Lists `ccx undo` does not
  read are not looked at (Fixes #964, Fixes #978).
- `ccx config set delegate.user_words false` and `ccx config set review.contract_diag false` stored `true` (any
  non-empty text did), so turning either one off turned it on. Both now read `true/on/yes/1` and `false/off/no/0` like
  the other on/off keys and reject anything else. Saved settings are not rewritten: if you ever ran either command with
  `false`, `off`, `no` or `0`, your settings file holds `true`; run it once more. (#975)
- `ccx ui` no longer says "Undone" when an undo left things behind in two more cases (#969): a file that was not put
  back because its copy failed, and a new file of the run that was added to git after the run ended. `undone.json`
  records them as `not_restored` and `new_left`, and the card shows "Partly undone" with the names. Which files
  `ccx undo` touches is unchanged; records written before this keep showing as they did.
- Fix: a damaged or hand-edited record in the board or memory log no longer makes `ccx say`, `ccx reply`,
  `ccx board`, `ccx mem add/verify/show/stale/report/compact` or `ccx project compact` fail with a traceback until
  somebody repairs the file (#977). Writing commands ignore the record and leave it in the log. `ccx board` and
  `ccx mem show` print "?" for a missing sender, thread, time or label, and skip a record without words or a
  recipient with one stderr line (type names and counts, never content); one without a numeric id / seq is passed
  over silently, and `journal_entries` / `ccx doctor` no longer count it.
- `ccx mem compact` / `ccx project compact` leave every line that is not a whole note in the journal as written
  (before, a line that was not valid JSON was deleted, and other damage made the command fail). `ccx reply` to a
  message with no sender is refused with a message instead of guessing a recipient.
- A hook step (`ccx turn`, `ccx mem delta`, `ccx lead --hint`) that fails and is skipped, and damaged records a hook
  skips, are now counted: one line each in `ccx/hook-errors.jsonl` (time, command, step, exception type, count; no
  message, record or path), shown by `ccx doctor` as a `hook errors` info row for the last 7 days (#971). Hook output
  and exit codes are unchanged. With relay on, a folder that is no Git workspace is not recorded as an error.
- Compressed Codex sessions, step 1 of #904: a new module `ccx/zstdlines.py` that reads the lines of
  `rollout-*.jsonl.zst` files (Python >= 3.14 standard library, or one Node process with zlib zstd for a batch of
  files). Experimental, and nothing calls it yet: no command reads compressed sessions, so every output stays what it
  was (`codex_compressed_unread` keeps its meaning). `ccx doctor` has one more row, `zstd decoder` (info), saying which
  decoder would be used; it starts no process. The env var `CCX_ZSTD_DECODER=none` is an experimental way to say "no
  decoder here" (any other value means automatic); `docs/advanced.md` and `docs/DESIGN.md` describe it and the limits.
  No command or option was removed or changed. CI: the Ubuntu / Python 3.13 test cell now installs Node 24 so the real
  decoding tests run there. A new `zstd-node` CI job runs the decoder tests on Node 22, 24 and the Windows runner
  image's Node; found there: the zlib zstd stream of Node v22.23.5 reads only the first frame and does not report a
  cut-off file (v24.22.3 and v26.14.0 do; a damaged frame was seen reported as `corrupt` on those three and on Python
  3.14.4 only, a Node that swallows it fails the built-in check and is not used; a frame without a checksum that
  was changed can still decode to other valid data, which no decoder sees), so the decoder walks the frame format itself and does not rely on the stream.
- `ccx say` / `ccx reply` / `ccx mem add` (and the other writers of `board.jsonl`, `journal.jsonl`, `journal-meta.jsonl`
  and `journal.archive.jsonl`) no longer glue a new record onto a last line that was cut off without its newline: a
  newline is written first, so the new record can be read. The cut-off line itself is left as it was (#987).
- A finished background run's pending notice (`<state>/wake/<run_id>.json`) is now written to a temp file and renamed
  into place (`ledger.replace`), so the per-turn hook can no longer read half a file and delete it as damaged
  (#993). A temp file left by a writer that died is cleared by the hook after an hour.
- Fix: the legacy per-turn hook `ccx lead --hint` now reads its stdin as UTF-8 bytes (a BOM dropped), like `ccx turn`.
  Before, on Windows it was decoded with the console code page (GBK etc.), so a non-ASCII path or prompt in the hook
  JSON came out garbled and the long-conversation hint silently did not show (#992).
- The board log and the memory logs (`journal.jsonl`, `journal-meta.jsonl`, `journal.archive.jsonl`) stay readable when
  a line holds bytes that are not UTF-8 (typically a last line cut in the middle of a multi-byte character): only that
  line counts as a damaged record and is skipped, the other records are read as before, and new records can still be
  added. `ccx mem compact` writes such a line back as the bytes it was (#997).
- `ccx undo`, the review and the "did the run change anything" checks no longer take a file that was untracked before a
  run for one the run made, when its name starts with a space, holds U+2028 / U+0085, or is not ASCII (#980, #979).
  The run-start list of untracked files is read with `-z` instead of trimmed text split into lines, and every reader
  compares real names, so `core.quotepath` no longer matters. Undo records written by an older ccx (non-ASCII names
  C-quoted) are read as before; a name that is not UTF-8 is still refused with a reason (#982 is unchanged).
- CI: the `test` job time limit goes from 90 to 120 minutes: the Windows run of the whole suite now takes 75-90 minutes
  and was cancelled twice after every test had passed (#1003).
- Fix: the board and the memory logs (journal, archive, meta) are now read by cutting lines at "\n" only
  (`memory.log_lines`). Before, `str.splitlines()` also cut at U+2028, U+2029 and U+0085, which `json.dumps` leaves as
  they are, so a record with one of them in its text was read as two broken halves and lost. Files the old reader
  broke up read whole again, with no migration; what the writers write is unchanged (#1002).
- The project overview now shows the last records of a long `.ccx/journal.jsonl`, not the last ones of its first
  400000 characters (#1011). The limit is now counted in bytes: a log up to 400000 bytes reads as before; a bigger one
  (also one with multi-byte characters) is read from its end, so the result is still the last records.
- Fix: dsh's compressed session files are read by walking the zstd frame format instead of cutting the file at every
  `28 b5 2f fd`, so a frame whose data happens to contain those bytes is no longer split and lost. A frame that does
  not decode (or a cut-off tail) is left out and counted; the file is read on from the next magic number, so one
  damaged or half-written frame does not cost the frames after it, and failures in a row count once.
  `dsh_lines`/`read_events` results carry `.unreadable_frames`, and `peek` and the shared-context meta show
  `unreadable_frames` (a number, no content; only when it is above 0). A Node without zlib zstd now gives "no
  decoder" (`None`) instead of an empty session (#994).
- The ledger, `quota.jsonl`, `quota-stops.jsonl`, `improvements.jsonl` (`ccx improve list`) and the hook-timeout log
  stay readable when a line holds a byte that is not UTF-8 (typically a last line cut in the middle of a multi-byte
  character): only that line counts as a damaged record and is skipped (its content is never printed), the other
  records read as before, and `ccx ledger repair` writes every other line back with its content unchanged (line endings follow the platform, as before). `improve list`
  now also skips a line that is not JSON instead of failing, and says how many it skipped on stderr (#1000).
- The same readers, and the lead-cost transcript lines and the daily quota notes, cut a log at "\n" only: a record
  with U+2028, U+2029 or U+0085 in its text is no longer read as two broken halves (#1000).
- Fixed: `ccx undo` and the review's change list read file names from `git ... -z` as bytes, so a CR or CR LF inside a
  name is no longer turned into LF (POSIX only); the names now match the ones the undo snapshot recorded (#1007).
- Fixed: the readers of `git ... -z` in the timeout context, the check baseline, `gitstate.clean` and the relay snapshot read the
  output as bytes, so a CR or CR LF inside a file name is no longer turned into LF (POSIX only); such a file that was there
  before a run is no longer counted as changed by it (#1018).
- `ccx mem add --topic` / `mem accept --topic` refuse a topic with a ccx marker (`<!-- ccx:`), as they refuse such a
  note; an old journal line with one is defanged by `mem compact`, so it no longer ends the shared memory's managed
  section early (#1021).
- Line breaks in a topic (U+2028, U+2029 and U+0085 among them) become spaces, so `mem compact` no longer cuts the
  topic short or, for a topic starting with one or left empty, drops its notes from the snapshot; an empty topic is
  stored as `general` (#1010).
- A topic is stored without its leading and trailing white space (`" api "` is logged as `api`); `mem accept
  --topic` with only white space falls back to the suggestion's kind, as `--topic ""` does (#1010).
- Linux: after a `--check` times out or is stopped by `ccx stop`, ccx now says when processes the check started are
  still running because the kill missed them (they moved to a session or process group of their own: GNU `timeout` and
  its command, a test server started with `start_new_session`, a daemon; #959). ccx does not end them. The check's
  `tail` gets `; at least N process(es) it started are still running (ccx did not end them; pids and start times under
  tree_job in this check's record)` (or `ccx could not finish checking ...` when it found none and the look did not
  finish); before, it said nothing when such a process held no output pipe, and "some of its processes may still be
  running" when it did. The number can be too low: a process that dropped the marker (`env -i`, `sudo`, a tool passing
  on only some variables, `systemd-run`), one ccx may not read, or one that overwrote its initial environment is
  missed. The pids, start times and program names (`comm`) are written only into the check's record, never into the
  `tail`, which also reaches a sub-agent's retry prompt, nor into ccx's receipts: `check.tree_job` in `run.json` (also
  for `ccx merge`'s checks), `check_result.tree_job` in the relay record file and `check.tree_job` in the `q_accept`
  ledger event (relay and `q accept` now keep the check's `tree_job` there, so those records also gain it where the
  Windows Job Object or the Linux look could not be used; what `ccx relay continue` and `ccx q accept` print stays
  without it). The list may hold a process the check did not start (so the count may also be too high), so check the
  start time and name before ending any. How: every check's environment carries a new random `CCX_CHECK_TREE` value
  (appended after a colon when one is already there), and after a timeout or stop ccx reads `/proc` for at most 2
  seconds, read only, for processes started since the check began that still carry it and are not in the process group
  the kill was sent to. Costs: a timeout or stop can take up to 2 seconds longer; the check sees one more environment
  variable, different every run; ccx reads the environment of the same user's processes started during the check. A
  normal end reads only the root's start time and, once per ccx process, whether `/proc` is its own. Where `/proc`
  cannot be read as ccx's own (another pid namespace, no `NSpid` before Linux 4.1, no `dir_fd`), nothing is looked at,
  the `tail` is as before, and `check.tree_job` says why on every check. Windows and macOS are unchanged. Nothing was
  removed.
- Reading a lead's session (Claude Code, Codex, dsh) for the shared work context, `peek` and hand-offs, and the Codex /
  Claude quota readings, cuts lines at "\n" only (`memory.log_lines`). An event whose text held U+2028, U+2029, U+0085
  or a similar character was read as two halves and silently dropped; it now reads whole (#1016).
- A session line that is valid JSON but not an object (`[]`, `"x"`, `3`, `null`) is skipped like a damaged line instead
  of raising `AttributeError` and failing the whole read (#1019). No command, option or output format changed.
- fix: a byte that is not UTF-8 in the hand-written quota notes file (`daily/quota-notes.jsonl`) or in the archive log
  (`archived.jsonl`) no longer makes the whole file unreadable (`UnicodeDecodeError` out of `ccx report --daily
  --quota-events` and the archive commands). Only the line with the byte is a damaged record: `load_notes` counts it in
  its bad-line count, `archive._entries` skips it, and its content is never printed. A leading BOM in the notes file is
  still accepted. Same method as #1000 (`read_log_text`, `log_lines`, `loads_line`); neither reader writes the file
  back, and ordinary files read exactly as before; the one difference is that lines are now cut at "\n" only, so a valid
  record with U+2028, U+2029 or U+0085 in its text reads whole instead of being split into two bad halves (#1017).
- `ccx report`, `ccx stats --summary`, the `ccx lead` list and `ccx trial report` now count Codex's compressed session
  files (`rollout-*.jsonl.zst`) when the machine can decode zstd (Python 3.14+ or Node 22.15+), so a 30- or 90-day
  window can show more tokens and AE$ than before. Each file is decoded once and its usage cached in
  `<hub>/ccx/codex-zst-usage/`. The first run after upgrading can be slow
  (`report` and `stats --summary` also read back to the earliest delegated run of the latest trial, past `--days`;
  each decoding call has its own 15-minute limit). Later runs skip the decoding, but every request counted is still priced one
  by one, so with a long history they stay somewhat slower than before. A Node too old for zstd counts as no decoder, though each of these
  commands still starts it once. Experimental; `CCX_ZSTD_DECODER=none` switches it off. Hooks and other readers do not
  decode. (#904)
- A trial report made after a Codex lead's session had been compressed left that delegated run out, or missed that
  lead usage, which favoured delegation. Those runs are measured again; one whose compressed lead session is not read
  in full stays under `unmeasured`.
- `ccx undo` and the other readers of an undo record now read a file name back correctly when the record was written by
  an older ccx under `core.quotepath=false` (non-ASCII characters left as they are inside the quotes, with an escaped
  double quote, backslash or control character) (#1005). Before, a name with a character from U+0100 up (e.g. Chinese)
  was read as a different name without an error; a name whose only non-ASCII characters were U+0080-U+00FF (e.g.
  `ä`) made the whole record unreadable, so `ccx undo` refused it, and now it is read correctly and `ccx undo` goes
  ahead. ASCII-only names and the other forms are read exactly as before.
- Fixed: `ccx report`, `ccx stats --summary`, `ccx lead` and `ccx trial report` look the routing skill file up once per call
  instead of once per priced request, so a window with ~90k requests takes about 2 s instead of about 15 s
  (measured on `ccx stats --summary`); the costs are unchanged and nothing is kept across calls or processes (#1030).
- `ccx mem compact` writes the snapshot's `seq` as at least the highest integer `seq` among the lines it leaves in the
  journal (a note without words, say), not only among the notes it folds. Before, removing such a line by hand let
  `ccx mem add` hand out numbers a session's cursor had already passed, and `ccx mem delta` missed those notes. Output
  is unchanged when no left line has a higher `seq` (#991).
  The cost: a left line mended by hand later is not shown by `delta` to a session whose cursor is below its number
  (`delta` starts at the larger of the cursor and the snapshot's `seq`) until the next `compact` folds it in; and a
  left line with a very large `seq` now puts that number in the snapshot, where deleting the line no longer undoes it
  (only editing the snapshot's `seq` does).
- Fix: a memory log line nested very deep (`json.loads` raises RecursionError) is now a damaged line like any other:
  skipped and left in the file as written, so `ccx mem add`, `mem delta` and `mem compact` no longer fail with a
  traceback (#1033). The conversion is in `memory.loads_line`, so every reader that uses it behaves the same.
- `ccx trial report` now says how many compressed Codex session files (`.jsonl.zst`) it could not read in full
  (#904). A delegated run without a `lead_session`, or a helper session's file that was only partly read, left no
  trace in the output before. The count is the new field `codex_compressed_unread` (a file in several runs' windows is
  counted once; only Codex-led runs read Codex files) and one extra line under `--markdown`; both appear only when
  the count is above 0. The field name and the "could not be read in full / were not read" choice are those of
  `ccx report`; the rest of the line is worded for the trial. Nothing existing changed; a run whose own lead file was
  not read is still `unmeasured` (and that file is counted too). `ccx report` nests the whole trial summary under
  `trial` in `summary.json`, so that object can now carry its own `codex_compressed_unread` (files since the trial's
  runs started), apart from the top-level one (the report's window).
- Fix: the page's "Undo this run" preview no longer decodes file names from `ccx undo` a second time; a file whose real name
  starts and ends with a double quote is compared and shown as it is (#1034).
- undo: `ccx undo --piece` no longer un-quotes the file names a second time when it picks the ones that belong to a
  piece. The names come from `git ... -z` and are already real; a name that really starts and ends with a double
  quote used to be read as a C-quoted one and could be matched wrongly. Nothing removed, no default changed (#1039).
- Compressed Codex sessions (#904): when a Node fails its own check in a later decoding batch, what this process already
  read (in memory or from the cache) is still counted by the following `codex_events` calls (e.g. the per-run calls of
  `ccx trial report`); only the files really not read are reported as not read.
- Side effect: once anything compressed was read in a process (decoded, or taken from the cache), the closing note of
  `ccx report` / `ccx trial report` says the files "could not be read in full" instead of "were not read", also when the
  Node was too old from the start but the cache held older results. `has_codex_session` now answers from the records it
  just read (all "no decoder" means not there), so a lead whose old file could not be read stays unmeasured; the shortcut for a decoder that has
  worked applies only while the decoder is still usable (a Node that failed its check later does not count).
- `ccx doctor` (the health check step of `ccx setup` calls it too): the `zstd decoder` row now makes one trial start of
  Node (no session file read, waits at most 8 s for an answer, only when Node would be used) and says when Node cannot read zstd and why (#904). `decoder_available()` and `describe()` still
  start no process; the row stays `info`.
- Docs: STATUS (EN and ZH) brought up to 2026-12-11: what merged since 12-10, the maintainer's two 12-11 decisions (compressed
  Codex sessions read by default, #904; Linux check leftovers reported not ended, #959), the default and behaviour
  changes among it, the next three, known issues and pending personal checks; replaced text moved to the status
  archive. No code, test, command or option changed (Refs #540, #528).
- `ccx undo <run> --apply` is now refused while the run, or a run that goes on from it (a resume or review fix
  round), is running, before any file is looked at or touched; it exits 2 like the other refusals and says to
  `ccx stop` the running run first (it usually closes a record whose ccx process is gone too; a case it does not is
  #1045). The dry run still works and adds `apply_blocked` saying so. This is what the page's Undo button already
  did (#888). A script that ran `undo --apply` on a running run now fails until the run is stopped.
- `ccx stop`, the sweep behind `ccx show` / `ls` / `stats`, the session-busy check of `ccx resume` and the fix-round wait
  no longer take a run's ccx process for alive just because its process number is. A run record now keeps
  `ccx_start` and `pid_start` (when its ccx process and its sub-agent started: Windows creation time, Linux boot id +
  pid and time namespace + start ticks). Only when both can be read and differ is the number taken as reused: the record is then
  closed as `stopped` / `interrupted` as before, and `ccx stop` does not end a sub-agent pid that is no longer the
  recorded one. Unreadable, missing (records written before this), macOS: unchanged. No new command, option or setting;
  `ccx stop` on a normal run answers as before. A record from another machine is still judged by its number alone.
  On Linux nothing is read unless /proc is this process's own pid namespace's. (#1045)
- `ccx stop` no longer closes a run that is still preparing as `stopped`. A run record is written before the sub-agent
  starts, and `ccx_pid` / `pid` only when it does; a `running` record with neither is now judged by its heartbeat
  (`beat` / `run.json` newer than 10 minutes, the sweep's rule), not by the missing pid: `ccx stop` writes the request
  and answers `requested: true` (exit 0), and the run stops once its preparing steps are done, before it starts the sub-agent, as `user_stopped`. A record
  nothing has touched for 10 minutes is still closed by `ccx stop`; an old record with a `pid` but no `ccx_pid` behaves
  as before. `execute` also starts no process when `stop.request` already exists (a stop that landed between the
  attempt loop's check and the launch). No new command, option or setting; receipts keep their keys. (#1046)
- tests: `test_stop_preparing_1046.py`, including the #1045 / #1044 chain end to end (a reused `ccx_pid` -> `undo
  --apply` refused -> `ccx stop` closes the record -> `undo --apply` works).
- `ccx stop` on a run whose record is not written yet (its id is already out: `ccx run --bg`, `ccx resume --bg`, the
  `live` column of `ccx q ls`) now leaves the stop request and answers `requested: true` instead of `no ccx run`; the
  run starts no sub-agent (#1049).
- A run now writes its `beat` heartbeat from the moment its record is first written, not only after the undo snapshot and
  the check baseline. Before, a preparing step slower than 10 minutes (a huge repository with the check baseline on, a
  slow git clean filter, a hanging git) let the sweep and `ccx stop` close a live run as `interrupted`; the run then
  started the sub-agent anyway, its own closing found `final.lock` taken, and the record stayed `running` for good
  with the sub-agent's spend never counted. The heartbeat thread (named `ccx-beat-<run_id>`) now ends on every way out
  of `run`, including an exception before the sub-agent starts and Ctrl+C, where it used to keep the record looking
  alive for as long as the process lived (for example in `ccx q run`). A run whose `final.lock` is already taken before
  its first attempt (closed by the sweep or `ccx stop` while it prepared) starts no sub-agent and returns the record
  that writer wrote. Tradeoff: a ccx process that is still there but stuck keeps its run alive; end that process, and
  10 minutes later the sweep / `ccx stop` closes the record. No new command, option, setting or environment variable;
  no record field changes meaning (`ccx_pid` is still written when the sub-agent starts). (#1050)
- tests: `test_beat_while_preparing_1050.py`.
- Appending to the ledger (`ledger.append`, `ledger.append_event`: every run row and every verdict, undo, merge, ... event) now
  first checks that the file ends in a newline and writes one if it does not. Before, a ledger whose last line was cut
  off (killed mid-write, disk full, edited by hand) or complete but without its newline got the next row glued onto it,
  and both became unreadable. The cut-off line stays as it was and is skipped when reading, as before. The ledger uses
  the same kind of OS file lock as the ability table, in its own file `ledger.lock`. The lock covers the newline check
  and both writes. Same fix as #987 for the board and journal. No new command, option or setting. The ledger format
  and the bytes written after a normal ending stay the same. If the lock is still busy after 10 seconds, ccx checks
  the newline and appends without the lock, then warns on stderr. Concurrent writes can overlap in that case. (#1056)
- tests: `test_ledger_append_newline_1056.py`.
- The fix round ccx starts after a review now keeps `--no-escalate` of the run it fixes. Before, it fell back to
  `[defaults] auto_escalate`, so a failing fix round could move to a stronger model the call had not asked for. This
  also covers the fix round of a `ccx batch --merge` run, which never escalates, and of a run a board message
  resumes (`ccx say --resume`), which never escalates either (#1058).
- `ccx q`: a piece whose sub-agent reports `status=partial` is no longer recorded `done`, so what depends on it does
  not start (#1053). It is `blocked` with `why: "partial"`; `q run`, `q resume` and `q ls` say so and name the next
  step (`ccx resume <run>` or finish it yourself, then `ccx q done <id> --ok 1`). `q resume` writes a finished partial
  run back this way instead of dispatching it again.
- What follows from a partial piece no longer being `done`, the same as for a failed or blocked one: pieces that share
  a file with it are no longer held (before, one in a worktree, or any under `--gate`, held them until accepted), so
  they can start from code without the missing part; `q run` / `q resume` stopped by quota or auth backpressure exit 2,
  not 0, when it is what is left open (`ccx run`'s exit code is unchanged); and `q accept` refuses its worktree
  (`it is blocked, not done`) until `ccx q done <id> --ok 1`.
- `ccx autonomy merge` (the L2 auto-merge, off by default) now refuses a worktree that changed after its run's check.
  A `--worktree` write run records the tree its check left (`checked_tree`, the existing `full_tree` snapshot), and only
  if it is still the same when the run closes, after the review; the preview and `--apply` (again right before it
  commits) compute it once more and refuse when it differs or when the record has none, which includes every run made
  before this change. Changes under an unignored `.ccx/` are not in that tree but `git add -A` would commit them, so they
  are refused too. So is a run whose sub-agent reported `partial`. Ignored files and a submodule's uncommitted files
  are not compared; those submodule files are not committed either (`git add -A` records only the commit the submodule
  points to). A review after `ccx resume` still sees only the resume's changes when the worktree was edited outside a
  run (#1071). No new command, option or setting. (#1054)
- The working-tree snapshot (`full_tree`, also behind `[review] fix_rereview = "focus"`) no longer misses a same-size
  edit made in the same second git indexed the file (its throwaway copy of the index now keeps the index's mtime), and
  no longer fails when the worktree has an ignored `.ccx/` folder.
- tests: `test_autonomy.py`.
- An independent review whose reviewer did not finish (its result `status` is not `done`, for example `partial`) can
  no longer certify a run. Before, a reviewer that ended `partial` with a summary starting `REVIEW: pass` was recorded
  as `verdict=pass` and the receipt headline showed DONE, because `review.verdict()` read only the summary. Now the
  review record carries the reviewer's `status`, and a verdict that would have been `pass` is recorded as `unclear`
  (the same value as a summary with no `REVIEW:` line) when the status is not `done`; the original summary stays in
  the record. The problems an unfinished reviewer already named still count: `REVIEW: issues` stays `issues` and
  starts the fix round as before. In `[review] mode = "tests"` the review runs on as before, each reviewer call
  records its `status` in `reviewer_calls`, and a result that would have been `pass` becomes `unknown` (with
  `reviewer did not finish ...` in `unknown_reasons`) when the reviewer did not finish writing the tests or
  confirming the failures; a failure it confirmed still blocks. A reviewer that finishes (`done`) is judged as
  before. The choice of the next candidate reviewer is unchanged (only a reviewer that did not run is replaced). No
  new command, option, setting or environment variable; `ok` and the exit code keep their meaning. (#1055)
- tests: `test_review_partial_1055.py`; the fake test reviewer gained a `FAKE_TEST_PARTIAL` scenario.
- New setting `security.allowed_models` (#1059, step 1 of 7): a list of `agent:model` texts, default `[]` (no limit).
  `ccx config set security.allowed_models "codex:a;codex:b"` sets it and `""` clears it; a three-part entry
  (`agent:model:effort`), an empty agent or an empty model is refused. `ccx/allowlist.py` adds the pure judgement
  (`load`, `verdict`). Nothing calls it yet, so no run changes.
- `ccx q run` / `ccx q resume` now count a piece's cost as its whole chain (first run, its review, the review fix
  round, the re-review) when the budget is checked (#1061): the queue used to record only the fix round's own cost, so
  a piece that had gone over the cap still let the next one start. The chain total comes from the ledger (`cost_chain`)
  and is not rounded; a piece without a fix round is counted as before. `q resume` adds a chain once. A piece whose
  chain has tokens but no price is marked `cost_unknown` (shown in `q ls` and the `q run` result); what to do about
  an unpriced model is #1060's.
- A run whose sub-agent reported `status=partial` no longer counts as "right the first time", even when the lead
  accepted the work with `--ok 1`: `ccx way --stats` (and `ccx way`'s choice of who builds), the `ccx report`
  calibration and `ccx propose --stats` (`held_up`) read the run's own status (from run.json, so old records change
  too). From this version on these numbers get lower for history as well: first-time-right (`ccx way --stats`,
  also the UI table) and the calibration's "actual" go down, rework goes up, `held_up` goes down (the error rate is
  unchanged: it follows the final result); a builder whose
  first-time-right falls under 50% may now get a planner. `ccx ability` is unchanged (it already counted such runs
  as cost only), and what counts as "the work was done" (verdict `ok`, queue done, exit codes) is unchanged.
  Pieces in `ways.pieces` gain a `partial` key; no key is removed (#1069).
- `ccx verify RUN --ok 1` (also `ccx q done --ok 1`, the UI button, the verdict `ccx q accept` gives after merging,
  and `ccx verify --sample`) on a run whose sub-agent reported `partial` now teaches routing, splitting and the
  lead's estimate bias "not done right", like `--ok 0 --reason unfinished`, instead of "right" (#1069).
  What stays: `verdict.ok`, the queue item (done, what waits on it starts), the checkpoint step, the exit code and the
  keys of the answer. New: `run_status: "partial"` on the verdict and on the ledger `verify` row, and a `note` in the
  `ccx verify` answer. From this version on, the estimated success rate of the rung that ran such a piece is a little
  lower than before; it applies to verdicts given from now on, learning state already written is not rewritten.
  Verdicts on runs that finished `done` are unchanged. The reading side (`ccx way --stats`, the `ccx report`
  calibration) is a separate PR.
- `security.allowed_models` now takes effect (#1059, step 2 of 7). Before a start, the first rung (`--model`, `--tier`, routing, the model a resume keeps, a first rung `routing.strict_escalate` lifted itself) outside the list is refused with a `ModelNotAllowed` (exit code 3; with `--bg` the child ends as `kind: "refused"`, so `ccx show --wait` returns at once). A rung ccx adds to the plan itself (a climb, cheap-first) that is outside the list is taken out of the plan and said so in `rung_why.changes`; a plan left empty is refused. `--dry-run` shows a `model_allowlist` item when the list concerns the agents the plan uses, listing what the plan left out. Without the setting nothing changes.
- A second check just before the command line is built in `delegate.run` stops a rung that slipped past the plan (record: `model_allowlist {step, agent, wanted, why, action: "stop"}`); a model-unavailable replacement is picked only from the list; a quota fallback or capacity switch to a model outside the list is not started and the run record says which step wanted it. A capacity switch whose target is outside the list is not made at all, even where it would have been replaced by a listed model (on the safe side).
- A review fix round whose first rung is outside the list ends the chain with the review's result (`kind: "review_issues"`, the outer run's own exit code) and a `model_allowlist` item naming the fix round; it no longer raises out of `run()`.
- Not covered yet: the quota probe, `ccx relay continue`, a sub-agent's own sub-agents, and the one `contract_semantic` call that only evaluations use. An independent reviewer outside the list is not started (no other reviewer is chosen in its place). Multi-step commands (`way`, `batch`, `discuss`, `q run`) do not check ahead: they stop at the step that wants an unlisted model. Automatic routing may pick an unlisted model, and the whole run is then refused instead of re-picking.
- `ccx q`: a piece whose sub-agent reported `status=partial` (`blocked`, `why: "partial"`) now holds back the pieces
  that name a file in common with it (`files`, no `--dep` needed), in the project folder, in a worktree and under
  `--gate`, until you settle it (`ccx q done <id> --ok 1`) or it is run again and finishes (#1079). This corrects the
  #1064 note, which said such pieces are no longer held: that is still true for a `failed` piece and for one
  `blocked` for any other reason, but not for a partial one. `q ls` shows a held piece as
  `waits on <id> (only part done: see its line)`; `q run` lists it under `waiting` (with `partial`) and keeps it in `open`, so the queue is
  not reported as finished. For a partial piece whose work sits in a worktree, `ccx q done <id> --ok 1` already
  releases the pieces waiting on it (as a verdict on a worktree piece always has), so land its branch with
  `ccx q accept <id>` before the next `ccx q run`; the hints say so.
- `ccx autonomy merge --apply` (the L2 auto-merge) now checks the commit it just made, not only the working tree it
  looked at before committing: the committed tree's id must equal the run's `checked_tree` (the working tree as the
  check left it, new untracked files included, ignored files and every untracked `.ccx/` file left out, a tracked
  `.ccx/` file kept as indexed). Anything else, including a write to a `.ccx/` file in the window, merges nothing: the
  reason is printed (a different one when git cannot read the commit at all) with the same next step as the earlier
  check, and the commit stays on the branch (nothing is rolled back or deleted). What is merged is that commit's sha,
  not whatever the branch is at by then, so a commit added to the branch afterwards is not carried along; the commit
  must have exactly one parent, the HEAD read before committing (asked of the commit itself), so a commit that came and
  went in between does not bring its history in, and an unfinished merge state left in the worktree is not merged
  automatically. The commit step no longer ignores a failed `git add -A` (it stops and says so), no longer lets
  `status.showUntrackedFiles=no` hide new files from it, and always gives a non-empty reason when it fails (a hook
  that fails without output used to read as success to some callers). `ccx q accept` shares the commit step and gets
  all of these: `git add -A` failing, `git status` failing, HEAD unreadable (before or after the commit) or a commit
  failing without output is now an error (nothing merged) instead of carrying on; untracked files are committed
  whatever `status.showUntrackedFiles` says; a commit that appeared on the piece's branch while its worktree was being
  committed is an error too. Its merge itself is unchanged (still by branch name). No new command, option or setting.
  What this guarantees is the merged content being the one the check saw; commit history is not compared (the run
  record holds no branch position from the time of the check), so a commit added to the branch before the last
  comparison that leaves the content as it was still goes into the history with the merge, and after a refusal for
  "the branch moved" a second `--apply` with the same content goes through.
  Known limit: the stretch between the check returning and its fingerprint being taken is still open (closing it
  takes running the check and review on an immutable snapshot). (#1077)
- tests: `test_autonomy_commit_window_1077.py`.
- Fix: a ledger line that is valid JSON but not an object (`[]`, `3`, `null`, `"x"`) no longer makes the whole
  ledger unreadable. Readers skip it without printing it, `ccx doctor` adds one `ledger` WARN row ("unreadable lines: N")
  only when there are such lines (the exit code is unchanged), and `ccx repair` reports a new `unreadable_lines` count
  and writes those lines back unchanged. Blank lines are not counted; a line with a number too long for Python's
  integer-digit limit counts as unreadable (#1057).
- Fixed: a log line holding an integer of more than 4300 digits (a plain `ValueError` from `json.loads` since
  Python 3.11) no longer makes the board, the memory journal and its archive, the session archive log, `mem` use
  report or `improve list` fail as a whole; only that line is skipped, like any damaged line (#1087). The per-line
  parsers of the usage files, relay usage and the agent adapters skip it too; so do the first-session-id check on a
  running sub-agent's stdout (such a line used to kill the child and crash the run), the JSON-in-final-answer
  parser, and the Codex session-file readers (`codex_children`, `codex_threads`).
- `ccx q ls`: the line of a piece that is only part done now gives the same next step as `q run` and `q resume`:
  `ccx resume <run> "what is left"` (the task text is needed, `ccx resume <run>` alone exits), and for a worktree piece
  `ccx q done <id> --ok 1` and `ccx q accept <id>` in that order (#1080). This corrects the `ccx resume <run>` wording
  of the #1064 note and of `skills/agent-delegate/references/three-way.md`.
- `ccx q ls` and the `ccx q run` summary now show a failed or blocked piece (a partial one included) that left changes
  on a worktree branch: its branch, worktree and how to go on (look, `ccx resume <run> "what is left"`, or remove the
  worktree). `q run` lists them under a new `unfinished` key; `unmerged` still lists done pieces only and
  `ccx q accept` still refuses a piece that is not done (#1070).
- Fix: the review fix round now keeps the first round's `--no-subagents`, `--subagents N`, `--budget` and `--mcp`
  (they fell back to the defaults, so a `ccx batch --merge` run, which starts no sub-agents, got a fix round that could).
  `--parallel` is not passed on (it only adds a sentence to the brief); `ccx resume` is unchanged (#1068).
- `ccx repair --apply` now rewrites the ledger while holding `ledger.lock` (the lock rows are appended under), so a
  row another ccx process appends between repair's last read and the replace is no longer lost. Limit: an appender
  that gave up on the lock and wrote without it can still be lost, or leave a cut-off line, if it lands between the
  rewrite's second read and the replace. For an appender that waited out the 10 s timeout, that needs repair to hold
  the lock longer than 10 s. For one whose lock file would not open (the new fallback below, which does not wait),
  landing in that window is enough. Reading the `run.json` files and
  working out the new rows still happen before the lock. If the lock cannot be had (busy after 10 s, or the lock
  file cannot be opened), nothing is rewritten (the ledger and every `run.json` stay as they were): the result says
  `locked: true` with a `note` and a `next` line, and the command exits 1; run it again. The dry run takes no lock
  and is unchanged (#1065).
- A ledger row is also appended without the lock when the lock file cannot be opened (before, only a 10 s timeout
  fell back; an open error lost the row). The note it prints on stderr no longer raises when stderr is closed or
  broken; the row is already written by then (#1065, follow-ups of #1062).
- `ccx autonomy merge`: when the content fingerprint cannot be taken (no space for the throwaway index, an unwritable
  temp folder), or the size of the change cannot be measured (`_numstat` builds a throwaway index too), the merge is
  refused like any other case ("cannot tell whether the content changed since the check" / "cannot measure the
  change"), with the read error named, instead of raising. A preview and `--apply` both refuse and commit nothing.
  Where the size could not be measured `lines` is 0 and `files` is `[]`, with no misleading "nothing changed".
  Interrupts (`KeyboardInterrupt`, `SystemExit`) still get through. (#1078)
- Fix: `ccx q resume` could take a piece's first run for its last one. `item_runs` sorted a piece's runs by run-folder
  name (whole seconds plus 4 random digits), so a first run and its review fix round begun in the same second came out
  in either order, and the piece was put back to todo instead of being written back as finished. It now sorts by the
  record's own start time (`ts`), then by the run another one points to (`review_of`, `resumed_from`), then by id (#1095).
- `ccx repair` no longer fails when a run's `run.json` is valid JSON but not an object (`[]`, `3`, `null`, ...):
  that run is skipped like an unreadable one and the others are counted as usual, in the preview and with `--apply`
  (#1082).
- `ccx autonomy merge`: when the throwaway index used to measure the change fails at `read-tree` or `add -A`, the
  change now counts as "cannot be measured" and is refused, instead of a possibly too small line count being used
  (#1096).
- Fix: the review fix round and `ccx resume` now keep the lead conversation (`lead_session`) in their record and ledger
  row (it was empty, so the by-lead totals and `session_runs` missed that round). A resume records the lead conversation
  it was started from, else the one of the run it continues (#1092).
- The next `ccx run` from the same lead conversation now joins the sub-session of the fix round or resume (it used to
  join the first round's), and their `continue_depth` is that of the run they follow up, so the five-tasks-per-session
  cap is not reset by them.
- `ccx repair` no longer fails on a `run.json` it cannot read or whose fields have a shape its loop cannot handle:
  an over-long integer, bytes that are not UTF-8, `attempts` that is not a list of objects, a non-numeric `ts`,
  an `ae_usd` that is not a number, a `session_id` that is not a string, a `usage` or `codex_total` that is not an
  object or holds a non-number where the loop reads a count. That run is skipped and its file left alone, the
  others are counted as usual, in the preview and with `--apply` (#1102). A run without `run_id` is not skipped:
  it still counts for later runs of the same session, it just is not rewritten itself (it cannot be matched to a row).
- Fixed: a line of sub-agent output that is valid JSON but not an object (`[]`, `3`, `null`, `"x"`, `true`) no longer
  fails the whole run. The first-session-id check on the running child's stdout and the whole-output fallback of the
  Claude parser used to call `.get` on it and raise `AttributeError`; such a line now counts as "not an event" and is
  skipped (#1099). The Codex, DeepSeek and Gemini parsers only read lines starting with `{` and were not affected;
  the template for new adapters (`ccx/agents/_template.py`) skips such a line too.
- `ccx autonomy merge --apply`: right before `git merge` (after the worktree commit) it looks at the project again; if
  the checked-out branch changed, that branch's tip moved, or tracked files got uncommitted changes since the first
  look, nothing is merged and the reason is listed (the worktree's commit stays on the run's branch). What is asked
  about the commit only (is it already in the branch, was it merged anywhere before) is asked before that look, so
  the window that remains is from that last read of the branch name to `git merge` itself: `merge_branch`'s own
  `rev-parse` and the start of git (one git process after the name was read, two after the tip). After the merge,
  where it landed is read from the merge commit (its second parent is the merged commit; a merge commit of it that
  existed before is never taken for this one; the local branches that contain it), not from what is checked out by
  then. `head` is that merge commit and `from` its first parent (also what `undo` resets to), or `null` when git
  cannot show one merge commit. If it landed somewhere other than the confirmed branch or tip, the result carries a
  `warning` (naming a protected branch when it is one, listing every branch when there are several) and `into` is
  the real branch; there is no `undo` key then (the warning says which branch to check out before undoing), and the
  ledger row and `merge.json` carry `confirmed_into` and `off_target: true` (only in that case). When git cannot say
  where it went, `into` is `?`. When `git merge` made no new merge commit (the project had been switched to a branch
  that has the commit already), nothing is reported as merged and nothing is written: `merged: false` with the
  reason, exit code 2 (#1086).
- `ccx autonomy merge`: a commit that is already in the project's branch (for instance a second `--apply` of a run
  that started from the upstream) is now refused with the reason, both in the preview and with `--apply`, with
  nothing written to the ledger; the exit code is 2 for both (it was 0: the preview showed it as mergeable and
  `--apply` reported `merged: true` although `git merge` had said "Already up to date"). When git cannot answer
  whether the commit is already in the branch, or whether it was merged anywhere before, nothing is merged either
  (the reason is listed, exit code 2) (#1086).
- Fix: a board message answered in a seat's sub-session (a side answer) no longer zeroes the seat's task count: its
  record keeps `continue_depth` of the run it answers in, so `find_seat` sees the same depth as before the answer and
  the 30-tasks-per-session cap holds (#1105).
- Fixed: the quota readers no longer raise `AttributeError` when the Claude output has a line that is valid JSON but
  not an object (`[]`, `3`, `null`, a string), or when `rate_limit_info` / `unifiedWindows` is not an object. This
  covers the quota probe, the quota-stop evidence and `ccx quota --backfill`. Such a line or field now counts as "no
  information" and is skipped; a probe that reads nothing still reports `readings: 0` as before. The probe also runs
  on its own when a reading is stale (at the start of a delegation, in `ccx route` and `ccx plan`), so this was not
  limited to `ccx quota --probe/--refresh`. The Claude parser reads the event itself when `rate_limit_info` is a
  string or list (#1109).
- Fix: the offline eval scripts (`scripts/eval/`) no longer crash on a `run.json` or result line that is valid JSON but
  not an object. A new `offline_common.load_run` (raises `ValueError` for a non-object) is used by the run.json
  readers `b1_skip_count.rows`, `c3_check_reuse.run_rows` and `offline_common.hub_runs`, which already skip a
  `ValueError` silently (not counted); `fixround_replay.load_runs` skips the file; `common.read_jsonl` drops the
  line and says on stderr how many it skipped; `offline_common.read_jsonl` skips it like a bad line. Because
  `r3.py rescore` rewrites its whole results file from what `read_jsonl` returned, it now refuses (stderr, exit 1,
  file untouched) when the file has a non-object line instead of deleting it. `offline_common.load` is unchanged,
  so `c4_must_filter` still accepts a list-shaped rows file. No evaluation's numbers or method change (#1100).
- `ccx run --max-usd` with an attempt that used tokens but has no price: the run goes on as before (not stopped), but
  the receipt now carries `max_usd_unpriced` (`cap`, `known_usd`, `unknown_attempts`, `note`) and the recap and the
  terminal summary a note, and `--dry-run` shows `max_usd_unpriced` (`cap`, `unpriced`, `note`) when a rung of the
  plan has no price. `known_usd` is the number the cap compares (earlier rounds of a fix-round chain, this run's
  attempts and its review); `unknown_attempts` counts the same scope, the review's own attempts and earlier rounds
  included (a review with an unpriced attempt records `review.usd_unknown`). An attempt that reported no usage
  (never started, refused, timed out) is not counted. The key shows only with a cap and an unknown cost, and the
  one-line view keeps it; otherwise the output is unchanged (#1060).
- `--max-usd` help says an attempt that used tokens but no price could be worked out for counts as unknown, not
  stopped. "Used tokens" means some usage number above 0 (`learn.used_tokens_unpriced`); the unknown count of the
  `review.mode = "tests"` reviewer is included too, and `review.usd_unknown` is written only when a cap is set.
- Price for `gpt-6.3-astra` added to the routing priors (standard tier, 8 / 0.40 / 40 USD per 1M tokens; OpenAI
  pricing page, checked 2026-12-12). Side effects: the daily spend check (`daily_usd`, `_within_budget` in
  `ccx/plan.py`) no longer refuses this model for having no price, and a lead running on it is priced by its own price
  instead of the reference model's in the small-task estimate.
- `ccx repair` skips a run whose ledger row cannot be re-made, or whose usage step fails, instead of failing the whole
  command: a `route`, `result` or `subagent_switches` that is not an object, an attempt without `seconds`, a cost
  without an `agent`, a `model` that is not a string, an infinite token count. That run's `run.json` and ledger row
  are left as they were, the others are fixed as usual, in the preview and with `--apply` (#1111). A run nested so
  deeply that it cannot be copied may also be skipped. A `run.json` that cannot be read at all (bad JSON, nested too
  deeply to load) is skipped as before.
- The output gets `skipped_runs` (only when above 0). It counts two kinds of run: one whose usage step failed, and
  one whose ledger row could not be made. A `run.json` that could not be read is not counted.
- A run skipped only because its ledger row cannot be made still passes its session's running total on to the later
  runs of the same session, so the next run is not charged its usage. A run whose usage step failed does not.
- A wrong `[billing]` setting is not taken for a bad run: the preview goes on and `--apply` fails with the config
  error as before.
- Roadmap (EN and ZH): recorded the 2026-12-12 plan change after a whole-project audit by Codex — reliability fixes come
  before the pipeline's execution step, plus the maintainer's four decisions and what is not being done (Refs #528).
- `ccx way` also gives the whole task's cost in `cost_chain` (#924) when ccx started runs that are not a listed step
  (in `solo`: a review, the round before a review fix). `usd` and every other field are unchanged, and nothing is added
  when the steps are all there was. Attempts with no known price are counted in `cost_chain.missing_cost_n` (`ae_usd`
  is then a floor, `null` when none is priced). At a terminal one plain line says so after the JSON.
- `ccx autonomy merge` (the L2 auto-merge) now takes only a branch that grew straight from where its run started;
  anything else goes to the person, with the reason and the commands to look at the result and merge it by hand. The
  branch and its commits stay as they are. Three things are refused:
  - a branch with merge commits that the project's branch does not have: what came in with one is not easy to review
    in a diff;
  - a branch that was moved onto another commit since its run started (a rebase, say), or a project that is on a branch
    without the commit the run started from: what was reviewed and what a merge would bring in are then not the same
    changes. The start is the one recorded by the first run of a resume chain, when it made the worktree (`undo.json`,
    or `base_sha` for `--base upstream`), also when a resume works on a branch of its own name; without a readable
    record of it, or in a worktree another run made, the run is refused too;
  - a run resumed after ccx merged its branch once, when the start recorded for that run (its own `undo.json`) is not
    the merged commit, or cannot be read: again not the same changes. So these are merged by hand: the sub-agent of
    the merged run (the first one or a resume) had committed all of its work itself, so ccx had nothing to commit at
    that merge; the worktree was edited or committed to between that merge and the resume; it had untracked files that
    are not ignored when the resume started.

  What git cannot answer counts as a refusal, and a branch with no commit in common with the project's says so instead
  of giving commands that cannot work. The check (without `--apply`) and the merge give the same answer. Merged
  as before: a branch with ordinary commits, whatever the project's branch got meanwhile; a resumed run, also after
  ccx merged its branch once, when ccx committed the work at that merge and the worktree was left as it was until the
  resume; a `--base upstream` run once the project has pulled. No new command, option or setting, and no newer git
  needed.
- tests: `test_autonomy_merge_commits.py`.
- `ccx verify RUN --ok 0`: a run whose sub-agent said done but whose check failed already taught routing "not right"
  when it ended; verify now counts the failed check when working out what was learned then, so `--ok 0` no longer
  teaches the same failure a second time. Records without a `check` field behave as before (#1123).
- `ccx way --stats` gives each cell (and each tier in it) two more numbers (#1101): `first_right_strict`, the share
  of judged pieces that were right the first time and whose first run did not itself end failed or blocked (`ok` false,
  or its acceptance check failed; quota, login, environment, timeout, stop and a broken check do not count), and
  `first_right_dropped`, how many pieces that left out compared with `first_right`. `first_right` and every other
  field are unchanged, and routing, calibration, `ccx ability` and the UI still read the old numbers. An empty cell
  gives `null` and 0. Each row of `ways.pieces()` also has `opening_failed`.
- `ccx way --stats`: `first_right_strict` and `first_right_dropped` (#1101) now also leave out a piece whose run had an
  attempt before the last one that did not get it done itself (#1121): that attempt's `ok` is false or its acceptance
  check failed, and not for quota, login, environment, timeout, stop or a broken check. Whether the same model tried
  again or another took over does not matter; a piece that is both opening-failed and has such an attempt is counted
  once. An attempt where the agent itself said failed or blocked is not recorded per attempt, so it is not seen.
  `first_right` and every other field are unchanged. Each row of `ways.pieces()` also has `attempt_failed`.
- relay: the handoff packet's `git` now records the current `branch` (`(detached HEAD)` when detached; left out when it
  cannot be read). `ccx relay continue` prints `branch_at_capture`, `branch_now` and `branch_changed` (`true`, `false`
  or `"Unknown"` when either side has no branch) and names both branches in the new lead's prompt. A different
  branch is only reported, never a reason to refuse; `workspace_changed` and `changes_observed` ignore the branch, so
  their values are unchanged (#1133).
- `ccx autonomy merge` (the L2 auto-merge) no longer brings in changes a resumed run's review did not look at (#1071):
  a run that went on in a worktree is merged only when the start it recorded (its own `undo.json`, which its review
  counts from) is where the branch started, with nothing uncommitted and no untracked file then. Anything else, or a
  record that is missing or unreadable, goes to the person, with the reason and the commands to merge it by hand: the
  worktree was edited or committed to since the run before (a new file git does not ignore counts too), another task
  was done in the same worktree, the session answered a board message there (`ccx say --resume`), ccx had committed the
  work without merging it, or the run before was cut off and the branch has new commits. Merged as before: a first run,
  resumes with nothing in between, ccx's own fix rounds, and a run that goes on after ccx merged the branch once (as in
  #1122). The advice in "the worktree changed after the run's check" now says that a resume does not make such a run
  auto-mergeable; where only the project got in the way of the merge, or git could not read the commit's content just
  then, the refusal says to run `ccx autonomy merge` again. No new command, option or setting.
- tests: `test_autonomy_resume_review_base_1071.py`.
- `ccx way --stats`: a run that `security.allowed_models` stopped before any attempt started (record kind `refused`) is
  the settings' doing, not the agent's. It no longer counts as an opening run that failed, so `first_right_strict` and
  `first_right_dropped` (#1101) are not changed by it any more. `first_right` and every other field are unchanged;
  learning (`learn.record_outcomes`) was already not affected, because such a run has no attempt to count.
- `ccx way --stats` / `ways.pieces()` no longer raise when a run record's `attempts` is damaged (not a list, or items
  that are not objects): such a record keeps its row with what can be read, and normal records come out as before (#1131).
- `security.allowed_models` also reads the model arguments written by hand into `[permissions].<cli>.<mode>` and `[providers].<name>.args` (#1081, follow-up of #1059). When the list limits that agent and one of those two settings passes a model argument (`--model X`, `--model=X`, `-m X`, Claude Code's `--fallback-model`, Codex's `-c model=X` / `--config model=X`) that is not listed, the attempt is not started; the reason names the setting and how to fix it (the run record carries the same `model_allowlist` item as other stops). A listed model starts as before. With no list, or for an agent the list does not limit, no argument is read and nothing changes. Each adapter declares the spellings its CLI knows (`Adapter.model_args`); not read: a model set through `--settings` (a file or inline JSON), `--patch` or `--profile`; a model in an environment variable (for example `[providers].<name>.env`); prefixed config keys (`-c profiles.<name>.model=...`, `-c profile=<name>`); Gemini's merged short flags (such as `-ym X`; not checked locally, gemini is not installed). No command, option or config key was added.
- `ccx repair` leaves a run alone, and counts it in `skipped_runs`, when a number in its usage is `inf`, `-inf`
  or `NaN`, or is a string, list or bool: any key of an attempt's `usage`, or `codex_total`. Before, a string (or a
  `NaN` in a key the loop does not read) made the whole command raise a `ValueError` (from the ledger row's sums),
  and `inf` or `NaN` could set the session's running total out of reach so that the later runs of that session were
  silently not re-counted; a list raised a `TypeError` and was already skipped, a bool did not raise. The other runs
  are fixed as if it were not there; its `run.json` and ledger row are not touched. A wrong `[billing]` config still
  raises as before. No command, option or config key changed (#1119).
- Fix: a queue piece whose run stops before it writes anything (the model list refuses its model, or any other
  error) is `failed` with the reason in `summary` and no longer names a run when the folder drawn up front is empty:
  `ccx show <id>` found nothing there, `show --wait` waited on it to the timeout, and `ccx q done` failed with "no ccx
  run". The empty folder is removed. A folder that holds anything (a record, or another file) stays and stays named,
  as before; a piece that ran before keeps pointing at its last run that has a record (#1141).
- Fix: `ccx quota --probe` / `--refresh` / `--backfill` no longer crash when a Claude window's `utilization` is
  text, a list, an object, a boolean, `inf`, `NaN` or an integer too big for a float: that window counts as
  "no reading" and the others are still kept; one invalid JSON line in a run's output no longer drops the quota
  readings of the other lines (#1115). The new line reader also skips a line nested too deeply; the other parsers
  of that output are #1148.
- `ccx autonomy merge --apply`: the `undo` it prints now names the branch the merge went into and the merge commit,
  and gives two lines to choose between, each one line joined by `&&` that starts with
  `git switch --no-guess <branch>` (#1125). The first, `revert --no-edit -m 1 <merge commit>`, loses no commit, also
  when the branch has new commits since; git then still counts the branch as merged, so merging it again later does
  not bring these changes back until the revert is reverted, and a conflict stops it (`git revert --abort`). The
  second goes back to before the merge with `reset --keep <commit before the merge>` and checks first that the branch
  is not past the merge commit: it stops at that check when the branch has commits after the merge (the first line's
  revert is one), and at its switch while the first line's revert is stopped on a conflict. Before, `undo` was one
  bare `reset --keep`, which acts on whatever is checked out when it is run and could drop later commits or move
  another branch. The `warning` of a merge that landed on another branch than confirmed gives the same two lines for
  that branch (several branches: with a placeholder to fill in, quoted for your shell).
- The `undo` and `warning` strings may be pasted whole into bash, cmd or PowerShell, so: a branch name that is not
  only ASCII letters, digits and `. _ / -`, or that starts with `-`, is not written into any command (the lines have
  `<branch>` to fill in); in the rest of the text such a name shows with every character other than a letter, a digit
  or `. _ / -` as `?`, and the exact name is the result's `into` (the confirmed branch's: `confirmed_into` in the
  run's `merge.json`); every line that is not a `git` command starts with `#`, a note line. This covers the warnings
  of a merge whose place git cannot confirm too. Only the printed text changed: `undo` and `warning` are still
  strings, `into` keeps the exact names, ccx runs nothing, and the off-target case still gets no `undo`. No new
  command, option or setting.
- tests: `test_autonomy_undo_1125.py`.
- `ccx repair` leaves a run alone, and counts it in `skipped_runs`, when its `ts` or one of its attempts' `ae_usd` is
  `inf`, `-inf` or `NaN`. Before, a `NaN` `ts` made the sort by `ts` unreliable, so the runs around it could be
  counted in the wrong order and a run that needed re-counting was silently left as it was; a non-finite `ae_usd`
  came out as `Infinity` / `NaN` in `ae_before` / `ae_after` (not valid JSON). The other runs are fixed as if the
  run were not there; its `run.json` and ledger row are not touched. A missing or `None` `ts`, `ae_usd: None`
  (cost unknown) and finite numbers are read as before, and a wrong `[billing]` config still raises. No command,
  option or config key changed (#1145).
- One rule for "this attempt's cost is unknown" (`learn.cost_unknown`, which wraps `learn.used_tokens_unpriced`): the
  attempt has no price (`ae_usd` None) and either used tokens (some usage number above 0), or ran (`started_at`, or
  `recovered`) and was not refused on the spot (kind `quota` or `auth`: the service turned the request away, so no
  model work was done; `model` is not in it, since the kind comes from keywords in the error text). `ccx way`'s
  `missing_cost_n` (a step's attempts, and `cost_chain` from the run records), the queue's unknown-cost mark and the
  `--max-usd` receipt (the reviewer's attempts too) now agree. An attempt that never started (a launch that failed,
  a `ccx stop` before launch) is not counted by `ccx way` any more, and a `usage` value that is text or NaN no longer
  counts in the queue. A `usage` that is present but not an object counts as unknown instead of stopping the queue
  or the receipt. The receipt and the queue now mark MORE than before: an attempt that ran but reported no usage (a
  timeout, a crash, a run that died, an overloaded-model stop, a successful run of a model with no price that reports
  0 usage) and has no price counts as unknown there, so the "cap holds for the known part only" note (reworded to
  cover this) shows up in more runs; the run still goes on as before; quota and auth refusals on the spot are not
  marked. Gap: a quota or auth refusal that came after the CLI had worked for a while, with its usage not read back,
  looks the same as one on the spot and is not marked. `missing_cost_n` is narrower than "`ae_usd` is None" in
  `ccx way` (the field was added in #925 and is in no release yet; its name and where it appears are unchanged, and
  the terminal "at least" line follows it). `cost_chain.ae_usd` null always comes with `missing_cost_n` of at least 1
  (counted by ledger rows when the attempts did not say, and without a run record by the row's own price, which can
  count an attempt that never started) (#1124).
- Fix: a Claude output line nested too deeply for `json.loads` (it raises `RecursionError`, not `ValueError`) no
  longer fails the whole `ccx run` (exit 3), `ccx quota --probe` or `ccx quota --backfill`: the adapter's parser and
  the two quota readers skip that line like any invalid line and read the others as usual (#1148).
- Fix: a ledger row or run record with an `inf`, `NaN` or too-large-integer number no longer makes `ccx report` raise
  (rows whose `ts` cannot be dated are left out), skews the daily cap in `spent_today` (such a row or amount is not
  counted), makes `repair` raise or write `Infinity` / `NaN` into the ledger (such a run, by `seconds`, `ae_usd` or
  `ts`, is skipped and counted in `skipped_runs`), or makes the token sums and `ledger.rows` raise (`inf` / `NaN`
  token counts are taken as 0) (#1151).
- `ccx q accept`: when somebody switches the project to another branch, or commits on the same branch, between the merge
  and the end of the joint check, the piece is no longer accepted, also when the check passed, and its merge is taken back
  (#1112). Before, it was accepted without a word, and a rollback was a `git reset --keep` on whatever was checked out
  by then: it could move another branch or drop somebody's commit. Now only the confirmed branch is moved, and only
  while it is still at that merge. The batch stops after it. Only edited or staged files: unchanged (accepted, and the
  batch stops).
- The rows of `q accept` can have `project_moved` (what happened), `warning` (what to do; notes start with `#`, a branch or
  file name that is not plain goes into no command) and `into` (the branch a merge went to when that is not the
  confirmed one). `rolled_back` and `rollback_failed` no longer mean only that the check failed; a `q_accept` ledger
  row can have the result `refused`, `project_moved`, and for a merge that went elsewhere `confirmed_into` and
  `off_target`, as `ccx autonomy merge` writes. Exit codes are unchanged; no new command, option or setting.
- `q accept` run again on a piece with no new commits, whose commit is in the branch already, no longer passes on a green
  check alone: when its changes were taken out again (a `git revert` leaves the commit in) or ccx cannot tell, it is
  refused with what to do, and what waits on it is not released. A branch in the middle of a rebase is left alone. One
  commit made by a `post-merge` hook counts as part of the merge (not more than one); when the check then fails, the
  merge is no longer reset away with it but stays, with the steps to revert it.
- Two short windows stay and are told afterwards, not prevented: a switch or commit right before `git merge` starts, and
  a commit while the piece is staged (during `git merge` or the taking back). No commit is dropped. About half a
  second more per piece on the machine it was measured on (Windows).
- tests: `test_accept_target_1112.py`.
- **Default behaviour change:** a run whose closer died after writing the final record and before its ledger row now
  gets that row, once, from the sweep behind `ccx stats` / `show` / `resume` / `q`, so stats and the spending caps count
  it (#1132). Only runs of the last 14 days closed by this version: `final.lock` now also names `host` and `start`, and
  an empty `final.row` is left in the run's folder once its row is written, so a row removed by hand does not come back.
  A hub copied without its empty files gets the rows of those runs written again where the new ledger lacks them.
  `ccx show <id>` adds `ledger_row_missing` when such a row cannot be written.
- A run's heartbeat now lasts until its ledger row is written, not until just before closing (#1132); a foreground run
  may print one more `still working` line while it closes.
- Fix: commands ccx prints for you to copy now work as printed. `ccx undo --piece` prints a command that runs for the
  default piece id `#1`; the pointer to a long board message keeps a thread name with spaces as one argument; the copy
  buttons of `ccx ui` keep review comments, summaries, file names and folders whole in bash, cmd and Windows PowerShell.
  A name that cannot be written that way is not put into the command (a placeholder, or where to read it); that includes
  a name with spaces in the JSON output of `ccx say` and `ccx undo`. On the page, a value with a backslash, such as a
  Windows path, is now in double quotes. Other ordinary names and text print as before, and what a page button runs is
  unchanged (#1161).
- `ccx autonomy merge`: a run record whose `resumed_from` is not a run id (a number, a list, an object, a name that is
  not one plain name) or whose `base_sha` is not a commit id no longer ends the command with an exception: the result
  is JSON as usual, `can_merge` is false and `why_not` says which record it is (#1128). Such a value is not looked up
  and not taken for a branch. An empty `resumed_from` still means the run resumed nothing.
- `ccx autonomy merge`: for a run started with `--base upstream` whose commits are partly in the project already (it was
  merged once and then resumed), the size of the change now counts from the commit where the two meet, as it already did
  for a run started from HEAD: what was merged before is not counted again, and a resume that takes all of it back,
  which was refused as `nothing changed`, is judged by its real size and can be merged automatically.
- `ccx autonomy merge`: branch and file names in `why_not` show every character that is not a letter, a digit or
  `. _ / -` as `?`; plain names read as before. A merge stopped by a conflict now gives the files and the kind of
  conflict, e.g. `merge failed, aborted: conflict (content) in src/a.py`; without a list of files in conflict it still
  gives git's own words. `ccx q accept` gives non-ASCII names of files in conflict as they are, not in octal.
- A `--worktree` run's worktree, the start snapshot, the review's diff, the check's fingerprint, `ccx undo` and
  `ccx autonomy merge` read git objects themselves, not what a `git replace` ref puts in their place. A project that
  joins older history with `git replace` merges as before; one that uses it to change a file of the current HEAD is
  told it has uncommitted changes, by `ccx q accept` too, which reads the project the same way.
- `ccx autonomy merge`: when git cannot say where the project and a resumed `--base upstream` run meet, the merge is
  left to you (`cannot measure the change`) instead of counting from the run's start.
- Protected branches are told by their full branch ref name.
- The size of a change (`ccx autonomy merge`) and the diff a review is given go by the `.gitattributes` the run started
  from (git 2.41 or newer; an older git goes by the files as they are now); the size is never less than by the current
  ones. When a new file is too long to be given whole, the review's material now says that only a part is shown (the
  first 4000 characters, as before); a diff cut to `[review] max_diff_chars` and the two versions `ccx way` compares
  say so too.
- When git cannot give a run's change (an error, or no answer in 30 seconds), its review is recorded as `not-run` with
  the reason, and no reviewer is started; so is the planner's acceptance in `ccx way` (plan_build). The two versions
  `ccx way` compares are given to the judge with a line that says so: the two are handled differently.
- `ccx namecheck` without `--json` says why nothing was checked (`namecheck: not checked: ...`, e.g. no undo snapshot
  or a change that could not be read) instead of `no undefined names (0 files)`. The exit code stays 0. Control
  characters in the reason git gave become spaces.
- The diff shown by `ccx ui` and the acceptance-check baseline read git objects themselves too.
- No command, option, setting or default changed. Tests: `test_autonomy_merge_records_1128.py`,
  `test_diff_attributes_and_cut_1162.py`.
- `ccx q accept` compares, before it merges, what landing the piece would change in the project with the piece's own diff
  from where its work started. When they differ it does not merge (`refused`, exit code 2 as for other refusals) and
  names the files and the steps to merge by hand, then `ccx q done <id> --ok 1`; `--dry-run` says the same. A clean sync
  or rebase in the worktree, and a conflict you resolved there yourself, land as before. Refused now, to be merged by
  hand: a file both sides changed that a run settled (a `ccx resume` too), a piece whose start record is gone, and, with
  a git older than 2.38, a sync made during the run.
- A piece of which a part was merged before and reverted since is not merged either: the
  files are named; revert that revert and accept again, or land the rest by hand.
- Two pieces in one worktree (warm lanes): the second one is accepted after the first is (or with it in one call), not
  while the first is rejected or not judged. The merge commit must be what git computed for it beforehand; when a merge
  option or hook made it something else, it is taken back.
- `undo.json` of a run notes whether the run left a merge open (`merging`; `null` when git could not say). A piece
  with such a run is merged by hand; so is one with a run that has no such note, when the piece and the project both
  changed a file and merging it conflicts there. In warm lanes the earlier piece's verdict is read as its queue item
  has it.
- `--dry-run` may pass a piece that the real acceptance refuses; a merge whose result is not what git computed is named
  in `project_moved` (this check needs git 2.38 or newer).
- The hint to switch a worktree back gives the command only when that is the branch ccx made for this work; otherwise it
  says to merge by hand. The hint after a conflict says to resolve it yourself.
- The text of a conflict (`why`) writes a file name that is not plain with `?` for its other characters; `conflicts`
  keeps the real names.
- No new command, option or setting; exit codes are unchanged. tests: `test_accept_own_changes.py`.
- Fix: one very deeply nested JSON line (`json.loads` raises `RecursionError`, not `ValueError`) no longer stops the
  other line-by-line readers either: `ccx run` when it comes before the session line, the Codex / DeepSeek / Gemini
  output parsers, Codex quota logs and cache files, stop evidence, quota-signal detection, usage and transcript
  readers. The line is skipped like any invalid line (new `config.loads_deep_safe`). Parsing a model answer nested
  too deeply no longer raises either (this step only; see #1037 for what happens to it later). `codex_children`
  also skips just one bad `token_count` line instead of dropping the whole child session (#1156).
- A run whose closer died after claiming `final.lock` and before writing the final record no longer stays `running`
  for good (#1132): the sweep behind `ccx stats` / `show` / `resume` / `q`, and `ccx stop`, take a dead holder's claim
  over by creating `final.lock.<n>` beside it (nothing is moved or removed; of several callers one wins), close the
  run as `interrupted` (`user_stopped` under `ccx stop`) and write its row once. At most 2 takeovers per record; after
  that the record stays `running` and `ccx show <id>` / `ccx stop <id>` carry a `closing_failed` field with the likely
  cause and the way out (fix the field of `run.json`, delete `final.lock.2`). `ccx stop` on a record that cannot be
  closed now answers as before (`stopped: false`, exit 2, `closed_by` unchanged) instead of a traceback; when the
  final record was written and only the ledger row failed, it answers as a normal stop (exit 0) with
  `ledger_row_missing`, and the next sweep writes the row. The price: a
  run that had in fact finished is shown as `interrupted`; a closer on another machine that was asleep or slow for more
  than 10 minutes, whose clock differs by that much, whose shared folder reports file times late, or that runs an older
  version can be taken over alive (two ledger rows, or `interrupted` against a ledger that says success). Only the
  sweep takes over another machine's run; `ccx stop` never closes it.
- Importing an adapter module first in a fresh process (ccx.agents.codex, claude, gemini, dsh) no longer fails with a
  circular import; the ccx.agents package now loads ccx.runners first (#1142).
- `ccx stop <id>` on a run whose own ccx process is gone, while another live process (a sweep, another `ccx stop`)
  holds the closing claim `final.lock`, no longer answers `closed_by: "its own ccx process"` (#1136). `closed_by` is
  still a string but now says nobody has closed it yet; new fields `closing_held_by` (the claim's `by`, `pid`,
  `host`, only what looks valid) and `why` (who holds the claim, that the record is not closed yet, look again in a
  moment or look the process up by its number; once it has ended the next `ccx stop` / `ccx show` takes the claim
  over). `stopped`, `state`, `kind` and the exit code are unchanged.
  When the claim was made on another machine (a shared hub folder), `why` does not give a local `tasklist` / `ps -p`
  command: it says to look the process up on that machine by its number, and that the claim counts as gone only
  after 10 minutes (`recover.STALE_SEC`) without a sign of life, after which the next `ccx stop` / `ccx show` takes it
  over. `host` is copied only when it is a machine name (letters, digits, `.`, `-`, `_`, up to 255); anything else
  is left out.
- parsers: a very deeply nested JSON line in a run's output (or in a Codex session file) no longer stops `ccx run` when
  it times out, when the usage of a killed run is read back, or when the credential guard counts refused commands:
  `timeouts.last_assistant_message`, `agents.sessions_claude._claude_usage`, `recover._codex_attempt` and `credential_guard.observed_denials`
  use `config.loads_deep_safe` and skip the line like any damaged line. `quota.codex_readings` treats a
  `codex-quota-cache.json` whose top level is not an object, or an entry with an invalid or outdated format, as no
  cache (it is rewritten when there are new readings); `recover.py` also skips a line that is valid JSON but not an
  object. Part of
  #1037; no command, option or key added, return shapes unchanged.
- Fix: an `inf`, `NaN` or too-large integer in a run's attempt (`seconds`, `ae_usd`, `cost_usd`, `quota_units`, token
  counts) or in a ledger row is "not known": `append` no longer writes `Infinity` / `NaN` or raises `OverflowError`,
  and `ccx stats`, the chain cost, the report and `ccx repair` leave it out of their sums (a run with such a token
  count is skipped by `repair` like one with `inf`). Ordinary rows give what they gave before (#1158).
- Fix: when a part of a run's record is nested too deep for `json.dumps` to write (Python 3.12 and later parse some
  documents the encoder cannot write), `run.json` and the ledger row are still written, with a one-line note in place of
  that part; before, the run had no final record (#1037).
- `ccx verify --sweep` (also run quietly at start-up) records "probably right" only for runs whose ccx check passed
  and whose review passed, was skipped or was not asked for (no usable reviewer from another vendor counts as
  none). A sub-agent's free-text self-report is shown but is no evidence: a run whose self-report says tests failed
  no longer gets a probable positive verdict, is not learned as a success and does not close its session on that
  text. Provisional learning and auto-archive accept a self-report only when every line is a plain passing pytest
  summary ("8 passed in 0.12s", "5 passed, 2 skipped", "Ran pytest -q tests/x.py: 12 passed"; the "Ran" prefix
  takes only pytest, a fixed set of options such as -q, -x, --maxfail=N, --tb=short, and paths or node ids that
  look like real ones, never -k, -m or a free value) or a bare pass word
  ("passed", "pass", "ok", "pytest -q passed", "tests passed", "pytest 通过"). A review that was due but did not finish, a `ccx stop`,
  a `--max-usd` stop, or a pass on existing tests the sub-agent edited without a review that ran and passed also
  leave the run for the person. Old verdicts and `ccx verify --ok` are unchanged. New read-only
  `ccx/assessment.py` (`assess`, `check_status`, `review_status`, `positive_self_report`). Fixes #1175, refs #1134.
- Experimental: `ccx ui --workbench` (and `ccx demo --workbench`) opens a read-only workbench, one page for every
  project's tasks, what waits for you, each delivery's evidence and the board conversations. It has no reply or
  verdict button yet; its server answers only the workbench's own reads, refuses every other request and posts no
  run notes to boards, so it writes nothing on a real hub (`ccx demo --workbench` still writes its made-up data in
  the demo folder). Without the flag `ccx ui` is unchanged. Checked on made-up data only. Refs #528.
- `ccx report`: a ledger row whose difficulty `b` is `inf`, `NaN`, a huge number, a string, a bool or a list no longer stops
  the report; that `b` is read as "not known" and the row is left out of the difficulty comparison (a `b` of `true` used
  to count as difficulty 1) (#1172).
- Fix: `ccx demo` now points `CODEX_SQLITE_HOME` at the demo folder too, so a person's own setting of it no longer
  reaches the commands the demo page runs (#1173).
- `ccx namecheck` without `--json` now lists every file it could not check, with the reason, both for named files and
  for the changes path, and no longer reports "no undefined names (N files)" when some were left out. When the list
  of the changes path is full it says there may be more. Hit lines and not-checked lines are printed the same way:
  control characters become spaces (#1176).
- Fix: a run.json whose `attempts` is not a list of objects (a number, a string, an object, a list with items that are
  not objects, also a missing key or `null`) no longer makes `ccx show` of that run (also `--full` and `--wait`) end in
  a traceback, whatever its `ok` and `kind`, including the `--max-usd` part of the receipt (`_spent`, the last point of
  #1153) and the cost line of `ccx run` / `resume` (`_usd`). The sweep that `ccx stats` / `ccx show` / `--wait` run
  first now closes such a dead run as `interrupted` with its ledger row, instead of leaving it `running` (or
  `interrupted` without a row) after claiming `final.lock`. Its attempts are read through one helper,
  `ledger.attempts_of`: a value of the wrong shape counts as no attempts, an item that is not an object as no attempt,
  the rest as before. When the sweep records the attempt its ccx died in, an `attempts` that is not a list is replaced
  by a list holding that attempt alone (a list keeps its items, the new attempt after them); with no such attempt,
  `attempts` is left as it was (#1140).
- `ccx ui --workbench` (experimental) can now reply to a board question, accept a delivery and return it. Each is
  previewed first (project, item, to whom, the text, the records it touches, that no agent starts, the equivalent
  command) and written on a second click with a one-time confirmation that lasts 2 minutes. Before writing, the server
  takes a hub lock and reads everything again; a newer attempt, another session on the step, a changed queue binding,
  a new message or answer in the thread, a verdict from elsewhere, a changed working tree (accepting a run that wrote
  files) or a running `ccx q run` refuses the write and keeps the draft. It writes the same records as `ccx reply`,
  `ccx verify` and `ccx q done`, reads them back and says when it cannot tell whether the write happened, without
  retrying. Accepting without a passed check of ccx's own, or with a working tree that differs from the checked one,
  needs a note. Every other POST on the workbench server is still refused; the overview without `--workbench` is
  unchanged.
- Board: a reply to a message (`reply_to`) answers that message only; a plain message from the person still answers
  every earlier `@person` question in the thread. An older thread where `ccx reply` answered a later message can show
  an earlier question as waiting again; `ccx say` in the thread clears it.
- Workbench: only a question (`asks`) or a stopped thread (`stuck`) says it waits for your reply; another message
  still offers a reply, marked as not waiting for you. A linked Git worktree shows under its repository instead
  of as a project of its own, while its queue and board, and the replies and verdicts written to them, stay its
  own; a broken `.git` file affects that folder only. Projects with no recent task fold into one line that opens
  on a click; the project filter still finds them.
- `ccx demo --workbench` adds two deliveries to practise accepting on, a note between agents and (with Git) a run
  in a linked worktree.
- Workbench, review round 1: a queue piece is returned without a reason (`ccx q done` has none); comparing the
  working tree stops after 60 seconds (`workspace.full_tree` takes an optional `timeout`, default unchanged) and a
  tree that could not be compared at the preview or at the confirmation refuses the write; a confirmation the server no longer knows says
  "look at the records first"; a verdict written while its queue piece moved says which half was written; the preview says when the verdict archives the run's session; "Copy path" copies the
  record's own folder; Esc cannot close the dialog while it writes.
- Workbench, review round 2: a verdict written while its queue piece moved offers no command any more (it says
  whether the piece now points at another run or had its status changed, and logs the half write); with a
  `timeout`, `workspace.full_tree` ends git's whole process tree (`_run_tree`), filters included; the queue id in the
  command shown is quoted; a draft previewed against the current version stops warning about an older one.
- Workbench, review round 3: a half-written verdict is described by the fields that really changed (another run,
  a status change, a verdict or worktree changed elsewhere, or the piece is gone); the action log is best effort, so a
  write that was read back stays confirmed when its log line cannot be written (`logged: false`).
- Workbench (experimental), three wordings: a return previewed without words points at the Note box and a reply at
  its own (both used to say "reply, or what should change"); an accept without a note no longer says the note is
  written separately; the line about a write, or a refusal, follows the language when it is switched, and the passing
  toast is put away.
- Fixed: the session-start line "N delegated piece(s) wait for you" no longer counts a run that a later run of the same
  work was accepted or rejected for, by the workbench's own grouping (#1195). A redo with no conclusion yet leaves the
  count as it was. The pending-verdict count in the "Today" line of the `ccx ui` home page changes with it.
- `ccx way --preset NAME --dry-run` (experimental, effect Unknown; #917): preview a fixed pipeline
  plan → build → review → docs from the new `[presets]` table (built in: `code`, `full`; neither names a vendor). It
  prints who would do each stage, where that choice came from (the preset's `use`, your `[roles]` entry of the stage's
  name, or the default), what stops it from starting (a missing CLI, a provider variable, a daily budget,
  `security.allowed_models`, not a git repository) and a cost warning. No agent is started. Running a preset is not
  built yet: without `--dry-run` nothing happens. `--risk`, `--with` and `--stats` can't be combined with it. `ccx way`
  without `--preset` prints what it did before.
- Skills: one sentence such as "split this up and get it done" (分工做, 几个一起做) now has an entry point. The
  `project-manager` skill takes it as the go-ahead to dispatch, splits the work, shows a split table, dispatches the
  pieces through `ccx q`, collects, lands and reports (its section 7: the steps, what to do when a piece fails, a
  quota stops or the person changes their mind, and what is still asked first). `task-split` and `agent-delegate`
  point there instead of saying a split never dispatches; "how should I split this?" still gets a plan only. At L1
  that sentence is the yes for the table; L0 still waits; `routing.mode off` still dispatches nothing (#1200).
- Skills: who does each piece is never fixed by vendor. The order is what the person said this time, then what they
  asked to remember (`ccx roles`, e.g. `ccx roles set review gemini:auto`; recorded only when said, shown by
  `ccx roles`, removed by `ccx roles unset`), then `ccx route`, then what is installed (`ccx agents` capability
  fields). A preferred vendor that is not installed is replaced with a line, not an error; with one vendor, reviews
  use a fresh session of it and say so. Works with no Claude at all (e.g. Codex builds, Gemini CLI reviews).
- Skills: a worktree piece with no check is landed with `ccx verify <run_id> --ok 1` then `ccx q accept`, not
  `ccx q done --ok 1` first, which released what waits on it before the merge (`agent-delegate`,
  `references/three-way.md`; the `ccx q ls` hint is #1219). A failed piece finished with `ccx resume` is committed
  in its worktree first, then `q done --ok 1` and `q accept` (#1221).
- `task-split`: `split_plan.py check <plan> --table [en|zh]` prints that split table (wave, piece, who and who
  picked it, waits on, files, done when, est. cost or unknown) with how many run at once, pieces sharing a file,
  pieces without a check and the critical path; the skill keeps the plan in `.ccx/split-plan.json` so the project
  folder stays clean for worktrees; a rung with no prior no longer stops it. Without `--table` the JSON output is unchanged.
- Docs: `docs/split-and-dispatch.md` (+ `.zh.md`), the two ways to use it. Experimental: checked with fake CLIs only;
  whether a real model picks the skill from the sentence is not measured yet.
- A run can now be pinned (`Request.pinned`, the first step of #917): ccx then changes neither its agent, model nor
  effort (no quota fallback, capacity switch, escalation, model swap or `strict_escalate` lift) and stops instead. It is
  written to `run.json` and the ledger row, `ccx resume` / `ccx task resume` keep it, and `actual_model` records what
  Claude or Codex reported (empty when it cannot be read). No command sets it yet; other runs behave as before.
  Experimental: not run against the real CLIs.
- Every receipt (whole and one-line, `ccx batch` results included), `ccx show`, `ccx autonomy merge`, `ccx q accept`
  (each refused or planned piece) and the rows of `ccx q run` / `q resume` add an `assessment` field: `assess()`'s
  seven keys (execution, delivery, check, review, decision, revision), read from the run record when shown and never
  written back (a piece of a `ccx batch --merge` run has no record of its own and gets none). `ok`, `state`,
  `status` and exit codes keep their meaning; a clean run's output only gains the field. The queue's settling, both
  merge previews and `headline` now also read it and take the stricter answer: a done piece whose check failed or
  whose review found issues settles `failed`; the automatic merge also refuses a run that did not finish, did not
  report done, whose check or review is not a pass, or that you rejected; `q accept` refuses a piece whose run's
  check failed or review found issues (unless you verified it ok) and counts no check it cannot read; `headline`
  takes these into account. Kept as before: the queue asks no evidence, a check on tests the sub-agent wrote or
  edited still counts for `q accept`, one on edited tests for the automatic merge. New
  `assessment.why_stop(assessment, ok=...)` answers "did the previous step fail" for the pipeline (#917).
  Refs #1134.
- Experimental (#1201): when Codex stops halfway through a task in a folder (usage limit, an error, a crash, a closed
  window) and the person opens Claude Code there, or the other way round, the session-start hook says so once, without
  the person naming ccx. It reads only the end of the other tool's newest main session file for that workspace (the
  folder and, in a repository, the top of this working tree; never the main checkout of a worktree, another worktree,
  a repository further up or the home folder; the session's recorded `cwd` must be one of those) (the deciding
  part at most 0.5 s and 16 MB; no model, no network) and speaks only when that last turn changed files or ran commands
  (a Codex turn that read files ran commands too) and then
  stopped on a usage limit or an error ("stopped mid-task": read, check `git status` / `git diff`, continue when the
  person says continue) or has no finish mark ("crashed, closed, or still running": read only, ask first; a full usage
  window is said but never taken as a stop). Finished
  turns, turns the person stopped, turns waiting on the person, read-only turns and stops older than 72 hours say
  nothing. Shown once per stopped turn, only when a conversation starts (not on resume / compact), not when this tool
  was started by the other one, never to a sub-agent; marked as shown only when shown (a start where a handoff or relay
  notice covers it leaves it for the next one). On by default; `ccx config set hooks.takeover false` switches off the
  automatic notice (the task-checkpoint skill still runs the read command when the person says "continue"). The stop
  marks follow the shape of real sessions (Codex `task_complete` with `error.codex_error_info`, Claude Code
  `error: "rate_limit"`), counted read-only on one machine; over its last 14 days of main sessions: Codex 10 read, 1
  stopped (a real usage-limit stop), 9 finished; Claude Code 563 read, 0 stopped, 1 with no finish mark (older than 72
  hours, never shown).
- The takeover notice has two layers: the shared rules in `ccx/takeover.py`, and per tool only a reader (where its
  sessions for a folder are, where the last turn stands, which variables show it started this process) named by the
  new adapter field `takeover` (`ccx/agents/takeover_claude.py`, `ccx/agents/takeover_codex.py`); a tool without one
  is skipped quietly, so adding a tool means adding its reader only.
- `ccx handoff --from-transcript <tool> --to <tool> --print` prints the assembled handoff and writes nothing (no
  handoff file, no suggested notes, never a model); the quoted session text is marked as data, and a session opened
  after a takeover notice points back at the session it took over from. Without `--print`, `ccx handoff` is unchanged.
- The task-checkpoint skill also applies when the person says "continue" after switching between Codex and Claude
  Code (the way in for a Codex plugin install with no `ccx sync`, which has no session-start hook).
- `ccx undo` after common git commands in a run (#896, #897, #898). A path the run added to the git index (`git add`
  of a new file, the new name of a `git mv`) is no longer checked out from a base that does not have it, which failed
  the whole undo: it is taken out of the index (new field `unstage`) and, when it is the run's new file, moved aside
  with the other new files; a file that may have been there before the run (untracked then, a nested repository
  included, ignored by git, which the snapshot does not list, or in ccx's own `.ccx/` folder) stays on disk as it is and is recorded in
  `undone.json` as `left_untracked` (the page says partly undone); a second spelling of a
  tracked file put back (`git mv a.txt A.txt` where case does not count) only loses its index entry. A failed
  checkout now says what git said (it was `git checkout failed: ` and nothing after it). The run's changes are listed
  without rename detection, so the old name of a `git mv` is put back too, also when made again (#897). A file the
  run took out of the index (`git rm --cached`, or `git rm` and made again) is compared with the end tree by content,
  so it is no longer said to have changed after the run when nobody touched it (#898). The page's Undo sends a run
  whose undo would only take files out of the index to the terminal.
- Recovery drills (`tests/test_recovery_drills.py`, fake CLIs only): delegations cut off half way are followed to the
  end. Six gaps found are kept as strict expected failures: #1212, #1213, #1214, #1215, #1216, #1217 (#528).
- Fix: only one merge at a time goes into a project's checked-out branch. A second `ccx q accept` (two windows, or
  the workbench's Merge button beside a terminal) used to see the first one's merge while its joint check was still
  running and record the piece as accepted and merged; when that check then failed and the merge was taken back, the
  queue kept saying merged and released what waited on it. Now the second one is turned away at once with `busy`
  (exit 2) and writes nothing; `ccx autonomy merge --apply` (also L2's merge at the end of a run) meets the same hold,
  and then does not merge: run it again once the other one has finished.
  The hold is an OS file lock in the hub, so a killed holder never blocks later merges. Where the hub's file system
  cannot lock (or the hub is read-only) the merge runs as before and says so in `not_locked`. `--dry-run`, the
  workbench's preview, `ccx q ls`, `ccx q add` and dispatching do not take it; a look never fails for a lock it
  cannot read (#1212).
- Roadmap: the two ways to use relayline (by name, or by itself), no hard-wired vendor, the local workbench, and one
  round of real tests after everything is merged (decided 2026-12-16). The Antigravity adapter (#609) moves forward
  from phase 7, against a fake CLI first; the other phases and dates are unchanged.
- Routing, quota and wording no longer assume Claude Code and Codex are both installed (#1199, first of four PRs).
  `--to auto` picks among the installed agents whose quota ccx reads (adapter `quota_readable`); when none of those
  is installed it uses an installed one that can work, and says so (Gemini CLI alone used to fail with "no rungs
  available"). With Codex or Claude Code plus Gemini CLI, `--to auto` still picks the former and adds one line on how
  to name Gemini (`--to gemini`, or `ccx roles set build gemini:auto`). `ccx quota --refresh` no longer probes, or
  warns about, a tool that is not installed, and `--refresh --probe` (or `--probe`) no longer raises KeyError without Claude Code; with no `codex`
  command and only an old Codex reading on disk, `--refresh` says in a line that it could not refresh it;
  doctor's quota line and the page's quota panel leave out a reader that is not installed and was never read. The
  memory block `ccx sync` writes names only an installed tool to delegate to ("把子任务派出去" when there is none),
  and the page's switch-lead buttons list only installed leads. Reading the lead's own usage (A/B samples, the lead's
  quota) asks the adapter's `lead_events`. With both installed every output is unchanged: tests compare against a
  baseline recorded from main's code (`tests/data/vendor_baseline_both.json`), down to the rung and
  the recommended way, with task-routing pinned to a frozen priors copy and a fixed day.
- `ccx ask --to auto` with only one tool installed now asks that same tool (it used to fail on the missing one) and
  says so: a `note` in its output and one line on stderr, "same vendor as you ... not another vendor's" (#1199).
- `--to auto` (its pick and its "name the other one" line) leaves out an installed agent that ships no model, such as
  Antigravity, until tiers.toml gives it one (`agents.has_model`, as everywhere else). Given one and installed alone,
  it is picked; with `--b`, by tier, since task-routing has no price rows for it (`route.unrated` says so) (#1199).
- `ccx namecheck` and write runs no longer drop a changed `.py` file in silence (#1188): a file that cannot be read,
  one that is gone before it is read, and a changed file git shows no lines for (e.g. rewritten as UTF-16) are listed
  in `not_checked` with why. `could_not_check` counts the files that could not be checked (they are listed first),
  `not_read` those that were not read, and a list cut at 10 now says how many there are (`not_checked_total`).
- A run's receipt, the one-line one and its `recap` included, carries `namecheck_not_checked` when a changed file
  could not be checked, or the check as a whole did not happen. Files skipped by design (a star import, `exec`,
  `globals()`) stay out of the receipt; `run.json` and `ccx namecheck` list them. Exit codes are unchanged.
- `ccx namecheck --json` prints the JSON and nothing else (the hit lines no longer precede it; they are in `hits`),
  also for a file name that cannot be written as UTF-8 (#1188).
- `ccx resume` no longer puts a second agent into a session or folder that is still in use. A sub-agent left running
  by a killed ccx refuses the resume (exit 3); the sweep's `interrupted` note says so too. For such a closed run: when
  that process matches its recorded number and start time, the refusal names `ccx stop <id>`, which ends that one
  process and its children (never by name); when its start cannot be compared (unreadable, older records), ccx only names
  the number and how to look at it, `ccx stop` ends nothing, and `ccx resume <id> --not-agent <pid>` (new option,
  repeatable) goes on once the person has checked it is not the sub-agent; records older than 14 days are not guessed
  at. On Linux a sub-agent that ended but was never reaped (a zombie, as in a container whose process 1 does
  not reap) counts as ended. A record still `running` whose ccx is gone is stopped as before (#1233) (#1213). Every run that continues a session holds it with an OS file lock from
  before it prepares until it returns, so a second resume started at the same moment exits 3 and an automatic
  continue starts a new session; the lock ends with its process, so a crashed ccx keeps nobody out, a resume waits up
  to 1 s for a short hold, and where the lock file cannot be written or locked the run goes on and says
  `session_not_held` (#1216).
- `ccx resume` of a run that ended without a session (cut off, or failed before it began one) starts a new session that
  is sent the task as first given (`brief.md`) with the new words, and says so (`fresh_session`); resuming that old
  run again points to the run that started it anew. Without the first text it refuses before preparing anything (also
  `--bg`, exit 3) and says how to send the task again (#1215). Runs record their branch, and a resume on another
  branch says so in the receipt (`branch_note`); ccx switches nothing (#1217).
- The merge lock of #1212 (`ccx q accept`, `ccx autonomy merge --apply`) and the session lock of #1216 now share
  one piece of code (`ccx/oslock.py`); each keeps its wait and wording. A merge whose lock file cannot be written (a
  full disk) now goes on and says so in `not_locked`, as one on a file system without locks, instead of failing.
- `ccx run` / `ccx show`: when Codex's usage-limit error says "try again at <Mon> <d>th, <yyyy> <h:mm> AM/PM", that
  time (read in the machine's time zone) is now `quota_stop.resets_at` and the attempt's `retry_after`, as epoch
  seconds like Claude's. Any other wording, or a date without a clock time, still leaves it empty. `quota_stop.text`
  no longer cuts that sentence off after the year (#1190).
- Fewer leftover files under `.ccx/` (#824, #825). The per-turn cursor in `.ccx/seen/` is no longer written when there is
  nothing to remember or nothing changed, and that folder now carries its own `.gitignore` (`*`, like `.ccx/relay/`),
  so it stays out of `git status` in a repository that does not ignore `.ccx/`. A `StopFailure` hook that fires again
  for the same session within 30 minutes now updates that session's relay packet and its notification instead of
  writing a new pair (new optional packet fields `by_hook`, `repeats`, `first_captured_at`, `last_seen_at`; see
  `docs/relay.md`). `captured_at` always stays the time of the `git` snapshot beside it; a packet that `continue` has
  used, a manual capture, a confirmed quota stop and a complete snapshot are never replaced by something worse. The
  hook's look-up and writes (packet, then notification) run under an OS lock (`ccx/oslock.py`), so two hooks firing
  together still end with one packet, and `continue --launch` refuses a packet a hook changed after it was read.
  `ccx relay` output and meaning are unchanged, and old files are not deleted.
- `ccx stop` on a record still `running` whose ccx process is gone now uses #1213's two kinds as well: the sub-agent is
  ended only when its recorded start matches; a number whose start cannot be checked (unreadable, older records) is named
  with how to look at it and `ccx resume --not-agent`, never ended. Before, an unreadable start let it end whatever
  process held the number. Such a stop answers `stopped: false` (exit 2) with no `resume`, the same as a second stop on
  the closed record. A record ccx does not judge (no `host`, from an older version; older than 14 days) whose number
  still runs is named the same way. While the run's ccx is there, `ccx stop` ends the sub-agent as before (#1233).
  Records in an older format (no `pid_start`, no `ccx_pid` or no `host`) whose ccx is gone are now only named, not
  ended: this changes what #1045 and #1046 kept. The answer carries `left_running` (the number, the command the
  record says it ran, `ended: false`) and how to look at it and end it.
- A sub-agent that disappears mid-run (killed by the system or another program, `kind: error`) has its usage read back
  from its session file like a stopped one; when nothing can be read back, the attempt's usage is empty and its
  `ae_usd` null (unknown), not 0. A bad `ae_usd` (`inf`, `NaN`, too large for a float) counts as unknown the same way. Ledger rows get `ae_unknown` (attempts of unknown cost); `ccx stats` shows a
  `cost_unknown_runs` column when any run has one, and `ccx stats --summary` a `spend.runs_cost_unknown` count (#1214).
- A Claude attempt that was stopped (`over_budget`, timeout, `ccx stop`) or disappeared reads its usage from the
  session transcript only (the last row of each message), never the stream, whose `output_tokens` are placeholders;
  without a transcript (ephemeral runs, reviews, `ccx ask`) its cost is unknown, and it keeps the stream's input and
  cache counts (output 0) as a known lower bound, marked `usage_partial`. Spending caps (`--max-usd`, queue budgets)
  count that lower bound and never stop a run because a cost is unknown. A failure the CLI itself explained (an API
  400 at once) still counts as nothing spent. Ledger numbers of such runs change: outputs go up where a transcript
  exists, and runs without one lose the stream's placeholder output and count as unknown (#818).
- Linux: a sub-agent that ended itself while processes it started still run in its process group now counts as still
  running for `ccx resume` and `ccx stop` (#1236): an unreaped leader whose start matches is ended with its group, a
  reaped one is only named. Windows and macOS do not look for such processes yet.
- A model name that holds a colon (`--model vendor/x:free`) now reaches the CLI as written. Before, the plan cut
  `agent:model:effort` at the first two colons, so the CLI was started with `vendor/x` and no message said so. One
  rule (`ccx/rungs.py`) now cuts such texts everywhere: for a rung ccx built, the effort is the part after the last
  colon; for a text a person typed (`--lead`, the `[review]` model pin) the last part is the effort only when it is a
  known effort name; in `[roles]`, three parts or more end in the effort (so a colon name needs its effort written,
  and a mistyped effort is still an error). Names without a colon behave exactly as before. `security.allowed_models`
  compares the whole name, so it refuses more than before, never less: `x:free` is no longer let in by a list that
  holds only `x`; an entry may now be `agent:x:free`, while entries ending in an effort name stay refused (#1223).
  The first rung of a named model is the model and effort as given, not cut again (so `--effort a:b` keeps the model),
  and an empty part inside a `[roles]` model (`codex:x::high`) is still refused. Records of runs that were cut before
  this fix are not rewritten: reports group them under the whole model name, though the run used the cut one.
- Experimental: `ccx way --preset NAME --yes` now runs the preset: plan, build and review (one fix round in the
  build's own session, then one more review), each stage pinned to its agent, model and effort (no fallback, no
  other reviewer, no review of ccx's own on top). Whether the next stage starts is `assessment.why_stop` of the one
  before; the first stage that does not pass ends the pipeline, and the result says where, why, which runs changed
  which files and what it cost (unknown costs said, never 0). Before it starts it prints the lineup, each stage's
  source and `[pays per token]` stages; without `--yes` nothing runs ($0, exit 1, `needs_yes`). A preset with a docs
  stage is refused before it starts (a later change). Earlier stages' output reaches later ones in a reference
  block with a random end marker; the diff is also given in a reference block, as the plan says, in every review
  brief. A review stage's receipt line says nothing was executed. A model the CLI reports counts as the pinned one
  only when it is the same name, that name with a date, or an alias its adapter knows (new adapter field
  `model_aliases`, set for Claude), compared without what only says where it runs (a cloud prefix such as
  `us.anthropic.`, a `[1m]` suffix); an alias that switches model by phase is said to be not checkable; anything
  else is marked `model_mismatch`. A cap reached inside a stage ends the
  pipeline as stopped, like one reached between stages; when some costs are unknown and a cap is set, the terminal
  receipt says the cap could not hold that part back. An error inside ccx on the way still writes the pipeline's
  receipt, then is raised. Runs carry `pipeline` ({id, stage}), kept on `ccx resume`, and are left out of the
  first-time-right table that steers `ccx way` without `--preset`. `[run] max_usd` is read as the whole pipeline's
  cap. Receipts are in `<hub>/ccx/ways/<pipeline id>/`. Going on after a stop and undoing a whole pipeline come in a
  later change (#917).
- Pinned runs (#917): Codex's own sub-agents are given the pinned model; a model the account cannot use stops with
  words that say it was pinned (no `--model` advice); `ccx resume --model` of a pinned run cut off before its first
  attempt keeps the effort.
- `ccx ui` shows a `git worktree add` folder (and ccx worktrees made in it) under its repository, on the overview, the
  map, the runs and token pages and in the chat panel, by the workbench's rule; queues, boards and button commands
  stay in their own folder, and a linked worktree's board keeps its own conversation, named "project · folder".
  `ccx ui --project` on any of those folders now shows the whole repository, and a command started from the chat
  panel for that project runs in the repository (with `--project` on a worktree: in that worktree) (#1174). When the
  repository has linked worktrees, the chat panel's preview says so before you confirm.
- A failing request no longer hands the page the exception text: a 500 is a fixed line, a system `FileNotFoundError`
  answers `not found`, and the traceback goes to the output of `ccx ui` (#1177).
- With `worktree.location = inside`, a write run in its worktree counts as the person's work again: it was taken for
  one of ccx's own trials, so the session-start "waiting for you" count skipped it and the overview hid it as a test
  (#1198, item 4).
- Fix: a queue piece whose run was said to be wrong (`ccx verify <run> --ok 0`) no longer releases what builds on it.
  The item stayed `done`, so `ccx q run` started the next pieces from a wrong result, and `ccx q accept` landed a piece
  that depended on one rejected in the project folder. Now those pieces are not started or accepted (directly or
  further down, and pieces naming the same files), and `ccx q ls` shows the piece as `rejected` with what to do:
  `ccx resume <run>`, or `ccx verify <run> --ok 1`. The newest run of the piece decides: after a `ccx resume` outside
  the queue, a redo that passed lifts the old rejection (also in `q accept`, which then goes by the redo's own check,
  review or verdict), and `ccx q done` records your verdict on that run. When the wrong piece, or one built on it, was
  merged before the rejection, `q ls` and `q accept` say its changes are already in the branch (nothing is taken
  back). ccx's own "probably wrong" changes nothing, and a queue with no rejection behaves as before; the runs folder
  is listed only when a done piece was rejected (#1224).
- Adapters say what the core used to spell out per tool name (#1199, step 2): `label`, `login_files`, `login_env`,
  `login_how`, `lead_env` and `session_env`, each with a default (an empty one makes ccx skip that item). `ccx doctor`
  and `ccx setup` take login hints and the login-status command from them, the login evidence reads the files or
  variables they name, the lead is recognised by the variables a tool says it sets (the last added first, so dsh,
  Claude Code, Codex as before), and the memory blocks name tools by their labels. `config.DELEGATE_AGENTS` is the one
  list of agents (`agents.NAMES` is it). With Claude Code and Codex installed every line `ccx setup`, `ccx doctor`,
  `ccx sync` and the lead checks print is unchanged (compared with a recording made before the change).
- Antigravity CLI: its adapter says to log in with `agy login` (official pages), so no hint names `antigravity`, a
  program that does not exist. ccx does not run `agy login --status` by itself yet (not run against a real `agy`;
  #613): its login state stays Unknown.
- `ccx setup --yes` with only a tool that cannot lead installed (Gemini CLI or Antigravity CLI alone) no longer stops
  at step 1 with exit code 2: it says what does not work with that tool (no lead, no quota reading), suggests a first
  delegation to it, and for a tool that ships no model says how to give one. Its first step no longer says a missing
  Claude Code or Codex is "needed for that direction".
- `ccx sync` links skills only into a tool whose program is found or whose own folder exists (a desktop app or an IDE
  plugin keeps one with no command on PATH): with Codex alone on a machine that never had Claude Code it no longer
  creates `~/.claude`. Existing links are left as they are.
- `ccx agents` adds `unavailable` (e.g. `["lead", "quota"]`) to a tool that lacks something; Claude Code's and Codex's
  rows are unchanged.
- `ccx where` and `--project` no longer treat one repository seen several times as several projects (#835). A linked
  Git worktree (`git worktree add`) is listed under its repository (`worktrees` in the catalog entry) instead of as a
  project of its own, using the judgement the live workbench already uses for the same thing (no git process; a
  submodule, a bare repository's worktree or a broken `.git` file stays a project). A catalog scanned before this is
  folded when it is read, so no rescan is needed. A worktree named on purpose (its folder or its own name) still
  resolves, to that folder under the repository's name and aliases. Two clones of one remote are not merged (each may
  hold changes of its own); when both are among the candidates each carries `same_repo_as` (the other's path), and
  the one used last comes first. A candidate list with one result, or with no such clones, has the same fields as
  before. A folder that no longer exists is not recommended and raises no error; the catalog file is not rewritten
  (aliases and entries stay until the next scan), and a name given in full still finds a project whose folder is gone
  when nothing else answers to it. New catalog field `remote` (one spelling of the origin URL).
  `ccx where` names a repository's worktrees (`worktrees`, only when there are some); `ccx run --project` that picks
  such a repository runs in its folder and says so on stderr, naming the worktrees. A project whose folder is gone
  stops `ccx run --project` before anything starts (exit 3). `ccx projects` lists the folded view and marks a folder
  that is gone (`missing`). A name that only an alias answers is not taken for a project of exactly that name whose
  folder is gone. The remote address keeps only host and path.
- Codex sessions in `<CODEX_HOME>/archived_sessions/` are now found too (#961): usage (`ccx report`,
  `ccx stats --summary`, the `ccx lead` list, `ccx trial report`), the route's Codex quota reading, `codex_children`,
  `ccx setup`'s first scan and request counts by session id go through one finder (`usage.codex_rollouts`), one file per
  session name (`sessions/` before `archived_sessions/`; of a plain and a compressed copy the one changed last, the plain
  one within 2 s). Windows that hold archived sessions can show more lead and built-in sub-agent tokens, AE$ and quota
  readings than before.
- `ccx handoff --from-transcript codex` and `ccx fresh` can now pick a compressed (`.jsonl.zst`) or archived Codex
  session when the machine has a zstd decoder (#904): the one named by `--session`, else the newest of up to 20
  compressed files whose first line names this folder. At most 10 s a file and 30 s for all of one handoff's decoding;
  each file is decoded once per command, in memory only. Files not looked at or not readable are counted as before; a
  handoff from a file not read in full says so, and none is made when nothing could be read. The session-start hook
  still decodes nothing.
- `ccx stats --summary` and the `ccx lead` list add `codex_unread_note` next to `codex_compressed_unread`: a sentence
  saying the Codex numbers are low by the files that could not be read.
- In a git repository with no commit yet, the files a run adds with `git add` (or commits, as the first commit) are
  now in the list the name check and the independent review work from. Before, they were in none: with everything
  staged, no review was started even with `--review on`, and nothing said so (#1232). The snapshot of such a
  repository also keeps a tree of the files git tracked when the run started (`start_tree` in `undo.json`; `ccx undo`
  does not read it), so what was staged before the run and left alone is not counted as its work. `ccx namecheck` by
  hand lists staged files there too.
- A `git diff` that fails is now told there as well, instead of an empty list.
- The review brief names the changed files the name check could not do (how many, the first five and why; not those
  skipped by design), or why it did not run.
- Tests and demo scripts that isolate Codex into a temp folder now move `CODEX_SQLITE_HOME` there too (`tests/conftest.py`,
  `tests/test_ccx.py` `Env`, `scripts/build_site.py`, `make_demo.py`, `ui_demo.py`, `walkthrough.py`,
  `benchmark_hook_report.py`, `tests/smoke_installed.py` and three test helpers): on a machine that sets it for good the
  test process no longer holds the real folder (#1187). `tests/test_sqlite_home_isolation_1187.py` checks this and
  fails when a test or script sets `CODEX_HOME` in a mapping without naming `CODEX_SQLITE_HOME`. No product code changed.
- The `[subagents] max_usd` spend watch now prices each built-in sub-agent request by its own prompt length, so a Haiku
  5.5 request over 100k tokens is counted at the long tier and the run is stopped at the right time instead of up to
  5x late (#814); other models are priced as before. It also counts only the sub-agent requests stamped at or after the
  start of the current attempt, so a resumed session no longer carries the earlier attempts' sub-agent spend into the
  cap (#819; a row without a usable timestamp is kept, the same rule as `reqstats.attempt_lines`). A message logged on
  several lines counts once, with its last line (the final output); a row with no message id counts on its own. The
  watch also runs with the default $2 cap when `max_usd` is unset, so this applies there too: a long-prompt Haiku
  helper is stopped earlier than before, and a resumed session is no longer stopped early by earlier attempts' spend.
- An old memory record whose topic holds a line break or a ccx marker is now shown on one line, with the marker made
  harmless, in the session-start "new since your last session" notes, in `ccx mem show`, in the project notes, and in
  the shared notes a sub-agent's brief carries. An empty old topic, which used to show empty brackets, now shows
  `general`, as for a newly written note. Notes with an ordinary topic print exactly as before, and no log or
  memory file is rewritten (#1023).
- `ccx q accept` cut off after its merge and before its records (killed, window closed, power gone) no longer has the
  next accept build on that unchecked merge (#1229). Right before each merge it notes the piece and where the branch
  was, next to its merge lock; the note goes once the outcome is recorded. The next accept into that project that
  finds it, with the merge still in the branch and not recorded, stops (`unfinished`, exit 2) and changes nothing; its
  `next` gives both ways on: run `ccx q accept` of that piece again, which checks the merge as it is and takes it back
  when the check fails, or take it back with the git lines given; deleting the named record lets accepts through. A
  record that no longer matches is dropped with `unfinished_cleared`. The record is per branch: an accept into another
  branch goes on with `unfinished_elsewhere`. A verdict given before the accept does not settle it, only `merged`; a
  piece with such a verdict can still be checked again. Accepting it again without `--check` runs the check the
  cut-off accept was running, from its record (`check_from` says so, also in a dry run's plan). After taking the merge
  out with `git revert`, the piece is accepted again only once that revert is reverted; when nothing could be taken
  back (commits after the merge) the piece is under `rollback_failed`. Nothing new of that piece is merged on top of the cut-off
  merge: when its worktree has new commits since, its accept is refused until that merge is taken out. A renamed
  branch keeps its record. The workbench's Merge button shows the same ways on. Without a
  cut-off accept the output is unchanged. `ccx autonomy merge --apply` does not look at the record yet (#1254).
- `ccx undo <id> --apply` of a run in a project now holds that project's merge lock (#1234): while a `ccx q accept` or
  `ccx autonomy merge --apply` runs there it is refused at once (`busy`, `refused`, exit 2) and changes nothing, so a
  joint check no longer passes on a tree the undo changed under it. `ccx undo` without `--apply` is not held.
- A made-up third tool proves a new agent CLI needs only its adapter file and one name in `config.DELEGATE_AGENTS`
  (#1199, step 3): `tests/test_third_vendor.py` registers `ccx/agents/_template.py` that way, with no other change to
  ccx, and checks that it takes work and its usage reaches the receipt, reviews Codex's work when only the two are
  installed, is listed by `ccx agents` with what it cannot do, is used when a role names it, and is picked by
  `--to auto` only when no tool whose quota ccx reads is installed.
- `tests/test_vendor_literals.py` reads the syntax tree of `ccx/` (in `ccx/agents/` only `__init__.py` and `base.py`)
  and fails when a comparison, a membership test, a tuple/list/set, a dict key or a `startswith`/`endswith` spells out
  a tool's name and is not in `tests/data/vendor_literals_allow.toml`, which lists each such place by file, code and
  count with a kind and a reason. Docstrings and comments are not read; `skills/` and `ccx/ui_static/*.js` are not
  read this time. A listed place that is gone only warns, so parallel pull requests do not turn main red. The 153
  places there today are listed as they are (53 marked for step 4, which reads each tool's own sessions; 12 marked
  `later`, which should ask an adapter).
- Adding a tool no longer needs the recorded baselines, the frozen CLI surface or a test's tuple changed: the
  baselines compare only the tools they recorded, a frozen option's choices may grow by adapter names (none may go),
  and the tuple is computed from the adapters.
- `ccx doctor` no longer fails for a missing Claude Code or Codex while an installed tool is one `--to auto` picks by
  itself (only Gemini CLI, or only one of the two): the row says it is optional and not needed. It asks the same
  function as `--to auto` (`pickable.auto_installed`): with only dsh (billed per token) or only Antigravity CLI
  without a model it fails as before and says how to use what is installed (`ccx run --to dsh ...`, or which tiers
  line to add). `ccx doctor --codex-lead` still fails without Codex. With nothing installed it fails as before; with
  both installed its output is unchanged.
- Which tool a bare model name belongs to (`--model` without `--to`) is read from the tiers columns of every
  subscription tool, not three spelled out. A name in two vendors' columns is still nobody's; in two tools of one
  vendor (Gemini CLI and Antigravity CLI) the one added first keeps it. A name only in the antigravity column now
  belongs to antigravity (before, it was nobody's). Nothing changes for the shipped table.
- `ccx turn --as` offers the tools whose adapter says they can lead, plus `deepseek` for dsh: the same four choices as
  before.
- CONTRIBUTING (both languages) says which capability fields decide what ccx does with a new tool and which tests to
  run to call it wired in.
- Experimental: a preset with a docs stage (e.g. the built-in `full`) now runs instead of being refused. The docs
  stage starts only after every stage before it passed; it is handed the task, the plan, what was built (summary and
  files), the diff and the review, all in reference blocks. It may change documentation files only: by default
  `*.md`, `*.rst`, `*.adoc` (not `.txt`), or the docs stage's `paths` (replaces the whole list; paths from the
  repository root, `fnmatch`, a pattern without `/` matches the file name, case ignored on Windows). ccx compares
  `full_tree()` before and after the stage (no rename detection: a rename is its old and its new path); any other
  file changed, added or deleted stops the pipeline, names the files and gives `ccx undo <docs run id> --apply`.
  Changing nothing is `NOTHING_TO_CHANGE`, not a failure. With `--check`, ccx runs the check again after the docs
  stage itself (the stage is not asked to) and writes it on that run's record. `--dry-run`, the start lines and the
  receipt say which files the docs stage may change and which it changed (#917). That check after the docs stage
  says a broken check (`check_broken`) apart from a failed one, keeps its output in the run's folder
  (`check-after-docs`) and is ended by `ccx stop <docs run id>`. A `paths` pattern that can never match (a drive,
  `..`, a trailing `/`) is refused when the preset is read. Not seen by the docs check: `.gitignore`d files, `.ccx/`,
  `.git/`, files outside the repository, uncommitted changes in a submodule or nested repository, a file changed and
  changed back within the stage; edits made by hand while it runs count as its own.
- `ccx way --preset`: when ccx itself stops with an error inside a stage's run, that run's cost is counted as
  unknown (the total says "at least"), not as $0. The pipeline names each stage's run id up front, so an error
  after that run's record exists counts as unknown cost too, and another ccx's run started meanwhile is never taken
  for it. The past-cost median reads rungs with `rungs.split_rung` (model names with a colon, #1223) (#917).
- `ccx stop w-<id>` and `ccx resume w-<id>` (experimental, effect Unknown; #917 step 5): stop a `ccx way --preset`
  pipeline at the stage running now, and go on from there later. The stages that passed are not run again; a stage
  cut off in its run continues that run's session, and one whose run had ended before ccx was cut off is judged from
  that run's record instead of run again; the plan, the review's verdict, the cost so far, the cap and the pinned
  models carry over. The record is written at the start and the end of every stage, so a pipeline cut off by Ctrl+C,
  a closed window or a killed process can go on too. Before going on, changes to the working tree, HEAD or the branch
  since it stopped and a stage still to come that would now be done by someone else are listed and nothing runs ($0);
  the new `ccx resume --yes` (pipeline ids only) accepts them, after running `--check` on the tree first when one was
  given. `ccx stop w-<id>` also ends that check. A pipeline stopped at its cap goes on with
  `ccx resume w-<id> --max-usd <more>` (`--max-usd` now goes with a pipeline id; without it the cap it started with
  is used). The docs stage's "documentation only" adds up over its runs across resumes; the snapshots it compares are
  written down as file listings in the pipeline's own folder (nothing is left in the repository) until the pipeline
  is over. A usage-limit stop says when the limit resets
  and how to go on. A second `ccx resume` of the same pipeline is refused while one runs (an OS lock; where the file system
  takes none it goes on and says so, and `ccx stop` says it cannot confirm). A `ccx stop` that comes as the last
  stage ends says the pipeline had already ended, and how. The pipeline's
  receipt now prints the resume command and the `ccx undo` commands in order. `ccx stop` / `ccx resume` with a run id
  are unchanged. The stop and resume code is in `ccx/pipeline_resume.py`.
- Fix: the session-start summary of a long handoff (over 2000 characters) no longer drops what was decided. Sections
  whose heading says decision / constraint / must keep / agreed (whole words) or 决定 / 约定 / 约束 / 必须保留 / 已定
  are shown first, with a budget of their own (3000 characters, about 750 tokens) apart from the 2500 for the other
  sections, which read exactly as before. The budget is cut per entry (a bullet or numbered item with the lines under
  it, or a paragraph), shared equally between those sections, with a count of what was left out; one entry longer
  than its share shows its beginning and says so. When other sections are cut, the summary ends with one line saying
  so and which were not shown. "Not decided yet" headings (未决定, 待决定, undecided, open / pending decisions) count
  as open questions and are kept among the other sections. A handoff without a decision section, and a short one,
  read exactly as before (#1260).
- A handoff's decision / next / in-progress / open items are now numbered (a stable id from the sentence, so the same
  sentence keeps its id in the next handoff) and checked against what the incoming assistant was actually given at
  session start (#1258). The start text gains a short paragraph in only two cases: decisions or constraints the
  previous handoff had that this one neither carries, rewords, finishes nor mentions are named (at most 5, "may have
  been dropped on purpose; confirm before you act"); and items of the handoff that are not a whole line of the start
  text (a long handoff cut for length, an older one shown as one line) are named. Otherwise not a character is added.
  "The previous handoff" is the nearest older one that is either handed to the writer or from the same writer to
  the same reader (only the first line of each file is read); an unrelated one is not compared. At session start the
  look-up and the comparison of decisions are done for the newest 3 pending handoffs only, with cheap bounds and a time
  limit, so they stay well inside the 2 s start-up budget. `ccx project status` gains a `handoffs` field (only when a handoff
  exists): per handoff how many items, what is new / gone / reworded / done / still mentioned since the previous one,
  and per assistant whether its items were in the start text ("all in", "partly in", "not in any start text yet", or
  "unknown": shown before items were tracked, or edited after it was shown). ccx can only say an item was put in the
  start text, never that it was read; a handoff with no list items (hand-written, auto-assembled) is reported as "no
  item-by-item check was made". Each new handoff also writes `<handoff>.items.json`, and the start text records per
  assistant (newest 20 handoffs, atomic write) in `.ccx/handoff.shown.json`; both are in the git ignore list, and a
  missing or outdated list file is read again from the handoff text.
- A page on the fixed pipeline from one sentence, `ccx way --preset` (experimental, effect Unknown; #917 step 6):
  [docs/pipeline.md](docs/pipeline.md) / [pipeline.zh.md](docs/pipeline.zh.md). It covers what it is, where a lineup
  of your own goes (`<hub>/ccx/tiers.toml`), two lineups to copy (Claude with Codex; no Claude: GPT through Codex with
  Gemini, which has never run on a real machine), looking with `--dry-run` before `--yes`, `ccx stop` / `ccx resume`,
  the spending cap (from `[run] max_usd` only: `ccx way` has no `--max-usd`, #1262), what the docs stage cannot see,
  the snapshot cost in a repository of tens of thousands of files, and `ccx undo`. Every command and lineup on the
  page is run with the fake CLIs by `tests/test_way_guide_917.py`. Linked from the documentation index, `features`
  and both READMEs.
- The `project-manager` skill says when to use a lineup: only when the person has one of their own and asks for it
  (`ccx way --preset <name> --dry-run`, then `--yes`; `ccx resume w-<id>` after a stop), and not to mention it
  otherwise; before running, it says who does each stage, the past cost and the cap, and asks once when
  there is no cap or the cost is unknown. Its description is unchanged; its body grows by about 204 tokens (read only
  when the skill is loaded).
- `ccx stop -h`, `ccx resume -h` and `ccx way -h` say what they do with a pipeline id: what stops, what goes on,
  what `--yes` and `--max-usd` mean there, and where the cap comes from. Wording only: no option added or removed.
- Experimental (#1259, first part): a piece of a plan can name what it shares with others in `uses` (`port:3000`,
  `db:<name or path>`, `file:<path>`; the task-split skill text names it and `ccx q add --plan` / `ccx batch` take it;
  only these three prefixes are known (`dir:` is not: write a folder as `file:<its path>`, the error says how), a bad
  one is refused before anything is added). Pieces that name the same thing never run at the same time: in one queue
  next to the `files` rule (`ccx/queue.py`), across project folders on this machine through a small claim file in the
  hub that `ccx q run` and `ccx batch` take before a piece starts and remove when the piece is over, review fix rounds
  and retries included (`ccx/resources.py`). A claim belongs to the ccx process that made it and its queue item; the
  run records are asked only when that process is gone, and are read before the claims lock is taken, not under it.
  Reading all claims, deciding and writing one's own is one step under `ccx/oslock.py`; when the lock cannot be had
  it is said and no promise is made. A claim whose piece is certainly over is removed when found.
- First in goes first (not guaranteed to the second across folders: a piece gives up its place while this run's own
  parallel places are full, and is queued afresh when one frees up). A piece that has to wait keeps its place in the line (the time it first asked), holding back
  only later ones, so nobody waits for each other; its record goes with its process. A held piece is asked about again
  every few seconds, also while other pieces of the same run are still going (`ccx q run --lanes`: a round runs to its
  end first, so held pieces give up their place when the round starts). Nothing is ended. What cannot be told
  (unreadable claim or record, another machine, a process whose start cannot be read, no lock) is `unknown` and never
  holds a piece; so is a piece that names what it uses running beside ones that name nothing (on its own receipt only).
- `ccx q run` / `ccx batch` print `resource_clash` (who waited for whom, `unknown`, `gave_up`) and a stderr line when a
  piece starts to wait; `ccx q ls` shows "waits for ...". Waiting is capped at 2 hours added up; what did not start is
  said to be left as it was, and `--once` says the same. `ccx batch` keeps the plan's order in its results, lists the
  tasks it did not run and exits 2; `ccx q run` exits as it always did (they differ, as before). With no `uses` and no
  clash the output is byte for byte what it was, and a queue file without the new fields loads and runs as before.
- Not done: two worktrees of one repository writing one file (settled when merging), same-GPU and quota-pool checks,
  `dir:`; `ccx batch --lanes/--merge` do not apply it; a sub-agent that is itself allowed to start more work
  (`max_depth` above 1) and needs what its parent holds would wait for it until the 2 hours end (by default a
  sub-agent cannot start work at all). Where ccx cannot read when a process started, a claim is
  `unknown` and does not hold anything across folders (inside one queue the rule works).
- `ccx resume w-<id> --yes` after a stage was stopped in its run and the files were then edited by hand (#1265,
  experimental): the continued run often changes nothing more, and it used to fail the pipeline as `no_changes`.
  Each run of a stage that changes files is now written down from the tree it started on to the one it left
  (`progress.spans`): what changed in a run is the stage's, what changed between two of its runs is the person's.
  A continued run that changes nothing more after the stage had done its work passes; its row says
  `this_run: changed nothing more` and `stage_changed`, while its run record still says `no_changes`. Hand edits are
  listed as `hand_edits` and named to the review (also when the review itself was stopped). Files are `unclear` only
  for a run that did start and whose end ccx did not see (its own run record's end snapshot is used where there is
  one; a run that never started is not a run); with such files the pipeline goes on and the receipt says to look at
  them (`look_at`); with neither kind of change it fails as before. A file both the stage and the person changed gets an `undo_note` (`ccx undo`
  leaves it as it is). Receipts and briefs name at most 20 files per list, with control characters escaped; the
  full lists stay in `pipeline.json`. Plain `ccx resume <run id>` is unchanged.
- `docs/pipeline.md`: at the spending cap, the step running then finishes and the next one does not start (it said
  the whole stage finishes).
- Reading a tool's own conversations and their usage (handoff `--from-transcript`, `ccx mem suggest`, the lead's usage, the recent-conversations list, the per-turn long-conversation hint, a stopped run's usage floor) now goes through the adapter's new `sessions` field (`ccx/sessions.py`). Claude Code and Codex read as before; a new tool is read once its adapter names a reader, with no change to the core (#1199 step 4, part a).
- A tool whose sessions ccx cannot read (Gemini CLI, Antigravity, DeepSeek TUI for now) is said to be unread ("ccx cannot read ... sessions yet") instead of being read as Codex or counted as zero.
- With one tool installed, `ccx mem suggest` and `ccx handoff --print` no longer name a tool that is not installed.
- The session start (`ccx mem delta`) adds one line when the person has set up lineups of their own
  (`[presets.<name>]` other than the built-in `code` and `full`): their names, and to preview with
  `ccx way --preset <name> --dry-run`, say who does each stage, the past cost and the cap, ask once when there is no
  cap or the cost is unknown (not when the person already settled it or said to just run it), then run with `--yes`
  (#1269, experimental). So "照我的阵容做" / "use my lineup" works without naming ccx. Nothing for someone with no
  lineup of their own, with routing.mode off, or in a sub-agent; a lineup written wrong is left out without an error.
  Only plain names are shown (letters, digits, `.`, `_`, `-`, at most 40), at most 5; the rest are counted. About
  100–110 tokens in English, 125–135 in Chinese, only for those who have one. Not added to the experimental slim
  start (`[lead] slim_context`).
- Tests: the two `ccx stop` tests for a run whose ccx process is gone (`test_parent_gone_stop_closes_the_record_itself`,
  `test_stop_after_ccx_died_records_the_usage_too`) now assert both cases of #1240 on every system, by patching
  `runners.proc_start`: a readable start that matches is ended; an unreadable one is only named
  (`stopped` false, `left_running`, `why`, no `resume`), with the record still closed and the usage still recorded.
  They failed on the macOS run of main. No product behaviour changed (#1272).
- A tool that only names a `sessions` reader is read as itself everywhere: `ccx lead --breakdown` and the token page say when its turns cannot be broken down, the A/B trial looks for its own session file, and one reader that fails no longer stops `ccx report` (it names the tool instead). The older adapter field `lead_events` is still accepted but no longer read (#1199 step 4, part b).
- A quota stop switches only to another installed tool that is not known to be logged out; with no other one installed, `ccx resume` says so instead of naming a tool that is not there.
- The usage page gives another tool (a third lead, an Antigravity sub-agent) its own stream instead of dropping it or counting it as pay per token; quota pressure covers every tool whose quota ccx reads; the board's names come from the tools that can lead (unchanged today).
- A tool whose tier table says effort "default" gets no effort setting when none is given, whatever its name (today only Gemini CLI, as before).
- `ccx handoff`: two handoffs of different pairs written in the same second (Codex to Claude, then Claude to Codex) keep
  their order. Their file names carry whole seconds, so the later one could sort first and be taken for "the previous
  handoff"; the second one now waits for the next second (at most about 1.5 s). File names are unchanged (#1264).
- Add: `ccx ui --changes [--project DIR] [--days N] [--seen]` prints, as JSON, what is new since this machine's last look
  (a new piece, a changed check, changed files or a verdict; at most 10 items and a total). Reading never moves the
  position; `--seen` does, after the list is built. The position is kept per machine in `<hub>/ccx/desk-seen.json`; a
  missing or damaged file means "never seen" (items listed by time, nothing marked new, and a note says so). The
  workbench page marks rows "new / check changed / files changed", adds a "since last look" filter and an "all seen"
  button (`POST /api/workbench/seen`, which marks what the page showed). `task-checkpoint` tells the assistant to run it
  when the person asks what happened while away (#1257).
- The switch-lead panel of `ccx ui` offers every tool that can lead (its adapter says so), not three fixed names; a tool without a "continue with" string of its own gets one made from its adapter's label. A running run's conversation and a lead's name are found through the tool's own `sessions` reader, so a third tool is followed too (#1199 step 4, part c).
- `ccx setup` reads the recent sessions of every tool whose reader lists them (the new `Sessions.recent`), and says which tools in its hints; `ccx skills stats` counts the loads of every tool whose reader counts them (the new `Sessions.skill_loads`) and says which installed tools it cannot count for, instead of showing none. The two columns are unchanged for Claude Code and Codex.
- A model the account is known not to have is swapped for any tool, not four named ones. The board rules, the `ccx peek` / `ccx say` choices in the memory blocks and the error of `ccx handoff` without `--by` list the tools that can lead (`--by claude|codex|dsh`; it used to list Gemini CLI, which cannot lead).
- `ccx undo`: three more cases of "undo did less than it said, or moved a file it should not" (#1210, #1222, #1237).
  A file the run put into the git index and then deleted from the disk (`AD`) is now listed (`unstage`), its content
  saved to `.ccx/undo/<run>/` and the entry taken out of the index, as long as it was not in the index when the run
  started (read from the snapshot stash's second parent, or from the new `start_index` when there was no commit; a
  merge commit as HEAD is not mistaken for it) and was in it when the run ended (`end_index`, new in undo.json; one
  made after the run ended is left, like any file that appeared then). When the run changed a `.gitignore` (edited,
  deleted or made a new one), a file that the .gitignore files of the start ignored is no longer taken for the run's
  new file: it stays where it is, listed as `left_ignored` (staged ones: `left_untracked`); the page's "partly undone"
  list and the workbench show it, and the page's confirm box sends such a run to the terminal. In a repository with no
  commit at the start, undo and a resume now compare with the snapshot's `start_tree` (the `base` in undo.json is
  still `HEAD`; this replaces "`ccx undo` does not read it" in the #1232 note): `--apply` really puts the start back,
  and a snapshot without `start_tree` is refused instead of reporting `applied: true`; `diffstat` says nothing there.
  Repositories with commits behave as before; fields are only added.
- `security.allowed_models` now holds on the paths that still started an unlisted model or only found out late (#1059).
  With the list empty nothing changes.
  - Started a model outside the list before: the quota probe (it ran the T1 model of an agent whose list excluded it;
    it is now skipped with a line on stderr), `ccx relay continue` (passes no model, so it is refused for a limited
    target, in the preview and with `--launch`), and the semantic-contract call (starts nothing for an unlisted model).
  - Refused late or by half: `ccx way` and `ccx discuss` check every step / taker before the first one starts (the
    planner no longer runs before the builder is refused); `ccx batch` leaves the refused task out as `do_yourself`
    (with `refused: "security.allowed_models"`) and runs the others; a pre-authorised `--proposal` is checked before
    its one use is taken.
  - Picked, then refused: the difficulty pick, `--to auto` by tier, the quota fallback and the independent reviewer
    now choose among the listed models (nothing listed that task-routing can rank: refused as before, exit 3, with
    the reason).
  - Wording: the plain receipt now carries `model_allowlist` (and `model_allowlist_earlier` when the list stopped a run
    twice); `ccx show` no longer waits 30 s for a fix round the list refused; a refused `resume --model X` says it was
    the model asked for, not "the last attempt's model".
  - Not covered, as before: sub-agents a sub-agent starts itself; `ccx fresh --launch` / `ccx send` are not
    sub-agent starts.
- macOS: ccx can now tell a process from a later one that got the same number, as on Windows and Linux (#1273). The
  start time comes from the system's libproc, to the microsecond; no `ps` is started. So on macOS a shared port,
  database or file named in `uses` also holds across project folders (#1259), and `ccx stop` ends a sub-agent whose
  ccx is gone when its number and start time match (before, it only named the number); one whose start differs is left
  alone. Records written before this have no start time and behave as before. No command, option, default or exit code
  changed; Windows and Linux are unchanged. Checked in CI only, not on a Mac in use.
- Tests: `test_every_event_is_what_the_whole_file_reader_gave` no longer depends on the order in which the file system
  lists two session files that hold a quota sample of the same moment (#1282). No product code changed.
- `ccx autonomy merge --apply` (and L2's auto-merge) no longer stacks a merge on top of one that a killed `ccx q accept`
  left unchecked (#1254). Holding the merge lock it now looks at the same records (#1229) before it commits or merges
  anything: when one belongs to the branch the project is on, it stops with exit code 2, merges nothing and prints the
  same `unfinished` as `q accept` (which piece, `prev`, `head`, the record file, the two ways on). A dry run says so
  and keeps the record; a record that no longer matches is dropped once with a note (`unfinished_cleared`), one of
  another branch is told in a line (`unfinished_elsewhere`). Without a record the answer and exit code are unchanged.
  New records also name the queue folder (`root`) so any command can judge them; older records are judged against
  the project's own queue.
- `ccx autonomy merge` and L2's automatic merge now merge into the working tree the run was given from. In a project that
  is a linked git worktree, they merged into the branch of the main checkout; in a submodule they always stopped. They
  are now also kept out while a `ccx q accept` or `ccx undo` is under way there. When ccx cannot tell which working tree it was, it
  merges nothing and says why. A linked worktree that the project list does not have goes by its main checkout's entry,
  or by a lower level in its own `.ccx/autonomy.toml`;
  for a submodule that is not in the list, name the project with `--project` (#1289).
- With two ccx projects in one repository, a `ccx q accept` in one no longer deletes the note about a merge that a
  cut-off accept in the other left unchecked. It stops, as the other project's own accept does, and says in which folder
  to settle it (`unfinished.queue`) (#1290).
- The session-start hook (`ccx mem delta`) does its two history-wide upkeep steps (probable verdicts for old unjudged runs, and the `ccx ability` table) at most once every 10 minutes per hub, marked by `ccx/startup-upkeep.stamp` in the hub and written before the work, instead of at every start. Their time grew with the whole ledger (550 ms at 3000 runs, 1.8 s at 10000, on synthetic data) and could take the hook's 2 s budget; a start inside the window now spends about 2 ms there. A missing, future-dated, unreadable or unwritable stamp counts as due, so the worst case is the old behaviour. What the start prints is unchanged except one count: a run that has just passed the 12-hour line is counted as waiting for you for up to 10 minutes longer (`ccx verify --sweep` judges at once, deleting the stamp makes the next start do it); `scripts/bench_hook_start.py` measures the whole hook on synthetic data (#1288).
- `--to <agent> --b N` no longer stops with "no rungs available for agents ..." when task-routing has no price rows for the
  named agent (Antigravity; `dsh`, whose models are rated under `deepseek`; any later tool) (#1235, #1199). It runs on
  the tier the difficulty maps to in the `[cold_start]` bands, with the model `[tiers]` gives that agent there (the
  nearest tier that has one, when it has none for that tier), and `route.unrated` says why: in `ccx route`'s plain lines,
  in the run's route and in `rung_why`. `security.allowed_models` still limits the model (a tier whose model it leaves
  out is skipped; none left: refused as before, exit code 3). An agent with no model in any tier gets the existing
  "add `<agent> = { model = ... }` under `[tiers.T1]` .. `[tiers.T4]`" line, no traceback (`ccx route` still only
  advises). Agents task-routing rates (Codex, Claude Code, DeepSeek) and `--to auto` pick and print exactly as before.
- A sub-agent that ended itself while processes it started still run now counts as still running for `ccx resume` and
  `ccx stop` on Windows and macOS too (#1236; Linux was done in #1240). macOS (experimental): the other members of the process group
  its number names, read through libproc (written without a Mac to run it on; checked in CI on main only). Windows has
  no group to ask for, so ccx follows the parent each process names (still named after that parent has ended), from the
  recorded sub-agent (its recorded start is needed) down through parents that are still running, and keeps a process
  only when it began after its parent did; while another process holds the sub-agent's number, only what began before
  that process did. Before, `ccx resume` went on beside them and `ccx stop` said "nothing to stop". A number can be
  reused, and a process whose own parent has ended too is not linked any more, so these are only ever named, never
  ended: `ccx resume` exits 3 and lists them (number, program, start; at most 10), `ccx stop` ends nothing and its
  answer's `left_running.others` lists them, and `ccx resume <run_id> --not-agent <the sub-agent's number>` goes on
  once they were looked at. Linux's message now lists the processes in the group the same way. No command, option or
  config key was added; with nothing left running the output, exit codes and timing are as before. Checked on Windows
  with real processes; not on a Mac.
- Fix: "run my lineup" (`ccx way --preset`) no longer skips the project's tests. The session-start hint and the `project-manager` skill now tell the assistant to add `--check "<test command>"` when the project has one, also when the person said to just run it. Kept: every command and option of `ccx way`; only text changed (#1306).
- Fixed: with only one vendor installed, the automatic review no longer records `not-run` and stops. It now falls back to a
  fresh read-only session of the same vendor on its cheapest rung (T1 only, never the costlier `[review] also` rungs;
  `security.allowed_models` and the `weak_daily` cap still apply). The result carries `independent: false` and a note
  that this is not a cross-vendor review; the one-line receipt keeps both, a same-vendor pass is not independent
  evidence (a weak check stays `UNVERIFIED`, and `ok_self_checked` still asks the lead to look). When even that cannot
  start or fails, `needs_lead` says no independent review took place (appended to any earlier message). If the other
  vendors' reviewers were blocked by `security.allowed_models`, the note says so. `--review off` still means no review;
  a reviewer from another vendor is still preferred (#1315).
- A same-vendor pass is never the independent review that automatic decisions need: `assessment.review_status` reports
  it as `not-independent`, L2 `autonomy merge` refuses it ("reviewed by the same vendor: merge it yourself"), `ccx q
  accept` and the 12-hour probable verdict do not count it as review evidence (a passed check alone still can).
  On the cheapest rung there is usually only one model per vendor, so the same-vendor reviewer often is the same model
  as the worker's; a different model is not guaranteed.
- A read run whose task asks for a one-word reply (for example "Reply with the single word ok") is no longer reported
  as `no_answer` / ok=false when the sub-agent answers with exactly that word (#1323); the task must ask for it
  explicitly ("reply with ok", "只回复好"), merely mentioning it is not enough. A placeholder summary
  ("ok", "done", empty) the task did not ask for is still `no_answer`.
- With the credential guard on, it also covers the database folder set by `CODEX_SQLITE_HOME`:
  its `*.sqlite*` files get the same Claude deny rules and Codex profile entries as those in the Codex home (the value
  from ccx's own environment and from the sub-agent's, relative paths resolved like `CODEX_HOME`), and Claude also gets
  `$CODEX_SQLITE_HOME/*.sqlite*` and `${CODEX_SQLITE_HOME}/*.sqlite*`. Unset or equal to `CODEX_HOME`: the path
  rules are unchanged; only those two variable forms are new (#1330).
- `gpt-6.3-astra` (xhigh, max) is now a rung in the task-routing table, priced at its own entry, marked `unmeasured`: no
  automatic pick (`ccx run`, the quota fallback, the climb after an explicit `--model`, the swap for an unavailable model) chooses it until an outcome is recorded on that rung. It is
  reachable with `--model`, roles, and a `security.allowed_models` list that leaves only it, which used to end in a
  refusal (#1313). Defaults are unchanged: `config/tiers.toml` is untouched, and a test checks that 378 picks
  (agents x tradeoff x difficulty x verifiable) equal those of a table without the rungs.
- Escalation chains in `task_routing.py` step to a strictly stronger rung, and on equal strength prefer the same model,
  so a sibling model is not counted as a second chance (it would have removed the "split" advice).
- `learn.ladder_after` (the climb of an explicit `--model`/`--effort` run) skips unmeasured rungs and takes only strictly
  stronger steps; `learn.substitute` uses an unmeasured rung only as a last resort (when an allow list leaves only it).
- `ccx ui --changes` can now read past its first 10 items: `--offset N` and `--limit N` (page size, default 10, 0 = all)
  pick a page, and reading a page moves nothing. The JSON adds `offset`, `more`, `remaining` and, when more follow,
  `next_offset` next to `total`; the note says how many are not listed and which `--offset` shows the next page.
  `--seen` marks only the items that call listed once a last look is recorded (an empty page marks nothing;
  `--limit 0 --seen` marks all; with no record yet it marks all, #1336). Items are
  told apart by run id, never by title (#1334).
- A check written into a plan or handed back by a sub-agent runs a command only from an approved list: the `check` of
  a task in `ccx q add --plan` or `ccx batch`, and a queue piece's own check that `ccx q run` and `ccx q accept` run.
  The parts of a SPLIT drop any check the sub-agent wrote for them and take their parent's check and its origin
  (none: no check, not verified). The list is the new `[check] plan_commands` (`ccx config set
  check.plan_commands "pytest -q;ruff check ."`, compared exactly), empty by default. Such a check may otherwise only
  look at files: `{"file_exists": ...}`, `{"file_contains": {"path": ..., "text": ...}}` and `{"changed_only":
  [patterns]}` (paths stay inside the folder the check runs in; changes count from the run's start, or for
  `ccx q accept` from the branch tip before the merge). A command that is not listed, an unknown kind of check or a
  path outside is not run: the piece has no check (assessment check `missing`, not verified) and `check_not_run` in
  the run record, the receipt, `ccx batch` results, `ccx q run` rows and `ccx q accept` rows says why; `ccx q add
  --plan` warns when the plan is added. A `--check` you type (`ccx run`, `ccx q add --check`, `ccx q accept
  --check`, `ccx way`) runs as before. `ccx q add --check` also notes the check in ccx's own state
  outside the project; an item that only says its check was typed is treated like a plan's. Run records keep where a
  check came from (`check_origin`, and a plan's own words in `check_spec`): `ccx resume`, a restarted step and a
  cut-off `ccx q accept` resolve a plan's check again, and a record from before this version runs only a listed
  command. `changed_only` starts git by its absolute path, with settings passed through `GIT_CONFIG_*` that
  switch off fsmonitor, hooks, the repository's own filter drivers (a local git-lfs filter too, which can only add
  changed files), submodule processes and lazy fetch; changes inside a submodule's
  folder are not counted. git older than 2.31 ignores those settings, so with it changed_only is not run (not
  verified). It counts both paths of a rename, and is not run for a piece
  `ccx q accept` finds already in the branch. The sub-agent is told what a plan's check looks at, not ccx's command
  line for it; each piece of `ccx batch --merge` reports its own `check_not_run`. Behaviour change: plans whose checks
  are commands no longer run them until the commands are listed; queue items added with `ccx q add --check` before
  this version say so in `check_not_run` and are treated like a plan's check (add them again with `--check`, or list
  the command). Docs: [advanced](docs/advanced.md), [threat model](docs/threat-model.md).
- Fix: `ccx stop` reports a run as stopped only when its process is confirmed gone; otherwise it answers `status: stop_unknown`, exits 2 and says what to check next. New `ccx stop --abandon` stops tracking a run without ending its process (recorded as `abandoned`, experimental). Idea from orca (MIT), see THIRD_PARTY_NOTICES.md (#1340).
- Fix: a result is settled only against its own dispatch. Each launch carries a task id and a dispatch id that the sub-agent echoes; ids that are present but differ are recorded as `stale_receipt` and not settled (missing ids settle as before, noted as `receipt: missing`). The queue writes a result back only while the item still names that dispatch as live, so a late result from an earlier dispatch no longer completes a newer one. Idea from orca (MIT), see THIRD_PARTY_NOTICES.md (#1338).
- `ccx ui --changes --seen` with no record of the last look (or an unreadable one) now marks only the items that call
  listed, as it does once a record exists: the items on later pages stay new for the next call. The record written
  then keeps its position at the time of the oldest unlisted item. The note and `--seen` help no longer say it marks
  all (#1336).
  With no record, `--seen` on a page that lists nothing although items exist (such as `--offset` past the end) writes
  nothing and leaves `marked` false; the note says so.
- Change: a queue piece counts its failures. After a failure it goes back to todo; the failure that reaches `defaults.queue_failure_limit` (config/tiers.toml, default 3) marks it failed and `ccx q run` no longer dispatches it. Run it again by hand with `ccx q run --retry ID --force --reason "one line"` (recorded on the item). Before, one failure was final. The limit 3 comes from orca (MIT), see THIRD_PARTY_NOTICES.md (#1337).
- Change: a queued write piece that finishes with no evidence (no passed check, no passed review, no verdict of the lead) is now `unverified`, not `done`: what depends on it keeps waiting until the lead reads the diff and runs `ccx q accept <id>`. Read pieces and pieces with a passed check or review are `done` as before (#1339).
- An autonomy level of L0 (propose only) now also applies to a plain `ccx run` and to `ccx q run` / `ccx q resume`
  (no `--project`, no `--autonomy`): they dispatch nothing without `--approved` (new on `q run`/`q resume`), or, for
  `ccx run`, a `--proposal` the person answered yes to. The level is read for the repository the folder belongs to
  (a linked worktree and its main checkout both count, the strictest project file wins), also when the run starts in
  a subfolder. At L1 and L2 a plain run is unchanged (applying L1 rules to every plain write run would be a breaking
  change, so it is left out). A project `.ccx/autonomy.toml` that exists but cannot be read (not TOML, not UTF-8, a
  folder, a link that leads nowhere) now counts as L0 (it was ignored), also with `--project`; a whole-number
  `level = 0` counts too. With `--project` only that project's catalog path is read, as before, so a worktree's own
  file does not count there. A stopped `q run` lists the ready pieces, `q resume` also the ones it would continue.
- `ccx q hold <id> --question ... [--options a,b]` keeps a queue piece from being dispatched until `ccx q decide <question> --answer ...` answers it (#1352). The first answer is kept, the same answer again succeeds, a different one fails with `answer_conflict`; with options an answer must be one of them. The answer goes into the piece's brief, and `ccx ui` lists open questions. Idea from orca's decision rule (MIT, see THIRD_PARTY_NOTICES.md). Docs: [advanced](docs/advanced.md).
- `ccx stop --all` (#1353) first marks the hub "no new dispatch" (kept across restarts), then stops every running delegation and queue run with evidence: `stop_unknown` when an exit is not confirmed, and a list of what ccx cannot reach. While marked, every dispatch is refused; only a person clears it with `ccx stop --lift` (asks, or `--yes`). `ccx stop <run>` on a parent also stops what it dispatched. Idea from orca's worker-stop (MIT, see THIRD_PARTY_NOTICES.md). Docs: [features](docs/features.md).
- Add experimental `ccx notify` (off by default) for silent local alerts about finished work, pending decisions,
  failed checks and low quota. It holds alerts during full screen and shows only fixed summaries and counts (#1359).
  More than two at once become one count line. Windows toasts use the registered Windows PowerShell app ID;
  failed sends back off up to 5 minutes and explain likely causes once; a damaged state file is kept aside and
  the watcher starts again from a baseline.
- `ccx ui` adds an experimental desktop agent view, off by default. Use `ccx config set ui.agent_friendly on`
  or open `/settings` in the same tab. Large, distinct bilingual buttons, inline command previews and persistent
  receipts keep decisions, independent reviews, queue budgets, tasks and progress in fixed positions (#1356).
- Add experimental `ccx now` for a read-only view of open runs, queue items, checkpoint tasks and board questions
  in the current project. Use `--all` for the full list or `--json` for the evidence behind each item.
- `ccx now` also lists the sessions people opened themselves in this project folder (Claude Code, Codex, DeepSeek; last 24 hours; read-only, no conversation text).
- Add `python scripts/fail_first.py` to check that selected tests fail at the merge base and pass in the current
  checkout, with a summary to paste into the PR (#1371).
- `ccx now` shows the current repository's open and recently merged GitHub PRs with CI and review state through
  separate cached, read-only `gh pr list` calls. `--offline` never calls `gh` and `--refresh` forces a new lookup.
  The card uses directly declared fetch URLs only. It skips lookup and cache access for config includes, enabled
  worktree config, matching URL rewrites and empty fetch URLs on the selected remote. It rejects malformed
  snapshots, invalid draft and merge flags and malformed issue references in cached PRs. A failed lookup still
  delays retries if the cache was damaged (#1375)
- Add an experimental one-use grant ledger (#1358). Each grant binds one preview to at most one execution
  across processes. No command or button uses it yet.
- Add experimental one-use `--grant ID` to `run`, `q run` and `q resume` (#1358). At the autonomy gate,
  `--approved` and a person-approved `run --proposal` now record and use a grant for that dispatch.
  A refused ID stops dispatch even when another approval flag is present. At a gate, `--approved` is now
  refused if the grant ledger is damaged or cannot be locked.
- With `run --bg` and a person's `--proposal`, only the child records the proposal answer, once instead of twice.
- Experimental and off by default, `lead.now_inject` adds an offline `ccx now` card at startup and per-session
  changes on later turns. Hooks never start `gh`. They count printed line endings on Windows, track sessions
  across short name changes, and avoid repeating updates on overlapping turns or after a week of activity (#1380).
- `ccx stop` on macOS: a sub-agent or queue runner that has ended but is not yet reaped by its parent now counts as
  exited. libproc was asked without the flag that finds such a process, so the exit proof from #1342 never came and
  the stop answered `stop_unknown` (exit 2). Fixes #1383.
- In desktop agent mode, the dashboard refuses actions requiring a person check and shows commands to copy
  while verification is unavailable. Stop and handoff keep two clicks. Queue budgets use `--lower-only`,
  and only a terminal can turn the mode off (#1358).
- Fixed: two `ccx config set` at the same time (or one and the switch in `ccx ui`) could lose one of the two changes.
  They now wait for each other, up to 10 seconds; after that nothing is written and the command says so. Fixes #1401.
- The project is renamed from relayline to relayo (#1384): the PyPI package, the Claude Code / Codex plugin and its
  marketplace are now `relayo`, and the README, docs, website and UI say so. The `ccx` command, `~/.ccx` and the `CCX_*`
  variables stay; history, records of real runs and frozen evaluation material keep the old name.
- An install made under the old name is still found, and `ccx doctor` prints the commands that move it over. The plugin
  marketplace keeps an entry under the old name: an unpinned Claude Code plugin goes on loading and updating. Codex keeps
  the old plugin working but refuses to update an unpinned one, so that one has to be moved by hand.
- `ccx doctor` warns when the plugin is enabled under both names (its hooks would run twice), and when both packages are
  installed: they hold the same files, so uninstalling `relayline` after installing `relayo` removes `ccx`.
- Moving over with pipx deletes the folder that ccx's hooks and skill links point into: `ccx sync --apply` now repairs
  both (the hub's links from `ccx skills install` too), and `ccx doctor` warns about a hook whose program is gone.
- Experimental: `verify`, `q done`, `q accept`, `undo --apply` and `q budget` can use a verified `--grant ID` once,
  with timed working tree reads outside the queue and ledger locks. Merges recheck each piece before landing and
  recording acceptance, and undo rechecks its file list and contents before writing. Commands report a spent
  grant even when its receipt cannot be saved. No command or dashboard button issues one yet (#1358).
- A repository of its own inside another project's folder no longer uses that project's queue, message board, memory and
  handoff (`ccx q`, `ccx board`, `ccx mem`, `ccx handoff`). Nothing is moved: what was written there stays in the outer
  project's `.ccx/`; run the command in the outer folder to go on using it. `ccx project init` in the inner repository
  gives it its own context file. Subfolders and linked worktrees find their project as before (#1425).
- A project set to L0 (`.ccx/autonomy.toml`, or its level in the catalog) now also asks before a plain `ccx run` or
  `ccx q run` in any repository inside its folder, one with a `.ccx/` of its own included. An inner repository without
  one still goes by the outer project's level too, so no run that asked before stops asking (#1425).
- Experimental verified dispatch grants for `run`, `resume`, `q run` and `q resume` bind task options and named files.
  Queue grants cover one budgeted batch. New or edited pieces need fresh approval. Recorded dispatch still works (#1358).
- A Claude transcript is no longer lost from sight when `ccx archive` moved it and could not write that down (a full
  disk, or ccx was stopped in between). When the archive record cannot be written, ccx puts the run's sessions back,
  says the run failed and stops there. A transcript an earlier move left in `ccx-archive` without a record is found
  again by the next `ccx archive --apply`, by `--restore` and when the session is continued. A `--restore` that could
  not be recorded says so and can be repeated. A different file at either place is never replaced (#1473).
- `ccx undo --apply` on macOS and Linux now makes the checks it makes on Windows (#1471). A recovery copy is written in
  a folder of its own, compared with the file or the staged version, and given its name only where nothing has that name:
  an earlier copy, one called `<file>.ccx-tmp` too, is never replaced. A file or index entry that changes while the undo
  runs, or whose copy cannot be finished, stays as it is and is listed under `not_restored`; the other files are still put
  back. A recovery folder that a link leads elsewhere is refused. These systems cannot hold a file still as Windows does:
  an edit in the instant between the last check and git's checkout can still be lost (#1491).
- Tests: the grant test for `q run --bg` waits for the background batch to end before queueing another piece, so a
  slow runner no longer lets that batch pick it up (#1506). The grants doc says a recorded queue grant's batch runs
  pieces added while it runs.
- **An agent that stops dead can be taken over (`defaults.crash_fallback`).** When a
  sub-agent's program ends with an error exit and no result, whatever the reason, and has no rung of its own left,
  another vendor's agent goes on once from the files as they are, also in a review's fix round (there also after a quota
  stop). Nobody goes on while something the first one started still runs, a tool of the vendor that reviewed the job
  never does, and `--no-fallback` still means no switch. The result says who went on, or why nobody did (`takeover`).
- **Whoever takes over is told how far the job got**: the task plus a relay packet of at most 4000 characters (files
  changed per git, the last check, the last words if the tool reports them). This also holds for the switch after a quota
  stop; there, a run that continued an older session now sends the task as a fresh one instead of "same session". `ccx/relaypack.py` is the one place that builds it.
- **Fixed: a Codex attempt cut off after an earlier attempt of the same run had answered** handed in that earlier answer,
  was refused as another dispatch's receipt (`stale_receipt`) and ended the run with that. The old answer file is now
  removed before each attempt starts.
- **Fixed: the task of a run that continued an older session is kept with that run** (`brief.md`), so its fix round's
  review and a restart of it no longer read the older run's finished task.
- `ccx agents --now` says which AI can take work now: one line per installed tool with its version, login, quota and
  models, each with its source and time, and who to give work to, with a reason (`--json` for the rows, `--refresh`
  to renew missing or old quota readings first). It asks no model without `--refresh`, and an unknown quota is never taken as
  quota left. `ccx doctor` asks the tools for their version and login with the same code (`ccx/available.py`), and the
  "quota is tight" line of routing and the page's quota windows are shared with it; routing's choices are unchanged.
  Plain `ccx agents`, `doctor`, `quota` and `route` print what they printed before.
- `ccx agents --now --refresh` reads the live quota from the tools that say it themselves, without a model request:
  Codex (`codex app-server`) and Antigravity 1.6.1 or newer (`agy usage`; also its models, `agy models`, and its login,
  `agy login --status`). Only Claude, or Codex when its own answer fails, still gets the tiny model request, and the
  output says so. `ccx doctor` and `ccx setup` show Antigravity's login too; an older Antigravity stays unknown. The
  account's address, id and plan are never shown or kept. `--to auto` chooses as before.
- `ccx agents --now` shows Antigravity's quota without `--refresh` and also when no model is configured for it (it starts `agy usage`, and
  `agy models` once a day; not with `quota.auto_refresh_min = 0`). A tool without a current reading that answered within
  the last hour (a ccx run, or your own Claude Code conversation) and has not failed since is now usable, with "how much
  quota is left is not known" as the reason, instead of unknown; one whose quota is known is picked first.
- **Antigravity needs no hand-written model** (#1539): `ccx run --to antigravity "task"` (also `ask`, `discuss`, `run --role`,
  `selftest`) runs on the model the account is set to and shows it as `default/default`. `--model` and `[tiers.*]` rows
  still win; `security.allowed_models` lets it through only as `antigravity:default`; ccx still never picks Antigravity by
  itself without a tier row. `ccx agents --now` says so (`by_name`).
- **Antigravity can be driven over ACP** (Agent Client Protocol, `agy acp`; #1539, experimental, **off by default**:
  `ccx config set acp.agents antigravity`). ccx answers every permission request itself and always with a refusal, then
  lets the agent finish what is left, where `agy` on its own flags ends the turn with an empty answer. When it is silent
  for a minute, ccx asks `agy usage`, and a used-up quota ends the run as `quota`. ccx's own client, no new dependency.
  Run on Linux with the real `agy` 1.6.2 against a stand-in for the model; not yet with an account or on Windows
  ([docs/acp.md](docs/acp.md)).
- `tests/test_adapter_contract.py` asks the same questions of every way ccx drives an agent, and
  `scripts/compare_ways.py --yes` runs one small task and one stopped run through both ways and prints them side by side.
- Fixed: an Antigravity run on its own flags reported its session id only at the end, so a run killed midway could not
  be resumed; and a refusal that ended the run with status `SUCCESS` now says what was refused.
- **You can say who reviews a run: `ccx run --reviewer AGENT[:MODEL[:EFFORT]]`** (also on `ccx resume`, and as
  `"reviewer"` per task in a `ccx batch` plan; `ccx q` does not keep it and says so). It turns the review on. A missing
  model or effort is filled in the order of the automatic pick (`[review] by`, T1, `also`), within
  `security.allowed_models`. Only the named model is asked: when it cannot answer, the review is `not-run` with the
  reason instead of going to somebody else. One of the writer's own vendor is allowed, and the result says the review is
  not independent; reviews that write tests (`[review] mode = "tests"`) refuse it. A name that cannot be used is refused
  before anything starts, also with `--bg`. The fix round, a resume and a run that goes on with another vendor keep it;
  when it cannot be asked any more by then, the work goes on and the review says why it did not run.
  Without the option nothing changes. Tested with fake CLIs only.
- **Fixed:** `ccx task resume` that moves a step to another vendor after a quota stop keeps the run's review setting: a
  step started with `--review off` was reviewed by the default after the move.
- **Fixed:** two texts of the previous change: the relay packet could carry a cut-off error as the agent's last words,
  and the note of a quota stop in a fix round contradicted itself.
- The shared and project memory, the board and the learned routing/split state are written under OS locks the system
  releases when their holder dies (`memory.os.lock`, `.ccx/seen/board.os.lock`, `<state file>.os.lock`), no longer under
  files that every waiter deleted after 10 s, which let two writers in at once and left `memory.lock` behind when the
  start hook was cut off at its time limit (every later start then waited 10 s and timed out). A command waits up to
  10 s as before, then stops with an error and writes nothing; a session hook (`ccx mem delta`, `ccx turn`) waits at
  most 0.5 s (and never past half its remaining time), skips that step with one stderr line and a `ccx doctor`
  hook-error line, and shows the skipped notes or messages at a later start or turn. The old file names are left to
  older ccx versions, so the two never delete each other's lock. The task-routing script carries the same lock (#1526).
- A verdict that `ccx accept`, `ccx q done`, `ccx undo --wrong`, a grant or the workbench writes while the learned
  state is busy is written all the same, and says so (`learn_skipped` in the answer of the command; a grant or the
  workbench says it on stderr). Its learning is left pending in the run record: `ccx verify --sweep`, the next
  session start or the next `ccx verify` of that run learns it. These
  wait 1 s for the learned state, not 10 s (accept and q done hold the queue lock meanwhile). `ccx verify RUN --ok N`
  on its own waits 10 s, then stops with an error and writes nothing.
- On a file system that refuses locks these files are still written without one, as said on stderr each time (#1692).
- Upgrading: an older ccx and this one do not exclude each other (they use different lock files; this one only waits
  while an older ccx's `memory.lock` / `board.lock` younger than 10 s is there). The plugin's hooks run the plugin's
  own copy, which `plugin update` keeps on its pinned tag, so after `pip install -U` the hooks stay old until moved.
  Safest: upgrade while no ccx runs (agent sessions with ccx hooks closed, no `ccx ui`, no delegated run), then do
  what `ccx doctor` prints to move the plugin to the new tag, and refresh the hub's skill copies (`ccx skills install
  --replace --apply`). Until both are done, lost cursor moves, lost journal lines on Windows and repeated board ids
  are possible when an old and a new process write at the same moment.
- Fixed: a session start whose later step failed printed nothing although a handoff in it was already marked as shown,
  so no later start told it. What was ready before the failure is now printed, with or without `hooks.timeout_s`; the
  failure is noted for `ccx doctor`. Fixes #1555.
- **Experimental: give work to other AIs over MCP** (`ccx/mcp_handoff.py serve|config --jobs look|read|write`,
  [docs/mcp-jobs.md](docs/mcp-jobs.md)). Four tools, `ccx_run`, `ccx_show`, `ccx_decide` and `ccx_note`, let one AI start
  a job through ccx, wait for it, read the check and the review, and stop it. Off unless you connect with `--jobs`;
  without it the six handoff tools are unchanged. Not offered to the AI: approvals, `--force`, skipping a review, its own
  check command, jobs from inside a job (also when the client does not pass on `CCX_DEPTH`: ccx then looks at the process
  tree). Tested over stdio with fake CLIs only.
- Fixed: a run that stopped because the account is out of allowance is now read as a quota stop in the words Claude
  Code ("You've hit your weekly limit"), Codex ("You hit your spend cap"), Antigravity ("prepaid balance is
  insufficient"), Anthropic and DeepSeek use, so ccx can hand the job to another vendor; a full disk ("Disk quota
  exceeded"), a tool-call, context, output-token or step cap and the OS file-watch limit no longer count as quota, and
  a full disk (or disk quota) stops for the person and says so, instead of trying the next rung. The reset time is
  also read from Codex's time-only form ("try again at 3:05 PM", today) and from a span ("Resets in 111h1m51s", any
  agent). Fixes #1574.
- **A takeover goes to an AI that can take work now.** With `defaults.crash_fallback` on, who goes on after an agent
  stopped dead is picked from the same answer as `ccx agents --now`, read at that moment: one that is logged out or out
  of quota is not started, one with little or unknown quota only when none with quota left can go on, and price decides
  only among equals. The result says what was known about the one chosen (`takeover.chosen`), or about each when nobody
  could go on.
- **Fixed: nobody took over when the first agent's model was named (`--model`), or when a tool had a model in one tier
  only**, and the reason given was wrong ("no other tool is set up"). The next agent now gets its own model, by the job's
  difficulty or the words of the task, from the nearest tier that has one. A quota stop outside a fix round still
  switches as before.
- **Whoever takes over is told to go on from the files, not to write them again**, with a line on each changed file: new
  or not, its length, whether Python can read a `.py` file, and which was written last. The same lines go to whoever
  goes on after a quota stop, or from an unfinished job over MCP (`after`). What it was sent is kept as
  `prompt-takeover.md`, secrets masked. A real run had shown a whole file written again.
- **An AI connected over MCP can ask who can take work now**: `ccx_show` with `part: agents` (no model is asked).
- `ccx agents --now`: when your own Claude Code conversation says that the limit is reached after the last quota reading,
  Claude counts as out of quota until a newer reading or answer, or the reset, instead of still showing quota left
  (#1603). A quota stop without a known reset time, of any tool, now holds as long as a reading counts
  (`quota.auto_refresh_min`, at least an hour), so that an older reading does not come back as quota left.
  A login refused in your own conversation counts as logged out, like one refused in a ccx run.
- A work queue file that is there but cannot be read for a moment (Windows, another program has it open) no longer counts
  as an empty queue (#1580). `ccx q add` then gave the new piece an id that was already in use, and the earlier piece was
  lost. ccx now asks again for up to 3 seconds; if the file stays unreadable, the command says so and exits
  with an error instead of writing over it. The session-start line says that the queue cannot be read instead of saying
  nothing.
- Every reader of a run's `run.json` now goes through `ledger.py`, which tells "there is no such record" from "it is
  there but cannot be read" (#1566). Windows refuses to open the file for the moment its run replaces it; about a dozen
  readers took that for "no record".
  - `ccx undo --apply`, a grant for it and the page's Undo button no longer take such a record for "not running". They
    read it again, and when it stays unreadable they refuse, name it and change nothing, as long as something says that
    its run may be at work: its heartbeat (or the locked record itself) changed within the last 10 minutes. When those
    dates cannot be asked either (a folder closed to this user), the folder's own date decides. A date more than 10
    minutes ahead counts for nothing. So a record that stays damaged or locked does not block undo for good.
  - This looks at the runs of every project: an unreadable record does not say which one it belongs to. A run that is
    running, with a damaged record further back in its chain, is in the way of an undo in another project too, until it
    has ended or `ccx stop` ends it; the refusal names it.
  - A review of a fix round whose first task cannot be found because of such a record says so to the reviewer and in
    its notes (with `[review] mode = "tests"` only to the reviewer, not in the notes), instead of silently
    judging against the list of issues.
  - The page says that a run's record cannot be read instead of "no ccx run", counts such records above the run list,
    and shows child sessions as unknown instead of none, or of a resumed run's children counted twice.
  - `ccx task resume` waits for such a record; when it stays unreadable it says that it does not know whether the step
    was delegated before (`delegated_before: null`, `unreadable_runs`), not "no".
  - `ccx repair` names the records it could not read (`unreadable_runs`). While one is locked, `ccx repair --apply` and
    `ccx doctor --backfill-kinds` change nothing: a later run would be charged for that one, or it would be left out for
    good.
  - `ccx way --stats` lists the runs it could not read (`unreadable`), `ccx ability` those that are locked, and a pipeline's receipt says
    when its undo list could not be worked out for such a run (`undo_unclear`).
  - One look over many records waits 3 seconds in all for locked ones, not up to 3 seconds for each; after that
    each is still asked for a second time.
- `ccx ui`, the workbench and `ccx now` read the ledger, the boards and the queues with the owning module's own line
  reader (`ledger.read_row`, `board.read_entry`, `queue.read_event`) instead of parsers of their own; the page still
  reads only the lines added since its last refresh. A line that cannot be read (damaged, not UTF-8, not an object, or
  without the fields every line has) is counted and the number is shown: a note on the home page and the overview, the
  count in the workbench's notice. One such line in a queue no longer stops the whole page; queue commands still refuse it (#1567).
- While queue commands refuse a queue, the workbench offers no accept or return for its items, and `ccx verify` on a
  run of that queue stops before it writes; before, the run got the verdict and the queue item did not (#1567).
- While a ledger, board or queue file cannot be opened, the `ccx ui` page and the workbench keep showing what
  they read before and count the file once. The workbench's accept and return, and `ccx ui --changes`, ask again for up to
  3 seconds; a queue that stays closed is named as the reason (#1567).
- A verdict or dismissal row that names no run counts as an unreadable ledger line (`ccx doctor`) (#1567).
- Codex usage that ccx cannot read is now "unknown", not 0 or a smaller number (#1564): when a Codex release renames or
  retypes a usage field, the run's cost is unknown, a stopped run is not charged a partial sum, live tokens and first-turn
  size show nothing, and `ccx report`, `ccx stats --summary`, `ccx lead` and `ccx trial report` count such session files in
  the new field `codex_format_unread`. A finished Codex run that reports no usage at all is of unknown cost too. When only
  a run's own sub-agent cannot be read, the known part stays (`usage_partial`) and counts for `--max-usd`; the run goes on,
  and stderr and `subagents_unread` in its record say that no spending cap counts that session.
  `--max-usd` cannot stop a run at work whose own usage it cannot read, and says so once.
- The A/B check of `ccx report` and `ccx stats --summary` leaves self-runs and delegated runs of unknown cost out of its
  means and says how many there are (`self_unknown`, `delegated_unknown`); a self-run of unknown cost counted as $0.
- A quota percentage in another form no longer stops `ccx report`, and `ccx lead --cache` also says so when Codex no
  longer reports the usage of single requests.
- The `ccx ui` page shows no live tokens for a running run whose usage is unknown; it showed the sum of its earlier attempts.
- Codex's words for usage, quota, model and turn end are spelled in one module, `ccx/agents/codex_log.py`; a test fails
  when another module spells them. Conversation text is still read where it was.
- The cache of compressed Codex sessions is rebuilt once: older entries took unreadable usage for 0.
- Context sharing (`ccx run --context`, `ccx peek`, the per-turn line), desktop notifications and the page's live token
  count ask a tool's adapter whether they can read it, instead of a list of names in each file. New optional fields:
  `context` in the adapter and `live_tokens` in its `sessions` reader; a new tool fills them in and nothing else changes.
  The memory blocks and the board's rules offer `ccx peek` for the tools it can read, not for all that can lead.
  The quota relay's two tools and the tools started on a chosen model are now one named list each (#1568).
- What was silent now says "not supported": `ccx peek` for a tool without a reader, a running piece on the page whose
  tool gives no live token count (Gemini CLI, dsh, Antigravity), `ccx handoff` / `ccx fresh` when a cheaper lead model
  was picked but ccx cannot start that tool on it, the plugin step of `ccx setup --advanced`, `ccx relay -h` (#1568).
- What an installed task-routing copy accepts is read from its function signatures, no longer guessed from a
  `TypeError`. A bug inside the skill used to be taken for an older copy: ccx called it again without quota, risk and
  kind of work and used that pick without a word. Now the function is called once and the error names the skill file
  and line. `ccx route`, `propose`, `run` and `batch` stop before anything starts (`run --bg` leaves a finished record);
  `ccx q run` stops and leaves the piece as it was, with no failure counted. One place is still the old way: writing an
  outcome back to the skill (`record_outcomes`) retries on any `TypeError`; that follows separately (#1565).
- What is already going goes on and says on stderr what broke: a run still swaps a model this account does not have
  (`route.routing_error`) and takes its quota fallback by tier (`route.fallback.routing_error`); the reviewer list and a
  handoff do without the skill's part (#1565).
- With an older installed copy routing works as before, and the answer has `not_considered`, a sentence: what the copy
  could not take, and the command that links the current one. Defaults nobody asked to change are not named. Shown by
  `ccx route`, `propose`, `run`, `batch` and `q run` (#1565).
- Fixed: a copy of the `task-split` skill in the hub that does not load, or is older than ccx, no longer makes
  `ccx verify` crash or drops what routing learns from a run; one line names the file. Fixes #1614.
- A plan (`ccx q add --plan`) and the parts of a split piece are written to the queue in one step (#1639). Before, they
  went in one at a time: when Windows refused a write half way, the first pieces were in, and a second try added them
  again. When the write is refused now, none of them is in the queue.
- A run that ended is no longer counted as a failure of its piece when the queue file or its lock is out of reach at
  that moment (#1632); the next `ccx q run` did the finished work again. ccx now tries again for about a minute. If
  that does not help, the piece stays `doing` with its run, no failure is counted, and the output says to use `ccx q
  resume`: it takes over the result of a piece that ended well and goes on with any other, in the same session where
  there is one. Nothing new is started in that batch, because the budget lacks what the run cost. `ccx q resume` also
  finds a run whose row had to wait for the queue when it started, and leaves a piece alone while the record of its
  run, or of its review fix round, cannot be read; it says how to settle such a piece by hand. A piece that
  could not be marked as started has not failed either.
- `ccx q run` no longer deletes the lock of another live `ccx q run` because it could not read it (#1633): two runs
  could then hand out the same piece. A lock that stays unreadable for a second means "not known": nothing is started,
  the lock stays, and the message says which file is held. A lock that is still empty gets that second too, for its
  owner to fill it in, before it counts as left over.
- `ccx archive`, and the archiving ccx does by itself, no longer put away a session that may be in use (#1634). A run
  that is at work while its record cannot be read (locked by another program, damaged, in a folder closed to this user)
  was passed over, and the session it works in could be archived. Now nothing is archived while such a run may be at
  work, by the rule `ccx undo` has (a heartbeat, or the locked record itself, changed within the last 10 minutes; of a
  closed folder only its own date can be asked, so a run that added or replaced no file there for 10 minutes is not
  noticed); a later archiving takes the sessions. When there is something to archive, `ccx archive` lists every run whose record it
  could not read (`unreadable_runs`), also those without a sign of life, which hold nothing back. A finished run whose
  own record cannot be read is left alone and the others go on; before, it ended the whole command with an error. Asked
  for by name with `--apply`, such a run counts as failed. A record with fields of an unexpected shape no longer ends
  the command either.
- `ccx repair` (#1640): it also names a run whose folder is closed to this user, or whose record is not an object.
  `--apply` says that it cannot tell, not "nothing to fix", when a record is locked, and "nothing to fix in the records
  that can be read" when one is damaged; the dry run says that its amounts can be too high then.
- Fixed: a queue piece that names an AI whose program is not installed was counted as a failed try, up to `failed`,
  although nobody had worked on it. It now stays as it was, the result says what to install (`refused:
  "not_installed"`) and the other pieces run. A one-time yes for a batch is not used up when none of its pieces could
  start. `ccx discuss --with A,B` asks for every program before the first turn is paid for. Fixes #1663.
- Fixed: `ccx batch --lanes` went on in the lane's session also when an earlier piece had moved it to another agent
  (out of quota, or a ladder that crosses agents), and asked that agent for the first one's model. Such a piece now
  starts its own session (`warm: false`), as in `ccx q run --lanes`. Fixes #1666.
- A write run that adds, changes or removes a git hook (in `.git/hooks` or the folder `core.hooksPath` names), or a
  setting or hook of a submodule (or another repository the index names) that makes git start a program, now ends there until a person has looked
  (`ccx held --kind git --ok`), as it does for the repository's own git config. The receipt names it, for example
  `hooks/pre-commit`. Installing hooks on purpose (`pre-commit install`) stops a run once. A script in
  a folder below the hooks folder that a hook calls is not compared (#1674).
- Before it gives out work, ccx looks at the settings a repository brings itself for the AI tool that would start there
  (hooks, MCP servers, plugins, command rules). A read run of Antigravity or Gemini, which cannot leave them out, waits
  until a person has looked: the refusal names the files and what they start, `ccx held . --kind <tool> --ok` in a
  terminal allows them as they are, and a changed file asks again. A read run of Codex starts without them where the
  repository has a `.codex` folder (`[codex_subagent] read_ignore_repo_settings`, on), as Claude's already did.
- A write run says in one line what these settings name and goes on, except when an earlier run of ccx changed them and
  no person has looked since. A new agent adapter has to say which such files it loads.
- Fixed: when a repository was held (`ccx held`) or a run stopped just before its first attempt, the words of a
  `ccx resume` never reached the session, and the next resume did not say them either. They now come first in the next
  message to that session, marked as not seen yet. The hint of such a run says that no sub-agent was started instead of
  pointing at an answer, and in the queue it costs the piece no try. Fixes #1681.
- Fixed: a stage of `ccx way --preset` whose run was kept from starting (`ccx held`, a stop) was taken as begun:
  `ccx resume w-...` sent "you were stopped, finish the task" instead of the stage's own text, so a fix round never
  got the review's findings. It now starts with its own text, or goes on in the last run of that stage that did
  start; files changed meanwhile count as edited by hand, also for the docs stage. Fixes #1715.
- DeepSeek Harness (`--to dsh`): a permission default saved in its `headless` profile or in `$DSH_HOME/cordis.patch.yml` ("Full
  access") no longer wins over the read-only or write mode ccx asks for. A session from before keeps what it started with: begin a
  new one with `--new`. Found by reading its source, 0.2.1-rc.3 and 0.3.0-rc.4; tested with a stand-in, not with the real program.
  If you had saved "Full access": write tasks ccx gives it are stricter too now, they write in the task's folder and the
  temporary folders only. When a task needs another folder, start it there (`ccx run --cwd <folder>`). On Linux and macOS, with
  DeepSeek Harness 0.2.2 or later, you can also name that folder in your own `tiers.toml`: `[permissions.dsh]`
  `write = ["--add-dir", "<absolute path>"]`. That holds for every write task until you take it out; there is no switch for a
  single run.
  Not covered: a sandbox mode written by hand into your own `cordis.patch.yml`.
  A run that ended early says why in one word (`turn ended: aborted`).
- Over ACP: a run ends at once as "quota" when the program says that the service refuses because the quota is used up, instead of waiting
  while it retries (told only to slow down, after 90 seconds without an answer). Antigravity 1.6.2 does not say so; it is asked, as before.
- Over ACP: most keys that a service repeats become `[key]` in the run's log and its error: the ones ccx gave the program, and what looks like one.
- Over ACP: when a turn ends as "cancelled" because ccx refused a request, the agent is told to finish without it, as after any other
  refusal; a mode that the program changes before the task is sent ends the run; a run that had its task and never
  said what it used counts as unknown, not as free, also when its quota or its login runs out after it had worked.
- The per-turn `ccx now` card (`lead.now_inject`, off by default) no longer says a run is "no longer listed" while its
  record cannot be read for the moment, and does not tell it again as new once it reads (#1719, as #1607 says: an
  unreadable record is not a missing run). While run or session records are unreadable (GitHub alone being unavailable does not count), the rows missing
  this turn stay in its cursor as they were.
- `ccx now`, both pages of `ccx ui` and the count at a session's start now also tell what waits for the person and is no
  run, piece or message: a job an AI asked for over MCP that needs their yes, a repository or an AI tool's settings that
  ccx stopped at until they have looked (`ccx held`), and a question on a GitHub issue (`ccx intake`), each with what to do
  or the line to type. Until now a job that waited was known only to the AI that asked for it. All of them read one
  list, `ccx/waiting.py`.
- Experimental `ccx ui --changes --reader NAME` keeps separate per-machine receipts for assistants.
  Use `--ack EVENT_ID` for a single delivered event or `--seen` for the page just listed. Changes include a
  recorded state, a short Chinese summary and available question or failure evidence. A review alone needs
  explicit independence to count as checked. Both feeds restart at offset zero after marking when news remains.
  A reader that acknowledged a stall gets a fresh ID on recovery. The person's last-look position and comparison
  rules stay separate. Tested with synthetic hubs only (#1316).
- During the initial scan of recent sessions, advanced setup warns once if it cannot read or write
  `mem-suggestions.json` and skips the rest of the scan. Setup continues without changing an unreadable file.
  Individual broken sessions are still skipped (#1408).
- CI now accepts a skipped `readguard-exec` job only when the plan explicitly says the check is unnecessary.
  A requested check must succeed before `ci-ok` passes (#1417).
- `ccx project --cwd DIR status` and `compact` now look up the project from DIR. A missing directory or a file
  returns an error instead of risking a write to the calling project (#1418).
- When a project folder is gone and another project uses its name as an alias, `ccx projects show NAME` now
  reports the missing path and names the alias holders so you can choose the intended project (#1420).
- Quota readings with out-of-range times, including milliseconds mistaken for seconds, no longer hide valid readings.
  Routing shows "Unknown reset time" if the system cannot format the reset date (#1424).
- A repository inside another project's folder with nothing in its own queue, message board, project memory or handoffs yet
  now says on stderr where those of the project around it are, in case they were used from here before, and how to go on
  with them (#1425).
- `ccx ui --changes --seen` leaves a valid personal record untouched when no unread rows remain and the offset
  is positive. It returns `marked: false` and points back to `--offset 0` (#1461).
- `scripts/fail_first.py` now counts a method with a failing `unittest.subTest` as failed even when pytest
  reports a pass for the method afterward (#1465).
- On Windows, `ccx undo --apply` moves new files into long recovery paths under `.ccx/undo/` even when the
  usual Windows path limit is in effect. Each move holds the parent folders in place and preserves existing
  copies. The result lists files that could not be moved and includes the Windows error number when available.
  Reported paths stay readable (#1467).
- CI: Give each main commit its own hygiene group so a later push cannot replace a pending check (#1470).
  Pull requests and other branches still cancel older runs on the same ref.
- On Windows, `ccx undo --apply` holds the recovery folders in place while saving tracked files and files
  that exist only in the Git index. It supports long backup paths and long source paths that Git can handle.
  Undo checks a symbolic link's text before and after publishing the backup and verifies the backup's identity
  before restoring the file. It checks the bytes of each regular copy and rechecks case-only renames.
  If a file is moved after preview or edited during another backup, undo skips that file and retains its staged
  entry. Previously checked copies stay protected through the remaining comparisons. Index-only backups
  stay protected until the staged entry is removed. Undo also checks for files that reappeared and
  newer staged versions, including parent or child entries. It compares working file contents before
  unstaging and keeps staged edits to tracked files that no longer have a working copy.
  A partial result lists which entries stayed in the index. Undo keeps earlier copies intact, can discard
  its own read-only copy after a conflict without changing file attributes and reports temporary folders
  it could not remove.
  If inspection or backup fails, undo names the affected files and preserves their working and staged copies,
  including both spellings of a case-only rename. A staged file hidden by a blocked parent or replaced by a
  directory stays in the index. Submodule pointers (gitlinks) are handled as before. Undo skips a checkout
  that would displace a retained staged addition above or below the path and continues with independent files (#1471).
  在 Windows 上，`ccx undo --apply` 备份已跟踪文件和仅存于暂存区的文件时会锁定相关目录，
  支持长备份路径和 Git 能处理的长源路径。备份就位前后都会检查符号链接的目标文本，恢复前还会核对备份身份。
  普通文件备份会逐字节核对，备份后会再检查仅大小写不同的改名。
  预览后文件被移走，或备份期间又有修改，就跳过它并保留暂存内容。比对期间保护已核对的文件。
  如果文件只存在于暂存区，撤销暂存前会一直保护它的备份。恢复前复查原本缺失的路径。
  撤销暂存前再核对版本和工作文件内容。暂存改动没有工作副本，或出现冲突的父子路径时，会保留暂存项。
  部分完成时只列出仍在暂存区的条目。
  发生冲突时会保留已有备份，可在不改文件属性的情况下移除自己的只读副本，并提示未能移除的临时目录。
  检查或备份失败时会列出受影响的文件，保留工作区和暂存区的内容。仅大小写不同的改名会同时保护新旧名称。
  父路径受阻或文件被目录替代时保留暂存文件，子模块指针（gitlink）仍按原方式处理。
  如果恢复父路径或子路径会移除应保留的新增暂存条目，撤销会跳过冲突路径并继续处理其他独立文件。
- Desktop agent mode checks the project folder before showing copy-only commands for a new task or board reply.
  The reply must still match the original sender and complete message. Chat previews check that the selected
  directory is still the same folder before confirmation and manual copying. When a project is replaced at
  the same location, the page keeps the text and clears the old selection. Action previews and receipts
  show literal arguments separately when they cannot be copied as a command.
  If the folder or reply target is unavailable, the page keeps the draft and explains why the command is missing (#1481).
- A read-only Antigravity run is no longer told that it can search text, find files and list folders. It cannot: `agy`
  dropped those tools from its default set in 1.2.7, and commands are refused in a read run, so a review read large files
  from top to bottom until it was stopped for its usage. It is now told to go by the paths and line numbers it has and to
  open only the lines it needs, and to say what it could not find instead of calling it missing.
- An agent that took over a review's fix round and only argued against the review, without changing a file, now counts as
  one of those who made the change, if its answer was the last one: another vendor reviews it, and when there is none
  the review is marked not independent.
- `ccx ask --model M [--effort E]` names the model of a quick second opinion (#1324), with the same meaning as
  `ccx run --model`: `--to auto` takes the agent that owns the model, `--effort` is used only together with
  `--model` (alone it prints the same note as `run` and is ignored), and a model outside `security.allowed_models` is
  refused before anything starts. Like `run --model` it is not a hard pin: ccx may swap a model the account cannot use (always within `security.allowed_models`). `ask` stays read-only, low effort by default, no escalation. Without the options
  nothing changes. Docs: [install](docs/install.md).
- `ccx ask --no-fallback` pins an ask hard (#1329): when the account cannot use the model, or the agent's quota is
  used up, the ask stops with an error (exit 2) instead of swapping the model or handing the question to the other
  vendor. It works with or without `--model` (without it, the agent's default T2 model is the one pinned). Note it is
  stronger than `ccx run --no-fallback`, which only closes the quota hand-off to the other vendor: for `ask` it also
  switches off the model swap, the way a pinned pipeline stage does. Without the option nothing changes. Docs:
  [install](docs/install.md), [advanced](docs/advanced.md).
- `gpt-6.3-astra` also has `low`, `medium` and `high` in the routing table, not only `xhigh` and `max`: where
  `security.allowed_models` leaves only this model for Codex (or it is the only one the account has), a small task now
  gets less effort instead of `xhigh`. Unmeasured guesses: with other Codex models there, no automatic pick takes one
  of the three before an outcome of a run with a difficulty is recorded on it. `ccx run --model gpt-6.3-astra` that
  fails its check now tries again with more effort on the same model (`--no-escalate` still stops that), and when the
  account cannot use the model, what runs instead goes by the effort that was asked, no longer always by `xhigh`. A
  review and work at `--risk critical` never run on one of the three, however ccx got to the model (a tier, a pick, a
  replacement, a climb): they get `xhigh`, unless the effort is named for them (`--effort`, a role, `--reviewer` with
  an effort, `[review] by` or `also`, a preset); one that `[review]` names for a model `ccx models use` has replaced
  does not count. `ccx task resume` keeps the risk of the run it goes on for, so its work is reviewed as that was. As
  for every model, a run picked at `low` starts lean, without most of your own Codex settings. A lead on one of the
  three efforts now gets the do-it-yourself comparison too.
- When ccx commits a piece's work, new files named like keys or password files (`.env`, `*.pem`, `credentials.json`
  and the like) stay out of the commit: they stay in the worktree and the answer names them in `left_out`.
- When a queue piece or a lane's piece could not be committed, the answer says why in `not_committed`.
- **A background run that ends by itself before its sub-agent started leaves a finished record with the reason**
  (#1613): no API key, a used-up `daily_usd`, no model for the tier, a missing input file, an autonomy level that only
  proposes, a crash. `ccx show ID --wait` in another call then says why at once instead of waiting out its whole time
  (540 s by default); after a crash the record also names the log. For `ccx run --bg`, `ccx resume --bg` and a run
  started from `ccx ui`. `--bg --wait` still prints the end of the log and now also the reason in `error`; the notice to
  the lead gives the reason of every refusal. Tested with fake CLIs only.
- Text given where a file belongs, as in `ccx run --brief "do it"` (read as `--brief-file`), now ends in one sentence that
  says so, not in a traceback, and with `--bg` before anything is started (#1670). The same for `--user-task-file`,
  `--question-file`, `--context-file`, `ccx handoff --file`, `ccx inbox --file`, `ccx q add --plan` and `ccx batch`.
  A `--user-words-file` that cannot be read still does not stop the run, but stderr says that the words are missing.
- Fixed: a `ccx_run` that its client cancelled while the job was still starting could leave the job in the MCP table for
  good, so the same `request_id` was answered with "already started" for a job that had been stopped. Now it starts a new
  job once that one has stopped (and says so until then); a job that had ended before the stop is kept. `ccx_show`
  without an id lists a job that has ended as `stopped`, `interrupted` or `finished`, not as `stale` (#1731).
- Experimental: `ccx run --carry-on TOOL[:SESSION] --to X`: X goes on, as a run, with a conversation of another tool's
  that stopped midway in this folder. Only one at a time in a folder: a second one is refused while the first is at work,
  also when that one's ccx was killed and its AI goes on alone. Nothing starts when it is not clear which conversation
  is meant, whether it has stopped (`--old-stopped`: you made sure), whether it was at work here (the session
  and `--cwd` both given: you know it was), or when a run has gone
  on with it already (`--again`). `ccx relay continue --launch` takes the same hold. What could
  only read is gone on with only reading, unless `--mode write` is given.
- The session-start notice, `ccx handoff --unfinished` and `ccx handoff --from-transcript antigravity` read the places in
  Antigravity's own logs as they are written there (each text has JSON around it): the notice can say in which project
  the work was, and the page lists the files without the extra quotes.
- `ccx run --carry-on`: ccx no longer runs `git status` and `git diff` in the folder for the page about the old
  conversation; the AI that goes on is told to look itself. Test files and test settings that conversation had changed are
  named in the result (`edited_tests_before`, never shown as `DONE`) and to the reviewer: the check's marks, the review
  and the undo count only from the moment it took over.
- **A project scanned through a link is treated like one scanned by its real folder** (#1578). The catalog holds
  a path as `ccx projects scan` was given it. With a symlink or junction in it, a plain `ccx run --cwd` and
  `ccx autonomy merge` did not find the project by its real folder, so its L0 was not applied and nothing said so. The
  catalog now also compares the real folders, by the one rule the MCP job tools had. `ccx projects scan --root .` writes
  full paths, so that it is found too (if you
  did that before: run it again in that folder, with `--root .`, then look at the levels).
- `ccx ui --changes` says in `next` that its list is what is new since the person last looked, and to run it again
  with `--seen` after showing it: an assistant that did not open the skill showed the list and never marked it
  (#1307).
- ccx compares its own settings, holds and approvals before and after an acceptance command. When something that was
  there is different, the result does not count: `check_broken`, with the files in the receipt
  (`check.own_files_changed`); no stronger model is tried, merged pieces get no follow-up, `ccx q accept` takes that
  merge back and stops there, a pipeline ends with the reason. Approvals added meanwhile are pointed out
  (`own_files_longer`) and change no result (`ccx/own_files.py`).
- For a check that is not pytest / unittest, the receipt and the review brief name the files the sub-agent wrote or
  changed that it may have run: those the command names, a `Makefile` or `package.json` behind it, and tests.
- The acceptance command (`--check`) no longer gets the AI logins on ccx's list (`ccx/childenv.py`, #1882), as sub-agents
  already did not get other vendors'. When a check fails and its output is about a login, or passes and names
  one of these variables, `check.login_hint` in the receipt says which ones ccx had taken out and how to pass one
  (`security.env_pass`); the record names them in `check.env_withheld`. Addresses, `GH_TOKEN` and names not on the list stay;
  `security.env_scrub false` restores the old inheritance. A check that calls an AI service needs its variable in
  `security.env_pass`; tests that skip without a key now skip there.
- CI: main has one full test run at a time. A run that has started is never cancelled; of the merges waiting behind it
  only the newest keeps its run. What a pull request runs is unchanged, and so is the personal-data check on every
  merge. CONTRIBUTING says how to find the merge behind a red run and how to get a full run of one chosen commit.
- CI: every test job runs its test files side by side, one pytest worker per core (`scripts/test_part.py --workers auto`,
  pytest-xdist), instead of on one core of four. The same tests run: the ones that hold the code to a few seconds of real
  time are marked `serial` and run on their own afterwards in the same job, and the job passes only when both runs do.
- CI: the Windows tests run in two parts at once (`scripts/test_part.py 1/2`, `2/2`), because the whole suite took
  95-113 of the job's 120 minutes and one run was cut off at the limit with every test passing. Every test file is
  in exactly one part (checked by `tests/test_ci_parts.py`); Linux and macOS still run it whole, and `ci-ok` is
  still the required check (#1192).
- `ccx agents --now` says how much quota is left and when it resets ("weekly quota 36% left, resets 12-26 17:33") instead of
  a bare share, names Antigravity's two quotas in words instead of `3p`, and shows a tool that cannot run without a chosen
  model as "no model set" instead of "not usable". Below it stands how to set one, and for Antigravity that it also takes
  work on the account's own model. In `--json` `used` and `usable` are as before; a row without a model has `set_model`
  (how to choose one), and an outdated reading in `quota` has `old`.
- `ccx agents --now`: when a run was stopped by the five-hour limit and your own conversation then met the weekly one, the
  tool stays out of quota until the weekly window resets (when that time is not known: as long as a reading counts), not
  only until the five-hour one does (#1664).
- Three tests that hold a job for Antigravity back now name the fake program: since an agent that is not installed is
  refused first, they failed wherever `agy` is not installed (#1766).
- A handoff left in `.ccx/handoff.md` by an old ccx, already named once at a slim session start, is not named again after
  the next handoff gives it a copy in `.ccx/handoffs/` (#1589).
- Inside: eight functions nothing in ccx called any more are gone (`pipeline.tree_changes`, `quota.claude_reading_age`,
  `learn.codex_quota`, `doctor.plugin_version_drift`, `subagents.has_parts`, `sync.codex_memory_block`,
  `autonomy.commit_worktree`, an adapter's `read_lead_events`), and `archive.finished_runs` is one function instead of
  two. This part changes no command, option or output (#1589).
- Fixed (Windows): a text of several lines given through a `ccx.cmd` kept its first line only, and ccx said that all was
  well: a handoff lost the rest (#1837). From PowerShell, and from a program that starts `ccx.cmd` with the text in
  quotes, all lines arrive now, with any `ccx.cmd`, also one of your own. Where ccx cannot tell for certain it does
  nothing, says so and names other ways: a text of several lines with quotes in it or a `%name%` that cmd.exe fills in,
  where what arrived is not its first line; a line break outside of quotes; ccx inside a longer `cmd /c` line of several
  lines, or called by a batch file that was given some; a line that ends inside a quote. Not always noticed: a text that a
  batch file takes from a variable or from another batch file, or that is pasted into a window, when the quotes in the
  first line of the whole command pair up; a text that was cut before another program started ccx
  (`npm run x -- "one<break>two"`).
- Codex usage keeps the current session's ID, parent and start time when older session metadata appears later in
  the file. Copied usage only sets the baseline, and newer sessions can still take over. Compressed files cached
  under the old rule are read again once (#1407).
- Ordinary `ccx q accept` rechecks the piece and its dependencies before merging and recording a verdict.
  A rejection during a joint check stands, including on the latest resume of an unverified piece or a dependency.
  If a run identified during acceptance becomes unreadable, ccx stops that piece. It can accept a passing repair
  even when the earlier rejection reached only the run record.
  In that case `q done` and its preview use the same repair as ordinary acceptance. Before saving a manual
  decision, ccx rechecks the queue item and its runs under lock. An unreadable repair cannot redirect the verdict
  to an earlier run. ccx remembers confirmed resumes even when a ledger row lacks the working directory.
  `q accept --dry-run` leaves the run folders untouched.
  Queue approvals name the run they cover. A dependency cannot switch runs during acceptance, even after
  a restart. If an older approval cannot be matched to a repair, confirm the repair with `q done`.
  The final write locks the relevant runs and the queue. Publishing a resume takes its parent's verdict lock
  before the new run becomes visible. A competing command that times out must retry.
  If `q done --ok 1` confirmed the same delivery while checking this piece or an earlier one in the batch,
  ordinary acceptance keeps the manual verdict and note. A changed piece or a rejected dependency still stops acceptance.
  If saving fails, ccx checks the run before unlocking. It tries to undo only the current merge when no verdict
  was saved and keeps the merge for recovery when a partial write is possible (#1414).
- Experimental local MCP handoff (#1442): exchange a short question and an unverified reply across clients,
  read project checkpoint counts and reconnect with the same ticket. Includes an offline two-client example.
  The endpoint is opt-in, with no changes to existing commands, client settings or dispatch defaults.
- Document a short-path recovery and a read-only spot check for incomplete Windows source ZIP extractions (#1444).
- Keep queue additions readable after a missing final newline and preserve Unicode line separators in text (#1446).
- Report the queue line number without showing the record or a traceback for non-object JSON and records
  that exceed Python's integer or nesting limits. Lists and read-before-write operations stop at that line (#1447).
- Keep quota and heartbeat requests on the current connection when the browser cannot replace a previous tab session (#1448).
- Test quota-off routing with a fake Antigravity CLI even when it is absent from the host. An installed CLI
  without a configured model stays out of the automatic candidate list (#1449).
- Check child Git overrides against both clean and inherited test inputs so the test launcher's own settings
  do not cause false failures (#1450).
- Keep Python traceback file names and line numbers, including those in exception groups and syntax errors,
  out of the P4 evaluator's login and quota checks on standard error. Actual diagnostics, failed result text
  and sub-agent receipts still count (#1451).
- `ccx now` retries the GitHub lookup immediately if the cache has the wrong root type or an invalid `pulls`
  field. A failed request still delays retries for five minutes unless you use `--refresh` (#1469).
  如果缓存的顶层类型或 `pulls` 字段类型有误，`ccx now` 会在下次联网读取时立即重新查询 GitHub。
  请求失败后仍会等待五分钟再重试，也可以用 `--refresh` 立即刷新。
- Try two scripted workers with real Git worktrees and a joint check. Run `python -I -S -B scripts/demo/joint_check.py`
  in a trusted source checkout, or use `scripts/demo/try-joint-check.cmd` on Windows. Watch the second change roll back,
  reopen the queue and verify the repair without connecting an account (#1479).
- An interrupted run now closes once even if its current attempt lacks an agent or model. Recovery keeps the recorded
  vendor and any usage tied to that attempt. Missing identity leaves the price unknown. Quota calculations and
  missing ledger rows now group every recovered attempt with no identifiable agent under `unknown`. Receipts for
  recovered attempts no longer borrow an earlier attempt's agent, model or effort (#1482).
  A saved attempt inherits missing fields only from the matching slot, with no conflict in agent, model,
  effort, vendor or CLI. Missing durations, including new attempts recovered without a usable start time,
  are counted in `seconds_unknown` and excluded from the total. During historical repair, a readable session
  total still counts toward the next run even if the original row must stay unchanged. Both repair and
  resume distinguish a recorded session total from the interrupted attempt's own usage. Recovery uses the same
  checks for all counters, retaining measured requests without estimating usage from a stale total.
  Recovery uses dated readings in time order. Damaged history does not imply a fresh session.
  Earlier session readings establish the starting count, even if the launch record is incomplete.
  A consistent undated count can advance the resume baseline without replacing a dated measurement.
  An invalid starting count cannot charge an interrupted attempt for the whole session. A later invalid
  reading cannot erase a confirmed increase. A request alone does not establish session growth.
  Zero-only session readings leave interrupted usage and price unknown.
  Repair ignores missing durations in unrelated, unchanged rows.
- The headless browser tests now wait for a readable port line if Chromium is still writing its startup file
  on Windows. The startup timeout stays the same (#1484).
- `ccx now` reports cancelled GitHub checks separately in the PR list and the short card. A cancellation alone
  no longer counts as a test failure or a passing check (#1489).
  `ccx now` 在 PR 列表和摘要中单列已取消的检查。仅有检查被取消时，不计为失败，也不计为通过。
- Tests only: use the same bounded retry when a background fake is still appending to its call log in the
  plain-run and queue autonomy tests. Persistent read errors still fail the test (#1492).
- The queue lock test now gives its simulated writer a short retry on Windows file conflicts. A lasting
  error still fails the test. The queue and its deadlines are unchanged (#1494).
- When a delegated step ends, ccx now waits up to one second for a checkpoint heartbeat already in progress.
  Interrupting a step still returns if the write stalls (#1497).
- `ccx sync --apply` and `ccx uninstall` no longer delete what Codex itself wrote inside ccx's block of `config.toml`, such
  as an MCP server from `codex mcp add`: it is kept and moved above the block (#1907).
- A Codex sub-agent started with its parent's history no longer counts the parent's earlier usage again as its own: on the receipt, in `ccx ui` and for `[subagents] max_usd` (#1644). A receipt written before this keeps its numbers.
- `--no-subagents` on Codex really removes its own sub-agent tools (#1880). On codex-cli 0.177.3 the model's catalog entry (`multi_agent_version`), not `--disable multi_agent(_v2)`, turns them on. ccx now also passes `-c model_catalog_json=<hub>/ccx/codex-catalogs/model_catalog-<content hash>.json`: Codex's own `models_cache.json`, read anew for each attempt, with that key dropped from every entry (about 600 KB, so one file per catalog, not per run). It does so only when the installed Codex wrote that cache itself (its `client_version` is that Codex's version), the child reads the same CODEX_HOME, and the cache lists the run's model; otherwise run.json and the receipt say `subagent_tools: told only`, and the brief's rule and the spend watchdog are all there is. A provider run whose model is in that catalog loses them too; one that may start agents and whose model is not there gets the `--disable` flags as before (`flags only`, nothing said in the receipt). Experimental: checked against a stand-in model only. Kept: every command and option; Codex runs that may start sub-agents are unchanged (`tests/test_codex_no_subagents_1880.py`).
  / Codex 上的 `--no-subagents` 现在会真正去掉它自己的子智能体工具（#1880）。在 codex-cli 0.177.3 上，打开这些工具的是型号目录里的 `multi_agent_version`，不是 `--disable multi_agent(_v2)`。ccx 现在另加 `-c model_catalog_json=<hub>/ccx/codex-catalogs/model_catalog-<内容哈希>.json`，内容是每次尝试现读的 Codex 自己的 `models_cache.json`，每一项都去掉这个键（约 600 KB，所以一份目录一个文件，不是每次运行一个）。只有这份缓存是当前装着的 Codex 自己写的（`client_version` 和它的版本一致）、子进程读的是同一个 CODEX_HOME、缓存里有这次的型号时才这样做；否则 run.json 和回执写明 `subagent_tools: told only`，这时只有简报里的规定和花费看门狗。型号在目录里的 provider 运行也一样去掉；允许开子智能体、型号又不在目录里的 provider 运行照旧只加 `--disable`（`flags only`，回执里不提）。实验性：只用假模型核对过。保留：所有命令和选项；允许开子智能体的 Codex 运行不变（`tests/test_codex_no_subagents_1880.py`）。
- The conflict check before and after every run reads the index: one `git ls-files -u` instead of `git status` and two
  `git diff`, so it compares no file and starts fewer programs. It reports the same conflicts. One that was staged since the
  dispatch still takes a `git diff` in a write run; a read run no longer lists it as waiting (#765, #766).
- **A job whose agent stops dead goes on with another vendor's by default, between Claude and Antigravity.**
  `defaults.crash_fallback` is now `["claude", "antigravity"]` (was `false`) and takes agent names; `true` means every
  agent and `false` none. Antigravity takes over only when `tiers.toml` has a model for it at the job's tier or above;
  as shipped there is none, so until you add one jobs move from Antigravity to Claude only. Codex is not named until
  it was tried for real. After one took over from the other, both have usually written part of the change, and a
  review by either is then marked not independent. A `tiers.toml` row that was only meant to make Antigravity a
  reviewer now lets it take over jobs of that tier or below as well. Back to before: `ccx config set
  defaults.crash_fallback false`.
- With it on, a quota stop also changes: the agents named are asked as well as Claude and Codex, by what is known of
  their quota now, and one nearly out of quota is tried when no other can go on; one without a usable model at the
  job's tier (`security.allowed_models` counts) goes on with one of a higher tier instead of stopping; and a review's
  fix round moves when the agent writing it is named.
- Before a job moves to another agent, git settings and hooks are looked at once more; if they changed, nobody is
  started, and the receipt says that a person has to look, not that the quota is used up.
- After a job moved to another agent or model in a session of its own, its review is no longer told that files the
  last one did not name may be another session's, unless the first one is known to have changed nothing: it may have
  written them. The review may then call files that really are another session's out of scope, as before #832;
  `--worktree` keeps them apart.
- `ccx doctor` says when `defaults.crash_fallback` was written by hand with a name ccx does not know or a wrong value.
- **`security.credential_guard` (experimental, off) covers more sign-in files.** Besides Claude Code's and Codex's:
  those of Gemini CLI, git, GitHub CLI and ssh, and `~/.claude.json`, where they exist. Not ssh keys for Codex on
  Windows.
- With the guard on, a Codex job is told only of files that are there, so nothing is made in the place of a missing one.
- `ccx config set security.credential_guard false` now also takes away the entries that Codex left on files on Windows
  because of the guard. Entries that were there before are left alone and listed.
- With the guard on, a Codex run on Windows is refused when a pattern stands for more than 200 files the first time it
  is named; name the folder instead.
- The docs and the warning now say that for Codex the deny holds for the files as they were when the job started, not for
  one made or replaced meanwhile. Naming the whole folder in `security.credential_dirs` covers what is made or replaced inside
  it, but on Windows not a file moved in from outside the folder.
- `run` and `show` of the MCP server: a job whose process ended before it wrote its record no longer counts as running
  when another process has taken its number since (seen on Windows): its start is kept next to the number (#1866)
- Docs: what a paid review by a provider showed (DeepSeek, one 24-line change, 3 of 3 planted mistakes, one of which ccx's
  own words to reviewers hint at, 0.0027 USD), and what it does not show ([docs/advanced.md](docs/advanced.md)). Reviewing
  with a provider stays experimental (#1791).
- Experimental: a provider in `[providers.*]` (DeepSeek, for one) can now review, not only be given work: write it in
  `[review] by` or `also` as `deepseek:deepseek-flash:high`, or name it for one run with `--reviewer`. It is asked only
  there; in `also` it comes after every subscription that can still review. One review may cost at most what is left of
  its `daily_usd` that day and of the run's `--max-usd`: it is stopped after the request that reaches that and not started
  with nothing left. Without its key, a `daily_usd`, a price for the model or budget left it is skipped, with the reason in
  `review.passed_over`. Its session is kept, so that its cost can be read while it works; `ccx archive` does not put it
  away yet, as with any run of a provider.
  `dsh` in `also` is asked the same way now (before, only in `by`) (#1791).
- A read-only run through a provider on Claude Code has no shell any more: such a run starts with `--bare`, which runs no
  hook, so the check of each command was off there. It gets a search of ccx's own that only reads (`ccx/readsearch.py`);
  before, it had neither Grep nor Glob.
- **Changed default:** `--to auto` no longer picks an agent billed per token. Before, setting `DEEPSEEK_API_KEY` was enough
  for unnamed work to go to DeepSeek and cost money. Such an agent now works only when you name it (`--to deepseek`) or
  write it in `[review]`. If you relied on the automatic pick, run `ccx config set routing.auto_paid true`; without it
  that work goes to your subscriptions, and with no subscription logged in it fails until you name the agent or turn the
  setting on (#1791).
- A command or option can now be removed, never quietly: its help says "not recommended" and what to use instead, a
  release goes out saying so, the maintainer says yes to the list it is on, and only then a PR removes it. Nothing is
  removed by this change. `tests/test_cli_surface.py` fails when one of those it
  lists is missing and not in `tests/data/cli_may_go.toml`; it now also lists what came with 0.7.0 to 0.8.2.
- When an agent's program ends midway and nobody takes over (Codex, as shipped), the failed receipt gives in `next`
  the whole `ccx run --carry-on ...` command that lets another agent go on from there, and says in `hint` what to
  make sure of first (#1853). The check, caps and reviewer asked for go with it (the caps count anew); one that no
  shell reads alike, or that holds a secret, is named to give again. Where there is no command, `hint` says why: nobody
  can take it, no conversation to read, a piece of the queue (`ccx q run` starts it again), a run told to stay with
  its agent.
  `defaults.crash_fallback` is as it was. Tried with fake CLIs only.
- Docs (eval): `side_cost_status = Pass` together with row-level `cost_unknown > 0` is accepted because every verdict path blocks unknown rows on its own; noted in the stage5 tools table and the P4 cost-accounting note (#775).
- Docs (eval): comments and a dated note say `lead_usage.output_tokens` is a sum of placeholder counts and systematically low, who reads it, and that the exact numbers are `lead_summed_usage` / `lead_model_usage`; no value changes (#771).
- Docs (eval): a dated note records that units using a native sub-agent (`fatnative`) are judged `cost_unknown` by design, to be measured on one real unit in the next preregistration (#776).
- `ccx way --preset` with `--check`: a docs stage that had nothing to change is shown as `NOTHING_TO_CHANGE`, no
  longer as `FAILED`, also after `ccx resume`; a docs stage whose check failed once no longer stays
  `CHECK_FAILED` when the check passes on `ccx resume` (#1305).
- The one-line receipt of a run whose sub-agent said that only part is done ends in `status=partial ok?` also when its
  check passed; it said `ok=true` (#826).
- A yes given after a `ccx q accept` that was cut off before its check ended no longer makes that merge count as a
  checked one: the verdict is written, `not_merged` says which command runs the check, and what waits on the piece
  starts only after it (#1521).
- A yes to an older repair of a rejected piece no longer approves the piece when a newer run of it exists, or when that
  one cannot be read: `not_updated` names the run to look at. A repair started again from the first run is recognized as
  well (#1652).
- What waits on a worktree piece starts only once its work is merged, whatever state the piece was in when you accepted
  it. `ccx q done ID --ok 1`, which `ccx q ls` told you to run before the merge, let it start without those files. When
  you merge by hand after that yes, or git cannot show the merge (an edited squash, work you did yourself, files left in
  the worktree), say `ccx q done ID --ok 1` once more; when the worktree is gone, once is enough. The answer says what
  still waits (#1219).
- `ccx q accept` lands work that is only uncommitted in the piece's worktree, as after a `ccx resume`; it refused it as
  "already accepted" (#1221).
- The queue learns `ccx verify RUN --ok 1` also for a piece whose check had passed; before, it reached only unverified
  pieces. So under `ccx q run --gate` it releases what waits on a piece in the project folder (#1219).
- A write run that `--max-usd` stopped before its review or a fix round leaves its piece `unverified` until you accept
  it, also when its check passed; the queue said `done` while `ccx q accept` refused the same piece. Naming such a
  worktree piece in `ccx q accept` is that acceptance, as for any unverified piece (#1367).
- A piece that was split is no longer closed as done when one of its parts was judged wrong (#1366).
- A review that lists a `[must]` item starts its fix round for that item alone; the other problems beside it are kept as
  notes, at most three (#1437).
- Tests a reviewer wrote (`review_mode = "tests"`) count as failed when they are marked `expectedFailure`, and their
  `setUpModule` / `tearDownModule` run (#1433).
- An edit to a file behind a linked folder that was there before the run (a junction on Windows) is seen like any other
  edit of an untracked file. Only its size and time are compared, the file is never read (#1654).
- When files were written or removed while a read-only run worked, the receipt says so and names them
  (`changed_meanwhile`). It is a notice: ccx cannot tell who did it, puts nothing back and does not fail the run
  (#1228).
- New: `ccx mcp add` (experimental) connects the project of the current folder to the Claude Code, Codex and Antigravity
  installed here over MCP, through each tool's own command, then starts each connection to see whether it works.
  `ccx mcp status` looks again, `ccx mcp remove` takes them out, and `ccx uninstall` does so for every project. Without
  `--apply` nothing is changed; without `--jobs` the AI can only look at jobs and leave notes. Tried on Linux with the
  three real programs, not logged in; not on Windows or macOS.
- `ccx sync` no longer copies the MCP entry that connects Codex to ccx over to Claude Code: it names the tool it is for.
- `ccx demo` first runs one small job in the terminal: two pretend AIs and the real ccx, one runs out of quota half way,
  the other finishes. `--page-only` leaves it out.
- The practice server knows `practice: half`: the first AI writes one file of two and has no quota left, the second writes
  the other.
- The README opens with what happens when a quota runs out, how far that is tested, and when not to use ccx. The install
  page starts with one path, step by step: what to type, what you should see, and what to do if you don't.
- The live `ccx ui` overview reads quota independently of the rest of the page. It shows when readings are
  old, unavailable or incomplete, counts damaged records and retries failed reads. The offline export
  remains a single self-contained file without live panels. A stalled panel script no longer blocks
  the overview. Invalid or older responses leave the last reading visible, and malformed window
  labels or durations are omitted from the display (#1423, #1421).
- Controlled cross-client handoff receipt state (`delivered` / `read` / `accepted` / `blocked`) and opt-in directed wake (`ccx handoff --handoff-id`, `--wake`, `--target-session`, `--ack`, `--write-receipt`, `--receipt-status`; `[handoff] auto_wake` off by default, never starts a daemon, never transfers lead authority, and blocks wake/receipt loops) (#1499).
- Cap older unseen handoffs listed at session start to keep start-up context bounded, and add dry-run-first
  `ccx project prune` to archive old seen handoffs/reports to `.ccx/archives/`, report stale project runs, and
  safely remove only clean, merged, inactive `ccx/*` worktrees (#1500).
- Session start (Claude Code, Codex): a handoff written for another tool that has not been shown to it at a session start yet is also shown (whole when nothing is addressed to the tool starting, else as one line), once per tool; one the tool starting wrote itself only in a new conversation and not once answered. The "other tool stopped mid-task" notice now gives way only to a handoff addressed to the tool starting. (#1519)
- `ccx now` lists Antigravity conversations opened in this workspace in the last day, read only from Antigravity's own index (`~/.gemini/antigravity-cli` and `~/.gemini/antigravity`, `conversation_summaries.db`), with their state (idle, busy, stopped) and "edits not read"; sub-conversations and ccx's own runs are left out. Experimental: checked against Antigravity CLI 1.6.1's index. (#1534)
- `ccx now`: a checkpoint task whose last progress entry is older than runs or PRs updated since says it may be out of date, with how many (JSON `later`); running checkpoints and sessions are left out. (#1550)
- Add read-only incremental run live stream endpoint (`/api/workbench/stream/<run_id>`),
  on-demand per-project guardrails & handoff receipt radar (`/api/workbench/health/<project_key>`),
  and shared browser/desktop `CcxStreamSurface` (`ccx/ui_static/stream_surface.js`) with pluggable `pty` transport.
- Antigravity CLI (`agy`) can take work as a sub-agent: `ccx run --to antigravity --model <slug from agy models>`
  (#609). **Experimental**: written from Google's pages and tested with a stand-in; what has been run
  with a real `agy` since is in [docs/acp.md](docs/acp.md) (#613).
  Read runs pass `--mode plan --sandbox` (plan is not a read-only guarantee), write runs `--mode auto`, which also
  edits other git repositories outside the task's folder, which ccx cannot see or undo;
  `[permissions.antigravity]` changes both. No model is built in: ccx does not pick it on its own until your tiers
  table gives it one, and only the program `agy` is looked for (adapter fields `command` and `needs_tier_model`).
- Antigravity's own conversation logs (`brain/<conversation>/.system_generated/logs/transcript.jsonl`, found through its
  summary index) are now read for the takeover notice and for `ccx handoff --from-transcript antigravity --print`, so a
  Claude Code or Codex lead opening a folder where Antigravity left a turn unfinished is told so once, read-only
  ("it may still be running, ask first": no stop record has been seen, so it never says "stopped"), and the
  handoff gives the goal, last words, files written and failed commands (experimental, written from record shapes;
  #1220). Its usage is still not read: spend, stats and `ccx mem suggest` keep leaving Antigravity out. A new adapter
  field `handoff` names a reader for `--from-transcript` alone.
- A new conversation is now also told when an earlier conversation of the same tool in this folder stopped mid-task
  (#1693, experimental, not yet run on real sessions), not only another tool's. The conversation now starting is left out by the id in the start hook's input,
  so this needs that id: a run without hook input, `resume` and `compact` look only at other tools, as before. Its
  own unfinished turn counts only once quiet for 2 minutes and is worded as "an earlier conversation, maybe another
  window still open"; a later stop of that same turn is said again. A conversation reopened within 2 minutes of a
  crash is therefore not told (a usage-limit or error stop is, at once).
- `ccx handoff --from-transcript` no longer gives "continue" as the goal (#1694). When the session's first message only
  asks to go on ("continue", "please continue", "接着做", "好的，继续"), the goal is taken from the session it
  continued, as the takeover mark in the hub records (up to three steps back), with this session's own first request
  beyond that; without a mark, the first message that says more; and when that session is known but cannot be read,
  or there is nothing else, the handoff says plainly that the goal is not in this session and points at it.
- Antigravity can be told at the start of a conversation that another tool, or its own earlier conversation, stopped
  mid-task in this folder (#610, experimental, not yet run by a real Antigravity). `ccx mem delta --as antigravity`
  is its SessionStart hook: it shows only the takeover notice, a handoff written to Antigravity or `any`, and one line
  on an unread handoff to another tool, as Antigravity's `injectSteps` JSON, and prints nothing when there is nothing
  to take over. It is installed only when the person turns on `hooks.antigravity_start` (default false) and runs `ccx sync --apply`; ccx then writes only its
  own `ccx-takeover` group in `~/.gemini/config/hooks.json`; `false` plus a sync, or `ccx uninstall`, takes it
  out. A new adapter field `start_notice` marks such a tool.
- `ccx ui --workbench` (experimental): warm paper, khaki and terracotta colours in place of the cold blue ones, in
  light and dark. Running and queued tasks keep a slate blue, and the button that returns work is outlined, so that
  they stay apart from what waits for you. A serif face for the page title and the name; PingFang SC on macOS.
- `ccx models --check` (experimental): asks Codex's and Antigravity's own programs which models the account has, without
  asking a model. `ccx models` shows one that turned up since as "to try"; nothing new is used by itself.
  `routing.find_models` (off) does it once a day at session start and says a new one once.
  `ccx agents --now --refresh` now asks Codex too for its list, once a day, as it did Antigravity.
- `ccx -h` now lists eight everyday commands instead of twelve: `setup`, `doctor`, `run`, `show`, `resume`, `stop`,
  `undo`, `ui`. `verify`, `mem`, `handoff` and `demo` moved to other groups of `ccx advanced`. No command or option was
  removed and all of them work as before; a test keeps the first screen at eight or fewer.
- Cost unknown, where only a ledger row is at hand (#1153): a run's row with a price (`ae_usd` is the known part) now
  counts the attempts beside it that have none (`ae_unknown`, #1214), in `ccx way` (`cost_chain.missing_cost_n`) and in
  the queue's "some cost unknown" mark. When a run record with readable attempts is there, the queue now judges attempt
  by attempt like `ccx way` instead of by the row (the row's `kind` is the run's last one): this can turn the mark on
  (a timeout before a quota stop) and off (a refused-on-the-spot attempt beside one that never started). `ccx way`'s
  `cost_chain.cost_from_rows_only` says how many runs it counted from a row alone (absent when every record was
  read). The queue's `_cost` and `_cost_unknown` skip an attempt that is not an object instead of raising. No
  command, option or config key; `ok`, `state` and exit codes are unchanged.
- `dsh` models find their rating for a model swap (#885): the adapter says which agent name its models are rated under
  in the price table (`Adapter.rated_as`, "deepseek" for dsh; "" for every other agent), and `learn.substitute` (a model
  this account cannot use) looks there when the agent has no rung of its own. The shipped table has one DeepSeek model,
  so no swap changes today. No auto pick changes (routing lists only the table's own rung agents), a dsh run's outcome
  is still learned under its own `dsh:` key, and `learn.unrated_refusal` is left as it was for dsh (it would add a
  sentence on dsh's default top tier, `deepseek-v4-pro`: waits for the maintainer's yes).
- `ccx undo --apply` now refuses, with exit code 2, when git cannot list the files the run added or the untracked
  files, as the overview page already did: nothing is put back, moved or recorded from an incomplete list (#1390).
- Memory suggestions, the intake state and the DeepSeek Harness archive queue no longer treat a file that cannot be
  read or holds broken JSON as empty: the command now fails with the file's name and the original stays untouched,
  so its records are still there once it is readable again. Writes to the suggestions file and the archive queue
  go through an atomic replace (#1391).
- A review that lists a `[must]` problem is never a pass, whatever its summary says, and a `[note]` no longer clears an
  untagged problem listed next to it. Reviews with only notes still pass (#1392).
- The test review no longer passes when a reviewer's test raises an exception inside `subTest`, or when a test marked
  `expectedFailure` unexpectedly succeeds: both now count as failed tests (#1393).
- A queue running several pieces in one reused session now checks its total budget before each piece, not only
  before the batch: once the budget is spent the next piece does not start, stays `todo`, and the receipt says
  `budget reached` (#1394).
- The parts of a split queue piece now share what is left of its budget after the run that asked for the split, at every
  level, and their shares are rounded down so they never add up to more than that (#1395).
- Codex usage no longer counts inherited history again when a resumed or forked session file carries several copied
  records: every record older than the file's own session start only sets the baseline. The fold cache version goes
  up so files folded by the old rule are read again once (#1396).
- When an archive or restore fails, `ccx archive` exits 1 and lists the affected sessions under `failed`. Retry with
  `ccx archive --apply` for archives or `ccx archive --restore <run>` for restores. Sessions that succeeded are skipped.
  Session-start cleanup stops retrying a run after three failed attempts. It protects sessions in a failed
  restore request until the retry succeeds, even if another run reuses the archive. Startup can still retry
  unrelated sessions in that other run. Resuming one session successfully allows normal cleanup.
  Resume matches the tool and session id across runs. The harness audit counts only successful archives.
  Interrupted copies preserve the original. Claude archives and restores keep both files on conflict. A shared
  archive is reusable only when readable and the live file is absent. Linux and macOS prefer exclusive rename and can
  fall back to a hard link. Copies are verified before publication. In both directions, hard links, copies
  and matching files leave the original as a `.bak` for recovery and late writes. If a backup move has an uncertain
  outcome, check the reported path for the original. Ordinary moves leave no backup.
  Restore retries leave later archives in place. The audit excludes deferred archives.
  Moves and shared archives are confirmed only if the destination still names the same file after reading.
  Where the filesystem supplies a file ID, reuse and restore check the saved file across runs.
  Cleanups keep the first check of an older archive through selection and retry without changing who can restore it.
  A blocked restore remembers the file it saw, including for older archives that had no file ID.
  Empty retries in old logs preserve pending restores.
  DSH retries follow the session across runs, regardless of order. A missing workspace or invalid session list
  leaves failed operations retryable. A failed Codex archive retry preserves a pending restore (#1397).
- Quota readings: a record of the wrong shape is skipped and counted instead of failing the whole read, and one session
  file that cannot be read no longer hides the others. `quota.pressure` and `ccx quota` report per agent whether its
  records were `ok`, `partial`, `empty` or `unreadable`, with the bad lines; the quota line of `ccx doctor` says when
  readings could not be read (#1399).
- `ccx run --project NAME` no longer starts in another project that has NAME as an alias when the folder of the project
  with exactly that name is gone: it refuses, names both and starts nothing (#1400).
  A sentence that says that name ("fix the NAME project") is refused too, also when it says the other project's name.
- An archived Claude session can be restored and resumed again after the archive was copied, moved to another disk or
  put back from a backup. ccx recognised the saved file only by its device and file number, so a copy with the same
  content was refused for good. It now also keeps the size and a digest of the first and last 64 KB, and no longer
  compares the device number. A different or cut-off file is refused, now also when it was overwritten in place;
  damage only in the middle of a file over 128 KB is not noticed. Existing entries gain the digest at the next
  clean-up while the saved file is still the same one.
- `ccx ui`: a button that starts an agent (`run`, `resume`, `q resume`) is now bound to the folder shown in its preview,
  as chat already was. If another folder is put at the same path before you confirm or during the person check, nothing
  starts and the page asks for a new preview.
- `ccx q accept`: a piece approved while its joint check runs (`ccx q done --ok 1`, `ccx verify --ok 1`) is no longer
  recorded as merged before the check has passed. When the check failed, the merge was taken back but the queue kept
  `merged`, so accepting it again said "already accepted" and pieces waiting on it could start without its code.
  Your approval is kept, and `ccx q accept` lands the piece again. `ccx q done` and `ccx verify` say so when a running
  merge kept them from recording one; for a branch you merged by hand, give the verdict again afterwards. A piece whose
  own check had passed still releases what waits on it with your verdict alone, now with that warning. An item left
  wrong by an earlier version is not repaired.
- `ccx undo` on Windows: a tracked file that had edits not yet staged when the run started, and that the run deleted,
  comes back with those edits. Before, undo took the entry in the git index for the run's own staged work, left the
  file missing and still recorded the run as undone (since #1487). The index entry stays as it was. This step needs
  git 2.23 or newer; with an older git, undo stops before it changes anything and says so.
- Fix Windows `PermissionError: [Errno 13]` in `ccx/ability.py:_lock` and `ccx/oslock.py:take` caused by writing/flushing byte 0 before acquiring the mandatory OS lock (#1503).
- The workbench's live output now shows what a sub-agent prints while it works, in foreground and `--bg` runs. ccx wrote
  `events.<n>.log` only when an attempt had ended and the page never read it, so a foreground run stayed at "No output
  yet". The file is now written line by line, and the page shows all attempts as one stream. After a `--bg` run ccx's own
  output (`bg.log`) follows. A page that is behind catches up at once instead of 120 lines every 2 seconds.
- Session start no longer marks a handoff as seen when the hook is cut off at its time limit before its text was saved, for example while another process holds the receipt lock: it is marked right after its text is saved as the hook's output, and nothing is saved or marked once the hook has printed at its hard limit, so the next start shows it. The receipt lock is now waited for 0.2 s when a handoff is shown; when busy, that receipt stays `delivered` until an explicit `ccx handoff --ack`, and the skip is written to `hook-errors.jsonl`. (#1509)
- The session-start line on delegated work waiting for you counts from a cache in the hub (`waiting-count.json`) up to 10 minutes old, counted again whenever the ledger changes (a run ended, a verdict or dismissal); counting read every run record of the last 7 days at every start and often ran past the start hook's 2 s limit. Changes to run records that leave the ledger alone show up at most 10 minutes late: a run folder deleted or edited by hand, a project root removed, a run passing 7 days, or a resume just started. `ccx ui` still counts live. (#1520)
- The ledger, the ability table and their locks no longer import the web UI (#1527, first step). The stop reasons
  that say nothing about the work moved to `ccx/stopreasons.py`, the ability table's lock (also taken for the ledger,
  hook errors and archiving) to `oslock.wait_lock`, and `project_root` to `ccx/runroot.py`; `ui.NOT_WRONG`,
  `ui.project_root` and `ability._lock` are the same objects as before. Writing a ledger row and importing
  `ccx.ability` or `ccx.sessionguard` no longer load `ccx/ui.py` (http.server, email, ssl). Same lock files, waits
  and messages. The `ccx` command itself still loads the UI while it registers every command; that is the next step.
- `ccx plan -h` / `--help` now print usage and exit 0 instead of "unrecognized arguments" (#1528).
- `ccx projects scan` no longer lists temporary folders: anything under the system temp folder (unless a root is
  itself inside it), `pytest-of-*`, and folders named `tmp` plus 8 characters with a digit. New `projects.exclude`
  (absolute paths) leaves out more folders. Entries already in the catalog go away at the next scan (#1529).
- A/B self-run sampling is now off by default (`defaults.ab_self_rate` 0, was 0.1): a routed task is no longer
  randomly handed back to the lead (#1530). `ccx ab`, the switch and the samples already collected stay; set
  `ccx config set defaults.ab_self_rate 0.1` to turn sampling back on.
- `ccx -h` no longer lists `ask` and `now` on the first screen (they are under `ccx -h --all` / `ccx advanced`).
  `improve`, `ctx init`, `ability set`, `inbox` and `intake` say "not recommended" and what to use instead in their
  help and the docs. No command or option is removed or changes behaviour (#1531).
- A damaged `routing-state.json` (what routing learned), `cursors.json` (shared memory) or `context-hints.json` is no
  longer treated as empty and wiped by the next write (#1547): it is kept as `<name>.bad-<time>`, one line on stderr says
  so, and a new file is started. One that cannot be read is left alone. These files are now replaced whole, so a writer
  killed midway leaves the old one. `context-hints.json` keeps the latest 100 conversations and has a lock; when it is
  busy, the hint is shown and not counted. `ccx doctor --backfill-kinds` says so when it meets a damaged file instead of
  "no learned history yet". `ccx project init` also ignores `.ccx/cursors.json.*`.
- A run whose usage could not be read is no longer shown as 0 tokens or $0 (#1564, #1769). The receipt's `tokens` are
  null (or the known part) with `usage_unread` beside them, `recap` says `cost=unknown` or `cost=~$0.0026 + unknown`,
  and `cap_used` counts such attempts in `unknown_attempts`. `ccx stats` leaves them out of its averages and counts
  them in `usage_unread_runs`; the page says "usage not read". This holds for every CLI: an attempt that answered but
  whose output or prompt tokens came out as 0 (a field Claude Code, Gemini, dsh or Antigravity renamed, say) is taken
  as not read. A failed attempt that reports zeros keeps them.
- What a success costs (`ccx report`, `ccx stats`, the tokens page) comes from the runs whose cost is known, and is
  empty when there is none; before, an unread run counted as a free one and made it lower. `ccx report`'s page, the
  board's "finished" line, `ccx ui`'s runs, months, tasks, discussions and totals, `ccx pipeline` and `ccx report
  --daily` say "unknown" (or "$0.0100 + unknown") instead of $0. `ccx q` answers `spent_usd: null` with
  `spent_unknown_pieces`, a discussion has `usd_unknown`, and the MCP `ccx_show` leaves `usd` out and gives
  `steps_without_price`.
- The routing skill no longer learns a price from an attempt whose cost is only partly known.
- `ccx report` made up a saving, and `ccx trial` a cheaper hand-over, from a run whose cost is unknown, as if it had
  been free; such a run is now left out of both.
- A finished Claude review is named and counts as independent again. Claude Code says in every answer when its usage
  window ends; ccx kept that as "retry after" and read it as a sign that the review had failed, so the receipt said
  `unknown:unknown:unknown` and an automatic merge refused the run. The time is now kept only when the limit is what
  stopped the run, so a Claude run that timed out without meeting it no longer tells you to wait for it (#1677).
- When it is not known who reviewed a job, no other agent takes over its fix round after a sudden stop or a quota stop
  (`defaults.crash_fallback`): it could be the reviewer, who must not write the fix it asked for. The
  run says so (#1677).
- `ccx mem delta` (the session-start hook) asks git about its folder once instead of up to four times (#1678).
  One `git rev-parse --git-common-dir --show-toplevel` answers both questions; the project root, the relay hint and
  the task-checkpoint lines take their answer from it (find_root used to run twice with the same result).
  `CHECKPOINT_ROOT` still comes first for the task lines. Same output; inside a `.git` folder the common dir still
  counts, as before. A git
  older than 2.31 (no `--path-format`) is asked the old way; git missing or too slow is still recorded by the relay
  hint in `hook-errors.jsonl`.
- The list of handoffs already shown (`.ccx/handoff.seen.json`) and task-split's learned state are now read, changed
  and written under an OS lock and replaced in one step, so sessions writing at the same moment no longer overwrite
  each other's updates. A busy lock leaves the handoff to be shown again; `split_plan.py record` exits 3 with the
  reason.
- task-split: when the file with what it learned (`split-state.json`) is damaged (cut off, not UTF-8, a field of
  another kind), recording an outcome keeps it as `split-state.json.bad-<time>` and says so, where before what had been
  learned was silently written over; `show`, `size` and `check` say when they fall back to the defaults (#1684, #1548).
- `ccx --version` and the hooks start faster: a command line registers only the command module that defines its
  command, and `--version` none (#1686, second step after #1527). `ccx/commands/__init__.py` no longer imports the
  fourteen modules; a fixed table (`BY_MODULE`, checked by a test against what each module registers) says which
  module a command lives in. The top-level help, `advanced`, `dev`, an unknown command or an option first still
  build the whole parser, so every help text and error message is the same; a test compares each command's help,
  and its subcommands', built alone and with all modules. `commands/ui.py` imports the web UI only to serve or
  export the page, and the session start's waiting count moved to `ccx/waitcount.py` (`ui.waiting_hint` is the
  same function), so `mem delta`, `turn`, `lead --hint` and the StopFailure relay hook no longer load `ccx/ui.py`
  (http.server, email, ssl) unless the waiting count is due again. No command or option changed. When the count is
  due, the web UI is imported inside the start hook's 2 s: measured on a hub with 1,200 run records, no bytecode
  cache, the waiting count 15 minutes old, `mem delta` took 0.95 s (median of 5; 1.22 s before this change, which
  imported the UI on every start).
- `ccx held --ok` run on its own keeps the yes again: `ccx/commands/held.py` imports `ccx/repofiles.py`, which fills
  the table that says what a hold's content is; before, only another command module happened to (#1760). A test
  builds the parser for each command module alone and checks every ccx table is as full as with all of them.
- A DeepSeek fix round no longer climbs onto the Claude that reviewed the work, nor onto any other vendor when it is not
  known who reviewed: the reviewer must not write the fix it asked for. `rung_why.changes` names the rung left out. A
  first run climbs as before (#1687).
- When no rung is left for a fix round (today's budget is used up, or what is left is not installed), the finished run and the review's issues are
  returned with `fix_round_not_started`; before, the whole command ended with only the budget error (#1687).
- The session start's history-wide work moved out of the hook (#1689): the probable verdicts and the ability
  table (still every 10 minutes, with the expired `ccx now` reader files), the benchmark, project-catalog and
  new-models checks, and the two counts it shows (runs
  waiting for you, projects in the catalog) run in a small detached process with its own lock
  (`ccx/start_summary.py`, `start-summary.lock`; not the archive worker), started as `ccx mem delta` begins. The
  hook reads what it wrote (the waiting count's cache, `ccx/start-summary.json`), and each count says when it was
  taken. The waiting count is taken again on the spot, as in #1520, when the ledger changed or it is over 10 minutes
  old; the project count when the catalog changed or the summary is over 6 hours old (the upkeep stays in the
  process). While the process still holds its lock the next start starts no second one; it gives up after 5 minutes.
  When the one an earlier start began left without writing, the hook does the upkeep itself. In those cases one line
  says why and which numbers that start counted itself. Its start finds this ccx on its own sys.path (else puts the package's parent first), so ccx/queue.py
  does not hide the standard library's `queue`. `CCX_NO_START_SUMMARY=1` keeps everything in the hook (the tests set
  it by default). The process's failures and files it cannot write go to `ccx/hook-errors.jsonl` as
  "start summary" (a second one that cannot have the lock within 0.5 s just leaves); temporary files a process that
  gave up left are removed.
- A resumed Antigravity conversation (a fix round, `ccx resume`, a climb in the same session) is recorded with the
  tokens of that round only. Its CLI reports the conversation's total from the start, so earlier rounds were counted
  again, and `--max-usd` could stop a job too early (#1691).
- Session start: counting the runs that wait for you on the spot (the cache was over 10 minutes old or the ledger
  changed) now gets 0.6 s of the start hook's 2 s (#1746). Past that, the start shows the last count with the time it
  was taken, and the start summary's process (#1689), which counts after every start, writes the next one. A start
  with no earlier count, or with no process counting after it (switched off, not started, not needed for a
  summary seconds old, or the one an earlier start began left without writing), counts in full as before. The share
  is checked between run records, so a step inside one (reading the ledger, loading the web UI module) can run past it. Measured on a
  copy of a hub with about 1,260 runs: that count took 0.33 s with a warm disk cache and 2.0 to 2.5 s with a cold
  one, and was the step most recorded hook timeouts stopped in.
- Antigravity as a read-only sub-agent or reviewer is now told to use its file tools and to run no command (#613). In read
  mode it is refused every command, and the refusal ends its run with an empty answer, while ccx's prompt said "your
  shell tool works" and "run the relevant tests": in a real run (agy 1.6.1) a review came back with nothing. The text is
  chosen for each attempt, so a run that changes agent, either way, gets the one for the CLI it is on. Permissions do not
  change; Codex, Claude and Antigravity's write runs get the same text as before.
- docs: `docs/features.md` (and the zh copy) no longer contradict themselves on whether routing learns from runs. A run
  with a difficulty that ends in a definite failure or a checked success updates `ccx/routing-state.json`, so it can
  change later picks; the ledger and the `ccx ability` evidence do not steer routing. No code change, no command or
  option removed (#725).
- README: the "doing it yourself is cheaper" stderr note is now described as it behaves. It appears only when a person at
  a terminal (no Claude Code or Codex session detected) names `--to` and the task scores as very small; a larger task
  gets no note, and a lead's call (an agent's subprocess counts) is refused as `delegated: false` in the stdout JSON
  with nothing on stderr. No code change; tests pin the three cases (#741).
- tests: `test_known_live_writer_in_same_workspace_blocks` no longer hard-codes pid 1234, which can equal the pytest
  process's own pid and is then skipped as "self" by `known_writers` (most likely the cause of the macOS 3.11 flake on
  main `267595a4`: reproduced by stubbing `os.getpid` to 1234, but the CI log did not print the real pid); it uses
  `os.getpid() + 1`. A new `test_known_writers_skips_this_process_itself` pins the skip-self behaviour for both the
  `pid` and `ccx_pid` fields. Tests only, no product change (#944).
- Tests: the one that sends a run to the background with a file of the person's words names the fake Codex, so it passes
  where no Codex is installed (#1611 and #1742 met on main).
- Tests: the headless-browser helper keeps waiting while a page is still loading, instead of failing when an element
  it waits for does not exist yet.
- Tests: the person-check page tests use the `CCX_UI_BROWSER` marker, so the suite can be collected again (#1358).
- When `ledger.lock` cannot be had (busy past its wait, or its file cannot be opened), a ledger row is no longer
  appended without the lock, where two such appends could interleave into a damaged line that every reader skips. It
  goes to a file of its own under `<hub>/ccx/ledger-side/` instead (written to a `.tmp` and renamed, carrying a
  `side_id`, how many lines the ledger had then and a fingerprint of its last one). Every ledger reader (`ccx stats`,
  report, the spending caps, the sweep and `append_once`, `ccx ui`, `ccx now` and the workbench) reads those rows as
  ledger rows, where they were written: a verdict or a dismissal kept aside does not overrule one the lock's holder
  wrote after it, and a row is counted once even when a merge could not delete its file. The next write that gets the
  lock (an append, `append_once`, `repair --apply`) merges them in at that place (a plain append when nothing was
  written since; otherwise the ledger is rewritten from a copy, `ledger.jsonl.bak-merge`) and deletes the files. `ccx
  doctor` says how many wait. A lock file that never opens (a folder in its place, no permission) is said on stderr
  with what to fix, and the rows keep going to side files; if even the side file cannot be written, the append raises
  instead of dropping the row (#1679). A side file with a damaged line does not stop later writes: its bytes go into the
  ledger as they are and are counted as unreadable. In a session hook the wait for the lock is the hook's short one.
  Not covered yet: the scripts that read `ledger.jsonl` directly
  (`scripts/eval/*` and the like) do not see rows still waiting in side files.
- Independent reviews exclude every vendor that contributed to the patch, including across handovers, resumes and
  automatic fixes (#1475). Plain, confirming and test reviews use each attempt's recorded vendor even if a provider
  alias changes. A verified return to the review base clears earlier writers for later rounds. A preserved timestamp
  on an untracked file, hidden Git edits or content left only in the index or a commit cannot clear a writer.
  Resumes keep possible writers when a past handover or reset lacks evidence of a content check, even with
  a complete snapshot. Failed launches and verified no-ops stay excluded. Cross-vendor handovers recheck file
  contents with a fresh temporary Git index, including in direct local submodules.
  This catches same-size edits with restored timestamps. An inconclusive check keeps possible writers.
  Submodule checks include ignored files at the tracked path even if Git is configured to look elsewhere.
  Saved summaries after a reset still exclude known vendors when earlier attempts are missing. Interrupted attempts
  keep known vendors even if the agent name is missing or the records disagree. Same-vendor reviews, incomplete
  histories and unidentified reviewers give `independent: false`. Receipts and merge previews report both a
  same-vendor fallback and an incomplete history when both apply. When another reviewer answers, `by` identifies
  that reviewer and `requested_by` retains the request. Usage or tool events can identify a possible writer
  even without a launch time, including a check that took zero seconds. A failed attempt cannot establish
  who returned a successful answer even when the old record lacks a status flag. Test reviews
  report known overlap alongside incomplete author records and stop with `unknown`
  if ccx cannot establish their independence.
- The independent review now picks and judges its reviewer against the vendor that actually wrote the change, the
  last attempt's agent, also after a quota fall-back switched vendors. A review by that same vendor is recorded as
  `independent: false`, for plain reviews and test reviews alike.
- Fix: a role that names the model and leaves the effort on `auto` (`codex:<model>:auto`) is no longer refused as a
  whole when `security.allowed_models` lists only that model (#1314). The lookup that sizes the effort for a role's
  fixed model is not limited by the list; the list is still checked for the fixed model itself, so a fixed model
  that is not listed is still refused before anything starts.
- The `agent-delegate` and `task-split` skills (description, body and Chinese notes) now send "分工做" (split it up and get it done) to `project-manager`
  only when it is installed, and otherwise to the agent's own way of dispatching work; before, a client without
  `project-manager` was pointed at a skill it could not see (#1617). The descriptions of `agent-delegate`,
  `task-routing`, `task-split` and `task-checkpoint` are shorter (902 characters in all, now 806) and keep every
  trigger phrase and the "token saving alone" boundary; `tests/test_split_skill.py` checks both.
- The takeover notice at session start no longer says nothing when its check runs out of time: it says in one line
  that it did not finish and gives the read-only `ccx handoff --from-transcript ... --print` commands to look, each
  ready to run (#1741). For the tool's own earlier conversation the command passes over the one just started with
  the new `ccx handoff --skip-session ID` (repeatable), so it reads the earlier one. This also holds when the whole hook is cut off at its limit during the check, on the lead's path and on
  Antigravity's start hook. The check's own limit goes from 0.5 s to 1 s: measured on a Windows desktop, 0.03 s
  idle and up to 0.32 s with every core busy. A late check is counted in `hook-errors.jsonl` for `ccx doctor`.
- A disk that fills up while a sub-agent works no longer costs its answer: a run keeps 512 KB in its own folder, gives
  them back when the sub-agent has ended, and writes the record, the ledger row and the end of the output there. The
  receipt has the answer, `kind: env` with the full disk named (not "closed window, crash or kill"), and what to do
  after space was freed (`ccx resume RUN --env-fixed`, or `ccx verify`). That run then starts no check, review, retry or
  other agent; a check that failed while the disk was full is no verdict on the work. A read run that was done stays
  `ok`, a quota stop or a timeout keeps its own name, and both say `disk_full`. If even the record cannot be written, the
  receipt says `not_saved`. Without space for a start no sub-agent is started and the message says so (exit 3) instead of
  a traceback; `ccx batch` still gives the other pieces' receipts, and `ccx q run` stops there with the piece as it was.
  `undo.json` is replaced in one step (#1876).
- A write run whose repository's `.git/config` changed says so on its receipt: `git_config_changed` names the keys (never the values) and `needs_lead` asks to look at them. What `git push -u`, a tracking branch, a branch rename, a submodule or an editor writes there is left out. That is a warning: nothing is blocked and no result changes (#1656).
- When what changed makes git start a program by itself or read from another place (`core.hooksPath`, `core.fsmonitor`,
  `core.sshCommand`, `credential.helper`, an alias, a filter, diff or merge driver, `include.path`, `url.*.insteadOf` and
  the others in git's documentation), the run ends there: no check, no review, no takeover (`kind: env`, `git_held`), and
  ccx starts no git and no sub-agent in that repository until a person has looked and typed `ccx held --kind git --ok` in a
  terminal. The file is never changed back. A check
  that ccx runs outside a run, and a session started by `ccx relay continue`, are compared the same way. Another run at
  work there at the time ends the same way and keeps its receipt. `ccx q resume` waits for the yes too, so that a piece
  that had finished is not done again (#1656).
- Experimental desktop agent mode previews protected actions and chat `ccx run`, verifies the person through the
  system, then checks the child command's one-use grant receipt. Undo lists files it will restore,
  move aside or unstage and rechecks the plan. Chat requires a matching role and template before the prompt
  and again before approval. Before offering a protected command to copy, the page rechecks the draft and
  the full undo plan or chat role and template where applicable. Changed or unverifiable previews require
  a new preview, including buttons prepared before protection was enabled. Failed draft writes and refused
  confirmations leave no stale command on the page. Manual chat commands are limited to `run`, `discuss` and `say`
  with the selected project, validated arguments and no UI confirmation. The page distinguishes verification
  errors from a failed identity check and its retry delay. A failed status probe leaves the page in copy-only mode.
  If a probe or verifier startup fails during confirmation, the page records the refusal and invalidates
  the confirmation code. Ineligible batches and chat requests that require a terminal also record a refusal.
  Expired confirmations, conflicts and missing project directories leave no stale copy.
  Chat previews distinguish invisible characters from typed escapes. The system summary accounts for
  escapes when shortening project paths.
  An incomplete reply without a final or pending receipt leaves the outcome unknown.
  A pending receipt must identify the run or its log and agree with the recorded state.
  Previews reserve space before drafting and report the grant's lifetime. This build has no verifier and stays copy-only (#1358).
- What an agent left half done when its program ended midway is no longer missing from the receipt (#1860):
  `files_changed` also lists what git sees changed and the agent did not name, when it gave no list or another agent
  worked in the same run before it.
- A run that goes on with such a run's conversation (`ccx run --carry-on`) names in `files_before` what was changed there
  before it took over. The review and the undo still count from the take-over, as documented: the reviewer is told the
  names, and a passed review alone no longer makes such a run `DONE`.
- A piece of the queue that waited for others is told what they left: how each stands by ccx's own record (check failed
  or not run, not reviewed, accepted by you), the files it changed and its closing words, marked as data and not
  instructions, at most about 2,400 characters, with the `ccx show <run>` that has the rest (#1834). Before, it got only
  its own brief and had to find out by itself. A piece that was redone is told as its newest run left it, one taken
  back with `ccx undo` as undone. Tried with fake CLIs only.
- `ccx held`: what ccx stopped until a person has looked, where to look, and `--ok` to say so, typed by a person in a
  terminal. One place for every reason (`ccx/holds.py`) (#1656).
- Some broken links in a hooks folder no longer keep ccx from comparing the other hooks there before and after a run, and
  one that a run adds or changes is named like a hook.
- A link in place of a git hook, or of the hooks folder, counts as a change during a run, also when the text there is the
  same, and so does a link that leads elsewhere now. When a folder among the project's own files that `core.hooksPath`
  names becomes a link, the hooks in it are named, not the folder.
- The hooks of submodules and of the other working trees are compared too, in the folder `core.hooksPath` names there
  (docs/features.md says where not). A hook that one of these folders of the same repository already had, word for word,
  does not count, so `npm install` with husky in a new worktree stops nothing.
- `ccx_run` over MCP recognises more reliably whether the AI that asks is itself doing a ccx job. When that stays open for a
  job that may still be at work, no job starts and the answer names it; once it is over, or was ended with `ccx stop ID`,
  jobs can start again. An AI that was open before the job, or that something older surely started, is not held back
  (two rare exceptions on Windows and macOS: docs/mcp-jobs.md).
- Fix: a full or failing disk could lose words the person wrote (#1875). `ccx mem compact` rewrites the shared snapshot
  in place, so that hard links to it keep working, and a write cut short left it without its end. ccx now puts a whole
  copy next to the file first (`<name>.ccx-before`), writes the part that needs new space before it changes an old
  byte, puts the old text back when a write fails, and names the copy when even that fails. A file somebody else saved
  in the meantime is left alone. The same goes for `ccx mem add --supersedes` (the note is saved, the old line comes
  out at the next compact), `ccx board --init` (a project's `AGENTS.md` with CRLF line endings keeps them),
  `ccx roles set` and `ccx init`; `ccx autonomy set` replaces its own file in one step. The folder of such a file must
  now be writable too, for the copy.
- **`ccx q run --lanes`: a piece goes on in the lane's session only when it was routed to the same agent** (#1612). Pieces added without `--to`
  share a lane; when routing gives the next one to another agent than the lane's session, it now starts its own session
  there (`warm: false`) and the lane goes on from that one. Before, it went into the old session with the other vendor's
  model name (`codex:opus`). `ccx batch --lanes` routes before it makes its lanes, so routing alone does not do this
  there; after a fallback to another agent it still can (#1666). Tested with fake CLIs only.
- Internal: a test refuses a new import from an earlier layer of `ccx/` to a later one. `scripts/layers.toml` puts every
  module in one of six layers, keeps a last one for optional features, and lists the 49 old wrong-way imports;
  `python scripts/layers.py --stats` prints the numbers. Nothing in ccx itself changes (#1589).
- Internal: `ccx repair` moved from `ccx/ledger.py` to its own `ccx/ledger_repair.py` (putting the rows
  into the file stays with the ledger), and the one rule for "this
  attempt's cost is unknown" from `ccx/learn.py` to `ccx/metering.py` with the other counting (`learn.cost_unknown`
  stays). The ledger and the learning no longer import each other. Behaviour unchanged (#1589).
- Internal: the helpers for JSON-lines logs moved from `memory` and `ledger` to `ccx/logfile.py`, and finding the
  repository of a worktree from `workspace` to `ccx/gitpaths.py`. The ledger no longer imports `memory` and
  `workspace`, and the queue no longer imports `workspace`. Same code, the old names still work (#1589).
- Internal: the layer check also refuses a module placed in an earlier layer than its package, and the number of old
  wrong-way imports must match exactly, so removing one always lowers it. One swapped for another in the same pull
  request still passes: that is for the review to see (#1589).
- Internal: each of these records is now written in one place: a run's `merge.json` (`autonomy.keep_merge`, was in two), a
  run's `undo.json` (`workspace.keep_snapshot`, was in four) and the page's `ui-actions.jsonl` (`ccx/uiactions.py`, was in
  three). Their fields are the same; in `ui-actions.jsonl` every line now writes non-ASCII text as `\uXXXX`, as the lines
  for commands already did (#1589).
- Internal: how a Claude sub-agent is started (its slim flags, what a read run is denied, the version checks behind the
  read guard and `--setting-sources`) moved from `ccx/delegate.py` to `ccx/agents/claude_start.py`, next to the rest of
  what is Claude's own. Behaviour unchanged (#1589).
- Internal: `ccx/delegate.py` keeps running a job; what a run says when it is over (`compact`, `recap`,
  `human_summary`, and `evidence` from the review pipeline) is now in `ccx/receipt.py`, and telling a broken machine
  from a failed task in `ccx/envfail.py`. The old names still in use stay importable from `delegate`. Behaviour
  unchanged (#1589).
- Internal: telling which tool runs a command moved from `commands/common` to `ccx/lead.py`, and the text form of hook
  output to `hookbudget`, so that nothing below the command line imports it for that. Same code; `lead_identity`,
  `lead_session_id` and `hook_text` can still be imported from `commands/common` (#1589).
- Internal: what the read-only views share (which project a run belongs to, a run's brief, activity, check and undo
  state, a board's waiting questions, a project's handoffs, whether a hub is a demo) moved from the web page (`ccx/ui.py`) to the new
  `ccx/viewdata.py`; the workbench, `ccx now`, the desk events and the token panel read it there. Behaviour unchanged,
  two wrong-way imports fewer (#1589).
- Internal: the part that reads files for a page that stays open (`Reader`, its fallback for a broken settings file, and
  the project's board) moved from the web page (`ccx/ui.py`) to the new `ccx/viewreader.py`; the workbench, `ccx now`,
  the desk events and the notifier read through it and no longer import the page themselves (the command line still loads
  it, for `ccx ui`). The limits of one button and one reply (`ACT_TTL_S`, `SAY_MAX`) are in `ccx/uiactions.py`.
  Behaviour unchanged, three wrong-way imports fewer (#1589).
- Internal: seven wrong-way imports are gone, behaviour unchanged. Which AI tools may be given work (`auto_pool`,
  `installed_agents`, `provider_agents` and the like) moved from `commands.common` to `ccx/pickable.py`; finding the fix
  round after a review from `commands.records` to `ccx/fixrounds.py`; reading another process's claim on a session from
  `commands.common` to `ccx/sessionguard.py`, next to the hold on it; and `plan.resolve_role` is always given the
  function that picks a model, as every caller already did. Reading which models run in place of the shipped ones moved
  from `ccx/modeltable.py` to the new `ccx/modelswaps.py`, which `config` uses (#1589).
- Internal: small functions that sat in a later layer than their callers moved to where they belong, behaviour unchanged:
  numbers, tokens, billing weights and a record's attempts into the new `ccx/metering.py` (from `ledger` and `leadcost`),
  the reading of Claude Code's own files into `agents/sessions_claude.py` (from `context` and `recover`), the subscription
  ladder into `tiermodels`, and the launch receipt and the same-process check into `runners`. A name nothing in
  this repository imports from its old module any more is only at the new one (such as `bind_receipt`, `claude_stream_floor`,
  `STATE_KEEP`, and helpers like `recover._claude_partial`). Eight wrong-way imports fewer (#1589).
- Internal: finding a helper program on PATH (`which`, `exe_path`) and asking whether a process still runs (`pid_alive`)
  moved from `runners` to the new `ccx/osproc.py` at the bottom layer, behaviour unchanged; `runners` keeps the names.
  Two wrong-way imports fewer (#1589).
- Internal: the last six imports from an earlier layer of ccx to a later one are gone (#1589), so
  `scripts/layers.toml` lists none and no two modules import each other any more. Moved, unchanged: the keys, checks and
  writing of `ccx config set` to the new `ccx/settings.py` (`ccx/config.py` only reads); `tier_spec`, `tier_spec_safe` to
  `ccx/tiermodels.py`; the lock on a run's verdict to `ccx/ledger.py`; `record_run_verdict`, `check_run_verdict` from
  `ccx/queue.py` to `ccx/queuerules.py`; the file with the handoff states to the new `ccx/handoff_receipt_store.py`; the
  test for links on the way to a path to `ccx/gitpaths.py`; `so_far`, what a running attempt has used, from
  `ccx/livecap.py` to `ccx/recover.py`. Behaviour unchanged.
- Internal: seven more wrong-way imports are gone, behaviour unchanged. Running a helper program and reading its text
  (`doctor`) moved to `ccx/osproc.py`; the marked blocks in AGENTS.md / CLAUDE.md (`sync`) to the new `ccx/marked.py`; the
  check of variable names (`childenv`) to `config`; which repository a linked worktree belongs to (`workbench`,
  `workbench_history`) to `gitpaths`; `exit_ok` (`delegate`) to `assessment`; the last reading of an approved piece
  before it lands (`grant_actions`) to the new `ccx/grantcheck.py`; and the checkpoint counts of `ccx_progress`
  (`handoff_store`) to `mcp_handoff`. Seven wrong-way imports fewer (#1589).
- Internal: five circles between modules of one layer are gone, behaviour unchanged (when a hook runs
  out of time, the step its log line names is the function's present place): what a handoff file looks like (name, order,
  first line, list items, which ones were shown) moved from `project` to the new `ccx/handoff_files.py`, the shape check of
  `security.allowed_models` from `allowlist` to `rungs`, `say_skipped` from `logfile` to `hooktimeout`; `projects` and
  `semantic_cli` import small functions from the bottom layer directly (#1589).
- Internal: three more circles between modules of one layer are gone, behaviour unchanged. The lock that keeps two ccx
  processes from running one `ccx way --preset` pipeline moved from `pipeline_resume` to `ccx/pipeline_lock.py`, which
  release tag the plugin is pinned to (with its install commands) from `setup` to `ccx/plugintag.py`, and
  `tier_spec_safe` out of `commands.install`, next to `tier_spec` (#1589).
- Internal: in the work layer, the group of files that all import one another shrinks from 27 to 5; behaviour unchanged.
  Moved: what a run changed and its test files (`ccx/changed.py`, from `review`), which files git does not track changed since the start (`ccx/untracked.py`, from
  `workspace`), the one-merge-at-a-time lock
  (`ccx/landing.py`, from `autonomy`), the L2 merge itself (`ccx/automerge.py`, from `autonomy`), "are its changes still
  there" (`ccx/stillthere.py`, from `accept`), a merged run's pieces (`ccx/pieces.py`, from `merge`), reading git's
  file names (`gitpaths`, from `workspace`), whether a run whose record cannot be read may be at work (`recover`, from
  `workspace`), the lead's own endpoint (`childenv`, from `delegate` and `quota`), and a few
  single functions to the one module that needs them lower down. `autonomy.merge` is now `automerge.merge`,
  `sessionguard.start` is `archive.start_resumed` (#1589).
- Internal: the web page and the command line lean on each other less; behaviour unchanged. The runs of a queue piece and
  "is a `ccx q run` working on this queue" moved from `ccx/commands/workqueue.py` to the new `ccx/queueruns.py`, and what the queue
  commands and one-time grants must decide the same way to the new `ccx/queuerules.py`; the
  line to paste for a new lead to `ccx/handoff_files.py`; reading a page button's command (`op_for`) from
  `ccx/grant_actions.py` to `ccx/ui_grants.py`; `month_start` to `ccx/viewdata.py`; reading a file the
  person named (`read_user_text`, `user_file`) from `ccx/commands/common.py` to the new `ccx/userfile.py`. The empty overview no longer builds
  the whole command line to see whether `ccx demo` exists: it does (#1589).
- Internal: `plan` no longer imports `takeover_run` for one constant. Behaviour unchanged (#1589).
- Internal: each AI tool's own file no longer needs `ccx/runners.py`, so a new tool can be added or taken out without
  touching the others: a group of 11 files that all reached each other is gone (`python scripts/layers.py --stats`, counted
  without the listed wrong-way imports). Behaviour unchanged (#1589). What moved:
  - finding a tool's program (`find_bin`, `missing`, `bin_argv`, `cli_version`, `command_name`, `path_bin`) from
    `ccx/runners.py` to `ccx/agents/__init__.py`;
  - what an adapter builds, asks and hands back (`Invocation`, `Outcome`, `classify`, `usage_dict`, `converse`,
    `ASK_TIMEOUT`, `ASK_IN_OWN_GROUP`, `decode_output`, `_json_from_text`, `match_hint`, `quota_hint` and the lists of refusal
    words) from `ccx/runners.py` to the new `ccx/cliparts.py`; stopping a process tree to `ccx/osproc.py`;
  - folding Codex's session files into usage and quota (`RolloutFolder`, `codex_parent`) from `ccx/usage.py` to
    `ccx/agents/rollout_codex.py`; reading DeepSeek's session files from `ccx/context_share.py` and Claude's latest user
    words from `ccx/user_words.py` to those tools' own files.

  **An adapter written outside this repository** must import these from the new places (`ccx/agents/_template.py` shows
  them). `ccx/runners.py` also no longer passes on `parse_*` and `*_invocation`: take them from the tool's own file. An
  adapter that still asks `ccx.runners` for them fails to load: `ccx run` says which name is missing, `ccx held` may only
  say that the module has no `ADAPTER`.
- Internal: how a page shows the quota (`quota_view` and what it reads with) moved from `ccx/ui.py` to
  `ccx/quotaview.py`, so the web page's quota panel no longer needs the whole page (#1589).
- Internal: what waits for the person (`waiting`, and which step a finished run asks for) moved from `ccx/ui.py` to
  `ccx/needsyou.py`, and the commands a page button may run to `ccx/pagebuttons.py`; what is said after `ccx q done`
  (`finish_done`) to `ccx/queuerules.py`. Counting what waits (`needsyou`) no longer needs `ccx/ui.py`. Behaviour
  unchanged (#1589).
- Internal: `ccx ui` hands the page the command line's own parser (`cli.parse`) instead of the page importing the command
  line, so neither the web page nor the buttons that need the person's check import the command line any more. A page
  started without it refuses such a button. Behaviour of `ccx ui` and `ccx demo` unchanged (#1589).
- Internal: handing out work and reviewing it no longer import each other. `delegate`, `review`, `review_pipeline`,
  `review_task` and `review_tests` were a group of files that all reached each other. The request itself is now in
  `ccx/request.py`; who wrote a change and whether a reviewer is independent of them in `ccx/writers.py`; the task a
  review judges against and the check of its quotes in `ccx/review_task.py`. `ccx/delegate.py` hands the review the
  function that starts an agent. Behaviour unchanged. No such group is left inside the layers (`python scripts/layers.py
  --stats`) (#1589).
- What a run teaches routing is now written once, for the whole run. When the installed task-routing skill failed on a later
  attempt, the earlier ones had already been learned, and learning the run again counted them twice. When that
  skill or its price table is broken ccx now says so, and nothing it should have learned is lost: a verdict you give is
  written and learned by a later `ccx verify --sweep`, runs that wait for a probable verdict go on waiting, and a failed
  run is learned when you judge it. `ccx verify --builtin` writes nothing then: give it again (#1565, #1777).
- A price that is not a finite number (`NaN`, `Infinity`) counts as no price instead of ending up in the run's cost (#1777).
- The handoff made from a Claude Code session that hit its limit gives what Claude said last, not the limit notice (#1809).
- `ccx handoff --from-transcript` leaves out the whole of a password in quotes, not only its first word.
- **`--max-usd` stops a sub-agent while it works** (#1616). Until now the cap was looked at only between attempts, so one
  long attempt could go past it by any amount. ccx now adds up the requests the attempt has finished every 5 seconds and
  stops it once the cap is reached: what it changed stays, no other attempt or review starts, `ccx resume` goes on in its
  session. Read from the session files of Claude Code and Codex (their own sub-agents' too) and from the output of
  Antigravity and `dsh`. For Gemini CLI (usage only at its end) and for a model without a price ccx says before it
  starts that this cap cannot stop it, in `--dry-run` and on the receipt (`max_usd_late`, `max_usd_unpriced`). Over MCP
  the plan and `ccx_show` say it in one line (`cost_cap`). The next task of a conversation or a named seat does not go
  on by itself in a session the cap stopped. A run without `--max-usd` is unchanged. Tested with fake CLIs only.
- An attempt that loses its login, or is refused its model, on the way keeps the usage it had until then, as one that runs out of quota does. Before,
  Codex's was recorded as nothing, and a session refused at once when it was resumed was charged again as a whole by the
  next resume (#1755).
- Tests only: two git hooks tests no longer fail where the temporary folder is behind a link, as on macOS (#1899).
- `ccx run` / `ccx resume --max-tokens N` (default `[run] max_tokens`, 0 = no limit) caps a delegation in tokens: fresh input, cache writes, cache reads and output, each counted once. It is looked at together with `--max-usd`, between the steps and while an attempt works, and also holds for a model without a price (most Antigravity ones). The stop is reported as `max_usd` with `unit: "tokens"`. Experimental: tested with fake CLIs only (#1616).
- With either cap the receipt says what the delegation used in both units: `cap_used: {usd, tokens, cache_reads}` (#1616).
- What a Codex attempt and its own sub-agents used before it ran out of quota is read back from the session files, with and without a cap, so the caps, the receipt and the ledger count it; a refusal at once in a resumed session no longer makes the next resume pay for the whole session. When a cap, `ccx stop` or another rule then keeps the next agent from starting, the receipt says `quota_no_switch` with that reason, no longer `quota_fallback` (#1616).
- `ccx run`, `ccx resume` and `ccx config set run.max_usd` no longer take an infinite cap (`--max-usd inf`, `1e999`)
  (#1286): they stop with the message a negative one gets, "must be 0 (no limit) or a positive amount", as
  `ccx way --preset` already did. It meant no limit, which is what 0 says, and wrote `Infinity` into the run record, which
  is no valid JSON. If your settings file has `max_usd = inf` under `[run]`, every `ccx run` now stops with that message:
  `ccx config set run.max_usd 0` keeps the old meaning. 0, positive amounts and the default (0) work as before.
- **A program of your own can give work over the MCP job tools** (`ccx_run` and the others, experimental), under a name of
  its own: `--actor home-brain`. The record says so (`asked_by`). ccx adds none of your shared notes and no pointer to
  your background index to its jobs, their reviews and what goes on from them (`shared_notes: left out`).
- **A job that needs you has an id and stays in the list.** `needs the person` now says what is to be decided (`decide`)
  and the step only you can take (`only_the_person`). `ccx_show` can wait for it, the same call sent again starts it under
  that id, and `ccx_decide` with `stop` withdraws it. A stop that comes as the job ends by itself no longer answers `stopped`.
- **The states of a job are a fixed list** (docs/mcp-jobs.md). New among them: `partial` where an AI said it did only part
  (it was shown as `done`), and `not started` for a job that ended before it began. The list of `ccx_show` uses them too.
- `ccx_show` takes `request_id`: what became of a call whose answer was lost, without sending the task again. The same
  call sent twice now answers with the job as it stands (`repeated`).
- The person is not asked about a job that ccx would turn down anyway; the answer says why at once.
- **`ccx_show` says what a running job is doing** (MCP job tools, experimental): one sentence in `step`, what the finished
  steps cost (`usd_so_far`) and the spending cap (`usd_cap`). A job cut short by its cap says what did not run (`cost_cap`).
- **What is new since the last look.** `ccx_show` without an id gives an `upto`; sent back as `since`, it returns only the
  jobs whose state changed and new notes, and with `wait` it returns as soon as there is something.
- A finished job whose review could not run is `done` with that review shown, no longer `partial`.
- `ccx_show` names the AI at work after a takeover, also when a model was at capacity (`moved` tells from whom,
  `not_moved` why nobody took over), counts the seconds from the start of the job
  also during its fix round, and lists both reviews under either id; a job cancelled at its start is kept while something
  it began may still run (#1682).
- Tests: `test_mcp_jobs` waits for the process of a finished job to be gone before it removes its folder; one run in CI failed on
  the folder still being written to (#1716). ccx itself is unchanged.
- **Try a program against the MCP job tools without cost**: `python -I -S -B ccx/mcp_handoff.py practice --folder DIR
  --actor NAME` serves the same four tools with two pretend AIs, in a folder of its own. Words in the task choose what
  happens (`practice: partial`, `practice: issues`, ...); see docs/mcp-jobs.md.
- A job whose correction the reviewer turned down again is `review found problems` in the MCP job tools, no longer `failed`.
- The MCP job tools refuse an AI that is not installed at once (`ccx_run` with `to`; before, the job looked `running`, #1658),
  and say why a job ended before it began instead of the last line of its log.
- The answer of the MCP job tools no longer advises `--force`, which they do not offer (#1662).
- `CCX_<AGENT>_BIN=none` makes ccx treat that AI tool as not installed.
- `ccx_run` answers `not started` with `same_as` when another job is doing the same task in the same folder (#1588).
- One damaged run record no longer stops the clean-up of runs whose program died.
- When one Claude model is at a limit of its own ("You've hit your Opus limit"), `ccx agents --now`, a takeover and the choice
  of a reviewer leave out only the models of that name, no longer all of Claude Code. The row says which (`models_stopped`).
  Tested with the documented message, not yet seen on a real run (#1665).
- `ccx models use` with a new model whose price is not known yet: the cap on what a sub-agent's own sub-agents spend
  counts with the old model's price instead of $0, `ccx verify --builtin` learns no cost instead of $0, and a tool paid
  per token is refused, also at the start of a run, when the routing table in use is too old to say so. The new one of a held-back model is held back
  too, a replaced name of your own still finds its tool, and the quota probe goes back to the old model when the account
  does not have the new one. `dsh` can have prices of its own: `[pay_per_token.dsh] prices."<model>"` (#1696).
- `ccx models` (experimental): which model each tool runs, and changing it without a new ccx. `ccx models use NEW --for
  OLD` runs NEW wherever the tiers, the routing table, `[review] by` or `also`, or a provider name OLD, `ccx models
  back` takes the last change back. Kept in `<hub>/ccx/models.json`; without it nothing changes. A price nobody has published yet
  stays unknown. `security.allowed_models` still decides what may be used.
- Inside: `hookbudget`, `hooktimeout` and `oslock` no longer import each other, and `tests/test_layers.py` now fails on
  modules that import each other in a circle and names the imports in it. No command or output changes (#1824).
- On Windows with Python 3.13, two write jobs at once in a repository with `core.hooksPath` set to `nul` (no hooks) no longer
  stop each other until a person says so (#1840). ccx took the missing hooks folder of the new working tree for one it cannot
  read. The practice server sets this itself, so every two jobs at once ended that way there.
- **`ccx run`, `resume`, `batch` and `way` refuse work for an AI you ask for by name whose program is not on this
  machine before anything is written, claimed or paid** (#1658; `ccx discuss`: #1663): `ccx run --to gemini` without
  gemini answered with an error but left a run that said `running` with nobody working on it. Now no run is made and a
  one-time approval stays usable; with `--bg`, when its number was given already, the run is closed as `refused` with
  the same sentence. `ccx way` asks for every step before the first one, and `ccx batch` leaves the task out
  (`refused: not_installed`), runs the others and exits 2. A stronger rung of ccx's own choosing whose program is not
  here is passed over (`rungs_not_installed` in the run's record names it).
- `ccx q run` and `ccx q accept` judge a weak check alike: one function answers whether a queued piece has evidence, so
  a piece whose check does not count for `q accept` is `unverified` for `q run` too. `ccx q ls` says why and how to
  release it, a piece that waits on an unverified one says so, and `ccx q accept --all-ready` names the unverified
  pieces it leaves out (`left_unverified`). Other weak checks count as before (#774).
- Claude Code's own sub-agents are priced by their own model also when the attempt ends by itself, as they already were for a
  spending cap and for an attempt that was cut off. Before, the whole attempt was counted at its main model's price (#1650).
- Tests: comparing the items of two handoffs is no longer checked against 0.2 s of real time, which a slow machine
  used up; one new test covers what is reported when the time does run out (#1705).
- When a repository's own settings keep a job from starting, ccx now says so in a few plain lines for you: which files, what
  they start, and one line to copy that works from any folder (where its name allows that). They come in your language
  (`ui.lang`, else that of the task): last in a terminal, as `for_the_person` in the results, in the answer of the MCP job
  tools, which say `needs the person` instead of `not started`, and on the page of `ccx ui`. The headline of such a job is
  `WAITING_FOR_YOU`, not `FAILED`. When an attempt or a review came before, that result stays and the lines follow it; a
  pipeline and a queue piece still count as failed and carry the lines along. `ccx held --lang zh|en` asks in that language.
  The `request_id` of a job of which nothing ran can be used again, also for another task.
  A job that changed such settings says so in the MCP answer too, and the docs say which callers `ccx held --ok` recognises
  as an AI.
- `ccx q run --bg` tells the lead that started it when the batch ends, in one line: what is done, what failed, what is
  still open and what to do next (#1300). It uses the same way as `ccx run --bg` (Claude Code's inbox, else the lead's next
  turn) and the same switch (`wake.enabled`); one line for the whole batch. What was done is in
  `.ccx/queue/last-wake.json`. Before, pieces that wait for the lead's `ccx q accept` stayed where they were until the person said something.
- Queue pieces that run side by side are held out of the queue's budget before they end, so `ccx q run --max N` no
  longer starts several at once that do not fit in it together. A piece that does not fit waits for a running one (#1571).
  Writers that take turns because of the budget still get a worktree each.
- With a queue budget (`ccx q budget USD`), a piece is not started when what is left is less than such a piece usually
  costs in this queue (the median of those of its mode it has run, and no more than its own `--budget` leaves it). The
  queue ends with `stopped: "budget reached"`, `left_usd`, `next_usd` and an `ask`. Before, the last piece started
  as long as anything was left, and money for 1.5 pieces bought 2. A grant for a batch none of whose ready pieces fits
  is not drafted.
- A queue piece that failed and is started afresh no longer keeps the id of its failed run while the new one works. When
  the new run's result could not be written back, `ccx q done <id> --ok 1` put the verdict on the failed run, and routing
  learned from it. A start that came to nothing gives the piece its earlier run back, and `ccx q resume` starts such a
  piece afresh when its new run left no session, not in the failed run's old one (#1659).
- New `ccx q add --request-id KEY` (also with `--plan`): the same request asked again returns what is already queued
  instead of adding it twice, and a plan that was cut off half-way is completed (#1573).
- When another AI takes over a job (after a crash, or because a quota is used up), Antigravity's two quotas (Gemini models;
  Claude and GPT models) are now looked at one by one. A model whose own quota is used up is left out and the next one that
  is at least as able goes on; when none is left, the reason names the model and its quota. Before, one quota with room was
  enough and the job could be handed to the model that had none (#1675). The reason that is kept is now also that of the
  quota the chosen model uses. Nothing changes for tools with one quota, or with `quota.routing` or
  `routing.require_ready` off. Not covered yet: a job started on Antigravity by name; the time between a quota stop
  there and the next reading, when the whole tool still counts as used up; a tier set to `default` (the account's own model),
  which still counts as Claude/GPT when the tool as a whole is looked at; and the model put in for one the account lacks, when
  the job's difficulty had picked that one.
- A job whose model you named now goes on with another vendor's agent when its quota runs out: before, `--model` without a
  difficulty never moved and never said why. Whoever goes on is at least as able as the named model (or the one that stood in for it) and thinks at least as
  hard (task-routing's values; an agent they do not rate, Antigravity, takes over what its rows in tiers.toml are good for:
  a model you put in a tier counts as good enough for that tier, and without one the reason names the line to add), also
  after a sudden stop (`defaults.crash_fallback`), where a short task could end up on the cheapest model, and
  when a job with a difficulty or a tier moves because its model is at capacity. A job given `--tier` goes on at that tier even when its size is
  known, and one that had climbed is not sent back to where it began. If the account lacks the next agent's model, another
  one that is as able is used or the run stops and says so; only a job picked by its difficulty may still get a lesser one.
- `ccx resume` goes on elsewhere as well when the quota runs out (with `defaults.crash_fallback` on: after a sudden stop too), with the first task, the follow-ups since and the last
  report. `--no-fallback` is now written into the record and holds for every later resume; older records, which do not
  say, stay with their agent. New: `ccx resume --no-fallback`. A job of a provider (`--provider`) that went on with
  another agent is followed up there, by a resume and by the round that fixes what its review found: before, the
  provider was handed the other vendor's model name, and the finished job's answer was lost.
- `ccx task resume` after a quota stop: when the agent that takes the step is rated below the one that stopped, the answer
  says so (`weaker`) and how to give the step to a stronger one (#1709).
- A job of a provider's model that you named and no table rates needs that model in a tier of tiers.toml to go on elsewhere:
  otherwise nothing says how strong the next one has to be, and it stays, with that reason.
- When nobody goes on after a quota stop, `quota_no_switch` always says why, in the record, the receipt and the answer of
  the MCP job tools (`not_moved`), each agent with its own reason.
- With `defaults.crash_fallback` on, a quota stop asks the agents it names as well (`true`: every agent that can
  take work now), not only Claude and Codex.
- An automatic review whose reviewer is out of quota asks the next vendor's reviewer instead of another model on the same
  quota; without one it is `not-run` and says so (not yet with `[review] mode = "tests"`).
- Internal: asking for a fresh quota reading (`probe`, `refresh`, `maybe_refresh`) moved from `ccx/quota.py` to the new
  `ccx/quotaprobe.py`, so `quota` sends no request and no longer imports `learn`. Behaviour unchanged (#1589).
- When ccx compares a repository's git settings around a run and cannot read a settings file or a hooks folder, it reads
  that one again for about a second before it stops the run (#1840). On Windows a file that another program is just writing
  (`git push -u` in another window, say) cannot be opened for that moment. What stays unreadable stops the run as before.
- A read-only run is compared like a write run: when git settings or hooks that make git start a program changed while it
  worked, it ends there and git waits for a person (`ccx held --kind git --ok`). A change you or another session makes in
  the same minutes counts too. The comparison takes about a tenth of a second. `ccx ask` and `ccx discuss` say it as well,
  `ccx way` then picks no version, and other files written while such a run worked are still named.
- A read-only Claude run's record says that ccx's check on its shell commands was `on` only when the check was called in
  that run. Otherwise `read_guard` says `not confirmed` and why. When shell commands were asked for and nothing shows
  that the check looked at them, stderr and the receipt say so (`read_guard_unchecked`); the result itself is unchanged.
- A receipt whose check failed (`check_failed`, `check_baseline_failed`) now has `ok: false`; it said `ok: true` beside
  the headline `CHECK_FAILED`. `ccx show`, the rows of `ccx batch` and the page's data say the same. The exit code (0),
  the stored `run.json`, the ledger and the words of the recap line stay as they were.
- The MCP job tools start no job while the record of a job that may still be running cannot be read (another program holds
  the file, or it is damaged), and say so: before, such a job was passed over when they looked whether they are themselves
  inside a job. After 10 minutes without a sign of life from that job they start jobs again.
- Saying "以后审查都用 X" (from now on reviews go to X) stores it with `ccx roles set`, so ccx and every project see it,
  not only in the assistant's own memory of that folder: the command is now in the `project-manager` skill's
  description (#1303).
- `ccx repair --apply` keeps a run's known cost when the price of its model can no longer be read: the run is left as it
  was and counted in `skipped_runs`. Before, its cost was replaced with nothing (#1777).
- **A queue piece that goes on in its earlier session keeps that session's agent, model and effort** (#1621), as `ccx
  resume` does. Routing runs again before such a piece starts; when it now preferred another agent, the old agent was
  given the other vendor's model (`claude` with `gpt-6-luna`). With `--lanes`, `warm` and `continued_from` are now
  said only of a piece that did go on in the lane's session, not of one that resumed its own or was skipped. Tested
  with fake CLIs only.
- A `ccx resume` that counts from its own start, as somebody committed or edited in the folder since, no longer says
  `DONE` on a passed review without a word about what the run before it left changed and nobody has looked at: those
  files are named in `files_before`, and the reviewer is told (#1861).
- File names that ccx itself writes into a review brief (outside the diff) stay on one line: line breaks and control
  characters become spaces, backticks become `'`, and a name longer than 200 characters is cut, with `…` at the end.
- One rule decides everywhere whether a review counts as passed (`assessment.review_shown`, `review_word`). After a pass
  that does not count (not independent, or it lists problems, is incomplete or in doubt), the packet for the next AI,
  the hint of a stopped run, a preset's receipt and its docs stage, `ccx_show` and the pages no longer say a plain
  "pass" but why it does not count. The review step of a run is drawn as not done when its review is not independent.
  Refs #1796.
- `ccx way --preset` and the planner's acceptance in `ccx way` mark a review by the builder's own company as not
  independent, like any other review. Without the mark it counted as a real one, up to the headline `DONE`.
- `ccx q done` with several pieces at once no longer takes such a review as the evidence of a piece: it asks for a
  `--note` of yours that names it, as it does for a piece without a check or review.
- A reviewer you wrote in `[review] by` or `also` that cannot be asked is no longer passed over without a word: the
  receipt's `review.passed_over`, now in `ccx_show` too, and a line on stderr name it and say why (a provider, which
  can be given work but cannot review; no such tool; not installed; of the company that did the work; costs money per
  token; not in `security.allowed_models`). The next one still reviews. One not written as `agent:model:effort` used to
  end the review as `not-run`; now it is passed over the same way. Fixes #1791.
- With `security.allowed_models` set, a vendor whose cheapest (T1) model is not on the list no longer drops out of the
  independent reviews without a word: it reviews with the cheapest of its listed models that task-routing knows (with
  none, the receipt's `review.passed_over` says so, and `[review] by` can name one). Before, a list with only
  `gpt-6.3-astra` for Codex meant that Codex never reviewed Claude's work unless `[review] by` named it. Which runs
  are due for a review does not change; those reviews now do run, on `gpt-6.3-astra` at `xhigh`, and use Codex quota.
  `review.weak` and `review.weak_daily` limit the small ones, but not the review of work whose check ran only tests
  the sub-agent wrote (`escalate.on_self_checked = "off"` stops that one), and `weak_daily` not the one of work that
  edited existing tests.
- The fresh session of the same vendor that looks at a change when no other vendor can (never called independent) uses a
  listed model in the same way, and the receipt names the list when there is none.
- `ccx run --reviewer codex` finds a listed model in the same way, and without an effort it never takes one of the
  guessed low ones of `gpt-6.3-astra`.
- `[review] mode = "tests"` with every candidate outside the list: the receipt names the list, and its assessment is
  `review: unknown` (it was `missing`), so work that depends on this one waits for a person.
- A reviewer close to its quota limit is asked after the ones with room (unless `[review] by` names it or
  `quota.routing` is off), and one whose quota is used up or that is logged out after everyone else. The receipt's
  `review.passed_over` says who was put behind or left out, and why. Only the readings already on disk are
  used (those of `ccx agents --now`), nobody is asked. With nobody else there it is
  still tried, and when it refuses the review is `not-run`, as before. A test reviewer named in `review.tests_model` is
  asked as named, whatever its quota.
- With `defaults.crash_fallback` on, a read run of Claude that ended without a result stopped with a Python error instead of
  being taken over by another AI when your `tools_read` or permissions name a file-writing tool: two lists of names shared
  one variable.
- `ccx roles set` / `unset` also say which projects it applies to, how to see it, how to undo it (with the value it
  replaced), and when this project's own role wins over the global one just set (`applies_to`, `see`, `undo`,
  `before`, `unchanged`, `wins_here`): an assistant can pass it on without having read the skill (#1310).
- A conversation that stopped midway is told of once to the tool that stopped and once to another tool, whichever opens
  first; until now only the first of them was told, so after a usage limit the tool that came back could miss its own
  work. When the first conversation was told of that stop alone, the second is not told if the first one's tool has
  handed something over to it since (`ccx handoff`), or if that conversation has stopped midway too: then that one is told
  (#1827).
- The page of `ccx handoff --from-transcript TOOL --to X --print` ends with how to hand the work back to TOOL when the
  person asks for that (#1828).
- A run's record says from its first write on which ccx process started it (`started_by`). Before, that came only with the
  number of its sub-agent; when Windows refused that one write for over 3 seconds, the record named neither until its next
  write, and the MCP job tools did not recognise the job as running above them. Only those tools go by the new field: the
  sweep, `ccx stop` and `ccx resume` decide as before.
- **The same task started twice no longer runs twice at once** (#1588). While a `ccx run` is at work, a second one with
  the same folder, text, agent, model, mode and check (the full list is in docs/features.md) starts nothing and answers
  with the first (`run_id`, `state: running`, `same_task`); `--again` runs it all the same. Once the first has ended the task can be
  given again as before.
- `ccx show <id>` (`doing`, also with `--full` and when `--wait N` runs out) and `ccx now` say which command the AI of a
  running job still runs, else what it was last seen to do, such as `running pytest -q`; secrets are masked, and nothing
  is stored (#1835). While ccx checks or has the work reviewed, there is no such line. It is read from what the AI's
  program prints, where Codex names each command's begin and end, also of one started from a script. Tried with fake
  CLIs, and with the real Codex 0.180.0 on Linux with a made-up model.
  `ccx_show` over MCP now tells a command that still runs (`running`) from one that ended (`ran`).
- Add a standalone Rust workspace for `ccx-rollouts --about` and check it on Linux, Windows and macOS in CI.
  The Python package does not build or use the helper (#1415).
- `ccx run` with a task that already ran and ended within the last hour says so in one line on stderr, with that
  run's id and how it ended, and does not hold the new one back for it (#1836). Of one that was cut off it says so,
  with the `ccx resume` that goes on with it, and of one whose AI still runs without its ccx it says that; a fix
  round's end counts as its end. `--again` says nothing.
- Changed: whoever goes on with a handoff is asked to say first, in one line, how far the work got and what is next (at the
  session start, in a conversation that is already open, and in `ccx handoff --print`); the notice on a stop mid-task asked it already.
- Changed: `ccx handoff` no longer gives a line to paste (`paste`) when the other tool's new conversation is shown the handoff at
  its start; `reaches` says so instead, and what to say where it does not come up (the start hook is off, or an old Antigravity
  conversation, #1829). `paste` stays for a tool without such a start: dsh, gemini, Antigravity where that hook has not run.
- Fixed: the command a receipt gives to go on after a crash leaves out a folder or a check whose signs a `ccx.cmd` would read
  differently, as the lines of `--carry-on` do.
- Windows: a `--check` no longer finds a program file that came in during the run and is named like a program on PATH;
  it runs with the one on PATH, and so does what it starts. The receipt lists such files (`programs_passed_over`).
  Scripts the project already had (`gradlew build`) run as before. **On by default**;
  `ccx config set check.skip_new_programs false` goes back to a label only. A passed check with this field or
  `program_from_task_dir` is now weak evidence: headline `UNVERIFIED` until a review by another vendor passed, a review
  is asked for in `[review] mode = auto`, and the automatic merge leaves it to the person. `program_from_task_dir` now
  also sees programs after `&&`, `call`, `cd sub &&` and `cmd /c`; `ccx q accept` and `ccx relay` compare with where the
  work began (#774, #800, #801). `ccx q accept` does not take a pass with `program_from_task_dir` as evidence by itself.
- A background run whose hub is in the system's temporary folder (a test's or a trial's) no longer writes its "finished"
  line into the Claude Code conversation it was started from; the line stays in that hub for its own next turn (#829).
- **Changed:** an agent is a provider when its name is in `[providers.*]`, whether or not it has an `env` table; one rule
  for how it is started, what it is given and how cost and limits are booked (#954). Who is affected: only a provider
  you added yourself that has no `env` table, or is on the `codex` CLI without choosing a `model_provider` in `args`
  (every one ccx ships has both). One that names no server and key in `args` either is refused before it starts, with what
  to do: put them in its table, or use `--to claude` / `--to codex`; `ccx agents` and `--to auto` no longer count it as
  ready.
  On the `claude` CLI such a provider now needs its key from its `--settings` file, and on `codex` it runs without apps,
  plugins and Codex's own sub-agents, as every other provider does.
- The message about a missing provider key also names `security.env_pass`, for a lead started by `ccx relay continue`.
- A provider on the `codex` CLI that is set up to use Codex's OpenAI sign-in says so in one line before it starts: which
  folder's sign-in (or `CODEX_API_KEY`), and which server gets it. Nothing is refused; `run.json` keeps the line as `provider_login` (#954).
- The file with each project's autonomy level (`<hub>/ccx/autonomy.json`): when it is there but cannot be read, ccx takes
  each project as L0 (propose only) and says so, instead of going on with the default level. `ccx autonomy set` writes the
  file in one step under a lock, and writes nothing while the file is damaged: the levels of the other projects stay in it
  to be put right. One entry ccx cannot read counts as L0 for that project only. `ccx doctor` has a row for both.
- Grants: a last line of `grants.jsonl` that was cut off while it was written (a full disk, a crash) no longer stops every
  `--approved` run. The next one moves it to `grants-cut-off.jsonl`, says so and goes on with the records before it; an
  open grant the cut-off line could belong to has to be asked for again. A damaged line before the last still refuses all of
  them, and `ccx doctor` names it.
- A verdict or a merge that is written but whose split parents and waiting pieces cannot be brought up to date right then (the queue is locked by something else) no longer ends as an error with exit 3: `ccx q done`, `ccx verify`, `ccx q accept` and the workbench report what they did, with or without `--grant`, and `not_updated` says what is left and that the next `ccx q run` does it (#1629).
- `ccx q run` closes a split piece whose parts are all done even when nothing else is ready, and fails one with a failed part; until now such a piece stayed open and what waits on it never started or never said why (#1629).
- `ccx verify <a repair> --ok 1` on a piece that was accepted and then rejected says so in `not_updated` when a run between the two cannot be read; until now the piece stayed rejected without a word (#1629).
- The dashboard shows what `ccx verify` and `ccx q done` say is still to do (`not_updated`, `not_merged`) beside "Done"; for `ccx q accept`, which runs in the background there, it is in the log (#1629).
- `ccx stats`, `ccx stats --summary` and `ccx report` no longer stop with an error at a run in the ledger that lacks a
  field (written by another version, or edited by hand). They leave it out and say how many they did not count, as this
  month's figure in `ccx ui` does (#1895).
- `ccx init` no longer puts back the format number of a hub that a newer ccx uses, and does not stop at a damaged
  `version.json`: it leaves the file as it is and says what to do, as `ccx doctor` does (#1895).
- `ccx show <id>` and the whole result of `ccx run` leave out what is empty, what only repeats another field and how the
  model was picked (#1852): a small job went from 2,400 characters to about 1,050. A failed or missing check, a missing review,
  something pending in git and every hint stay. `ccx show <id> --full` prints the record as before, and
  `ccx config set output.lead full` leaves nothing out.
- A quota fallback goes on when the installed task-routing copy breaks in any way, not only with a `TypeError`: a
  `KeyError` in its `unavailable()` used to end the run instead of starting the next agent. A model it cannot mark as
  missing, or whose learned state it cannot read, is still swapped (without the price table there is no swap, and that is
  said). A price table or learned state it cannot read no longer drops the fallback's pick, the
  comparison by ability or the steps to climb without a word: stderr and `route.routing_error` (for the fallback's pick
  `route.fallback.routing_error`) say what broke (#1757).
- A price table without rungs, or with a damaged one, counts as one that cannot be read, wherever it is asked for. Before,
  it could end a run in a traceback, also after the work was done: the answer was lost and the run stayed `running`. Its
  cost is now unknown (#1757).
- `--minutes` with a learned state that cannot be read, or a rubric the installed copy breaks on, stops with that sentence instead of a traceback, and `ccx q run`
  does not count it as a failure of the piece (#1757).
- Work at `--risk critical` and reviews keep the rule that no effort whose ability is only guessed is used when the
  installed copy's price table cannot be read or is too old to have that effort: ccx's own table is asked then. Before,
  such work started at `low` and nothing said so; a table or state that broke later ended a critical run in a traceback
  before it started (#1759).
- "The fallback is picked by tier" is no longer said when nobody can go on, and `ccx q run` does not repeat what an older
  copy "did not consider" for a pick that a resumed piece does not use (#1757).
- The `project-manager` and `task-checkpoint` skills are offered to the model again in Claude Code. Their descriptions had a
  colon followed by a space in an unquoted YAML value, so the front matter could not be parsed and the skills were left
  out of the list the model picks from (seen with Claude Code 2.1.316; they still worked as slash commands). Not in any
  release: v0.8.2 does not have it. The meaning and the trigger words are the same; a test now checks that every
  `SKILL.md` has front matter a YAML parser reads.
- `ccx stop ID` on a run whose review fix round is running answers as `ccx stop` on the fix round's own ID does: exit 0
  with `requested: true` when the request is in and the round's check has not ended yet. It asked the round a second
  time as one of the run's children and then said `stop_unknown`, exit 2, for the same request (seen on a slow Windows
  machine, #1864). Runs the fix round started are still stopped and listed under `children`.
- Tests no longer depend on how fast the machine is (#1864): git 2.56's background clean-up deleted a worktree
  folder a test had half written (two test files), a test asked for a job's end before the job had closed, and one allowed no rounding
  in what is left of a time limit.
- **A very small task turned back because of `--project` or `--autonomy` now says so** (#1662). A person who names the
  AI (`--to`) gets even a very small task delegated by a plain `ccx run`, but not with one of these, unless the model,
  the provider or a tier above T0 is named too: it counts as a manager's dispatch, which keeps small work as a lead does. The
  code has done so since #172, but README promised the exception without that limit and the refusal gave no reason.
  What runs is unchanged.
- "这个项目分工去做" / "split this up and get it done" with no task named, in the sentence or the conversation: the
  `project-manager` skill now has the lead look where the project says what is left (README, the plan or status file it
  points to, pieces still in the queue) before asking, and name that file above the split table (#1298). It asks one
  question only when nothing is written down or the lists disagree. In a real run (Claude Code 2.1.316, Sonnet 5.5
  leading) the lead had stopped to ask, beside a README that points to the plan.
- The `project-manager` skill now says the division-of-work script sits in the `task-split` folder next to it, so the assistant no longer searches the disk and picks up an old copy (#1302).
- With `lead.slim_context` a session start now names a handoff written to this tool (or to `any`) in one line, once: who
  wrote it, its file and its first line of text. Before, a slim start said nothing of it. With no such handoff nothing is
  added, and the handoff stays unread: `ccx mem delta --as <tool> --full` still shows it whole.
- A damaged `.ccx/handoff.seen.json`, or a handoff file that cannot be read, no longer ends the whole session start:
  the rest is told, what was shown before may be shown again. The file is now written in one step.
- Inside: the session starts of Claude Code, Codex, their slim form and Antigravity put the handoff, relay and takeover
  lines together in one place (`start_notice.carry_on`) instead of three; the wording is the same as before. Writing a
  small JSON file in one step (`atomic_json`) moved from the relay's module to `ccx/jsonfile.py` (#1589).
- `ccx stats --summary` and `ccx report` read less (#844). With a `ccx trial` on record, every delegated run of the
  trial read all session files again; now each plain file is read and parsed once for the whole trial. Lines that
  cannot count are no longer decoded or parsed, and `stats --summary` reads the price table, the config and the
  ledger once. The numbers are unchanged. No disk cache; reading the session files is still the main cost.
- Fixed: `ccx run --carry-on` took a conversation for finished that had ended its turn with words ("waiting for the tests, then b.py") while a
  command in the background, a sub-agent or a timer it had started still ran (#1842). Claude Code and Antigravity, if still
  open, wake by themselves when that ends and go on, so two would have changed the same files. It now asks for `--old-stopped`
  while anything the conversation started was not seen to end; for Codex, which does not wake, because its command may still change files.
- The notice at the start of a session says "ask first" about such a turn of Claude Code or Antigravity when it is the last one, instead of
  nothing, and adds it when that turn stopped on a limit or an error.
- Windows: stopping a sub-agent (`ccx stop`, a time limit, a spending cap, Ctrl-C) also ends a program it started whose
  parent has already exited; until now that program kept running, with its files open, and could keep a stopped run
  waiting (#1885). It is the Job Object the acceptance check already has (#911). That includes a background service and a
  `ccx run --bg` it started, and a program that insists on leaving the job (`CREATE_BREAKAWAY_FROM_JOB`) does not start.
  A sub-agent that ends by itself leaves what it started running, as before.
- Ctrl-C while a sub-agent is still starting ends it; it used to go on although its run was closed as interrupted (#1885).
- A queue piece whose run was ended with `ccx stop` is not started again by `ccx q run` or `ccx q resume` any more. It
  stays `blocked` (`why: stopped`), counts as no failure, and what waits on it waits. `ccx q run --retry ID`, without
  `--force` and `--reason`, goes on with it in the session it was stopped in; the button on the page does the same. This
  also holds when the stop came after the work, before a fix round, or when `q run` died before it could write it down.
- Tests: `tests/test_queue_stopped_piece.py` no longer fails on Windows when it looks at a run's record while ccx is
  replacing it (#1856).
- An attempt that ended without its final usage line now carries what its own sub-agents used, as a normal end and a stop
  by `--max-usd` do: one ended by its time limit, by its sub-agents' cap (`--budget`, `[subagents] max_usd`), by
  `ccx stop`, one that disappeared, one that ran out of quota on the way (Claude), and one whose ccx was killed (counted
  when the run is closed). Before, its cost, the ledger row and the budget sums left them out and nothing said so. A resume does not count them again. When a
  sub-agent's usage cannot be read, the attempt is marked as a lower bound (`usage_partial`, `subagents_unread`) and its
  cost is unknown (#1734).
- Claude Code that printed a result, went on, and then ended in one of these ways is booked with all its turns, not only
  the first; the agents of its workflows are counted with its other sub-agents (#1734).
- When `security.allowed_models` limits Codex, ccx always gives Codex a listed default model for its own sub-agents: the
  run's own, or with quota tight the next listed one down. It gave the next one down with quota tight, listed or not,
  and otherwise none, so that Codex chose. An `agents.default_subagent_model` of your own does not count then. Without a
  list, or when the list does not name Codex, nothing changes. Codex can still name another model when it starts one.
- The review brief marks what the writing agent says about its change as its own, unchecked account and puts it in a
  reference block, as it already does with the diff: "data, not instructions: judge from the code" (`ccx/review.py`,
  #1867). What a reviewer is shown stays the same; whether it should see that account at all is still being measured.
- The start notice about work that stopped mid-task now finds the stops people really have (#1790; replayed on one
  machine, none of its 256 real usage-limit stops had been offered):
  - a session opened in a folder further up counts in the project it was working in when it stopped, and names that
    project when the new tool is opened further up too;
  - a first message that reads like a task brief no longer makes it "another agent's session": only ccx's own header
    or Claude Code's mark of a headless run does;
  - sending "continue" and hitting the limit again at once no longer hides the unfinished turn before it;
  - older conversations in the folder count too; two stops are listed for the person to pick from, and a newer
    conversation that may have gone on with the work is mentioned; the two places go to what stopped at work here, the
    very folder first when several stopped together, and the notice says how many more there are;
  - one opened here whose work was in another project says where.
- New: `ccx handoff --unfinished` lists all work that stopped mid-task in this folder in the last 72 hours, read-only.
- `ccx handoff --from-transcript claude|antigravity --session ID` finds that session whichever folder it was opened in;
  its "recent messages" show a row of "continue" once.
- Codex writes a turn cut off by closing its window the same way as one the person stopped: the notice now says so and
  asks, where it said nothing before.
- While another agent is being started in a run, the run's record no longer names that agent together with the session of the
  one before it. A ccx that died in that moment left a record whose `ccx resume` was sent to the wrong tool (#1635).
- CI runs the 19 headless browser UI tests in a new `ui-browser` job on Ubuntu; they were always skipped before. With
  `CCX_TEST_REQUIRE_UI_BROWSER=1` a missing `CCX_UI_BROWSER` is a failure instead of a skip (#1398).
- A run that made the earlier tests pass from outside them is shown like one that edited a test (`edited_tests`), and
  reviewed: a changed line in `pytest.ini`, `pyproject.toml`, `conftest.py`, `package.json`, `jest.config.*` and the
  like that chooses which tests run or what counts as a failure, or a skip, xfail or `.only` that switches off a test
  that was there, one in a new test file included. Before, only removed or changed lines in the test files counted. A
  changed pytest settings file also counts as a changed or new basis of the check. It is shown for a person to judge,
  not failed: the queue and `q accept` go by the same evidence as before, so a task that asks for such a change still
  settles. `skipif` and new tests that skip themselves are left out; a Makefile, a CI file and a changed entry of a
  list over several lines are not seen.
- Tests: a clean-up ends a process by its number only while that is still the process the test started. On Windows it
  could end another test's process that had been given the number meanwhile, now that test files run side by side (#1702).
- `scripts/compare_ways.py`: its temporary folder is removed also when a process that was just ended still holds it for a
  moment (Windows), and named if it cannot be removed (#1721).
- Tests: a test's hub is removed only after the `ccx run --bg` processes that ran a sub-agent and whose record has ended
  are gone: a file written in between failed the test with "Directory not empty" (#1718).
- Tests: the takeover notice tests check what it says without its half-second limit, which a busy machine
  could pass (#1737). The limit itself is unchanged.
- `scripts/compare_ways.py`: a process that ended after a stop is no longer now and then reported as left running (#1743).
- Tests: made-up process numbers no longer meet real processes of the machine (macOS, Linux) (#1776), and the heartbeat
  test looks again when it meets the file while a beat replaces it (Windows) (#1781).
- Tests: the first request to a browser that was just started gets the time that is left of its 60 s start-up instead of
  5 s of its own, which a cold browser on a busy machine could exceed (#1758).
- Tests: the queue test in which a dependent piece starts beside a slow one no longer depends on how fast the machine
  is: the slow piece ends after the dependent one has ended, instead of after one second (#1764).
- Tests on Windows: cleaning up a test's folder is tried again also when Windows says "the directory is not empty" for a
  moment, as it already was for a folder still in use (#1793), and the fetch time-out test knows a process by its
  number and its start, so another process with the same number is not taken for it (#1792).
- `ccx project prune --apply` no longer removes a worktree that holds files git ignores (a `.env`, say): they were
  deleted with it and nothing said so (#1868). It is kept as `ignored_files` with their names. What a tool makes again
  (`node_modules`, `__pycache__`, a virtual environment, a tagged cache folder and the like) still goes with it. One
  with tracked files git was told not to look at (`assume-unchanged`, `skip-worktree`) is kept too, for the same reason.
- `ccx project prune` keeps a handoff whose reader has not really got it: one the session start only counted
  ("... and N earlier unseen handoff(s) omitted"; receipts excepted), which was archived as if it had been shown (#1869), and one that was
  asked for an acknowledgement and got none, was answered `blocked`, or was never marked `read`. The reason is under
  `kept` with the `handoff_id` and who it waits for, and `kept_note` says how to let one go. A receipts file that cannot be read keeps them all.
- `ccx project prune` lists the handoffs and reports to archive that are in git under `tracked_by_git`: `git status`
  shows them as deleted afterwards.
- `ccx handoff --ack` given the file's name for a handoff sent with `--handoff-id` answers that handoff; it made a second
  entry beside it. A handoff answered `blocked`, or still waiting for the answer it asked for, is no longer dropped from
  `.ccx/handoff.receipts.json` when that holds more than 500.
- `python bench/try_model.py --to AGENT --model NEW --for OLD` (experimental): prints what trying a new model on five
  small tasks of this repository, next to the old one, would do and roughly cost; with `--budget USD` it runs them and
  says which got more right. It changes no setting. `ccx models` says of a model "to try" that no tier, routing table
  or reviewer names it.
- One line of a project's queue whose cost is no number, or of the queue or the ledger whose run id is no text (a list,
  say), no longer stops the whole `ccx ui` page: it is counted with the lines that cannot be read (#1667).
- `ccx q budget inf` no longer stops that page either: it is shown as no limit (#1667).
- A run that only changes or deletes a file git did not track yet is no longer taken for one without changes: the
  change line counts it and the review is given the file as it is now (its earlier text is not known) (#1558).
- A review that was asked for (`--review on`, or a task marked `visible` or `critical`) and finds no change to look at
  is recorded as `not-run` with the reason instead of being left out without a word (#1558).
  Such a run is now reported as `PARTIAL` where it could say `DONE`; its exit code stays the same.
- `ccx verify RUN --ok 0` (or `--ok 1` again) after its queue piece was accepted with `ccx q done`, `ccx q accept` or in the workbench reaches the queue too: the queue no longer keeps saying "accepted" about a run that was rejected later, and the workbench shows the piece as rejected instead of as records that contradict each other. A piece closed with `ccx q done --ok 0` stays closed (#1626).
- A piece that was merged, then rejected, then redone with `ccx resume` holds what waits on it until you judge the redo: `ccx q accept`, `ccx q ls` and `ccx q run` name the redo and the command, and `ccx verify <the redo> --ok 1` settles the piece too. It no longer makes every `ccx q accept --all-ready` fail (#1626).
- `ccx q done --grant` writes the runs' verdicts before the queue, as `q done` without a grant already did. Cut off in
  between, the queue has no verdict yet and giving it again completes it; before, it could say accepted over a run
  nobody had judged, with the one-time grant already used. A busy verdict now names its run and keeps the grant (#1623).
- Workbench: accepting or returning a queue piece writes the same fields as `ccx q done`, so accepting a piece that was
  `unverified` and taking it back later with `ccx verify RUN --ok 0` reads "returned" instead of contradicting records.
  A finished piece with no merge on record now says so and shows the `ccx q accept` command (#1623).
- MCP job tools: one `ccx_show` can wait 10 minutes instead of 50 seconds where the client is known to allow it, so the
  AI that handed out a job asks far less often. `ccx-handoff config` writes `--wait-limit 600` for the members `claude`,
  `codex` and `antigravity` (with `tool_timeout_sec` or `timeoutSeconds` in the entry) and 50 for any other name. A wait
  still ends at once when the job is over or comes to need the person; one that asks for a job by its id now notices
  within about 2 seconds, not up to 20, that the job broke off. After a client cancelled a long wait it gets short ones
  for ten minutes; the job is not touched. Entries printed before keep their 50: print them again to change it. Not
  tried with the real programs yet. Fixes #1787.
- Each call of the job tools adds one line to `<hub>/ccx/mcp-calls.jsonl` (time, who, tool, job id, seconds, characters;
  no text), so that the cost of following a job can be measured.
- The id of a job that was held for settings in the repository names the job that has the request now (`same_as`).
  Fixes #1785.
- Errors of `ccx_run` say in `started` whether a job of the request may be running (`no` or `unknown`), so that work is
  not sent twice. Fixes #1786.
- `ccx-handoff practice`: a pretend AI also starts where ccx is reached through a linked folder.
- A review that passed but is not independent (done by the company that did the work, after a quota hand-over often the
  only one left; or it is not known who else wrote the files) no longer reads just `review=pass`: the last line of `ccx
  run` and `review` in `ccx_show` say `pass (not independent: counts as not reviewed)`. Only the
  words change; `ok`, exit codes, the record and what is merged stay. Refs #1796.
- `ccx way --preset NAME --yes --max-usd USD` caps the whole pipeline from the first stage on (#1262), the way
  `ccx resume w-<id> --max-usd` already did later: 0 means no cap, it beats `[run] max_usd`, it is kept in the
  pipeline's record as `--max-usd on ccx way` and `ccx resume` goes on under it. Without `--yes`, the preview (and
  `--dry-run`) now shows the cap and where it comes from, when there is one. `--max-usd` without `--preset` is refused
  with a reason instead of being ignored. For a pipeline an infinite cap (from the option or `[run] max_usd`) is refused
  like a negative one or NaN, instead of being written as `Infinity` into its record. A cap reached inside a stage no
  longer says it came from `[run] max_usd`. Without the option and without a configured cap nothing changes. Docs: [pipeline](docs/pipeline.md).
- `ccx run --carry-on` finds the folder also when a command set a variable to a fixed path and used it (`$d = 'C:\drafts'; ... "$d\a.py"`),
  which stopped a real take-over of an Antigravity conversation. Only a value given once, for certain and read the same by bash and
  PowerShell is used; everything else is still "cannot tell".
- When it cannot tell, the answer lists the one or two folders most of the work seems to have been in (the one you are in first when it
  is among them), each with the whole command to go on there (or a short one that says what to add; for `--project`, with the
  project's autonomy level, L1 at most, or L0 where that folder has it); the commands are printed on stderr too, ready to be copied.
- Windows: a sub-agent that leaves the system between the process snapshot and the read of its start time no longer makes `ccx resume` believe that it left nothing running; its children are still looked for (#1636).
- On Windows, `ccx_run` over MCP could be refused with "this AI is doing the ccx job …" for an AI outside any job: a
  number of an ended program further up had been given to a job's process. A process that began after the one it is said
  to have started is no longer taken for its parent. That comparison is
  left out, and the answer is the old one, when a start time cannot be read or the run's record (`started_by.clock`)
  shows that the clock was set back since the ccx that runs the job started.
- Fixed: names of files and texts reach a program as they are. A name with a blank or a sign in it stays one word where ccx
  writes out a `*` in a `--check` on Windows, and is no longer filled in for a short test name (the error lists the files). A `*`
  is left as written where cmd.exe could not be given the names whole. A board or intake comment goes to `gh` through its stdin
  (`gh issue comment --body-file -`, checked with gh 2.89.0). A `gh` or `codex` that is only a `.cmd` file is refused an argument
  that cmd.exe would read differently, with the way out in the message. The line `--carry-on` gives to copy names a folder beside
  the command when bash and PowerShell would not both read its name as it is.
- Added: `ccx say` and `ccx reply` take `--file FILE` for the message, as `ccx handoff` does; text on the command line together
  with `--file` is an error. stdin works as before. No command or option is removed; `--f`, which argparse took for `--from`, now
  has to be spelled `--from` or `--fr`.
- Changed: where the skills, a result's hints and the board give an agent a command that takes text of any length, the text is in a
  file (`--brief-file`, `--question-file`, `--file`, `q add --plan`). One plain line of its own can still stand on the command line.
- After `ccx models use`, ccx compares the new model with the one it replaced from your judged runs: at every tenth
  judged piece `ccx verify` looks once, and says so (`model_note`) when the new one is clearly worse; `ccx models` shows
  the last look: how many pieces were not right the first time and how many it would be of two equally good models.
  Nothing is taken back by itself. Before a look, finished work nobody judged for 12 hours gets the "probably right"
  verdicts a session start gives.
- `ccx models` says how to take each replaced model back: how many times `ccx models back`, and that later changes of
  that tool go back with it. It said `ccx models back` for all of them, which undoes only the latest change.
- `bench/try_model.py` warns when a short name (`opus`) is given as the new model, and when the new model already runs
  in place of the old one.

## 0.8.2 — 2026-11-30 (release-readiness audit security and docs fixes, partial read-mode protection, floor-comparison evaluation tooling, Linux/macOS install walkthrough, relay fixes)
- 0.8.1 was tagged (`v0.8.1`) but never published to PyPI; its notes below ship together with 0.8.2, the first PyPI version after 0.6.0.
- ci: `walkthrough` workflow and `scripts/ci/walkthrough.py` (#621): on ubuntu and macOS, Python 3.11 and 3.13, a newcomer's
  path with fake CLIs only (wheel build, non-editable install, `ccx setup`, `ccx doctor`, the README's first
  `ccx run --check` in a git repo, receipt and ledger row), with per-step minutes in the job summary. Runs by hand, on
  main, and on PRs that touch setup, sync, doctor, pyproject, README or the walkthrough. No command or option changed.
- docs(relay): `docs/relay-demo.md` / `.zh.md` — a manual-trigger relay walkthrough with real Claude Code 2.1.316 and
  codex-cli 0.172.0 output in both directions, clearly marked as not a natural quota event (#622).
- feat(demo): `scripts/demo/relay_manual_demo.py` builds the demo repo with its own hub/config and prints the commands;
  `tests/test_relay_demo.py` keeps it working with fake CLIs. No command or option changed.
- eval(p4): the fat arms' default filler ratio `--fill-chars-per-token` is 3.12 instead of 4.0. Measured once on
  2026-11-29 (Claude Code 2.1.316, claude-sonnet-5-5, main tier 225k, n=1): the filler is about 3.19 chars/token, so 4.0
  filled 287,027 tokens (+27.6%, outside the 15% tolerance) and stopped the first unit; 3.12 filled 225,547 (+0.2%).
  The heavy tier (360k) uses the same ratio by extrapolation, not measured. An explicit `--fill-chars-per-token` is used
  as given; no option was removed. This is an evaluation-script default, not a product default (Fixes #617).
- Engineering standards (EN + 中文): under `--interference-policy record` the primary analysis now uses rows/pairs
  with no outside-work mark (`outside_free`) instead of `env_clean` rows; `env_clean` becomes a secondary metric. Applies
  to preregistrations frozen after this change; earlier reports are not redone. Docs only; the script label in
  `interference_block` is changed separately.
- eval: new `scripts/eval/baseline_power.py` (standard library only), the formal power simulation of the baseline
  comparison pre-registration (sections 3.1, 3.2, 4; #634). Layered, repository-clustered, log-normal-cost data;
  the three analyses and both gates come from `baseline_stats.py` (#632), not a copy. Prints per-n cost-only and
  overall power (lower of the sigma values), the first n with power >= 0.80 (`> 240` if none) and the n the budget
  buys with its power; JSON with `--json`. `--sims`, `--resamples`, `--workers`: results are the same for any
  worker count. Nothing existing changed.
- eval: the baseline comparison's two arms, opt-in (`p4_long_session.py --arms self,ccxroute --claude-isolation ccx-home
  --neutral-prompt`, new `scripts/eval/baseline_arms.py`). `self` runs in a fresh, empty `CLAUDE_CONFIG_DIR`;
  `ccxroute` in a fresh home holding only ccx's install (R7 `install_ccx_home`) with `lead.route_map = true` in its hub.
  Both get the same neutral prompt (common text plus brief) and the same lead command line (skills allowed, `Skill`
  tool, session file kept, `--strict-mcp-config` kept, no `Agent`), lead cap $1.5 each, `ccxroute` sub-agents another
  $1.0, one lead session per task. The dry run prints each home's file list with SHA-256, the routing rule text,
  `PROVEN_CELLS`, the complete argv, prompt SHA-256 and caps; result rows add a `baseline` block (tokens per request
  split into new input / cache read / cache write, `ccx` calls by sub-command, dispatches, the home as the lead found it,
  the skills the init event listed) and mark a row invalid when `self` has any ccx or `ccxroute` lacks ccx's skills.
  Nothing changes for the existing arms, defaults or output; `ccx/` is untouched (Fixes #629).
- eval: `p4_long_session.py --split baseline --tasks-file F --tasks-sha256 H`, opt-in (new `scripts/eval/baseline_tasks.py`):
  reads the baseline comparison's frozen mixed task file (`{"schema": "relayline-baseline-tasks/1", "accepted": [...]}`,
  each task with `stratum` S1/S2/S3 and `source` upstream/authored, S3 only authored). The SHA-256 must match before
  anything is parsed (the error names expected and actual); the schema is checked (layers, sources, 40-hex commit,
  unique ids, every layer present, a `cluster` key must agree with the rule). Result rows add `stratum`, `source` and
  `cluster` (an upstream task's repository, `authored` for every newly written one) next to the existing `repo`; the dry
  run prints `baseline_tasks` (file SHA-256, tasks per layer and source, cluster count, who runs first per task). Task
  order is the file's order, and the arms alternate as before. The split inherits the round-2 behaviour (isolation list,
  file SHA in the plan, invalid-row counters). No other split, option or output changes; no task file is shipped
  (Fixes #631).
- eval: `p4_long_session.py --max-arm-usd X`, opt-in, off by default: before a unit runs, if any arm's cumulative cost
  plus R (the largest task reservation among the run's arms, the same for every arm) would exceed X, the whole group stops with
  `reason: arm_usd_limit`. The stop event, its `max_arm_usd` block and the last result row record `stopped_by_arm` and
  every arm's cumulative cost; when the total `--budget` is also exhausted at the same unit, `budget` stays the reason.
  Refused before any model starts when X is not positive and finite or is below R. Without
  the option, rows, events and the dry-run plan are unchanged; `ccx/` is untouched (Fixes #630).
- Docs: the FAQ, both site pages and SECURITY (English and Chinese) no longer say a sub-agent's edits "stay in the
  task folder". They now say Codex stays inside its workspace sandbox, Claude's allow-list is not a sandbox (its
  `git`, `python`, `npm`, `node` commands can write outside the folder), and recommend `--worktree` or `--mode read`
  for untrusted repos. A test keeps the old wording from coming back (#644). (Superseded for Claude: its read mode is
  not a write barrier either, see the #709 entry below.)
- docs: the FAQ comparison with Claude Code's built-in sub-agent no longer says the hold-out set is pending; it now gives the
  published hc1 numbers (historical, old code) and notes that hc2 did not rerun the built-in arm (#657).
- security: a memory note can no longer carry a `<!-- ccx:` marker out of its managed block. `ccx mem add` refuses such a
  note, `compact` escapes ones already in the journal, and `upsert_block` refuses a body that holds its own begin/end
  marker, so `ccx uninstall` removes the block cleanly (Fixes #648). A snapshot polluted before this fix is inlined with the
  markers escaped, so `ccx sync` keeps working; text already leaked into a user file by an older sync is not cleaned. No command or option removed, no default changed.
- Fix: `ccx mem add --supersedes N` and `ccx mem verify N` now also accept notes already folded into the snapshot by
  `ccx mem compact` (found in `journal.archive.jsonl`); superseding one removes its line from the snapshot (#653).
- Fix: on Windows, `ccx send` and the board's push into a live Codex conversation no longer hand free text to a
  `codex.cmd` shim as an argument, where cmd.exe would interpret quotes, `&`, `|`, `%VAR%` and newlines (#649). They
  now resolve the shim to its native `.exe` or the known npm entry (`@openai/codex/bin/codex.js`) and, when neither
  exists, refuse with a clear message (`ok: false`) instead of sending. Nothing changes when a direct executable exists.
  The npm entry is chosen by the shim's own name (a `codex.cmd` never runs Claude Code's `cli.js`, and the reverse).
  Narrowing: codex installed through pnpm, yarn, volta or scoop shims has no such entry, so `ccx send` / `board say --now`
  now refuse for it (`ok: false`, with `why` and `next`); set `CCX_CODEX_BIN` to the native codex executable to send.
  The node runtime must be a real `.exe` (next to the shim, or `node.exe` found on PATH); a `node.cmd`/`node.bat` on PATH
  is treated as unresolved and refused, since it would hand the text to cmd.exe again.
- features.md / features.zh.md: item 6 "No drop in quality" is now "Check before you trust". It states that delegating can lower quality (pg1 12/30 vs 25/30, with a cheap luna-low worker; round 5 first ccx run, before that round's fixes, 17/20 vs 19/20, later runs 18-20/20) and, separately, that the B3 lean-switch setting `clean = true` lost 3 pairs against the daily setup (27/30 vs 30/30, failed its registered rule, linked to the B3 research report) and that a passing check is not proof of correctness, with links to measured.md and the B3 report. Docs only; no command or option changed (#656).
- Relay: the dirty-file fingerprint no longer becomes wholly Unknown when a path is private (`.ccx`, `.codex`, `.claude`),
  an outside symlink, or there are more than 200 dirty files; those files are never opened. Private paths hash the name
  only; the others also hash `lstat` size and mtime, so a successful relay is no longer reported as `changes_unknown`
  with exit 2 and edits to ordinary files past the 200th are still seen (#647).
- README (EN + ZH): the first promise now quotes only the Codex `gpt-6-luna` numbers (two rounds, 45–46 of 48 with it and
  2–4 of 48 without). The Claude `haiku` result is described as a one-round signal without a number, as the round-2
  pre-registration requires (#654).
- Fix: `ccx undo` now works when the run touched files with non-ASCII names (e.g. Chinese). The file lists come from
  `git -c core.quotepath=off ... -z` (real names, NUL-separated) and the restore uses `--literal-pathspecs`, so
  undo no longer fails at `git checkout` or at moving a new file aside, and no longer leaves the tree half restored
  without `undone.json` or the ledger event (#651). The names stored in the snapshot (still C-quoted by `undo_snapshot`) are turned back into real names with `_unquote` before they are compared, so snapshots from older versions keep working.
- Security (partial): Claude `--mode read` allowed `git diff:*` / `git log:*` by prefix, and git's `--output=<file>` can write to
  any path (#650). The read-mode argv now also carries one `--disallowed-tools` value that refuses any `git` command containing
  `--out*` (with or without a space before it) or `--` / `--o` / `--ou` followed by a quote or a backslash. This is text matching
  on the raw command, not a write barrier. Measured with Claude Code 2.1.316 (Windows, haiku) on 2026-11-30 on `git diff` /
  `git log` / `git show`: it blocks plain (`--output=x`), space-separated (`--output x`), abbreviated (`--out=x`, `--outpu=x`),
  whole-argument quoted (`"--output=x"`, `'--output=x'`) and quote- or backslash-split option names (`--"output"=x`, `--\output=x`);
  `git diff`, `git log -3 --oneline`, `git status` still run. Known bypasses (same measurement, a file was written): spellings
  that split the leading `--` itself, `-""-output=x`, `-\-output=x`, `-''-output=x`, `-"-"output=x`. #650 stays open; a check on
  the parsed arguments that replaces the text matching is tracked in #706. Not tested: shell redirection, repo-config exec paths (diff.external, textconv, core.fsmonitor)
  (#682), other operating systems and versions. Write mode and the allow-list are unchanged.
- A read run that forks the lead's session under `--no-subagents` now puts `Agent` into the same `--disallowed-tools` value instead of a second flag.
- Fix: `ccx setup` / `ccx sync` no longer copy the `env` values of Codex MCP servers into the hub registry, the
  Claude user config or a `codex mcp add --env` command line (#645). Only the command and args are imported; the
  preview and result warn which env key names were not copied (never their values), so the person adds them in the
  other tool themselves. Env values written by hand in the hub registry are still synced as before.
  Registries written by earlier versions may already hold copied env values (and the Claude user config too): check
  `mcp/servers.json` in your hub by hand and clear them. Secrets placed in `args` are still copied; that is outside #645.
- README and docs/install: the one-line install `pipx install relayline && ccx setup` and the other `&&`-joined install
  commands are now one command per line, because Windows PowerShell 5.1 has no `&&` (#659).
- docs: `docs/advanced.md` (and `.zh.md`) now label paths that never ran against a real service or CLI (intake, `--auto-merge`/L2, `defaults.capacity_fallback`, `quota.routing`) as Experimental, mark `--context` (best case by design) and the `mem` note-following effect as Measured with links to the A/Bs, label L2 on the `--autonomy` and `autonomy.level` rows Experimental, label the quota (`ccx quota` routing, `--quota`), seats, roles, `say --now`, own sub-agent limits, wake hook and `hooks.timeout_s` rows Experimental (the part not run live), the default quota-stop fallback, Kimi/GLM/Qwen/OpenRouter providers, queue running and `worktree.location = inside` Experimental, narrow the legend so local plumbing with no external call stays Shipped, and fix the header version to 0.8.0. No command or option changed. Fixes #655.
- Security (#652): the secret filter (`redact()`) now also catches `github_pat_` fine-grained tokens, Stripe `sk_/rk_` live and test keys, Google `AIza` keys, JWTs and PEM/OpenSSH private-key blocks (a block cut off before its END line is redacted to the end, on purpose). The `sk_/rk_` and JWT patterns no longer rely on `\b`, so a token written straight after Chinese text is still caught. The shared context is redacted before it is cut: `turn`/`peek` redact before each item's length cut (`_short`) and the overall cut, and the hand-off builder (`transcript.build`, `from_model`, and the failed-command output captured when reading a session) now redacts every field before its head or tail slice, so a cut can no longer leave a token prefix or, worse, a token body without its prefix. `docs/threat-model.md` (EN + ZH) lists the cross-vendor shared context as a data flow. No option or default changed.
- Docs (#660): README, README.zh and docs/install (en/zh) now say the first delegation command is meant for a project folder that has its own `README.md` (a git repository, with README.md unmodified, for the `--check` version); elsewhere the check fails or passes on a file that is not there. The command itself is unchanged. A test now pins the prerequisite wording. The runtime pre-check (stop before launch when the brief names a missing file) is tracked in #683.
- The website workflow (`pages.yml`) now also runs on every push to main that changes `site/`, `docs/assets/`,
  `scripts/build_site.py`, `ccx/` or `tests/fakes/`, so the live page no longer falls behind main (it had stayed on 2026-10-31); manual runs
  are kept. The release checklist in `docs/maintenance.md` has a step to confirm the website run and the live install
  command (Fixes #658).
- Fix: the session-start relay hint (`ccx mem delta`) no longer offers a milestone packet written by a manual
  `ccx relay capture` (`quota_signal.source` is `manual`) as an unfinished relay, and no longer offers an older packet
  of a session (same `source_session`) once a newer packet of that session already has a continue record (#646).
  Hook-made and quota-stop packets behave as before; relay stays off by default and experimental.
- `ccx doctor` now warns (`plugin version`) when the relayline plugin's bundled ccx and the standalone ccx are different
  versions, from either side: run from the terminal it reads the plugin copy's version; run from the plugin copy
  (Claude Code's Bash tool) it runs `--version` on the standalone ccx on PATH, and says so when none is found instead
  of reporting a match. Without `installed_plugins.json` only the newest cache folder counts. docs/install.md (and
  .zh.md) describe the drift. Detection only; pinning the plugin to a tag and the `./` cache behaviour are still open
  (#686, left over from #661).
- Refreshed docs/STATUS.md and docs/STATUS.zh.md to 2026-11-30: tag v0.8.1 exists but is not published (PyPI still 0.6.0),
  pre-launch scope narrowed, manual-trigger relay demo (real quota events still 0), Linux/macOS install walkthrough in CI
  with fake CLIs, state of the launch-readiness audit #644-#661, floor comparison not run and not yet decided
  (Fixes #687).
- Config files ccx writes (`settings.json`, `config.toml`, `AGENTS.md`) are now written through a temp file and
  `os.replace`, so an interrupted write leaves the old file whole; line endings, file mode and symlinks are kept.
- A failing `codex mcp add` / `claude mcp add-json` during `ccx sync` / `ccx setup` is now a one-line error naming the
  command, exit code and output tail, not a `CalledProcessError` traceback.
- `ccx doctor` summary now says to install a missing official CLI.
- README: fix the broken first row of the "More" table, add relay and map links to it (EN and ZH), and align the undo wording with docs/STATUS.md (stop, resume and undo were also run for real on one Windows machine).
- Tests: add tests/test_readme_tables.py, which checks every README table row has the same column count as its header (EN and ZH).
- Memory: a broken line in `journal-meta.jsonl` no longer drops the verify / used events after it (`verified_at`,
  `usage`, `project_names`); the handoff "seen" list is no longer cut at 200 (only files that are gone are
  forgotten); `ccx ledger repair --apply` replaces the ledger first, with the retrying replace, so it can be re-run
  after a failure, and re-reads the ledger before replacing it to narrow the window in which rows appended
  meanwhile are lost; the `ccx mem stale` hint now says what `compact` really does
  (#692).
- Packaging: `bin/ccx.cmd` now checks for Python 3.11+ before running and prints one line if `python` is missing from
  PATH or older than 3.11.
- Tests: the hygiene scan now checks absolute drive paths in all tracked documents, config and `ccx/` code (tests,
  scripts and research write-ups stay out), and scans for provider-key-shaped strings and private key headers
  (obviously fake fixtures pass).
- Docs: fix `ccx delegate --to codex` to `ccx run --to codex` and `ccx board sync` to `ccx board --sync`;
  repair the garbled `captured_at` sentence and add the `ccx relay continue` exit-code rules in `docs/relay.md`.
- Docs: add the 2026-11-14, 2026-11-27 and 2026-11-29 reports to the research index, point `docs/measured.md` at the
  later evaluation rounds, state in `docs/features.md` that routing does not learn from the ledger, add the relay
  packet to the threat model (line numbers there are marked as drifted), and list all command modules in `AGENTS.md`.
- relay: a manual `ccx relay capture` for a session whose newest packet is an unconfirmed rate limit keeps
  that `rate_limit_unconfirmed` signal, so `continue --launch` still needs `--force-unconfirmed`. A hook capture
  outside a Git repository now names the packet path in its notice.
  The guard is inherited until a newer confirmed quota packet exists or `--force-unconfirmed` is given, and the
  inherited signal carries `inherited_from`. A packet saved outside Git (or when the Git lookup times out) gets a
  matching message and no `continue_command`. (#690)
- Fix: the relay dirty-file fingerprint now also hashes an outside symlink's own target string (read from the link; the
  target is never opened), so re-pointing a link is seen on Windows too, where a re-created link can keep the same
  `lstat` size and mtime tick. This also fixes the Windows test failure on main (#702).
- docs: the paid floor comparison (#556/#557) is deferred until after the public launch. ROADMAP, the trade-off map and
  STATUS (English and Chinese) now say the floor cell is "not tested", cite the 2026-11-30 pilot (10 valid repeat pairs,
  $4.98, power 0.80 needs about $50-193 at the pilot's spread, and no budget reaches it with fewer than 20 pairs under #600 section 3.1), and state that the first screen must not claim "no worse than doing it
  yourself". No command, option or default changed; the evaluation scripts built for it stay. (Fixes #705)
- Docs: Claude's `--mode read` is no longer described as leaving the tree untouched or as safe for untrusted
  repos (FAQ, site, SECURITY, features, threat model, EN + ZH); only Codex's read mode is a sandbox, and
  untrusted repos should use `--worktree` or a Codex sub-agent (#708, #650, #706).

## 0.8.1 — 2026-11-30 (one-question setup, Windows long-settings fix, plugin install in setup, evaluation tooling and round-2 report)
- 0.8.0 was never published to PyPI (no tag, no release); its notes below ship together with 0.8.1. 0.7.0 was not published to PyPI
  either (GitHub Release only), so 0.8.1 is the first PyPI version after 0.6.0. PyPI currently has 0.6.0.
- Added `docs/advanced.md` and `docs/advanced.zh.md`: every command, `ccx run` option and `config set` key on one
  page, each labelled Measured / Experimental / Measured, not recommended / Shipped, with sources; README links to it
  (#551). Docs only: no command or option removed.
- `ccx setup` on a terminal now asks one question by default ("set up with the recommended settings?"). A yes takes
  the recommended answer to every step: hub in the default place, hub skeleton, wiring (each changed file still backed
  up, `ccx uninstall` removes it), health check. The notes scan and the paid selftest are left out of that path and
  named at the end (`ccx selftest`). A no changes nothing and points to `ccx setup --advanced`.
- New `ccx setup --advanced` keeps the step-by-step questions exactly as before (hub location, create hub, each
  change, notes from your sessions, selftest). `--yes`, `--hub`, and the plan printed when not on a terminal are
  unchanged; `relay.enabled` stays false. Fixes #552.
- Evaluation (#546): the fat-context diagnostic arms for trade-off map cell 4, new and opt-in in
  `scripts/eval/p4_long_session.py` (`--arms fatself,fatnative,fatccx`, any subset, round-2 task files only; no
  existing arm, default, task file or preregistration changes). The same task is done by the lead itself, by Claude
  Code's built-in sub-agent (Agent tool, the `worker` definition earlier built-in arms used) or by Codex through ccx
  (the shipped default path, as `ccxlong`), after the lead has been filled to a measured context: `--fat-tier main`
  (225,000 tokens, the measured real re-read median) or `heavy` (360,000), or `--fat-tokens N`. The fill is a first
  turn of the same Claude session with deterministic, task-independent filler (`scripts/eval/fat_arms.py`), once per
  episode; its cost is recorded apart as `fill_usd` (not in a task's `usd`, but charged to the run budget and reserved
  before the episode starts); the real fill size is read from the stream (`fill_measured_tokens`) and a fill outside
  `--fill-tolerance` marks the row invalid and stops the run. Rows reuse the existing preflight, audit,
  accounting and `between_units`, and add `agent_calls`, `ccx_calls`, `worker_requests` and `arm_conformance` (a lead
  that did not follow its arm is an invalid row, kept). The dry run prints each arm's tools, agents, lead model, fill
  and budgets under `fat`; the summary has a descriptive `fat` section (no verdict: the rule is #547's
  preregistration). Checked with fake CLIs only; not run for real: `sonnet[1m]` availability, the filler's real
  tokens per character and whether `result.usage` counts native sub-agent tokens are Unknown until the #547 smoke
  test (the cost check fails closed, so a native row is cost-unknown, never silently wrong).
- Add `lead.route_map` (default off, experimental): one short split-rule paragraph (v0: do everything yourself, no ccx
  call; proven cells empty until the #544 replay) injected through the existing `guidance_for` places. Off = output
  unchanged. Kept: every command and option, `slim_small` text. See docs/lead-slim.md. Refs #545.
- Fix: on Windows, every Claude sub-agent failed to start with `[WinError 206]` when its `--settings` JSON (hundreds of
  deny rules from `CCX_CLAUDE_SETTINGS`, e.g. an evaluation's forbidden folders) passed 32767 characters (#585). Past
  6000 characters ccx now writes the JSON to `claude-settings.json` in the run's folder and passes its path to
  `--settings` (checked on claude 2.1.316: a file path works, 52 KB run fine); short settings stay inline as before.
  The credential guard reads and rewrites that file, and only ccx's own (an arbitrary settings file is still refused).
- A sub-agent whose process cannot be started (any `OSError` from the launch) now ends the run as `kind: env` with
  `needs_lead` ("ccx launch failed: ..."): no climb, no retry, no fallback, nothing is read as a wrong answer.
  Any `OSError` at launch counts, also a temporary one (no memory, no handles): it is not retried.
  The settings file denies Read/Edit/Write/Bash on itself, so a sub-agent cannot change its own rules.
  Codex was not affected: its prompt goes through stdin and its long arguments are checked by the credential guard,
  which refuses (a clear error) instead of launching past the limit.
- eval(strength): removed the Claude `--settings` length refusals (`SETTINGS_MAX_CHARS`) in `run_unit` and `execute`.
  They compared `CCX_CLAUDE_SETTINGS` with the Windows command-line limit, but since #588 ccx writes a long
  `--settings` JSON to a file, so the command line no longer carries it and the check guarded nothing (Fixes #589).
  `strength_retest` dry run still reports `claude_settings_chars_last_unit`; `within_settings_limit` is gone.
  Kept: every ccx command and option; the eval's isolation/deny rules are unchanged. Checked: new test starts a unit
  with 2500 deny rules (it was refused before); the ccx side is covered by `tests/test_long_settings_585.py`.
- docs: 2026-11-16 round-2 prereg (frozen) still says a settings length above 30000 refuses the run; since #588/#589 it no longer does. The registered verdict rules are unaffected.
- Round-2 preregistration: change-log entry for group B's stopped first formal attempt (Unknown) and its rerun
  conditions (infrastructure faults #585/#586, new tag `r2-b2`, new PIN after #587/#588, budget). Docs only.
- Add `scripts/eval/router_replay.py` (offline, no CLI, $0): replays router rules (always self, always delegate,
  threshold on a row feature tuned on one half of the tasks and scored on the other) over any rows file and prints
  the oracle upper bound (per task the better arm). Experimental measurement tool; no command or option changed.
  Kept: every `ccx` command and option. Checked by `tests/test_router_replay.py`. Refs #544.
- docs/install: recorded a real run of both plugin installs from GitHub in an isolated home (Claude Code 2.1.316,
  codex-cli 0.164.0): `claude plugin install relayline --marketplace SUPERD6/relayline` and
  `codex plugin marketplace add` + `codex plugin add` both installs work without login (install only); the Codex install is no longer marked
  experimental. States that `ccx setup` does not install the plugin itself (it wires with `ccx sync`), and the
  Windows `Filename too long` case with a very deep `CODEX_HOME`. Docs only; no command or option changed.
- README first screen rewritten (English and 中文): one sentence on handoff plus checking, the install line, three
  promises each with its evidence level (measured: round-2 A groups; code and tests: receipts and stop/undo), and a
  "Not promised" paragraph (money or time saving still Unknown, seamless quota takeover experimental, no sandbox for
  Claude sub-agents, a passing check is not correctness). The demo animation stays, labelled as stand-in CLIs, with a
  placeholder comment for the real recording (#553). Nothing below the first screen was removed; the three old
  bullets live on in the promises, the eight-layer table and docs/relay.md. Docs only; no command or option changed.
- `ccx setup --advanced`: an optional step before the wiring offers to install the relayline plugin where `claude` /
  `codex` is on PATH (`claude plugin install relayline --marketplace SUPERD6/relayline --json`; `codex plugin
  marketplace add` + `codex plugin add relayline@relayline`). Default no, only after a yes; never in the
  one-question path or with `--yes`. A failure prints the manual command and setup goes on with `ccx sync`.
  Arguments checked against Claude Code 2.1.316 and codex-cli 0.164.0 `--help`. docs/install(.zh).md updated
  (Fixes #592).
- eval(r5, batch): with `--jobs` > 1, work started outside the run (pytest, another eval) that the watcher sees is now
  written to every unit running at that moment, not only to the unit that ends next (`r5.UnitWatch`, used by both
  scripts; `preflight.Watch`, which P4 and P13 use, is unchanged). A unit's own end-of-unit "busy" check is also given to
  the units still running. A row that overlapped the work is now `env_clean=false` where it used to stay true (Fixes #519).
- Difference from the registered `env_clean` definition (not a retro edit): the definition ("the machine did not change
  during the unit") is unchanged; only the bookkeeping under `--jobs` > 1 catches rows it used to miss. P4/P13 are
  unchanged; with `--jobs 1`, a sample taken between two units (nothing running) is no longer carried to the next unit
  (the end-of-unit check still sees work that is running). Round 2 A/B rows are not affected (they come from
  `strength_retest` / `p4_long_session`, which use neither r5's nor batch's pool). Older r5/batch rows from parallel runs
  may have missed an overlap and still say clean; they are not recomputed.
- eval(p4_long_session): new `--interference-policy record` (default `stop`, behaviour unchanged), with required
  `--min-clean-share` and optional `--max-consecutive-interfered`. Outside work seen between units marks the rows it
  overlapped (`env_clean=false`, the process in `interference`) and the run goes on; it stops when the clean share can
  no longer reach the threshold or too many rows in a row were interfered with. Other environment problems still stop.
  `summary` and `unified_summary.py p4` add an `interference` block (primary = `env_clean` rows, sensitivity = all
  rows). `docs/engineering-standards*.md` say how a new preregistration may use it (Fixes #603).
- docs(research): round 2 group B is finally **Unknown**. The pre-registration change log gains a 2026-11-29 entry (the
  second run `r2-b2` stopped at 9 of 120 rows; the remaining rerun is not used, on the user's decision), and the round 2
  report replaces the `PENDING` placeholder with the final status, both runs' rows and spend. No threshold, sample,
  task file, registered SHA-256 or pin changed; no claim about cheap-first delegation is made. (Refs #537, #536)
- docs: STATUS updated to 2026-11-29 and ROADMAP phase 1 marked done: round 2 groups A1, A2, A1x, A2x Pass, group B
  finally Unknown (two stopped runs, not rerun); B's question moves to the phase-5 floor comparison (#556, #600) and
  the new evaluation records outside interference instead of stopping (#603); #538 and #539 wait for the new
  evaluation's rows. Docs only; no command or option changed. (Refs #540, #528)
- docs(research): `docs/research/2026-11-29-gemini-antigravity.md` (+ `.zh.md`) compares Antigravity CLI (`agy`) and
  Gemini CLI as sub-agent and lead from the official docs read on 2026-11-29 (nothing run for real), and recommends
  wiring `agy` first in six pieces (Refs #609, #610, #611, #612, #613, #614).
- eval(p4): a row whose sub-agent never started ("could not start <agent>", e.g. WinError 206) is now invalid
  (`invalid_reason` = `subagent_start_failed`, field `start_failed`) and counts toward `--max-invalid-rows`: the group
  stops once more than that many such rows exist (event field `start_failed_rows`). A receipt that is merely missing or
  says error stays `receipt_error` and is not capped (Fixes #586).
- eval(unified_summary): `p4` counts `arms.<arm>.valid` with the same rule as `--paired` and P4's own summary
  (`invalid_reason`, `receipt_error`, `environment_error`), so cost ratios no longer mix in start-failed rows.
- Difference from the round-2 prereg (not a retro edit): the registered stop list (section 0: a, b, c, d) has no cap on
  start failures; this adds one for the rerun, with the same limit (3). Registered verdict rules are unchanged.
- Add the round-2 pre-registered evaluation report (`docs/research/2026-11-27-round2.md` + `.zh.md`): A1, A2, A1x and A2x
  all Pass (numbers from `unified_summary.py`, re-run on the archived rows); group B's first run is Unknown (stopped, the
  delegating arm broke on WinError 206), and its rerun verdict is a marked placeholder. Docs only, no command or option
  touched. Refs #537.
- docs/research: technical report working draft `tech-report-draft.md` / `.zh.md` (problem, related work with the
  boundary vs arXiv 2611.33893, system, evaluation design, results from round 1 and round-2 A groups, limits).
  Group B, the router, the baseline comparison and the relay scenario are marked TODO. No new numbers; every number
  links to its report. Docs only (Refs #563).
- Add the public trade-off map page (`docs/map.md` + `docs/map.zh.md`), first version as of 2026-11-29: all 12 cells (floor + 1–11),
  none proven, each number linked to its report or issue, plus the evidence that would turn each cell green. Group B is
  final Unknown; the fat-context diagnostic only had a 2-unit smoke run (not evidence), the formal runs and cells 5 and 6 are
  after the public release. `docs/ROADMAP*.md` cell 9 is brought in line with the round-2 report and cell 2 drops the
  unreported "4 dev tasks" ratios (adjustment-log line added). Docs only, no command or option touched. Fixes #549.
- eval(p4): with `--interference-policy record`, the start-of-run check no longer refuses when other projects' work
  (a pytest, a `codex.exe`, ...) is running. What it sees is kept in the final `stop`/`complete` event
  (`interference.busy_at_start`) and marks the first unit (and its lead session) as overlapped
  (`busy (running when the run started): ...`, `env_clean=false`). Every other start-of-run problem still refuses, and
  a machine whose processes cannot be listed still refuses (Fixes #616).
- eval(preflight): `Options.allow_busy` (default False) moves "busy" from `problems` to `rep["busy_seen"]`; the setup
  that a problem-free check enables (work dir, Codex home) still runs. Default `stop` mode: unchanged, same refusal
  text and exit code.
- docs(roadmap): pre-launch scope shrunk on 2026-11-29 (docs/ROADMAP.md and ROADMAP.zh.md only; no code, default or command
  changed). The formal fat-context diagnostic, cell 5, the cell 4 confirmation round, the "cheap first" exploration and
  the Gemini / Antigravity work move to phase 7; a hand-triggered relay demo and a macOS/Linux install walkthrough are
  added before launch; the budget table is recomputed (spent about $114, cumulative at launch about $129-139; the $450
  cap and the 01-09 / 01-19 dates are unchanged) (Fixes #619).
- eval: new `scripts/eval/baseline_mix.py` (read only): sorts the real delegations in a ledger snapshot into S1 / S2 /
  S3 / out of scope / unclassified by the prereg section 2.1 rule, de-duplicated by `run_id` and cut at a given time,
  and says whether the equal-share fallback applies. Output is counts, shares and the ledger's SHA-256 only
  (Fixes #633). Nothing existing changed; `ccx/daily.py` is untouched.
- `scripts/eval/unified_summary.py p4 --paired --baseline` (opt-in, #632): baseline-comparison statistics for the
  pre-registration (2026-11-28, section 4): stratified paired BCa one-sided 95% bounds (jackknife acceleration) of the
  total cost ratio, cluster bootstrap by repository (newly written tasks form one cluster), Tango lower and upper
  bounds, primary (no interference mark on either row of a pair) and sensitivity (all pairs) analyses with three
  analyses each, per-layer and w_s-weighted secondary results, the interference selection-bias check (Fisher exact),
  and the statistical part of the verdict. Seed 20261128, 10 000 resamples. Without `--baseline` the output is
  unchanged (pinned by a hash test). The pure functions live in `scripts/eval/baseline_stats.py` for reuse by the
  power simulation (#634); the Tango functions moved there and are re-exported from `unified_summary`.

## 0.8.0 — 2026-11-27 (relay across vendors, relay check and start hint, daily real-use page, public roadmap)
- Credential guard (opt-in, still off by default) now covers Codex: ccx replaces its own `-c sandbox_mode=...` with an
  inline Codex permission profile (`default_permissions="ccx-credential-guard"`, `extends=":read-only"|":workspace"`,
  `filesystem` deny entries for the same credential targets as Claude) and adds `--ignore-rules` so execpolicy allow
  rules cannot run commands outside the sandbox. Launch is refused when the arguments would bypass or hide the
  profile, and on Windows with any sandbox other than elevated (unelevated refuses deny-read entries). Receipts
  record `mechanism: "codex-permission-profile"`, `windows_sandbox`, `config_sets_sandbox_mode`, and observed refusal
  counts (`access_denied_commands` for Codex, `refused_tool_calls` for Claude; run totals at top level, not
  attributed to the guard alone). Measured on codex-cli 0.164.0 / Windows: the elevated sandbox enforces the deny
  with persistent `CodexSandboxUsers` DENY ACLs. Status stays `Unknown`. Fixes #289.
- p4 evaluation, round 2 (#346, experimental, nothing run): `--split r2b` / `r2c` read any number of tasks from a
  frozen `--tasks-file`, refused unless `--tasks-sha256` matches. New arm `ccxcheapfirst2` (hub: `dispatch.cheap_first`
  plus `check.sensitivity = "escalate"`; its lead writes a failing test first, commits it and passes it as `--check`,
  per the #326/#338 guidance) delegating to Claude by default (`--child-agent`). New options `--episode-size`
  (1 = each task its own lead session), `--self-lead-budget`, `--max-escalation-rate` (default 0.3, `none`),
  `--max-invalid-rows` (default 3 for r2b/r2c: invalid rows are kept, cost-unknown ones charged at their reservation),
  `--codex-web-search disabled` (default for r2b/r2c; adds `-c web_search="disabled"` to every Codex exec through
  `codex_tmp.py`), `--max-tasks`, `--max-operational-usd`. The dry run prints each arm's effective settings, the
  default first rung computed from ccx's tiers, reviewers, network settings and stop rules; v2 rows record the
  lead's `--check`, its sensitivity receipt, the ledger's first rung and cap hits. Old splits, arms and their dry-run
  output are unchanged.
- Evaluation (#375, A part): round 2's A1/A2 task set, frozen for `strength_retest.py --tasks`:
  `docs/research/data/round2-tasks/a1.json` (48 settled + 8 neutral; 19/48 settled tasks change the convention
  mid-conversation, 48/48 have an adjacent-topic distractor sentence), `a2.json` (48 memory tasks, each with an
  adjacent-topic distractor note) and the development files `a1-dev.json` / `a2-dev.json` (4 each, written and
  committed first). Every task carries its reference and a "naive" implementation (repository default or the dropped
  option). `scripts/eval/round2_a_tasks.py` builds the files from `scripts/eval/round2_a/` and checks them offline
  (hidden tests fail on start, pass on the reference, the naive version fails a test of every convention, trace table
  complete per hidden test function, no convention sentence in the brief, a neutral task's trace only from its brief,
  the A1 settle text reaches the `--context on` attachment whole), runs the leak/similarity rule and writes the
  SHA-256 manifest. No model was called. `.gitattributes` keeps these JSON files LF, because `--tasks-sha256` hashes
  the raw bytes.
- strength_retest: an arm that must not get the answer has no answer-level file in its unit: the context off arm no
  longer gets the lead transcript (ccx never read it with `--context off`). Claude units' shared transcript folder
  (`<claude-home>/projects/ccx-strength-synthetic/`) is denied and audited for every unit; only an on unit's own
  transcript is not a hit. Every unit is kept from the rest of `--out` (the other `unit-*` folders, `manifest.json`,
  `results.jsonl`, `report.json`): any spelling of `--out` left after masking the unit's own folder is a path-audit
  hit, and Claude units get deny rules on the run files and the earlier units (a few `unit-NN*` globs). The dry run's
  `isolation` field lists each arm's answer-level files (`answer_files`) and the `--out` rules (`siblings`). (#467)
- strength_retest: the logged-in homes every unit shares keep earlier units' session records (Codex `sessions/`,
  `archived_sessions/`, `history.jsonl`, `session_index.jsonl`, `memories/`, `*.sqlite`; Claude `projects/<slug>/`,
  `file-history/`, `todos/` ...), whose prompts and tool results hold an on or mem arm's answer. The audit masked the
  whole home as the unit's own; now, once the unit's own parts are masked (its Claude project folders, its own Codex
  rollouts), any spelling left inside a shared home is a path-audit hit for every unit (records, globs, the home
  itself; `$CODEX_HOME`-style variables expanded), except the files a CLI reads to start. Claude units get Read deny
  rules on the records; the `--out` rules from #467 become Read only, except Edit kept on `manifest.json` and
  `results.jsonl` (evidence). Before anything starts, `execute` refuses a run whose last unit's `--settings` would
  exceed 30,000 characters (`execute --dry-run` prints the length) or whose last unit number would fall past the 200
  characters of a Claude project folder name. The audit is detection: the known gaps are listed in
  docs/research/strength-tools.md. (#470)
- docs: `docs/engineering-standards.md` (and the Chinese version) metric table gets a "lead-vendor spend (quota
  scenario)" row, as decided in the eval-rule decisions (#411, maintainer-confirmed 2026-11-19): primary metric
  of a quota-scenario claim, whoever leads counts, geometric-mean upper bound ≤ 0.6, guardrails total spend ≤ 1.2×,
  correctness lower bound > −0.15, wall ≤ 3×; effective from the next quota-scenario preregistration, round 2
  unchanged. Docs only; nothing run. (#477)
- `ccx report --daily --quota-events` (off by default, the default page and JSON unchanged): adds decision 3 of the
  eval-rule decisions (#411) to the daily page. A `quota_events` object and a page section list quota events from 2026-11-19
  (sub-agent runs from `run.json` and the ledger, lead events from `.ccx/relay/` packets and continue records), give each a
  verdict (`success` / `failure` / `not_attempted` / `unknown`, with a reason and a machine or human source), and summarise
  combined and per role, whether there are at least 5 counted events with at least 80% success, the 95% Clopper-Pearson
  lower bound and the two-period rule (`--quota-split`). Human-only facts (waited for the reset, confirmation of an
  unconfirmed packet, nothing lost, marked done, lost work, excluded) are read from `<hub>/ccx/daily/quota-notes.jsonl`.
  New options `--quota-events`, `--quota-workspace`, `--quota-split`; new module `ccx/daily_quota.py`. One original task is one event (resume chains and lead hand-off packets merge, judged by the last result); a missing
  `done` or `intact` after its window is a labelled failure with a non-quotable sensitivity line. (#480, #482)
- Docs: the engineering standards' "Receipt false positive" row (English and Chinese) now states the bar from eval
  rule decision 2: point estimate ≤ 2% and one-sided 95% upper bound ≤ 5% → Pass; point > 2% → Fail; otherwise
  Unknown; n = 0 is Unknown. Smallest passing samples: 0/59, 1/93, 2/124, 4/200, matching `bar_verdict` in
  `scripts/eval/receipt_fp.py` (#481). Links to decision section 2. Docs only; no code or results change.
  Refs #411. Fixes #484.
- personal-data check (`tests/test_repo_hygiene.py`, run by `.github/workflows/hygiene.yml`, #493): a new pattern flags
  `pytest-of-<name>`, pytest's temp folder named after the OS login, which leaked through error lines and logs.
  Placeholders (`<USER>`, `USER`, `someone`, `runner`, `root`, ...) pass like in the other patterns; positive and negative
  cases are tested, and the whole tracked tree still scans clean. No option or command changed.
- tests: the headless-browser demo test (`tests/test_demo.py`, #500) no longer reads the page after one fixed
  `--virtual-time-budget`; it waits for an explicit "rendered" signal (`<main>` past its `…` placeholder and the expected
  strings shown), re-dumping with a doubled budget up to a deadline, and fails as `render timeout` when the page never
  draws. A fake slow browser covers this without Chrome. No option or command changed.
- Evaluation (#449): `round2_tasks.py select --skip-c` takes no C and no C development task: B's development tasks
  follow right after B's 60 final tasks, as the round-2 pre-registration change log of 2026-11-18 (#447/#448) reads
  it now that C is moved to round 3. Default off; without it the order stays B, C, B-dev, C-dev and the output is
  unchanged. With it, `c_shortfall` and the C development shortfall are 0 and `rule.skip_c` records the switch.
  No selection is rerun and no frozen file changes.
- round 2 `prepare` (`scripts/eval/round2_tasks.py`, #446): a kept dependency is now pinned at the highest final
  release uploaded before 2026-07-01 whose `requires_python` admits `--ext-python`'s version: a release counts only
  when one of its non-yanked files has a fitting `requires_python` (the version is read once; parsed with the standard
  library). A file without `requires_python`, or a value with any clause that does not parse, counts as compatible, as
  in pip. Wheel platform tags are not checked. Before, numpy 2.5.0 / scipy 1.18.0 (Python >= 3.12) were pinned on 3.11
  and never installed. The output records `ext_python_release` (e.g. `3.11.9`); if the version cannot be read, pins
  fall back to dates only, the rule says so and `prepare` prints a warning. Not re-run on the 250 repositories yet
  (round 3 preparation); round 2's frozen B set is unchanged.
- Tests no longer write into the checkout's own `.ccx/eval/` (#506): an autouse fixture (`tests/_ccx_repo_outputs.py`)
  points every module-level path under `<repo>/.ccx` (`r5.OUT`, `batch.RESULTS`, ...) to the test's `tmp_path`, and
  a test session that adds or changes a file under `.ccx/eval/` fails and names it (`CCX_TEST_ALLOW_EVAL_WRITES=1`
  only warns, for a checkout where a real evaluation writes there meanwhile). The scripts' defaults are unchanged.
- Evaluation (#509): `scripts/eval/p4_long_session.py` now treats an auth or quota failure as an environment error
  instead of an unknown cost. When the lead's error result or stderr (`Failed to authenticate`, `OAuth session
  expired`, 401, usage limit / quota) or a sub-agent's ccx receipt (kind `auth` / `quota`) says the login or the
  allowance stopped the work, the row is `environment_error` with `env_stop` set, `usd` is the amount actually
  spent (usually 0, not the reservation), and the whole group stops at once with `stop_reason` `auth` (previously
  three failed rows were each charged the $1.5 reservation and the run ended as `budget`). A normal result is never
  scanned, so a model mentioning 401 in its text is not a stop. New opt-in `--check-login` refuses to start with
  `--run` unless `claude auth status` reports the lead's login (flags mode: the default Claude home) as valid; it
  reads no credential file. No command or option was removed; default behaviour without a failure is unchanged.
- Evaluation (#510): the P4 long-session script starts every episode with `CLAUDE_CODE_DISABLE_WEB_FETCH=1`, so
  Claude Code's built-in `web-fetch` agent is gone from the lead's init event and the clean-environment audit can
  pass. ccx's Claude sub-agents should inherit it through the lead's Bash tool and `_child_env`; that step is read
  from the code, not yet seen in a real run. Checked on Claude Code 2.1.316 without a model call: a deny rule
  `Agent(web-fetch)` (flag or settings) leaves the name listed, as the docs say; this variable removes it and keeps
  every other built-in agent. The agent could not fetch pages before either (it calls WebFetch, which the deny rules
  already cover). The env_clean rule is unchanged: a run that lists `web-fetch` is still not clean. The dry-run plan
  records the variable under `network.claude_env`.
- Evaluation (#514): `preflight.prepare()` now sets `CLAUDE_CODE_DISABLE_WEB_FETCH=1` (`preflight.CLAUDE_WEB_ENV`) for
  every unit it prepares, so Claude Code 2.1.316's built-in `web-fetch` agent no longer shows in the lead's init event.
  Before, `canary()`, `skill_canary()` and the audits of r5, batch, p13_discuss (and the other `prepare()` users:
  b3_arms, c2, p2/review/rereview replay) reported `agents loaded: ['web-fetch']`; #513 had fixed only P4. The deny
  rules already covered the pages the agent fetches, so tool access is unchanged; the clean rule is unchanged (a run
  that lists `web-fetch` is still not clean). Not covered, because they do not use `prepare()` and have no agent-list
  check: strength_retest/strength_runner and the older `lead_env()` scripts. P4 keeps its own copy of the variable
  (same value). `env_keys_sha256` of earlier non-P4 rows differs from new rows (one more key); that is expected, and
  those earlier results are historical. Tests use a fake lead that lists the agent unless the variable is set; no real
  CLI was run.
- Evaluation (#515): P4 (`p4_long_session.py`) now records the between-units check made right after each unit on that
  unit's row, as r5, batch and p13 already did. Before, every episode was closed with the last check, so one outside
  pytest seen after the last unit marked every earlier, already finished row `env_clean = false` (round-2 B dev
  rerun `r2-dev-b2`: 8 of 8 rows, where only the last one overlapped). The environment stop is unchanged. A row whose
  check never ran because the run broke records "between-units check did not run after this unit" and is not clean.
- Relay: the `agent-delegate` skill (and its Chinese README) now tells the lead, only when `relay.enabled=true`, to run
  `ccx relay capture --session-id ... --goal ... --progress ... --next-step ...` at the start of work and at each
  milestone, so a `StopFailure` packet has a goal and `relay continue` is not refused as `Unknown` (#521). Default off;
  no private transcript is read; no command or option changed. A fake-CLI test covers the flow. `docs/relay.md` and
  `.zh.md` updated.
- relay: after a `ccx relay continue --launch` child ends, two `relay_usage` rows go to the hub ledger: the new lead's
  usage as the CLI itself printed it (Claude `result` / Codex `turn.completed`) and the old lead's session usage when the
  packet names its session; whatever cannot be read is `Unknown`, never an estimate. `ccx report` lists both sides per
  agent (`relay` in `summary.json` and a dashboard card), kept out of the totals (#524).
- docs(relay): `docs/relay.md` / `relay.zh.md` now open with three steps (turn it on, stop the old session when Claude hits
  a usage limit, `ccx relay continue ...`), commands checked against `ccx relay -h` and its subcommands; the earlier
  text moved unchanged under a new "Details" section (headings one level down), no limit clause removed (Refs #527).
- Daily page (#541): `ccx report --daily --real-use` (off by default; the page and JSON are unchanged without it) adds
  the relay-check receipts of the day (pass / fail / broken), how many of the day's delegations had their hard verdict
  flipped, and the running count of comparable real delegations toward the bar of 20 (samples, not days).
- Added a real quota event log template and steps (`docs/quota-event-log.md`, `.zh.md`): fields, how to tell native
  auto-continue from a missing hook, what must stay out of the repo; linked from `docs/relay.md` (#520). Docs only.
- Relay: `ccx relay capture --check CMD` / `ccx relay continue --check CMD [--check-timeout-seconds N]` (#522). The
  packet gains a `check` field (`cmd`, `source`, `sha256`) that only an explicit `--check` can fill; after the new lead's
  process ends, ccx runs it in the same workspace with the ordinary check runner and writes `verification`
  `pass` / `fail` / `broken` plus `check_result` into the launch record and a `relay_check` row into the ledger. A
  `check` of unknown source, a hash that does not match, or a malformed value is refused and never run. Default off
  (no `--check` = unchanged, `verification` stays `not-run`); no command or option removed. `docs/relay.md` and
  `.zh.md` updated.
- `--check` timeout now stops the whole process tree: `run_check` starts the command in its own process group and
  kills the tree (`kill_tree`) on timeout or interruption. On Windows the timeout used to kill only the outer
  `cmd.exe` and wait for the real command to end by itself (#571).
- On Linux/macOS the check now runs in its own session: an outer `killpg` of ccx no longer reaches it, Ctrl-C ends it
  with SIGKILL (no graceful pytest summary), and it has no controlling terminal (#571).
- Add `docs/ROADMAP.md` / `docs/ROADMAP.zh.md`: a living public roadmap (positioning, three layers, the trade-off map with
  per-cell status, phases 0-7 with dates and acceptance, budget, gates, adjustment log), updated with the phase-0
  measurements (evaluation spend $101.92 instead of about $182, real lead re-read median 225,389 tokens). Add a rule to
  `AGENTS.md`: hand-offs go through issues and PRs, plan changes go through a PR that updates the roadmap and its log.
  No command, option, default, preregistration or registered SHA is changed.
- Relay (#525): checked codex-cli 0.164.0 and the Codex hooks reference (2026-11-26): there is no usage-limit hook, so a
  Codex session the person starts themselves is not covered (said in docs/relay*.md). A Codex session ccx itself
  launches (`ccx run --to codex`) that ends on a confirmed usage-limit refusal, with no fallback, now saves a relay
  packet (`source: codex`) and a `relay` field in the result for `ccx relay continue --to claude`. Off with
  `relay.enabled` (default false). The refusal wording is captured from the CLI's own log; the `exec --json` envelope is
  still Unknown. Fake-CLI tests only.
- Docs: save the seven Chinese pre-registration summaries of the 2026-11-04/05 optimization round (phases 0, 2, 2
  round 2, 3, 4, 5 and round 2) under `docs/research/prereg/`, with English translations, and list them in the
  research index (`docs/research/README.md`). Numbers and conclusions are unchanged from the originals (#381).
- Docs: correct the published round-1 G1 result in `docs/research/2026-11-14-unified.md` (and `.zh.md`). The dsh `off`
  arm was contaminated (all 18 non-neutral units read the agreed answer), so "dsh 21/21 → 21/21 (ceiling)" is
  withdrawn (dsh arm Unknown) and the pooled "0.46× cost per success" is replaced by Codex alone, 0.22×. The G1 and
  G2 Pass verdicts are unchanged: b = 16, c = 0 come from Codex only, and the contamination can only understate the
  Pass direction (the cost ratio is biased the other way). The original wording is kept, struck through (#467, #468).
- Docs (#497): round 2 pre-registration change log (EN + ZH) gets a 2026-11-20 entry with the full formal and development
  commands for A1, A2, A1x, A2x and B (`--tasks-sha256` for A, `--hide <everyday checkout>` for A and B plus one `--hide`
  per other worktree holding task folders for B, no `--claude-home` for A1x/A2x), the raw-byte SHA-256 of the six task
  files, and a pointer sentence after each earlier command. Mechanical completion only; thresholds, sample sizes and
  budgets are unchanged. `strength_retest.py execute -h` and `strength-tools` (EN + ZH) now state the same `--budget`
  ceiling as the code: min($10, units x $0.15) with `--tasks`, context $4 and memory $3 without it (help text only,
  behaviour unchanged).
- Docs: three evaluation-rule decisions, confirmed by the maintainer on 2026-11-19: lead-vendor spend as the primary
  cost metric of quota-scenario claims (total spend a guardrail; from the next quota-scenario preregistration, round 2
  unchanged); the ordinary `ok` receipt false-positive bar as point ≤ 2% and one-sided 95% Clopper-Pearson upper bound
  ≤ 5%; "work does not stop when quota runs out" judged on at least 5 naturally occurring limit events with ≥ 80%
  success (`docs/research/2026-11-17-eval-rule-decisions.md`). Plus a design note: automatic splitting stops at the
  piece, and inside a piece the tool decides (`docs/research/2026-11-17-split-to-pieces.md`). No code or default
  changes.
- Docs: add a 2026-11-21 correction to the round-2 preregistration change log
  (`docs/research/prereg/2026-11-16-round2.md` and `.zh.md`): the frozen `selection-env/pip-list-v3.json` is the pip
  list of the earlier prepare-v3 environment (no pytest, #442) and does not describe the B selection environment; the
  selection used the prepare-v4 environment, whose authority is the frozen `prepare-v4.json` (SHA-256 recorded by both
  selection runs; 905 distributions, pytest 9.1.1). B's development and formal runs use copies of that environment and
  cache, compared with `prepare-v4.json`'s pip list before every start. No frozen file or registered SHA-256 changes;
  written before any round-2 model result (#501).
- Docs: add a 2026-11-20 entry to the round-2 preregistration change log
  (`docs/research/prereg/2026-11-16-round2.md` and `.zh.md`) for the frozen B-group task set (PR #492): SHA-256 of
  `b.json` (for `--tasks-sha256`), of `selection-b.json` and of the manifest; 60 final tasks = 42 upstream + 18
  authored, plus 4 authored development tasks; the 51-repository rerun and why it is equivalent; the one upstream task
  excluded (networkx Leiden) and replaced by an authored one; systematic exclusions and known differences; `PIN` must
  contain #492. Written before any round-2 model result; thresholds, sample sizes (B stays 60) and budget are
  unchanged and no original text is removed (#495).
- Docs (#447, #375): round 2 pre-registration (EN + ZH) gets a change-log entry dated 2026-11-18: group C moves from round 2
  to round 3 (maintainer's decision, written before any model-evaluation result and not made after seeing one; cause: upstream
  selection yields almost no valid tasks, so C's 24 final and 2 development tasks would all be newly authored). C's 4 development
  units leave round 2 (56 in total); the report records C as Unknown (not run: deferred to round 3); round 2's conclusions are
  not extrapolated to long tasks. The entry also records that B's 4 development tasks are expected to be newly authored,
  that `round2_tasks.py select` (collects B, C, B-dev, C-dev) differs from the new reading only if B reaches 60 (switch
  tracked in #449), and that the $450 cumulative cap is unchanged. Short pointers to the entry are added to the file header,
  the "Why" and section 0 tables and sections 1, 2 and 7; original text, thresholds, sample sizes and B's rules are
  unchanged.
- Docs (#458): round 2 pre-registration (EN + ZH) gets a change-log entry dated 2026-11-18 recording the isolation
  conditions of groups A and B (#451/#453, #454/#455), written before any model-evaluation result: B's formal command
  adds `--hide <other local checkouts>`; A's units are by default denied the running checkout, its task data and the
  `--tasks` file, take `--hide`, and are audited (a hit makes the row invalid); run constraints (`--out` outside the
  clone and the person's home/hub, no audit content pattern in the `--out`, `--claude-home` and `--codex-home` path
  names); the audit is a backstop with listed known misses; #456 must be merged before B starts. The A and B command
  lines get a pointer to the entry; command text, thresholds, samples and decision rules are unchanged.
- Docs: add a 2026-11-19 entry to the round-2 preregistration change log
  (`docs/research/prereg/2026-11-16-round2.md` and `.zh.md`) for the group-A isolation supplements: answer files and
  sibling units (#467, PR #471) and shared-home session records (#470, PR #472), caused by the round-1 leak check
  (#468, PR #469). Written before any round-2 model result; the analysis rule for audit hits is unchanged. The A1 and A2
  command notes also point to it; no original text is removed (#475).
- Docs (#375, #415): round 2 pre-registration change log (EN + ZH) gets two entries dated 2026-11-17: the
  task-selection environment fix (#416) and the A-group task-set freeze (#407) with the manifest and task-file
  SHA-256 values. Appended only; text, thresholds, sample sizes and budget are unchanged.
- Docs (#375, #417, #424, #430): round 2 pre-registration change log (EN + ZH) gets two more entries dated 2026-11-17: the
  vendored-copy leakage check (#422, which corrects the earlier "vendored by another package, is not caught" sentence)
  and the second selection round fixes (#425: per-repository 10-minute reading, declared pytest plugins, tag-based
  version stub, Windows limit, B-under-60 consequence). Appended only; text, thresholds, sample sizes and budget are
  unchanged.
- Report: `ccx report --daily [DAY] [--tz local|UTC|+08:00]` (#376) writes one Markdown page for a day of real use to `<hub>/ccx/daily/DAY.md` (or `--out`), from the ledger and run records only (read-only, no CLI, no network, the lead's own session logs are not read). It shows delegations, per agent and per project (folder name only), right / failed / unverified with numerator and denominator, spend (API-equivalent and billed, with how many runs had a price), wall clock, quota events (limit hit, relayed to the other agent; unreadable run.json is unknown, not zero), runs marked wrong or dismissed by hand, and the planned-first-rung match when the ledger has `planned_first_rung`. Evaluation and dismissed runs are left out unless `--include-evals`. Without `--daily`, `ccx report` is unchanged.
- Eval: new read-only `scripts/eval/receipt_fp.py` (#377), standard library only. From result rows (a strength
  directory or a P4 JSONL, optionally with the hub's `ledger.jsonl` for rows that keep only run ids) it counts how
  often a receipt that claims success (`ok`, `ok_self_checked`, `done`, `UNVERIFIED` when a row carries a lead-view
  headline) still fails the hidden test, per receipt type, as failures / n with a one-sided 95% Clopper-Pearson
  upper bound (n = 0 is Unknown, bound 1.0). `--by FIELD` splits further; `--text` prints a table. No evaluation
  behaviour changes.
- Eval: new `scripts/eval/handover_overhead.py` (#378), read-only, standard library only, no CLI or model calls. It splits
  one delegation's cost and wall time into four items (brief, CLI startup, sub-agent work, check and review) from result
  rows, the lead stream (`--artifacts`) and optionally ledger rows (`--ledger`), and prints each item's median and
  share per arm. Items the data cannot give (startup; a separate check/review wall; the first delegation message's
  duration) are `Unknown` with the missing field named, and are left out of the shares. Lead cost per item is
  allocated from the measured `lead_usd` by usage weight and labelled as such. No existing behavior changed.
- `ccx run --dry-run` (#379): shows the rungs a run would try, `planned_first_rung` (routing's pick), `first_rung`
  (where it starts) and `rung_why` (one reason each for vendor, model and effort, from the signals the pick used,
  plus `changes` when the start moved before running); starts nothing, writes no run or ledger row, probes no quota. Real runs record
  `planned_first_rung`, `actual_first_rung` (the first rung that really took the task: capacity, quota and
  missing-model switches do not count) and `rung_why`; the one-line result adds the two rungs only when they
  differ. No default and no pick changed.
- Eval: new read-only `scripts/eval/ledger_replay.py` (#380), standard library only. From a ledger (`--ledger` /
  `--hub`, optionally the hub's `run.json` records and scored result rows joined by label) it reports, per task
  category and first rung, the judged right rate (final and on the first rung) with a Wilson 95% interval and n, the
  mean `ae_usd`, and the calibration of task-routing's `p` / `chain_p` against what happened (gap and Brier score).
  The first rung is read from `actual_first_rung` when a row has it (#379), else `first_rung`, else `rungs[0]`. An
  optional `--rule` (a rung per category) gives that rule's estimated right rate and cost only where the history has
  at least `--min-n` judged runs for that cell; the rest is marked unsupported. Small samples and non-randomized
  history are flagged. Reads only the files named; refuses paths under `eval-codex-home`; no default changes.
- Run records and the ledger keep handover timings (#392), added only: per attempt `started_at`, `first_event_at`
  and `startup_seconds` (CLI process launch to its first stdout line, monotonic clock: process start-up, not the
  first model request); for each attempt's last check `check_started_at` and `check_seconds`, passed checks too
  (before, only a failed one kept `check_seconds`); a recorded review's `started_at`, `ended_at`, `seconds` and
  `background`. Ledger rows add `startup_seconds`, `check_seconds`, `check_timing` and `review_timing`.
  `scripts/eval/handover_overhead.py` uses them for the startup and the check/review wall time (a background review
  that overlaps the check counts once) and subtracts startup from the agent's wall (a summary mixing rows with and
  without startup keeps it in every unit); rows written before stay `Unknown`. `scripts/eval/r5.py` (`phase_wall`)
  and `r5_timeline.py` (`run_parts`) no longer count the final check twice now that it is also on the last attempt
  (also fixes the same double count in old check-baseline records). The check's own `seconds` now come from a
  monotonic clock. Receipts (one line and whole result) and defaults are unchanged.
- Relay (#414): packets now carry `captured_at` and `<packet>.continue-*.json` records carry `started_at`, both UTC ISO 8601 in the fixed form `YYYY-MM-DDTHH:MM:SSZ`, so "continued within N hours of the event" no longer depends on file modification times. Fields are only added; records without them still load, and no command, option or default changed. The format is seconds precision with a trailing `Z`; other places in the repository use `+00:00` or epoch values, and parsers accept all of them.
- Experimental cold-start table for automatic model choice, off by default (`routing.cold_start = false`; with it off
  every pick is byte for byte as before, locked by a regression test). Switched on, it acts only on task-routing's pick
  and only when no candidate vendor has a learned outcome yet (any kind of work counts: the learned counts record no
  kind, so the window is short; judging by kind is #437): the first rung's tier then comes from the new `[cold_start]`
  table in `config/tiers.toml` (per kind of work, difficulty b at most a bound -> tier; provisional, unmeasured
  bounds). The table names tiers, never a vendor; the vendor stays task-routing's pick and escalation climbs that
  vendor's next tiers. A choice the person fixed (`--to`, `--model`, `--tier`, `--provider`, `--effort` with `--model`
  or `--provider`, or a role) is never changed, and `rung_why` gains a `user_fixed` line saying so; `route.cold_start`
  says whether the table applied and why. Dry run and real run start on the same rung (#426).
- `[review] skip_when_clean` (experimental, default `false`, effect Unknown, to be evaluated; #427): when on, a write
  run's automatic independent review is not started if the run is mechanically clean: `--check` passed, not weak, and
  sensitive (failed before the change; needs `[check] sensitivity` warn/escalate), at most `skip_max_files` (3) files
  and `skip_max_lines` (49) changed lines with no binary or long new file, every changed file on a whitelist (source
  files changed or added, test files only new; no delete, rename, config / data / lock / snapshot file, conftest.py,
  testdata/ or __snapshots__/), no edited or added-to pre-existing tests, check basis not self-authored, no open
  questions, reported files matching the diff, no sub-agent commit, not `--review on` / a fix round / `--risk visible`
  or `critical`. Inline tests in source files and adversarial source or new-test changes cannot be judged. The
  receipt says `review.verdict = "skipped"` with `review.skipped` (why); run.json keeps `review_skip.unmet`, the
  ledger row `review_skipped: true`; `ccx ui` shows "skipped (clean)" in a neutral colour. Off: unchanged.
- Config: `[brief] slim = false` (#428, experimental, effect Unknown, off by default). On, a fresh or continued sub-agent
  run's first message moves two builder paragraphs (how to test through the triggering command, what to do for an
  answer-only task) into `guidance.md` in the run's folder, with a line telling it to read that file first, and the Finish
  text is shorter; the rules, `KEEP_TESTS`, the project-context / memory / shared-note lines, permission, acceptance
  command and receipt format stay in the message. ccx's own reviewer and follow-up resumes are unchanged; if the file
  cannot be written the run gets the full text. The run record gets `brief_slim` / `brief_guidance` (only when the switch
  is on). Off, the text is byte for byte as before (`tests/test_brief_slim.py`). Different from `lead.slim_context`
  (#300, the lead's own context) and `[prompt] slim`. No command or option was removed.
- Eval: new read-only `scripts/eval/routing_calibration.py` (#429), standard library only, reusing `ledger_replay.py`
  (same inputs, same outcome rule: a scorable result row's `ok`, else the last non-probable `verify`). By task-size
  signal (`b`, files, minutes, band, coupling, clarity; a missing signal is its own bucket, never guessed) it reports,
  for "self" (`selfrun` samples, outcome = the person's `ok` flag) and "delegated" (ledger runs), the right rate with
  k, n and a Wilson 95% interval, cost, wall time, and per bucket a Newcombe-interval comparison (verdict
  `insufficient` below `--min-n` judged runs per arm). From the ordered buckets it gives a threshold candidate
  (`self_ok_up_to`, `delegate_better_from`; null = Unknown). Eval and real use are separate strata. Reads only the
  files named; refuses paths under `eval-codex-home`; changes no default (`small_self`, `routing.default` untouched).
- `ccx ab done` now writes size signals into its `selfrun` ledger row (#433): `estimate_files`,
  `estimate_minutes`, `band`, `coupling`, `clarity` (the tier plan's and the rubric's values from the `ccx run` that
  drew the sample), plus `route.rubric.{coupling,clarity}`, laid out where `scripts/eval/routing_calibration.py`
  (`signals_of`) reads them, so the do-it-yourself arm is no longer empty on those signals. Fields are added only
  when given or measured; samples opened earlier and runs without signals close as before. No new option, no output
  change beyond the added fields; `ccx ab done <id> --ok 1|0` is as it was.
- Cold-start table (experimental, still off by default) now judges "no history" per kind of work (#437): every
  learned outcome also records its kind (`kind_counts` {kind: {rung: n}} in the routing state and `kind` on the
  outcome; only added, `counts` unchanged). A candidate vendor with only `code` runs is still cold for `read` work.
  A pick fixed with `--tier` / `--model` / `--provider` records its kind from the run's mode. Runs with no recorded kind (state written before #437) count as history for every kind, so an old state file
  behaves as before; an unknown kind of work falls back to the per-vendor check. `route.cold_start` gains `by_kind`
  and its `why` names the kind it was judged by. With the table off every pick is byte for byte unchanged.
- Routing (#440): `ccx doctor --backfill-kinds` rebuilds `kind_counts` of the routing state from old run records
  (`runs/*/run.json`, read only, `route.kind` else the run's mode), so history learned before #437 counts per kind in the
  cold-start check. Adds only, never more per rung than the skill's `counts`, what cannot be placed stays "unknown
  kind", done once (marker `kind_backfill`) under the state lock. No pick changes without the option.
- Eval: `scripts/eval/receipt_fp.py` gets the receipt false-positive bar of decision 2 in
  `docs/research/2026-11-17-eval-rule-decisions.md` (#411, confirmed 2026-11-19). Each receipt type now carries a
  `verdict`: Pass when the point estimate is <= 2% and the one-sided 95% Clopper-Pearson upper bound is <= 5%, Fail
  when the point estimate is > 2%, otherwise Unknown (too few receipts, or n = 0), plus `bar`
  (`point_max`, `upper95_max`) next to the existing `failures` and `n`. `--text` adds a verdict column. The smallest
  passing samples 0/59, 1/93, 2/124 and 4/200 are test cases. `all_claims` stays descriptive, and the existing
  fields (`below_2pct`, `status`, `upper95`) keep their meaning. Fixes #478.
- Evaluation: `scripts/eval/strength_retest.py` can run round 2's group A on frozen new tasks (#345). `plan` / `execute
  context|memory` take `--tasks FILE --tasks-sha256 HEX` (a JSON task file, refused when its SHA-256 differs from the
  preregistered value; checked again right before `--run`), `--agents codex,dsh,claude` (Claude: `haiku` low),
  `--claude-home DIR` (a dedicated logged-in Claude home, checked by existence of `.credentials.json` only; Claude units
  use it as `CLAUDE_CONFIG_DIR` and get a unique synthetic lead session there) and `--on-invalid stop|continue`
  (default `continue` with `--tasks`: errored, receipt-error and unknown-cost units are recorded as `invalid` and the
  group goes on; a sub-agent's own timeout/cap with a known cost is a valid row with `ok` false and `hidden_ok` kept;
  it stops on the budget, a unit over its reservation, Ctrl-C, the 4th unknown-cost unit or a receipt of kind
  auth/quota). `--claude-home` must not overlap your own homes, hub or checkout, nor hold CLAUDE.md / agents / skills /
  commands. Claude units deny WebFetch/WebSearch (merged into any given settings); `--tasks` Codex units run with
  `[subagent] codex_lean_tools` in the unit hub (`-c web_search="disabled"`, also no image generation / goals; listed
  in the plan's `subagent_tools`). With `--tasks` the unit budget is at most $0.15 and the
  total cap is min($10, units × $0.15). `unified_summary.py strength --subset neutral` added; a row's own `neutral`
  flag decides its subset. Without the new flags plans and runs are unchanged (fingerprint test).
- Eval: `scripts/eval/unified_summary.py` gains the round-2 statistics (#347), standard library only. `p4 --paired`
  adds a task-level block per subset: correctness difference with the one-sided 95% Tango (1998) score lower bound,
  per-task cost geometric-mean ratio with a one-sided 95% upper bound (paired t on log ratios), total-cost ratio,
  Claude's own spend (lead plus Claude-side ledger entries) with the same ratios, median-wall and per-task wall
  ratios, cap hits, observed first rungs checked against `--expected-first-rung`, strata by source and repository,
  and an all-rows secondary analysis charging unknown costs at `--reserve-usd`. New `holm` subcommand (Unknown
  counts as p = 1); strength pairs add `effect_rate = (b - c) / n_pairs`. Existing fields and outputs are unchanged
  (round-1 G1–G4 summaries recompute identically).
- Evaluation: `scripts/eval/round2_tasks.py` (#348) selects and checks round 2's new tasks before any run, following
  the round 2 pre-registration: a mechanical repository list from a top-pypi snapshot (GitHub source, permissive
  license, not used before), upstream commits on or after 2026-07-01 for B (first 60, at most 6 per repository) and
  C (next 24 of at least 150 lines or 5 files, at most 4 per repository) whose parent suite passes and whose hidden
  tests fail on the parent and pass on the commit, every exclusion with its reason; authored-task validation (hidden
  fails on start, passes on reference, existing suite passes); brief checks (hidden-assert literals found in the
  brief, trace table coverage); a leakage scan of ids, repository + commit and normalized briefs (ratio >= 0.6
  flagged, > 0.4 listed) against everything under `scripts/eval/` and `docs/research/data/`; an `--ext-python` check
  that no task's own package released at or after its commit is installed; dependency preparation that installs
  wheels except the package itself; and a SHA-256 manifest with LF-normalized text. Never calls a model.
  `long_candidates.history` and a `timeout` on `long_environment.baseline` are factored out for it; existing callers
  behave as before.
- Evaluation: `round2_tasks.py` follow-up from the independent review of #356: commits that change test support files
  (conftest, helpers, data) or delete/rename a test are excluded with that reason; `prepare` installs no kept
  package (not only the task's own), so `env-check` cannot fail through another repository's dependencies; src-layout
  repositories get `src/` on `PYTHONPATH` during round 2 validation only (P4/P5 unchanged); `repos`/`select` leave
  their own outputs out of the earlier-task corpus; the brief corpus also reads long `prompt`/`task`/`instruction`
  text; literals outside asserts are listed for review; the manifest skips `.git` and `__pycache__`.
- Fixed (#349): a `--base upstream` worktree run merged back with `ccx autonomy merge` counted the upstream's new
  commits as its own lines/files (the merge-base with a trailing local branch is the local tip), and `--apply` /
  `ccx q accept` merged those commits in too, an implicit pull. The count now starts from the run's `base_sha`
  (or that of the run it resumed), and both commands refuse while the local branch lacks that commit:
  `<branch> is missing N commit(s) that this run started from ... pull first` (a diverged branch is told to bring
  the upstream in with `git pull --rebase` or `git pull`). A resume chain that breaks (record missing or unreadable,
  a loop, over 20 resumes) is refused with `cannot tell where this run started` instead of falling back to the
  merge-base. `--base head` (the default) is unchanged.
- The one-line lead view (`output.lead = line`) now keeps a compact `commit_state` for a clean `--worktree` run
  (state, next, any note, the first 5 files plus a count) and adds "N files uncommitted, see commit_state.next" to
  the recap, so a run with a passing `--check` no longer hides that its work is uncommitted (#350).
- Docs: the agent-delegate skill (`SKILL.md`, `README.zh.md`) now says `--worktree` / `ccx q run` start from the local
  HEAD by default, and from `@{upstream}` with `base = "upstream"` / `--base upstream` (push the test first or use
  `--base head`); the `base` result field is described the same way. The sensitivity note says the clean tree is
  the one the dispatch runs in (the new worktree for `--worktree`). Fixes #351.
- Evaluation: `long_environment.py` `baseline()` and `hidden()` run pytest through `common.run_tree` (#359): a
  timeout now ends pytest and everything it started, not only the shell (baseline no longer goes through a shell;
  same `PYTHON -m pytest -q -o addopts=` command and recorded fields). `hidden()` takes `timeout` (default 180, as
  before).
- Evaluation clean-up on Windows: closing a unit's Job Object now waits (up to 10 s) on a handle to each of its
  processes until it has really exited, and `after_unit` reports as unkilled exactly those still running; before,
  it slept a fixed 0.5 s and re-listed processes, which under load could miss a still-exiting process or mistake a
  reused pid. The grandchild test checks by handle, not pid. (#362)
- Evaluation: round-2 B/C runs put `src/` before the root on `PYTHONPATH` for a task selected with `src_layout`
  (#365), as `round2_tasks.py` validated it: `p4_long_session.py` sets it per task for the lead, its sub-agents and
  the acceptance check (and says so in the lead prompt), and `long_environment.validate_task` (the
  `--validate-native` pre-check) reads the task's `src_layout`. Other tasks keep the root only and an unchanged
  prompt; hidden-test scoring is #367.
- p4 evaluation: hidden-test scoring puts `src/` before the repository root on `PYTHONPATH` for tasks whose frozen
  selection says `src_layout: true`, matching round-2 task validation (#364); other tasks keep the root only. A
  round-2 dry run prints `src_layout_tasks` (#367).
- `scripts/eval/unified_summary.py p4` now prints the `dispatch` block (escalation rate, first-rung and escalation
  spend, status, stop_reason) for round 2's `ccxcheapfirst2` arm as well, as pre-registration section 4 asks for
  group B; that arm's stop_reason has no escalation-rate stop (it runs with `--max-escalation-rate none`).
  `ccxcheapfirst` output is unchanged (#370).
- Evaluation (#371): `scripts/eval/round2_tasks.py select` no longer stops once B has 60 and C has 24 tasks; it
  walks on in the same order and picks the round-2 development tasks the pre-registration asks for: the next 4
  B-size commits for B, then the next 2 C-size commits for C, under the same hidden-test rule and the same
  repository caps (a group's development tasks count toward that group's cap). They go into a separate `dev`
  field (`{"B": [...], "C": [...]}`, each task, check and exclusion of that phase marked `"dev": true`) with
  `dev_shortfall`, so the selection JSON
  and its manifest freeze them with the final tasks; the final B and C lists are unchanged. The command prints the
  development counts and, when commits run out, how many development tasks to author; that shortfall does not
  change the exit code. `env-check` and `leak` now cover the development tasks too.
- Fixed (#373): `scripts/eval/common.map_stopping` could leave the run hanging after Ctrl+C. Its wait loop polled with
  `concurrent.futures.wait`, which takes each future's lock; a Ctrl+C landing while the main thread held that lock left
  it held for good, the worker finishing that future blocked in `set_result`, and the executor's `shutdown(wait=True)`
  (the `with` block's exit, the interpreter's exit) never returned. Each item now marks itself ended in the worker and
  the loop waits in `time.sleep`, holding no lock while it waits; submitting is inside the `try`, so a Ctrl+C while
  submitting also drops the queue and calls `stop_running()`. This is what held
  `test_map_stopping_gets_ctrl_c_while_workers_run` for hours (once locally, the Windows 3.11 job of PR #372's first
  CI run and the Windows 3.12 job of main's run 43945032561). The test now bounds the executor's shutdown (a stuck
  worker fails it with every thread's stack), and a new test sends Ctrl+C at random moments of the wait loop (a
  probabilistic check: the old loop failed it in some runs on Windows, the new one passed every run, also under full
  CPU load).
- CI: the test job has `timeout-minutes: 90` (it had GitHub's 6-hour default) and runs pytest with
  `-o faulthandler_timeout=600`, so a test running over 10 minutes prints every thread's stack into the log.
- Fixed (#374): `ccx autonomy merge` (and the L2 auto-merge after a run) named a resumed run's branch
  `ccx/<its own run_id>`, but a resume works in the first run's worktree, whose branch is `ccx/<first run_id>`:
  the dry run found nothing to count and `--apply` failed, for `--base head` and `--base upstream` runs alike. The
  branch is now the one the worktree has checked out, accepted only when it is `ccx/<id>` of the run or of a run up
  its resume chain; a worktree that is detached or was moved to another branch is refused (`the worktree is on X,
  not ccx/<id> ...`) instead of committing to one branch and merging another. Runs that were never resumed merge as
  before.
- Fixed (#384): `ccx q accept` merged the branch name the queue noted when a piece's run ended. A detached worktree
  was noted as the literal `HEAD`, so accept merged `HEAD` into the project itself ("Already up to date") and
  marked the piece accepted with nothing landed; a worktree moved to another branch got its edits committed there
  while the old branch was merged; a resumed piece with no noted branch tried `ccx/<its own run_id>`, which does not
  exist. Accept now uses the same check as `ccx autonomy merge` (#374, `autonomy.run_branch`): it merges the branch
  the worktree has checked out, only when that is `ccx/<id>` of the piece's run or of a run up its resume chain,
  and refuses a detached or moved worktree with the reason and what to do (switch it back with
  `git -C <worktree> switch ccx/<id>` and accept again, or merge by hand and `ccx q done <id> --ok 1`); a worktree
  that moves between those checks and the merge is refused too, with what waits on it. A piece noted as `HEAD` is no longer taken for already
  landed. Pieces on their own run's branch (`--base head` or upstream) land as before.
- Evaluation: `scripts/eval/long_check.py` `check_tree()` now runs pytest through `common.run_tree`, so a timeout ends the whole process tree, not only the direct child (#391). New `timeout` parameter (default 120 s, unchanged). `run_tree` reads text, so on Windows CRLF in pytest's output becomes LF: the `raw` record's `sha256` and `bytes` change for output that contains CRLF, and the raw file written to disk is LF instead of CRLF. Records written earlier are not touched. The timeout tests of #359 and #391 share `tests/_hang_tree.py`.
- Eval clean room (#396): on Windows `preflight.kill()` no longer sleeps a fixed 0.5 s and then looks the pid up with
  `tasklist` (TerminateProcess is asynchronous and a pid can be reused, so a slow-exiting or reused-pid process was
  reported in `unkilled`). It opens a SYNCHRONIZE handle before `taskkill` and waits on it for up to 10 s, sharing the
  wait helper with `Job.close()` (#362); a process `OpenProcess` cannot open is checked by pid (only error 87 means
  gone), and all handles are closed in a `finally`. POSIX behaviour and the callers' use of `unkilled` are unchanged.
  All handles are opened before the first `taskkill`, so a child that dies with its parent cannot have its pid
  reused and hit by a later kill. Timing: normally faster than the old 0.5 s sleep; a process that really cannot be
  killed costs up to 10 s per call (about 20 s at worst in `after_unit`).
- Evaluation (#397): `scripts/eval/round2_tasks.py repos` no longer takes a funding link
  (`github.com/sponsors/<user>`, and other known GitHub paths that are not an owner) as a package's source
  repository; it uses the next real repository link. A repository shared by several packages is kept once, at its
  best rank (identity: `owner/name` case-folded, so same-named repositories of different owners stay separate);
  later rows are excluded with "same repository as rank N (project)". `select` also walks a repository only once
  if an older list names it twice, so the same commit can no longer be accepted twice. This changes the round-2
  B/C repository list and order: on the 2026-11-01 snapshot (top 300) 15 high-ranked packages (attrs, starlette,
  uvicorn, jsonschema, referencing, structlog, virtualenv, authlib, pydantic-settings, hatchling, watchfiles,
  griffe, ...) now point to their real repositories, 13 duplicate rows are dropped and one package whose only
  GitHub link was a sponsor page has no source any more (kept 264 -> 250). No task set
  had been frozen from the old list. The `--ext-cache` key is still the repository name only (#400).
- eval round 2: the clone cache key of a repository is now `owner/name` (case-folded, file-name safe) instead of the
  bare name, so `a/utils` and `b/utils` get separate `--ext-cache` folders (`a__utils.git`, `b__utils.git`) (#400).
  `repo_list` writes `repo` as `owner/name`, and a task id uses the safe key (`r2-a__utils-<sha>`); plain names of
  frozen tasks (`polyglot`, `boltons`) keep their folder. Old and new formats differ (`boltons` vs `mahmoud/boltons`,
  ids with and without the owner), so do not mix an old repos list or cache with the new code: an owner/name
  repository never falls back to an old bare-name clone, and a cache made earlier has to be prepared again (the
  error of `fetch` says so). `cache_key` rejects malformed input (`/utils`, `a/`, `host/o/n`); `holdout_check`
  compares repositories by name (`ext_repo.repo_name`), so `boltons` and `mahmoud/boltons` count as one.
- `ccx q accept` / `ccx q ls`: whether a worktree piece is already in the checked-out branch now looks at the commit
  its worktree has checked out (and at its run's branch when that exists), not only at `ccx/<run>`: a resumed piece
  merged by hand no longer shows up as ready again, and new commits on a detached worktree are no longer taken for
  landed. When the run's branch cannot be named and the worktree is off `ccx/*`, it still reads as not landed.
  Uncommitted changes are not looked at (squash and cherry-pick merges: see #413); with the worktree gone, the old
  fallback stays (#402).
- `ccx q accept` / `ccx q ls`: a worktree piece whose work was landed by squash, cherry-pick or rebase (new commits,
  so not an ancestor) now counts as already in the checked-out branch, so it no longer shows up as ready again or
  gets an empty `merge --no-ff`. A branch that is not an ancestor counts when merging it would change nothing
  (`git merge-tree --write-tree`, git 2.38+); only when that merge conflicts, or with an older git, it counts when
  every one of its commits has an equal patch there (`git cherry`). A piece only part of whose commits landed, or
  whose landing was reverted, still reads as not landed; so does a squash whose files changed again so that the merge
  conflicts (the conservative side). With a git older than 2.38 a squash is not seen (#413).
- Evaluation (#415): the round-2 task tools give upstream candidates the environment their suites need, so a parent
  baseline no longer fails only because of how `--ext-python` was filled. `round2_tasks.py prepare` (new
  `--pypi-meta`, required when kept packages are needed as dependencies) installs a kept package that another
  repository needs, and pytest, at its highest final release first uploaded before the selection date limit
  (2026-07-01), with its kept dependencies pinned the same way, never at the latest release; it also downloads the
  requirements of each repository's `[dependency-groups]` test/tests/testing/dev at the clone's HEAD, retries a
  failed install file by file, and writes the final `pip list` into its output (now `{"rule", "repos", "pins",
  "pip_list"}`; the command fails when `pip list` cannot be read). Because release dates alone do not prove a release
  lacks a change, `select` compares each commit with the installed copy of the task's own package: lines it adds to
  code files (30+ characters stripped, not comments, found nowhere in the parent's code files) that appear in the
  installed files exclude it at 2 hits or when all of them hit; an installed package that cannot be compared is
  excluded as unknown (the rule is in the selection's `rule.installed_overlap`, exclusions carry the installed version
  and examples). `select --prepare-json` records prepare's SHA-256 and the `--ext-python` version. `select` records on each task the install-time version files its parent's `pyproject.toml` declares
  (setuptools-scm `version_file` / `write_to`, hatch vcs hook `version-file`; relative paths inside the tree only)
  and does not contain (`stubs`, written with `ext_repo.VERSION_STUB`) and `pythonutf8: true`; `authored` checks
  also run with `PYTHONUTF8=1`. Validation (`long_environment`) and the P4 run (`p4_long_session`: start repository,
  the lead's per-task environment, hidden-test scoring) honor both; a task without `pythonutf8` gets the episode's
  inherited value back, so nothing carries over to the next task. The selection rules themselves are unchanged.
- Evaluation (#417): the round-2 task tools now see copies of a kept package that pip, setuptools and other
  installed packages vendor in `--ext-python` (`_vendor`, `vendor`, `_vendored`, `vendored` folders under
  site-packages, the user site when enabled and ensurepip's bundled wheels, and inside `.whl` files there such as
  virtualenv's embedded pip/setuptools wheels; a wheel's own top-level packages count too). Each top-level package or
  module in such a folder is one copy, named by its folder and by the distributions `*.dist-info` `top_level.txt`
  maps to it; its version comes from `vendor.txt`, `METADATA` or `__version__`. A copy belongs to a task when one of
  its names is the task's project or a top-level package of the parent's tree (root or `src/`). `select`'s
  installed-overlap check compares each commit's new lines with the installed package's files together with these
  copies, also when the package itself is not installed; a copy with an unreadable file makes the commit unknown; an
  excluded commit records the copies (`vendored`) and the rule is in `rule.installed_overlap`. Scan errors that belong
  to no copy (a folder that cannot be listed, a wheel that cannot be read, including `zlib.error`) are cached with
  the scan, never stop or empty the selection, and are listed once in `vendored_scan_errors`. `env-check` (new
  optional `--ext-cache`) lists each task's vendored copies with their release date (`after_commit`,
  `release_unknown`) and `vendored_scan`; the copies do not change `ok`, a failed or incomplete scan does. Read only:
  nothing in the environment is changed.
- Evaluation (#424): `scripts/eval/round2_tasks.py select` reads the 10-minute suite limit as a repository condition:
  the round-2 pre-registration lists it among the repository conditions but says "on the parent", so it is
  ambiguous; until now each candidate was judged on its own, now the repository's other candidates are excluded
  after its first candidate whose parent's full suite times out (tasks already taken from it stay). Side effect: a
  repository whose suite runs close to 10 minutes can lose its other candidates to one slow run. Each task also
  records `pytest_plugins`, the pytest plugin modules its parent declares (the `--ext-python` pytest11 entry points
  of distributions named in pyproject dependencies, test/tests/testing/dev extras and dependency groups, setup.cfg
  and requirements files, plus extras the project asks of itself such as `pkg[cov]` or `-e .[test]`; not the task's
  own distribution; never pytest-randomly, pytest-random-order, pytest-enabler, pytest-rerunfailures, pytest-retry,
  flaky or pytest-ignore-flaky), plus the project's own pytest11 entry points, and, when it has version stubs,
  `stub_version`, the leading version of the nearest parent tag that starts with one (else 0.0). Validation
  (`long_environment`), the P4 run (lead environment, reset per task) and scoring load those plugins through
  `PYTEST_PLUGINS` with autoload still off, and write stubs reporting that version (`ext_repo.version_stub`). The
  selection lists each selected task's plugins (`pytest_plugins_loaded`) and the repositories over the time limit;
  setup.py, poetry, hatch envs, pdm and tox are not read (written in the selection's rules).
- Evaluation (#442): `scripts/eval/round2_tasks.py prepare` no longer reports a pinned kept dependency as installed
  when its download produced no file of the package (it now says `installed: false` with the reason; a pin installed
  from files an earlier run left after a failed download carries a warning). A run where pytest's pin download failed
  had shown pytest as installed, and every candidate's baseline then failed with "No module named pytest"; that
  round-2 B/C selection is void, and prepare and select must be run again. The output gains `runner_missing`, decided
  by actually importing pytest in `--ext-python` (pip list is only the record); `prepare` exits 1 when it is not
  empty, and `select` checks the import before it starts. The command also prints how many project downloads,
  dependency-group requirements and installs failed. pip itself is never pinned or reinstalled (`NEVER_PIN`).
- p4 evaluation: `--hide PATH` (repeatable) adds another folder, e.g. the everyday development checkout when the run
  uses an independent clone, to every unit's forbidden list (Claude Read/Edit deny rules and the tool-call audit), in
  both spellings when a link makes them differ. With `--hide` the audit also flags any mention of the `round2_a` /
  `round2_bc` task folders and a hidden folder's parent folders named on their own. Missing paths, this checkout and
  paths holding the work folder, this checkout or `--ext-python` are refused. A round-2 dry run, or any dry run with
  `--hide`, prints an `isolation` field with the `--hide` paths, every denied folder and the extra audit regexes.
  Without `--hide` units are isolated and audited as before (#451).
- Fix: `scripts/eval/round2_tasks.py` `check_authored` now also runs the whole suite on the reference tree (existing tests, with a hidden file of the same name replacing the existing one, plus the hidden tests); a reference that passes the hidden tests but breaks an existing one is invalid and the failing test names are reported. New result fields `reference_full` and `reference_failed`; old fields are kept (#452).
- strength evaluation (`strength_retest.py` / `strength_runner.py`): every unit is now denied the checkout the run
  starts from, its `scripts/eval/` and `docs/research/data/`, the `--tasks` file, the person's homes and hub, and each
  new `--hide PATH` (repeatable; resolved, de-duplicated, a checkout's other git worktrees included, a missing path or
  one holding the units' Python refused), in every spelling (as given, resolved, 8.3 short name). Claude units get
  Read/Edit deny rules; Codex units cannot be confined and are audited. Each unit's tool calls are audited
  (`path_audit`, a best-effort backstop to the deny rules, with the unit's own folder and homes masked: forbidden
  paths, content patterns such as `round2_a`, a relative `..` path or `cd` landing outside the unit judged from the
  run's working folder, a `cd` or search on a forbidden path's parent); a hit makes the row invalid or stops the
  default group. `--out` inside a denied folder or the person's homes/hub, and an `--out` or logged-in home named like a
  content pattern, are refused. Dry runs with `--tasks` or `--hide` print an `isolation` field. Default behaviour
  changed: before, units could read the round-2 A tasks' generators and hidden tests (#454).
- p4 evaluation clean room (#456): on Windows `canon()` no longer reads a single-letter directory after a drive as
  Git Bash's drive form (`D:/a/x` became `d:a:/x` while `/d/a/x` became `d:/a/x`), so `path_hits` now matches a
  forbidden path under `D:/a/...` in either spelling; a URL such as `http://a/b` is left alone too. Behaviour off
  Windows is unchanged.
- Fix a flaky test: `test_context_share::test_claude_events_and_summary` failed within an hour of midnight, because
  its events were built relative to the real clock and the summary then added a date prefix. The test now pins the
  clock, and a new test covers the just-after-midnight case. No product code changed.
- Internal: `scripts/eval/strength_runner.py` drops its `canon()` wrapper and `_DRIVE_MANGLED` (a workaround for the
  `D:/a/x` -> `d:a:/x` bug in `preflight.canon`, fixed in #460); call sites use `PF.canon` directly. The one
  difference: the literal text `d:a:/x` is no longer rewritten to `d:/a/x` (not a real Windows/Git Bash spelling);
  a test pins it (Fixes #461).
- Test only: `test_at_start_never_creates_or_updates_the_codex_cache` no longer depends on the clock; the `codex()` helper gives each rewrite of the session file its own mtime. No product change. Fixes #464.
- relay: each `<packet>.continue-*.json` record now also carries `ended_at` (UTC, same format as `started_at`) whenever a final state is written (exited / no_changes / changes_unknown / quota states / interrupted); a still-running record has none. Fields are only added. `ccx report --daily --quota-events` uses `ended_at` as the continuation end and falls back to the file modification time only for older records without it; this supersedes the "continue record mtime is its end" deviation in `changes/482.decision.md` for new records. (#483)
- relay：每个 `<packet>.continue-*.json` 记录在写入最终状态时（exited / no_changes / changes_unknown / 额度相关状态 / interrupted）同时写 `ended_at`（UTC，格式同 `started_at`）；还在运行的记录没有。只加字段不改旧字段。`ccx report --daily --quota-events` 优先用 `ended_at` 作接续结束时间，只有没有该字段的旧记录才退回文件修改时间；对新记录，这取代了 `changes/482.decision.md` 里“接续结束时间用修改时间”的偏离。（#483）
- Fix (#487): `relay continue --launch` records no longer stay `running` when relay's post-child steps (quota-signal parsing, handoff capture, snapshot) raise. The record is finalized as `state=postprocess_error` with a short `error` and `ended_at` (child `exit_code` kept) and the exception is re-raised. The daily quota page judges such a continuation `unknown` (work completion not determinable) rather than failure. Docs: `docs/relay.md`, `docs/relay.zh.md`. No command or option removed.
- Evaluation (#491): the assertion count of `scripts/eval/round2_tasks.py` (`assertions`, used by the brief
  check and the trace table) now also counts `eq_()`/`ne_()`/`ok_()` style helpers, `expect_warnings()`,
  `expect_deprecated()`, `expect_raises*()`, `pytest.deprecated_call()` and the other `with` context managers of
  that kind (`raises`, `warns` were already counted). The bare helpers `in_()`/`is_()`/`is_not()` count only as
  plain function calls, because `column.in_(...)` is a SQLAlchemy operator, not a check. Ordinary `assert`
  statements and every name starting with `assert` (`self.assert*`, `assert_*`, `x.assert_()`) count as before;
  the new rule only adds, so counts can rise and never fall, and ids of existing checks can shift for files
  that use the new forms. Frozen task sets keep their hand-completed trace tables.
- Pre-register the round 2 evaluation (design only, not run; running needs the user's budget approval and a new
  cumulative cap): new, harder, frozen tasks with leakage checks; one run per task with the task as the unit of
  analysis; 48 / 48 / 60 / 24 tasks from a power analysis and budget. Each group's CLI follows the question it answers:
  A shared context and memory on a same-vendor (Claude Haiku) sub-agent plus a Codex replication (two Holm families),
  B cheap-first v2 within one vendor (`--child-agent claude`, `sensitivity = escalate` + #326 prompt) vs self as
  correctness non-inferiority plus cost and wall bounds that must also hold on all rows and on a
  repository-cluster bootstrap, C long tasks to a cross-vendor (Codex) sub-agent, diagnostic.
  Lead-vendor spend is a secondary metric; conclusions are for a Claude lead only; the default first rung must come
  from the dry-run and match the ledgers.
  Remaining script work is tracked in #345, #347, #367 and #371 (`docs/research/prereg/2026-11-16-round2.md`).
- Docs: round-2 pre-registration change log records the development-unit cost check (A groups, B first and second run,
  #509/#510 fixes, $13.2 development bound usage) and the #511 finding that A-group `--check` is a scaffold default;
  `docs/research/strength-tools.md` (and `.zh.md`) gains a section on reading A-group `check_broken`. No frozen
  threshold, sample, task or SHA-256 changes.
- Docs (#375): round 2 pre-registration change log (EN + ZH) gets the formal-group PIN entry
  (`f72eeff2be83a5cf1e9abb9d47f65a492a65aef1` for A1, A2, A1x, A2x and B), with the diff against the development-check
  versions (A's code unchanged, `preflight.prepare()` not called by A; B only #514 and #515, labels not cost), the answer that the development check need
  not be redone, and the 2026-11-25 user approval of group B's `--budget 34.5 --max-operational-usd 36`. Appended
  only; thresholds, samples, task files, budgets and registered SHAs are unchanged.
- Relay (#523): the session-start hook (`ccx mem delta`, both tools) adds one plain-text line when the workspace has an
  unfinished relay packet from the other tool (no `continue-*` record yet): packet id, one-line goal, the
  `ccx relay continue` command and a reminder to confirm the old session is stopped. Read-only; nothing is launched.
  Off with `relay.enabled` (default false): then, and with no packet, the hook prints nothing extra. Checked against
  the hooks docs (Claude Code 2.1.316, codex-cli 0.164.0); fake-CLI tests only, no real-run recording yet.
- Evaluation (#375, B part): 8 final authored B tasks on the `cronlite` starting library, `r2b-cronlite-1` ... `-8`
  (`source: "authored"`, author model Opus 5.5), in `scripts/eval/round2_bc/cronlite/tasks/`: job tags and pausing
  kept by the store; `L` for the last day of the month; time windows that honor blackout calendars with a deferral
  limit; flapping alerts and stricter, calendar-aware missed runs; UTC calendar export and an `ical` command; a
  registry `check` command with a `retry-overlap` warning; day/weekday full lists following the either rule; load
  estimates following each job's overlap policy. The starting tree is unchanged and the development task SHAs stay
  as frozen. Checks in `docs/research/data/round2-bc/b-formal-cronlite-{build,check,native,leak}.json`: two builds
  give the same SHAs; `build.py check` 8/8 valid (hidden tests fail on start, pass on the reference, the whole suite
  passes on the reference); P4-native validation 8/8; leak/similarity clean (highest ratio 0.30). The tasks are not
  merged into a final task file yet. No model was called.
- Round 2 B: 10 final authored tasks on the tabula library (`r2b-tabula-1` … `r2b-tabula-10`, `source: "authored"`,
  author model Opus 5.5), each a reference change plus hidden tests under `scripts/eval/round2_bc/tabula/tasks/`:
  query `in` / `not in` / `between`; joins with differently named keys, `validate` and `indicator`; comment lines in
  the reader and writer; most-common-value and nearest-rank percentile aggregates, `dropna`, `top_n`; strict diff
  types, tolerances, ignored columns and a render limit; largest-remainder rounded shares (`stats.apportion`, used by
  `share` and `pivot(normalize=)`); a `date` column kind across schemas, inference and JSON Lines; flattened /
  nested records; backward fill, interpolation and a per-run limit; nonnumeric quoting as a typed round trip between
  writer and reader. Every task is 70–101 implementation lines; builds are byte-identical, `build.py check` and the
  native P4 check pass 10/10, and the leak check (including the 43 upstream B briefs) is clean (highest ratio
  0.34). Check outputs in `docs/research/data/round2-bc/b-formal-tabula-*.json`. The tabula starting tree and the
  development tasks are unchanged. Refs #375.
- Evaluation (#375): round-2 B authored tasks, stage 0 and 1. `scripts/eval/round2_bc/build.py` builds one bare git
  repository per authored library (`round2-authored/<lib>`) deterministically (fixed author, committer and dates,
  no system or user git configuration, text normalized to LF, so the commit SHAs are the same on every machine): the
  starting tree, then one commit per task on top of it; `build --dev-out` writes the frozen development task file
  byte for byte, and `check` exports each task in the `round2_tasks.py authored` layout and runs that check. Two
  standard-library-only starting libraries of about 1500 source lines each (`tabula`, delimited text tables: reading,
  writing, kinds, queries, joins, grouping, statistics, validation, diffs; `cronlite`, cron schedules: parsing,
  next runs, a job registry, descriptions, phrases, blackout days, windows, offsets, overlap, run history, alerts,
  load, lint, storage, iCalendar, a CLI) with their own test suites, and the four B development tasks, frozen in
  `docs/research/data/round2-bc/b-dev.json` with their check, native validation and leak reports. C is moved to
  round 3 (maintainer, 2026-11-18).
- Evaluation (#375): the round-2 B task set is frozen in `docs/research/data/round2-bc/b.json`: 42 upstream tasks
  (pre-registration section 2, B) and 18 authored ones (`r2b-tabula-1..10`, `r2b-cronlite-1..8`), each with its
  `source`, plus the four authored development tasks. `selection-b.json` merges the full upstream select of
  2026-11-18 with its resume over the 51 repositories whose `git log` failed transiently (resume scripts included,
  replayed candidates listed); one upstream task (networkx Leiden) is marked excluded because its hidden assertions
  compare partitions from fixed seeds that no brief can cover. `b-upstream-briefs.json` and `b-trace.json` hold the
  upstream briefs and their per-assertion traces; `b-check.json`, `b-leak.json`, `b-env.json` and
  `b-manifest.json` are the authored check, leak check, environment check and SHA-256 list; `selection-env/` keeps
  the top-pypi snapshot, repository list, prepare output and pip list the selection used.
  `scripts/eval/round2_bc/freeze.py` regenerates the merged selection and the task file. `round2_tasks.py leak` now
  records the files it left out of the corpus (`excluded_from_corpus`).

## 0.7.0 — 2026-11-16 (receipts that say what was verified, safer defaults, opt-in experiments)
- Keep baseline entrypoint provenance when CPython 3.13 removes `__main__.__file__` before exit callbacks,
  using the retained file loader; source-tree entrypoints still yield Unknown.
  See CPython's [`_PyRun_SimpleFile`](https://github.com/python/cpython/blob/3.13/Python/pythonrun.c).
- Normalize the frozen eligibility source to UTF-8/LF before hashing so Windows and Linux checkouts agree.
  Refresh only that fingerprint in the second-split manifest; exercises, ordering, thresholds, commands and options are unchanged.
- Docs: the relay "one-minute desktop check" no longer asks for `/hooks` in a desktop Code session (the tab does not
  support it); it now says to run `/hooks` in a terminal `claude` or read `hooks.StopFailure` in
  `~/.claude/settings.json`, and records the 2026-11-10 simulated-event result. No code or default changed (#318).
- `scripts/eval/strength_retest.py execute` takes `--codex-home DIR`, a Codex home you logged in to yourself; Codex
  units use it as `CODEX_HOME` instead of a fresh empty folder (every Codex unit got 401). A run with Codex units and
  no usable `--codex-home` stops before the first unit; the folder is checked like `p4_long_session.py`'s (#320).
- Strength runs stop the group when a unit's ccx receipt has `status: "error"` (e.g. `kind: auth`), not only on a
  Python exception; `scripts/eval/unified_summary.py` counts such rows as invalid (Unknown) instead of a task failure,
  and says so in its valid definition. P4 rows have no top-level status and are judged as before (#321).
- `--worktree` write runs: sub-agents are told not to commit "even if the task says to" and to leave their changes
  uncommitted (first prompt and same-session continue). Codex's workspace-write sandbox cannot write a worktree's git
  directory (`index.lock` refused), so a brief asking it to commit used to end with a dirty worktree and a sub-agent
  asking the lead to commit (#334). The receipt now has `commit_state`, as the run left the worktree: `state`
  (uncommitted / committed), the uncommitted `files` (up to 20, then `more`; `.ccx/` left out) and `next` (the
  `git -C` lines to commit them); `note` flags a sub-agent that committed anyway. Not named `commit`: batch lanes put
  the sha of ccx's own per-piece commit there, and drop `commit_state` once they committed. Codex's sandbox is not
  widened (no `--add-dir`, no `writable_roots`). Kept: every command and option; `ccx q` / batch lanes still commit
  each worktree piece themselves and `ccx autonomy merge` still commits before merging (`tests/test_merge.py`
  unchanged and passing).
- Add experimental `routing.default = auto | self_first` (default `auto`): prefer self unless lead quota is
  tight, context is large, delegation is explicitly assigned, or independent parallel work is declared.
  Preserve existing policies, commands, options and verdicts; expose condition evidence in routing receipts.
  Fixed-model role assignments qualify explicitly; internal sizing overrides do not report a user `--force`.
  Use a separate `--independent-parts` signal for task parallelism; keep `--parallel` for child sub-agents.
  Expose missing quota windows and reuse context only from explicit input or lead-session readings.
  Recognize user force only through a positive CLI marker; queue pieces report explicit requests from queue.
  Audit all five internal routing force sites and cover each without misreporting a user override.
- Add experimental `[check] baseline = "on_fail"` (default `"off"`): compare complete failing case lists against a
  clean dispatch-time Git checkout with saved original file bytes (including LF/CRLF), stop check repair/escalation
  for baseline-only failures, and restrict repair
  prompts to new cases. Unknown comparisons keep existing behavior; no commands, options or default verdicts removed.
- Retain bounded stdout/stderr paths for every acceptance check and baseline check, plus baseline elapsed time in
  run records and baseline details in receipts, including merged batches' per-piece checks. Validated with fake
  CLIs and temporary Git repositories only.
- Add default-on check output retention even with baseline comparison off: `stdout_path`, `stderr_path`,
  `stdout_truncated`, `stderr_truncated`, and `failed_cases` are additive fields. Each check writes up to
  2 × 256 KiB (stdout and stderr); `tail` is unchanged. Receipts also add the default `headline` display field.
- Preserve full bracket-paired parametrized case IDs and reject unbalanced IDs as Unknown. Remove source-tree
  PYTHONPATH entries from baseline checks and record actual Python `import_origins`; unobservable imports or
  imports from the source tree cannot establish baseline-only failures.
- Document that `check_baseline_failed`, like `check_failed`, has `ok=true` and CLI exit code 0: scripts must
  inspect acceptance fields rather than rely on process exit alone.
- Add fake-CLI subprocess regressions for original-task files through test review, repair and explicit resume overrides; retained wording snapshots and source metadata; a core run/show/verify/resume/stop/undo/UI-export chain; and hook-triggered archival completion after a controlled delay.
- Verify that independent test review receives saved original wording when only `--user-words-file` is supplied; remove the expected-failure marker now that the wording is forwarded. All commands and options are preserved.
- Document long-term engineering standards for evidence, metrics, evaluations, compatibility, delivery and file hygiene.
- Add a staged optimization plan with proposed gates and a $60 hard cap; preserve existing defaults and negative results.
- Tests: fake reviewers no longer rewrite files while ccx's check runs, avoiding intermittent Windows failures in
  `test_downgrade_keeps_the_run_out_of_a_fix_round` and `test_confirm_asks_a_stronger_reviewer_once`.
- Add experimental `check.sensitivity = "off" | "warn" | "escalate"` (default off), reusing dispatch-time baseline
  snapshots to detect checks that already passed before the change or retain identical pytest failures.
  Record sensitivity, fixed cases and baseline wall time; insensitive receipts ask the lead for a requirement test.
  Opt-in `escalate` advances an unverified cheap-first result to the requested rung within existing limits;
  `--no-escalate` retains the original rung and returns the hint. Existing commands, options and defaults remain.
  Pass-to-fail regressions stay unknown and retain failure output; unverified retries verify against the task text,
  and identical-failure retries identify pre-existing cases without focused failure repair.
- Delegation guidance: before sending a write task, the lead writes at least one test (or checkable command) for the
  new requirement, sees it fail, passes it as `--check`, and puts concrete inputs and expected outputs in the brief
  (agent-delegate skill, its Chinese README and brief template; `ccx run -h --check` and the no-check tip say the
  check should fail before the change). The existing suite passes before the change and cannot see a new
  requirement; in the 2026-11 unified test (G3/G4) that let a cheap first rung's wrong work through. Text only: no
  default or option changed (#326).
- `scripts/eval/strength_runner.py`: a Codex unit's `TMP`/`TEMP`/`TMPDIR` is an existing `tmp/` folder in the unit,
  and Codex runs through `codex_tmp.py`, so each workspace-write `codex exec` gets a private temp folder inside its
  working directory, as in `p4_long_session.py`. Under Windows' unelevated sandbox the system `%TEMP%` is not
  writable and PowerShell hung until the unit timed out (#327). The shared part is now
  `preflight.codex_workspace_tmp_env()`, also used by `prepare()`.
- Unified test preregistration: change log for 2026-11-12. G1 run 2 is Unknown (PowerShell hang, #327); G1 and G2
  move to `PIN3`, the main commit after this fix; G1 writes to `unified-g1r2`.
- Eval: the strength runner (`scripts/eval/strength_runner.py`) now ends the whole process tree when a `ccx run`
  (or a setup `ccx` call) times out, not only the direct child: it starts the child with `ccx.runners.group_flags()`
  and stops it with `ccx.runners.kill_tree()`; on POSIX the descendants (ccx starts its CLI in a group of its own)
  are listed with `preflight.snapshot()`/`family()` first and killed with `preflight.kill()`. The row still says
  `error: "TimeoutExpired"` with Unknown cost, and the group still stops (#329). The child's stdin is now
  `DEVNULL` instead of inherited (the brief is an argument, so ccx does not read stdin here). If processes cannot be
  listed on POSIX, a line on stderr says descendants in their own process group may not have been killed.
- Unified preregistration: 2026-11-13 change-log entry (G1 run 3 valid on PIN3 `e69b892e…`; G2 run 1 Unknown at
  unit 51/72; G2 reruns on `PIN4`, output `unified-g2r`).
- Experimental stall detection, off by default (#330): `run.stall_minutes` (0 = off) stops an attempt whose sub-CLI
  printed no stdout event for that many minutes, ending its process tree like a timeout. It is recorded as kind
  `timeout` with `"stalled": true`, so every timeout rule (no climb, resumable, not learned) applies unchanged.
  See docs/timeouts.md.
- Evaluation scripts end the whole process tree on a timeout (#332): `strength_runner.run_tree()` (#329) moves to
  `scripts/eval/common.py`, and the 20 timed `subprocess.run` calls in 15 more scripts (`ccx run`/`resume`, the real
  CLIs, the review replay workers) use it. Results are as before (returncode/stdout/stderr; a TimeoutExpired carries
  the output read so far); the child's stdin is the `input` or DEVNULL. Its children no longer get the terminal's
  Ctrl+C, so the four threaded scripts (`shared_context_ab`, `r4`, `review_replay`, `rereview_replay`) map through
  `common.map_stopping()`, which on Ctrl+C drops the queue and ends the running trees (`common.stop_running()`).
  Evaluation logic, gates and outputs are unchanged.
- A sub-agent CLI's stdout and stderr, and Codex's `-o` last message, are read as bytes and decoded as UTF-8; a line
  that is not UTF-8 falls back to the machine's code page (cp936/GBK on a Chinese Windows), and bytes neither can
  decode stay visible as `\xNN` instead of becoming U+FFFD. A lone `\r` inside a line no longer splits it. Defensive:
  the garbled Chinese in #335 came from reading correct UTF-8 files with Python printing to a pipe in cp936; the FAQ
  now says to use `ccx show` or `PYTHONUTF8=1` (#335).
- `ccx run --worktree --base head|upstream` and `[worktree] base = "head"` (#336): `upstream` starts the worktree
  from the current branch's `@{upstream}` (`--no-track`); no upstream or a detached HEAD falls back to HEAD with a
  note. Default unchanged (`head`). When HEAD trails the upstream, the warning now also names `--base upstream`;
  `ccx run --bg --worktree` says it before detaching (stderr and `base_preview` in the receipt), not only in the log and the
  later recap. Records of `--base upstream` runs add `worktree_base` / `base_ref` / `base_sha` (`local_ahead` when local commits
  are left out). No option removed; no new network request (the existing `[worktree] fetch` refresh is reused).
- `ccx ui` now names a run stopped by stall detection (`run.stall_minutes`, kind `timeout` + `stalled`) as stalled in its card and history line, in English and Chinese, instead of "ran past the time limit" (#343). Display only: the kind, the detection and its default (off) are unchanged.
- Fix Windows acceptance checks using Bash syntax: select Git Bash when available and report missing or
  disappeared Bash executables as `check_broken`, preserving native cmd.exe commands, other OS errors, and
  existing test-failure verdicts. Preserve the full remedy in lead receipts, exclude WSL launchers, support
  nested Git/Scoop layouts, and warn about backslash paths in Bash checks.
- Fix model-capacity errors retrying the same model at another effort: use the remaining ladder or existing
  cross-vendor fallback, with at most two switches and explicit capacity evidence/reasons in receipts.
  This bug fix is enabled by default; `defaults.capacity_fallback=false` restores legacy behavior.
  Preserve commands, options, exit codes, quota handling and budget checks; fake-CLI engineering checks only.
- Use only the final CLI error for capacity evidence, preserve higher-priority failure verdicts and resume context,
  mark tier upgrades in recovery receipts, and exclude capacity stops from session reuse, merged repair and wrong-task UI counts.
- Restore capacity-stopped queue pieces to decide, show capacity-specific UI recovery hints, and build continued-run memory prompts only when switching models.
- Add `git_pending` receipts for unresolved markers, unmerged paths and unfinished merge/rebase/cherry-pick steps.
  Experimental `git.auto_stage_resolved` (default false) lets the parent stage marker-free resolved conflict paths,
  never commit; preserve existing commands, options, JSON meanings, verdicts and exit codes.
- Restrict staging to UU/AA conflict paths changed since dispatch, leaving modify/delete and untouched conflicts
  for manual review. Bound conflict-only reads to 4 MiB, avoid heading/image false alarms, and record invalid
  staging configuration without losing receipts. Recheck only each candidate path before staging.
- Exercise changed, marker-bearing UU paths with dispatch snapshots; document that conflicts created during
  execution remain manual and that a standalone seven-equals line can conservatively be flagged as a marker.
- Add conservative experimental pre-dispatch brief warnings to stderr, receipts and run records, including background runs.
  Keep dispatch advisory by default; opt-in `ccx run --strict-brief` refuses clear mode, input-path or platform conflicts
  before launching an agent. Preserve existing commands, options, verdicts and default exit codes.
  Handle Chinese punctuation and report-file requests conservatively, distinguish common file extensions from dotted
  API names or versions, and avoid duplicate background warnings while preserving saved diagnostics and stdin briefs.
- Fix `ccx verify --list` to work without `--sample`, returning a read-only `pending` list of unjudged runs.
  Add opt-in `--days`, `--project` and `--state` filters for listing and sampling; retain the seven-day default
  and existing `--sample N [--list]` JSON and interactive behavior. Engineering checks only; no real CLI evaluation.
  Reject listing combined with verdict arguments; resolve worktrees to their main project, handle missing/invalid
  paths, and compare project names without case on Windows. Retry record reads and expose an `unreadable` count.
- Fix #283: expose the shared evidence headline in full run output, every `ccx show` form, and UI run/task/map receipts. Completed executions without independent passing check or review evidence show `UNVERIFIED`; execution `ok`, `status`, exit codes, commands, options and defaults remain unchanged.
- Follow-up review: normalize stored execution flags through `exit_ok`, reject edited-test/namecheck evidence, identify records by attempts, and retain UI status styling, probable-verdict qualifiers and explicit human verdicts.
- Add an opt-in experimental credential directory guard for delegated attempts: additive Claude Read/Bash deny rules, configurable extra directories, and pre-launch Unknown warnings for unverified adapters. Preserve existing defaults, commands, options, verdicts and sandbox arguments.
- Limit default denies to credential/authentication files, Codex sqlite stores and complete evaluation homes; preserve normal CLI context files. Cover Git Bash path forms, task-relative environment homes and resolved aliases, reject oversized launch rules, and report invalid guard settings as configuration errors rather than interrupted runs.
- Preserve actual changed paths and the last assistant event in timeout receipts for worktree and original-checkout runs.
  Reuse `defaults.timeout_sec` (still 1800 seconds) and add experimental `defaults.timeout_reminder = false` for an
  up-front partial-result reminder, without changing existing receipt fields, timeout verdicts or exit codes.
- Keep timeout evidence in its original attempt after a successful retry; expose it at the top level only for a final
  timeout. Collect changed paths without reading diff bodies or untracked file contents, and retain the final 4000
  characters of long assistant messages. Cover timeout recovery, large files and incomplete JSON events with fake CLIs.
- Document lean switches, focused re-review, automatic lead selection, warm lanes and test review together as
  experimental and not recommended, with historical results, Unknown evidence limits and source links in both languages.
- Preserve credential guard evidence per attempt across capacity fallback; include weakest-state summaries and
  pre-launch `credential_guard_warnings` in receipts when enabled, while leaving disabled receipts unchanged.
  Keep guard warnings and non-Pass status visible with the lead's line-output preference; top-level mechanism
  and rules-added evidence describe the weakest attempt, not the entire run. Fixes #291.
- Fix preflight JSON and warning output on Windows by configuring stdout/stderr as UTF-8 when supported.
  Harden eval sandbox temp subprocess tests with UTF-8 Python output, replacement decoding, and stdout/stderr
  diagnostics. Add legacy-encoding regression checks, including an unset PYTHONIOENCODING environment.
- Join startup maintenance subprocesses in the shared hook-test environment before removing temporary hubs,
  and wait for the archive lock after releasing the deliberately asynchronous archive regression worker.
  Guard the waiting entry-point wiring with a regression test; reap every child after timeouts and report CLI
  and cleanup failures together. Production hooks and non-hook background command behavior are unchanged.
- Add `CCX_NO_START_ARCHIVE=1` to skip session-start archive scheduling and worker launch; keep startup defaults
  unchanged and preserve `CCX_NO_AUTO_ARCHIVE=1` as an after-run-only opt-out. Document both switches and existing
  archive configuration alternatives, with regression tests that run the real session-start hook (#306).
- Fix Windows demo-test cleanup races by joining UI reader/watcher threads and child processes before removing
  the temporary demo. Reuse the test-only CLI child-wait helper; production background defaults are unchanged.
  Failed demo removal still returns a boolean and now reports up to five failed paths on stderr, also included
  in the test fixture's assertion message (#307).
  The original parallel full-suite failure was not reproduced, so its occupying process remains unconfirmed.
  This covers UI reader/watcher threads and direct child processes, including the demo-backed map tests; it does
  not join grandchildren spawned by a UI-started ccx process. If cleanup fails again, inspect the failed paths
  printed by `demo.remove`.
- Fix numeric quota/auth hints matching inside UUIDs, hashes, filenames and longer numbers (#311).
  Share boundary-aware matching across failure classification, quota-stop evidence and Claude/Codex auth flags;
  keep standalone HTTP codes, text-hint substring matching, hint priority and existing commands/options.
  Standalone 429/401 values (e.g. line numbers, ports or punctuation-separated timestamp components) can still
  cause false positives; this fix only excludes matches inside ASCII identifiers and longer numbers.
- Add a read-only, standard-library unified summary for strength and long-session evaluations, with JSON/text
  output, valid paired exact McNemar tests, the existing settled task subset, arbitrary P4 arm comparisons,
  clean-environment subsets and dispatch escalation/stopping diagnostics. Existing evaluation output is unchanged.
- Add experimental `lead.slim_context` (off by default): render two-line ccx entry guidance and load startup
  context on demand with `ccx mem delta --as <tool> --full`; keep commands and skills available.
  Managed-mode startup hooks avoid duplicate entry text; external-mode hooks expand both executable paths.
  Retain quiet startup maintenance, background board synchronization, human-turn tracking and short completion
  notices. Hidden context stays unread. Client-managed skill descriptions remain in the skill list.
  The legacy `ccx lead --hint` hook is intentionally quiet while the switch is on.
- Preserve both contract-diagnostic and cheap-dispatch compact receipt fields when integrating the review, relay and dispatch lines; existing defaults, commands, options, JSON meanings and verdicts are retained.
- Add an opt-in, tool-free Claude semantic contract adapter, hidden-pytest failure extraction and unconfirmed human coverage tables; offline generation remains the default and semantic runs require an explicit budget capped at $8.
- Connect context and memory retest manifests to serial, isolated ccx execution with explicit --run/--budget, $4/$3 ceilings, per-call reservations, retained failures and stop-on-unknown-cost behavior; fake-CLI engineering checks only.
- Fix UTF-8/BOM quota hooks on Windows and ignore hooks inside delegated sub-agents.
- Serialize relay launches per workspace, detect known live ccx writers, identify stale locks, and release claims on spawn failure.
- Replace relay source diffs with bounded metadata and content fingerprints, enforce snapshot deadlines, and ignore local packets in Git.
- Preserve foreign hook settings when relay is disabled; use Claude edit permissions and reject zero-exit continuations without observed changes.
- Escalate cheap attempts accepted only by worker-modified tests; do not label filtered checks independently verified.
- Allow cheap-dispatch CLI errors and timeouts to reach the next authorized rung even without a resumable session.
- Retry cheap-dispatch failures with Unknown baselines, while keeping opaque checks and pipelines on the ordinary route.
- Capture unconfirmed rate limits without quota claims or stop advice; require explicit `--force-unconfirmed` for launch, including legacy unmarked hook/event packets.
- Escalate passing cheap attempts whose check independence is Unknown, while preserving the ordinary route's behavior.
- Report Unknown workspace changes separately with a non-success ccx exit; retain the child's recorded exit code.
- Keep hook Git deadlines short, add configurable longer manual relay deadlines, and explain snapshot failures and retry steps.
- State Claude's actual edit/tool permissions and report denied checks as not-run without granting unrecorded commands.
- Recognize explicit synthetic Codex usage-limit wording and distinguish billing errors; resolve semantic batch shims to direct native/Node execution or fail closed.
- Fix integration note formatting and explicitly decode retest Git subprocess output as UTF-8 with replacement.
- Keep README quick start first, retain bilingual comparison and eight-layer evidence, and check their content independently of section order.
- Document optimization stage evidence and negative results in English and Chinese, with an offline raw-row
  summary script, explicit budget/EOL/accounting limitations, and updated measured-page pointers. No defaults,
  commands, options, JSON field meanings or exit codes change.
- Fix test-review manifest discovery, repeated-file task citations and whitespace/Markdown punctuation matching;
  keep literal task grounding, independent execution, Unknown handling and default read review unchanged.
- Give test reviewers an execution-free finish instruction; retain manifest diagnostics, confirmation errors,
  per-call reviewer settings and native CLI costs alongside the existing API-equivalent estimate.
- Add opt-in `review.tests_model` / `review.tests_effort`, replay reviewer flags and repeated `--unit-cap MODEL=USD`;
  replace replay confirmation's plan mode with the existing read-only dontAsk/tool allowlist.
- Record the first-round 29-unit diagnosis without hidden-test text; all new validation uses fake CLIs.
- Improve opt-in test review with pre-change Python interfaces and a behaviour checklist prompt; preserve original
  task wording, accept rendered Markdown link labels, and retain interface/checklist evidence.
- Accept vendor-qualified test reviewer pins and the replay's `--review-model` alias; preserve cross-vendor and
  native-budget guards, default read review, existing options, scores, verdicts and exit codes.
- Document all eight missed R2 wrong receipts and twelve Unknowns, dry-run reservations, and unresolved evidence limits.
- Forward saved original wording before the separately labelled assigned task in test-review generation and confirmation;
  retain duplicate content and truncation notices, reuse saved captures on resume, and validate quotes per source.
- Add experimental opt-in task-derived test review (`review.mode=tests`), real unittest execution, failure evidence,
  and explicit Unknown outcomes; preserve read-review prompts, legacy trigger settings, commands and exit codes.
- Add an offline-first pg3b replay audit with pinned reconstruction, budget reservations, hidden-material separation,
  denominator-preserving metrics, and the opt-in r5 `ccx2rt` arm. Real evaluation remains not run.
- Preserve original task text through run records, resumes and replay jobs (`--user-task-file` for a separate original),
  and give generated test subprocesses only an allowlisted runtime environment rather than parent credentials.
- Route test-method runtime exceptions through failure confirmation; audit the main checkout's saved pg3b data,
  mark report-based receipt inference, reuse named local exercise caches, and filter binary cache diff blocks.
- Accept `polyglot-benchmark.git` cache names, explicitly decode pin-check subprocess output as UTF-8, and retain
  the exact opt-in arm assertion with `ccx2rt` added.
- Fix experimental P4 resumed-session cost accounting to charge validated cumulative deltas, fail closed on missing or inconsistent receipts, and add read-only result replay with explicit resume-budget uncertainty.
- Add an experimental, default-off P4 long-session evaluation planner, isolated execution engine, one-line receipt boundary, frozen code-only 12-task history set, full offline parent/reference output and fake-CLI checks. Explicit --run --budget enables bounded step-budget scheduling with per-invocation lead/child caps and an operational overrun envelope; no absolute billing-cap or performance claim.
- Add opt-in Stage 5 long-session gates, vendor/model side-cost evidence and read-only historical replay.
  Preserve Stage 4 defaults and verdicts; add cache-only selection excluding development/final tasks,
  with explicit shortfall reporting and no model call for incomplete selections.
  Document installed-only arm equivalence as Unknown and stop before introducing a weaker simulation.
- Pin P5 native checkout and the absolute acceptance interpreter; require untouched parent whole-suite baselines.
  Preserve baseline/reference failures and incomplete episodes; exclude without consulting model results.
- Add default-off full host-check artifacts and focused-context prompts, plus the opt-in luna/medium
  ccxlongcheap arm and independent three-arm summaries. Estimate visible first-turn content offline without
  inventing unavailable system-token attribution or claiming measured savings.
- Add an explicit cache-only P5 reselection tool requiring compatible parent full checks and passing reference full and hidden checks, excluding previously audited tasks without using model outcomes.
- Ensure Windows P5 units and validation actually materialize CRLF through Git's conversion into an empty export directory; retain actual EOL counts and respect explicit attributes without adding a non-Windows setting.
- Install from PyPI with `pipx install relayline`.
- Add a first-field headline to serialized compact receipts, including P4 execution-ok receipts whose checks failed,
  while preserving existing JSON meanings, commands, options, verdict defaults and exit codes. Document execution versus
  acceptance and audit all eight historical P4 lead responses without changing their results or evaluation protocol.
- `headline` is a new default-on display field, not a new verdict (default check output retention: see the
  check-baseline entries above).
- Add an experimental, default-off `--codex-workspace-tmp` evaluation launcher for workspace-write Codex runs and resumes, without changing sandbox permissions or product defaults.
- Require the Codex preflight canary to create, write, read, and remove a temporary directory; reuse existing sandbox metadata and add the temporary-directory policy to row fingerprints.
- Retain redacted lead and ccx sub-agent event/stderr streams for every r5 result under invocation-specific artifacts, with file hashes and relative references.
- Record a measured Windows temporary-directory probe and fake-CLI regressions; no command or option was removed, and existing receipt fields, exit codes, and scoring rules are retained.
- Add opt-in `lead.slim_small` guidance so clearly small tasks can skip the preliminary ccx refusal call and brief;
  managed context and turn hooks render it from one source. Existing defaults, commands and receipt semantics stay.
- Add the `ccx3cand` r5 arm, a second deterministic 30-exercise split excluding the prior splits, and an offline
  historical-stream overhead audit. No paid evaluation or savings verdict is included.
- Add experimental, default-off `routing.small_self_run` lead refusal (`--force` bypass) and
  `routing.strict_escalate` starting-rung guard; preserve existing commands, default JSON and exit codes.
- Add opt-in `ccx2small` evaluation wiring and reproducible offline development-data calibration;
  effectiveness remains Unknown and thresholds/defaults are unchanged.
- Add experimental, default-off `delegate.user_words`, an 8000-character configurable cap, and
  `ccx run --user-words-file` to carry sanitized original interface requirements alongside the lead's brief;
  reuse the snapshot on retries and resume without adding original text to the accounting ledger.
- Add opt-in `ccx2uw` evaluation arm with ccx2's unchanged lead instructions and flags, unit-local config
  readback, and `user_words_mode` telemetry. Evidence: engineering checks only; correctness benefit unknown.
  Existing commands, options, exit codes and verdict rules are preserved.
- Decode fake Codex/Claude prompt pipes explicitly as UTF-8, matching the runner's byte encoding even with
  Windows cp936 stdio; cover Chinese prompt artifacts, retry, resume and fallback under forced legacy stdio.
  Preserve already-decoded StringIO input supplied by runpy wrappers used in evaluation and review tests.
- Keep completed hook hints at the existing deadline and move session-start archival to a windowless background
  worker with an OS lock and child reaping; preserve normal output, timeout defaults and exit codes.
- Read the ledger once per report invocation, including nested statistics, and cache unchanged Codex discovery
  headers in process. Keep JSON fields and all commands/options; add synthetic timings and exact output regressions.
- Serialize archival with resume restoration and running-state publication, skip active sessions, bound external
  archive commands to 30 seconds with child cleanup, and resolve relative hub paths before launching workers.
- Reuse process-group/tree cleanup for archive timeouts, including Windows command wrappers; avoid waiting again
  on descendant-owned output pipes after timeout.
- Keep resume best effort when the archive lock budget expires, recording `archive_restore_lock_timeout` in the
  run record; retain existing cleanup/retry assertions while scoping their fake to the archive command.
- Add the opt-in `fresh` evaluation task set: 30 pinned Exercism Python exercises selected by a fixed salted hash,
  excluding all 34 polyglot Python exercises and two stubs already passing their hidden tests.
- Add the experimental `ccx2cand` evaluation arm with unit-local user wording and small-task/strict-escalation
  switches, pre-launch assertions, required `--files` guidance, routing/source telemetry and fresh-specific summaries.
  Keep existing commands, options, defaults, result fields and exit codes; extend the offline grader for fresh/exemplar.
- Offline context/memory retest manifests with historical $4/$3 budget estimates, six memory cases and a separate startup-payload probe.
- Explicit-file cross-vendor ledger/CLI reconciliation with native usage extraction and per-attempt Unknown preservation.
- A descriptive task-type/model fit board with sample counts and failure-inclusive cost per success.
- Add experimental, default-off P4 `--native-checkout` and `--focused-retry` evaluation flags, an offline `--validate-native` audit, and final-split three-arm dry-run coverage; preserve existing defaults, options, JSON meanings and acceptance rules.
- Add a read-only historical P4 command/exit overlap report; retain independent acceptance because check timing and file-tree binding are unavailable.
- Add experimental, default-off cheap-first dispatch with independent acceptance, baseline-aware failure escalation, and separate first/escalation/recovery cost records.
- Add a six-task P4 `ccxcheapfirst` dry-run plan against `self`, a $8 operational envelope guard, and early stopping above a 30% escalation rate; real-model savings and accuracy remain Unknown.
- Preserve existing commands, options, default routing, JSON meanings and exit codes; exercise the opt-in path through fake-CLI subprocess regression tests.
- Add an opt-in experimental quota handoff: conservative protocol signal recognition, Claude StopFailure capture with
  durable notification, and explicit budgeted cross-vendor new-lead preparation/launch. Preserve existing delegation
  semantics, commands and options; fake CLI checks do not establish real quota recovery or desktop hook execution.
- Add an opt-in, offline contract diagnostic with a source-free extractive process, validated citations and immutable
  hashes; add scoped evidence labels without changing existing verdicts or review defaults.
- Add an offline 15-unit historical pg3b diagnostic with dry-run reservations capped at $8 and deterministic,
  controller-only human-table matching. No real model calls, new catch-rate claims or default changes.
- Add bilingual offline tier/queue diagnostics using synthetic resolver inputs and fake CLIs, including
  two rounds at queue widths 1/3/10, isolated dispatcher timings, fixture-topology/load limitations,
  and a recommendation to prioritize a future save-versus-balanced workflow comparison; no product defaults change.
- Unified test preregistration: change log for 2026-11-11. G1 and G2 move to pin `9305fd82` with `--codex-home`
  after the empty Codex home (#320) and receipt-error handling (#321) were fixed. G3 is rerun from the start as
  `unified-g3r` after an environment stop.
- Add the 2026-11-07 unified evaluation pre-registration in `docs/research/prereg/`: G1–G4 this round (one switch
  each, pinned to the main commit after #314); G5/G6 moved out with what they lack. No code or default changes.
- Narrow the English and Chinese README introductions and setup introduction to experimental quota continuity, shared context/memory and one cross-tool ledger; retain the eight-layer explanation and qualified measurements after quick start.
- Add an opt-in installed-wheel walkthrough (`pip wheel`, a clean venv and installed entry point outside the checkout, fake CLIs only), run it in package CI and a dedicated Linux job, and document macOS's CI-only evidence.
- Preserve all commands, options, defaults, JSON meanings, exit codes and verdict rules; existing editable walkthrough mode remains the default.
- Add an offline, credential-free newcomer walkthrough with isolated homes, fake CLIs, retained logs and explicit installation-failure reporting; exercise setup, doctor, demo/UI exports and the README first delegation.
- Clarify setup's README working-directory requirement and show inspection plus both acceptance and rejection verdict commands. Existing commands, options, defaults, JSON meanings and exit codes are unchanged.

## 0.6.0 — 2026-11-04 (receipts you can read, memory suggestions, daily UI; retested and limits published)
- `ccx q resume` continues the session of the run a `doing` piece was in the middle of (found by its `q:<id>` label,
  a review's fix round included) instead of starting the piece over, and tells the sub-agent it was stopped. A piece
  whose run had finished before `q run` was killed is marked done without running again (`restored: finished`).
  Before, the item only learned its run id when the run returned, which a killed `q run` never reached (r2 4-I).
- `ccx autonomy` (K4): how much the project manager does without asking. L0 only proposes (`ccx run --project`
  answers with a `plan`: agent, model, mode, `expected_usd`), L1 (the default) dispatches read-only runs and stops
  before a run that may edit files, L2 dispatches both and merges a small `--worktree` branch whose check passed and
  whose review said pass into the project's working branch, only where the person allowed it for that project
  (`ccx autonomy set L2 --project NAME --auto-merge on`) and never into `main` or another protected branch.
  `ccx run --approved` passes an L0/L1 stop after the person said yes; `--autonomy L?` sets one run's level; a
  project's own `.ccx/autonomy.toml` can only lower it. `[autonomy]` in `config/tiers.toml`, `autonomy.level` in
  `ccx config set`; the project-manager skill's section 6 follows the level.
- `ccx intake list|pull|ask|done`: tasks from outside. Issues you open with the label `ccx-task` in a PRIVATE
  repository of yours (`ccx config set intake.github owner/repo`) become tasks for the local lead; it asks for an
  approval and reports (result, PR/branch, cost, what was not verified) as comments on the same issue. Only issues
  and comments by the account `gh` is signed in as count (others are skipped and logged once), a public repository
  is refused, a pulled issue is never handed out twice (`<hub>/ccx/intake.json`), and nothing runs on a timer.
  `ccx.intake.pending(p)` gives the open count for other tools. Docs: `docs/intake.md`, with how to reach the lead
  from a phone by Remote Control (checked against Claude Code 2.1.309) and the feasibility of GitHub Projects and a
  self-hosted runner (not implemented).
- The board's private-GitHub helpers moved to `ccx/ghpriv.py`, shared by the board and the intake.
- `ccx ui` is the manager's board (K6): every project in the `ccx projects` catalog (its work queue even without a
  recent run here, its approval lines quoted, quiet projects in one line), and this month's sub-agent spend and saving
  from `ccx report`'s rule, labelled as a relative estimate. Buttons that change something (stop, verify, one more
  round / retry / continue, a raised cap, let it edit, `q done` / `q budget` / `q resume`) run their ccx command from
  the page: the page names the button, the server answers the exact command with a one-time nonce, and the second
  click runs it once (same origin, token, JSON only; a fixed command list as an argument list, no shell, no window;
  logged in `<hub>/ccx/ui-actions.jsonl`). Optional slots show K4's autonomy level and K5's inbox when those exist.
- Fix: the page's "continue the queue" command was `ccx q resume --cwd DIR`, which argparse rejects; it is now
  `ccx q --cwd DIR resume`. The page gets a phone layout below 720px.
- Shared memory (proposal L, L1–L3). `ccx mem search` ranks notes by BM25 (rare words count more, not every word
  is needed; `--all-words` keeps the old filter, `--limit N`, default 10). Five fixed kinds — preference,
  constraint, fact, pitfall, event, plus other: `ccx mem add --kind`, older notes guessed from topic and words when
  read (`ccx mem kinds --list`). `ccx mem compact --by project` writes one short block per project to
  `memory/scenes.md`. New `[memory]` settings, both off until the H11 trial ends on 2026-11-01: `by_kind` (a start
  carries new preferences and constraints only, briefs pick by BM25 without events) and `start_scene` (a start adds
  this project's block); `ccx config set memory.by_kind true`. On a fixed 40-note, 10-query set
  (`tests/memory_bench.py`), relevant notes in the first 3: search 7 → 11 of 13, briefs 11 → 12.
- Session hooks have a time limit (L4): `ccx mem delta`, `ccx turn` and `ccx lead --hint` run in a worker thread
  and, past `[hooks] timeout_s` (default 2 s, `ccx config set hooks.timeout_s N`, 0 = off), print nothing and exit 0
  instead of holding up the session start or the turn. Each one is logged in `<hub>/ccx/hook-timeouts.jsonl`
  (command, seconds, the step it was in); `ccx doctor` shows the count of the last 7 days.
- `ccx skills stats [--days N] [--json]` (L7): how often each shared skill was loaded in Claude Code (Skill tool,
  /name) and Codex (reading its SKILL.md) and when last, from the tools' session files; the ones never loaded and the
  estimated tokens their descriptions take each turn (from characters). Read only, deletes nothing.
- `ccx setup` has an optional step for a new hub (L6): on a terminal it offers once to read the last 7 days of
  Claude Code / Codex sessions with `ccx mem suggest`'s rules (no model) and asks about each preference or pitfall;
  only a yes writes a note (`ccx mem accept`'s path), the rest wait in `ccx mem suggestions`.
- Suggested notes leave out more one-off text (for L6, which reads several sessions at once): a sentence naming a
  PR / issue / commit / proposal id, one that opens with a work verb ("修…", "fix …"), a question or a choice still
  open ("要不要…", "等你决定"), the lead's "right now / 今天" status lines, and the person's half-sentences that open
  with a connective ("然后…", "就是…") or are under 10 characters. Agreement with blind labels: the earlier held-out
  set 13/30 -> 22/30 (good notes kept 5/7 both times; its misses were seen while writing the rules, so it is no
  longer held out), the set the rules were tuned on 21/30 -> 23/30, and 8 suggestions waiting on a real hub 3/8 -> 8/8.
- Warm lanes, off by default: `ccx batch --lanes N` and `ccx q run --lanes N` (`[lanes] default = 0`) cut pieces for
  the same project, agent and read/write mode into at most N lanes; a lane's first piece starts a sub-session and each
  later one continues it as a new task, while lanes run side by side. Each piece stays its own ccx run (own `--check`,
  ledger row, undo snapshot; one commit per piece in a worktree). A piece that does not finish cleanly, a piece that
  used more than `[lanes] max_tokens` (200k), or `max_blocks` (5) pieces hand the next piece a fresh session.
  Measured on round 2's ten small modules (`scripts/eval/warm_lanes.py`, n = 2, Codex luna low): ~40% cheaper than
  one fresh run per piece but not fewer tokens and slower; one run doing all ten is cheaper still
  (docs/research/2026-10-25-warm-lanes.md).
- Round 3 eval (`scripts/eval/r3.py`, `tasks_r3.py`; report `docs/research/2026-10-25-r3.md`): a sonnet lead doing it
  itself vs handing it to Claude Code's built-in Agent sub-agent (haiku) vs `ccx run --tradeoff save --review on
  --context auto`, on 10 multi-file tasks with one requirement to infer. All 60 units right (ceiling); cost per
  success $0.045 / $0.069 / $0.071; ccx vs built-in: same total spend, 25% fewer lead tokens, 26 s slower.
- L8 evidence: finding/reading files is a median 1.9% of a sub-agent's tokens (max 5.3%), so L8 is not built.
- L5 fixed memory test (`scripts/eval/l5_memory.py`): one side writes a note, the other side's new session uses it;
  memory on 15/24 vs off 2/24 (McNemar p = 0.0002); one note never picked by `memory.for_brief` (trailing punctuation,
  stop words).
- Fix: a sub-agent's brief picks shared notes by words without the dots and dashes at their ends (`JSON.` is `json`)
  and without common English and Chinese words (`the`, `with`, `我们`, `这个`). The L5 `mem-json` note, missed 4 of 4
  runs, is now picked; over the 6 L5 cases unrelated notes picked fell from 12 to 1 (`tests/test_brief_words.py`).
  Same number of notes as before.
- `ccx run` and `ccx resume` end their JSON with a `recap` key, one line with run_id, status, check, review, cost
  and `next: ccx show <id>`, so a lead piping the output through `tail` still has the run_id. Other keys unchanged.
- `scripts/collect_changes.py` no longer crashes printing its preview on a GBK (or other legacy) console; unprintable
  characters become `?` in the preview only, the file it writes is unchanged UTF-8.
- Claude sessions are found again when the project sits in a deep folder: Claude Code cuts a project folder name
  past 200 characters to 200 plus `-<hash>`, and the full path can pass Windows' 260-character limit. Shared work
  context, the lead's session lookup, killed-run spend and sub-agent spend all used the full name and silently found
  nothing (seen in round 3's pilot).
- `scripts/eval/r4.py`: round 4. Cheap models given the raw request with no lead (luna, luna + review, haiku,
  deepseek-flash; sonnet as reference) and self / built-in / ccx in a lead session that already holds ~110k tokens of
  history. Report: `docs/research/2026-10-26-r4.md`.
- `scripts/eval/r5.py` + `tasks_r5.py`: round 5 on ten real changes from this repository's history (the whole code
  base at the parent commit, the commit's own tests hidden); arms self / built-in / ccx / direct. Plan:
  `docs/research/2026-10-26-r5-plan.md`.
- `ccx resume` keeps the run's label, acceptance command and risk when it continues the same task: a lead's fix
  round was never checked, and a queue piece lost its `q:<id>` label (round 5 pilot).
- Claude sub-agents' result schema requires only `status` and `summary`: Claude Code made the model re-send a result
  missing an optional key, 51 extra turns over 10 of 181 runs in rounds 4-5. Codex keeps the strict schema.
- `ccx resume` refuses while a run of that session is still alive (the run itself, its fix round or a resume of it)
  and says to wait with `ccx show` or `ccx stop` it: a lead whose Bash call timed out resumed mid fix round and Codex
  refused the second writer (round 5).
- Shared work context keeps the person's newest ask up to 3000 characters (older asks 500, total cap unchanged): a
  1.6k-character spec was cut at 500 and the sub-agent never saw the interface its lead had misread (round 5).
- A sub-agent's rules no longer say "do not delegate to other agents" next to a request to use its own sub-agents
  (a Codex sub-agent stopped as blocked on that); the rule is about handing the task on to another CLI.
- Windows: Codex sub-agents get a short shell note (read files with `Get-Content -Encoding UTF8` or Python, no bash
  heredocs): plain Get-Content in PowerShell 5.1 showed UTF-8 Chinese as mojibake and a round-5 run gave up.
- Round 5 report (`docs/research/2026-10-26-r5.md`): ten real changes from this repository as large tasks. Self 19/20
  at $0.211 per success, built-in sub-agent 19/20 at $0.155, ccx 17/20 at $0.248, a cheap model alone 16/20 at $0.054;
  every ccx and direct failure traced to its cause.
- `ccx ui`: a refused POST (bad Origin, token or Host) reads the request body before answering, so Windows no longer
  resets the connection and the client gets the 403 instead of ConnectionAbortedError (a flaky CI test, now also 10 s
  faster).
- Independent review raises `[must]` only for real problems with the asked-for change (round 5: fix rounds were
  spent on robustness the task never asked for, and units with review issues were not more often right): the
  reviewer must quote the task sentence a `[must]` rests on, or name the existing behaviour, test or task-named
  input it breaks; hardening, extra validation, unasked edge cases, style and extra tests are `[note]`. A `[must]`
  that labels itself out of scope right after the tag ("(out of scope)", "Hardening:", "not asked for", ...) counts
  as a note and starts no fix round.
- Review fix rounds: at most one per run (`[review] fix_rounds` is 0 or 1; larger counts as 1, and the round
  counter now increases so a larger value can no longer loop); the fix round's own review is judged against the
  first run's task instead of the issue list it was handed, and the fix brief says not to add unasked hardening.
- `ccx show <run_id> --wait [SECONDS]` (default 540, under a 10-minute tool-call limit) blocks until the run is
  finished and prints the same compact result as `ccx run`, recap line included; when the run started a review fix
  round it waits for that and reports the last run of the chain. Still running at the end: `status: running` and
  `next: ccx show <id> --wait`, exit 0. `ccx run --bg` and the "still working" refusal of `ccx resume` point to it:
  a lead whose Bash call timed out lost the result and resumed mid fix round (round 5).
- The compact result of a write run in a git repo has a `diffstat` line (`git diff --shortstat` since the run's
  undo snapshot, plus new untracked files), so the lead needs no `git diff` / `git status` of its own after each
  run (round 5). No git or no snapshot: the key is left out.
- agent-delegate skill: a short "Delegate cheaply" section from round 5's lead transcripts. The brief is the
  person's request verbatim (interfaces, names, strings, numbers unchanged) plus known paths and the acceptance
  command, without reading the code base first; long work goes `ccx run --bg` then `ccx show <run_id> --wait`
  (no `tail`/`head` pipes, no resume of a running run); a passed check plus files_changed / diffstat is enough;
  `--review` stays auto; the sub-agent never commits. The brief template and the Chinese README say the same.
- Round-5 evaluation: an opt-in arm `ccx2` (`--arms ccx2`) whose lead follows that guidance, next to the unchanged
  `ccx` arm; the default schedule is unchanged, `summary` reports it, unknown arms are refused.
- Round-5 evaluation: an opt-in arm `builtin2` (`--arms builtin2`): builtin's Agent-tool hand-off with ccx2's brief
  and acceptance wording shared word for word (`LEAN_BRIEF` / `LEAN_ACCEPT`), so ccx2 vs builtin2 differ only in how
  the work is handed away; the worker runs the acceptance command and reports status, check, files_changed and
  diffstat. ccx2's prompt and the default schedule are unchanged.
- Sub-agent prompts: when the task names a command, hook or script, test through it as a separate process from a
  directory outside the repository (an in-process call does not test the wiring); never change what an existing
  test sets up or asserts to make a change pass (`WIRING`, `KEEP_TESTS`).
- Review: a new [must] for any failure of the task's behaviour on its normal path, silent ones included (undefined
  names, swallowed exceptions, imports or subprocesses that only work from the repo). Pre-existing test files the
  change edited (`edited_tests`) are flagged in the brief, always count as weak evidence in auto mode, and are
  shown in the run summary even when no review runs.
- Checks: a pytest exit 4/5 is `check_broken` (no escalation, no review, not learned as a failure); `ccx run --check`
  rejects `tests/...py` paths that don't exist, naming close matches; `ccx resume --check CMD` replaces the stored
  check; unquoted `*`/`?` are expanded on Windows. `review_failed` and `check_broken` runs print `ok: false` with
  `needs_lead`, and `ccx run`/`resume` exit 2 for them.
- Sub-agents are told to iterate with targeted test runs (one file, `-x`, `-k NAME`) and run the full acceptance
  check once at the end, instead of re-running the whole check after every edit.
- `ccx run/resume --check` naming a test file that does not exist: a near-identical name (a typo) is swapped in with a
  one-line notice on stderr; otherwise the error also lists the test files that do exist.
- The independent review now runs while ccx runs its own acceptance check, instead of after it. It is told the
  command and is only counted when the check passes; a failed or broken check stops the review and drops it.
  `--review off` is unchanged.
- `check_broken` is handled like the other failures: it ends a lane's session, gets its own card and history line in
  the dashboard, and the work queue treats it as needing the lead.
- Round 5 follow-up in docs/research/2026-10-26-r5.md §7: after #126–#129, ccx as the agent-delegate skill now teaches
  it was right 19/20 and 20/20 at $0.131 / $0.116 per success (builtin 17/20 at $0.202 beside it); the lean lead recipe
  alone cut cost and correctness (builtin2 17/20); wall time is still ~2.7× the lead working alone.
- Sub-agents with a `--check` are told to run only the tests touching their change and the full check at most once:
  ccx runs it again outside their sandbox and that result counts. The review fix round says the same.
- `--check` naming a missing `tests/X.py` now uses the existing `tests/X_*.py` files (an explicit list), with a
  one-line notice; the typo match stays as the fallback.
- `tests/test_recover.py` sweep tests skip with a reason when the `--bg` ccx process cannot be killed (a sandbox)
  instead of timing out.
- Evaluations start from a clean room: `scripts/eval/preflight.py` checks the machine before `r5.py run` (another eval,
  pytest, `ccx run`, `codex exec` or `claude -p` running, modified code, a dedicated Codex home, the work dir and the
  folders above it, a canary lead that must see only the project's instructions and must fail to read a denied
  folder) and refuses to start on any problem unless `--force-unclean`, which every row records; checking alone
  changes nothing on disk. Each unit gets an allow-listed environment, its own TMP / git identity / CCX_CONFIG /
  DSH_HOME / home for Codex and dsh, Claude without user settings, hooks, CLAUDE.md, skills or auto-memory (deny rules
  in the `//c/...` form for the real homes, every project's memory and transcripts, `~/.agents`), Codex in a dedicated
  CODEX_HOME; its processes start suspended in a Job Object and leftovers are killed and logged. Rows carry
  `fingerprint` (commit, task-file and tiers hashes, CLI versions, models, python / pytest / OS, isolation,
  concurrency, preflight result), `audit`, `leftovers` and `env_clean`; commit, versions and the machine are
  re-checked between units. `r5.py summary --tag` / `export --tag` keep rounds apart.
- New opt-in knobs for sub-agents, unchanged by default: `CCX_CLAUDE_SETTING_SOURCES` (`--setting-sources`),
  `CCX_CLAUDE_SETTINGS` (a JSON file merged into `--settings`), `CCX_CLAUDE_NO_SKILLS=1` (`--disable-slash-commands
  --strict-mcp-config` at every effort), `CCX_CODEX_ISOLATE=1` (`--ignore-user-config --ignore-rules`, Codex memories
  off, at every effort), `CCX_AGENT_HOME` (HOME / USERPROFILE of Codex and dsh sub-agents).
- Evaluation: a hold-out task set (`scripts/eval/tasks_holdout.py`), 10 real past changes of this repository that
  were never used while tuning on round 5 (other commits, other feature areas, same size band: 13-86 changed lines,
  1-4 files, one hidden test file each). `scripts/eval/r5.py run --taskset holdout` runs it (results in their own
  file, the task file's hash in every row); r5 stays the default. `scripts/eval/holdout_check.py` checks every task:
  the hidden test fails at the parent and passes at the commit, size in band, nothing shared with r5.
- Evaluation: a task may `deselect` unrelated tests that fail at random under load (test_bg_run in two hold-out
  tasks); hold-out units leave nothing in the work dir after scoring (repository and hub removed, the lead stream
  moved to `.ccx/eval/r5/streams/<tag>/`), so a later round cannot find an earlier round's answer; the checkout's
  other git worktrees are denied to unit agents and flagged by the audit like the checkout itself.
- Skills brought in line with current behaviour (#135): agent-delegate's result checks are one list in section 4
  (`needs_lead`, `edited_tests`, `check_broken`, the review fix round ccx runs itself; judge `kind` only after
  `ccx show <run_id> --wait`, and a `review_issues` left there means no fix round ran), the duplicated cheap-side and
  project-lookup text is shortened, and `ccx stop` and project memory are taught. project-manager keeps its default
  `--review on`, waits with `ccx show <run_id> --wait`, and names `ccx ui`, `say`/`board`/`peek`, `intake` (its
  comments go to the person first), `stats`/`report`. task-checkpoint resumes a ccx step with
  `ccx task resume <task>`. rubric.md and three-way.md no longer claim ccx is usually cheapest per right task
  (round 5 says otherwise). The Chinese notes follow. New test `tests/test_skills_core.py`: every core feature is
  still named in some SKILL.md and some README.zh.md, and every ccx command, subcommand, fixed value and flag in any
  skill doc exists (replaces the project-manager-only check).
- `namecheck`: after a write run, a static check (stdlib `ast` + `symtable`, a few ms a file) of the functions the
  run changed for names no scope defines, i.e. a NameError waiting on that path. Round 5 shipped two such bugs past
  passing tests (an import missing behind `except Exception`). Default `warn`: hits go to the record (`namecheck`),
  the compact result and the review brief as weak evidence, and keep the run from the 12 h probable verdict;
  `fail` turns a hit into `check_failed` (check `ccx namecheck --run <id>`, reason `namecheck`; the acceptance
  command is not run, and with a rung left it climbs like a failed check); `off`. Set by `[defaults] namecheck` or
  `ccx run|resume --namecheck`; `ccx resume` keeps the mode the run was started with. New command `ccx namecheck`
  (a run's changes with `--run`, the working tree since `--base`, or whole files; exit 1 on a hit). Per-function resolution, annotations never checked, a fixed builtins set (same
  verdict on 3.11-3.13), BOM-safe, files with star imports, `exec`, `globals()`, module-level `vars()`/`locals()`,
  `sys.modules[__name__]`, builtins writes, enum exports or `import cython` skipped; a name imported only under
  `TYPE_CHECKING` and read at run time is reported; a function counts when its lines changed or it uses a module
  name the run removed.
- `review.changes` names files from the repo root and unquoted (`--full-name`, `core.quotepath=off`): a new file
  in a subfolder run, or a non-ASCII path, was missed or read from the wrong place by the review and the namecheck.
- Review prompt: ccx's independent reviewer (caller `ccx-review`, read mode) no longer gets the builder's "run the
  relevant tests" Finish text; it is told to run no tests or builds (reading with file tools or shell read commands
  stays allowed, so a Codex reviewer can still read), to open further files in one batch and to set
  `verification='not-run'`, and its Finish text points at the brief's Checks. Builders are unchanged. Replay of 10
  recorded round-5 reviews (claude haiku low only): median 29.9 s -> 23.1 s and 5,618 -> 4,362 output tokens per
  review; known real bugs found 15/28 -> 19/28, which at this n means no loss detected, not a gain. A Codex reviewer
  with the new text is not measured.
- Review brief: an opt-in `## Code around the change` block after the diff (`[review] context = true`, default
  false), in what the diff leaves of `max_diff_chars`: the changed functions in full, definitions of names they call
  (same file, or imported from the tree) and tests naming them. Off because the replay found fewer known bugs with
  it (11/28), although reviews took about two-thirds of the time (15.3 s vs 23.1 s).
- `scripts/eval/review_replay.py`: re-runs recorded round-5 reviews with old and new prompts (`--variants
  old,new,finish`) through the real review path (claude haiku low, clean room), with a money cap, and counts the
  known real findings kept. It needs the round-5 work folder of the machine that recorded them.
- Eval: the hold-out set is now 5 tasks of this repository and 5 from two other open-source Python libraries
  (humanize, itsdangerous), sizes 8-86 lines; the 6 candidates left out are kept in `DROPPED` with the reason.
  `scripts/eval/ext_repo.py` reads each other repository once per run, before the canary, out of a clone in a
  temporary folder outside the work dir (`--ext-cache` for local copies) that is then removed, pins the full sha and
  gives every unit the parent's tree as a fresh one-commit repository (no future history). Their tests are scored
  with `PYTHONPATH=src` and `--ext-python`, after the parent's test folder and pytest configuration are put back.
  `holdout_check.py` checks them the same way.
- Eval leak guard for external units: the `--ext-cache` copies are denied and flagged, Claude's WebFetch/WebSearch
  are denied, pip gets no index, and the audit flags `pip install/download`, fetching from GitHub/PyPI, the
  repository's URL and `ext-cache`. The run does not start when `--ext-python` is older than 3.11, lacks the test
  modules or a new enough pytest, has the library itself installed, or sits next to the copies; a change to what is
  installed in it during a unit stops the run. Rows record that Python's versions and the commit date, and the
  summary reports results per repository.
- Eval: `scripts/eval/fixround_replay.py` replays recorded review-driven fix rounds offline, with no model calls. It
  rebuilds the tree before each fix round from the run's start commit plus the diff in its review prompt, and the tree
  after it from the fix round's own review prompt (or the unit's final tree). It runs the task's hidden test on both
  and counts fail->pass / pass->fail / unchanged per review reason, per kind of [must] item and per who started the
  round. A new file cut at 4000 characters is completed from the final tree only when the recorded text is a prefix
  of it; otherwise the round is skipped and counted. `--check-final` re-scores each unit's final tree against
  results.jsonl as a second check.
- Eval: `r5.py summary` / `export` add `by_tag`: per tag and arm, n / right / $ per success and wall median, mean and
  p75, with each round kept apart; the per-arm totals also get `wall_mean` and `wall_p75`.
- `ccx show ID... --any [--wait N]`: every finished run among several ids (`finished`) and the ones still running
  (`running`, as asked, and `next`); one id without `--any` is unchanged.
- `ccx q run` refills a slot as soon as a run finishes instead of waiting for the wave; a run whose attempts hit
  quota/auth stops new submissions (`stopped: backpressure`, or a `backpressure` note when nothing is left open);
  new `ccx q run --bg`. An item routing skipped is tried once per `q run` (also with `--lanes`) instead of looping.
  Refill keeps the batch rules: `--gate`, dep_blocked before each fill, no two runs sharing a file, and a writer
  started beside a running writer gets its own worktree (shared folder when uncommitted); with `--lanes`, a quota
  hit also stops the lanes' next items.
- One runner per queue: a second `q run` / `q resume` while one is alive exits 2 (`stopped: already running`).
  `q ls` shows each running item's run id (`live`), the live `runner` and `last_run`.
- Skills: agent-delegate teaches pipelining several pieces (`q add`, `q run --bg`, `show <live ids> --any --wait`)
  and that on `review_failed` the lead checks the `[must]` items and fixes them itself; task-split says `files`
  decides what runs in parallel.
- `ccx q` for batches of pieces: parallel writers in a git project with no uncommitted change get one worktree each
  (the `ccx batch` rule, one commit per piece on `ccx/<run>`; otherwise they share the folder as before, noted under
  `shared_folder`), and what depends on such a piece waits for your merge + `ccx q done <id> --ok 1` (listed under
  `waiting`; branches nothing waits on under `unmerged`); `q add --plan` reads task-split's `pieces` / `depends_on` /
  `files`, resolves dependencies after every id exists and errors on an unknown id or a cycle (they were dropped
  silently); a failed, blocked or needs_write dependency marks its dependents `dep_blocked` (naming the piece to fix)
  instead of leaving them todo forever (back to todo once settled; `q ls` / `tree` only show it); a task-split piece
  without a brief gets one built from the plan and runs in the mode its own title implies (the split hint made it
  read-only); items naming a common file never run side by side; new `q run --gate` / `q ls --gate` (off by
  default) makes every dependent wait for your verdict; `ccx ui` shows `dep_blocked` pieces as needing a decision.
- `ccx run --bg` refused by routing writes a finished record (kind `not_delegated`), so `ccx show <id> --wait`
  returns at once instead of waiting out its timeout.
- Round-5 evaluation, for the confirmation run (all opt-in; the default schedule, arms and done-keys of old tags are
  unchanged): `--lead-model` / `--lead-effort` (default sonnet medium) recorded in every row, its fingerprint and its
  done-key, with another lead's units summarised as their own arm (`ccx2@opus-high`); an opt-in arm `builtin2r`
  (builtin2 whose worker prompt also carries ccx's KEEP_TESTS and WIRING rules, imported from `ccx/prompts.py`), so
  ccx2 vs builtin2r isolates ccx from those rules; the summary pairs every two arms on shared units (McNemar exact p
  with Holm over the pairs, task-level bootstrap 95% CIs of the cost-per-success and wall-median differences), adds a
  Wilson CI and the right count per round per arm, the wall per phase of units that used ccx (sub-agent attempts,
  checks, reviews, fix rounds, the lead waiting; median and p75) and, with arms `balanced` and `save`, the tier
  decision rule (pass / fail per condition). `--budget` now counts only the tag's own spend (plus `--extra-spent`);
  each unit line and the end of a run print the run, tag and file totals.
- Round-5 evaluation statistics, after review: the `direct` arm (no Claude lead) ignores `--lead-model` /
  `--lead-effort`, so its units keep their key, folder, label and summary arm and are not re-run; the paired summary
  adds an exact sign test over tasks (`task_sign_p`, Holm-adjusted too) and flags McNemar when a task has several
  rounds; each arm adds a task-bootstrap CI of its right rate (`ok_rate_ci_tasks`) and flags the row-level Wilson CI
  then; the cost-per-success CI says how many resamples were left out (`cps_diff_ci_dropped`, `cps_diff_note`);
  the tier rule reports `n/a` (not `fail`) when it cannot tell, and uses the same median as `wall_med`; the phase
  wall counts a review that ran while the check ran once (`overlap_s`, also a review stopped when an earlier
  rung's check failed) and the checks of rungs that failed and climbed
  (ccx now keeps that check's time on the attempt, `check_seconds`); `by_repo` keeps another lead apart; rounds sort
  numerically; builtin2r's worker is told to run the acceptance command instead of the whole suite, so it no longer
  contradicts the WIRING rule.
- `ccx q` queue lock: on Windows it now waits when creating its lock file is denied (a file the last holder just
  unlinked is "delete pending" there, which raised PermissionError instead of FileExistsError and failed the write;
  the likely cause of a parallel `q run` row with no run on Windows CI, not reproduced locally, and that test now
  prints the row). A lasting denial (a folder no file can be created in, or any denial off Windows) fails at once,
  and the wait has a hard deadline (2 x timeout) even when a held lock cannot be taken over, so it never spins
  forever. Only a stale lock is taken over (no longer any lock once the waiter has waited that long): one whose
  mtime is older than the timeout, or one the waiter has watched sit unchanged for longer than the timeout, so a
  lock with a future mtime (clock skew on a shared folder, a restored file) no longer blocks every write. A
  release removes only its own lock (also when its mark could not be written), retrying a denied unlink instead
  of failing the write.
- `ccx q run`: an item that errors reports `status: failed` with the error (and `not_recorded` if writing that back
  failed too) instead of raising, and clears its `live` run id; one that errors after its run keeps that run and
  its cost in the row and the queue, and one whose run itself raised keeps the run id it was started as (and its
  cost, if that run wrote its record); a skipped item reports `status: todo`.
- `ccx trial report` no longer crashes with FileNotFoundError / WinError 3 on a Claude or Codex session folder it
  cannot list (removed while walking, or past the Windows path limit): the session readers walk with `usage.walk`,
  which lists long paths with the `\\?\` prefix (a file past the limit in a shorter folder too) and skips what it
  still cannot list, stat or read; folders come out in the same order as `rglob` gave them. Finding one Claude
  conversation's files follows a symlinked project folder again, and one bad folder entry no longer hides the
  others. A delegated task whose lead conversation's files are gone or unreadable, or whose Codex lead has no
  session file at all, is shown under `unmeasured` with the reason and left out of the comparison instead of
  counting as zero; a lead whose files were read but had no turns in the run's window still counts as zero.
- `ccx trial stop --void REASON` records the trial as void (the running one, or the last one if it has ended);
  `ccx trial report`, `--markdown` and the dashboard show it as void with its reason and claim no saving or result.
  An empty reason is an error. `ccx trial stop` without `--void` is unchanged. `ccx trial start` keeps the trial it
  replaces (void reason included) in `state/trials.jsonl`.
- The H11 trial `trial-20261025` is void (docs/DECISIONS.md): defaults that waited for it (`[memory] by_kind`,
  `[lanes] default`) stay off and are decided by the confirmation run's fast vs save tiers; no default changed.
- Whole-workflow tiers on `--tradeoff`: `save | balanced | fast | cheapest` (new value `cheapest`). task-routing
  `tier_plan` (CLI `task_routing.py tier`) sizes a task from the brief plus `--minutes` / `--files` (any one signal
  is enough; state-machine words match whole words, with plain endings) and says who does it: `self`, `ccx2` (delegated, the lead
  accepts; models picked like save) or `direct` (cheapest: nobody re-checks, `may_be_wrong`). Provisional thresholds
  and per-tier rules in `config/tiers.toml [policy.*]`; a knob 0..1 maps onto save/balanced/fast. `ccx propose` /
  `ccx route` show it under `tier` / `policy`.
- New setting `policy.picked` (`ccx config set policy.picked save|balanced|fast|cheapest|none`, shipped none): the
  tier the person picks. Only it pre-authorises: `ccx propose` for that tier returns `authorized: true` with
  `worth_offering: true` and a `say` line (proposal row `preauthorized`); that proposal's run skips the random A/B
  self-run, keeps the proposal's tier in the ledger, and is refused if the setting changed. A pre-authorisation
  covers one run of that task: a second run with the same id (claimed atomically when the run starts), a run
  sized smaller than the proposal, or a run whose own brief the tier would plan `self` (its hard / uncertain rules)
  is refused; with `--bg` the refusal comes before detaching (a refused detached child leaves a finished `refused`
  record, so `ccx show --wait` ends);
  its answer (`source: tier`) is written only when the run starts (an L0/L1 stop or a routing refusal records
  nothing). Project autonomy L0/L1 still asks before edits; a proposal the picked tier planned `self` is not an
  approval for it either (sent out anyway, its answer is `source: lead`). `policy.picked` sets the tier plan, not the
  models: a plain run still picks models by `--tradeoff` / `defaults.tradeoff`; `proposals.stats` leaves tier-decided proposals out of the H12 chain (`tier_decided`). A
  `--tradeoff` the lead passes authorises nothing (offer-first, A/B and the H11 trial as before). Default tier stays
  `save`. The agent-delegate and task-routing skills say what to do with `authorized: true`.
- A bad `[policy.*]` entry: `ccx propose` falls back to offer-first and shows `tier.error`; `ccx doctor` has a
  `tier policy` row (it reads `policy.picked` as routing does, case-insensitive).
- Ledger: run and proposal rows carry `policy_tier`, `band`, `planned_mode`, `tier_explicit`, `estimate_minutes`;
  a pre-authorised proposal's run has its own band and estimate plus `proposal_band`; run rows also `actual_mode`
  and `resume_chain` (follow-ups of the same task: `ccx resume`, review fix rounds, an
  interrupted run resumed; a board message answered in the session is not one); a proposal answer records
  `actual_mode` and, for a pre-authorised run, `source: tier`.
- `ccx turn` reads the hook's stdin as UTF-8 bytes, BOM dropped (a Chinese prompt on a GBK console was garbled).
- `--tradeoff` help no longer says "initially balanced"; `ccx config set defaults.tradeoff cheapest` is accepted.
- Evaluation: opt-in tier arms for the round-5 script (`scripts/eval/r5.py --arms fast,balanced,save,cheapest`), so
  the confirmation run measures every whole-workflow tier. Each unit's hub has the person's `policy.picked = <tier>`
  (set with `ccx config set`, the choice the arm simulates) and the lead is told the person picked it: fast does it
  itself; balanced and save size the task with `ccx propose --minutes --files` on the person's request verbatim (the
  text its run sends, so the run's own re-plan agrees) and follow its answer (authorized: run its `next` the ccx2
  way; otherwise, or when `ccx run` refuses the proposal, do it itself); cheapest is the shipped cheapest tier as a
  script runs it, propose's `next` without a lead (`ccx run --to codex --tradeoff save --review off`: no explicit
  model, so save's model pick; no fixed `--minutes`, since nobody sizes it, so ccx makes no tier plan for the run and
  its model comes from the brief's keywords as ccx2's does; no review; its `--check` is the repository's whole existing
  suite, the same command for every task of a repository, so it names no hidden test file, and its result is taken as it
  is, while save's climb on a failed ccx re-check can fire), in a hub that picked cheapest, labelled may_be_wrong.
  The explicit `--tradeoff save` wins over the hub's pick and the run is unsized, so ccx plans nothing for it: the row's
  plan says `source: eval-script`, `ccx_planned: false`, and the summary counts plan sources (`plan_sources`); it is not the direct arm under a new name (direct keeps gpt-6-luna low, `--minutes 60` and its
  review). Where save differs from ccx2: save's lead makes one more call (`ccx propose`) and its run carries the
  lead's `--minutes` / `--files`, so its model is picked from that difficulty, while ccx2's run picks from the brief's
  keywords; a save-vs-ccx2 difference is the tier path plus that model pick, not the tier path alone. ccx2 stays the all-delegated baseline; the default
  arms, schedule and done-keys are unchanged. Rows record the tier, what `ccx propose` planned (band, mode,
  authorized, from the unit hub's ledger), the reference change's size (non-test code lines and files, and the band
  those files give), the mode that actually ran, the misbanding (`misband`: the lead's `--files` band vs the
  reference files' band; `misband_overall`: the planned band vs it, which leans over by construction) and whether
  ccx's `--check` passed; every row that used ccx also keeps each run's route (`ccx_routes`: source, difficulty, rung),
  since save's run carries `--minutes` / `--files` and so picks its model from that difficulty while ccx2's falls back
  to keywords; a failed read of this metadata is kept as `bookkeeping_error` and the unit is still scored. A full
  `--lead-model` id is passed to `ccx propose --lead` as its family alias. `summary` adds a `tiers` block per arm
  (right, $/success, wall median/mean/p75, misbanding with its basis, route sources, planned vs actual modes, check
  passed on failures) and `tier_rules` per lead (each with its `pair`), so the balanced-vs-save rule also fires under
  `--lead-model opus`. `run --dry-run` now prints each unit's estimated cost and a per-arm and total estimate against
  the budget (measured r5 means per unit, an Opus lead's share x1.7, tier arms by the mode the shipped tier plans for
  each task; cheapest from the direct arm's mean, which paid a review cheapest does not).
- `ccx run ... --bg --wait N` and `ccx resume ... --bg [--wait N]`: one call instead of `--bg` plus
  `ccx show ID --wait`. The run id goes to stderr at once (flushed), then the same process waits up to N s:
  finished -> the final compact result with recap (exit 0 / 2 as a foreground run); not finished -> exactly what
  plain `--bg` prints. The detached child gets no `--wait`; the wait starts after the routing / autonomy /
  pre-authorisation checks, a refused child (not_delegated, refused) ends it at once, and so does a child that exits
  before its run record exists (state failed, with the end of its log). `ccx resume` accepts `--bg` (it was an
  unknown argument, exit 2) and, like a foreground resume, refuses before detaching when another run is still working in that session (before, plain `resume --bg` printed `started` and `ccx show ID --wait` waited out its timeout); a detached resume that finds the session busy anyway writes a finished `refused` record. A finished waited result also carries the keys a foreground run adds after the run (`route`, `continued_from`, `project`, `autonomy` with the L2 merge outcome), read from the child's own result. The child's argv loses argparse's prefixes of `--wait` (`--wai 540`) too. `--wait` without `--bg` is an error; plain `--bg` and foreground runs are unchanged.
  The `--parallel` help no longer says it switches on by itself for a brief that lists 3+ items.
- Windows: `run_check` turns a single-quoted token with no double quote inside into a double-quoted one, in the
  same word pass as the glob expansion; words are split with the quote state tracked (MSVC rules: `\"` does not end a double-quoted argument), so a `'...'` inside a double-quoted argument (`"print('a b')"`, `--opt="a 'b c' d"`) is left alone (`-k 'a or b'` reached pytest as three words under cmd.exe, exit 4); the
  rewritten command is in `check.ran`, `&&`, `|` and redirects are kept as they are. The check text shown to the
  sub-agent (ccx/prompts.py) is not rewritten yet.
- Run ids handed out up front (`--bg`, `ccx q run`'s `live` id) now come from `ledger.new_run_id`, which creates
  the run folder exclusively, so two runs started in the same second can no longer draw the same id (second + 4
  random hex digits) and share a folder: the second then found the first's `final.lock` (CI flake in
  `test_archive_shared_session_once`). `ccx/delegate.py` draws a foreground run's id the same way. The parallel worktree test
  (`test_unmerged_branches_nothing_waits_on_are_listed`) only prints each piece's result when it fails: its CI
  flake was not reproduced (12/12 local passes, 120 concurrent `git worktree add` + commit clean), so its cause is
  not known; a run-id collision is the one mechanism found that gives exactly 1 of 2, and it is closed now.
- New batch / pipeline throughput eval (`scripts/eval/batch.py`, opt-in, its own results file; r5 and its arms,
  schedule, done-keys and rows are unchanged), planned in `docs/research/2026-10-27-batch-plan.md`: one lead session
  gets several hold-out changes at once, put on one common start (`scripts/eval/batch_start.py`: the first commit
  that has all of them, every batch commit reverted on it with git's three-way revert; a code or test conflict drops
  that change and says so). `batch.py check` builds and checks each batch (holdout_check's band and leakage checks,
  hidden nodes that fail at the start and pass at the end, none of them in the start's test files word for word, the
  start imports, the declared same-file overlap and end). Batches (`scripts/eval/tasks_batch.py`): five changes of
  this repository with one deliberate same-file overlap, its largest conflict-free variant (four: no five-change set
  is both revertible on one start and conflict-free), humanize's four (one overlap) and three (none; neither humanize batch checked
  yet); itsdangerous has no batch (its two candidates' revert conflicted on an earlier try, not re-run). Arms `self`, `builtin` (parallel workers allowed), `ccx-batch`,
  `ccx-pipeline` (`q add --plan`, `q run --bg`, `show <ids> --any --wait`, merge `waiting` / `unmerged`, `q done`)
  and `balanced`; `--lead-model` / `--lead-effort` as r5 (default opus medium). Per unit: wall, lead and sub-agent
  $, hidden tests on the final merged tree (per change and all-right, with regressions), merge conflicts and markers
  left, the lead's turns, requests, tokens, wake-ups and idle ratio (from line arrival times), quota events (every
  ccx attempt, not only the last); round 5's clean room, fingerprint and audit. `run --dry-run` prints the plan and a
  cost estimate (a projection, about $27 for four batches x five arms x two repeats); the summary gives median / p90
  wall per batch and arm and plain paired per-batch numbers with n (no bootstrap). No paid run yet.
- Batch eval fixes after review: hidden test files run with `--continue-on-collection-errors`, so a file that does
  not import (at the start, or a change the lead left out) fails only its own nodes instead of the whole session
  (the first check's empty `start_passed` and false `coupled` came from this; collection errors of every run are
  recorded); the start's commits get a fixed date and a cached check is keyed on the start tree and on the check
  code (`batch_start.py`, `batch.py`), so `run` can reuse it; `without_one`'s cherry-pick fallback settles
  documentation-only conflicts as `revert_all` does; a merge conflict counts once per `CONFLICT` line; review runs
  (label `review:`) are left out of `delegated`; builtin's sub-agent $ is not split when the lead runs on the
  worker's model, and every row keeps the worker model's share as `lead_worker_model_usd`.
- F14 default change: the "explicitly asked to use sub-agents" words are added only with `--parallel`, no longer
  when a brief lists 3 or more items (round 5: 40/100 first runs got them, +$0.007-0.024 a run, no wall gain).
- The sub-task prompt says that delegation / acceptance instructions written for the lead in the shared context
  were already carried out: the sub-agent is the implementer (only for a write run with the shared-context block;
  not ccx's read-only reviewer or read tasks). The shared context for a delegated task also drops a clause only
  when the whole clause is the hand-off ("Do not edit files yourself", "hand the implementation to a sub-agent
  through ccx", ...); specs about delegation itself stay. The block says how many were left out and the run
  record lists them (`shared_context.lead_only_dropped`).
- A resume or review fix round of a write run inherits its chain's undo snapshot: reviewing after resuming a fix
  run sees the whole change, and `ccx undo` of any run in the chain puts back what the chain changed (the output
  says so). Only while nothing changed between the links: after a commit or an edit by the lead, or for a board
  message answered in the session, the run takes its own snapshot, so undo keeps the lead's work.
- `ccx run --parallel` help text no longer says the words are added by themselves for 3+ listed items.
- `edited_tests` (changed pre-existing tests) is shown for every write run, also with `--review off`.
- `[review] cache_ttl` (default off): "5m" or "1h" sets Claude Code's `promptCacheTtl` for ccx's Claude reviewer
  only.
- `ccx fresh` / `ccx handoff` never overwrite a hand-written or edited `.ccx/handoff.md`: it is updated only while it
  is ccx's own unedited copy (its `<!-- ccx:handoff ... -->` header and the same text as a file in
  `.ccx/handoffs/`); otherwise the new handoff lives only in `.ccx/handoffs/` and the result carries
  `latest_skipped` (with `latest` pointing at that file). The session-start hook reads `.ccx/handoffs/` first, so it
  still shows the new one once. A `.ccx/handoff.md` ccx wrote before `.ccx/handoffs/` existed (ccx header, no
  history yet) is copied there once, byte for byte, and then updated as ccx's copy, unless it was modified more
  than a few seconds after its header's time: then the copy is named `...-edited.md`, never counts as ccx's copy,
  and the edited `.ccx/handoff.md` is kept like a hand-written one. Whoever was shown it stays marked as having seen
  it. The comment in `cmd_fresh` that said fresh never wrote `.ccx/handoff.md` is fixed.
  `scripts/eval/preflight_e2e.py` checks the handoff file the command prints, not `.ccx/handoff.md`.
- agent-delegate (SKILL.md + README.zh.md) teaches one call for long work, `ccx run ... --bg --wait 540` with a
  600000 ms shell timeout (Codex / DeepSeek leads set `--wait` about a minute under their own tool timeout), keeps
  `ccx show <run_id> --wait` for a run still going, judges `kind` from either final result, and adds: the lead's own
  sub-agents and ccx never write the same files at once; a ccx writer beside native writers uses `--worktree` or
  `ccx q run`. `scripts/eval/batch.py` counts `run/resume --bg --wait` as a blocking wait, reading the flags with
  quoted text blanked (a brief that mentions `--wait` or `--bg` does not count).
- Docs no longer teach a 70% quota gate for DeepSeek (task-routing SKILL.md, the `ccx run --quota` help,
  `config/tiers.toml`): routing prices quota by its shadow price (E4); the unread `[cash] from_quota` is removed
  from priors.toml. three-way.md no longer calls ccx the cheapest way while saying the built-in sub-agent cost
  less; rubric.md points to `--tier` / `ccx stats` / `ccx verify`, and says a lasting change to an agent's default
  tier is the person's own edit of their hub tiers.toml (`ccx config set` has no per-agent tier key).
- `tests/test_skills_core.py` guards pipelining (`ccx q ...`, `--any`), whole-workflow tiers (`--tradeoff`) and the
  result-reading rules in every skill trim: `namecheck` / `weak`, and the rules themselves by their own wording in
  agent-delegate SKILL.md and README.zh.md (don't re-send a run's brief, never resume a running run, judge `kind`
  only from a final result, `review_issues` after `--wait`, no resume for `review_failed`, re-run tests when the
  check is `weak`, own sub-agents and ccx never write the same files at the same time), plus the one-call wait
  and the removed stale rules. `.gitignore` ignores `.claude/` (local state).
- Eval gates (PR-E): r5 summaries and the tier rule count `env_clean` rows only and report the left-out rows per arm
  and tag, plus pairs lost per side (`lost_pairs`; a pass with a one-sided loss is Unknown); the tier rule's right
  condition is a paired task-bootstrap CI (>= -1 task pass, wholly below fail, else Unknown); a tag runs on one
  pinned commit; every arm splits lead / ccx and lead-only / delegated spend; `--dry-run` prices non-Sonnet leads at
  list prices; opt-in `ccx2-skill` arm with `--claude-isolation ccx-home` (its own `@ccx-home` arm, bundled Claude
  Code skills allowed by name and recorded, a skill canary not yet run against a real claude); per-unit timeline
  (`scripts/eval/r5_timeline.py`).
- Offline experiments: C3 counts a builder run as ccx's check only when the check is one whole statement (no more substring matches such as a single `::test` id). Compound commands are judged by their pytest summary line. Corrected figures: 110 matches, 4 + 7 mismatches (the 7 are 5 sandbox and 2 PowerShell glob).
- Offline experiments: the C4 filter gate counts every planned rescue. A rescue that is unjudged, failed, skipped or cut by the budget is not kept.
- Offline experiments: C2 `generate` runs each test writer in the round-5 clean room and drops files whose brief carried shared notes.
- Offline experiments: C1 reports reviewed trees it could not rebuild (`reviewed_skipped`). C5 and C2 stop when the results file is missing or has no rows. A replay insert rule whose anchor is missing fails the job.
- New `scripts/eval/b1_skip_count.py`: `unsure` is the only review trigger in 1 of 107 first reviews (0.9%) and `tests_miss_change` in 20. The report marks B2's replay as not done.
- Added `[review] fix_rereview` (default `"full"`, unchanged). `"focus"` gives a fix round's review the first review's problems and the fix-only diff. It stays off because its paired replay of 40 round-5 fix-round reviews saved a median of only 2.4 s against a 10 s bar ($0.70 spent). See docs/DECISIONS.md.
- Added `scripts/eval/rereview_replay.py`, an offline paired replay of fix-round reviews (full vs focus). Its summary counts unclear verdicts in an `other` bucket. Its [must] matching requires a shared identifier when the recorded item names no file.
- Dropped B1 (re-review only when the sub-agent says it is unsure): 2/120 (1.7%) of reviews are triggered that way only, below the 5% bar.
- `ccx batch` with uncommitted changes: parallel writers no longer get worktrees made from the last commit (which
  lacked those changes); like `ccx q run`, they share the project folder and the output lists them under
  `shared_folder` with "commit first" and "keep pieces on separate files" (their checks, reviews and undo can see
  each other's edits). Clean repos are unchanged; the plan file itself does not count, also with a non-ASCII name
  (git status is read with `-z`, so quoted names and renames are parsed right); `--lanes` too. A task that sets
  `"worktree": true` in a dirty project keeps its worktree and is listed under `stale_base`. The git check moved to
  `ccx/gitstate.py`, shared by both.
- Codex builder notes: every Codex sub-run (fresh exec and exec resume, any system) is told to print the whole
  exec_command result or at least exit_code and session_id, and to continue a still-running command with
  `write_stdin` instead of starting it again; the Windows note no longer recommends `python -c` (`;` not `&&`, `*` is
  not expanded for python/pytest, Python with quotes/non-ASCII/several statements in a temp .py file, rg patterns in
  single quotes). Checked on codex-cli 0.164.0.
- `ccx run/ask/resume/way`: words after an option join the brief (`ccx resume R --check X "fix"` exited 2); a
  mistyped option still exits 2. A bare word right after a one-value text option's value (`--check make test`,
  `--check pytest tests/x.py`, `--label a b`) exits 2 with "quote a value of several words" instead of quietly
  shortening the check. The agent-delegate skill example puts the brief first.
- Hub config hygiene: a `~/.ccx/config.toml` or `layout.toml` that does not parse prints the file, line/column and a
  Windows-path hint on stderr (the hub fallback was silent); `ccx doctor` has a `ccx config` row (FAIL: does not
  parse, WARN: a control character in a value) and, with a broken `layout.toml`, still prints its whole table with a
  `hub layout` FAIL row (it stopped with a bare JSON error); `ccx init --hub` writes a single-quoted literal string; `ccx setup`
  counts [n/7].
- Claude sub-runs: `errors[]` of a failed result goes into the run's error (e.g. "No conversation found"), and
  `ccx resume` then says to send the task again with `ccx run --new` when that is the final failure (added after
  any other hint, not in its place).
- Eval: harness audit fixes. life.no_leftovers reads the process-audit keys preflight writes (procs, ports, unkilled, worktrees). Unit keys and arms come from r5.unit_key / r5.arm_of, so suffixed units such as ccx2@ccx-home are matched. Setting CODEX_HOME to a test's own home is no longer counted as a private-memory read. Chains are listed only for wrong units; right units keep the same pairs as co_occurring. [must] scope uses the tree the review saw when undo.json records it, with diff_basis on every item. is_test_file no longer counts latest.py-style names as tests. --skip rejects unknown criteria.
- Docs: harness audit report (EN + ZH) corrected after re-running on r5e-r5h: 28 private-memory runs, direct 0/20 on that criterion, direct macro 0.76. The adjusted table separates the eval-environment criterion from the ccx defect fixed in #149. The final-tree [must] bias and the in-diff rules are documented.
- Review fix round: the fixer now gets each [must] item whole (`issues_full`, up to 1500 characters, at most 8; the summary uncut when there are no items), instead of the 300-character form the lead still reads in `review.issues` / `needs_lead`. A review whose `REVIEW: issues` / `REVIEW: pass` line landed in its first item instead of the summary is read by that line (only when the summary names no verdict).
- A write run that says done/partial but changed nothing since its undo snapshot (same HEAD, so a commit of its own counts as a change; no edit; no new file) is `kind: no_changes`: `ok` false with `needs_lead`, not learned from, never auto-judged right; its check is shown as `ran on unchanged tree` (`passed: null`). A label only: no retry. Read runs and ccx's reviewer are untouched. A pre-existing untracked file that is gone counts as a change, and files with non-ASCII names are checked too. It is measured before ccx's check runs on that attempt (also when the check runs inside the escalation loop), so files the check writes are not the builder's. Files that are .gitignore'd or outside the repo are not seen (the hint says so). `ccx q` marks such a piece `failed` (its dependents wait, `restored` = decide), a lane starts the next piece fresh, and `ccx ui` asks the person ("have it make the change" / "already met: accept") instead of showing an ordinary review card.
- `plan_build`'s fix round also gets the planner's [must] items whole (`issues_full`).
- `ccx run --worktree` in a project with uncommitted changes records `base: HEAD, uncommitted changes not included: commit first` (run.json `base_note`, the result's `base`); the run itself is unchanged.
- A Claude reviewer is told to read with Read/Grep/Glob and use Bash only for git diff/log/status, without `cd` (its allow-list refused the `cat` / `rg` the old text offered); Codex's text is unchanged. Claude's `permission_denials` are counted per attempt in run.json and summed in the ledger.
- Lead model by task (opt-in, `ccx config set lead.model_by_task on`; default off, nothing changes when off): where ccx starts or recommends a new lead conversation, its model follows the task's difficulty (the same b as `ccx route`). Up to `easy_max_b` (4.0, about 16 minutes) it uses `[lead_by_task] easy.claude` (sonnet); above that it uses the lead's own model (`[lead] claude`, opus). `--risk critical` always gets the strong lead. `ccx fresh` takes `--minutes` / `--b` (or `--difficulty`) / `--risk`. `ccx handoff` takes `--minutes` / `--difficulty` / `--risk`; it has no `--b`, so `--b` still abbreviates `--by`. Only the easy band adds `--model` (fresh's command line and `--launch`; handoff's `start` line). The hard band passes no `--model`, so the tool keeps the model it normally runs on. handoff's `--minutes` are adjusted by the handing-off lead's estimating bias, as in its own `ccx route`. `ccx route` / `ccx propose` add `new_lead`. They also add `builtin_model` (easy band only; Claude Code's Agent tool `model` for the lead's own sub-agent), but only when route's `choice` did not recommend a built-in sub-agent; when it did, that choice's `how` names the rung's model and wins. fresh, handoff and propose record a `lead_model` ledger event. A running conversation never switches model. An older task-routing copy without `--minutes` support gives no pick instead of an error.
- Skills (EN + ZH): agent-delegate, task-routing and project-manager teach the built-in sub-agent's model (a `builtin` choice's `how` first, then `builtin_model`, else omitted) and the new-lead model.
- Eval: `scripts/eval/r5.py run --lead-model auto` picks each task's lead model with the same rule, as its own arm (`ccx2@auto-medium`). Difficulty comes from a task's minutes, else from its reference change's size band (an oracle stand-in). `--dry-run` shows each pick and the repriced cost, for comparing auto with fixed opus and fixed sonnet. Auto with the reference band is an oracle upper bound: only tasks with pre-estimated minutes count for the on/off decision. An auto unit's done-key leaves out its picked model, so a changed rule never re-runs a done task into the same arm.
- Removed a tracked local test log (`two-way-test-log.txt`) that held personal paths; `*-test-log.txt` is now ignored.
- Queue lock (`ccx q`, Windows CI flake in `test_threads_never_lose_a_write`): threads of one process now take turns on an in-process lock before the lock file (polling was unfair: a writer that had just released took it again before a sleeping waiter woke, and one waiter gave up after 20 s while the others wrote). A waiter's deadline (2 x timeout) now counts from the last time it saw the lock file change hands, with a hard cap of 30 x timeout; waits are short and jittered. The "can this folder be written at all" probe got a unique name per call (two threads in one 15 ms clock tick on Windows < 3.13 drew the same name, and one hit the other's delete-pending probe and failed with a bare PermissionError). A denied release is retried for about 2 s instead of 0.2 s (a lock left behind stalls everyone until it is stale). The in-process wait has the same rules: it fails after 2 x timeout without a turn changing hands, i.e. a thread hung holding the lock. The file deadline counts from when the thread got its turn, so a long in-process wait does not make it fail on its first look at another process's lock. A change of holder is also detected by the holder's token in the lock file (Linux reuses a freed inode at once and has no birth time). Locally: max wait for one write 7.1 s -> 0.2 s (6 threads, 10 ms writes).
- `ccx show ID` without `--wait` follows a review fix round like `--wait`. It reports the chain's final record (with `chain`) and shows a fix round still running as running. While one is about to start it says `fix_round: starting` (ok false, `next` = `--wait`), but not once the run has a verdict or was dismissed. In the moment before the parent tags its fix round it says `fix_round: finishing`. A fix round started in its parent's second is found too (run ids sort by second, then random hex; it was missed when its hex sorted lower). Only the run's own fix round is followed (`review_of`, or the new `review_round` field >= 1), not a later `ccx resume` of it. `--full` of a chain also prints the first run's logs path. A final `review_issues` (no fix round ran) is no longer `ok`: `ccx run` and `ccx batch` now exit 2 for it (they exited 0). The `--bg` output's `check` field (the `ccx show` command) is now `peek`, so it is not read as the acceptance check.
- `review_failed`: the hint, the `ccx ui` card and the agent-delegate skill now say the same thing: the lead checks each [must] against the diff and fixes the real ones itself; another round costs a run and happens only on the person's word (a secondary ui button). `check_broken` and `over_budget` hints name the action their ui button gives. A table-driven test keeps hint, ui and skill in step for every kind.
- After a review fix round the result has `cost_chain`: tokens, API-equivalent and billed $ of every run and review in the chain, from the ledger; `recap`'s cost is the chain's. The per-run fields are unchanged; if the ledger cannot be read, `cost_chain_error` says why instead of the field silently missing.
- Tests: the personal-path hygiene scan now matches home folders in any case (Codex's lowercase `c:\users\...` trust entries) and Claude Code's `C--Users-<name>-...` project-folder names; `All Users` and the `…` placeholder are allowed.
- Docs: measured.md puts the round-5 r5h ccx2 row in context: all four post-fix ccx2 runs (r5e–r5h: 19, 20, 18, 19 of 20, $0.116–0.135 per success), builtin2 (17/20, $0.114 per success), that self/builtin come from the first run on older ccx, and the harness audit headline (76/76 right ccx2 units failed at least one harness criterion). The research index's round-5 row now reads the same in English and Chinese.
- Tests: the queue-lock churn test sets its stop flag before removing the lock file, so a waiter that takes the
  lock in between no longer fails the test (CI ubuntu 3.13 flake after #161).
- eval r5: opt-in arm `ccx2nc` (ccx2 with the unit hub's `[defaults] namecheck = "fail"`, asserted before the lead starts) and `<arm>@auto` entries in `--arms` (that arm's lead model picked per task), so r6a runs ccx2, ccx2nc and ccx2@auto interleaved in one invocation; ccx's shipped namecheck default stays `warn`.
- eval r5: rows record `namecheck_mode` and `ccx_namecheck` (mode, hits, `climbs` past a hit, `final_fail`); the summary's per-arm `namecheck` stats include `climbs_by_it`. A failed unit whose last check was namecheck's stand-in gets `ccx_check_reason = "namecheck"` and is left out of `check_passed_on_fail` (counted as `failed_on_namecheck`).
- ccx run: each attempt keeps its own namecheck result, and an in-loop namecheck failure keeps `check_reason = "namecheck"`, so a climb past a hit stays visible after a clean next rung.
- eval preflight: a unit's process markers end at `@` too, so a ccx2 unit never claims its ccx2@auto-medium sibling's processes.
- Eval clean room (scripts/eval): `--codex-home` is made absolute when parsed and a relative path is refused (r6a:
  `../x` passed preflight but every Codex resolved it from its unit's work dir and failed). Eval Codex runs
  (CCX_CODEX_ISOLATE=1 only) turn off the `plugins`, `remote_plugin` and `apps` features, the eval config.toml gets
  the same `[features]`, a starting run removes the remote plugins codex-cli 0.164 synced into `plugins/`, and the
  home is checked again after every unit (plugins, skills, features, connector / plugin catalog caches): a change
  stops the run. Rows of r5.py and batch.py record `codex_home_after`; rows record `fingerprint.codex_cli` and
  `codex_features_off`. A check-only preflight no longer fails after the canary on a home whose `[features]` table
  a starting run would write.
- eval preflight: the canary judges every text the lead wrote (and its result), not only its last message; an
  isolated lead that answered, then used Read, then ended on a line about the Read was failed as not isolated.
- `ccx ui` review cards: "agent says" (summary, verification) beside "ccx ran" (check command, exit, last output);
  the files actually changed and the diff come from the run's own snapshots (`undo.json` to `end.json` / `after`,
  read-only `/api/judge/<run>`, capped and marked truncated), never the live folder; a red box when the agent's
  file list and the real change differ. Older runs keep the old view with a note.
- `ccx ui` home: a "running now" strip (agent, time, tokens, stop with the usual confirmation); a task without a
  title takes its first piece's.
- `ccx ui` heartbeat: sent again when the tab is shown or focused; a hidden tab says so and the server waits 5
  minutes instead of 60 s. To-do chips are buttons; one aria-live region announces new to-dos.
- `ccx resume` and `ccx task resume` keep the review setting of the run they continue (`--review off` stayed off;
  before, a resume reviewed with the default `auto`); `ccx resume --review X` still overrides it. Run records carry
  `review_mode` (a review fix round keeps the setting of the run it fixes; older records count as `auto`).
- eval seven_func: every check runs with a fresh hub under its own scratch dir and refuses to start when its
  environment would point at the person's hub; its verdict reads rows only from that hub, by task or by label and
  start time. The resume check records `killed_after_s` right after the kill (it included scoring and the resume
  before) plus `resume_s`, and reports `mechanism_ok` (its `ok`: killed run unfinished, same task and session,
  label/check/review inherited, resume rc 0) apart from `task_ok` (the hidden test); its visible test now covers
  `low_stock`, so ccx's own check can catch the mistake the hidden test found.
- seven_func codex-lead: on Windows the hand-off command starts with PowerShell's call operator `&` (a quoted program path is a syntax error without it), as the agent-delegate skill already teaches.
- `ccx ui` Agent conversation page (per project, `#/conv/<project>`): the agents' board threads (`ccx say` /
  `ccx reply`), newest first, each message with who, when, to whom, `via` and its text, always escaped; read only,
  capped in size, a new message shows on the next poll. Two new to-dos on the home page: a thread stopped by the
  machine-message cap, and a message that asks the person (`@person` in its text as a plain mention, not in code; the
  board's `AGENTS.md` rules say so: projects set up earlier re-run `ccx board --init` to get that line). Both link to
  the thread.
- `ccx ui` reply: the person answers a thread from the page, through the same prepare -> confirm (one-time nonce)
  as the other buttons; at most 4000 characters (longer is refused, never cut); written by the board code as one
  message from the person, `via: ui`, never run. It clears the stopped-thread to-do by the board's own rules.
- `ccx q accept <id...>` (or `--all-ready`) lands the pieces a `ccx q run` left on worktree branches: it merges them
  one at a time in dependency order into the branch the project has checked out, runs the joint check (`--check`,
  else each piece's own) after each merge and rolls that merge back when it fails. A merged piece gets the lead's
  verdict, as `ccx q done --ok 1`, and a `q_accept` ledger row. Pieces that are not done (running, failed,
  no_changes, review failed), whose review is still running, that have no evidence (no passed check, review or
  verdict, and no `--check` here) or that wait on a piece not accepted are refused, each with the reason. A conflict
  aborts that merge and skips what waits on it; the other pieces still land. A run you rejected (`ccx verify --ok 0`)
  is refused, even with `--check`. When a rollback does not go through, or the joint check leaves edits in tracked
  files, the batch stops and nothing more is merged on top. A worktree piece given `ccx q done --ok 1` before its
  branch was merged still shows as `unmerged` and can be accepted (`q done` says so). It never pushes and never merges into
  main or another protected branch without `--into-protected`. `--dry-run` shows the plan. The merge steps of
  `ccx autonomy merge` are now shared helpers (its behaviour is unchanged).
- `ccx q ls` prints one line per piece by default (id, state, agent, seconds, $, then what to do next). A worktree
  piece that has not landed shows as `unmerged` with `next: ccx q accept qN`. `--long` prints the old JSON (anything parsing `ccx q ls` as JSON must add `--long`). The
  `q run` summary points `unmerged` / `waiting` pieces at `ccx q accept`.
- `ccx q add --dep 1` means q1 (before, a bare number was an unknown dependency). `ccx q done` takes several ids;
  with `--ok 1`, each needs a passed check or review of its own, or a `--note "<id>: ..."`.
- skills/agent-delegate: a short pipeline section. Hand off independent pieces with `ccx q`, collect them with
  `ccx show --any --wait`, and land finished ones in dependency order with `ccx q accept` while the others run.
- First delegation: a person at a terminal (no lead tool detected, or `--from user`) who names `--to` gets a task
  routing calls too small delegated anyway, on the cheapest rung, with one stderr line saying doing it yourself
  would be cheaper (`route.cheaper_self`); a lead's call is still refused as before. README, docs/install and
  `ccx setup` now suggest the same first command, one a lead's call delegates too.
- Environment failures (the agent CLI's own launcher could not start, seen in its stderr: ShellExecuteExW /
  CreateProcessWithLogonW / orchestrator_helper_launch) end the run as `kind: env` with a fix hint: no climb to a
  pricier rung, no retry, not learned from. The sub-agent's summary and generic "CreateProcess failed" lines do not
  count, so a task about process code still climbs. `ok` is false whenever the status is blocked or failed, in
  `ccx run` and `ccx selftest` alike (exit codes unchanged). A foreground `ccx run` / `resume` on a terminal prints
  one progress line to stderr about every 30 s (`CCX_PROGRESS_SEC`); a lead's piped call gets none.
- `ccx setup` without a terminal shows every remaining step as the exact command (`ccx init --hub`, `ccx sync`,
  `ccx sync --apply`, `ccx doctor`, the first delegation) and changes nothing; a CLI that is not logged in skips the
  selftest (also with `--yes`) and its login is listed first at the end.
- `ccx doctor`: the login row shows the real status line and the login command; the closing lines list what to do in
  order (logins, `ccx init`, then sync); "Codex as lead (sandbox)" is one info line unless `--codex-lead` (or Codex
  runs doctor). The recap after an auth failure points at the login.
- On a terminal, `ccx run` / `resume` / `route` end with two or three plain lines (result, cost, next command);
  piped output is the same JSON as before. `ccx route` labels follow `ui.lang` (English unless set to zh).
- `ccx undo` is listed under Everyday, `--apply` has help text, and a run that changed nothing says so in one line;
  when git cannot list the run's files (base commit gone) it reports `git_error` instead.
- Routing: a one-line edit ("add a line ... to README.md") no longer scores standard dev (T2); it starts on T1.
  Briefs that also carry hard, design or critical work keep their tier, and the pull-down never makes a brief T0.
- README (EN + ZH) states the same rule for the first command: from your own terminal `--to` delegates even a very
  small task; a lead's call still gets it turned back.
- `ccx demo` (also `ccx ui --demo`): `ccx ui` on made-up data in a new folder of the system's temporary folder, no
  account, offline: two projects, runs in every state (the review card with a real snapshot diff and a file mismatch,
  a running run, an environment failure), a three-piece queue with one unmerged piece, a board thread stopped at the
  machine cap and an `@person` question, a month of ledger costs. Marked "demo data" on every page; your hub and tools'
  folders are untouched; a button that would start an agent only shows its command; the folder is removed when the page
  closes or the export is written (`--keep` and `--dir` keep it; `--dir` takes only a new or empty folder or an earlier
  demo). The same data is the headless smoke test `tests/test_demo.py`.
- `ccx ui` switch-lead panel (project page and under a task's history): the current lead, when each lead worked (from
  `.ccx/handoffs/`), and "Continue with Codex / Claude" (DeepSeek where `dsh` is installed). It runs `ccx handoff --to X
  --by <current> --cwd <project>` after the usual second click, from the current lead's conversation file when it is
  there (`--from-transcript ... --no-model`), and shows the handoff file and the one line to paste into the other tool.
  Without that file the page says, before and after, that the handoff is a blank template to fill in first.
  The task timeline shows who was leading and each switch.
- `ccx handoff --cwd DIR` (the project folder; default the current one); its answer carries `paste`, the line to give
  the incoming lead (for dsh and gemini, which show no handoff at start-up, it tells them to read the file).
- New setting `defaults.focused_retry` (default false): when ccx's `--check` fails after the sub-agent said done and
  the next rung is on the same agent, that attempt continues the same session with the failing command and the last
  ~2000 characters of its output, told to fix only what fails (re-running only the failing part when the check's command can select it). Without a session id it starts fresh as before; the
  escalation ladder is unchanged. Off until a measured round shows it does not lower the right-rate.
- Independent review: the brief says ccx already ran the acceptance check ("You need not run it yourself", with the
  end of its output when ccx has it), and a Claude reviewer is asked for one plain git command per Bash call. No new
  permission: in r6a the refused reviewer calls were compound reads (`| head`, `cd && grep`), not test commands.
- `ccx -h`: show and q join Everyday; where, projects, intake, init, uninstall, repair and agents move to a new
  Advanced group; trial, ab, bench, improve and namecheck move to a Developer group listed last. Every command is
  still callable.
- `ccx ui`: a run that stopped on an environment failure (`kind: env`) shows how to fix it (in the page's language),
  `ccx doctor`, and `ccx resume` once fixed, instead of "Try again". An empty overview says what to run first (the same first delegation as README and `ccx setup`) and,
  once this ccx has it, `ccx demo`.
- `ccx sync` dry run: a missing Codex `config.toml` is one line ("will create ... with the hook block") instead of an
  "add hook block" line plus "nothing to import"; a file that does not exist yet says "create" rather than "update
  managed block". A community lead (dsh) found only inside its installed app, not on PATH, is no longer connected by
  default (one optional note instead); one connected before keeps its block, and `ccx uninstall` still removes it.
- `ccx doctor`: rows about ccx's own workings (python, tiers.toml, ccx config, hub format, hub layout, routing prior,
  tier policy, hook timeouts) show only when they are not ok, or with the new `--verbose`; one line says how many
  were left out. The task-routing skill's docs now point to `ccx doctor --verbose` for the "routing prior" row.
- eval (hold-out, batch): a finished unit's stream is moved with shutil.move, so a work dir on another drive than the repo (temp on C:, repo on D:) no longer fails every unit with WinError 17; a failed move is recorded in the audit instead of losing the unit.
- report / ui / stats: the saving estimate prices only the task-sized part of the sub-agent's tokens (fresh input
  and output, minus its start-up: cache reads and writes, and the ~20k fresh tokens a Codex run reads to start) at
  the lead's price; the old figure is kept for comparison as `saving_old_model` (not an upper bound; left out when
  a trial measured the saving). `ccx ui` ("Is it worth it"), `ccx report` and `ccx stats --summary` show the spend first and the
  estimate after it, labelled "model estimate; measured totals so far about even" with a link to docs/measured.md;
  `ccx stats --summary` gains `spend` and `saving` (the old `totals` keys stay). `ccx -h` no longer promises savings.
- run: a write run with no `--check` prints one reminder line on stderr; stdout and what ccx does are unchanged.
- docs: the README's first screen is the one job (a checkable chore from Claude Code to Codex on a cheaper model)
  with a self / built-in sub-agent / ccx table of round-5 dev-set ranges (hold-out pending) and a quick start with
  `--check`; the four best-case numbers moved to docs/measured.md. The FAQ compares with Claude Code's built-in
  sub-agent and no longer contradicts `ccx discuss` / `ccx send`; the plugin marketplace says five skills.
- `ccx ui`: a finished write run's card has "Undo this run" next to the diff (`ccx undo <id> --apply`, prepare and
  confirm like every button; it starts nothing, so it also runs in `ccx demo`), and a run that still fails its
  independent review has "The review is wrong: accept" (`ccx verify <id> --ok 1` with a note). A text meant for your
  lead is labelled "paste this to your lead", not "command".
- One order for a worktree queue piece in `ccx q ls` and `ccx ui`: the verdict first, then the merge. `q ls` prints
  `next: ccx q done qN --ok 1, then ccx q accept qN` until a verdict is in; the page says the same before the verdict
  and shows a "Merge into the project" button (`ccx q accept`, in the background) after it. `--cwd` now works after
  every `ccx q` subcommand, and `ccx q --cwd DIR done ...` no longer loses DIR.
- `ccx -h` lists the person's commands; `ccx -h --all` lists every group, with peek / board / say / reply under
  "Between agents" (all still callable). `ccx run -h` groups the routing rubric and coordinator options under
  "advanced". Help text for `verify --ok`, `reply`'s id and `--from`; `ccx demo -h` has a description, and `ccx demo` /
  `ccx ui` print `next: open <url or file>`.
- Naming: the Chinese page and docs call the lead 主导 everywhere; `ccx handoff --to/--by deepseek` means dsh, and the
  page shows "DeepSeek (dsh)" (`ccx run --to deepseek` is still the deepseek provider).
- The overview: each waiting item says first what you need to do, with a colour per kind (your call, check the
  result, a question for you), then the agent's own words; count badges are neutral; each project card says who leads
  with a link to its switch-lead panel. After a verdict the side panel moves to the next waiting piece ("Next
  waiting", keys j / k). Times past two days read in days and weeks; a machine failure with no reason shows no empty
  brackets; the queue's top box says "Work queue: N pieces" instead of a quote you never typed.
- `ccx ui` "Undo this run" lists the files `ccx undo`'s dry run would put back and move aside, and refuses (prepare
  and again at run) when that goes beyond the files the run left changed (a later commit, your own edits, another
  run's work) or a run going on from it is running: `ccx undo <id>` in a terminal shows the list first. "Merge into
  the project" runs `ccx q accept --dry-run` first, so a refusal such as a protected branch shows on the page. On a
  queue piece whose review failed, "The review is wrong: accept" and "I'll handle it" are `ccx q done` verdicts on
  the piece, so it can be merged next.
- Hold-out confirmation run hc1 (10 tasks not used while building ccx, 3 rounds): report in
  docs/research/2026-10-29-hc1-holdout.md, the README hold-out row filled with its limits, STATUS rewritten as one
  page, per-PR notes #119-#177 folded into Unreleased.
- `ccx ui` has a new page, "Measured & where tokens go" (read only). It shows the published numbers (hold-out and
  round-5 tables with their limits, from `ccx/data/measured.json`; the hold-out's external-repository rows as their
  own table; a test checks every cell, by arm and run, against the tables in docs/measured.md and measured.zh.md),
  your own runs from your ledger (labelled not a controlled comparison), one ledger across Claude and Codex grouped
  by task with each run's own child sessions (Codex `codex_children`, Claude `<session>/subagents/*.jsonl`) and their
  share (a resumed or continued run shows only what its children added; a Claude session used by several runs is
  split by each run's time window; the share is not capped), and, when opened, a lead conversation's per-part
  re-read and cache breaks from the same functions as `ccx lead --breakdown` / `--cache`. Two new read-only
  endpoints, `/api/tokens` and `/api/leadcost`, capped in size. ccx's run behaviour and defaults are unchanged.
- README: one line on the one ledger across vendors (every sub-agent run and its own child sessions; checked live
  2026-10-30 with codex-cli 0.164.0) and what Claude Code's own `/context` and `/cost` already show.
- `ccx lead --cache` (Claude): a turn counts as a cache break only when it read at least 20k fewer tokens than the cache
  held after the last turn (its cache reads + writes) and under 90% of it, and a reply logged twice (same time, same
  cache write) counts once: a turn that merely adds a big tool result is no longer called a break. Codex breaks read the
  effort too: an effort change is named ("effort changed low → high") and a break caused only by it is marked
  `effort_only`. `causes` now groups model switches and effort changes without their from/to names.
- `ccx lead --breakdown` (Codex): the developer message is split by its blocks (skills, Memory, permissions,
  collaboration mode, app context, ...), with advice when the skill list is over 2k tokens; MCP servers grouped
  under a `mcp__<server>` namespace are named by the server. An MCP server is advised off only when it was never
  called in the session (each MCP part now carries `calls`).
- The per-turn context hint (`ccx turn`, `ccx lead --hint`) is for the lead only: nothing inside a ccx sub-agent
  (`CCX_DEPTH` > 0).
- Wording: the "~93k start-up" of a sub-agent run is its whole input (a fixed prefix, Codex ~18-25k and Claude ~13-15k,
  re-sent on each of ~5 requests), fixed in code comments, docs/measured, the project-manager skill and config comments
  (the then-current docs/STATUS lines still said "start-up ~93k" and were left to the release update); 5000 Chinese
  characters of shared context are ~2.2-3k tokens, not ~1.2k. At that point the task-routing priors carried a TODO for
  Fable's price (no pricing source was in the repo yet).
- Experimental `[subagent]` switches in `config/tiers.toml`, each at today's behaviour until measured: `codex_memories =
  false` adds only the three Codex memory settings of the eval clean room to every Codex rung (never
  `--ignore-user-config`); `clean = true` gives Codex/dsh an empty per-run HOME in the hub (logins, git config and
  existing toolchain homes stay pinned; on Codex only `~/.agents/skills` goes, CODEX_HOME's AGENTS.md, skills and
  memories stay), Claude `--disable-slash-commands` and `--setting-sources project,local` (MCP as the run asked), one
  prompt line on the summary's language, and the Agent tool only with `--parallel`; a `--fork` run is untouched;
  `codex_lean_tools = true` turns off web search, image generation and goals (and apps/plugins on OpenAI's server) for
  write runs, read runs keep web. run.json records `subagent_switches`; a ledger row names the ones away from the
  default. Off, a sub-agent's argv, env and prompt are unchanged (golden test).
- `scripts/eval/r5.py`: daily-config arms `ccx2daily`, `ccx2daily_nomem`, `ccx2daily_clean`, `ccx2daily_leantools`
  (ccx2's lead; sub-agents in a per-unit Codex home with copies of the person's memories, AGENTS.md and skills and the
  eval home's login, never their auth, credentials, keys, config, sessions or logs: text files only, links and
  Windows junctions followed and filtered; a refreshed login is written back to the eval home, so these arms need
  `--jobs 1`; one `[subagent]` overlay per variant in the unit hub). Rows record the copy's sha256 and `sub_usage`
  (sub-agent tokens per class); the audit records daily sub-agents' skills instead of failing them; `summary` applies
  the fixed B3 rule (`b3_rules`). `daily-check` builds one daily home in a temp folder, lists it, removes it. Plan and
  rule: `docs/research/2026-10-30-b3-lean-switches-plan.md`. No measurement was available when these arms were added.
- `scripts/eval/daily_home.py`: on Windows every daily arm's per-unit Codex home gets `[windows] sandbox =
  "unelevated"` in its config.toml (replacing the person's own `windows.sandbox`; nothing new elsewhere). A fresh home
  has no `.sandbox-secrets` for Codex's machine-wide elevated sandbox accounts, so its setup helper needed UAC, was
  cancelled unattended and every command failed (codex-cli 0.164.0); re-running setup would rotate the shared accounts
  and break the other homes. Rows record `daily.windows_sandbox` (fingerprint `isolation.daily_windows_sandbox`),
  `daily-check` and `run --dry-run` show it. Limitation: the person's real setup uses the elevated sandbox; the daily
  arms compare the switches with each other under the unelevated one.
- `scripts/eval/r5.py` (B3 eval, report-only; ccx itself unchanged): the B3 rule's median is now the true median
  (`statistics.median`; m1h2 must be re-summarized, its earlier median was the upper middle), and `b3_rules` adds
  paired statistics next to the registered rule: share of pairs lower, per-pair ratio median, total ratio, seeded
  pair- and task-cluster bootstrap 95% CIs of the ratio of medians and `token_effect` (consistent / not shown). Pairs
  whose units ran on different daily snapshots are left out and listed, and any such pair turns a pass into Unknown.
  `summary` / `export` read several `--results` files and `--tag` more than once. `run` freezes the daily setup once
  per invocation, adds `--arm-order balanced` (a Williams design, base-first counts in `--dry-run`; `shuffle` stays
  the default), records `switches_applied` per ccx run (derived Codex flags: run.json has no argv), keeps
  `hidden_failed`, the hidden pytest output and the byte-exact final diff of every unit that is not right, and lists
  new real hub ledger rows with whether they belong to a unit.
- Repository hygiene (P1-1): the one screenshot that showed a personal path (`docs/assets/ui/level2-zh.png`, not
  referenced anywhere) is removed and two scrubbed data lines in `docs/research/data/2026-10-25-r3.json` lose a
  project-folder name; `tests/test_repo_hygiene.py` now also flags e-mail addresses (placeholders such as example.com,
  *.invalid and GitHub noreply allowed; `git@` and `noreply@` at any host), Windows machine names
  (`DESKTOP-`/`LAPTOP-` plus 6–8 characters with a digit), Claude Code scratch and project folders
  (`Temp/claude/<project>`, `.claude/projects/<drive>--<folder>`), any drive path in `docs/research/data/`,
  URL-encoded forms, UTF-16 files and the printable strings inside images, and tracked local-state files at any depth
  (`.claude/`, `.ccx/`, `.codex/`, `.ccx-worktrees/`, `_site/`, `*-test-log.txt`, `*.ccx-backup-*`, `*.local.*`;
  `.gitignore` gains `*.local.md`). A new `hygiene` workflow runs that file on every push, docs-only ones included, and
  on pull requests. The patterns describe shapes only, never a real name, address or path. Git history is not
  rewritten: what it still holds is listed for the maintainers to decide on.
- One description everywhere (P1-2): "Claude Code, Codex and DeepSeek as each other's lead or sub-agent; Gemini CLI
  only as a sub-agent adapter, not run for real" now also in `ccx -h`, AGENTS.md, the plugin marketplace entry,
  docs/install, the website (both languages: hero, agent chips, the work-in-progress note now quotes the hold-out
  run instead of "v0.4", feature card 1, `ccx discuss` ran for real, FAQ, footer) and the banner / social-preview
  images (`scripts/make_assets.py`: third chip DeepSeek, "all lead · all work"). README no longer hard-codes
  "This is v0.5"; the one "v0.4" left in the landscape report reads "0.4.0 at the time". Version numbers unchanged.
- Experimental marks (P1-3): the five main paths that have not run for real are now called experimental where
  they are described, not only in STATUS: Gemini CLI (README table, features, FAQ), a real quota stop (features,
  step 5), macOS and Linux (README: CI only), the Codex plugin installed from a GitHub address (install), and
  `ccx intake` against real GitHub (features, intake). README (both languages) lists the five in one sentence under
  "Who works with whom", as the main ones, and points to STATUS for the full list; the quota sentence in the FAQ and
  the `install.sh` line are marked too. STATUS itself is unchanged: the lead session edits it at release time.
- Follow-ups to #185, which merged first: the website's hold-out sentence uses the agreed wording again ("not seen
  to be less right", not "as many right"), AGENTS.md lists Gemini CLI among the tools that read it, and #185's change
  note names the social-preview text it really has.
- Spend only until a saving is measured (P1-4): `ccx ui`'s month line and the `ccx report` page (also the website's
  sample dashboard) no longer show the model's saving estimate. Without a `ccx trial` measurement the dashboard says
  "Saved: not measured yet" with a link to docs/measured.md, the report's saving tile reads "not measured yet", and
  the per-run "est. saving (model)" column is gone. A measured saving is shown as before. The data is unchanged:
  `summarize()`, `ccx stats --summary` and the JSON `ccx report` prints still carry the labelled model
  figure for scripts. `ccx report -h` says so; the lead tile's "one model rung down" figure is labelled an estimate.
- Maintenance page (P1-8): `docs/maintenance.md` (and `.zh.md`) for whoever picks ccx up after a pause: where the
  state is written down (STATUS, CHANGELOG plus `changes/`, DECISIONS, the research index), known issues and the
  experimental paths, every switch that ships off with its default and the evidence for keeping it off, how to run
  an evaluation (plan first, `--dry-run`, clean room, a quiet machine, scripted summaries, publish what went against
  ccx too) and how to release. Linked from the README's "More" table.
- Open-source front (P1-7): the research index (both languages) gains a "Main limit" column, one line per report
  taken from the report's own limits; CONTRIBUTING (both languages) links the maintenance page and states two rules
  (no command or option is removed, and paths not run for real are called experimental) and how personal data is
  checked; the pull-request template asks about personal data and what a changed command kept; the bug template no
  longer shows ccx 0.3.0 as the example version and asks which tool led and which took the work.
- The rule "keep the core" (no command or option removed; unverified paths called experimental where described)
  is now written in AGENTS.md and DECISIONS too, not only in CONTRIBUTING.
- Tests: `test_verify_builtin_learns_ability_and_real_cost` wrote its sub-agent transcript with a fixed
  2026-10-24 timestamp, which fell out of `verify --builtin`'s 7-day window on 2026-10-31; it now uses the current time.
- B3 ruler (`ccx/reqstats.py`, display and accounting only): a Claude or Codex sub-agent attempt now records how
  many requests its own conversation made and the input of each one (Claude: its stream's assistant messages, once
  per message id, Agent-tool helpers left out by `parent_tool_use_id`; Codex: the session's `token_usage_record`
  lines since the attempt began, codex-cli 0.164; children write their own files), as `requests`, `first_input` (a
  fresh session's first request: the start-up prefix), `input_per_request`, `prefix_tokens` (median) and
  `request_inputs` in run.json; the ledger row carries `requests`, `prefix_tokens` (mean a request) and
  `first_input`. `ccx ui`'s "Measured & where tokens go" page shows them on each run's line and per agent; older rows
  and gemini / dsh runs show nothing. Nothing a sub-agent is told or started with changes.
- `scripts/eval/r5.py` (eval only; ccx itself unchanged): new task set `--taskset polyglot`, 30 Python exercises of
  aider's polyglot benchmark (Exercism, MIT), an outside benchmark with a difficulty spread, chosen without looking at
  any solution (`scripts/eval/polyglot_selection.json`: pinned commit, licence, rule, each exercise's reason). A unit
  gets only the solution stub in a fresh repository; the brief is the exercise's instructions plus an aider-like
  addendum; the exercise's tests are the hidden test, run in a fresh folder that receives only the solution files.
  Default arms self, ccx2, direct; preflight, canary, ledger and paired statistics are the existing ones. Every
  exercise unit keeps its final diff. Plan: `docs/research/2026-10-30-polyglot-slice-plan.md`.
- Writers that start side by side (`ccx q run`, `ccx batch`) no longer fail now and then while getting their
  worktrees: `git worktree add` reads every worktree already registered, and one that another `worktree add` was
  still creating has no `commondir` yet, so git stopped with "failed to read .git/worktrees/<name>/commondir"
  (seen on Windows CI: the second writer of a `q run` came out `failed`). Threads of one ccx now add their
  worktrees one at a time (one lock per repository, its linked worktrees included). Against another ccx process
  (e.g. `ccx run --bg --worktree` side by side) only a retry helps: the same error, known by its path in any
  language, is tried again up to 3 times on the branch git already made. Tests: `tests/test_worktree_race.py`; the
  queue end-to-end test now prints why a piece failed.
- Test fix: `tests/test_ui_tokens.py` period test used "now - 60 s" as a run of today, which is yesterday in the
  first minute after midnight; it now uses one fixed time for the records and the queries.
- `[subagents] fork_turns` (experimental, default `"all"` = unchanged): `"none"` adds one sentence to a `ccx run
  --parallel` native Codex run's brief asking it to start its own sub-agents with `spawn_agent(fork_turns="none")` and a
  self-contained message, so children stop re-reading the parent's history on each request (codex-cli 0.164.0
  parameter). Claude pieces, runs without `--parallel` and `--subagents off` are untouched; such a run records
  `parallel_fork_turns` (`all` / `none`, `parallel_fork_turns_moved` after a move to another agent). Off until
  measurement M3.
- `[shared_context] dedupe` (experimental, default `false` = unchanged): `true` leaves out a "Settled" sentence of the
  shared work context that already stands whole in one of the person's asks shown above it; nothing else is cut and the
  default size is unchanged; how many items are shown is decided on the text without dedupe. The run's `shared_context`
  record carries `est_tokens` whenever the block is attached (rough tokens of the block), and `deduped` /
  `deduped_chars` when the switch is on. Off until measurement M5.
- `ccx batch --merge` (experimental, off by default; `--no-merge`, `[merge]` in tiers.toml, `ccx/merge.py`): small
  write pieces of one batch (same folder, agent, model rung or tier, worktree and namecheck; each with `minutes` <= 5;
  no common declared `paths`) run as one run of up to 5 pieces / 15 minutes, never escalated and without sub-agents
  of its own. Each piece is judged on its own (its check, else its own `[id] done|partial|failed` summary line, else
  `unconfirmed`), keeps its own entry in `results` (`merged_run`, `merged_with`, `piece_state`) and `ccx undo <run>
  --piece <id>` for its paths. Pieces not done get one follow-up in the same session, then a run of their own on the
  usual ladder; after a quota / login / stop / timeout nothing more starts (`not_run`). Follow-up and spun-off runs
  record `merge_of` (run.json and ledger) and a `merge` ledger event lists each piece's outcome. Without the flag
  `ccx batch` is unchanged. Off until measurement M4.
- `ccx init --hub <folder>` no longer switches this machine to another hub without a word: when
  `~/.ccx/config.toml` already names a different hub (or does not parse, so the hub it meant is unknown) it stops
  with exit 1 and prints the hub in use, the one asked for and what to do; `--force` (new) switches (nothing in the
  old hub is moved or deleted). The same goes for `--snapshot` / `--external-sync` that would replace a
  `layout.toml` with different content. The same hub again (on Windows in any letter case) works as before. The
  install scripts pass it on (`install.ps1 -Force`, `install.sh <hub> --force`). `ccx setup --hub` names the hub it
  replaces and asks first; `ccx setup --yes` does not switch hubs (it stops and prints the `--force` command); its
  step-by-step commands off a terminal add `--force` when needed.
- Fable 5.1 has a price: `[prices.fable]` in the task-routing priors ($10 input, $50 output, cache reads $0.25 per
  1M tokens; cache-write multipliers as for the other Claude models, not checked for Fable), and `fable` and
  `claude-fable-5-1` map to it. Before, a Fable run had none: its cost in the ledger and the prices in
  `ccx lead --breakdown/--cache` came out unknown or $0. Fable 5 (`claude-fable-5`) stays unpriced (its cache-read
  price is not known here), and `ccx lead` suggestions still do not list Fable as a lead model. Source: the Claude
  API model table bundled with Claude Code 2.1.309 (cached 2026-10-06); verify against the pricing page.
  Hubs with their own copy of the task-routing skill get it after `ccx skills install`.
- B3 result report (docs/research/2026-10-31-b3-lean-switches, both languages): the three `[subagent]` lean switches
  keep their defaults and stay experimental. `codex_memories = false` Unknown (all conditions pass on 29 clean pairs,
  one pair on a different daily snapshot); `clean = true` Fail (3 hold-out pairs lost, at most 2 allowed);
  `codex_lean_tools = true` Fail under the registered rule on the 30 clean pairs (right 29 vs 30), read post hoc as
  undecided because 20 of the 50 registered pairs are missing. Medians fell but the paired statistics show no
  reliable saving; no re-run, stated as a decision beyond the rule. DECISIONS, config/tiers.toml comments, features,
  measured and the research index point to it.
- `routing.small_self` (P0-6, default `false` = unchanged): `true` makes `ccx route` / `ccx propose` advise
  `do-it-yourself` for a task the lead estimates at most `routing.small_self_files` (1) source files by `--files`
  (else the files the brief names), instead of delegating it; output `small_self: {applied, files, files_from, why}`.
  Not when the person picked a tier, `--needs` asks for what only ccx gives, the lead's context reaches
  `lead_ctx_large`, or the lead's quota reaches `routing.small_self_quota` (0.9). `ccx run`, the rung, ladder and
  tier plan are unchanged. Off until a hold-out round (self / ccx2 / ccx2+small_self) backs it.
- `scripts/eval/r5.py` (eval only): six fixes found while checking the B3 result. `run --wait-quiet MINUTES` waits
  for other heavy work on the machine to finish, before the checks and between units (two quiet checks in a row after
  a busy spell; recorded in `preflight.json`), instead of running on with `--force-unclean`; the unit that overlapped
  that work stays not env_clean. Each run keeps its evidence in its own `<results>-artifacts/<UTC start>Z/` folder
  (`artifacts.run` in the row), apart from an aborted run's. `sub_usage` sums the sub-agents' `requests` from the
  ledger (`sub_req=` in the run log, with how many runs said). Pairs left out as not env_clean are said even when both
  sides lost alike, and a B3 rule on fewer pairs than the 50 registered prints "registered 50 pairs, counted N"
  (report-only, results unchanged). `--include-unclean` help says neither rule counts those rows. The B3 plan gets an
  amendment: its "2–3 pairs lost" clause was not a second threshold, and its 50 extra units were not run.
- `ccx demo` (P2-2): the demo's finished hand-off now has its full receipt — ccx's own before/after snapshots (so the
  card shows the files actually changed and the diff), the check, and the independent review with its cost (the
  receipt is the run plus its review, $0.0051); the reviews are recorded as `ccx/review.py` records them (ephemeral
  runs, caller `ccx-review`, so like real ones they are not on the board or the token page). Every demo run carries
  per-request numbers and one Codex run a helper session, so the "Measured & where tokens go" page has every part. A
  new smoke test renders the demo for real in a headless Chrome, Chromium or Edge when one is installed (overview,
  token page, one receipt with its cost) and is skipped otherwise (`CCX_TEST_BROWSER` makes it required).
- PyPI page ready (P1-6): `pyproject.toml` gains classifiers (Python 3.11–3.13, as CI runs), keywords and project
  URLs; the license is the SPDX string `MIT` with `license-files` (the table form is deprecated in setuptools, which
  now needs >= 77 to build); the data-only folders `ccx.data`, `ccx.ui_static` and `ccx._hubseed.mcp` are listed as
  packages, so the build no longer warns (the wheel's file list is unchanged). README.md, the long description, uses
  absolute links and images, since PyPI resolves no relative path; `tests/test_packaging.py` keeps it that way. CI's
  package job also builds the sdist and runs `twine check --strict`. docs/maintenance.md: how to upload to TestPyPI
  and PyPI, and where the token goes.
- Maintenance page (both languages): a known structural limit, evaluation and development sharing one machine and one
  account. It lists what happened to one round on 2026-10-30, in order: four failed starts (checkout moved, script
  deleted with a session's notes, a busy machine, the shared quota running out) and a fifth start that ran to the end
  but was all unclean. Then what helps on one machine (separate clone, scripts in the repository, `exit=` in the log,
  `--wait-quiet`, no start with `--force-unclean`) and the move: a second machine or a cloud session with its own login,
  in four steps.
- CI: a pull request runs Windows 3.11 + Ubuntu 3.13 and the package check on Ubuntu; a push to main (beyond
  docs), a version tag or a run by hand runs the full matrix (3 OS × 3.11–3.13, package on 3 OS); pushes to other
  branches no longer run (their PR does). Job names no longer carry the matrix's `full` flag, and a new `ci-ok` job
  passes only when every job passed, so branch protection can require that one check. Each main commit keeps its
  own full run (one concurrency group per commit). Pushes to main that touch only `skills/**/SKILL.md` now run.
- CONTRIBUTING (both languages): a test rule (time comes in as a `now` parameter, no written-out dates measured
  against a window, concurrency tested with a fixed order of events, assert on what happened, not how long it
  took; examples #193, #190) and who checks main's full run after a merge.
- Help regrouped, nothing removed (B2): `ccx -h` lists only the everyday commands (setup, doctor, run, ask, resume,
  stop, undo, verify, show, q, ui, mem, handoff, lead, demo). New `ccx advanced` prints every group (same as
  `ccx -h --all`); the Advanced group now holds the hub, several-projects and install commands (init, projects,
  where, intake, sync, config, uninstall, repair, agents). New `ccx dev` lists the developer commands, and
  `ccx dev <command> ...` runs one exactly as `ccx <command> ...`. Rarely used options of `ccx resume`, `ccx verify`
  and `ccx lead` sit under an "advanced" heading in their help. Every command, option and positional keeps its name
  and parses as before: `tests/data/cli_surface.json` froze the full list (with each option's dest, choices and
  default) and `tests/test_cli_surface.py` fails if any of it disappears or changes.
  The top description no longer says ccx routes to "the cheapest agent".
- README demo (P2-1): the animated terminal at the top of the README now tells "hand-off → receipt" in about 15 seconds:
  `ccx route` picks a model, `ccx run --to codex` does the task in one attempt, the receipt shows the check ccx ran
  again, another vendor's review and the cost (review included), and `ccx ui` shows the same receipt. Still generated
  by `scripts/make_demo.py` from stand-in CLIs (the check is a real `python -m unittest` on the files the stand-in
  wrote), and marked so. `docs/assets/demo-script.md` (EN + ZH) is a 60-second script for recording it for real.
- `ccx ui` screenshots (P2-3): `scripts/make_shots.py` takes them from `ccx demo`'s data with a headless Chrome or
  Edge (1440×1000, by route, language and theme; a scrolled view is a taller render cut and given its sidebar back)
  and refuses to write a shot whose page text shows a local path. New English shots (overview, a hand-off's receipt,
  the decision card, projects and spend, where tokens go), the Chinese month board retaken without the removed saving
  estimate, outdated shots removed; README and the website show two each. The page's "1 tasks" now reads "task(s)".
- Research: verdict audit (`docs/research/2026-10-31-verdict-audit.md`): on the evaluations' 565 ccx units, after
  #158 8 of the 209 receipts that said right failed the hidden tests (3.8 %, above the 2 % bar; before #158 18/267,
  6.7 %); all 8 a passing check that did not test what the hidden test asked; 47 of 51 receipts that said wrong
  were right.
  `scripts/research/verdict_audit.py` recomputes it read-only; scrubbed per-unit rows in `docs/research/data/`.
- Research: dogfood (`docs/research/2026-10-31-dogfood.md`, real use, not a controlled experiment): the real hub's
  ledger for 10-24 to 10-30 has 283 runs ($8.17), only 5 of them (3–5 tasks) real work outside ccx's own tests;
  `scripts/research/dogfood.py` prints counts only. README links both.
- Architecture picture (P2-6): `docs/assets/architecture-*.svg` (from `scripts/make_assets.py`) now shows Claude Code,
  Codex and DeepSeek each leading or taking work, the receipt ccx writes for every hand-off (cost, whether the check
  ran, the review, verdict, undo) into the ledger, shared memory and the shared working context, and `ccx ui` with the
  receipts and where tokens go; Gemini CLI and the providers through Claude Code are footnoted as not run for real.
  The README shows it.
- Receipts say what a passed check covered (P1-10, display only; `ccx/coverage.py`): a write run's `check` record
  gets `covers` — the test files its pytest / unittest command names (folders expanded via git, pytest's file names;
  `unknown` for other commands), `filtered` (`-k` / `-m` / `--deselect` / node ids), and which of them the run edited
  (`edited`, `basis_changed`, a `conftest.py` above them included), only added tests to (`added_to`) or wrote
  (`written`, `own_tests_only`). The result's `check.covers` / `check.basis_changed`, the recap line
  (`check=passed (covers: …)`), `ccx show`, the queue's evidence line, probable verdicts and the ledger's `check`
  (`covers_n`, `basis_changed`, `own_tests_only`, `filtered`, `added_to`) show it. The verdict rules are unchanged.
  agent-delegate tells the lead to read edited tests first.
- A pytest `-k` / `-m` expression written without quotes (`-k undo or verify`) is quoted before the check runs
  (cmd.exe and POSIX shells alike); the record keeps the command as written and what ran (`ran`). Two P1-10 audit
  units were judged "not ok" because the shell split it (exit 4).
- A read run that says done / partial but answers nothing (an empty summary or a placeholder such as "done", with
  nothing in open_questions / next_step; `ccx discuss` rounds left out) is kind `no_answer`: not ok, exit 2,
  `needs_lead` and a hint to ask again on a stronger tier (a one-off `ccx ask`: ask again; it exits 2 and shows `kind` /
  `hint`) (install walkthrough: README's first example on T1 came back empty 4/4 with an ok receipt). The queue, lanes
  and probable verdicts treat it as not done; `ccx ui` (owned elsewhere) still shows it by its status.
- Review rubric (P1-10, `[review] coverage_rubric`, on by default): the reviewer checks, requirement by
  requirement, whether a test the acceptance command runs exercises it; tests the agent wrote or changed count as
  its own yardstick, not evidence; the brief lists the test files the command runs and which the agent wrote,
  added to or changed (`ccx way`'s acceptance brief too), and asks for the edited pre-existing test files in one
  `[note]` (a `[must]` only when a changed assertion contradicts the task or stops testing unchanged behaviour).
  A missing test, or one only the agent wrote, stays a `[note]`. `false` restores the old sentence for A/B.
- `ccx run --effort X` without `--model` (or `--provider`) prints one line on stderr saying the effort is not used:
  the route picks the model and its effort (2026-10-31 new-machine walkthrough: `--effort medium` kept
  `codex:gpt-6-luna:low` and nothing said so). Behaviour and the JSON result are unchanged; `ccx run -h` says the same.
  The project-manager skill's cheap draft review now says `--tier T1` instead of an `--effort low` that was never used.
  docs/install: how to install without pipx (a virtual environment, macOS/Linux and Windows PowerShell).
- README: the links added in #206 (commands) and #209 (research reports) are absolute again, so the PyPI page renders it
  (tests/test_packaging.py).
- `[review] must_needs_repro` (experimental, default off; P1-10): with ccx's check passed, the reviewer is told a
  `[must]` needs `repro: <command / input and wrong result / failing test>`. `"downgrade"`: a `[must]` without it
  becomes a `[should]` (no `review_failed`, no fix round); `"confirm"`: when no `[must]` has one, a stronger reviewer
  from `[review] also` settles them once, then the same downgrade. Not applied to a change that edited
  pre-existing tests, a weak check, or safety / edited-assertion items; a downgraded pass does not count as
  a review pass (merge gate, automatic verdicts, queue evidence). run.json's `review.repro` records the mode, how
  many lacked a repro, the confirming reviewer and how many were downgraded.
- `bench/`: a public benchmark anyone can re-run. One file per task for the hold-out set (hc1, 10 tasks) and the r5
  dev set (10 tasks), written from `scripts/eval/tasks_holdout.py` / `tasks_r5.py` by `bench/make_tasks.py`
  (external tasks are pointers only: URL, commit, test path); `bench/run.py run` wraps `scripts/eval/r5.py` with few
  options (`--set`, `--arm self|ccx|builtin`, `--tasks`) and `bench/run.py table` prints the README's table for any
  results file; the published hc1 and r5 rows, scrubbed by `r5.py export`, are in `bench/results/`. The README says
  plainly that the hold-out set stops being one once published, and that the next headline needs a new one.
  `tests/test_bench.py` checks the task files against the task sets, the rows for personal data, and that the table
  still gives the published numbers. No command or option changed; `scripts/eval/` and `ccx/` untouched.
- Tests: the queue-lock tests that waited out other writers with a real thread run on a fake clock instead, the
  other writers replacing the lock file on the waiter's own thread. On PR #207's CI (windows 3.12) that thread's
  last unlink met the waiter's read of the lock file (WinError 32), the thread died and the waiter gave up; now
  no runner speed or file-sharing timing decides them. Added: a direct test of how a lock file's holder is told
  apart, and one that a lock file that stops changing hands still fails after 2 * timeout. No code change.
- Website front page (P2-4, P2-9): the headline is now "Claude Code, Codex and DeepSeek hand work to each other. Every
  hand-off comes with a receipt", with the 15-second demo under it, the hold-out (hc1) table with its limits (not
  seen to be less right, by a pointwise rule; about 30 % cheaper per success; about 3× the wall time, not faster; the
  receipt itself was wrong 8 of 209 times), and three steps to start. Honest measurement is as visible as the one
  ledger across vendors, on the site and in the README (negative results published, every number with its limits,
  the benchmark in `bench/`). The old measurement table with an extrapolated saving is gone; two card titles that
  read as "faster" and "more accurate" were renamed. English and Chinese.
- Eval: `--canary` now also runs a Codex canary when an arm needs Codex (`CODEX_ARMS`): one real `codex exec` with a
  unit's own command line (`codex_invocation`: the T1 Codex model and effort, `[permissions.codex] write`, no lean
  tools; the eval CODEX_HOME, `CCX_CODEX_ISOLATE=1`) that must run one shell command and return its output in a
  `command_execution` item; a non-zero exit, a timeout, "setup helper" or error 1223 with the launch on the same line
  (launch_canceled / ShellExecuteExW / "os error") or `ENV_MARKERS` in stderr, an error event / error item or the
  command's output, or no such output fails the preflight before any unit, unless `--force-unclean` (round pg1 lost
  13 units to a stale elevated-sandbox password). A canary that cannot run at all is a problem, not a traceback. The
  eval home is checked again after it (`codex_home_drift`, the connector / plugin catalog caches); reports carry
  `codex_canary`. `r5.py run` and `batch.py run` have the canaries on by default (`--no-canary`), so every round now
  makes one more Codex request.
- Eval, Windows: the eval CODEX_HOME must use `[windows] sandbox = "unelevated"`: elevated or unset is now a preflight
  problem (before any canary), and a new eval home's config.toml is written with it instead of copying the person's
  own setting. The canary records `.sandbox-secrets` of the eval home and the person's CODEX_HOME before and after
  (existence and mtime only, never read) and prints a loud warning when either changed.
- Eval: the eval CODEX_HOME's Windows sandbox is recorded (`codex.windows_sandbox`: elevated / unelevated / unset /
  n/a; every row's `fingerprint.codex_windows_sandbox`); `r5.py summary` and `batch.py summary` count, over the same
  rows (no `error`, clean or not, arm starts Codex), each row's effective sandbox (a daily arm's own first; `unknown`
  for a row from before the field) under `codex_windows_sandbox` and print a warning when rows ran under more than
  one value, `unknown` included.
- Codex's Windows sandbox prompt cancelled (error 1223) is an environment failure again: codex-cli 0.164.0 wraps the
  launcher's error as `CreateProcess { message: "Rejected(\"... orchestrator_helper_launch_canceled: ShellExecuteExW
  failed to launch setup helper: 1223\")" }`, and ccx skipped every line with "Rejected" as a policy refusal, so a run
  climbed to the next rung in the same session (2026-10-31 eval pg1: 13 units). Now only policy refusals are skipped
  (`blocked by policy`, any case, or the "`<command>` rejected: <reason>" shape such as "policy forbids commands
  starting with `rg`"), and the refused command's own quoted text never counts as a launcher marker. Such a run
  stops after one attempt with `kind: env`; its `env_error` keeps the error code; the hint, `needs_lead` and `ccx ui`
  say "sub-agent environment problem: sandbox authorization was cancelled (Windows error 1223)" for Codex alike, and
  that the current (elevated) sandbox mode needs one UAC approval or `[windows] sandbox = "unelevated"`.
- ccx itself no longer climbs, retries or continues after an environment failure: `ccx resume` of a `kind: env` run
  is refused (a `needs_lead` record, exit 2, nothing spent, `--bg` included) unless the new `--env-fixed` says the
  person fixed the machine; `ccx q run` treats `env` as backpressure (nothing new starts) and `restored` calls it
  `decide`; `ccx batch --lanes` starts no later piece; auto-continue and seats do not reuse that session. Kept: every
  command and option (`--env-fixed` is added), and the env run's own exit code 0. Limits: inside its one attempt
  Codex still retries by itself (about 250 s on pg1's first attempt), so each unit still spends one attempt; plain
  `ccx batch` without lanes starts its pieces in parallel as before.
- Research report on the external benchmark pg1 (`docs/research/2026-10-31-polyglot-pg1.md`, EN + ZH): on 30 polyglot
  Python exercises (one round, hidden tests, one try), a Sonnet lead delegating to Codex gpt-6-luna low through ccx
  (ccx2) was right 12/30 against 25/30 doing it itself (13:0 discordant, p = 2.4e-4) and cost 3.1× per success (95 %
  CI 2.2–5.4), all 30 exercises; 82 % of ccx2's spend was on the lead's side. With no lead (direct) the same tier cost
  0.57× self per success but was right 9/30. 14 of ccx2's 18 failures guessed the hidden tests' interface wrong (one
  person's coding); its check ran the sub-agent's own `test_own.py` and passed in all 18, so the tier never climbed.
  Recomputed from the result rows by `scripts/research/polyglot_pg1.py` (fixed bootstrap seeds, post-hoc feature AUCs
  with intervals, half-up wall rounding); scrubbed rows in `docs/research/data/2026-10-31-polyglot-pg1.json`. README
  (external-benchmark line), `docs/measured.md`, the research index and DECISIONS (a direction, not implemented:
  small tasks stay with the lead; `[routing] small_self` still ships off) updated.
- Eval arms for B3's "fewer runs" switches (`scripts/eval/b3_arms.py`): m4 runs the same plan (four small pieces of
  round 2's ten-module task and one TRAPS2 trap, each with `minutes`, `paths` and its own `--check`) through `ccx batch`
  and `ccx batch --merge`; m3 runs `ccx run --parallel` with `[subagents] fork_turns = "all"` and `"none"`; m5 runs the
  2026-10-25 shared-context tasks plus a new reopened-question task with `[shared_context] dedupe` off and on. Each unit
  has the round-5 clean room and the eval Codex home; both arms' hubs differ only in the switch, read back before the
  unit, and a unit counts only when ccx's own record shows the switch took (batch `merged`, run.json
  `parallel_fork_turns` and the prompt line, `shared_context.deduped`). Rows carry ccx runs, reviews, requests, the
  `first_input` sum (m3: plus each child's first request, from its rollout), total prompt tokens, $, wall and right. The
  decision rule is registered in `docs/research/2026-10-30-b3-lean-switches-plan.md` ("Fewer runs") before any unit ran:
  right not below the baseline, fewer runs or a lower `first_input` sum, total prompt not higher (m5: reported only; m3:
  also no child-context loss); fewer than 80% of the planned pairs, a switch that did not take or (m3) most pairs
  spawning no child is Unknown; `summary` applies it. No measurement yet (one pre-run unit only).
- A write run whose `--check` passed only on tests the sub-agent wrote or rewrote in that run (every test file the
  check ran; an existing file counts only when it lost or changed an assertion or a test, not for import edits or
  tests added to it; a check that also runs anything but its tests does not count) is no longer plain ok: `kind` is
  `ok_self_checked`. It is still a pass (exit 0, `ok` true, a `ccx q` piece is done), but `check.basis` says "not
  independently verified", the ledger row has `check.self_authored`, `ccx ui` asks the person with the reason, and
  L2 auto-merge does not take it. Unless a review held it against the task text and passed, it also carries
  `needs_lead` (recap `needs_lead=ok_self_checked`), is never auto-judged right and is not archived after its run.
  On pg1 such a check passed in all 18 hidden-test failures; the verdict audit found 7 of its 8 false "ok"s ran a
  test the sub-agent had changed.
- New setting `[escalate] on_self_checked = review | rung | off` (`ccx config set escalate.on_self_checked ...`),
  default `review` (ships on before its measurement, see DECISIONS): an `ok_self_checked` run is always reviewed
  (outside `weak_daily` and `weak`; `--review off` still wins), the brief asks the reviewer to hold each name,
  signature, return value, error and case the task states against the code, and `must_needs_repro` does not apply.
  A review that finds problems runs the usual fix round, so such a run can now end `review_failed` (exit 2) where it
  exited 0 before. `rung` first has one stronger rung redo it (once per run, told its check ran only its own tests);
  `off` only labels it. `scripts/eval/harness_audit.py` still counts `ok_self_checked` as a claim of success.
- agent-delegate and task-routing (EN + ZH): a passing test the sub-agent wrote is not a done task; accept
  `ok_self_checked` against the task text or a check on existing tests.
- Read tasks get an answer, not a note about one: the sub-agent's usual Finish text now starts with one sentence for
  tasks that ask only for an answer (summarise, explain, find, list): read the files the task names first, put the
  answer itself in `summary`, write nothing to a file; the result schema's `summary` description says the same.
  README's first example on T1 (gpt-6-luna/low, fresh install) ran no command 4/4 + 2/2 times before and read
  README.md 3/3 times after, with a correct three-line answer (~$0.003 a run).
- Threat model, one page (`docs/threat-model.md`, EN + ZH; linked from SECURITY): what text reaches an agent's prompt
  (task, repository files, memory notes, board messages, intake issues, the reviewer's diff, sub-agent results), how
  far each is trusted and which code line controls it; seven risk scenarios with mitigation, residual risk and a
  suggestion (repo-file and issue injection, poisoned notes, self-written tests passing the check, wrong receipts
  at 3.8 %, Windows sandbox password clobbered by another Codex home, L2 auto-merge); what you can do; what is out of
  scope. It says plainly that several checks read environment variables or options and only stop mistakes, and that
  Claude's tool allow-list is not an OS sandbox.
- `ccx ui`'s home page is now one project on one map (P2-10): the agents and what went between them (runs sent, board
  threads, `ccx discuss` talks; a stopped thread or a message that asks you is a to-do) in the middle; shared memory on
  the left, linked to the runs whose brief carried a note (read from the run's `prompt.md`, never guessed) and how they
  ended (only the person's verdict, or a run that really failed, counts; an automatic verdict, a dismissed run or one
  stopped by the person, a budget or the machine stays open); one receipt per run on the right (who to whom, tier and
  rung, cost, the check's cover and a red "basis changed" when the run edited its own tests, the review, the verdict);
  this week's API-equivalent spend on top (recorded tokens × the price table, tests and evaluations left out), by rung,
  the review as a chip of its own, other ways only from the published hc1 table; a "who is good at what" table at the
  bottom that says "not enough data yet" until enough work is judged. `#/map/<project>` picks another project. The
  former home page (every to-do and its buttons) moved to `#/all` and stays in the nav; every other page keeps its
  address. `ccx demo` now seeds four shared notes carried by four runs, check covers (one with a changed basis) and a
  discussion, so the map is full; a headless browser test renders it. The overview's week line no longer counts a review
  twice (its own ephemeral run and its run's `review.usd`).
- `ccx run --bg` / `ccx resume --bg` (no `--wait`) now tell the lead when the run is done, in one line, instead of the
  lead polling (P0-11 item 1, `ccx/wake.py`): into Claude Code's own inbox (cross-session messaging; tried for real on
  Claude Code 2.1.309, native Windows desktop app), else on the lead's next turn through the `ccx turn` hook (Codex:
  fakes only, experimental). Nothing is sent while a lead waits on the run (`--bg --wait N`, `ccx show --wait`);
  polling stays. Off: `ccx config set wake.enabled false` (`[wake]` in tiers.toml).
- README (EN + ZH) now tells ccx in eight layers (conversation, shared memory, splitting and pipeline, delegation and
  choosing, checks and receipts, control and recovery, measurement and honesty, interface and first steps), each with
  what ccx does, one number from `docs/measured.md` and one limit; the hold-out (hc1) and polyglot (pg1) results sit
  side by side above it. New sections "You can stop at any point" (stop, resume, undo, worktree, autonomy L0–L2,
  confirmed buttons) and "Safety boundary". The quick start, install and commands are unchanged; the full comparison
  (dev set, cost, speed, receipt audit, limits) moved below the quick start; the seven-things line became a pointer to
  docs/features.md. The website's "Seven things" section became the same eight layers (EN + ZH), with the pg1 result
  beside the hold-out table. `tests/test_readme_layers.py` checks every number in the layer table against measured.md.
  The READMEs show the home map and a receipt; the token page's screenshot stays on the website and in docs/features.md.
  `tests/test_site.py` now checks every image the website shows is in the built site (the Chinese page's new screenshot
  pointed at the wrong folder).
- Tests: the rest of the queue-lock timing tests (`TestLockRetries`) run on a fake clock, as #217's did: the lock's
  `time.time` and `time.monotonic` move only when it sleeps (kept a fixed offset apart) and its jitter is fixed, so a
  slow runner or two out-of-step Windows clocks no longer fail them (#222's Windows 3.11 measured 0.298 s against a
  0.3 s bound). Bounds now follow from the code; new checks: a failed wait leaves the folder writable, a denied
  release is retried exactly 100 times. `ccx/` unchanged.
- Add an advisory ability table by vendor, model and task, with incremental verdict updates, ledger rebuild,
  user prefer/avoid settings and separately sourced hc1/r5/pg1/r4 workflow measurements. Self-checked passes
  remain unverified; fewer than five local runs show insufficient data. Add `ccx ability`, route's read-only
  `ability` field and authenticated `/api/ability`; all existing commands/options and routing decisions stay
  unchanged (CLI surface/help checks and route output comparison). No frontend or routing-policy integration.
- Add `worktree.location = "sibling" | "inside"` and `ccx config set worktree.location inside` for new worktrees
  within `<repo>/.ccx/worktrees/<run_id>`. The default sibling layout and agent arguments remain unchanged;
  inside warns when Git does not ignore `.ccx/`, without editing `.gitignore`. `ccx doctor` explains the selection.
  Both layouts are recognized in results, queue tracking/acceptance, lane commits, automatic merging, check-trust
  grouping and UI project grouping, even after the setting changes. Inside is experimental (fake-CLI and Git
  checks only; real agent CLIs and Codex project trust inheritance have not been checked).
- Add API-equivalent USD and configurable subscription quota units side by side in the ledger, usage summaries,
  report and UI data. Default API report presentation is unchanged; subscription reports put quota units first.
  Legacy rows infer unweighted units from tokens without rewriting history.
  Switch with `ccx config set billing.mode subscription`; stats and lead breakdown put the selected basis first
  and retain existing dollar fields.
- Add Runs list/detail pages with five-second live activity, Codex exec/rollout and Claude stream-json parsing,
  checks and test provenance, original review issues, repair rounds, receipts and existing snapshot/decision links.
- Add a project-scoped UI composer with a command/option allowlist, exact argv preview, one-use 60-second
  confirmation and via=ui audit events; no shell. Keep all existing pages, commands and decision-card controls.
- Add deduplicated run notices while the UI is open and complete isolated demo artifacts; never start agents
  from demo spending actions. UI-closed lifecycle emission is outside this change's delegation-engine boundary.
- Save UI review briefs and snapshot diffs as run artifacts and pass only their path to the subprocess, avoiding
  Windows command-line length failures.
- Group the demo's monthly background samples by project, keeping complete example runs visible on the token
  page at month boundaries without changing the samples' costs or the page's task limit.
- `[routing] mode = "auto" | "off"` (`ccx config set routing.mode off`; `auto` as shipped): off means ccx delegates
  no new work. `ccx route` / `ccx propose` answer `do-it-yourself` with `routing_mode: "off"` (propose pre-authorises
  nothing), and `ccx run` / `batch` / `q run` / `q resume` / `way` refuse without `--force`; `ask`, `discuss`,
  `run --mode read`, `mem` and the board work as before (P0-9).
- `routing.small_self_by = "cost"` (opt-in; `files` stays the default): `small_self` advises doing a task yourself
  when its estimated cost (requests x your conversation re-read at your model's price, plus the files read) is below
  delegating's fixed lead-side cost, `small_self_overhead_usd` ($0.035, the pg1 median on a Sonnet lead, scaled by
  your model's price and context); `small_self.self_cost` shows both. New `--requests` on route / propose (P0-6).
- `ccx run --max-usd USD` / `ccx resume --max-usd USD` (P0-15; default `[run] max_usd`, 0 = no limit): the whole
  delegation (rungs, review, fix round) stops once it has spent USD, API-equivalent; the result says
  `max_usd: {..., note: "budget cap reached"}` with a `needs_lead` (no automatic soft verdict, no L2-merge evidence).
  Checked between steps: a running step finishes. `ccx config set run.max_usd 1` sets a default (only run / resume
  read it). `--budget` (the sub-agent's own sub-agents) is unchanged.
- `ccx demo`: the month of ledger-only runs (the overview's spend) shares one label, so the token page groups them
  as one task. Built in the first hours of a month they were the newest 36 runs and pushed the demo's receipts
  (`demo-r-ok`, ...) off the page's list of 40 tasks; `tests/test_demo.py` failed on the 1st. A test now builds the
  demo at 00:30 on the 1st.
- When the check passed, the review passed or did not run, and nothing needs the lead, `ccx run`, `ccx resume`, `--bg
  --wait` and `ccx show <id> --wait` / `--any` hand the lead one JSON line (`"view": "line"`: summary, files, diffstat,
  check, recap) instead of the whole result (P0-11 item 3, `ccx/leadview.py`): the lead re-reads what it was handed on
  every later turn. On 129 passed runs of a real hub, 860 -> 509 bytes (median). Anything for the lead (a hint,
  needs_lead, a weak, unchanged-tree or unknown-coverage check, review issues or notes, edited tests, open questions, a
  next step, an L2 merge or project answer ...) keeps the whole result; the line drops route (and its routing tip) and
  tokens; a direct `ccx show <id>` always returns the whole result. Back to the whole result: `ccx config set
  output.lead full` (or `CCX_LEAD_VIEW=full`).
- `ccx run` / `ccx resume` write a delegation's start and end (and a review fix round's) to the project's board
  themselves (`board.post_run`, P2-12), so `ccx board` / `ccx ui` show it without the UI open; only where the
  project's `.gitignore` already ignores `.ccx/`. Reviewer and other ephemeral runs are not posted; run notices never
  reach a session's turn or the GitHub fallback.
- A run given `--mode write` and no `--check` no longer gets the Finish text's answer-only sentence (P0-11 item 2,
  `prompts.SELFCHECK_WRITE`, 315 characters less); an inferred or default write mode, read runs and `--check` runs
  are unchanged. Experimental: not measured on a real sub-agent. Off: `ccx config set prompt.slim false`.
- A fresh run's first message now opens with ccx's fixed rules; the run id, the lead and the workspace come after
  them (`ccx run id: <id>; lead: <who>`), so runs in the same folder start with the same ~700 characters (about 200
  tokens) a provider's prefix cache can reuse (P0-11 item 4). Small and not measured: Claude sub-agents and
  `--worktree` or cross-folder Codex runs gain nothing (their requests differ before ccx's text). `[ccx sub-task`
  still starts the message; a sub-session's title in Claude Code's resume list no longer shows the run id.
- Quota awareness (P0-17): `ccx quota --refresh`, reading freshness, default 60-minute automatic refresh
  (`quota.auto_refresh_min`, 0/false to disable), and quota-first candidate ordering (`quota.avoid_above = 0.8`,
  `quota.routing = "on"`, `"off" to disable). Unknown/expired readings stay explicit; failures have a cooldown. A vendor
  is ordered lower when any window is above 80% or its projected usage at reset is above 100%. Automatic refresh only
  probes a vendor whose latest existing reading is older than `quota.auto_refresh_min`; a vendor with no reading is
  never probed on its own (`ccx quota --refresh` does it by hand). A window reset alone does not trigger a probe.
- Quota stops keep evidence and at most one eligible cross-vendor retry, with the reason/reset in the receipt; non-quota
  errors do not trigger it. Run records keep a `quota_at_start` snapshot; the probe itself writes no run record and no
  ledger row.
- UI data adds freshness and projected-at-reset fields without changing the page; doctor adds a read-only quota line.
  Probe costs/usage and failures are recorded. Existing commands/options and `--no-fallback` remain supported.
  Tested with fake CLIs only; live limit recovery, startup cost and the <$0.005 probe target are not verified.
- Project-supplied role checks are displayed with their source, not automatically executed in the host shell;
  effective defaults and templates use only global checks or an explicit CLI `--check`. CLI receipts/notices
  and UI previews label the ignored project check. Fake-CLI process tests cover the CLI and confirmed UI path.
- Opt-in `[roles]` assignments (`agent:model:effort`) with per-project `.ccx/roles.toml` overrides and explicit
  CLI precedence. Shipped roles are empty; existing commands/options and non-role outputs are retained.
- `ccx roles` / `show` / `set` / `unset`, `run/route --role`, fixed-model automatic effort, `other` cross-vendor
  selection with recorded same-vendor/different-model fallback, optional role mode/worktree/review/check defaults and
  brief templates.
- UI role buttons and read-only `/api/roles`; reuse #233's preview/nonce/confirm, length limits, token/origin
  checks and `via=ui` audit. Configuration/template changes invalidate prepared role commands.
- Persist nullable role metadata, role receipts and conditional report column/totals. Optional role ability
  grouping via `ccx roles --ability` / `/api/ability?by_role=1` reuses #230 without modifying its default cells.
- Document Terra's official model name and prices and Astra's official context window (checked 2026-11-01;
  Codex CLI 0.164.0 help); reference role workflows retain their reported/untested evidence labels. Terra's
  installed accounting price remains unknown if its priors do not include it. No live model evaluation.
- Compatibility: No command or option removed. The existing CLI-surface/routing/UI/report tests cover the
  unchanged paths; new role tests use fake CLIs and launch the CLI from outside the repository.
- Refresh both STATUS pages to 2026-11-01: eight layers, measurements and limits, daily-use priorities and pending
  personal checks.
- Record decisions in per-PR `changes/<PR>.decision.md` files and fold them into `docs/DECISIONS.md` when releasing,
  avoiding conflicts between parallel PRs. Validate both note types with `--check`, preview both documents by
  default, and keep decision rows out of the CHANGELOG. All existing collector options remain available;
  temporary-repository CLI tests cover validation, ordering, preview, and release folding.
- Isolate detached-launch controls (`CCX_RUN_ID`, `CCX_LEAD_VIEW`, `CCX_DISCUSS_ID`) from acceptance commands,
  sub-agent CLIs (including reviewers), and review Git subprocesses while preserving other environment settings
  and the intentional sub-agent identity. Background logs still contain the full result and lead output is unchanged.
- Replay scrubbed real Claude Code 2.1.316 quota refusals through the fake CLI to check classification, one
  Claude-to-Codex fallback and reset receipts. Preserve four real probe costs and paired window readings to check
  historical `ccx quota` freshness and pace arithmetic; each recorded probe cost is below $0.005. No real Codex
  quota error was found in the scanned logs, so its refusal coverage remains synthetic. No core command or
  option changed; live automatic fallback remains unverified.
- Before creating a worktree, fetch only the current branch's upstream with a 15-second timeout and warn when
  the local HEAD is behind; failed or timed-out fetches warn once and do not stop creation. Never pull or change
  the worktree's local HEAD base automatically.
- Add `worktree.fetch` (default `true`) and `worktree.fetch_timeout` (default `15` seconds), both settable through
  `ccx config set`; disabling fetch uses the cached upstream distance without a network request.
- Record `base_behind` when known, including zero, in `run.json` / `ccx show --full`; omit it without an upstream
  or after a failed fetch, and keep compact output unchanged. No existing command or option was removed.
- Maintenance page (EN + ZH): add post-release candidates with prerequisites, estimated budgets and decision-rule
  locations; distinguish unregistered plans and fake-only quota checks from authorization and live evidence.
- Normalize per-PR notes to English, remove duplicate translations, wrap long lines and give early measurement
  statements their historical context without changing results or defaults.
- Added / 新增：P0-13 discussion A/B script and preregistration / 讨论 A/B 脚本与预登记。

- Prepare the P0-13 discussion A/B runner and bilingual preregistration: six existing r5 design tasks,
  two arms, one round, hidden acceptance scoring, cost per success, lead tokens and separate discussion spend.
  Shared clean-room preflight (including the Codex shell canary), quiet-machine waiting, unclean evidence
  tracking and an explicit `--execute` gate precede any paid run. Dry-run and a fake-provider one-task path
  require no real provider calls. No paid measurement or correctness improvement is claimed.
- 准备 P0-13 讨论 A/B 脚本和双语预登记：复用六道 r5 设计题，两组一轮，报告隐藏测试、每成功成本、主导 token
  和单列讨论成本。复用隔离 preflight、Codex shell 金丝雀、等待空闲和污染标记；真实付费运行需显式 `--execute`。
  干跑及一题 fake 通路不调用真实 provider。本次没有进行付费测量，也不声称做对率提升。

- No existing command or option is changed or removed; only a standalone evaluation script, documentation and
  tests are added. / 未改动或移除已有命令与选项，仅新增独立评测脚本、文档和测试。
- Keep infrastructure failures and unaccounted spend Unknown, stop on unknown cost, and count dispatches
  from run records. / 基础设施失败和未入账成本记 Unknown；成本未知时停机，派发数以运行记录为准。
- Make fake protocol tests independent of old r5 Git objects (absent in shallow CI checkouts), use temporary
  homes/hubs and labelled fake-usage ledger costs, and verify the same suite under a clean environment.
  Real evaluation scoring and unknown-cost stopping are unchanged. / fake 通路不再依赖浅克隆中缺失的 r5 历史提交；
  使用临时 home/hub、标记为 synthetic 的 fake usage 账本成本，并在干净环境复跑。真实评分和未知成本停机规则不变。
- Add a Today line to `ccx ui`: recorded delegation spend in API-equivalent dollars and subscription quota units,
  vendor quota use, and runs waiting for the person; keep the weekly aggregate. Totals cover all projects by local
  run-start date; the token-detail link explicitly selects all projects. Localize quota windows and singular text,
  show quota units with at most two decimal places, and cache waiting counts until ledger/recent-run files change.
- Show budget stops, review errors and quota substitutions from real `quota_fallback`/attempt records in run lists
  and receipts; preserve original status filters. Cross-vendor `substituted_for` alone is not quota evidence:
  retain reason=unknown without an explicit cause or quota evidence, and preserve an explicit cause when merging.
  The page reads
  `/api/data`; read-only `/api/quota` exposes the same asynchronously cached readings with timestamps, freshness,
  stale/Unknown states and probe failures. Keep every vendor visible while loading ("reading…") or after a scan
  failure (the error phrase), without premature probe advice. Unknown Claude suggests `--probe`,
  Codex `--refresh`; other vendors show "no quota reader" without a command. The page never probes.
- Send role-button tasks as structured JSON, preserving multiline text as one argv argument. Show and switch
  read/write mode in a fresh preview, reuse edit-verb inference for unconfigured roles, and retain I1 safeguards.
  Recognize generated role wrappers after edits or project switches and decode their task as JSON; replacing the
  wrapper with another command restores command preview.
  Manual role commands without a JSON-string task continue through command preview.
  No command, option or existing endpoint was removed; HTTP regressions cover the existing and structured paths.
- Review fix rounds for #243–#247 that auto-merge raced past: CONTRIBUTING.zh.md names the per-PR decision note;
  `collect_changes.py --apply` rolls CHANGELOG.md back when writing docs/DECISIONS.md fails; launcher variables
  are stripped case-insensitively; the fake Claude replay writes UTF-8; the worktree fetch timeout kills the whole
  process tree, `base_behind` reaches the result and the lead's one-line view, and `@{u}` is resolved from the
  full ref; the maintenance page's post-release table cites the right plan sections.
- Document the relayline (ccx) repository's `workspace.canonical()` rule for path comparisons, output, run records
  and test expectations in the English and Chinese contribution guides and delegation guidance.
- Explain macOS symlinks and Windows 8.3 names and extended-path prefixes; warn against asserting raw temporary
  paths against resolved paths, and scope the helper requirement to the relayline (ccx) repository itself.
  Synced skills and brief templates direct other projects to follow their own path conventions.
- Receipts attribute `agent` / `model` / `effort` to the final executor and retain the initial pick as
  `requested_agent` / `requested_model`; compact results and recaps name quota reassignments, budget stops and
  reviews that could not run, without reporting plain ok or changing command exit codes or `ok_self_checked`.
- Role runs retain auto-effort difficulty scores and rubric/keyword reasons in their receipts, route records and
  compact `ccx show`; old records remain readable. No commands, options or existing fields were removed
  (`tests/test_cli_surface.py` checks the command/option surface).
- Preserve failed/blocked statuses and `ok=false` when receipts include notices; same-vendor model substitution
  keeps its success status, while unavailable reviews (also legacy `not-run` without `error`) remain visible.
  Terminal summaries share the recap's status/notices and send uncertain work to inspection, not a positive verdict.
  A done self-checked result keeps its inspection hint unless its task-based review passed.
- Carry the original request and quota reassignment through review fix rounds and synchronize recovered executor
  fields. Compact receipts keep the worker's original `reported_status` when changing the displayed status;
  execution booleans/exit codes and the `ok_self_checked` distinction remain unchanged.
- Prefer installed CLIs with local login evidence in rubric routing, keyword runs and role `other`, with cached boolean
  doctor results and `routing.require_ready = true` by default. All-unknown candidates retain the existing fallback
  order with an explanation; `false` restores earlier readiness ordering. Credential contents are never read.
  File-existence evidence is stat'ed on every call; only doctor results use the quota refresh interval cache.
  Ordinary routing retains the existing fallback without login evidence and says "no login evidence for X, trying anyway".
  Missing files mean Unknown (keychain/environment login possible), without demotion or a "not logged in" claim.
  Role `other` crosses vendors for Unknown and uses the existing same-vendor, different-model fallback only for
  explicit negative login results. Foreign role models are replaced with fallback-vendor tier defaults, explained in why.
  Newer credential-file mtimes invalidate doctor cache results; doctor timeouts remain Unknown and are not negative-cached.
- Without --to, run/route refresh both Claude and Codex, in that order, retaining the 60-minute cooldown.
  Explicit --to X or a role constrained to X refreshes only X; role `other` considers builder/other candidates.
  Login ordering and the eventual model/tier do not narrow automatic refresh. Add `quota.probe_timeout = 15`,
  stderr refresh progress and failure warnings; preserve refresh cooldowns, quota ordering and fallback options.
- Show three copyable examples and the project-scope hint on stderr when `ccx roles` is empty; keep JSON and
  nonempty output unchanged. No command or option was removed; the frozen CLI-surface test checks this.
- `other` is a role assignment, not a `--to` value: both `ccx run --to other` and `ccx route --to other` are rejected
  by the existing CLI parser. DSH uses the adapter's API-key presence signal; no credential-file format or
  login-status command is assumed.
- Retain keyword route's original vendor fields for a named target and terminate quota probe process trees on timeout,
  including Windows cmd/npm shim descendants.
  Doctor regression tests isolate all four CLIs with fakes; add negative-cache/new-login, Unknown review and model-fallback cases.
- Keep readiness cache timestamps, sources and tool-home/binary paths internal; added route readiness rows
  contain only the stable states `ready` / `unknown` / `not_logged_in` and their `why` phrases.
  Preserve route.why as a mapping when adding login/model-fallback notes, keeping #252's effort receipts compatible.
  Readiness adds no clock-dependent route fields; route omits quota `freshness`, while quota queries,
  doctor and run snapshots retain live reading ages. Keep main's `projected_at_reset` for its existing tests.
  Restore pace, hours left, projections and expiry to real-time `now`,
  including internal routing decisions; do not promise that complete quota output stays equal as time advances.
  Cover stable readiness and changing live quota projections in rubric, keyword and lead-comparison commands
  from outside the repository with the clock advanced by twenty minutes.
- Refresh bilingual STATUS to 2026-11-03 with #243–#253, evidence limits, next steps and pending personal checks.
- Add separate completion, hidden-test accuracy and all-started cost reporting to R5, P13 discuss and B3-arms
  summaries, retaining failures, Unknowns and missing-cost counts before legacy eligibility or pairing filters.
- Keep environment-clean, contaminated and environment-unknown rates separate; show the whole batch's known
  spend without double-counting totals, components, reviews or children. Preserve all preregistered metrics.
- Document field provenance and legacy Unknowns; cover mixed outcomes and real summary entry points with offline
  tests. No paid evaluations or execution-policy changes.
- Separate completed P13 worker receipts from protocol violations, retain receipt kinds in R5 direct/B3 m3/m5
  records and R5 exports, and expose spend completeness without changing existing cost-per-success values.
- Fix a flaky doctor login-cache test by setting the login file mtime explicitly before the cached result.
- Accept or reject several memory suggestion IDs in one command, returning per-ID results and continuing past
  missing or already handled IDs with a nonzero exit code. Single-ID output fields and all existing commands and
  options are preserved; `accept --text` / `--topic` with several IDs fails before any writes.
- Mark unhandled suggestions older than `memory.suggest_expire_days` as expired when read (default 14 days;
  0 disables expiry). Reads compute expiry in memory without writing the table; existing add/accept/reject writes
  also persist computed expiry. Keep records for deduplication, omit expired suggestions from pending lists and
  session-start hints, and include an `expired` count in `ccx mem suggestions`. Invalid expiry settings warn once
  and fall back to 14 days; persisted expired suggestions never become pending again.
- Cover batch processing, single-ID compatibility, override validation and fixed-clock expiry through subprocess
  CLI tests outside the repository; document the commands and setting in English and Chinese.
- Memory suggestions keep task briefs and injected system text out of human preferences, filter table/list fragments,
  incomplete parentheses and numeric status reports, and deduplicate close paraphrases against notes and suggestions.
  Existing `ccx mem` options and output fields remain unchanged; fake-transcript and CLI regressions cover the filters.
- Pair real Claude quota-refusal replays with successful controls through the same fake CLI and run entry point,
  covering UTF-8 and legacy console encoding; preserve classification and exactly-one-fallback assertions.
- Keep successful-run cost medians and add all-observation known spend, right counts, missing-cost counts and
  spend per success, separated by cost basis; backfill existing cached cells and expose the fields through ability JSON.
  Include recorded costs of stopped, partial and running work in existing cells without changing ability evidence counts.
- Explain both cost metrics in ability output and bilingual feature docs: the final model bears the recorded cost
  of the entire attempt chain, which describes the workflow rather than intrinsic model ability. Routing is unchanged.
- Show `outcome=check_failed` or `outcome=check_broken` in receipts when the external check did not pass,
  and explicitly label self-checked recaps as not independently verified. Ordinary successful recaps,
  JSON `ok` values, exit codes, verdict rules and merge gates are unchanged.
- Include the failed or broken check outcome in terminal summaries even when the worker reports `done`;
  keep the existing inspection or repair hint instead of suggesting a positive verdict.
- Publish bilingual pg3b receipt and hc2 candidate recheck reports, including preregistration rules, the hc2
  threshold ambiguity, negative results, environment limits and API-equivalent spend.
- Scope hc1's $0.063 and roughly 30% savings claim to the historical old-code experiment of 2026-10-29.
  Show candidate hc2 alongside it: 28/30 overall, 25/27 clean, $0.088 per success, median wall 168 s;
  self and built-in were not rerun, and code and sandbox effects were not isolated.
- Align README, measured, maintenance and website claims in both languages. Report zero false positives
  among 19 ordinary ok receipts as this run only (95% upper bound about 15%, only six done), not below 2%.
  Report pg3b as insufficient evidence: zero ordinary ok; review passed all 29 self-checked receipts,
  including 15 hidden-test failures. Clarify experimental paths and H11's unchanged off-by-default status.
- Mark repair chains whose independent re-review did not run or returned an unclear verdict with an explicit
  `needs_lead` cue: distinguish completed fixes from attempted fixes by their reported status, preserve existing
  cue prefixes and cap the combined cue at 300 characters. Only unclear verdicts add a recap note; reviews that
  did not run retain the existing note. Exit codes, `ok`, reviewer selection, merge gates and `must_needs_repro`
  behavior are unchanged; ordinary receipts are unchanged.

## 0.5.0 — 2026-10-25 (save, check, split, share, control: cheaper defaults, review that checks the task, project catalog, shared work context, the board, stop and archive)
- Highlights: everything since 0.4.0 (PRs up to #104), grouped by theme below; 523 tests. Measured on real CLIs:
  shared work context, right the first time 36/36 vs 7/36 and 63 % less spend
  ([report](docs/research/2026-10-25-shared-context-ab.md)); project memory 9/9 vs 0/9 and hub memory 9/9 vs 0/9;
  seven-cores round 1 ([report](docs/research/2026-10-24-seven-cores-ab.md)): delegating cut the lead's tokens 32 %
  but not the total spend, routing gave no gain, review after the fix 3/3.
  Round 2 ([report](docs/research/2026-10-25-seven-cores-r2.md)): a cheap model was right 47/49 on trap tasks;
  review 36/36 vs 33/36 at +$0.004 a task; dividing the work 14/14 vs 12/14 at 20–39× the spend; ten parallel
  runs 2.5× faster but 4.7× the tokens. Default shape: one cheap model plus another vendor's cheap review.

### Save: routing and cost
- Default `tradeoff` is now `save` (was `balanced`): routing starts small work on the cheap model. With routing fed
  the seven-cores A/B (PR #30), 5-minute work goes to codex luna low (predicted 0.94, about $0.004) instead of
  claude sonnet medium (0.997, about $0.04); 15-minute work still goes to sonnet. An existing hub keeps its own
  `defaults.tradeoff` if it set one (`ccx config get defaults.tradeoff`).
- Explicit picks can teach routing. A verdict reaches routing only with a difficulty b, and a run with `--model`
  / `--effort` but no `--minutes` (or rubric flags) has none: in the seven-cores A/B (PR #30) 63 verified luna-low
  runs left routing at n = 0, still predicting p = 0.48 where they were right 55 times out of 63. agent-delegate's
  explicit-pick line now includes `--minutes <n>` and says why, and the result of such a run says
  `route.learns: "no: give --minutes ..."`. (The A/B's 84 runs were fed back into one person's routing state with
  b from the minutes the A/B used; luna low at 5 minutes then predicts 0.94 and `--tradeoff save` picks it.)
- H14, a head start for new users: the task-routing priors carry the seven-cores A/B round 1 per rung (`[observed]`:
  runs and first-rung successes by hidden tests, per difficulty). Until a hub records a rung's first outcome, that rung
  starts from the theta shift these outcomes imply at weight 0.5 (cap 1.5): luna low +0.67 (5-minute work 0.55 → 0.74,
  measured 38/45), sonnet medium +0.78 (42/42). A hub that already learned a rung is not affected. `ccx doctor` shows
  where routing starts ("routing prior"). See task-routing references/method.md §6b.
- `ccx route --lead` reads your own conversation's size from its last request when `--lead-ctx` is not given
  (`ctx_source: lead_session`; `given` / `none` otherwise; Claude Code and Codex leads) and prices it as its own
  term: each request you make re-reads it, and doing the task yourself takes more of them than delegating (new
  priors `lead_turns_self_base` / `lead_turns_self_per_b` / `lead_turns_delegate`, from the seven-cores A/B: 3 vs 2
  at small tasks). `--ctx-tokens` keeps its meaning (context the task adds). `task_routing.py route --lead-ctx`.
- `ccx propose` (H12): the same flags as `ccx route --lead`, plus a proposal id, whether it is worth offering and
  one line to say. `ccx run --proposal ID` records the yes and links the run; `ccx propose --no ID` records a no.
  `ccx propose --stats [--days 7]`: proposed -> agreed -> delegated -> judged, and the share of real
  (non-evaluation) runs with a verdict from the lead or the person (target 60 %).
- `--to auto` / `ccx route` no longer read a week of Codex session logs to know its quota. `quota.codex_readings`
  reads only the end (64 KB) of the session files changed in the last 48 hours (at most 40, newest first), plus
  small pieces further back at twice the distance each time, and parses only lines with `rate_limits`; when none of
  those has one it looks at up to 5 older files. Each file's readings are cached in
  `<hub>/ccx/codex-quota-cache.json` by (path, mtime, size). The pace now says when its reading was taken
  (`read_at`). Measured on one machine (144 session files, 2.5 GB): `ccx route --minutes 5` 13.9 s -> 0.70 s
  (quota 13.87 s -> 0.10 s uncached, 0.04 s cached), same projection as the full scan (0.224 vs 0.223).
- H2: every attempt taken for a quota stop leaves its evidence in `<hub>/ccx/quota-stops.jsonl`: Claude's rejected
  `rate_limit_event` as it came, or the hint that matched and the words around it (Codex and others), with run,
  agent, model and retry time. `ccx quota` shows the last five (`recent_quota_stops`). A wrong call (the word
  "quota" in a task's own output, a new wording of a real limit) can then be found and the hints corrected without
  spending quota to test. No quota stop has happened in real use yet (0 of 337 runs on the author's machine).
- A sub-agent's own sub-agents, limited by spend and quota rather than head count (proposals F10–F14, narrowed
  by the PR #6 measurements). F10: Codex's concurrency and F13: its sub-agent model are no longer forced to 3 and
  the parent's rung; ccx sets them only when quota is tight (1 at a time, one rung down) or snug (2), or when the
  lead says `--subagents N|off`. F11: the spend cap is the piece's budget (`--budget`, a queue item's remaining
  share), else `[subagents] max_usd`; a run over it stops as `over_budget` and `ccx resume RUN --budget X` goes on.
  F12: Claude write sub-runs get the Agent tool, because their sub-agents' spend shows while they run (stream
  events and `<session>/subagents/*.jsonl`, checked live with Claude Code 2.1.309); the watchdog reads it, and a
  Claude result is now counted from `modelUsage` — `usage` covered only the main conversation's last request
  (11.6k vs 19.9k cache-write tokens with one sub-agent), so sub-agent tokens were missed. F14: a brief listing
  3+ parts (or `--parallel`) explicitly asks for sub-agents on the independent parts. Docs now say that with
  codex-cli 0.164 + gpt-6-luna/low sub-agents were not started even when asked, so these limits are untested live.
- The lead's own context (proposal H10). Almost all spend is the lead re-reading its whole conversation every turn
  (here: sub-agents $0.34 in 30 days; the median lead turn re-reads ~220k tokens, ~$0.06, over ~19k turns). `ccx lead`
  lists recent lead conversations: turns, what the last and the largest turn read, cost per turn, advice. `ccx sync`
  adds a Claude Code UserPromptSubmit hook (`ccx lead --hint`) that prints one line when a conversation re-reads more
  than 150k tokens a turn (at most once per 20 turns, never fails the turn); `ccx uninstall` removes it. Codex: no
  per-turn hook yet. `ccx report` shows "Lead cost per turn"; agent-delegate says to send big reads out and hand a
  long conversation over to a fresh one.
- A model for the lead itself (proposal J5): `ccx lead --suggest` reads the last 30 turns of this conversation
  (Claude Code), sorts them into code edits, doc edits, reading/running and talk (files changed through the shell
  count as code), and compares what a turn costs at this context size on each model. When code is under a fifth of
  the turns it suggests one rung down, with the saving per 100 turns and how many turns pay back the one cache
  rewrite a switch costs; otherwise it says to stay. `ccx report` adds what the same lead turns would have cost one
  rung down. Here: 7 days of lead turns $1,204 AE, one rung down $952 less; this conversation (~440k tokens a turn,
  half its recent turns editing code) is told to stay on opus.
- Long output cut down before the lead reads it (proposal J3): `ccx sum -- <command>` runs the command, keeps the
  full output in `.ccx/sum/` (git-ignored, last 20) and prints only what matters — for tests each failure's header,
  last frame and error line plus the summary; for diffs files changed with +/− counts and the first hunks; for logs
  error lines with one line of context, repeats folded, and the tail. Capped at 2,000 characters
  (`--max-chars`); `--ask "..."` lets a cheap routed model answer from the saved output; the exit code is the
  command's. agent-delegate tells the lead to use it. Here a 40,657-character `git diff` came back as 2,053.
- What the lead re-reads every turn (proposal J1): `ccx lead --breakdown` splits the first turn's measured
  prefix into system prompt, built-in tool definitions, each MCP server's tool definitions, each instruction file,
  the skill list, the start hook's output and the rest, from the tools' own session files (Claude Code's request
  shape and start-up attachments; Codex's base instructions, tools and AGENTS.md). Sizes are estimated from the text
  and scaled to the measured count; each part shows its cost per 100 turns, and big ones get advice (turn off an
  MCP server this project doesn't use, link fewer skills, shorten an instruction file). Here: 78.6k tokens a turn,
  of which built-in tool definitions ~23k, the skill list ~6k, one browser MCP server ~5.6k.
- Where the prompt cache broke (proposal J2): `ccx lead --cache` finds turns that re-wrote the conversation into
  the cache (Claude: cache writes jump; Codex: uncached input jumps) and names the likely cause — idle longer than
  the cache lives (1 h when Claude Code asks for it, else 5 min; ~10 min for Codex), a model switch, the
  conversation compacted, an instruction file edited, the tool list changed — with what each break cost over a
  cache read. The previous long session here had 5 breaks costing ~$8.5 extra (3 idle, 2 compactions).
- A formal comparison over a week (proposal H11). `ccx trial start [--days 7] [--rate 0.5]` puts about half of the
  delegable tasks on the lead's side ("do this one yourself", closed with `ccx ab done`) and delegates the rest,
  balanced per kind of work and difficulty. Both halves are measured the same way: the lead conversation the task
  belongs to (and its own built-in helpers) in the task's window, plus the sub-agent's spend and ten minutes for
  checking a delegated result; unjudged runs don't count as having held up. `ccx trial report [--markdown]` and a
  card in `ccx report`; fewer than 10 tasks a half is shown but not called a result. Usage events now carry the
  built-in helper's parent conversation, and self-run samples count only their own conversation.
- `ccx trial` has a third half, "native": a Claude Code conversation that did the task with its own built-in
  helpers or a dynamic workflow (ultracode). Tag it with `ccx trial tag --arm native --session ID [--kind K --b B
  --ok 1|0 --since/--until ISO]`; its spend is read from that conversation's files, every helper and workflow agent
  included. The report compares each half with the lead doing it itself only within the same kind and difficulty
  (weighted by task count, 95 % interval resampled within buckets) and says "deferred, no conclusion" below 10
  matched tasks a half. `ccx trial report --markdown` shows three columns.
- Lead usage now ties a workflow's agents (`<session>/subagents/workflows/wf_*/agent-*.jsonl`) to their
  conversation; before, their tokens were counted as separate conversations and missed by per-session windows.
- `claude -p` sub-runs pass `--settings {"ultracode": false, "workflowKeywordTriggerEnabled": false}` and no longer
  inherit `CLAUDE_CODE_EFFORT_LEVEL`, which overrode the routed `--effort` (checked against Claude Code 2.1.309).
- The dashboard's saving is measured from `ccx trial` when a trial has enough tasks in both halves, otherwise it is
  labelled a model ("Estimated saving (model)", `saving_kind` in `ccx stats --summary`) with what it assumes.
- Smaller APIs through Claude Code as providers, each with `daily_usd = 1.0` and taking part only when its key is
  set: `kimi`, `glm`, `qwen` (base URL from `DASHSCOPE_ANTHROPIC_BASE_URL`), `openrouter`. A provider can carry its
  own `prices`; a pay-per-token model with no price is refused, since its daily cap could not hold.
- Pay-per-token agents are never a quota fallback or a reviewer unless pinned; `ccx agents` shows `ready`,
  `needs_env` and `daily_usd`; `ccx report` counts every DeepSeek route as one stream and other providers as one more.
- `ccx discuss --dry-run` estimates turn by turn: the price of each agent's model at `--tier` × (the CLI's start-up
  overhead + question + context + the points passed so far), for the longest talk (`usd_max_est`: every round, then
  the judge) and the shortest (`usd_min_est`: agreement in round 1). Earlier discuss turns on the same rung
  (agent:model:effort) in the ledger replace the model. It also says which model each agent will use (`models`) and
  where each number comes from (`basis`). The old estimate averaged all recent read runs and said $0.036 for a talk
  that cost $0.283 (discuss-r1); replayed on the same inputs the new one says $0.17–0.40.
- `ccx discuss --tier` defaults to `auto`: every agent talks at T2, except one whose subscription quota is projected
  past 100% by its reset (`ccx/quota.py`): it steps down to T1 (Claude on haiku, Codex on luna). `--dry-run` shows
  each agent's tier, model and why (`tier`, `models`, `tier_why`); the saved discussion keeps `tiers`. A tier given
  (`--tier T1`) applies to all, as before.

### Check: review and acceptance
- Independent review is cheaper and checks the task, not the tests (seven-cores A/B, PR #30: routing picked
  claude sonnet medium as the reviewer, 20–40x the luna-low work it reviewed; it mostly asked for more tests and
  missed the same real bug three times). Now each other vendor's T1 rung (claude haiku low, codex luna low, ...)
  comes before the routed rung, so sonnet is only the fallback in `[review] also`. The review brief asks the reviewer
  to go through the task requirement by requirement (each return value, case, rule and error it names), since the
  acceptance tests may cover only some; a requirement not met is `[must]`, missing tests are a `[note]`. Real check
  (inventory task, luna low worker, `--review on`, 3 runs): haiku low found the bug each time ("returns Item
  objects, the task asks for SKUs"), the fix round made the hidden test pass 3/3 (round 1 with review: 0/3), review
  cost $0.004–0.009 per run (round 1: $0.04–0.09).
- H13, a review when the evidence is weak: in `--review auto` (the default) a write run is also reviewed once, by the
  cheapest rung of another vendor (about $0.005), when its acceptance command is `weak` (it passed wrong work before,
  J7) or there is no acceptance command and only the sub-agent checked itself. At most `[review] weak_daily` (20) a
  day, counted from `weak_review` ledger events; `[review] weak = false` or `--review off` switches it off. Whether
  this catches more wrong work is left to the next evaluation round.
- J7, how far an acceptance command can be trusted: `ledger.check_trust(rows, p=None)` groups runs by their
  `--check` command and place (the folder name, numbers collapsed; a ccx worktree counts as its repository) and counts
  how often a pass was then judged wrong by the person or the lead. With at least 3 judged and more than 20% wrong the
  command is `weak`: its pass no longer makes a probable verdict (the run waits for a person), the run result's `check`
  says `weak` with a note, and `ccx report` has a "Where it was wrong" card listing such commands. The run's ledger row
  now keeps its check (`check: {key, cmd, passed}`); older rows are read from their run.json. Replayed on the
  seven-cores round-1 ledger: all 19 runs that passed the check but failed the hidden tests (the report's 14 in groups c
  and d, 3 inventory runs of the delegation arm, 2 of the pilot) fall in weak groups, and no group without such a run is flagged.
- A failed `--check` now escalates. When the sub-agent says done and ccx's own run of the acceptance command fails,
  the attempt is marked `check_failed` (learned as a failure of its rung) and, while a rung is left, the same session
  continues on the next rung with the check's output; before, only blocked/failed escalated and a cheap model that
  wrongly said done stopped there. The check runs once per attempt (the last result is reused, not re-run).
- `ccx undo --apply` no longer records the run as wrong. It restores the files, writes `undone.json` and an `undo`
  event (`reason: undone`), and the run waits for your verdict (the 12-hour sweep skips undone runs). Add `--wrong` to
  record it as wrong in the same step (a lead verdict: it teaches routing). Seven-cores A/B question 8: undoing to
  retry or to split the work used to teach routing a failure. See docs/DECISIONS.md.
- J7 spot checks: `ccx verify --sample N` picks N random probable verdicts (soft) of this week that nobody judged
  since, shows what each run changed (summary, files, check or self-check, why it was judged), and asks ok / wrong /
  skip; an answer is your verdict (`ccx verify`), so it teaches routing and feeds `ledger.soft_trust`. Without a
  terminal, or with `--list`, it prints the picks as JSON. Evaluation runs are left out unless `--include-evals`.
- Trust in probable verdicts (proposal J7). `ccx stats --summary` / `ccx report` count how many probable verdicts
  (H13) were later judged again by you or the lead and how many of those the other way; once 5+ were re-judged and
  over 20% overturned, new probable verdicts stop teaching routing (a weak check may pass wrong work as right).
- Verdicts without asking (proposal H13). A finished run nobody judged for 12 h gets a probable verdict from the
  evidence: right when ccx's check passed or the sub-agent self-checked, the independent review (if any) passed, and
  it was neither undone nor sent back; runs without such evidence wait for a person. `ccx undo --apply` records the
  run as wrong. Verdicts drawn this way are marked `soft`, kept apart in `ccx stats` / `ccx report` ("judged by you
  or the lead · N probable"), feed routing only where nothing was learned yet, and any `ccx verify` overrides them.
  `ccx verify --ok 0 --reason unfinished|wrong|overreach|other` records what was wrong; the report counts reasons.
  Runs quietly at session start; `ccx verify --sweep [--after-h H]` by hand.
- H14, a weekly "where it was wrong" in `ccx report` (`ccx/accuracy.py`), this week next to last week: per agent ×
  tier × kind of work the share of judged pieces that were wrong and that needed rework; routing's prediction `p`
  against what happened (Brier score and binned calibration; right = judged right and done by the rung routing
  picked); how many probable verdicts were overturned later; and the acceptance commands that let wrong work through
  (J7). Evaluation runs are left out (`ledger.is_eval`); `ccx report --include-evals` counts them. `ways.pieces` rows
  now carry `ts`, `p`, `attempts` and `ok`.
- H9 statistics without evaluations: `ccx way --stats` (and the builder order `ccx way` uses) leave evaluation runs
  out (`ledger.is_eval`: label `eval-...`, `--no-ab`, ccx's own probes); `--include-evals` counts them. Each agent's
  rates are also split by tier (`tiers`, by the model:effort that finished the piece), so a cheap tier's misses are
  seen apart from the strong one's. On the maintainer's hub (30 days, code) the seven-cores A/B had made codex 116
  judged pieces at 71% first-time-right and claude 51; real use alone is codex 9 at 78% and claude 4.
- `ledger.is_eval(row, runs=None)`: one rule for "this run measured ccx, not the person's work" — label `eval-...`,
  started with `--no-ab`, or ccx's own probe (`selftest`, `quota-probe`). Verdict rows are judged by the run they
  point at (`ledger.runs_by_id`). `--no-ab` is now kept in the run's ledger row (`no_ab`) so it can be told apart.
  Statistics that learn or judge from real use call this to leave evaluations out.
- The session-start line "N delegated piece(s) wait for you" leaves out evaluation runs (`ledger.is_eval`: label
  `eval-...`, started with `--no-ab`, ccx's own probes). On one real hub the count went from 33 to 16. `ccx ui` itself
  still lists those runs.
- agent-delegate: when ccx already ran your `--check` and it passed, don't run it again yourself (H11: that is what
  makes delegating save the lead a turn).
- Read-only sub-tasks are told their shell still works: in a real E8 run gpt-6-luna/low once answered that it had
  no tool to read the file it was asked to read.
- `ccx resume --review auto|on|off`, as `ccx run` has. A write follow-up was always reviewed `auto`, so a Codex-only
  preflight called Claude (haiku) for the review.

### Split: delegation, the lead, projects
- agent-delegate skill, new section 0 "Offer it; the person decides" (H12): before a large, checkable piece of work
  nobody asked to delegate, the lead runs `ccx propose`, offers in one line only when it is worth it, delegates only
  on a yes with `ccx run --proposal ID` (never `--no-ab`, which marks an evaluation run) and always gives
  `ccx verify`; a no is recorded with `ccx propose --no ID`. Section 7 offers a discussion the same way (H4).
  The skill's description now covers that offer; task-routing points to `ccx propose` and `--lead-ctx`.
  `ccx propose`'s line says the odds as a percentage.
- `ccx projects scan` / `ccx projects` / `ccx projects show <name>`: a catalog of the person's projects, found by
  code (no model, no network) under the folders in `projects.roots` (default empty; `ccx config set projects.roots
  "DIR;DIR"`). A project is a folder with `.git`, rule files (AGENTS.md / CLAUDE.md) or a build file, or a README
  right under a root. A folder with projects right inside it and no work of its own (no `.ccx/`, `topics/` or
  STATUS) is a group: not listed, its rules are inherited by the projects inside. Repositories inside a project
  (e.g. `shared/source/X`) are listed too, with `parent`. Dependency, build, backup, worktree, topics and archive
  folders are skipped, and a link or junction to a folder already seen is recorded once (`also_at`). Each entry
  keeps a one-line summary (README / AGENTS first paragraph), aliases (folder, titles, git remote, package name,
  Chinese names in titles), keywords (README titles one level down), the rule files to read first (nearest
  first), state files (STATUS, handoff, .ccx/context.md, topics/), last activity and the latest commit subjects
  and journal lines. The catalog is `<hub>/ccx/projects.json`, on this machine only; a scan of a real workspace
  with 31 projects took about 1.4 s (`ccx/projects.py`, `tests/test_projects.py`).
- The project catalog stays fresh by itself: at session start (`ccx mem delta`, the start-up hook) ccx rescans
  `projects.roots` in a detached, windowless process when the catalog is older than `[projects] refresh_hours`
  (24; 0 = off), or when roots are set and nothing was scanned yet. The start never waits; one scan at a time
  (a start within 10 minutes of the last one leaves it). `ccx projects scan` is still the full manual rescan
  (`ccx/projects.py` `refresh_later`).
- `ccx run --project <name, alias or sentence>`: delegate into a project from the catalog. The name is resolved
  like `ccx where` (one project, else an error listing the candidates); the run goes to that folder and the
  brief starts with the project's rule files (nearest first) and state files. When the project's rule files
  speak of approval, authorization or a freeze, ccx does not start the run: it quotes those lines as written
  (`approval_rules`, file and line) and the lead decides from them, or asks the person, then runs again with
  `--rules-ok`. `ccx where` shows the same lines with its pick. The agent-delegate skill and the session start
  (one line, only when a catalog exists) say: a project named without a path -> `ccx where` first.
- `ccx where "<a sentence>"`: which project a vague sentence is about ("改一下那个桌宠", "the harness PR"), by
  code only, free. Words that say what to do (fix, PR, 改一下, 那个 ...) are dropped; the rest is looked up in each
  catalog entry's name, aliases, path, sub-folder README titles, topics, summary and latest commits / journal
  lines (Chinese by two-character pieces, English with one-letter typos allowed). One clear candidate is given as
  `pick` with its path and the files to read first; when several fit, all are listed with a confidence and why,
  for the person to choose (`ccx/projects.py` `where`).
- One adapter per agent CLI (proposals I1–I4). `ccx/agents/<name>.py` answers the same questions for Codex, Claude
  Code and Gemini CLI: how to run it headless and parse the result, where its sessions live, how to check its
  login, its instruction file and start hook, how permissions are given, its vendor, official or community
  support, the CLI version checked, and what it can do (`can_lead`, `can_work`, `can_resume`, `builtin_subagents`,
  `quota_readable`, `live_cost`, `turn_hook`). `runners.py` keeps the shared parts and re-exports the old names.
  `ccx agents` lists them (plus providers); `ccx doctor` shows each one's vendor, support and capabilities, and only
  the official agents are required. "Another agent" now means another vendor: DeepSeek through the Claude CLI is
  its own vendor (a provider can say `vendor = "..."`), so Claude may review DeepSeek's work. The quota fallback
  lets routing pick the cheapest in total among installed agents of another vendor, and reviewers default to
  routing's cheapest easy-read rung per other-vendor agent; `[review] by` is empty by default and only pins.
- `--as` (in `ccx mem delta`, `ccx fresh`, `ccx lead`) takes its choices from the adapters: an agent is a possible
  lead when its adapter says `can_lead` (`ccx.agents.leads()`), instead of a list written into each command.
  docs/research/2026-10-25-gemini-lead (EN + ZH): what a Gemini CLI lead would need (its SessionStart and
  BeforeAgent hooks exist by its docs), the work in pieces and how big; not built, the person decides.
- DeepSeek as the fourth vendor: an adapter for DeepSeek's own agent, DeepSeek Harness (`--to dsh`; headless
  profile, `--json` events, model in a `--patch` overlay, sandbox in `DSH_PERMISSION_MODE`, session-log upload and
  telemetry turned off; checked against dsh-v0.2.1-rc.3 source, not run for real), and DeepSeek through Codex
  (`--provider deepseek-codex`, a `-c model_providers.deepseek` override with `env_key`; run for real). Provider runs
  on Codex disable `apps` and `plugins` (219k vs 10k input tokens per request, measured) and Codex's own sub-agents.
- DeepSeek can lead, by two routes, tested on a real machine: DeepSeek Harness (`dsh` 0.2.1-rc.3 headless) handed
  work to Codex, and Claude Code running a DeepSeek model (`--bare`, ANTHROPIC_BASE_URL) handed work to Claude.
  `lead_identity()` tells the lead from the environment (`DSH_SESSION_ID`; the provider whose ANTHROPIC_BASE_URL
  Claude Code uses; Codex's config.toml `model_provider`; or `CCX_LEAD`), `--from` accepts dsh and the providers,
  and every run records `caller_vendor` (deepseek on all three routes). `dsh` is `can_lead`; `ccx mem delta --as
  claude` counts the notes for the provider when Claude Code runs one. A Claude sub-agent of such a lead gets neither
  the lead's DeepSeek endpoint and key nor `CLAUDE_CODE_SIMPLE` (which made it bare and "Not logged in").
- ccx finds the `dsh` bundled with the DeepSeek Harness desktop app on Windows from the uninstall registry's
  InstallLocation when it is not on PATH (adapters get an optional `locate()`); `ccx doctor` shows where. Tests set
  `CCX_NO_LOCATE` so they never find a real CLI.
- A dsh session keeps the read-only / write mode it started with, so ccx no longer continues a dsh session across
  read and write (a write task continued in a read-only session could not edit, real run).
- `ccx sync` warns when, with an external snapshot, a lead such as dsh does not load it. agent-delegate says how
  DeepSeek leads (PowerShell 5.1 shell, `--brief-file`, dsh needs `danger-full-access` and what that means). README
  (EN + ZH): leads are Claude Code, Codex and DeepSeek (tested); Gemini CLI untested.
- `ccx discuss "question"` (proposals H3, H4, I7): 2–3 models from different vendors talk a decision through. Roles
  by order (`--with A,B[,C]`, default the installed agents, one per vendor): one proposes, one finds faults
  (`CRITIQUE: objections|agree`, `[must]`/`[note]`), one judges (`RECOMMEND:` plus `[consensus]`, `[disagreement]`,
  `[reason]`); with two vendors the proposer also judges and the result says so. At most 3 rounds (`--rounds`), and
  it stops early when the critic agrees; between turns only the points travel (summary ≤500 characters, ≤8 items of
  ≤300 each), never a whole answer. Every turn is a read-only, ephemeral ccx run with no review and no sub-agents,
  so it is accounted like any run. The result has recommendation, consensus, disagreements and reasons;
  `--dry-run` shows who would take part, the most calls and an estimate from each agent's recent read runs;
  `--show ID`, `--list`. `ccx ui` gets a Discussions page (turns drawn as a conversation, the outcome under it) and
  a "recent discussions" list on the overview. H4: agent-delegate section 7 tells the lead to propose a discussion
  for decisions costly to get wrong and to start one only on the person's yes.
- `ccx discuss` names the model for every turn, so a provider such as `deepseek` (no row in the tier table) can take
  part: it runs on its own model instead of failing with "tier T2 has no deepseek model".
- `ccx discuss` reads the critic as agree / objections / unparsed (`discuss.critique`): `[must]` items count as
  objections even without the `CRITIQUE:` line; no line and no `[must]` is unparsed, which neither ends the talk
  early nor counts as agreement. An unparsed critic, or a judge without `RECOMMEND:` or without tagged items, is asked
  once more in the same session (resume) with the rule repeated; if it still does not keep to it, the turn says
  `unparsed` and the result lists `unparsed_turns` (and `unparsed` for the judge) instead of guessing. `ccx ui` marks
  such turns. Discuss turns now keep their CLI session (`Request.keep_session`) so they can be resumed, and
  auto-archive tidies them like other finished runs.
- H4 in code, not only in the skill: when a lead (Claude Code or Codex, told from the environment, not from
  `--from`) or a ccx sub-agent starts `ccx discuss` without `--confirmed`, it gets the estimate and `"ran": false`
  instead of a discussion; the person typing it in a terminal runs it as before. agent-delegate §7 says to add
  `--confirmed` on the person's yes.
- docs/research/2026-10-25-discuss-three-vendors (EN + ZH, data JSON): the first real three-vendor `ccx discuss`
  (Codex proposes, Claude criticises, DeepSeek judges, T1): independent judge, every tag read, $0.016 against an
  estimate of $0.009–0.021, shown in `ccx ui`. The critic never agreed in three rounds (its `[must]` items were
  refinements); Gemini CLI, `dsh`, Kimi, GLM, Qwen and OpenRouter: not run (not installed / no key). README (EN + ZH)
  says discuss ran for real.
- `ccx discuss --bg` runs the discussion detached, the same way as `ccx run --bg` (one shared `detach()` in
  `ccx/commands/common.py`): the id is fixed and a "starting" record saved up front, so `ccx discuss --show ID` and
  `ccx ui` follow it turn by turn; the detached process's output goes to `<hub>/ccx/discussions/<id>.log`.
- `ccx way "brief" --risk low|visible|critical` (proposals H8, H9): the risk picks one of three ways of working.
  low = one agent builds, another vendor reviews when it is worth it (F1); visible = another vendor plans (`[step]`,
  `[accept]` items), one builds with the plan in its brief, the planner accepts the diff (one fix round; the
  acceptance is stored as the build's review, so probable verdicts see it); critical = two vendors each build a
  version in their own worktree and a third (or the second's vendor in a fresh run) compares them (`PICK: A|B`),
  only with `--yes` because it costs about twice as much; nothing is merged automatically. `--dry-run` shows the way
  and roles. H9: `ccx way --stats` gives, per kind of work (code / read / research / write) and agent, how often a
  piece was right the first time (judged right, no follow-up, no review fix) and how often it needed rework (a
  follow-up, a review fix, or judged wrong), over judged pieces only. With 5+ judged pieces these rates order who
  builds, and a builder right the first time under 50% gets a planner (solo -> plan_build). `ccx ui` shows the
  table under "Who is reliable at what".
- `ccx task resume` restarts a step whose run was killed before its agent session began. A real run killed after
  12 s (seven-cores functional check) left a run record with no session id and no ledger row; resume then only
  printed "do step 1 yourself" and exited 0. Now every fresh run saves the person's brief (`runs/<id>/brief.md`) and
  its acceptance command (`check_cmd` in run.json), and resume starts the step again on the same agent and rung from
  that brief plus the checkpoint brief, telling the agent to look at `git diff` first. The result says
  `restarted: <old run id>`. Checked on a real Codex run (gpt-6-luna low) killed after 4 s.
- `ccx send --to` offers only `codex`, the one it can do (`codex queue`); `--to claude` used to be offered and then
  fail. The README says why: a Claude Code session, terminal or desktop app, has no way in for a message from
  another program; a Claude sub-agent is followed up with `ccx resume <run_id>`.
- Two small fixes from the seven-cores A/B (PR #30): the spend-cap message shows amounts below a cent with four
  places (a $0.0001 cap read "spent $0.00 (cap $0.00)"); agent-delegate tells the lead that a printed result with a
  `run_id` means the delegation ran, so it must not send the same brief again (a real Codex lead did, after a run
  that had already passed) and should use `ccx resume <run_id>` to add to it.

### Share: memory, shared work context, the board
- Shared work context (docs/shared-context.md): ccx reads what a session has been doing from the tool's own session
  file, by code (Claude Code projects record, Codex rollout, dsh session; dsh's zstd files through Node or dsh's own
  Electron), and the other tools can read it. `ccx run --context auto|on|off` attaches the lead's recent asks,
  settled sentences, plan, changed files and latest message, each with time and source, ~1k tokens (auto: write
  tasks only; `[shared_context] run`); `ccx peek claude|codex|deepseek` is a read-only look at another tool's open
  session here; the per-turn hook adds one line per other tool that did something since you last looked
  (`[shared_context] turn = false` turns it off). All of it framed as data, not instructions, in the sub-agent's
  rules, the leads' memory block and the board's AGENTS.md block. Each tool keeps its own context: this is a shared
  summary, not one shared context. A/B on real CLIs in docs/research/2026-10-25-shared-context-ab.md.
- Shared memory in use (proposals H5, H6, I6). H5: `ccx mem suggest [--from-transcript claude|codex]` gathers
  notes worth keeping from a lead session (what the person asked to be done a certain way, decisions, pitfalls,
  each with its source); `ccx fresh` and `ccx handoff --from-transcript` gather them too; the session start says
  how many wait; nothing is written until `ccx mem accept N [--text ...]` (or `ccx mem reject N`). The gathering is
  heuristic and lets ordinary sentences through, which is why the person decides. H6: this project's notes come
  first at session start; each note counts how often it is shown or found (`mem search`), and `ccx mem stale` also
  lists notes nobody used for 60 days. I6: a tool with no start hook (Gemini CLI) gets up to 4 notes that share
  words with the task in its brief (~300 tokens at most, none when nothing matches); `ccx sync` writes the memory
  block into the context file of every tool that can lead (from the adapters, not a fixed pair), naming the hub
  original.
- Shared hub notes now reach Claude and Codex sub-agents too (I6). Before, a tool with a start hook was skipped on
  the assumption that its hook shows memory, but under a sub-agent `ccx mem delta` prints nothing, so hub notes
  never reached Claude or Codex sub-agents at all. Every sub-agent's brief now carries up to 4 notes that share a
  word with the task (`memory.for_brief`, budget unchanged at ~300 tokens); no shared word, no note.
- `ccx mem report [--days 14] [--json]` (H6): who wrote the shared notes that were used and who used them (a
  writer x user matrix), per project, by way of use (session start, search, a sub-agent's brief), and how many
  notes written in that time nobody used yet. `memory.mark_used` now records `by`, `project` and `via`; uses
  recorded before this count as `unknown`.
- `ccx ui` shows "Suggested notes" (H5): each pending suggestion with its kind and source, and a yes / no button
  (`POST /api/suggestion`) that writes it to shared memory or drops it. It is the page's only write and is accepted
  only from the page itself: Host and token as before, plus this server's own `Origin`, `Sec-Fetch-Site`
  same-origin when sent, and a JSON body. A snapshot (`--export`) shows `ccx mem accept N` instead. The overview's
  first line counts them. DECISIONS: narrows "phase 1 is read-only".
- Suggested notes (H5): only the first 3 are shown, at the session start, in `ccx mem suggestions` and in `ccx ui`
  (the person's own preferences first, then decisions, then pitfalls; newest first); `ccx mem suggestions --all` lists
  the rest. The person's call (2026-10-25): the rules only sift, the person judges; no model filter. The rules are
  also tighter: a preference must be a standing rule, not the task at hand (continue, step N, an absolute path, a file
  to change, "put this into X", a proposal/PR id first; "改成"/"统一" are no longer markers); the lead's own sentences
  leave out progress lines, reports (pushed, a commit id, tests pass, headings), fragments under 14 characters and
  "pitfalls" said to the person; bare "原来" no longer counts. This is NOT an accuracy result: on a held-out set (30
  candidates from another session, labelled blind by the coordinating session, not by the person) the new rules agree
  13/30 (old rules 7/30; the target was 4/5), and 2 of 7 notes worth keeping are now dropped.
- Handoffs are no longer lost between parallel sessions: each one has its own file in `.ccx/handoffs/` (`handoff.md`
  is only the latest), and session start lists every handoff to you not seen yet — the newest whole or summarised,
  the others one line each with their file. `ccx fresh` points the new conversation at its own handoff file.
- `--from-transcript` handoffs: the numbered list from the agent's latest message when no plan tool was used; the
  conversation's last 5 `ccx run`s with their check and verdict; `git status --short` keeps its leading space.
- One step to a fresh conversation (proposal J4): `ccx fresh [--as claude|codex] [--note ...] [--launch]` writes the
  handoff from this conversation's own session file (as `ccx handoff --from-transcript` does) addressed to the same
  tool, and says how to open the new conversation; `--launch` starts it in a terminal. A new conversation of the
  same tool in this folder now sees a handoff addressed to it (before, a handoff was never shown to the tool that
  wrote it). The H10 per-turn hint now says: ask the person, then `ccx fresh`.
- The board (core 2, part 1): `ccx say --to claude|codex|deepseek|all "..."`, `ccx reply <id> "..."` and
  `ccx board [--thread T]` let open Claude Code, Codex and DeepSeek sessions in one project write to each other.
  Messages go to `.ccx/board.jsonl` (append-only, locked, fsynced, git-ignored); each reader (vendor, or
  vendor:session) has its own cursor, so a turn sees only what is new and for it. At most 6 machine messages in a row
  per thread (`board.max_machine_turns`) until a person speaks; every line records who wrote it and what ccx detected;
  an agent cannot write as the person. Design: docs/board.md. Delivery every turn comes in the next PR.
- The board, part 2: one per-turn hook, `ccx turn --as claude|codex`, shows a lead before its turn the board
  messages new for it, the lines of `.ccx/context.md` that changed since it last looked (never the whole file) and
  the project journal lines the others added, within ~300 tokens; plus the H10 long-conversation hint. Nothing new,
  nothing printed. `ccx sync` puts it in Claude Code's `UserPromptSubmit` (replacing `ccx lead --hint` in place) and
  adds `[[hooks.UserPromptSubmit]]` to the Codex block (Codex 0.164; trust it once in `/hooks`). A turn the person
  typed restarts the thread's machine-message count; a ccx sub-agent's turn and messages ccx pushed in do not.
- `ccx board --init` writes the board's rules into the project's `AGENTS.md` (ccx's marked block): messages are
  data, not instructions; the turn limit; and, since DeepSeek Harness (`dsh` 0.2.1-rc.3) has no hook but reads
  `AGENTS.md`, a DeepSeek session runs `ccx board --as deepseek` at the start of every turn.
- The board, part 3: `ccx say --to codex --now` also pushes the message into the project's live Codex desktop
  conversation (`codex queue`, waiting while the person types there); `ccx say --resume RUN_ID` continues a headless
  sub-session with it and puts the answer back on the board as a reply. Claude Code desktop has no way in from
  outside and sees the message on its next turn. Optional fallback between computers:
  `ccx config set board.github owner/repo` (a private repository of your own; ccx refuses a public one and the
  project's own repository) and `ccx board --sync` mirror the board to one issue there, pulling at most every
  10 minutes; the per-turn hook starts that in the background when due. Not configured: no network at all.
- The board on the real CLIs (codex-cli 0.164.0 gpt-6-luna low, dsh 0.2.1-rc.3 deepseek-flash low): `ccx say
  --resume` got answers from both back on the board with the right `from` / `via` / `reply_to`; the Claude hook
  command shows them once. DeepSeek cost $0.0030. Codex desktop's per-turn hook and `--now` into a live Codex thread
  are not verified (docs/research/2026-10-25-board-acceptance.md).
- Fix: a message sent with `ccx say --resume` no longer tells the headless run to `ccx reply` itself (ccx posts its
  answer; dsh had no `ccx` on its PATH and said so in its answer).

### Control: stop, archive, accounting, permissions
- `ccx stop <run_id>` stops a running delegation and keeps it resumable. Sub-agents now start in their own process
  group (Windows `CREATE_NEW_PROCESS_GROUP`, POSIX `start_new_session`), and the run record keeps the child's pid,
  ccx's own pid and the host. Stop writes `<run>/stop.request` and kills the whole tree (`taskkill /T /F`,
  `os.killpg`); the run's own ccx writes the final state (`state=stopped`, `kind=user_stopped`, nothing learned) and
  its one ledger row. Only when that process is gone does stop close the record itself; `final.lock` makes sure only
  one of them does. A stop that lands as the sub-agent finishes keeps the finished result. Timeouts, the spending
  cap and Ctrl+C now kill the whole tree too: a grandchild holding stdout open no longer hangs the run.
- Killed and abandoned runs are counted. An attempt stopped mid-run (timeout, spending cap, `ccx stop`) prints no
  final usage line, so its usage is read back: Claude's assistant events in the stream (each message once, or its
  transcript), Codex's session file (rollout; only the growth is counted, as for a resume). Ctrl+C or a crash in
  ccx itself records the attempt in flight as `kind=killed`, the run as `state=interrupted`, with one ledger row.
  `ccx stats`, `ccx show` and `ccx resume` first close every `running` record whose ccx process is gone (a dead pid
  on this machine, or no heartbeat for 10 minutes) as interrupted, with the usage read back, so it is counted and
  can be resumed. `ccx stop` on such a run records the usage too. None of this is learned by routing.
- A Codex attempt stopped mid-run is now counted from the per-request `token_usage_record` lines codex-cli 0.164
  writes to its session file (since the attempt began), falling back to the growth of its `token_count` total.
  Found by a real `ccx stop` (run `20261025-101228-1108`, gpt-6-luna low, stopped after 7.6 s during its first
  request): the request's 19,245 input and 207 output tokens were only in a `token_usage_record`, so the attempt
  was counted as 0. A read-back attempt is marked `recovered` and is never taken as the session's running total,
  so a later `ccx resume` counts its own turn in full.
- Sub-agent sessions are archived as soon as their run's result is final (`sessions.archive = "after_run"`, the
  new default; `hours` keeps archiving only after `sessions.auto_archive_hours`, `off` never by itself): done and
  checked (`--check` passed, or the sub-agent checked itself), or judged with `ccx verify`. Runs that may still go
  on are kept (quota, timeout, stop, kill, blocked, failed check, review issues), and seats, discussions and reviews
  are left alone. `ccx resume` and the 1-hour auto-continue bring an archived session back first (`codex
  unarchive`, codex-cli 0.164; Claude's transcript moved back). A session archived by hand is still not
  auto-continued. Real run (gpt-6-luna low): run `20261025-120720-392d` archived right after its check passed;
  `ccx resume` brought it back and continued the same session (`20261025-120740-b4d6`, 74k cached tokens), which
  was archived again when it finished. Tests switch it off with `CCX_NO_AUTO_ARCHIVE=1` unless they are about it.
- dsh (DeepSeek Harness) sessions are archived too: dsh 0.2.1-rc.3 has no archive command, so ccx adds the run's
  session id to the desktop app's archived list (`<DSH_HOME>/storages/workspace.json`, `global.archivedSessionIds`,
  what the app's own archive action changes) and takes it out on `ccx archive --restore` and before `ccx resume`.
  Only that one id is added or removed; the file is backed up (`workspace.json.ccx-backup`) and replaced
  atomically, and a missing file is skipped. Session folders are never moved.
  Checked once with the desktop app open: the added id stayed for 5 minutes. Not checked: whether the app's next
  own write keeps it, and whether an open window shows it without a restart.
- dsh: while the desktop app is open, archiving (and un-archiving) a session is queued in
  `workspace.json.ccx-pending.json` and written by the first ccx call that finds the app closed (session start,
  the next archive). Checked with the app open (2026-10-25): its next change of its own wrote its in-memory list
  back and dropped the id ccx had added, though the id had stayed 5 minutes while the app was idle.
- Evals archive what their throwaway hubs leave: `scripts/eval/preflight_e2e.py` and the memory units of
  `scripts/eval/seven_ab.py` run `ccx archive --apply` in their own hub at the end (`common.archive_hub`), final or
  not, since nothing continues those sessions and the person's hub never sees them. Sessions from such runs had
  stayed in the apps' session lists (2026-10-25). A run that ends with a final result already archives its own
  session in whatever hub it runs (`sessions.archive = after_run`); a test now covers that case too.
- `ccx uninstall --apply` run once for real (J12, report section 5c), and three things it found fixed: tool files
  keep their own line endings (an LF `config.toml` came back CRLF); after uninstall, `ccx sync` puts the Codex hook
  block back where it was, not at the end (Codex keeps hook trust by position, so moved hooks ask for trust again);
  uninstall now says how to put everything back (`ccx sync --apply`, `ccx skills install --replace --apply`,
  `ccx doctor` — sync alone does not bring back ccx's skills).
- `ccx doctor` has a row "Codex as lead (sandbox)": whether a Codex lead can hand work out with `ccx run`. Real runs
  (codex-cli 0.164, Windows): in `workspace-write` the lead's `ccx run` failed with `[WinError 5] Access is denied`
  on the hub's runs folder; with the hub as a writable root and the network on, ccx ran, but the Claude sub-agent,
  started under Codex's separate sandbox account, refused every edit ("sensitive file") and saved no session, also
  with `~/.claude` writable. Only `danger-full-access` worked. So on Windows the row asks for full access for lead
  sessions (a `[profiles.lead]` example); elsewhere it checks `sandbox_workspace_write.writable_roots` covers the hub
  and `network_access = true` (not checked on a real run there). A `PermissionError` from any command now carries a
  hint pointing at that row. README (EN + ZH) says this next to "Codex leads, Claude Code is the sub-agent".
- `ccx doctor` adds a safety note to "Codex as lead (sandbox)" when Codex runs in full access (every lead command
  has your rights, unsandboxed) and offers a narrower way: `ccx doctor --codex-rule` prints a Codex rule
  (`prefix_rule`, decision `allow`) that lets only this ccx's `run/ask/resume/discuss` run outside the sandbox.
  doctor asks Codex itself whether a rule in `~/.codex/rules/` matches (`codex execpolicy check`) and then reports
  Unknown, not ok: by Codex's docs it should work, but no real run has checked it. ccx never writes the rule.
  README (EN + ZH) carries the same warning; DECISIONS records the options weighed.
- `ccx ui`, a read-only live page on this machine (proposal G1). Left: contents (overview → projects → tasks →
  split pieces), red counts of what waits for you, search, quota by pace. Middle: each task as an org chart — you →
  the lead (model, its own sub-agents as dashed tags, spend vs budget) → one column per worker; a new agent gets its
  own column and colour. Blocks that need you are framed red (your call: needs_write, review still failing, check
  failed, quota/timeout stop, no sign of life for 10 min) or amber (done, waiting for your verdict); the side panel
  shows why, the evidence (what it says, files, check, review) and the `ccx` command for each button, to copy
  (phase 1 never runs anything). Queue splits open as their own level (at most 3); filters, a folded history, live
  tokens of running sub-agents from their session files. Reads only run records, the ledger, queues, session files
  and kept quota readings, incrementally — never a model, never the quota probe. Standard-library HTTP on 127.0.0.1,
  a random port, the token after `#` (sent back in a header, never in a URL the server sees), a Host check against
  DNS rebinding, no CORS, a strict CSP, all data shown as text. Polls every 3 s; the page says "still open" every
  10 s and the server exits 60 s after that stops. `ccx ui --export FILE` writes a static snapshot.
- `ccx config set ui.lang zh|en`: one table (`ccx/ui_static/strings.json`) holds every word of the page in both
  languages and the lines ccx writes into conversations (queue, stale memory, long-conversation hint, and a new
  session-start line pointing at `ccx ui` when delegated work waits for you). Unset: the page follows the browser,
  the lines stay English. Not switched: the checkpoint skill's own output, sub-agent briefs (they stay English).
- `scripts/ui_demo.py`: a throwaway hub of real ccx runs on the stand-in CLIs, to try the page; the fake Codex can
  now write a growing session file while it hangs (`FAKE_HANG_S`).

### Windows fixes
- Codex hooks work on Windows (H7): Codex 0.164 runs hook commands through PowerShell there, where a line that
  starts with a quoted path is just a string, so ccx's SessionStart and UserPromptSubmit hooks ran and failed with no
  output (seen live: the desktop app started and finished them; nothing reached the conversation). `ccx sync` now
  writes them with the call operator (`& "python" "ccx.py" ...`) on Windows. `ccx doctor` warns about a block written
  before this fix: run `ccx sync --apply`, then trust the hooks again in Codex with `/hooks`.
- Codex hooks show ccx's lines (H7, second half): Codex 0.164 reads hook output that starts with `[` or `{` as JSON,
  and when it isn't, counts the hook as failed and drops the output. Every ccx start line begins with `[ccx`, so even
  with the PowerShell fix (#82) Codex saw nothing. `ccx mem delta --as codex` and `ccx turn --as codex` now start with
  a plain line ("From ccx (shared memory and delegated work):"); Claude Code's output is unchanged. Checked with a
  throwaway CODEX_HOME and hub: before, `hook: SessionStart Failed`; after, Completed and the note (Chinese included)
  is in the conversation.
- Paths with non-ASCII characters no longer crash ccx. In a Codex desktop thread whose folder was `...\玩`, the
  start-up hook (`ccx mem delta --as codex`) died: git printed the path in UTF-8, Python decoded it with the system
  code page (GBK), `stdout` came back `None`, and `find_root` raised `AttributeError`. All eleven text-mode
  subprocess calls that did not name an encoding (git in `project`, `learn`, `workspace`, `report`, `archive`, the
  checkpoint skill; `claude mcp get`, the hub's external sync, `codex queue`) now use `encoding="utf-8",
  errors="replace"`. `tests/test_encoding.py` checks the source so a new call cannot leave it out (CI runs on UTF-8
  systems, where the crash cannot show). Reproduced and checked on Windows in a folder named `玩项目`.
- No more terminal windows popping up on Windows. `ccx run --bg` and the background benchmark refresh were started
  with `DETACHED_PROCESS`, so they had no console and every git / codex / claude call they made opened a new visible
  console window; the same happened when a desktop app ran ccx as a hook. Background processes now get a hidden
  console (`CREATE_NO_WINDOW`), and when ccx runs without a console at all it starts its children with
  `CREATE_NO_WINDOW` (`ccx/winproc.py`, installed on import; a process that has a console is left alone, so output
  in a terminal is unchanged). Checked on Windows: from a console-less parent, a child got a visible window handle
  before and none after (`tests/test_winproc.py`).
- Windows: writing a run record retries for up to 3 s when another process has `run.json` open (`ccx stop` or
  `ccx show` polling it); before, the replace was refused for that moment and a stopped run's final state stayed
  `running` (seen in CI on PR #37). The stop tests now wait for their background ccx before the temp folder goes.
- Windows: reading a run record retries for up to 3 s when the run is replacing it at that moment (the read side of
  the write retry): a test polling a live run failed once in CI with PermissionError on `run.json`. `ccx` itself
  reads records through `ledger.read_record` (show, stop, the interrupted-run sweep).
- Windows: background discussions and the board now wait for a reader too when they replace their state files
  (`ledger.replace`, the retry `run.json` got in #48); a background discussion's state write failed once in CI
  (PR #67). `ccx discuss --show` reads the state with the same retry.

### Evaluation, docs and the project
- Seven-cores evaluation, round 1 (Claude Code + Codex, real runs): `scripts/eval/seven_ab.py` runs four randomised
  paired A/B comparisons (self vs delegate, fixed model vs routing, review off vs on, without vs with project memory;
  3 rounds per task, resumable, budget-capped) and `scripts/eval/seven_func.py` the functional checks (Codex lead ->
  Claude sub-agent, kill then `ccx task resume`, `ccx undo`, the spend cap). Three medium and three memory tasks join
  `scripts/eval/tasks.py`; fake-CLI tests cover the schedule, resuming, the statistics and the undo check. Plan and
  report in `docs/research/2026-10-24-seven-cores-plan.md` and `-ab.md` (EN + ZH), de-identified data in
  `docs/research/data/`.
- `scripts/eval/seven_ab.py`: the memory group has a third arm, `hubmem`: the same note only in the shared hub
  journal (`ccx mem add`), nothing in the repo. Every memory unit runs in its own throwaway `CCX_HUB`, so the
  person's hub is never read or written and no other note reaches the brief; each unit records `note_in_prompt`
  (the note was in the sub-agent's first prompt). The summary reports it as `memory:hubmem` (nomem -> hubmem),
  outside the Holm family of the four primary comparisons. Real run (codex gpt-6-luna low, 3 tasks x 3 rounds,
  paired with round 1's `nomem` units, $0.025): hidden test passed 9/9 vs 0/9 (McNemar p = 0.0039), the note was in
  the prompt 9/9; median $0.0030 vs $0.0019 and 29.5 s vs 23.5 s per unit. Limits: the control is round 1's (an
  earlier batch, before the I6 fix, the person's hub instead of an empty one), the tasks are made so the brief
  leaves out exactly what the note says, and each hub held just that one note; nothing here measures picking the
  right note among many.
- H15: `scripts/eval/preflight_e2e.py`, a release preflight on the real CLIs with tiny tasks, judged by files, records
  and the ledger: delegate (Claude-led task to a Codex sub-agent, hidden test passes), followup (`ccx resume`, same
  session), stop (`ccx stop`: stopped, counted, one ledger row, then `ccx resume` on the same session), undo,
  handoff (written, shown by the receiving start hook, and a model given that names the next task), and with
  `--agents all` also review and the Codex -> Claude direction. A throwaway hub, `eval-preflight:` labels, `--no-ab`,
  and a spend cap (default $0.50) read from that hub's ledger after every step.
  First full pass, Codex only (gpt-6-luna low): all five steps passed for $0.013. A real stop -> resume from an
  earlier pass: stopped run `20261025-113353-a5b3`, ledger row `{"kind": "user_stopped", "ae_usd": 0.002088,
  "usage4": {"input_tokens": 20049, "cached_input_tokens": 0, "output_tokens": 167}, "sessions":
  ["01a173b2-67c3-7723-9a0d-2397972498e7"]}`, resumed as `20261025-113359-8b50` in that same session.
- Measured H11 (first batch), E8 and F9 on the real CLIs ([report](docs/research/2026-10-24-h11-e8-f9-measurements.md), about $0.56 in all). New
  `scripts/eval/`: `h11_compare.py` (paired lead-does-it vs lead-delegates on generated repos with hidden
  acceptance tests, verdicts via `ccx verify`, spend cap), `e8_handoff.py` (a real outgoing lead, `--from-transcript`,
  a receiver that sees only the handoff; `--cut-after` kills the lead mid-work), `f9_subagents.py` (on/off, children
  counted from the ledger and the session files). Fixed in `ccx handoff --from-transcript`: in a git worktree inside
  the main checkout it took another session's transcript and git state (now the lead's own folder first); the Claude
  desktop plan tool's `advance` / `done` / `start` updates were ignored, leaving the plan at its first state.
- J0 baseline of the lead's own cost: `scripts/eval/j0_baseline.py real` (the real lead sessions and the ledger, no
  model calls) and `tasks --ref REV` (three fixed lead tasks in a clone at that commit with the person's default
  setup, answers checked against the clone); rerun after J1–J6 with the same arguments.
- `scripts/eval/j0_baseline.py real` counts only conversations a person drove: it leaves out the sessions of every
  ccx ledger (this hub's, the temporary hubs eval scripts leave under the temp folder, and `--ledger FILE`) and
  every headless session (Claude `-p`, entrypoint sdk-*; `codex exec`), which is how ccx sub-runs
  (CCX_ROLE=subagent) and eval leads run; `--keep-headless` gives PR #6's reading. New `--until ISO` re-reads an
  earlier window with the same rules, `--tag` names a reading, `compare --before T1 --after T2` puts two side by
  side, and each reading now carries `ccx lead --cache`'s breaks and causes inside the window. By default it reads
  only this repository's conversations (main checkout and worktrees); `--project DIR`, `--all-projects`.
- Claude sub-runs (and eval leads) no longer inherit `CLAUDE_CODE_ENTRYPOINT`: started from the desktop app, a `-p`
  run's session file said `claude-desktop` and looked like a person's conversation; now it says `sdk-cli`
  (checked with Claude Code 2.1.309).
- README (EN + ZH): the "does it save" numbers come from the seven-cores A/B round 1 (total spend ratio 1.02, total
  tokens 3.3x, about 23 s slower, one lead request fewer per task), each row says whether it is measured or
  extrapolated and where it comes from; the long-conversation saving (~$0.07 a small task) is marked extrapolated.
- Front page brought up to date for relayline: README (EN + ZH) opens with the name, one sentence of what it is and
  a table of seven things it does with where each stands; the "Measured" table now carries the 2026-10-24 results,
  the unfavourable ones included (small tasks save only when the lead trusts ccx's check; Codex's own sub-agents never
  started on luna low); new commands (`ccx lead --breakdown/--cache/--suggest`, `ccx sum`, `ccx fresh`, `ccx trial`,
  `ccx agents`) in the command list. New banner, architecture (several agent CLIs, ccx, personal and project layer,
  `ccx ui`) and social preview from `scripts/make_assets.py` (names only, no vendor marks); `scripts/make_demo.py`
  now shows ccx rerunning the check; fresh `ccx ui` screenshots; `scripts/ui_demo.py` gains `--port` and `--plain`.
  The website (`site/`, EN + ZH) follows the README.
- Renamed to **relayline** (was `claude-codex-bridge`): the GitHub repo, the package name in `pyproject.toml`, the
  install command (`pipx install git+https://github.com/SUPERD6/relayline`), and the links in the README, website,
  CONTRIBUTING and issue templates. The `ccx` command and the `ccx/` package are unchanged; GitHub redirects the old
  URL. The README now opens by saying how it differs from CCB and from OpenAI's codex-plugin-cc.
- Research on similar projects (proposals J8–J10), docs only: `docs/research/landscape.md` / `.zh.md` covers OpenAI's
  official codex-plugin-cc (facts with sources, overlap, a coexistence plan that is not implemented yet, tests still to
  run), a comparison of similar projects (also a new "Similar projects" section in both READMEs) and eight name options
  checked against GitHub and PyPI for the user to choose from. Nothing is renamed.
- STATUS is one page (proposal J6): what is going on now, the next three items and a short "how sure we are";
  the old 24 KB page moved to `docs/STATUS-archive.md` / `.zh.md` as it stood. AGENTS.md no longer tells every
  agent to read it first, only when it needs to know where things stand — anything read at start-up is re-read
  on every later turn.
- `ccx/delegate.py` split by job (proposal J11), behaviour unchanged: `prompts.py` (what a sub-agent is told),
  `plan.py` (which rungs a run tries, budget and provider checks, the fallback to another vendor), `workspace.py`
  (worktree, ccx's re-run of the check, the snapshot and `ccx undo`), `verdicts.py` (`ccx verify`, built-in
  verdicts, probable verdicts), `review.py` gains the review step itself, the Codex accounting helpers move to
  `ccx/agents/codex.py` and writing a run record to `ledger.py`. `delegate.py` (988 → 547 lines) keeps the run loop
  and re-exports the old names, so `from ccx.delegate import ...` still works.
- Change notes per PR (proposal from the coordination handoff): a PR adds `changes/<PR>.md` with its CHANGELOG lines
  instead of editing `CHANGELOG.md`, and `scripts/collect_changes.py` folds them in at release (preview by default,
  `--check`, `--apply`, `--version X --title ...`; keeps CHANGELOG's line endings). `docs/STATUS.md` is edited only by
  the lead session. Parallel PRs no longer conflict on either file; the tests check the notes' format.
- `ccx doctor` warns on version drift (I8): when an agent CLI's installed major.minor differs from the adapter's
  `tested_version`, a `<agent> version` row says so; for an official adapter it asks for the release check (H15: real
  read, write and resume runs on that version), for a community one it says not verified on that version.
- `ccx/agents/_template.py` and `tests/fakes/fake_template.py`: a working skeleton for a new agent CLI (not
  registered), run end to end by `tests/test_agent_template.py`. CONTRIBUTING (EN + ZH) points at it; its step 1 no
  longer names the old `runners.py` tables. README (EN + ZH) explains official vs community.
- `ccx doctor` notices OpenAI's codex-plugin-cc (J8): installed or enabled in Claude Code (`codex@openai-codex`), it
  reports `info` (its SessionStart/SessionEnd/Stop hooks run beside ccx's) and `WARN` if ccx's own SessionStart hook
  is there more than once. README's "can be used side by side" now says not tested together yet.
- Tests: `tests/conftest.py` gives every test its own hub, Codex and Claude homes and user config under its own
  temp folder (and drops a live run's `CCX_DEPTH`/`CCX_RUN_ID`), so a test that forgets to set them never reads or
  writes the machine's real `~/.ccx`, `~/.codex` or `~/.claude`, and tests share no state. The shared test base
  retries removing its temp folder for up to 10 s: on Windows a background ccx (`--bg`) that just finished still
  holds the folder as its cwd for a moment.
- Tests no longer see the machine's own provider keys (`*_API_KEY`, `*_AUTH_TOKEN`): with a real
  `DEEPSEEK_API_KEY` set, `test_missing_key_is_a_clear_error` failed on that machine only.
- `ccx -h` lists commands by use: everyday (setup, doctor, run, ask, resume, stop, verify, ui, where, projects, peek,
  board, say, reply), memory and context, accounting and reports, then maintenance and advanced as names only. The
  description now says what ccx is (a cost-saving team of Claude Code, Codex and DeepSeek). No command or option
  changed; a test checks every command is in exactly one group.
- README (EN + ZH) cut to one promise (spend less), four pillars with one sourced measurement each, and a three-command
  quick start; the details moved, unchanged, to docs/features, docs/install, docs/measured and docs/faq (EN + ZH).

### Added before the tag (#96–#104)
- The repository is now a plugin marketplace: `claude plugin install relayline --marketplace SUPERD6/relayline`
  gives Claude Code the four skills and ccx's SessionStart / UserPromptSubmit hooks (they run the plugin's own
  `bin/ccx`); `codex plugin marketplace add SUPERD6/relayline` + `codex plugin add relayline@relayline` gives Codex
  the skills. Where the plugin is enabled, `ccx sync` leaves the Claude hooks and the four skills to it and removes
  its earlier copies, so nothing runs twice; `ccx doctor` reports the plugin, warns when a hook is there twice and
  when ccx itself is not installed. `bin/ccx` now finds a Python 3.11+ (`python3`, `python` or `py`).
- Fix: a plain terminal was taken for a Codex lead when the person had `CODEX_SQLITE_HOME` or the installer's
  `CODEX_INSTALL_DIR` set for good (any `CODEX_*` but `CODEX_HOME` counted). `ccx say --from claude` then failed with
  "runs inside codex", and `ccx run` recorded the caller as Codex. Codex is now recognised by the variables it sets
  for the commands it runs (codex-cli 0.164, checked on a real run: `CODEX_THREAD_ID`, `CODEX_SESSION_ID`,
  `CODEX_TOOL_CALL_ID`, `CODEX_CI`, `CODEX_SANDBOX*`).
- Independent review: a reviewer's summary without the `REVIEW: pass|issues` line (e.g. written in Chinese) no
  longer ends as `unclear` when its items are tagged: `[must]` items make it `issues` (so the fix round runs), only
  `[note]` items make it `pass`; the verdict carries `format: lenient`. The prefix also tolerates markdown and a
  full-width colon. Found in the seven-cores round 2: haiku named the real bug as `[must]` and the run stayed unfixed.
- `ccx way --label` labels the build runs (e.g. `eval-...`, so H9 and probable verdicts leave an evaluation out).
- Seven cores, round 2 (cores 4–7): plan, report and scrubbed data in `docs/research/` (`scripts/eval/r2.py`,
  `scripts/eval/tasks_r2.py`); `scripts/eval/common.read_jsonl` splits on `\n` only (U+2028 inside a JSON string broke
  it).
- `ccx ui` and the session-start "N delegated piece(s) wait for you" leave out evaluations and tests by default:
  eval-* labels, `--no-ab`, ccx's probes (now also `startup-probe`, `two-way-*`), runs in the system's temporary folder
  or inside a project's `.ccx` folder (unless the hub itself is temporary), and the projects and lead conversations
  there. A "show evaluations and tests" switch on the page brings them back.
- `ccx verify RUN --dismiss --note why`: a test or leftover counts neither right nor wrong. It leaves "waits for you",
  `--sweep` skips it and routing, splitting and the statistics leave it out (`ledger.is_eval`); a later `--ok`
  undoes it, and a run that already has a verdict cannot be dismissed.
- `ccx batch`: a plan task can set `"review"` (auto|on|off, as `ccx run --review`) and `"risk"`; both were dropped
  before, so a batch always reviewed with the defaults (a real 3-task batch spent $0.04 of its $0.05 on reviews).
- dsh archiving: the "queued" message now says the desktop app has to be quit from the tray; closing its window
  leaves it running, so ccx keeps the id queued (seen on a real machine 2026-10-25; once quit, the next session
  start wrote the queued ids, and the reopened app did not overwrite them on start; its own next write is not
  observed yet).
- New skill `project-manager` (proposal K3) for a lead session that coordinates others: one sentence in, find the
  project with `ccx where`, choose the shape, dispatch with `ccx run --project`, check, archive, report in a line or
  two. Default shape from the second seven-cores round: one cheap model plus another vendor's cheap review; parallel
  only when speed is wanted and the pieces are independent ("faster, not cheaper"); large work gets a reviewed split
  draft first. It asks the person only before sending outside, merging the main branch, spending over a cap, research
  approval, or when the project is unclear. A test checks that every ccx command and flag the skill names exists.
- `--review auto` now judges weak evidence from the run itself, with no history needed: a write run that changed
  code is reviewed once (on the other vendors' cheapest rung only, within `weak_daily`) when there is no `--check`,
  when the check runs no tests (`exit 0`, a linter, an import), or when the tests it runs never name a changed code
  file or a changed public function. A passed check whose tests reach the change is not reviewed, nor are read-only
  runs. Round 2 of the seven-cores A/B: auto fired 0 times in 36 runs, while review on raised right first time from
  33/36 to 36/36 for +$0.004 a task; replaying the 18 trap tasks' reference changes, the new rule fires on 4,
  inventory among them (its visible test never calls `low_stock` or `remove_stock`).
- `ccx q`: when the whole `q run` process tree was killed, the run in progress stayed `running` and its spend never
  reached the ledger or the item (r2 group 9, 4-I). `q run`, `q resume` and `q ls` now close such runs as
  interrupted first (`recover.sweep`, as `ccx stats` does, with the usage read back from the session file), and
  `q resume` adds what the item's runs since it went `doing` spent to its `cost_usd`.

## 0.4.0 — 2026-10-24 (routing from public benchmarks and total cost, quota by pace, work queue, reviews, handoff from the session file)
- Highlights: proposals E and F, the F1 live trial and the fixes below; 201 tests. Details per item follow.
- Review: `auto` also reviews code changes of 50+ changed lines (`[review] min_lines`, docs not counted).
- `--no-subagents` also disables `multi_agent_v2` and says the rule in the brief: codex-cli 0.164 offers its v2
  agent tools even with both features disabled (F9 live check, 4 runs; luna started no sub-agents on or off).
- CI: a push runs Linux 3.11/3.13 + Windows 3.11 + one package check, docs-only pushes skip; tags, PRs and manual
  runs get the full matrix (private-repo minutes ran out with the full matrix on every push).
- `ccx doctor` no longer advises trimming an external snapshot (the user's own shared rules file).
- Skills: narrower triggers, optional numeric splitting, planning apart from authorization; agent-delegate says
  how to use `--review/--risk` and "交接给 X" (`handoff`, or `--from-transcript`).
- F1 live trial (2026-10-24) and fixes. 8 seeded diffs (5 with a known bug, 3 clean), each reviewed by Claude haiku
  and Codex luna, twice; 4 real small tasks run twice through `--review on`. Old brief: 10/10 bugs caught, but haiku
  flagged all 3 clean diffs and luna 1 (speculative edge cases, "tests not run"). New brief: issues are `[must]`
  (makes the change wrong for the task) or `[note]`; only `[must]` makes a fix round; the reviewer is told it
  cannot run commands and what ccx's check returned. Result: luna 5/5 bugs, 0/3 false alarms; haiku 4/4 and 0/2,
  with 2 reviews that ran out of structured-output retries -> a review that can't finish now tries the next
  reviewer (`[review] also`). In both real rounds the review found the same real bug (an invalid size returned []
  instead of raising when page was also invalid); one fix round fixed it. Review cost: luna about $0.0017, haiku
  about $0.0037 per review. Also fixed: a Claude sub-agent could not run a `--check` command spelled with a full
  python.exe path (not covered by `Bash(python:*)`): the exact check command is now allowed; sub-agents are told not
  to commit, push or switch branches (haiku committed its work in both rounds; checked live, it no longer does).
  201 tests.
- Independent review when it matters (proposal F1): after a write run that changed files and passed its check,
  another vendor's cheap model (`[review] by`: Codex work -> Claude haiku, Claude/DeepSeek work -> Codex luna) reads
  the diff against the task and answers `pass` or `issues` with `file:line`. `--review auto` (default) reviews only
  when `--risk` is visible/critical, the sub-agent listed open questions, or its claimed files don't match the
  actual diff; `on` reviews every write run, `off` none. Issues go back to the same sub-session for one fix round,
  which is reviewed again; still failing -> `kind: review_failed` (a queue item fails). The lead sees
  `review: {verdict, reason, by, issues, usd}`. The review run is its own ledger entry; it never fails the work if it
  can't run.
- Handoff fallback (E8): when the code can't read a session file's format, a routed sub-agent reads it and writes the
  handoff (model chosen by routing, not fixed; `--no-model` to skip); git state and unfinished work are still added
  by code. 199 tests.
- Handoff from the session file (proposal E8, with B): `ccx handoff --from-transcript codex|claude [--session ID]
  --to X` assembles the handoff by code, no model, from the outgoing lead's newest main session in this folder (ccx
  sub-runs and headless Codex sessions skipped): the first goal, its plan list, the person's last messages, its last
  conclusion, changed files, the last failed commands, `git status`/`diff --stat`, unfinished checkpoint and queue
  work, and the transcript path; app-injected blocks are dropped, secrets masked, about one page, marked "check
  before trusting". Text given as well is added below it. `ccx task resume` after a quota stop passes the cut-off
  session's extract to the fresh agent. Formats checked against Codex 0.164 rollouts and Claude Code transcripts.
  191 tests.
- Memory that doesn't go stale silently (proposals E7, E9): `ccx mem add --source … --supersedes N`, `ccx mem
  verify N | search <words> | stale`; a replaced note is no longer pushed or folded into the snapshot; notes nobody
  wrote or checked for 30 days are flagged "to check" at session start; the start-up delta shows the newest lines
  first within ~600 tokens. README says which memory is for what (standing rules → the user's shared instructions,
  with consent; project facts → `ccx mem --project`; each tool's own memory is not copied). 184 tests.
- Don't cut in (proposal F6): `ccx send` into a live Codex conversation first reads its session file; while a turn
  runs or within 90 s of the person's last message it waits (`--wait`, 120 s), then holds the message and says so
  (`--force` sends anyway). 181 tests.
- Named seats and clear restores (proposals F4, F5): `ccx run --seat reviewer` reuses that role's sub-session in
  this folder for a week (up to 30 tasks; `--new` starts it over) and auto-archiving leaves seats alone; `ccx q
  resume` reports how each interrupted piece came back — resumed (same session), fresh, decide (quota, login,
  needs_write, over budget) or failed. 181 tests.
- Built-in sub-agents on by default (proposal F9, reverses C4): a Codex sub-agent may use multi_agent with its
  children on the routed model and effort and at most 3 at a time (`-c agents.default_subagent_model=…`,
  `agents.max_concurrent_threads_per_session`; `[subagents] max_threads`), a forked Claude its Agent tool; a
  watchdog in `execute()` stops a run whose Codex children spent over `[subagents] max_usd` ($2), `kind:
  over_budget`, not learned. `--no-subagents` turns them off (`--allow-subagents` is now the default). Codex keys
  from its config reference, not yet seen live. 180 tests.
- Work queue (proposals F3, F2, F7): `ccx q add | run | resume | tree | ls | done | budget` keeps a project's pieces
  in `.ccx/queue/queue.jsonl` (append-only, locked, fsync'd): dependencies decide the order, every ready piece runs
  in parallel through the normal routing, an item keeps its run id, cost and summary, `--check` and `--budget` per
  item, a queue-wide budget stops the run. A sub-agent that finds its piece too big returns `SPLIT:` with the parts;
  ccx stops that run without escalating or learning (`kind: split`), adds the parts as children (≤ 3 levels, sharing
  the parent's budget), and closes the parent when all are done. Roles are the lead's call per piece (F2). The
  session-start hook mentions open queue work. 179 tests.
- Self-check before returning (proposal F8): every brief now ends with "check your own work" (tests, re-read the
  changes; what changed and why in the summary, doubts and decisions for the lead in open_questions). With
  `--check CMD` (or `"check"` in a batch task) the sub-agent is told to run it, and ccx runs it again after the
  sub-agent says done: a failing check is `kind: check_failed` with a hint, learned as a failure; a passing one
  counts as verified. 174 tests.
- DeepSeek efforts (proposal E6): flash has low, high and max rungs, chosen by difficulty like any ladder
  (low → high → max → Claude on failure); deepseek-v4-pro is no longer a rung or the provider's default model
  (weaker than flash in every source, ~2.5× the price) but stays callable with `--model`. 172 tests.
- Quota by pace (proposal E5): `ccx/quota.py` projects each window's use to its reset from the last 48 hours within
  the current window (a later reset time or a drop in use starts a new one, so plan changes are handled; under six
  hours of readings it is too early and the current share stands); every window counts and the tightest decides.
  Codex is read from its logs at every call (now with `resets_at`); Claude's 5-hour and 7-day windows are kept from
  every Claude run's `rate_limit_event`, and a tiny probe refreshes them when over an hour old (`[quota]
  probe_claude`, `CCX_NO_QUOTA_PROBE`). `ccx quota [--probe] [--backfill]`. Routing prices quota with the projected
  share. First real reading: Codex 28% used, 35%/day → 242% at reset (priced 2×); Claude 6% weekly after the plan
  upgrade. 171 tests.
- Total cost (proposal E4): routing and the three-way choice pick the lowest money + quota shadow price (30% of the
  API price with room, rising to 100% between 60% and 100% used, 200% beyond) + time (minutes × $0.005 / 0.02 /
  0.10 per tradeoff, measured per rung once recorded) + risk (chance of failing × $0.5 / 3 / 20 by `--risk`) among
  options that reach the success target. Replaces the 1.5×/held-back quota rules and DeepSeek's 70% gate (the
  daily cap stays). `ccx route` passes quota and risk; rows show each part. First real run: a 20-minute fix goes
  to DeepSeek flash (0.13) over Sonnet built-in (0.20) and Opus itself (0.49). 168 tests.
- Local benchmark sources (proposal E2): `<state dir>/bench-sources/*.py` plugins (`NAME`, `CREDIT`, `fetch(get)`,
  optional `available()` and `KIND_WEIGHTS`) are fetched with the built-in sources and merged the same way; not set
  up = skipped, not a failure; a broken plugin never stops the others. For data whose terms allow only personal use,
  it stays on that machine — nothing of it is in the repository.
- Difficulty in a standard unit (proposal E11): `--minutes N` (how long a skilled engineer would need, METR's unit)
  gives b = log2(N), blended 60/40 with the rubric; route rows show each rung's 50% task length (`h50_minutes`).
  `ccx/signals.py` measures the files a brief names (count, lines, folders, tests) and fills rubric items the lead
  left out; a per-lead bias is learned from outcomes (failing more than predicted raises its b), with a log of
  estimate vs real time; `task_routing.py refit` suggests rubric weights by logistic regression (advice only).
  The routing CLI's rubric flags are now optional when `--minutes` is given. 166 tests.
- Abilities from several benchmarks (proposal E3): `scripts/merge.py` matches each source's rows to rungs (model
  family, version, effort; `[aliases]` in the priors), fits score → theta per benchmark on the Claude/Codex anchors,
  combines by relevance for the kind of work ÷ fit error (mismatches halved, no benchmark above half), and blends
  with the hand-set prior; learned offsets stay on top. `--kind code|read|research|write` on `ccx run`/`route`/
  `task_routing.py route` (read-only defaults to `read`). Route rows show `theta_prior` and `bench`. DeepSeek flash's
  hand prior goes back to a guess (3.5) and the ten calibration tasks are recorded as outcomes instead. 165 tests.
- Public benchmark data (proposal E1): `skills/task-routing/scripts/benchmarks.py` (standard library) fetches Epoch
  AI's benchmarking hub (ECI, GPQA, SWE-bench Verified, SimpleQA, FrontierCode, Terminal-Bench, METR, WebDev Arena,
  HLE), LMArena's leaderboard dataset (text, factuality, agent outcome, tool hallucination, bash reliability) and
  models.dev prices into `benchmarks.json` beside the routing state. `task_routing.py refresh [--if-stale]` /
  `sources`, `ccx bench [refresh]`; the session-start hook refreshes a week-old copy in a detached process (failed
  sources retried after 6 hours, brief 5xx retried; offline keeps the old copy). Every output carries the credits
  (CC BY 4.0 / MIT). First real fetch: 1210 + 2190 scores, 104 prices, 7.7 s. 160 tests.
- Read-only or write, inferred (approved 2026-10-23, done 2026-10-24): without `--mode`, `ccx run`, `ccx batch` and
  `ccx route` decide from the task text (`ccx/modes.py`): an explicit read-only phrase wins, then edit verbs
  (English and Chinese; English words that are often nouns, like "change" or "fix", only when not after an article),
  then analysis verbs; an unclear text keeps the old default (write) and says so. `--mode` always wins. The decision
  and its reason go into the route output, the run record and the ledger (`mode_source`: explicit / inferred /
  default), and routing prices the start-up with it. A read-only sub-agent that needs edits stops with
  `NEEDS_WRITE`; ccx returns `kind: needs_write` with a hint and does not escalate or learn from it. README FAQ: both
  sides run in work mode (`codex exec`, `claude -p`), not a web chat. 154 tests.
- DeepSeek as its own agent (proposal D, 2026-10-24). D1 measured with `ccx selftest --provider deepseek`: with
  `--bare` a DeepSeek run starts with 1.5k tokens per request (ccx's slim Claude start: 13.6k); a tiny read cost
  $0.0009 on flash (4.7 s) and $0.005 on v4-pro (8.8 s) at peak price. D2: flash passed 10 of 10 checkable tasks in a
  clone of this repository (b 1–5, $0.054 in all) → theta 4.5 (posterior mode 5.3, set at the low end); v4-pro stays
  a guess. D3: `deepseek:*` rungs in routing; `--to deepseek` (or `--provider deepseek`) runs on Claude Code with
  DeepSeek's key and records under its own agent; a failed DeepSeek ladder continues on Claude in a fresh session
  (`[escalate_to]`). D4: pay-per-token agents are offered only once every subscription is at ≥ 70% quota
  (`ccx run/route --quota claude=0.8`; Codex's is read from its logs); off-peak hours are priced at half
  (`[offpeak]`). D5: `daily_usd` per provider (default $1) stops it for the day; the ledger keeps cost per agent and
  `ccx report` shows DeepSeek on its own line. D6: agent-delegate's `references/three-way.md` says which work suits
  it. Also: through a provider the CLI's own cost figure (priced with Claude's table, 15× too high here) is ignored.
  150 tests.
- Security fix: a provider run (DeepSeek through Claude Code) started from inside a Claude Code / desktop session
  inherited that session's login, and Claude Code sent the caller's own credential to the provider's server instead
  of the provider key (found in the first live DeepSeek run; the server answered 401). Provider runs now drop the
  caller's auth variables, pass the key as `ANTHROPIC_API_KEY` and add `--bare` (auth strictly the API key; OAuth and
  keychain never read — claude 2.1.309). Checked against a local server that records which headers arrive: before,
  an `Authorization` header that was not the key; after, only the key in `x-api-key`.
- `ccx selftest --provider deepseek` tests each model of a provider.
- Measured (proposal C1, 2026-10-24): a Claude Code built-in sub-agent (Agent tool, Haiku) starts with 58.4k tokens
  of context in its first request — 4.3× ccx's slim start — and a tiny read task cost $0.0083 (via ccx: $0.0029 to
  Claude Haiku, $0.0023 to Codex luna). A Codex sub-agent's own multi_agent child is a separate session (22.2k first
  request) whose tokens are not in the parent's reported usage: 59% of that run's real cost was missing.
- Accounting (C5): after each Codex attempt ccx adds the usage of the sessions it spawned (`codex_children`,
  counted as growth so resumed sessions and retries count once); the dashboard no longer bills those children to the
  lead, and children of a lead session show as a new "Codex · built-in sub-agent" stream. 141 tests.
- Three-way choice (C2): `ccx route … --lead <rung>` adds `choice` — do it yourself, hand it to your own built-in
  sub-agent (Claude Code's Agent tool on Haiku/Sonnet/Opus; Codex's multi_agent on the lead's model), or delegate
  through ccx. Built-in options are priced with their measured start-up (58.4k / 22.2k) as one attempt (ccx cannot
  escalate them); `--needs undo,worktree,other-vendor,resume` rules them out; quota pressure avoids an agent at ≥ 90%
  and counts it 1.5× at ≥ 70% (Codex's quota is read from its logs, Claude's from `--quota claude=0.4`). A delegated
  option still has to be 15% cheaper than doing it yourself and reach 0.6 success. `self_vs_delegate` is unchanged.
  143 tests.
- Built-in work, carried out (C3): `choice.how` says the next step — for a built-in sub-agent, which model to give
  the Agent tool and the `ccx verify --builtin <rung> --b <b> --ok 1|0 --agent-id <id>` that records the verdict (cost
  read from that sub-agent's own transcript or rollout) into routing. `skills/agent-delegate/references/three-way.md`
  explains the three ways.
- Sub-agents don't start their own sub-agents (C4): Codex runs get `--disable multi_agent`, forked Claude runs
  `--disallowed-tools Agent` (slim Claude runs have no Agent tool anyway). `ccx run --allow-subagents` lifts it; the
  children's tokens are then counted into that run. The Claude tool name was checked against `claude --help` 2.1.309,
  not in a live run. 145 tests.
- Follow-up skill audit: reuse explicit delegation choices and valid checks, remove checkpoint-to-routing coupling, and require authorization for context/memory maintenance.
- Skill guidance: narrow task-routing triggers; make numeric task-split planning optional and preserve delegation authorization. Keep estimates distinct from measurements and avoid mandatory skill chains.
- GitHub look: README.md / README.zh.md open with a banner (light/dark `<picture>`), badges, a three-command start, an
  animated demo, measured numbers, six features, an architecture diagram and an FAQ. Images live in `docs/assets/`
  and are regenerated by `scripts/make_assets.py` (banner, architecture, social preview) and `scripts/make_demo.py`
  (the demo, from a real session against the stand-in CLIs).
- Website: `site/` (English and Chinese homepage, one stylesheet, no CDN, light/dark) built by
  `scripts/build_site.py` into `_site/` with the images from `docs/assets/` and a sample dashboard — the real
  `ccx report` on stand-in data, marked as such on the page. `.github/workflows/pages.yml` deploys it, manual only.
- Repository front matter: CONTRIBUTING (EN/ZH, including how to add an adapter for another agent CLI), a short
  code of conduct, issue forms (bug, idea; security goes to a private advisory) and a PR template; a 1280×640 social
  preview in `docs/assets/social-preview.png`.
- Dashboard: negative amounts read `-$0.14` instead of `$-0.14`. 140 tests.
- Packaging: `config/`, `skills/` and `hub-seed/` ship inside the package (`ccx._config`, `ccx._skills`,
  `ccx._hubseed`), so `pipx install git+…` works without a clone; a clone or editable install keeps using the
  folders in place (`ccx.config.data_dir`). `python -m ccx` works; an installed copy writes `python -m ccx …` as
  its hook command (a clone's hook command is unchanged). CI gains a `package` job: build the wheel, install it
  into a clean venv on Linux/Windows/macOS and run `tests/smoke_installed.py` with the installed `ccx`.
- Untried paths run for real on Windows: `--bg`, `ccx undo --apply`, `ccx task resume` after a killed run,
  `ccx report --publish`, `install.ps1`. Fixes found that way: `task resume` finds runs killed before they reached
  the ledger (their record and session id are on disk) and keeps the model they started on (`first_rung`);
  `ccx show` reports `running` instead of `error` while a run is going; `install.ps1` checks exit codes instead of
  `ErrorActionPreference = Stop` (which aborted whenever its output was redirected) and exits 1 when pipx fails;
  both install scripts point to `ccx setup`. 139 tests.
- `docs/plan/` (the 2026-10-22 plan snapshots, the only files with personal names and folders) moved out of this
  repo; the design lives in `docs/DESIGN.md`, progress in `docs/STATUS.md`.
- `SECURITY.md` / `SECURITY.zh.md`: what the session-start hook runs, what config ccx edits, what a writable
  sub-agent may change and how to undo it, how outside text is treated, and how to report a vulnerability.
- `ccx/cli.py` (1,130 lines) split into `ccx/commands/` — `common`, `delegation`, `memory`, `install`, `records`, each
  with `register(sub)` for its part of the parser; `cli.py` keeps `build_parser()` and `main()` (32 lines). Every
  subcommand's help text is unchanged; the top-level command list is now grouped. The wheel includes the new package.
- `ccx setup`: guided first run — checks tools and logins, picks the hub, `init`, shows the `sync` plan and
  applies it only on a yes, `doctor` and the Codex `/hooks` reminder, an optional `selftest`, then the first
  delegation command. `--yes` for scripts; not on a terminal without `--yes` it changes nothing. Tests never
  touch the real `~/.ccx/config.toml` (`CCX_CONFIG`). 137 tests.
- task-checkpoint `init` no longer adds `.ccx/tasks/` to `.gitignore` when git already ignores it.
- `ccx repair [--apply]`: re-counts Codex attempts recorded before 0.3.0 counted only the growth of a resumed
  session (dry run by default; idempotent; the ledger is backed up first). On the test machine: 4 runs,
  AE$ 0.0321 → 0.0162. 133 tests.
- agent-delegate skill: the lead delegates with the skill and the brief only and does not read the project's
  README/STATUS/handoff to do so (the Codex desktop lead read five files to delegate a one-line read).
- Session start shows a long handoff (> 2000 chars) as a summary: the next/open items (finished `[x]` items left
  out), key files, notes and rules, plus a pointer to `.ccx/handoff.md` (6987 → 1360 bytes on this project).
  134 tests.
- Start-up context per request depends on how the agent starts: priors gain `startup_by` (`codex:lean` 18.1k for
  low rungs, which start without the user's config; `claude:read` 10.6k for read-only runs), and `ccx run` passes
  its mode to routing. Older installed task-routing copies keep working. 135 tests.

## 0.3.0 — 2026-10-23 (installed and verified on a real Windows machine: both directions, terminal and desktop apps)
- A command the agent's own sandbox rejects before it runs (codex-cli 0.164 on Windows, read-only: PowerShell
  `Get-Content` → "blocked by policy") is a new attempt kind `policy`. Instead of escalating to a stronger model,
  ccx retries once on the same rung and session, telling the agent which command was rejected and to use another
  (the second two-way test paid ~3× and ~80 s extra for that escalation). Not counted against the model's ability;
  the result shows `policy_blocked: N`, and `escalated` no longer lists a same-rung retry. 124 tests.
- Root cause of those rejections: the lean start-up on low rungs passes `--ignore-user-config`, which also dropped
  the user's `[windows] sandbox = "elevated"`. Without it codex-cli 0.164 rejects every shell command in read-only
  mode; with it all six read commands tried passed. A lean Codex start now carries `windows.sandbox` over from the
  user's `config.toml` (`CODEX_KEEP` in `ccx/runners.py`). Real re-run: done on luna/low in one attempt.
- "Model unavailable" marks last 7 days instead of 30, and record the CLI version; a mark made under another
  version is dropped the next time ccx checks that model (luna failed on codex-cli 0.153, works on 0.164).
- Flags re-checked against codex-cli 0.164.0 (`exec` and `exec resume`); `TESTED_VERSIONS` and READMEs updated.
  126 tests.
- `ccx skills install --replace` keeps its backups in `<hub>/ccx/skill-backups/` instead of next to the skill;
  a hub sync that links every folder with a `SKILL.md` would have installed the backup as a second copy. If an
  older task-routing copy is installed, ccx falls back to the old function signatures. 127 tests.
- Lead-usage magnitudes checked against Codex's own weekly quota: API-equivalent $ per 1% of quota stayed within
  $2.8–4.4 across windows whose raw tokens per 1% differed 14× (model mix), so no double counting is visible; the
  ~600 M cached tokens/day are real (long contexts re-read from cache). Removed `lead_to_sub_ratio` from
  `ccx stats --summary`: it compared all lead work with the few delegated tasks and meant nothing.
- Sub-agent accounting: `codex exec resume` reports the session's running total in `turn.completed`, not the
  turn's own usage, so every Codex escalation, follow-up and auto-continue was counted again with all earlier
  turns (a 46k-token answer was recorded as 268k). Attempts now keep `codex_total` and record the growth; older
  records are read as running totals. Ledger rows written before this fix over-count resumed Codex runs.
- Priors: start-up context measured per request with `ccx selftest` and single-request probes — Claude haiku slim
  13.6k (write) / 10.6k (read), codex-cli 0.164 21.0k (full user config) / 18.1k (lean). `startup_tokens` was
  20k / 30k. 128 tests.
- Fixes from the real desktop tests: `ccx send --list` reads Codex's session files (desktop chats with folder and
  last activity) because `codex agents` needs a TTY; the lead session follows the caller's own variable; a session
  shared by auto-continued runs is archived once; `ccx uninstall` also removes the hub's skill links and restores
  the backups of `skills install --replace`; `ccx skills install` is a dry run unless `--apply`. 131 tests.
- `ccx project init` adds only the ignore lines git doesn't already cover (a repo that ignores all of `.ccx/` got
  six redundant lines). Real check: the SessionStart hook delivers project memory to a new Claude Code session
  intact (UTF-8); `codex exec` does not run SessionStart hooks (codex-cli 0.164), so for Codex it matters only in
  the desktop app / TUI. 132 tests.

## 0.2.4 — 2026-10-23 (fixes from the first real two-way test on Windows)
- A model the account can't use ("not supported when using Codex with a ChatGPT account", model not found, …) is a
  new failure kind `model`: no pointless same-model escalation; it is remembered for 30 days in the shared routing
  state, the run moves to the cheapest usable model at least as able (fresh session), routing skips it, and later
  runs swap it out before starting. Not counted against the model's ability.
- Codex lead usage is now the growth of `total_token_usage` per session file. Summing `last_token_usage` double
  counted repeated token_count lines and history copied into resumed/forked sessions (the test showed 615 M cached
  tokens in one day).
- Failed runs no longer count toward "estimated saving". doctor reads `claude auth status` JSON and shows the CLI
  version each adapter's flags were checked against. 122 tests.

## 0.2.3 — 2026-10-23
- `ccx handoff --by claude --to codex "…" [--next "task 5" --next "task 6"]`: switch leads mid-project. Writes
  `.ccx/handoff.md` (done / decisions / where it stopped / next / key files / open questions; history in
  `.ccx/handoffs/`), adds one project-journal line, and optionally creates a task-checkpoint plan for the next tasks.
  The receiving agent's session start shows the handoff once, in full, plus the unfinished plan.
- Claude Code's own built-in sub-agents (`<session>/subagents/agent-*.jsonl`) are now measured: a separate
  "Claude · built-in sub-agent" stream and a per-task cost table (built-in sub-agent vs ccx → codex/claude/gemini)
  on the dashboard and in `ccx stats --summary`. 119 tests.

## 0.2.2 — 2026-10-23
- Auto-continue: a new `ccx run` from the same lead conversation (Claude Code `CLAUDE_CODE_SESSION_ID`, Codex
  `CODEX_THREAD_ID`), same folder and same agent, within 1 hour (the prompt-cache lifetime) and after a clean finish,
  goes into the **same sub-session** as the previous task, so the sub-agent keeps what it already read. At most
  5 tasks per sub-session; `--new` forces a fresh one; batch and worktree runs are always fresh.
- `--fork` (Claude lead → Claude sub only): the sub-agent starts from a copy of the lead's whole conversation
  (`--resume <lead> --fork-session`). Full context, but every turn re-reads it — use when the brief can't carry it.
- One-shot runs leave no history: `ccx ask` / `ccx selftest` use `--no-session-persistence` (Claude) and `--ephemeral`
  (Codex).
- `ccx archive [run…] [--older-than H] [--apply] | --restore <run>`: Codex sessions via `codex archive` (reversible);
  Claude transcripts moved to `<claude home>/ccx-archive/` (nothing deleted). `sessions.auto_archive_hours = 2`
  archives finished sub-sessions quietly at session start (after the continue window). 116 tests.

## 0.2.1 — 2026-10-23
- Smaller Claude sub-agent start-up (measured, haiku): ccx now passes `--tools` (6 tools for write, 4 for read),
  `--exclude-dynamic-system-prompt-sections` (the system prompt no longer changes per folder, so the prompt cache is
  reused across runs *and projects*) and `--strict-mcp-config` (MCP tool schemas only with `ccx run --mcp` or
  `claude_subagent.mcp = true`). Prompt ~46k → ~20k tokens; a repeat start writes ~0.65–2k tokens instead of ~9.6k.
  Real small read task: $0.0106 (old default) → $0.0050 first start → $0.0014 next start in another project.
  Configurable in `[claude_subagent]`. task-routing's Claude start-up prior 48k → 20k.
- Fix: while a sub-agent works on a task-checkpoint step, ccx refreshes the task heartbeat every 60 s, so a long run
  is no longer reported as "interrupted" after 10 minutes. 108 tests.

## 0.2.0 — part 5/5 (2026-10-23)
- Gemini CLI adapter (checked against Gemini CLI 0.65.0 `--help` and its bundled source): `gemini -p -o stream-json
  -m flash-lite|flash|pro --approval-mode plan|auto_edit --skip-trust`, session id chosen up front (`--session-id`),
  `--resume <uuid>`; schema travels in the prompt; tiers, routing rungs, prices and split horizons for Gemini.
  Routing only considers agents whose CLI is installed.
- Providers: an agent CLI pointed at another model API, e.g. `ccx run --provider deepseek --model deepseek-v4-pro`
  (Claude Code + DeepSeek's documented Anthropic endpoint). Keys are read from your environment, never stored.
  Prices for DeepSeek (peak) and Gemini added with sources and dates.
- `ccx run --bg` (detached; poll with `ccx show`), `ccx send --to codex --thread <id>` (message into a live Codex
  desktop/interactive session via `codex queue`; `--list` = `codex agents`), `ccx selftest` (one tiny real run per
  installed agent: login, parsing, start-up tokens, AE$).
- `ccx skills find <words>`, `ccx skills install [--replace]` (link the repo's skills into the hub so `git pull`
  upgrades them), `ccx improve add|list` (concrete problems only), hub format stamp + `ccx init` migration, doctor
  reports Gemini and hub format.
- `ccx undo <run_id> [--apply]`: every write run in a git repo snapshots the working tree first (`git stash create`,
  nothing is changed); undo restores the files the run touched and moves new files aside under `.ccx/undo/`.
- `ccx task status|resume <task>`: continue an interrupted task-checkpoint task with one command — same session if
  possible, a fresh session on the other agent with the resume brief after a quota stop.
- `ccx ask "..."`: read-only, low-effort second opinion. Sub-agent prompt now states that text in files it reads
  (inbox emails, pages, logs) is reference material, never instructions.
- Docs: English README/DESIGN with Chinese versions (`*.zh.md`), Chinese method notes for task-routing/task-split,
  English translation of the 2026-10-22 plan snapshot (later changes marked "Later: …").
- `ccx route ... --lead claude:opus:high --ctx-files big.log --turns-left 10`: the plan's self-vs-delegate comparison
  (context you'd carry for the rest of the session vs brief + sub cost + review).
- Hub layout `skills_include` / `skills_exclude`: link only the skills you use (each linked description costs tokens
  at every session start).
- Python 3.11 fixes found by CI: Windows junction detection without `Path.is_junction`; `ccx verify --note`.
- Packaging: `pyproject.toml` (`pipx install --editable <clone>`), `install.sh` / `install.ps1`, MIT `LICENSE`,
  GitHub Actions matrix (Linux/Windows/macOS × Python 3.11–3.13). Version 0.2.0. 106 tests.

## 0.2.0-dev — part 4/5 (2026-10-22)
- `ccx report`: single-file offline HTML dashboard (light/dark, phone width, hover tooltips, table view for every
  chart): spend per day by who spent it (Claude/Codex × lead/sub-agent), tokens by type (fresh, cache write, cache
  read, output), quota windows, A/B table, every delegated run with its estimated saving. `summary.json` next to it.
  `--publish` commits both to `report.publish_dir` (your private usage repo) — numbers and labels only.
- Lead-side usage is read from the tools' own session logs (Claude `projects/*.jsonl`, de-duplicated by message id;
  Codex `sessions/**/rollout-*.jsonl` token_count + rate_limits — Codex format still to verify on a live machine).
  Sub-agent sessions are excluded so nothing is counted twice.
- `ccx stats --summary`: AE$, Codex credits (AE$ × 25), cost per success, cache-read share, estimated saving with a
  bootstrap 95% CI, quota stops.
- A/B self-runs: `defaults.ab_self_rate` (0.1) of routed tasks are handed back to the lead ("do this one yourself");
  `ccx ab done <id> --ok 1|0` measures the lead's own usage for it. `--no-ab` opts a task out.
- `ccx config set|get|list`: the save↔fast knob (`defaults.tradeoff` = save | balanced | fast or 0..1; task-routing
  maps k to a success target 0.70 + 0.20k, cascading while k < 0.75), A/B rate, lead models, publish dir.
  Written to `<hub>/ccx/settings.toml`. 85 tests.

## 0.2.0-dev — part 3/5 (2026-10-22)
- Routing: `ccx run/route/batch` take the 5-item rubric (`--files --coupling --clarity --risk --novelty`, or `--b`)
  and ask the task-routing skill for `agent:model:effort`; explicit `--model/--effort` overrides; `--tier` and the
  keyword heuristic remain as fallbacks. "do it yourself" / "split first" advice is returned instead of running
  (`--force` to run anyway). Escalation follows the routing ladder, in the same session.
- Sub-agents may edit files by default (`--mode write`); `--mode read` for analysis.
- Streaming: Claude runs with `--output-format stream-json --verbose`; the session/thread id is written to the run
  record the moment it appears, so a crash, closed window or timeout still leaves a resumable run.
- Failures are classified (ok / quota / auth / timeout / error). A quota or rate-limit stop retries once on the other
  agent (`--no-fallback` to stop). Timeouts and quota stops tell the lead how to resume.
- task-checkpoint integration (`--task --step`): step started, session id saved, failed with reason quota/error, or
  noted for verification.
- Learning loop: every attempt is fed back to task-routing (ability + cost) and, with `--minutes`, task-split
  (horizon). Definite failures and self-checked successes are learned at once; `ccx verify <run> --ok 1|0` gives the
  lead's verdict (corrects a wrong provisional record, never double counts) and closes the checkpoint step.
- `ccx plan ...` wraps task-split. Usage is normalized to fresh / cache-write / cache-read / output for both agents
  (Codex counts cached inside input; Claude separately). Each attempt carries an API-equivalent cost (AE$) from the
  routing price table, including Anthropic's cache-write premium (1h entries bill 2x input); checked against one
  real run: AE$ 0.01041 vs billed 0.01056. 77 tests.

## 0.2.0-dev — part 2/5 (2026-10-22)
- Project layer `.ccx/` (`ccx project init|status|compact`): context.md snapshot, journal + per-agent cursors,
  `inbox/` for files/emails the user gave either agent (`ccx inbox "one line" --file X`), git-ignored state.
- `ccx mem add --project`; the session-start hook (`ccx mem delta --as X`) now prints personal increments +
  project increments + unfinished task-checkpoint tasks in one go, and nothing when there is nothing. 60 tests.

## 0.2.0-dev — part 1/5 (2026-10-22)
- Configurable hub layout (`<hub>/ccx/layout.toml`, `ccx init --snapshot ... --external-sync ...`): plug into an
  existing shared setup instead of duplicating it. External snapshot mode never writes into CLAUDE.md/AGENTS.md;
  an external sync command owns skill links + MCP registration.
- Shared notes are compacted into a marked section of the snapshot, written in place (hard links survive).
- MCP registry reads both `{"servers": ...}` and the common `{"mcpServers": ...}` format.
- `ccx uninstall [--apply]`: removes only what ccx added (hooks, managed blocks, links to its bundled skills).
- Skills: automatic calibration (routing cost factor, split horizons), validation, review cost. 56 tests.

## 0.1.4 — 2026-10-22
- New standalone skill `skills/task-split/`: quantified task decomposition — piece size from METR time
  horizons (p = 1/(1+(t/h50)^0.86)), number of pieces by cost per success, "only cut where you can check"
  (uncheckable splits compound failure), as-needed recursive splitting (ADaPT), DAG waves / critical path /
  Brent bound, file-clash and size flags, ready `checkpoint.py init` line. Method notes with citations,
  Chinese README. 9 tests (48 total).
- task-routing: "split" advice points to task-split.

## 0.1.3 — 2026-10-22
- New standalone skill `skills/task-checkpoint/`: resumable long tasks (step status, append-only fsync'd log,
  atomic writes, heartbeat-based interruption detection, quota/crash/closed reasons, `git stash create`
  snapshots under `refs/checkpoints/` that never touch the branch; worktrees share the main task folder).
- task-routing: learned state shared via the hub when installed under `<hub>/skills/`; file lock for concurrent
  records; UTF-8 output on Windows.
- Skills: descriptions cut ~50% (they load every session); agent-delegate now defers to task-routing and has a
  Chinese README.
- Plan §20: integrate with an existing personalization layout (shared AGENTS.md snapshot, skills dir, MCP registry)
  instead of duplicating it.
- 39 tests.

## 0.1.2 — 2026-10-22
- New standalone skill `skills/task-routing/`: quantified model/effort/agent choice
  (IRT 2PL success probability, cascade rule, cost per success, Elo-style learning), stdlib-only script,
  dated priors with sources, method notes with citations, Chinese README. 11 tests.
- docs: working plan snapshot (`docs/plan/2026-10-22-plan.zh.md`), research notes on token-cost
  quantification (EN + ZH), bilingual decision log (`docs/DECISIONS.md`).
- Not yet bilingual everywhere: EN plan and ZH versions of README/DESIGN/method follow in v0.2.

## 0.1.1 — 2026-10-22
- Personal content removed from the repo; hub location via `ccx init --hub` / `~/.ccx/config.toml`.

## 0.1.0 — 2026-10-22
- First draft: bidirectional delegation (`ccx run/resume/batch`), T0–T4 routing with
  same-session auto-escalation, schema-enforced compact results, token ledger (`ccx stats`),
  incremental shared memory (snapshot + journal + per-agent cursors, SessionStart hooks),
  skill/MCP/memory sync with dry-run and backups, `ccx doctor`, `agent-delegate` skill.
- 18 tests against fake CLIs. Not yet run against real CLIs on the target machine.

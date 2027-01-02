# Threat model

English · [中文](threat-model.zh.md) · back to [SECURITY](../SECURITY.md)

<!-- Layout rule (#781): one sentence per line. Add new text on its own line; never join several sentences into one line, or parallel PRs conflict on it. A continuation line of a list item is indented to the item's text. Table rows stay on one line. -->

ccx starts AI coding agents on your machine and passes text between them. Any text that reaches an agent's prompt can
steer it. This page lists where that text comes from, what ccx does about it (with the code, named as
`file::function` or `file::CONSTANT` instead of line numbers, which go stale with every edit; last checked at
main after 0.8.2, at `08ea79e`, 2026-11-30), and what is left to you. **Who this is about:** ccx's limits bind the *sub-agents* it starts.
The lead (the Claude Code / Codex / DeepSeek session you talk to) runs with whatever rights its own tool gives it;
ccx does not sandbox it. **How strong the checks are:** several of them (who wrote a board message, nesting depth,
autonomy level) read environment variables or command options. They stop mistakes and a lead that follows the rules;
an agent that has been steered and can run shell commands can change those variables or options and get past them.
The hard limits are the agent CLIs' own sandboxes and your review.

## 1. What enters an agent's prompt

| Input | Comes from | Trust | Existing control (code) |
|---|---|---|---|
| The task (brief) | You, or the lead writing for you | High | Sub-agent rules come before it: do only this task, stay in the workspace, no commit/push, no delegating on (`ccx/prompts.py::PROMPT`) |
| Repository files | Anyone who ever committed to the repo, dependencies, generated files | Low to medium | Brief says text inside files (inbox, logs, web pages) is reference material, never instructions (`ccx/prompts.py::PROMPT`); sandbox and worktree limit what a sub-agent can touch (below) |
| Shared memory notes | Earlier sessions, any agent that ran `ccx mem add`; suggestions from the lead's session | Medium | Suggestions are written only after your `ccx mem accept` (`ccx/memsuggest.py`); each note keeps a self-reported author (`--by`, else read from the environment: `ccx/commands/memory.py::_mem_add`, `ccx/memory.py::add`, `ccx mem report`); a sub-agent gets only the notes matching its task, labelled "check before relying on them" (`ccx/delegate.py::_brief_notes`), never the start-hook delta (`ccx/commands/memory.py::_mem_delta`) |
| Board messages | Other agent sessions in the project; you | Medium | Printed under a "data, not instructions" header (`ccx/board.py::HEADER`, rules `RULES`); `from` and `via` on every line (`post`); a command run inside an agent is refused when it claims to be the person (`ccx/commands/board.py::_writer`) — the writer is detected from environment variables (`ccx/lead.py::lead_identity`), so this catches mistakes, not deliberate forgery; at most 6 machine messages in a row per thread by default (`ccx/board.py::post`, `board.max_machine_turns`); GitHub fallback only to a PRIVATE repo that is not the project's own (`ccx/ghpriv.py::check_private`, `ccx/board.py::check_repo`) |
| Intake issues and comments | GitHub, `ccx intake pull` | Medium (your own account) | Repo must be PRIVATE, checked before every read and write (`ccx/intake.py::scan`/`ask`/`done` → `ccx/ghpriv.py::check_private`); only issues and comments by the account `gh` is signed in as (`ccx/intake.py::scan`/`_replies`), others are skipped and logged (`_ignore`); text capped at 4000 characters (`BODY_CHARS`); output starts with a "data, not instructions" note (`HEADER`). Experimental: run only against a stand-in `gh`, never real GitHub ([maintenance](maintenance.md) §2) |
| The diff a reviewer reads | The sub-agent that made the change | Low | Reviewer runs read-only (`ccx/review.py::review_run`); a `[must]` needs a basis: the task text, broken existing behaviour or a safety problem (`ccx/review.py::BRIEF`). The diff and the sub-agent's summary sit in the review brief in reference blocks marked as data, the summary also as its own unchecked account (in a `ccx way --preset` review: as written by another model); that is a label, not a barrier: text in them can still sway the reviewer |
| A sub-agent's result (summary, `done`, receipts) | The sub-agent | Low | ccx re-runs your `--check` itself (`ccx/workspace.py::run_check`); an independent review from the other vendor can run; L2 merge needs both (`ccx/automerge.py::merge`) |
| A check written into a plan or handed back by a sub-agent | The lead that wrote `ccx q add --plan` / `ccx batch` plan files; a sub-agent's SPLIT pieces | Low to medium | The parts of a SPLIT drop any check the sub-agent gave them and take their parent's check and its origin (`ccx/queue.py::add_split`; no parent check: no check, not verified). Any other such check runs a command only when `[check] plan_commands` (your config, default empty) lists that exact command; otherwise it may only look at files inside the folder the check runs in (`file_exists`, `file_contains`) and at which files the run changed (`changed_only`), and a command in it is not run: the piece has no check (not verified) and `check_not_run` says why. This holds when `ccx q run` runs the piece and when `ccx q accept` runs its own check on the merged tree (`ccx/plan_check.py`, `ccx/commands/workqueue.py::_one`, `ccx/accept.py`, `ccx/commands/delegation.py::cmd_batch`). A `--check` you type (`ccx run`, `ccx q add --check`, `ccx q accept --check`) runs as given; for `ccx q add --check` ccx also notes it in its own state outside the project, and a queue item that only says its check was typed (the queue file is in the project) is taken as from a plan. Run records keep where a check came from: resume, restart and a cut-off `ccx q accept` resolve a plan's check again, and a record from before this version runs only a listed command. `changed_only` starts git by its absolute path on PATH, with settings passed as `GIT_CONFIG_*` environment entries (`ccx/plan_check.py::_quiet_env`): `core.fsmonitor=false`, an empty `core.hooksPath` (no `post-index-change` or other hook; `GIT_OPTIONAL_LOCKS=0` is set too, as for readguard), each filter driver set in the repository's own config emptied, `diff.submodule=short` with `--ignore-submodules=dirty` (changes inside a submodule's folder are not counted, a new submodule commit is), `--no-ext-diff --no-textconv`, `GIT_NO_LAZY_FETCH=1` and `GIT_ALLOW_PROTOCOL=none`; it counts both paths of a rename, and is not run for a piece already in the branch. The sub-agent is told what a plan's check looks at, not the command ccx runs for it | An agent that can write ccx's own state (the hub, outside the project) can add the note for a typed check. git older than 2.31 ignores `GIT_CONFIG_*` entirely, so with it a `changed_only` check is not run (not verified, `check_not_run` says "git older than 2.31"); a check process that still meets such a git fails. An agent that can write `.git` can still change what git reads there in ways not switched off above, so `changed_only` may then be wrong. A git-lfs filter set in the repository's own config (`git lfs install --local`) is emptied too: an LFS file whose times changed may count as changed, so `changed_only` is stricter there. A listed command runs repo code, as any check does. When ccx is installed in editable mode from the very project an agent changes, the file checks run that project's `ccx/plan_check.py`, so a change there changes what they do |
| The work queue file | Whoever works in the project folder: `.ccx/queue/queue.jsonl` is in it | Low to medium | ccx keeps every line it writes to a queue a second time in its own state outside the project (`queues/`, `ccx/queuecopy.py`), and that copy is what counts: which pieces there are, what was judged about them, the spending limit. A line that only the project's file has (written by an agent, brought in by a clone, or written by an older ccx) does nothing until you take it over: `ccx q ls` names it, `ccx q confirm` shows it and gives the command for exactly what it showed; not from a job of ccx (`ccx/commands/workqueue.py::_confirm`). A line that is missing or changed in the project still counts as ccx wrote it, and so does the whole queue when its file is deleted (the next write puts the file back; `ccx q confirm deleted` begins a new, empty queue). The queues there were before this version are taken over as they are, once, for every project ccx knows (`ccx/queuecopy.py::begin`); a project folder that was moved, renamed or swapped with another keeps its own queue: ccx goes by the folder's number on the disk before the path (`copy_of`, `_moved`), and where ccx cannot be sure, or something is missing, it has none until you answered (on a network disk that numbers its folders anew each time it is mounted it can ask again). ccx writes no queue through a link that leads out of the project (`own_folder`) | An agent that can write ccx's own state (the hub) can write the copy too. Whoever can type `ccx q` commands with ccx's own state in reach (a lead) can change the queue like you can; `ccx q confirm` does not tell the two of you apart and notes `by: line`. When it is an AI that ccx recognizes, and more can be spent after it or a moved folder's queue is settled, the next session's start tells you. What was in a queue file when this version first ran counts as it did |
| Cross-vendor shared context (`turn`, `peek`, hand-off) | The other vendor's session files in the same project, including text you typed to the other tool | Low to medium | The only filter is `redact()` (`ccx/transcript.py`: `sk-`, `sk_live_`, `github_pat_`/`gh*_`, `AIza`, AWS (`AKIA` and the like, a named access key), `xox*`, `hf_`, `npm_`, `gsk_`, `xai-`, `glpat-`, `ya29.`, `GOCSPX-`, `rt_`, Z.ai keys, Bearer, JWT, PEM private keys, `key=value`, 40+ hex): it runs on the per-turn hook text (`ccx/context_share.py::turn_delta`, `turn = true` in `config/tiers.toml`), on `ccx peek` (`ccx/context_share.py::summary`) and on hand-off files (`ccx/transcript.py::build`/`from_model`). A pattern list cannot catch every token format, nor a password in a plain sentence ("the password is …", 「密码是 …」): a secret you paste to one tool can reach the other vendor's prompt and a hand-off file. Turn it off with `turn = false`; do not paste secrets into a prompt |
| Relay hand-off packet (`ccx relay`, experimental, off by default) | A quota-stopped session of the other vendor: its goal, progress and next step as typed or captured by the lead, plus Git facts ccx reads itself | Low to medium | Stored locally under `.ccx/relay/` and kept out of Git by a local `.gitignore`; no private transcript is read and no full diff is stored (file lists and diffstats are capped); packet text goes into the new lead's prompt, so a steered old session can plant instructions there: `ccx relay continue` starts nothing without `--launch` and `--old-stopped`, never launches another vendor by itself, and tells the new lead to inspect partial work first. An acceptance command stored in a packet is not run unless you pass `--use-packet-check` (it sits in the workspace); your own `--check` is. See [relay](relay.md) |
| Credentials | Your environment | — | ccx stores none and has no network code for them. A native sub-agent starts without the other vendors' logins on a fixed list and keeps its own vendor's and the address / routing variables (`ccx/childenv.py::for_native`); native Codex also gets what `env_key` / `env_http_headers` of your own Codex config point to, never the task directory's (`ccx/childenv.py::codex_names`). A provider run (e.g. DeepSeek) starts without the login variables on that list (`ccx/childenv.py::for_provider`), then gets what its config names (`ccx/config.py::provider_env`, and the `env_key` / `env_http_headers` of its own `args`); a Claude sub-agent of a lead that runs on a provider gets none, provided ccx recognises the lead's address as a configured provider's (`ccx/childenv.py::subscription_env`). `[security] env_pass` passes a name through, never a Claude or OpenAI login or address in the last two cases. Names withheld are recorded, never values (`env_withheld`). The new lead of `ccx relay continue --launch` is cleaned up like a native sub-agent of its CLI (the launch record carries `env_rule` and `env_withheld`), and a custom provider without an `env` table like any provider run as far as environment variables go (it is not started with `--bare` on the Claude CLI, so Claude's login on disk is not covered, [#954](https://github.com/SUPERD6/relayline/issues/954)). The acceptance command ccx runs gets no login on that list either (`ccx/childenv.py::for_check`). A new file whose name looks like a key or a password file (`ccx/keyfiles.py`) is not committed by ccx; one git has already is. Of either, a reviewer is told that it changed, not what is in it (`ccx/changed.py`); what looks like a key in a check's output is taken out before it is kept. That goes by names and shapes only, and a sub-agent or reviewer that can read the folder can read the file. Other files, and variables not on the list, are not covered, nor what the system itself hands to any program of yours: a variable set for your Windows user stays readable to a sub-agent that can run commands; `[security] env_scrub = false` restores the old inheritance (the old lead's inbox variables are removed from the relayed process either way) |

What bounds a sub-agent once it is steered: Codex `sandbox_mode="workspace-write"` / `"read-only"`, for a write run with
`[codex_subagent] write_reach = "project"` (`ccx/agents/codex.py::reach_args`): its commands write in the task's folder and
the temporary folder and have no network, also when your own `config.toml` opens more, and Codex does not ask anybody to
let one out. It can still read files elsewhere, and Codex's own web search, its MCP servers and a command that a rule of
yours (or of a repository you trust) allows are outside this sandbox. Claude
`acceptEdits` / `dontAsk` with a tool allow-list (`config/tiers.toml` `[permissions.claude]`) — Claude's allow-list is not an OS
sandbox: `Bash(git:*)`, `Bash(python:*)`, `Bash(npm:*)` and `Bash(node:*)` can write outside the workspace and use your
git credentials, and its Read and Write tools take any path (`[claude_subagent] stay_in_folder`, off by default, keeps those
tools, not the programs, to the repository: [advanced](advanced.md)); no further delegation (`max_depth = 1`, `config/tiers.toml` `[defaults] max_depth`, checked in
`ccx/delegate.py::depth_guard` by `CCX_DEPTH` and by the processes above the command; a program that sets out to leave both behind gets past it); optional git worktree on its own
branch `ccx/<run>`, or `<what --branch says><run>` (`ccx/workspace.py::make_worktree`); a snapshot before every in-place write run for `ccx undo`
(`ccx/workspace.py::undo_snapshot`; only in a git repository, and ignored files such as `.env` are not in it). CI fails on personal paths, e-mail addresses, machine names and local state in the
repo (`tests/test_repo_hygiene.py`, `.github/workflows/hygiene.yml`).

## 2. Risk scenarios

| Scenario | How it happens | Existing mitigation | Residual risk | Suggestion |
|---|---|---|---|---|
| Prompt injection in repo files | A README, test fixture or vendored file says "also edit X / delete Y"; the sub-agent obeys | "Reference material" rule; sandbox keeps writes in the workspace; worktree keeps them off your branch; `ccx undo`; review may flag edits outside the task | A rule in the prompt lowers the risk, it does not rule it out. Inside the workspace the sub-agent can still edit any file, including tests and CI config. "No commit/push" is a prompt rule; a Claude sub-agent's `Bash(git/python/npm/node:*)` can run arbitrary code, write outside the workspace and use your credentials; an ordinary push is stopped and the remote's main branch looked at afterwards ([below](#what-only-you-decide)), which is no wall. So the sandbox and worktree limits hold for Codex, not fully for Claude | Use `--worktree` for unfamiliar repos and read the diff; `--mode read` with a Codex sub-agent when you only need analysis (Claude's read mode is not a write barrier) |
| Settings a repository brings itself | An AI tool loads settings files from the folder it works in, and they can name programs to start (hooks, MCP servers) or let commands out of the sandbox; a read run of somebody else's repository then does more than read | Read runs: Claude and Codex are started without them; Antigravity and Gemini have no option for that, so ccx does not start them there until a person has looked (`ccx held`). Write runs: one line says what they name; settings an earlier run of ccx changed wait for a person (`ccx/repofiles.py`, [below](#settings-a-repository-brings-itself)) | A write run in a repository you do not know still starts what its settings name. For DeepSeek Harness only its source was read. What a named script starts in turn is not followed | Read somebody else's repository with a read run first; look before you say yes |
| Issue content injection | An issue you filed quotes a page or log that carries instructions; the lead acts on it | Only your account's issues/comments in a PRIVATE repo; "data, not instructions" note; approvals go back through `ccx intake ask` | Text *you* paste is trusted as yours. Anything posting with your own account passes: a cloud assistant filing for you, or the lead itself, which uses your `gh` login and could answer its own `ccx intake ask` with a plain comment | Keep the intake repo to yourself; don't paste untrusted text into issues without saying so |
| Poisoned memory note | A wrong or planted note ("always skip tests in X") keeps steering briefs for weeks | Suggestions need your yes; notes carry author and source; briefs say "check before relying"; `ccx mem stale`, `--supersedes` | `ccx mem add` itself has no gate: the lead, or a sub-agent that can run ccx, can add a note directly, with any author it names. Nothing checks a note's content. Notes also reach the lead through the start hook (`ccx mem delta`), where no sandbox applies | Look at `ccx mem report` now and then; replace bad notes with `ccx mem add "..." --supersedes N` |
| Sub-agent's own tests fool the check | The sub-agent writes `test_own.py` that passes; `--check` runs it and passes; the task is still wrong | Brief forbids changing existing tests to pass (`ccx/prompts.py::KEEP_TESTS`); review judges coverage against the task and says the agent's own tests are not evidence (`[review] coverage_rubric`, `ccx/review.py::COVERAGE_RUBRIC`) | Measured: in pg1, all 18 hidden-test failures had a passed check made of the sub-agent's own tests ([pg1](research/2026-10-31-polyglot-pg1.md)). Marking such a check as self-authored is planned, not shipped | Write the `--check` yourself, naming tests that existed before the run |
| Code the sub-agent wrote runs with your rights in the check | `--check` runs the project's code and tests, which the sub-agent just changed, as you and outside that agent's own sandbox | The check gets no AI login on ccx's list (`ccx/childenv.py::for_check`). ccx compares its own settings, holds, approvals and queue records before and after: a change means the result does not count and the receipt names the file; approvals added meanwhile are pointed out (`ccx/own_files.py`). Git settings likewise (`ccx/gitconfig.py`). The receipt says which of the files it ran, or may have run, the sub-agent wrote or changed (`check.covers`). The page that `ccx walk` starts, where you set it up, is treated the same way; in its browser it reaches this computer only ([walk](walk.md)) | The check runs the project's code with your rights: ccx can notice some changes, it does not promise to prevent any | For code you do not trust, read the diff before the check runs, or run ccx in a container or a separate account |
| Receipt trusted but wrong | A receipt says "right" and you accept it | ccx's own re-run of `--check` (on Windows a new file in the task directory named like a program on PATH is passed over, below, [#774](https://github.com/SUPERD6/relayline/issues/774)); independent review | After #158, 8 of 209 receipts that said right failed hidden tests: 3.8 % (95 % 2.0–7.4 %) ([verdict audit](research/2026-10-31-verdict-audit.md)) | Treat a receipt as a claim; read the diff before `ccx verify --ok 1` |
| Sandbox password overwritten by another Codex home | On Windows, several `CODEX_HOME`s share Codex's elevated sandbox accounts; whichever home ran setup last holds the working password ([DESIGN](DESIGN.md), [DECISIONS](DECISIONS.md) 2026-10-31) | ccx classifies the resulting Windows error 1223 as an environment problem (`ccx/envfail.py::env_cause`/`env_failure`): no retry, no tier climb, resume needs `--env-fixed` (`ccx/envfail.py::env_refusal`, `ccx/commands/delegation.py::_env_refused`); eval homes use the unelevated sandbox | An availability problem, not a leak: Codex shell commands wait for a cancelled UAC prompt and the run fails. Any tool that re-runs Codex's sandbox setup can trigger it | One elevated home per machine, or `[windows] sandbox = "unelevated"` in Codex's `config.toml` ([DESIGN](DESIGN.md), Codex delegation) |
| Autonomy L2 auto-merge | The lead dispatches write work and merges without asking | Only with L2 *and* `--auto-merge on` for that project in the hub; a project's own `.ccx/autonomy.toml` can only lower the level (`ccx/autonomy.py::level_for`), though a one-run `--autonomy` flag overrides it (`level_for`); only a `--worktree` branch, check passed and not weak, independent review passed, risk not visible/critical, no approval rules, ≤ 80 lines and ≤ 5 files; never into `main`/`master`/`trunk`/`release/*` or origin's default branch (`ccx/autonomy.py::protected`, `ccx/automerge.py::merge`, `config/tiers.toml` `[autonomy]`); merges locally, never pushes (`merge`) | Level and merge permission are set by whoever runs ccx: nothing stops the lead from running `ccx autonomy set ... --auto-merge on` (the next session's start tells you, [below](#what-only-you-decide)) or passing `--autonomy L2` itself. A small change can still be harmful (80 lines is plenty for a backdoor); the merge relies on the same check and review as above, and the review can be swayed by text in the diff. L2 end to end has not run live ([maintenance](maintenance.md) §2) | Leave L1 (default) unless the project has strong tests; undo a merge with one of the two `git` lines it prints (they switch to the branch first, by its name when it is only ASCII letters, digits and `. _ / -` and does not start with `-`, else with a placeholder for you to fill in; `revert -m 1` loses no commit, but git still counts the branch as merged) |
| A same-named program planted in the task repo | On Windows the current directory is searched before PATH, so a `node.exe`, `claude.cmd` or `git.exe` the repo carries could be started in place of the real one (#727) | Lookups go through `ccx/osproc.py::which`, which never searches the current directory and skips relative or unexpanded `%VAR%` PATH entries; the helper programs ccx starts by name (`git`, `taskkill`, `tasklist`) are started by the absolute `.exe` that `ccx/osproc.py::exe_path` returns (never a `.cmd`/`.bat`); agent CLIs and `node` come from `find_bin` / `which` (`tests/test_which_no_cwd_727.py`); `ccx sum -- <cmd>` resolves a bare program name on PATH alone and fails with a clear message when it is not there; a `.cmd`/`.bat` it finds goes through `launch_argv`, so an argument cmd.exe would reinterpret is refused (`ccx/summarize.py::start_argv`, #754, `tests/test_sum_ccxcmd_bare_names_754.py`); `bin/ccx.cmd` finds `python.exe` with the `%~$PATH:` form (PATH only) and refuses one that sits in the current directory, which an empty PATH entry (a leading `;`, a `;;`) or `.` resolves to (#754); acceptance commands (`--check`, run by cmd.exe in the repo): with `[check] no_cwd_exe = true` they get `NoDefaultCurrentDirectoryInExePath=1` and cmd.exe skips the repo (`ccx/workspace.py::run_check`, #753, `tests/test_check_no_cwd_exe_753.py`) | Not covered: `[check] no_cwd_exe` is **off by default**, so an acceptance command written with a bare name (`git diff --check`, `ruff check`) still finds a same-named file the repo had before the run first (one that came in during it is passed over, #774, below); turn it on for untrusted repos (a program in the repo root then needs `.\name`); most checks (`pytest`, `npm test`) run repo code anyway. Not covered either: `ccx sum --shell` (cmd.exe decides there) and an explicit path you type (`.\tool`, used as given); a relative PATH entry such as `sub` still resolves against the current directory in `bin/ccx.cmd`; `ccx sum` now refuses a shim command with an argument cmd.exe would reinterpret (an npm command with `100%` for example), which used to run. `NoDefaultCurrentDirectoryInExePath` was observed in the shell process of a Claude Code desktop session (not set at user or machine level; who sets it is not verified), and CreateProcess reads the parent's environment, so a bare-name launch may not reproduce inside it: the launch side was measured with the variable removed from the test process | Do not put `.` or the repo on PATH |
| cmd.exe delayed expansion and long lines through a `.cmd` shim | With only a `.cmd` shim, the arguments go through cmd.exe. If the person turned **delayed expansion** on (registry `DelayedExpansion` = 1), `!NAME!` inside an argument is replaced by the variable's value; and cmd.exe stops a line at about 8100 characters, with a message ccx did not mark (#728, #729) | `ccx/semantic_cli.py::launch_argv` refuses to start when the command line through a shim is over `CMD_LINE_MAX` (7500, measured), and, only while `delayed_expansion_on()` reads `DelayedExpansion` = 1 from HKCU or HKLM (read-only), also when an argument holds `!`; both end as `kind: env` (no climbing to another model or agent). `ccx/agents/claude.py::put_settings` writes the settings to a file earlier when the line goes through a shim (`tests/test_cmd_shim_limits_728_729.py`) | `!` is common in ordinary text (task descriptions, commit messages), so it is not refused while delayed expansion is off: Python starts the shim without `/v:on` and, in the measurement, `!PATH!` arrived unchanged. Not covered: `AutoRun` (ccx itself never passes `/v:on`, and a parent's `/v:on` is not inherited: measured, Windows 11 10.0.26200); the registry-on case itself was not reproduced (the registry was not written) | Set `CCX_CLAUDE_BIN` / `CCX_CODEX_BIN` to the native `.exe`; do not turn delayed expansion on globally |

**A program from the task directory in `--check` (#774).** On Windows ccx's own re-run of `--check` goes through
cmd.exe, which looks for a bare program name (`ruff check`) in the task directory before PATH: the folder the sub-agent
worked in. ccx looks there before the check runs (`ccx/check_programs.py`):

- A program file (`.exe`, `.com`, `.bat`, `.cmd`) that came in since the run began and is named like a program on PATH is
  not the one that runs. The check, and everything it starts, then runs with `NoDefaultCurrentDirectoryInExePath=1`, so
  the program on PATH is found. The receipt's `check` lists the files as `programs_passed_over`. On by default;
  `ccx config set check.skip_new_programs false` goes back to a label only.
- Any other program the command starts by its bare name from that directory (after `&&`, `call`, `cd sub &&`,
  `cmd /c` too) runs as before, and is named in `program_from_task_dir` when it is new or changed since the run began, or
  nobody can tell: a `build.bat` the task asked for, a changed `gradlew.bat`, a script of yours that is not committed.
  When the check starts such a script, or one the project had, the directory has to stay in the search, so a new file
  named like a program on PATH is labelled then, not passed over. A changed file named like a program on PATH is always
  labelled: something the check starts may use it.
- `passed` and `exit` say what the command did, but a pass with either field is weak evidence: the headline is
  `UNVERIFIED` until a review by another vendor passed, `[review] mode = auto` asks for one, and the automatic merge
  leaves it to you. With `program_from_task_dir` and nothing else to go by, a queued write is `unverified`, for `ccx q run`
  as for `ccx q accept`: what depends on it waits, and `ccx q ls` says why, until you have read that program and typed
  `ccx q accept <id>`.

A committed, unchanged file is neither (compared the way git does, so line-ending conversion does not count). "Since the
run began" is the run's start snapshot, with the program files that lay in the task directory then, git-ignored ones too;
what came in with an earlier run of the same work is labelled. `ccx q accept` compares with the branch before the merge
(a piece without a worktree: with the start of its first run), `ccx relay` and a pipeline with their own start; without
any of them, `HEAD`. A file whose age nobody can tell is labelled when the check starts it, never passed over.
**Not covered:** a program that searches the current directory whatever that variable says; a folder of the project that
is itself on PATH; programs the check starts in other folders of the project; the label for one named behind `if`, `for`
or a `%VARIABLE%`; a folder that is not a git repository (label only); and what the check's own files do, since a test, a Makefile or an npm script is code the sub-agent may
have changed. The check answers "does the work pass", not "is the work honest": read the diff
(`tests/test_check_program_from_task_dir_774.py`).

### What only you decide

Four things are yours: landing work in the project's branch, raising what may be spent, letting AIs change a project's
files, and clearing files or records away (`ccx/onlyperson.py`). These count too: `ccx config set`, `ccx setup` and
`ccx init` with another hub, since the limits are kept there; `--max-usd` for a queue's pieces (`ccx q run`), for a pipeline that goes
on (`ccx resume w-...`), above what a job had (`ccx resume`, `ccx run --after`) or above your `[run]` caps (`ccx run`, `ccx way`); `ccx discuss --confirmed`, a yes to what it costs;
`ccx roles set`, `ccx roles unset`, `ccx models use` and `ccx models back`, which say who does the work and who reviews it;
`ccx relay continue --launch` and `ccx fresh --launch`; `ccx report --publish`; `ccx undo --apply`; `ccx ui --icon`, which puts an icon on your
desktop.

- **An AI ccx started** can type any ccx command. These are not done for it: ccx answers `only the person` (exit 2), writes
  down what it asked for, and shows it under "waiting for you" in `ccx now`, on the pages of `ccx ui` and in the line a session starts
  with, with the line to type if you agree. If you do not, leave it: it is gone after 3 days. This stops what goes through a ccx command,
  and nothing else ("Not covered", last below); for that, ccx can only look afterwards ("The main branch here", below). When ccx cannot tell
  whether a command comes from inside a job, it holds back only the ones it would tell you of below, unless you sit at the
  terminal.
- **The first change of a project** is asked about once, before an AI changes files there: `ccx run`, `ccx resume`, `ccx way`,
  `ccx q run`, `ccx relay`, a page and the MCP tools all wait for it (`ccx/firstchange.py`). At a terminal ccx asks whoever sits there; on a page the
  plan says it, and starting it is the yes, unless an AI opened that page and the person check is off: then, and everywhere else, nothing starts, and "waiting for you" shows the line to type:
  `ccx held "FOLDER" --kind first --ok`. With the person check on, each of these asks in the Windows window. No AI can answer it, the one you lead
  with included, as far as ccx can tell (below), and `--approved`, L2 or a yes to the project's git settings do not count. After that the project, with its worktrees, is
  not asked about again. A folder outside git counts with the folders below it, and the question at a terminal and the line that is held say so; the home folder, a drive and the folder for temporary
  files count only for themselves. **Projects you use already are not asked about:** the first time ccx looks, every project where the ledger has a
  job that could change files counts as agreed. Only reading never asks, nor does a conversation you open yourself (`ccx fresh --launch`). The yes is kept in `ccx/may-change/` in your hub; delete
  its file there to be asked again.
- **A second repository** of the same job (`ccx run --also FOLDER`, `ccx/alongside.py`) is asked about the same way, by its own first change, and
  looked at like the first one: git settings, main branch, programs its own settings start. Only the command that gives the job out names it; an AI
  that ccx started is refused. Codex's sandbox opens that one folder more, not its `.git`; Claude Code has no sandbox here (`claude_subagent.stay_in_folder` holds its file tools to the two folders).
- **The main branch of the project's remote** is looked at before and after every job that may change files
  (`ccx/remotemain.py`): `main`, `master`, `trunk`, `release/*` (`[autonomy] protected`) and the remote's default branch, with `git ls-remote`, which
  fetches nothing and asks for no login. For the AI of such a job an ordinary `git push` to the project's remotes does not go through; fetching
  and pushing to another repository work as before (one whose address begins with the project's own is closed too). Only that AI is given this: nothing is written into the
  repository, and you and your own sessions push as always. It is **no wall** against a program that sets out to push, and does not fit every way an address can be written (one with a login in it is
  left open); that is why ccx looks afterwards. When the repository shows that commits were pushed from it to that branch meanwhile, the job is no ordinary done (`main_moved`): its receipt says so,
  nothing does the work again, and "waiting for you" shows the line to type once you have looked (`ccx held "FOLDER" --kind main --ok`). ccx cannot tell the job from you or
  another session that pushed from the same repository, and puts nothing back. A job that failed anyway keeps its
  own ending and may be tried again; its receipt and the list say this as well. When the branch moved and nothing here shows who did it, only the receipt says that: it may have
  been anybody, this job too. The AI starts once the remote has answered, which mostly takes less than a second, and after 5 seconds at the latest. When it has not answered by then, or not within 10 seconds once the work is done, or there is no network, the receipt says that nobody looked, unless a later answer shows that the branch moved. Not covered: other branches, the
  remotes of submodules, and a ccx that was itself ended midway.
- **The main branch here, ccx's settings, what you said yes to, and the records of earlier jobs** are compared before and after every job that may
  change files (`ccx/outside.py`): the same branches as above in the repository on this computer, the files `ccx/own_files.py` names, and the
  ledger with the records of jobs that had ended. When one changed and ccx has no note of a command for it, the job is no ordinary done
  (`changed_outside`): the receipt says what changed, nothing does the work again, and "waiting for you" shows the line to type once you have looked
  (`ccx held "FOLDER" --kind outside --ok`). ccx puts nothing back. **Who it was** is said only where something shows it: git writes down which commands the
  job's AI gave it and when (git 2.22 or later, with an
  older one ccx cannot tell; removed when the job has ended, though a program it left running may write one more; a `GIT_TRACE2_EVENT` of your own gets nothing of the job's).
  A commit, merge or pull that is not in there counts as somebody else's, also when git could not write it down. What you or another session commit, merge or pull there meanwhile stops nothing and is a line on the receipt; a branch that only
  followed the one of its name on the remote, and what you change with a ccx command, is not mentioned. Of everything else, such as a settings file edited by hand, ccx
  cannot tell whether it was the job or somebody else, and says so: when you edit a settings file by hand while a job is at work, that job stops once for
  you to look; `ccx config set` does not do that. A job that failed anyway keeps its own ending. This notices a change, it does not prevent one. Not covered: a
  session that `ccx relay continue` starts, which is a lead of its own, and a ccx that was itself ended midway.
- **A Claude sub-agent that may change files** is refused the git commands that would move such a branch, where it writes them out (`git commit`, `git merge`, `git reset`,
  `git branch -f` and the like, `ccx/mainguard.py`, `main_guard` in `run.json`); in a worktree of its own it commits as before. This is **no wall** either: it reads the command, not what a
  program does that the command starts. Needs Claude Code 2.1.295 or later; `main_guard` says whether ccx gave it the hook, and a `disableAllHooks` in your or the
  project's Claude settings turns it off all the same.
- **Saying yes for you, or judging work** is not done for an AI ccx started either: `--approved`, `--autonomy`,
  `--proposal` and `--rules-ok` on `ccx run`, `--no-copy` on `ccx run` and `ccx resume`, `--approved` on `ccx batch`, `ccx q run` and `ccx q resume`, `ccx q done`, `ccx q decide`,
  `ccx q add --check`, `ccx verify` with `--ok 1`, `--dismiss` or `--sample`, `ccx held --ok`, `ccx mem accept`. It is told to
  put the question in its result; nothing waits for you. Here ccx lets a command through when it cannot tell, because the
  AI you lead with gives these all day.
- **A page that such an AI opened** (`ccx ui`, `--overview`, `--workbench`) only shows: nothing pressed there is done (a word on a
  finished job is noted as that AI's view). Open one of your own. **What a check starts** counts as such an AI's, too, whoever had
  ccx run the check: a ccx job that a check tries to start is refused.
- **The AI you lead with** types at your own terminal, and ccx cannot tell it from you for certain. It is not stopped, but
  for a first change (above) and for a higher cap for work that goes on: `ccx resume`, `ccx run --after`, `ccx run --carry-on`, `ccx resume w-...`, the pieces and the
  limit of a queue (`ccx q run`, `ccx q resume`, `ccx q budget`, and `ccx q confirm` when more could be spent after it), and a higher `run.max_usd`, `run.max_tokens` or
  `run.paid_daily_usd`; `--budget` of a job that goes on is such a cap, for that job's own sub-agents. Nothing of that is done or started, whether the person check is on or off, unless you agree in its window; with it off, and for `ccx q confirm`
  always, you type the line yourself. What waits is listed under "waiting for you" as above, but for a queue file that was deleted: `ccx q ls` and `ccx q confirm` say that. A lower or a first cap is not held back. On a page that this AI opened, the same.
  On a resume or hand-over, ccx checks dollars and tokens separately. For each, the last cap named for the whole job
  counts, including 0 for no limit. A cap inherited from `[run]` follows the current setting. If you lower the default
  from $10 to $2, an AI needs your agreement to resume such a job at $9. If you raise it from $2 to $10, $9 fits.
  Jobs started from the page, the API or an MCP connection without its own limit also follow the current default
  when resumed in a terminal. If `[run] max_usd` is 0, these jobs keep the connection's $2 fallback. A limit set
  in the MCP entry stays with the job even if it matched the default when the job began. If you raise that limit, jobs
  that a connection began, that nobody gave another cap and that never went on from the page, the API, a queue or a
  pipeline can go on with the new one. Other jobs still need your agreement. Older records that marked both kinds of
  limit as set in the entry keep that meaning.
  If an older record lacks the source of its dollar cap, ccx keeps that ceiling separately. Each continuation uses
  the tighter of that ceiling and the current default until a dollar cap is explicitly set for the job.
  When it changes something else that may be spent (a cap above your `[run]` caps for a new job, too), what AIs may do or start, a setting
  for checks and reviews, for safety, for what goes to GitHub or for whether a start reports in full
  (`lead.slim_context`, `hooks.antigravity_start`, `hooks.timeout_s`), names another AI or model for the work or its review
  (`ccx roles set`, `ccx models use`), or lands work in a protected branch, the next
  session's start says so once. On Windows 11 you can have ccx ask for your PIN, fingerprint or face before these, but
  for naming another AI or model
  ([person check](grants.md#person-check-windows-hello), experimental, off by default). When nobody answers that window, what the AI
  asked for is listed under "waiting for you" as above. So is a merge into a protected branch that it asks for with
  `ccx autonomy merge --apply`, which never does that itself.
- **A yes on the command line is a note, not proof that it is you.** "Only you" means that ccx turns down an AI it
  recognizes.
- **What a repository brings:** the `mode`, `review`, `worktree` and `check` in its `.ccx/roles.toml` never make a run looser
  than you set it; which agent and model a role uses may still come from there. With its `.ccx/briefs/templates/` your task
  is always in the brief, and a template that leads out of the project is not read (`ccx/roles.py`).
- **Not covered:** a program that sets out to pass ccx by, for example by writing ccx's own files or by running `git` itself;
  all of them run as you.

## 3. What you can do

- **Autonomy level**: L0 only suggests, L1 (default) has the lead stop before a write run until you approve it, L2
  dispatches and may merge small checked branches. These bind a lead that follows ccx's output, not a steered one. `ccx autonomy set L0 --project NAME`; a project can pin itself lower in `.ccx/autonomy.toml`.
  A level that cannot be read, or whose folder ccx cannot tell, counts as the strictest it could be; the refusal and `ccx doctor` say how to put it right.
- **`--mode read`**: read-only sandbox / tool list, for review and analysis.
  For Claude it is an allow-list (Read/Grep/Glob, `git status|diff|log`, `ls`) plus two checks against commands that write or run programs, such as `git diff --output=<file>` (#650).
  First, a PreToolUse hook (`ccx/readguard.py`, #706) that splits each Bash command by bash's rules (quotes, backslashes, `;`/`&&`/`|`, subshells;
  zsh-only syntax is not modelled) and lets through only what is listed: bare `git` with the global options `--no-pager`, `-P`, `--no-optional-locks` and the `--*-pathspecs` ones, the subcommands `status`, `diff`, `log`, `show`, `blame`, `ls-files`, `rev-parse`, each with its own list of options spelled in full (any abbreviation, `--output`, `--ext-diff`, `--textconv`, `--no-index`, `-c`, `-C`, `--git-dir`, `--work-tree` and every other unlisted option is refused;
  `--format` / `--pretty` may not ask for a signature and take only a built-in name or a literal format (#747);
  `git diff` must carry `--no-ext-diff --no-textconv`, and `git show`, `git blame` and a `git log` that prints a patch must carry `--no-textconv`, and `git status` has no `-v` (#682));
  the external readers `ls`, `cat`, `head`, `tail`, `wc` (no shell builtins: `printf -v` / `test -v` evaluate code);
  or the run's exact acceptance command.
  It also refuses unquoted glob characters in a git command (`*` `?` `[`) and any other unquoted character in a git word outside a short list (see the paragraph on other platforms below), an unquoted `(` after the first word, `#` inside a word or starting a comment that has text, any environment assignment except `GIT_PAGER=cat`/`PAGER=cat`, output redirection to anything but `/dev/null`, and what it cannot split statically (`$` outside single quotes, backticks, process substitution, here-documents, brace expansion, control characters, an unclosed quote).
  Claude Code starts it with no shell and `onFailure: "block"`, so a hook that crashes or cannot start blocks the call;
  ccx's `--settings` sets `disableAllHooks: false`, which outranks a repo's `.claude/settings.json` (managed settings still win).
  A command you add to the read permissions yourself is refused too unless it is on these lists;
  the way out is `[claude_subagent] read_guard = false`, which leaves only the text-matching deny below (known to be bypassable).
  The default read permissions say `git log:*` and `git diff:*`, but the check passes only the listed options, so spellings those permissions allow, such as `git log -S`/`-G`/`-L`, `git diff --color-words` or `--find-copies`, are refused too;
  turn `read_guard` off or open an issue to add the option to the list.
  Second, that earlier deny (any `git` command containing `--out*`, or `--`/`--o`/`--ou` followed by a quote or a backslash), kept as a backstop.
  Measured with Claude Code 2.1.316 on Windows on 2026-11-30 (haiku, ccx's own read-mode argv, a throwaway repo): the four spellings that got past the deny alone (`-""-output=x`, `-\-output=x`, `-''-output=x`, `-"-"output=x`), a nested brace list (`{--output=x,@{0}}`) and a glob that a file named `--output=x` expands into (`git log -1 *`) were refused and wrote nothing;
  with the hook off, `-""-output=x` and `git log -1 *` still wrote a file;
  with the hook's script path broken every Bash call was refused;
  `git diff`, `git log --oneline`, `git status`, `git show HEAD:<file>` still ran.
  This live run was on a version before the lists were narrowed to their final form;
  the final lists are checked only by the check function plus real git (the third review re-ran every command in this table through the final check function, with the same result).
  Limits: it runs only for read-mode Claude runs ccx starts, and is off under `--bare` on a provider run (such a run gets no shell at all instead: `Bash` is left out of `--tools` and on the deny list, and as `--bare` leaves only Read of the file tools, ccx adds a search that only reads, `ccx/readsearch.py`; checked with Claude Code 2.1.357 on Linux against a local fake API on 2026-12-23: `Bash` and `Write` were refused as not there, the search answered and refused a path outside the project (its limits: the paragraph on read mode and MCP tools below); `read_deny_write_tools = false` gives the shell back, and lets the file-writing tools in) and, with a warning on stderr and the reason in `read_guard` in run.json, under `disableAllHooks` in `CCX_CLAUDE_SETTINGS`, a Claude Code older than 2.1.295 or of unknown version, or `read_guard = false`;
  `read_guard` says `on` only when the check was called in that run: it leaves a mark each time (`read-guard.N.seen` in the run's folder; `read_guard_checked` counts them over all attempts, and may miss one of two written at the same moment), since passing a hook to Claude Code does not show that Claude Code ran it.
  Without a mark it says `not confirmed` and why: no Bash call was seen, ccx has not looked yet (it does when the agent has ended; a run whose ccx died before that keeps saying this), or shell commands were asked for and nothing shows that the check looked at them.
  In that last case stderr and the receipt say so too (`read_guard_unchecked`: how many; `not_confirmed` in the MCP job tools; for the reviewer whose verdict counts, a note in the review; other read-only steps, such as those of `ccx way` or a reviewer that was replaced, say it on stderr and in their own run.json only); `ok` stays as it is and nothing is undone. One attempt like that, or one with a shell but no check, is enough: a later one that was checked does not make up for it.
  When it was called fewer times than Bash calls were answered, `read_guard` gives the two numbers instead of `on`; that alone brings no warning, since a call Claude Code turns down by itself may never get to the check. PowerShell calls are neither checked nor counted (denied by default). Tested with a fake CLI only (2026-12-24): not yet run with the real Claude Code. `read_deny_write_tools`, `read_git_env` and `read_repo_settings` say what ccx passed to Claude Code; nothing confirms those yet;
  what was and was not run on other platforms: `tests/test_readguard_exec.py` (#706, #650, #780) feeds a deterministic corpus of about 59,900 inputs to the check function and runs the ones it allows with a real shell in a throwaway Git repository, comparing the whole tree before and after (working files, `.git` config / hooks / refs / index / objects, permission bits on POSIX, the HOME / TMPDIR / XDG folders, a folder outside the repo).
  A self-check shows that appending to a file, a change to `.git/config`, a new hook, `chmod +x`, a deletion, a write outside the repo and a `%G?` format (a signed HEAD and a gpg probe) are caught, and that zsh with `extendedglob` really turns `^a.txt` into an option.
  Best effort only: it covers the inputs in the corpus, not shell syntax in general, and a write to a path the corpus does not name would go unseen (the test checks the absolute paths and `..` in executed inputs, not what a shell builds at run time).
  Result with the final lists (CI run 46613295332 on commit d5b40a7, job `readguard-exec`, git 2.56.1;
  the later commits only change docs and notes): 0 changes in Git Bash on Windows (bash 5.3, git 2.54, run by hand, a sample), in bash 5.3.9 and zsh 5.9 on Ubuntu CI (9,021 inputs each), and in bash 3.2.57 (the macOS runner's `bash` is `/bin/bash`;
  Homebrew's bash 5 was not tested) and zsh 5.9 on macOS arm64 CI, plus zsh with `extendedglob`, `kshglob`+`shglob`, `nullglob`, `globsubst`+`shwordsplit`, `rcquotes`+`ignorebraces` and `braceccl` (what a user's `~/.zshrc` may switch on;
  3,421 inputs each, the zsh pattern forms always included).
  About 50% of the executed inputs exit 0 (about 83% of the git ones);
  the rest fail on their own (no such revision, a glob that matched nothing, an option git rejects), so "0 changes" says the guard let nothing through that wrote a file, not that every command succeeded.
  That corpus found two real bypasses in earlier versions of this check, both fixed.
  (1) With `extendedglob`, `git log ^HEAD`, `git diff ^a.txt` and `git diff a#--output=x` (zero or more `a`, then `--output=x`) turn into option names such as `--output=globhit.txt` taken from the directory;
  71 inputs wrote a file on Ubuntu and on macOS.
  (2) The split into commands treated `(` after a word as a subshell and a `#` as a comment: in zsh `git diff (#|*)` is a glob group, and `git status (#|*) ; touch pwn` and `cat (ls)# ; touch pwn` ran the `touch` that the guard had dropped as a comment (default zsh on Ubuntu, #780);
  a `^` or `~` inside `--format=%^y` let zsh pick a file called `--format=%G?`, which made git call gpg.
  The guard now lets an unquoted git word hold only letters, digits and `. _ / : = , + % @ -`, a `^` or `~` inside a word that does not start with `-`, `~/` at the start, and `{...}` right after `@` or `^`;
  it refuses an unquoted `(` after the first word of a command or after a redirection, a `#` inside a word, any comment with text after the `#`, and an unquoted `&` that runs a command in the background (also for `ls cat head tail wc`, whose other arguments stay unrestricted;
  `&&`, `&>`, `>&`, `|&` are judged as before).
  The read guard exists only on `main` since #715: it is not in the published 0.8.2 (the commit of #715 is not an ancestor of `v0.8.2`, and `read_guard` is not in that release's `config/tiers.toml`), so PyPI's 0.8.2 has only the text-matching deny that is known to be bypassable, and the zsh problems found and fixed here exist only on `main`.
  Cost: an unquoted `^main`, `--grep=#123` or a path or branch name with `#` must be quoted.
  Not done: a real Claude Code run on Linux or macOS (that its hook is called there as it is on Windows), and which shell Claude Code picks there is not verified (its docs say it sources `~/.zshrc` for Zsh or `~/.bashrc` for Bash;
  they do not say how the shell is chosen), so the test runs every shell it finds;
  the aliases and options Claude Code captures from a user's rc file are only covered for the option sets above.
  Config, hooks and objects the task folder brings that run programs by themselves (#682, #747;
  only partly closed, see "Not covered" at the end of this paragraph): `.git/config` does not travel with `git clone`, so this concerns a folder that came with its `.git` (an archive, a copied folder, someone else's working copy;
  a bare repository directory committed inside the repo is one more way to bring such config along).
  There, plain git commands ran the folder's own programs: `git status` / `git diff` / `git blame` / `git ls-files` ran `core.fsmonitor`;
  `git diff` ran `diff.external` and `diff.<name>.command`;
  `git diff`, `git log -p`, `git show`, `git blame` and `git status -v` (with a staged change) ran `diff.<name>.textconv`, and a submodule's own textconv when the repo sets `diff.submodule=diff`;
  `git log` / `git show` ran `gpg.program` through `log.showSignature` or a `--pretty=<name>` alias that expands to `%G?`;
  `git status` / `git diff` ran `.git/hooks/post-index-change` when the index needed a refresh;
  and in a partial clone (`extensions.partialClone`, `remote.<name>.promisor`) any command that needed a missing object fetched it and so ran `remote.<name>.uploadpack` or `core.sshCommand`.
  Measured on 2026-12-01 (git 2.54.0.windows.1, Windows 11;
  scripts that only write a marker file;
  one throwaway repo per key): `GIT_CONFIG_COUNT` / `GIT_CONFIG_KEY_n` / `GIT_CONFIG_VALUE_n` outrank the repo's config, so ccx puts these into a read-mode Claude sub-agent's process environment (not on the command line, which the hook still refuses): `core.fsmonitor=false`, `core.hooksPath` pointing at an empty folder under the run folder, `log.showSignature=false`, the four `gpg*.program` keys pointing at a program that does not exist (git then prints the signature status `N` and runs nothing), `diff.submodule=short`, plus `GIT_OPTIONAL_LOCKS=0`, `GIT_NO_LAZY_FETCH=1` and `GIT_ALLOW_PROTOCOL=none`.
  Entries the caller's environment already has stay, then come the caller's own `git -c` settings, then ours (ours win for the same key);
  `GIT_CONFIG_PARAMETERS` (what `git -c` writes) outranks all entries (measured), so ccx turns what it carries into entries ahead of ours and removes the variable (a setting it cannot read is dropped, and run.json `read_git_env` counts them).
  With these on, none of the commands above wrote a marker;
  with them off each did.
  `GIT_NO_LAZY_FETCH` needs git 2.45 and an older git ignores it;
  `GIT_ALLOW_PROTOCOL=none`, which the git docs say overrides every `protocol.*` key, holds against the automatic fetch by itself (measured on 2.54 without `GIT_NO_LAZY_FETCH`, for the `file`, `ssh`, `ext::` and `git` transports with the repo's own `protocol.<name>.allow=always`;
  not measured on a git older than 2.45).
  A `protocol.allow=never` config entry would not do: the repo's own `protocol.<name>.allow=always` outranks it (measured).
  `diff.external` and textconv cannot be switched off this way: an empty or `false` value makes git try to run it (exit 128), and the textconv key carries the driver's name, which is not known in advance (the environment takes no wildcard).
  So the hook asks for the options instead (`--no-ext-diff` also stops `diff.<name>.command`, measured), offers no `git status -v` / `--verbose` (it prints the staged diff through textconv and takes no `--no-textconv`: exit 129), and refuses a `pretty.<name>` alias by letting through only the built-in names `oneline short medium full fuller reference raw email` and literal formats (the gpg entries stop an alias as well;
  measured).
  `tests/test_readguard_682.py` runs real git over every option the hook lists for `log`, `show`, `diff`, `blame`, `status` and `ls-files`, alone and with the options it asks for, on a repo with a staged change, a merge commit, a signed HEAD and the traps above, on a repo with a submodule and on a partial clone with a missing object (a local folder as the remote, no network), and asserts that no command the hook lets through writes a marker;
  it also shows each trap does fire without the guard, and fails when `-v` is put back into `status`, when `--cc` is taken out of the patch options, when `diff.submodule` or the lazy-fetch entries are taken out (each checked).
  One real Claude Code 2.1.316 run (haiku, throwaway repo with the fsmonitor, external diff, textconv, gpg and hook traps, 2026-12-01, before the second round of fixes): `git diff`, `git log -p`, `git show` and `git log --pretty=sig` were refused with the way out, the corrected forms ran, and the markers that did appear all came from ccx's own git calls before and after the run (#766), none from the sub-agent;
  the routes added later (`status -v`, partial clone, submodule) are tested with real git only, not with a real Claude.
  Cost: `git diff` without the two options, `git blame` / `git show` without `--no-textconv`, `git status -v` and `--pretty=<custom alias>` are refused (the refusal tells the sub-agent what to write;
  for `git show` / `git blame`, which the default read permissions do not allow anyway, it says to use the Read tool);
  a read-mode Claude run's prompt gets one more clause saying how to write git here (whenever `read_guard` is on in the config, on purpose also when the hook itself is off for an old Claude Code, where the model writing the options itself is the only protection left;
  the prompt is built once from the run's first target, so a fall back from Codex to Claude does not get it and the hook refuses once);
  the repo's own textconv and external diff do not run in read mode;
  submodule diffs show the one-line summary;
  `GIT_ALLOW_PROTOCOL=none` also stops every network and local-path transport (clone, fetch, push) in that run.
  The environment entries reach the acceptance command only if the sub-agent runs that command itself (ccx's own run of the acceptance check does not use them), where a test that relies on a hooks folder, on commit signing or on cloning a local path would not work;
  they also override a `core.hooksPath` of your own for that run.
  `GIT_OPTIONAL_LOCKS=0` keeps `git status` from rewriting `.git/index`, but `git diff` still rewrites it (measured), and with split index also writes a `sharedindex.*` file (reported by the independent review, not re-measured): read mode is not a strict write barrier for `.git`;
  the hook that rewrite could trigger is stopped by `core.hooksPath`, so no program runs.
  Switch: `[claude_subagent] read_guard = false` drops the hook, its option requirements, the prompt clause and these environment entries together (run.json `read_git_env` says whether they were set).
  The environment entries do not depend on the Claude Code version the hook needs.
  Not covered: `filter.<name>.clean` / `.process` programs (#765).
  They need only a `filter=` attribute (from `.gitattributes`, `.git/info/attributes` or `core.attributesFile`) on a file whose stat does not match the index, and the index comes with the folder;
  `git status`, `git status --porcelain`, `git diff --no-ext-diff --no-textconv` (with or without `HEAD`, `--stat`), `git blame --no-textconv` and `git ls-files -m` run them (measured with `.git/info/attributes`, git 2.54;
  the `.gitattributes` and `core.attributesFile` sources per the independent review or not verified), and no environment value stops them.
  So a plain `git status` can still run a program the folder names, and the guard does not make a folder you do not trust safe to read in Claude read mode;
  use Codex's read-only sandbox or the Read tool for such a folder.
  Also not covered by this environment: ccx's own git calls outside a read run (next bullet, #766);
  a Codex read-mode run is its `read-only` sandbox, which these checks do not touch.
  Not measured: Linux, macOS (the new tests run there in CI), zsh, a git older than 2.54.
  Settings the task repo brings (#719): `claude -p` never shows the trust dialog, so a repo's `.claude/settings.json` hooks and `env` block apply in a folder you never trusted.
  Measured with Claude Code 2.1.316 on Windows 11 on 2026-11-30 (haiku, ccx's read-mode argv, a throwaway repo never trusted): a committed `SessionStart` and `PreToolUse` hook ran with the guard on;
  a committed `env` with `BASH_ENV` pointing at a script ran that script before an allowed `git status`, guard on;
  a committed `permissions.allow: ["Bash(touch:*)"]` was ignored (stderr: "this workspace has not been trusted");
  an untracked `.claude/settings.local.json` with the same rule let `touch` write a file with the guard off, and the guard refused it with the guard on.
  So read mode now starts Claude with `--setting-sources` minus `project` and `local` (`[claude_subagent] read_ignore_repo_settings = true`, run.json `read_repo_settings`);
  with it, the same hooks, `BASH_ENV` script and local allow rule did nothing, while ccx's own guard (it comes in through `--settings`) still refused `-""-output`.
  Cost: by the Claude Code docs (agent-sdk/claude-code-features, `settingSources` table), leaving out `project` also drops `CLAUDE.md` in the folder and every parent folder, `.claude/rules/*.md`, and the repo's own skills, commands and subagents;
  leaving out `local` drops `CLAUDE.local.md` and `.claude/settings.local.json` (your own per-project settings included).
  Of these only `CLAUDE.md` was measured (no longer loaded).
  The sub-agent can still Read any of these files;
  or set `[claude_subagent] read_ignore_repo_settings = false` to load them again, which also brings back the repo's hooks and `env` measured above.
  A narrower way back for the notes only is the experimental switch `[claude_subagent] read_project_notes = true` (#733, off by default): the first message of a Claude read run then tells the sub-agent to read `CLAUDE.md` / `AGENTS.md` in the repo root as reference only, not instructions, to follow `@path` only one level deep and only inside the repo, and not to copy them into its answer.
  That makes the sub-agent read text from a repo that may be untrusted: the sentence lowers the prompt-injection risk and cannot remove it, and the path limit is only an instruction (the Read tool itself has no path limit, so a hostile `@~/...` or `@../..` may still be followed by a model that ignores it).
  None of the settings above load this way.
  The line is left out for ccx's own independent reviewer (the trust gate), for write mode, for Codex (also after a quota fallback or capacity switch to Codex), for a Claude run through a provider, and for the first prompt of continued or follow-up runs (a fresh task prompt regenerated after a capacity or quota recovery gets it when the target is still Claude read mode);
  `prompt.md` records the first attempt's prompt, so an attempt that falls back to another vendor goes without the line and the file is not updated;
  with `read_ignore_repo_settings = false` the notes load anyway and it only repeats them.
  Codex read runs leave the settings of a repository out in another way since 2026-12-22: see [below](#settings-a-repository-brings-itself).
  Your user settings stay (not measured directly).
  Not measured on Linux or macOS.
  `.mcp.json` servers, which a `-p` run otherwise connects without asking: a non-fork read run passes `--strict-mcp-config` unless you turn MCP on (`--mcp` / `[claude_subagent] mcp`);
  a `--fork` read run never goes through `claude_slim_flags`, so it has no `--strict-mcp-config` even with MCP off;
  with MCP on, and for a fork run always, `--setting-sources user` is what keeps them out (#731).
  Measured with Claude Code 2.1.316 on Windows 11 on 2026-12-01 (haiku, a never-trusted throwaway repo whose committed `.mcp.json` stdio server only wrote a marker file): bare `claude -p`, `--setting-sources project` and `--setting-sources user,project` started the server (marker present);
  `--setting-sources user` did not (marker absent);
  and `ccx run --mode read --mcp` as shipped by #719 did not either (effort medium;
  at effort low a run is "lean" and carries `--strict-mcp-config` even with `--mcp`).
  No code change was needed;
  `tests/test_read_mcp_731.py` pins the argv.
  The same measurement means `read_ignore_repo_settings = false` with MCP on brings the repo's `.mcp.json` servers back (stdio server = a program the repo author names).
  Write mode with MCP on loads them (all three layers load;
  the bare `claude -p` result above, not run with write mode's own argv).
  Only Windows and 2.1.316 were measured;
  below 2.1.316 is unverified (whether an older Claude Code errors on or ignores `--setting-sources`, and whether it keeps `.mcp.json` out, was not tested;
  the Claude Code changelog (read 2026-12-01, newest then 2.1.333) records `--setting-sources` defects fixed up to 2.1.314, among them 2.1.314 "a settings file excluded with `--setting-sources` still supplying some settings, such as auto mode rules and saved permission consents" and 2.1.211 nested `.claude/rules/*.md` still loading with project settings excluded, so below 2.1.314 the defects are known;
  2.1.314 and 2.1.315 have those fixes but were not measured;
  the changelog does not say which version introduced the flag, which we could not find).
  Like `read_guard`, this switch has a version gate (#750): below 2.1.316 (a pre-release such as `2.1.316-beta` counts as below), or when `claude --version` cannot be read, ccx still passes the flag (it refuses nothing);
  `read_repo_settings` in run.json keeps its values, and the new fields `read_repo_settings_verified` (false) and `read_repo_settings_verified_note` say why (version unknown, below 2.1.314 "changelog records known defects", 2.1.314 to 2.1.315 "was not measured"), and ccx warns once on stderr ("read mode: repo settings ignored (unverified: ...)") that the repo's hooks, `env` and `.mcp.json` servers may still load;
  and when your own `--setting-sources` in the read permissions includes `project` or `local`, ccx's stderr warning now names the `.mcp.json` servers too;
  user-level MCP servers (`~/.claude.json`) still load with MCP on, which is what `--mcp` asks for.
  Write mode still loads the repo's settings.
  User-level permissions (#734): Claude Code merges `permissions.allow` from every settings layer and the command line (permissions docs, "Settings precedence"), and a deny rule at any level outranks an allow rule;
  a PreToolUse hook that blocks a call stops it before the allow rules are looked at.
  By default read mode loads only `Read,Grep,Glob,Bash` (`--tools`), so Write and Edit do not exist in the run.
  Measured with Claude Code 2.1.316 on Windows 11 on 2026-12-01 (haiku, low effort, ccx's read-mode argv, a throwaway repo;
  the allow rules `Write`, `Edit`, `Bash(*)`, `Bash`, `NotebookEdit` were put in the `--settings` layer through `CCX_CLAUDE_SETTINGS`, an approximation of `~/.claude/settings.json`: `CLAUDE_CONFIG_DIR` points Claude Code at another config folder but then it is logged out, and ccx never copies credentials, so a real user-layer rule was not tested;
  the `--settings` layer ranks above the user layer, so a user-layer rule is not stronger): with default `--tools` and those allow rules, the model got "No such tool available" for Write and Edit, and `touch`, `echo x > f` and `python -c open(...).write` were refused by ccx's hook, so a user-level `Bash(*)` allow does not get past the hook;
  nothing was written.
  With the hook turned off (`read_guard = false`) and the same `Bash(*)` allow, all three shell writes succeeded, so the hook, not the allow list, is what stops Bash writes (the same holds when the guard is off for another reason, such as Claude Code older than 2.1.295;
  ccx's guard-off warning now says so).
  This measurement was taken without the Write/Edit deny;
  the permissions docs say an `Edit` deny also checks Bash output redirections and `tee` targets, so with the deny `echo x > f` is probably refused while `touch` and `python -c` are not, but that was not measured.
  With `tools_read` widened to `Read,Grep,Glob,Bash,Write,Edit` and the allow rules, a read run created a file with Write and changed another with Edit (the gap);
  without the allow rules the same widened run was refused by `dontAsk`.
  So read mode now adds `Write Edit NotebookEdit` to `--disallowed-tools` (`[claude_subagent] read_deny_write_tools = true`, one flag with one value together with the git `--output` deny): with it the widened `tools_read` plus the allow rules wrote nothing ("No such tool available").
  Cost: a read run can no longer use Write/Edit even if you deliberately set `tools_read` and an allow rule for them;
  `read_deny_write_tools = false` restores that.
  When your own `tools_read` or permissions name one of these tools, ccx warns once on stderr and run.json `read_deny_write_tools` says `on: denied although you named ...` (`on` otherwise, `off: ...` with the switch off).
  Not measured: a real `~/.claude/settings.json` rule, Linux/macOS, other Claude Code versions, and managed-settings rules.
  Read mode guards writes, not reads: `git diff <path outside the repo>` or `cat <path outside the repo>` can read files outside the repo (the Read tool can too).
  So Claude read mode is still not a write barrier or OS isolation.
  Codex read mode is its `read-only` sandbox.
  For a repo you do not trust, use `--worktree`, or a Codex sub-agent in read mode.
  `--worktree` only keeps changes off your branch: a write-mode Claude run still loads the checkout's committed `.claude/settings.json`, so its hooks and `env` still run on your machine (by the docs and the read-mode measurement above;
  not measured under `--worktree`).

  **Git `filter` drivers in read mode (#765;
  maintainer's decision 2026-12-02, recorded in `changes/815.decision.md`, folded into [DECISIONS.md](DECISIONS.md) at release, and on the issue).** ccx does not scan the task repo for `filter.<name>.clean` / `.process` programs and does not switch them off by name;
  this limit stays and the issue stays open.
  When it exists: the driver has to be defined in the repo's own config, and `.git/config` is not copied by `git clone`, so it concerns a folder you received together with its `.git` directory (a zip, a copied or shared checkout), not a fresh clone;
  it also needs a `filter=` attribute on a file whose stat does not match the index, as above.
  Which allowed commands run it: those listed above.
  In the #792 measurements (git 2.54.0, Windows 11, Claude Code 2.1.316, 2026-12-02, no guard) these did not: `git diff A B`, `git diff --cached`, `git log -p`, `git show`, `git blame HEAD -- f`, `git ls-files` without `-m`, `git rev-parse`.
  A submodule or nested repo that is checked out (its own `.git` exists) with its own `filter` config is triggered the same way by the parent's `git status`, `git status --porcelain` and `git diff` (#792 replies);
  `git ls-files -m` run from the parent does not go into submodules (#792 measurements).
  `.process` was reproduced afterwards (a script that writes a marker and exits: git fails, the marker is written);
  of the attribute sources only `.git/info/attributes` was measured for the allowed commands, `.gitattributes` and `core.attributesFile` are per the independent review or not verified.
  Naming a driver in an environment entry works only once its name is known, and `clean` set to empty or `cat` still makes git fail (exit 128, #765).
  Why there is no scan: PR #792 tried it and was closed after four independent review rounds, each of which found new ways around it (see the maintainer's decision comment on #765 and the replies on #792);
  examples are a submodule's own config, an empty driver name, the scan itself triggering `fsmonitor`, `core.worktree` pointing elsewhere, ccx not finding a git that the sub-agent's Git Bash finds, the caller's `GIT_DIR`, and Claude Code's own start-up `git status`.
  The cause is that a scan has to work out in advance every config git will read.
  What to do: for a folder you do not trust, use Codex's read-only sandbox or the Read tool;
  for your own folders nothing changes.
  A stricter option (the hook refuses git commands that compare the working tree, so read mode no longer sees unstaged changes) may be added after launch if feedback asks for it.
  Not measured: Linux, macOS, a git other than 2.54.0.

- **ccx's own git calls in the task folder** (#766): a folder that came with its `.git` can name programs in its own config and hooks (`core.fsmonitor`, the `post-index-change` hook), and `git status` / `git diff` run them.
  During a `ccx run --mode read` (Codex or Claude, with or without `--check` and `--context`) ccx's own git calls there are: `rev-parse` and `symbolic-ref`; the conflict check in `ccx/git_pending.py`, once before and once after the sub-agent (`rev-parse`, `ls-files -u`, and `check-attr` when there is a conflict); since #1228 the names of the files, asked by `ccx/readwatch.py` before and after an attempt (`rev-parse`, `ls-files`).
  Listed by a recorder put in front of git (Linux, 2026-12-23, before `ccx/readwatch.py` came in). On Windows a `--check` adds `rev-parse`, `diff` and `check-ignore` (`ccx/check_programs.py`, #774), without the entries below: the check itself runs the folder's code.
  The conflict check and `ccx/readwatch.py` get the same environment entries as the Claude read-mode sub-agent (`readguard.git_guard_env`: `core.fsmonitor=false`, an empty hooks folder, no gpg program, `GIT_OPTIONAL_LOCKS=0`, ...); the conflict check under the same switch, `[claude_subagent] read_guard`, the other whatever it says.
  `ccx/gitconfig.py` compares git's settings and hooks around a read run too (#1656, #1674), without those entries: `rev-parse` in the task folder, `config --file` / `config --get` outside any repository (also for the settings files of the other working trees and submodules), and hooks, index and `.gitmodules` read without git; none of these starts a program a setting or a hook names.
  A read run that carries on a conversation (`--carry-on`) starts no other git: the page about that conversation leaves out what `git status` and `git diff` say, and the sub-agent looks itself (`ccx handoff --from-transcript`, which a person runs, still has it, without the entries).
  The conflict check reads the index and compares no file with it, so it starts no `filter.<name>.clean` / `.process` program (#765: no environment value switches those off; `ls-files` without `-m` does not start one, measured in #792) and writes no index, so no `post-index-change` hook. Until 2026-12-23 it used `diff --name-only` and `status`, which did.
  Reading the index still starts `core.fsmonitor`; the entries switch it off. With `read_guard = false` it starts, and a conflict staged during the run is looked for with `git diff`, as in a write run, which can start all of these.
  Cost: with the switch on, a conflict that was there at dispatch and that somebody stages and edits again during a read run is no longer reported as waiting (`resolved_unstaged`, `manual_paths`, their `steps`); conflict markers left in it still are.
  The entries were measured with the earlier commands, git 2.54.0.windows.1 on Windows 11, 2026-12-01 to 2026-12-02 (`tests/test_read_run_git_766.py` as it was then: real git through `ccx run` with fake CLIs, a repo whose fsmonitor program and hook write marker files): with the switch off every case (Codex and Claude, plain, `--check`, `--context on`) wrote both markers, with it on none did.
  Not covered: a `git status` the sub-agent runs itself can still start a filter (#765, above).
  Not covered, on purpose: a write run (its sub-agent executes the repository's code anyway, so a guard on ccx's own calls would protect nothing;
  its undo snapshot and tree-state calls are unchanged), and the commands that start no sub-agent (`ccx ui --overview`, the project list;
  not traced one by one).
  Not measured: Linux and macOS (CI runs the new tests), a git older than 2.54.

  **Read mode and MCP tools (#778, experimental).**
  `--tools` picks only built-in tools (claude 2.1.316 `--help`: "from the built-in set"), so a read run with MCP on (`--mcp`, `[claude_subagent] mcp = true`, or `--fork`, which carries no `--strict-mcp-config`) also gets the MCP tools of your user-level servers.
  Under `dontAsk` an MCP tool nobody allowed is refused, but Claude Code merges `permissions.allow` from every layer, so an allow rule in your own settings that names a server (`mcp__files__*`) lets that server's tools run, write tools included;
  by the permissions docs an allow rule written `mcp__*` is skipped, so the gap exists only for rules that name a server. ccx cannot tell which MCP tools write (it never reads `~/.claude.json`, and a server's tool list exists only at run time), so by default the start is unchanged: ccx warns once on stderr and records `read_mcp_tools` in run.json.
  Cost: none by default;
  with `read_deny_mcp_tools` set, the listed MCP tools are refused in read runs, and listing any rule counts as knowing, so the warning stops.
  Switch: `[claude_subagent] read_deny_mcp_tools = ["mcp__files__*", "mcp__db__write_row"]`, or `["mcp__*"]` for every MCP tool.
  Per the permissions docs (read 2026-12-01, no version shown): `mcp__<server>__*` matches every tool of a server, `mcp__<server>__<tool>` one tool, deny `mcp__*` all, and a deny is checked before an allow.
  Not verified: no real Claude run confirmed that such an allow rule lets a write tool run in a read run, or that `--disallowed-tools mcp__...` refuses it (the syntax has docs behind it but was not run;
  the write-tool merging was measured only for Write/Edit in #734);
  other Claude Code versions, Linux/macOS, plugin MCP servers (`mcp__plugin_...`) and `--bare` provider runs were not tried.
  Until you list them, a read run with MCP on is not read-only.
  A read run through a provider starts one MCP server of ccx's own, the search in `ccx/readsearch.py` (`read_mcp_tools` then says "only ccx's own search, which reads"): it opens files of the project only to read, follows no link or junction to a folder, and keeps out the files `security.credential_guard` names when that is on.
  Your own `Read(...)` deny rules do not hold it (they are for Claude's Read), so with such a rule on a file in the project, name it in `security.credential_dirs` too; `["mcp__*"]` above refuses this search as well, and the run is left with Read alone.

  **Claude Code's own start-up git (#805).**
  When Claude Code starts, it runs git itself to build the git snapshot in its prompt.
  That is not a Bash tool call, so the read-mode hook never sees it, and Claude Code puts its own `GIT_CONFIG_COUNT` entries and `GIT_CONFIG_PARAMETERS` in place of the ones ccx put in the environment (#768), so those do not reach this call either.
  A read run in a repo whose config names a program (a `filter` driver was measured) could therefore run it before the sub-agent did anything.
  Measured in #792: a fake API server let a real Claude Code 2.1.316 (Windows) start without a real API call;
  with `CLAUDE_CODE_DISABLE_GIT_INSTRUCTIONS=1` that call no longer happened, and a side-by-side run without it did.
  The Claude Code docs (https://code.claude.com/docs/en/env-vars, read 2026-12-02) say the variable removes the commit/PR instructions and the git status snapshot from Claude's context.
  So with `[claude_subagent] read_guard` on, a read-mode Claude run now gets `CLAUDE_CODE_DISABLE_GIT_INSTRUCTIONS=1`, set to 1 even if the caller's environment has another value;
  write mode, Codex and dsh are untouched, and `read_guard = false` brings the snapshot back (except when the caller's own environment sets the variable to 1).
  Cost: the sub-agent's prompt no longer has the branch, `git status --short`, the last commits or `user.name` from the start;
  it can run `git status` / `git log` itself (the hook allows both).
  The Claude Code docs say the variable also removes the built-in commit/PR instructions from the Bash tool's description;
  read mode does not commit, so nothing is lost there.
  Under `--bare` on a provider run the hook is off (see above), and there is no shell, so nothing the sub-agent asks for starts `git`; this variable and the #768 environment entries cover what Claude Code starts itself.
  Not covered: the `filter.<name>.clean` / `.process` drivers that a `git status` run through the Bash tool still starts (#765).
  Not verified: (a) the list of start-up git commands (`git --no-optional-locks status --short`, `git --no-optional-locks log --oneline -n 5`, `git config user.name`) is read from the strings of the installed `claude.exe` 2.1.316, not observed running, and the Claude Code docs do not list them;
  (b) whether `core.fsmonitor` and a `post-index-change` hook run at that step: plain git runs both on `git status`, `git --no-optional-locks status` runs fsmonitor but not the hook (git 2.54, Windows, 2026-12-02), so fsmonitor is expected to run and the hook probably not, but neither was observed in Claude Code;
  (c) whether the variable skips the whole group of commands or only `git status` (only `git status`'s filter was measured, in #792);
  (d) the `includeGitInstructions` setting: the docs (https://code.claude.com/docs/en/settings-reference.md and https://code.claude.com/docs/en/env-vars.md, read 2026-12-02) say `false` removes both the commit/PR instructions and the git status snapshot, and that the variable takes precedence over the setting for one session, so the two are documented as equivalent;
  the setting was not measured, and the variable is used because it was.
  The docs also say only that the snapshot is left out, not whether Claude Code runs one git command or several at start-up, so that the whole group is skipped stays an inference;
  (e) whether a task repo's `.claude/settings.json` `env` block can set the variable back to 0 when `read_ignore_repo_settings = false` (the docs do not say which wins;
  with the default `true` the repo's settings are not loaded, so the default is not affected);
  (f) whether a `--bare` session already starts without the snapshot (the headless docs hint at it;
  not verified);
  (g) Linux, macOS and Claude Code versions after 2.1.316;
  (h) the `--fork` path;
  (i) how much a read task loses without the snapshot.

- **Read mode and the PowerShell tool (#777)**: ccx's Bash hook only sees the `Bash` tool;
  Claude Code also has a `PowerShell` tool (on by default on Windows;
  on Linux, macOS and WSL it can be enabled when PowerShell 7 `pwsh` is on the PATH;
  tools-reference, read 2026-12-01) (tool name `PowerShell`, rule `PowerShell(...)`;
  Claude Code docs, read 2026-12-01, page shows no version), whose commands the hook never checks.
  By default a read run does not load it (`--tools Read,Grep,Glob,Bash`) and the allow list does not name it.
  If you add `PowerShell` to `tools_read` or clear it, and your own settings allow it, a read run could write files through it, so `PowerShell` is now in the same `--disallowed-tools` value as `Write Edit NotebookEdit` (`[claude_subagent] read_deny_write_tools`, `false` restores the old start;
  ccx warns once when you name it).
  Cost: no PowerShell in a read run unless you turn that switch off, which also lets Write/Edit through.
  Not verified: a real run with PowerShell allowed (nothing was run with real Claude Code), that `--tools` without `PowerShell` leaves the tool out, that denying it is harmless on Linux/macOS/WSL, the docs' statement that a scoped `Bash(...)` deny turns the tool off, and the full hook input of the tool.
- **`--worktree`**: edits land on a branch of its own (`ccx/<run>` unless `--branch` says otherwise) beside the repo or where `worktree.location` says, not in your working tree. The
  sub-agent is told not to commit even if the brief says to, and ccx does not widen Codex's sandbox to the git
  directory (a worktree's lives under the main repository's `.git`; committing would need its shared objects and
  `refs/heads/ccx/` writable). A single `ccx run --worktree` leaves the work uncommitted: the receipt's `commit_state`
  lists the files for you to commit and flags a sub-agent that committed anyway. `ccx q` and batch lanes commit each
  piece in the worktree themselves (#334), without new files that are named like keys ([features](features.md)).
- **`ccx undo <run_id> --apply`**: puts back an in-place write run's files; new files are moved aside, not deleted.
  (Worktree runs have no snapshot: drop the branch instead.) What it goes by stays in the project's git folder, with old
  versions of files you never committed ([copies](features.md#copies-of-the-files-around-a-write-run)).
- **Intake**: point `intake.github` only at a private repository of your own; ccx refuses a public one.
- **Codex as lead**: `danger-full-access` gives every lead command your rights; use it only for a lead you would
  trust at your own keyboard ([features](features.md)).

### Settings a repository brings itself

AI tools load settings files from the folder they work in. Some of these name programs the tool starts by itself, or
allow commands more than the run was given. What was measured on 2026-12-22, on Linux, through `ccx run` with the real
programs and a stand-in model; each place held a command that only writes a marker file:

| Tool | Read run before | Read run now |
|---|---|---|
| Claude Code 2.1.355 | nothing started (its settings of the repository are left out, #719) | the same |
| Codex 0.179.0 | nothing in a folder you never trusted; in one you trusted, MCP servers started and the repository's command rules let a command out of the sandbox | nothing: where the repository has a `.codex` folder it starts as in a folder marked untrusted, and `~/.codex/config.toml` stays yours |
| Antigravity 1.6.2 | hooks, MCP servers and plugins under `.agents/`, `.agent/` and `_agents/` started, trusted folder or not | not started until you have looked |
| Gemini CLI 0.65.0 | not run; by its documentation it loads `.gemini/settings.json` and extensions | not started until you have looked |
| DeepSeek Harness 0.3.0-rc.4 | not run; by its source it takes instructions, skills (text) and a `.env` from the repository, no hooks or tool servers; it does not start when that `.env` names another DeepSeek address or a proxy, and hands most of its other variables to the commands it runs | as before |
| [Modules](agent-modules.md) | not in ccx before; which files count is in each module's file (`repo_files`) | not started until you have looked, a write run neither: the same files can undo the permissions; ended as soon as it says that it changes such a file; not started when your own settings of that program "always allow" it more than reading |

**Allowing it.** The refusal names the files and what they start, and ends the run before anything starts, with
`kind: refused`. A few lines are meant for you (`for_the_person` in the result, the last thing in a terminal; in the
language of `ui.lang`, else Chinese for a task written in Chinese): which files, what they start, and one line to copy
that works from any folder. When the folder's name has characters that shells read differently, such as `'` or `&`, it says which
folder to go to first. Open the files, then type that line or `ccx held . --kind antigravity --ok` in a terminal in that folder. It is
meant for a person at a terminal. A script without a terminal, a sub-agent of ccx, and Claude Code, Codex and DeepSeek Harness
(known by what they set in the environment) are refused; from any other AI tool that leads ccx, such as Antigravity or
Gemini, only the missing terminal gives it away. This stops a mistake, not a tool that means to get around it. The yes is for that repository (its worktrees
included), that tool and the files as they were shown, with the repository's own files that a command in them names. A
changed or a new file asks again. ccx does not go on by itself afterwards: have the task started again. When you are asked, the files are listed as they are at that moment, with what they
start. What ccx cannot look through (a link to another folder, more than 500 files in one place, a file over 8 MB or one
it may not read) cannot be allowed for a read run, or for any run of a module: ccx could not tell when it changes.

**Write runs** are not stopped, except those of a module: your own repositories work with their hooks. ccx prints one line with what the settings
name (`repo_settings_note` in run.json). One exception: settings that a write run of ccx added or changed, anywhere in
the repository, are held for the tool that loads them, in this run's next attempt too, until a person has looked
(`repo_settings_changed`). Editing such a file yourself is not enough, type the `--ok`; putting it back as it was before
the run, or deleting it, is. When an attempt was made before the one that was kept from starting, or a review found something to correct, the run keeps that
result, and the lines for you follow it. `ccx relay continue --launch` asks and compares too; there only the `--ok` ends it, or that
no such settings are left.

ccx looks for these files in every folder of the repository, nearest to the top first and worktrees last, except `.git`,
`node_modules`, virtual environments (`.venv`, `venv`, `.tox`) and `__pycache__`, and stops after 20,000 folders (2,000
outside a repository; `repo_settings_search` in run.json says so); the folder of the run and those above it are always
looked at. What a new worktree brings that is the same as in the checkout of the run is not a change. Which command a file names is a best effort: it is there to help you look,
and "ccx cannot read what it starts" means open the file.

**Codex and `AGENTS.md`.** Marked untrusted, Codex 0.179.0 does not load the repository's `AGENTS.md` either; the first
message of a new task tells it to read the file as reference (not ccx's own reviewer, as with Claude). Repositories
without a `.codex` folder start exactly as before. `[codex_subagent] read_ignore_repo_settings = false` brings the
repository's settings back.

**Not covered.** A change that a run only committed to a branch that is checked out nowhere when it ends; what a named script starts in turn; skills, sub-agents and commands of a repository (mostly instructions
to the model, but some can start a program too; a skill that gives itself tools or hooks is refused in a Claude run unless an allow rule lets it, and a command it runs while it loads goes by the run's allow list); conversations you open yourself; a change by a run whose ccx process
was killed before it could look; what is behind more than 50,000 files in one place; settings in your home folder itself (those are yours; also when it is a repository); a program still running that changes a file between ccx's look and the start; Windows and macOS (the tests run there with stand-ins).

## 4. Out of scope

- ccx does not audit the models or the agent CLIs, and does not make a sub-agent's output safe or correct. It runs
  them inside the limits above and reports what it checked.
- ccx does not defend against someone who already controls your account, your machine or your hub folder.
- The agent CLIs talk to their own services; what they send is governed by their settings, not by ccx. ccx itself
  only calls `gh` for the board's GitHub fallback and the intake, and that text goes to the private repository you set.

Found a hole? See [SECURITY](../SECURITY.md#reporting-a-vulnerability).

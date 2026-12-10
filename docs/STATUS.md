# Status

English · [中文](STATUS.zh.md) · updated 2026-12-10 · main is at `df142cf8`; **0.8.2 is on PyPI** (tag `v0.8.2`; `pip index versions relayline` on 12-10 lists 0.8.2 and 0.6.0); main has 115 commits after that tag (`git rev-list --count v0.8.2..df142cf8`), **not published**; the GitHub Release page still stops at 0.7.0 (`gh release list`, 12-10)

**Last real run (real CLI and model, not fakes) found in the repository: 2026-12-01**, Claude Code 2.1.316 (haiku, Windows), read-mode measurements; in them `ccx run --mode read --mcp` did not start the repo's `.mcp.json` server ([threat model](threat-model.md)). **Furthest end to end: 2026-11-29**, hand-triggered relay, both directions to a receipt with `ccx`'s own check passing ([demo](relay-demo.md)). Checked again on 12-10 (`docs/`, `changes/`, merged PR bodies since 12-09; issue comments not searched in full, this machine's ledger not read): no newer run of `ccx` with a model. The 12-02 measurements (#792) ran a real Claude Code against a fake API and are not counted. A [#930](https://github.com/SUPERD6/relayline/issues/930) comment records OpenAI's plugin (not `ccx`) running a review on 12-09; not counted.

One page for hand-off, maintained by the lead. History: [archive](STATUS-archive.md);
changes: [CHANGELOG](../CHANGELOG.md) + [per-PR notes](../changes/README.md); plan: [ROADMAP](ROADMAP.md) (tracker [#528](https://github.com/SUPERD6/relayline/issues/528)).

## Now

**What you can do today (0.8.2 from PyPI):** let Claude Code, Codex or DeepSeek hand a task to another, with a check you chose that `ccx` runs itself, a receipt, a ledger row, shared context and memory, resumable runs. A manual relay across vendors (default off, experimental): a packet saved by hand carries the goal and an explicit `--check`; a new lead is started by hand (#625). It is **not** a natural quota event: **real quota events recorded so far: 0.** Install is checked on Linux and macOS in CI with fake CLIs only (#624).

**Merged since the last update** (12-09 and 12-10 UTC, `git log 7ff744dd..df142cf8`; not in 0.8.2; **no real Claude or Codex run for any of it**); the default changes are under Decisions:

- **undo and page:** a file behind a link is no longer moved or written through, `undo` refuses or uses a new folder (#953, #958); some damaged records no longer crash it (#948, #965); `ccx ui` says "Partly undone" and names the files (#970; two kinds of partial undo still show as "Undone", #969).
- **way, review, batch, queue:** `ccx stop` on any `ccx way` step starts nothing after it (#938); `way` reads `[review] max_diff_chars` (#937); a review brief says when the task was cut (#939); `batch` and `q add --plan` warn about plan fields they do not use (#940, #947).
- **check, hooks, usage:** Windows orphan processes end with a timed-out or stopped check (#966); a failing long-conversation hint no longer drops the turn's other output (#968); compressed Codex sessions are counted as unread, still not read (#960).
- **security:** two more paths no longer pass other vendors' logins (#952).
- **help and docs:** advanced sections in four commands' `-h` (#951), a [docs index](README.md) and the two missing keys (#946), one main entry for duplicated ones (#962). Tests and eval scripts: #945, #956, #957, #967.

**Merged 12-05 to 12-08, also not in 0.8.2:** other vendors' logins removed from sub-agents (default on, #918, #914, #915), `way` and `stop` fixes, shorter help, a codex-plugin-cc line in `doctor` ([list, and older ones](STATUS-archive.md#statusmd-as-of-2026-12-08-moved-here-on-2026-12-10)).

**Results** (all earlier): shared context and memory passed; cheap-first is **Unknown**, the floor not tested. Figures, defaults and the evidence table: [archive](STATUS-archive.md#statusmd-as-of-2026-12-04-moved-here-the-same-day); map: [map](map.md).

## Decisions and constraints in force

- **Decided 2026-12-08** (the maintainer):
  - The one-line pipeline ([#917](https://github.com/SUPERD6/relayline/issues/917)) may be built: not used unless asked for, experimental, no check command required; the plan is the issue's "定稿版第 3 版" comment; all six PRs (decided 12-09), **not before 12-13**.
  - Live beside OpenAI's codex-plugin-cc, do not move onto it ([#930](https://github.com/SUPERD6/relayline/issues/930)).
  - Security and bug fixes: do not restrict too tightly at the start, leave a way out. Slim down while adding ([#919](https://github.com/SUPERD6/relayline/issues/919)). (Both relayed by the lead.)
- **`ccx undo` leaves what appeared or changed after the run ended** (listed in `left_alone`; without a usable end record, as before; agreed 2026-12-03, #884); the run's own change to such a file is then named NOT UNDONE. It copies tracked files before putting them back (#869) and refuses on a tracked path that became a folder (#872) or has a non-folder above it (#899). Exceptions: [archive](STATUS-archive.md#statusmd-as-of-2026-12-05-moved-here-on-2026-12-08).
- **Default or behaviour changes merged 12-09/10** (rows in `changes/*.decision.md`):
  - `ccx undo <first run>` also undoes a resume whose chain broke only because of new untracked files; no switch (#942; maintainer agreed 12-05). Cost: it now also reaches what another session wrote while that resume ran (new files moved aside, tracked files copied then put back); writes by another session *during* a run cannot be told apart from its own.
  - On Windows a timed-out or stopped check ends its whole process tree, build daemons it started included; no switch (#966; maintainer approved 12-10).
  - `relay continue --launch` and a custom provider with no `env` table lose other vendors' logins; `security.env_pass` / `env_scrub = false` are the way out (#952; classed as a security fix by the lead on the maintainer's 12-05 decision for the same switch; the maintainer agreed 12-10 to the behaviour change on these two paths, relayed by the lead; **the six costs in its decision file are not confirmed one by one**).
  - No decision row: `undo` now refuses to move a new file out of a linked folder (#953).
- **12-03 defaults:** `ccx resume` / `--seat` exit 3 while another live run has just claimed the session (#882); a model the account can't use and the price table does not rate fails, exit 2 (#883); the long-conversation hint's gap doubles (#881). Limits: [archive](STATUS-archive.md#statusmd-as-of-2026-12-05-moved-here-on-2026-12-08).
- **Claude read mode is narrower, still not a write barrier** (#761, #767, #795, #768, #803, #806). Open: `git` filter drivers still run (#765, documented limit); user-level MCP tools that write are not denied by default (#778, opt-in `read_deny_mcp_tools`); #805, #777 not verified on real runs; `git --output` (#650, real fix #706). `[claude_subagent] read_guard` is **not in the published 0.8.2**.
- **Spend lines — ask the maintainer first** in either case: (a) more than $15 per group **and** more than $50 per preregistration (both together); (b) more than $450 cumulative. Source: the three-layer plan the maintainer approved (2026-11-25), relayed by the lead. The $450 cap is hard, and at $380 the lead stops and reports ([ROADMAP](ROADMAP.md) "Budget": about $119 spent by 11-30).
- Pushing, merging and releasing permissions, testing on a shared machine, default changes, reporting security problems: [AGENTS](../AGENTS.md).

## Acceptance checklist

A feature counts as done when each of these is reported on its own:
1. **Tests pass**, including one that fails without the change.
2. **CI is green:** the PR's required checks (`ci-ok`, `personal-data`), then main's run after the merge.
3. **Independent review** by a fresh agent that did not write it; every finding answered.
4. **Real environment: run or not run.** If run, the CLI version and what was run; if not, say so and call it experimental. Fake-CLI tests do not count.

## Next three

1. **Pipeline ([#917](https://github.com/SUPERD6/relayline/issues/917)):** six PRs, A to F, not before 12-13; gives way to launch work.
2. **Follow-ups of the 12-09/10 fixes** (order suggested, the lead decides): undo records (#964, #969), checks (#959, #963), hooks (#972, #971); then #924 and #888.
3. **Rest of the no-behaviour-change slimming ([#919](https://github.com/SUPERD6/relayline/issues/919)):** declare each settable key and its allowed values in one place.

Dated [ROADMAP](ROADMAP.md) items stand: first real quota event (#526, #541; if none by 12-20 the validation post waits), newcomer walkthrough (#555), validation post 12-22 (#554), signal gate 01-09, public launch 2027-01-19.

## How sure we are (short)

- **real (Windows, logged-in CLIs):** delegation both ways, check/review, stop/resume/accounting, archiving, DeepSeek lead, discuss, board, shared-context A/B and round 2, hc1/pg3b/hc2, batch/worktrees/undo, non-ASCII paths/hidden consoles, Codex hooks, temporary Claude marketplace install, hand-triggered relay both ways. Claude Code 2.1.316 (11-30/12-01): read-mode changes #715, #730, #767; #768 only with real git 2.54, not through a real Claude Code run. Undo, stop, check and resumed-cost behaviour changed since 12-01 has not been re-run with a model.
- **fake CLI / engineering only** (some with real git and real local processes): everything merged since 12-05, quota ordering and relay, seats, roles, dashboard, receipt display, stall detection, worktree base, routing reasons, evaluation scripts, the Linux/macOS install walkthrough (#624), `no_cwd_exe` (#760), the #727 PATH lookup (Windows, Python 3.11.9 only). The Codex-side credential guard is partly real (`codex-cli 0.164.0`, fake secret files).
- **not verified:** anything merged since 12-05 on a real Claude or Codex run; #966 on other Windows versions or a busy machine; whether real hosts show the hint's stderr line (#968); codex-plugin-cc beyond one `/codex:review` (rescue, transfer, cancel not run); concurrent real Codex/Claude writes (#854, #882); the 12-03 default changes and #899; #853's allow rule on a real Claude; #805 (`--fork`, Linux/macOS, later versions); a real run with an MCP server (#778) or PowerShell allowed (#777); real quota events; Linux/macOS live runs (#706, #650); Claude Code older than 2.1.316 in read mode; Gemini CLI; Codex desktop `say --now`; GitHub Codex plugin install; live quota-stop reassignment; macOS keychain readiness; the benefit of every switch other than shared context and memory, cheap-first (group B) and the floor ([#705](https://github.com/SUPERD6/relayline/issues/705)): **Unknown**; the fat-context cell (smoke only, $2.347, diagnostic).
- **main's tests** (`gh run list --branch main --workflow tests`, 12-10 23:49Z): completed up to `74adff89` / `d4e60c17` passed; the four newer commits' runs were queued or running. Flaky tests to watch: #916, #944 (cause inferred), #950; each has a fix merged; none recurred in the main runs completed after its fix, up to `d4e60c17` (same command and time; PR runs not checked).
- **known issues (97 open, 12-10 23:49Z):**
  - undo, page: #888, #891, #892, #874, #896, #897, #898, #901, #964, #969.
  - sessions, routing, hooks: #878, #879, #886 (continue races, not reproduced), #885, #887, #842, #971, #972.
  - run, check, state: #800, #801, #824, #825, #826, #827, #829, #832, #835, #837, #840, #843, #852, #941, #959, #963, #977; config: #975, #976; `way`: #924; usage: #904, #961.
  - security: #650, #706, #751, #765, #774, #777, #778, #805, #845, #954.
  - cost and evaluation: #771, #776, #789, #791, #807, #811, #814, #818, #819, #823, #844; docs: #808; site page looks: #973 (suggestions, not scheduled).
  - tracking: #528, #540 (this page), #541, #544, #526; the rest are roadmap tasks and features. Limit: the evaluation task sets are Windows-biased, not a sample of all Python projects.

### Pending personal verification

- (2026-12-05) Do the newcomer walkthrough from PyPI with pipx, the plugin and `ccx setup` (#555; only a coding agent has done it so far, about 1 min 08 s, a lower bound).
- (2026-12-05) Read and post the validation post (#554, target 12-22); decide whether a GitHub Release is made for 0.8.2 and when to upload the next version to PyPI (once, before launch).
- (2026-12-05) Quota relay: the StopFailure hook works on a simulated event (2026-11-10) and the hand-triggered run (2026-11-29) reached a receipt both ways; whether a real limit in the desktop app fires it is Unknown until one happens ([docs/relay.md](relay.md)).
- (2026-12-05) Real Claude Code on Linux or macOS, including zsh, for read mode (#706, #650): needs a machine you have. The merged #761 runs the inputs the check allows through bash and zsh on Linux/macOS in tests, but not real Claude Code.
- (2026-12-05) Decide the budget for the formal fat-context diagnostic ($15–25, after launch) and whether to run the floor comparison after launch.
- (2026-12-05) Decide whether to set `PYTHONUTF8=1` (Windows, #335) and whether to run the live Codex credential-guard check with your own `~/.codex` (#289/#352; adds lasting ACLs there).
- (2026-11-18) Pick 2–3 projects to start real use of ccx (stage 2).
- (2026-12-09, not urgent) codex-plugin-cc is installed and `/codex:review` ran once ([#930](https://github.com/SUPERD6/relayline/issues/930) comments); try `/codex:rescue` once, needed before `ccx` adds a check to work the plugin sent (rescue is named in the second 12-09 comment there; [ROADMAP](ROADMAP.md) says only "a real trial").
- (2026-12-09) Go through the six costs of #952 one by one (second row of `changes/952.decision.md`); the behaviour change on its two paths was agreed on 12-10 (relayed by the lead).
- (2026-12-10) Decide #954: should a custom provider with no `env` table also get `--bare` / Codex apps and plugins off.

# Status

English · [中文](STATUS.zh.md) · updated 2026-12-27 · checked through [60c4b8a1e](https://github.com/SUPERD6/relayline/commit/60c4b8a1ebff479230857eec0c557a50f6150323)

**Dec 27, real run on Windows.** On `b4081ee64`, ccx sent a read-only task to Antigravity and received a reply.
The receipt said `UNVERIFIED`. This run did not establish automatic wake-up, a takeover during a write or an independent check.

One page for hand-off, maintained by the lead. History: [archive](STATUS-archive.md);
changes: [CHANGELOG](../CHANGELOG.md) + [per-PR notes](../changes/README.md); plan: [ROADMAP](ROADMAP.md) (tracker [#528](https://github.com/SUPERD6/relayline/issues/528)).

## Now

- **Available.** Delegate work, run selected checks and inspect receipts and the ledger. Manual relay remains experimental and off by default.
- **On main.** The queue rejects dependency cycles ([#2173](https://github.com/SUPERD6/relayline/pull/2173)). The workbench marks incomplete usage and time totals ([#2181](https://github.com/SUPERD6/relayline/pull/2181)).
  The quick start explains first-write approval, the uninstall preview and local acceptance ([#2170](https://github.com/SUPERD6/relayline/pull/2170)).
  These are source changes. See the [checks on main](https://github.com/SUPERD6/relayline/actions/workflows/test.yml?query=branch%3Amain).
- **Quota relay.** The Dec 23 switch between assistants happened before the first write and lacked independent review.
  A mid-write relay is still unverified. [#541](https://github.com/SUPERD6/relayline/issues/541) carries forward the reconciliation work from [#526](https://github.com/SUPERD6/relayline/issues/526).
  The validation post ([#554](https://github.com/SUPERD6/relayline/issues/554)) still has no date.
- **Evaluations.** Shared context and memory met their round-two criteria. Arm B (cheap-first) was interrupted and
  remains Unknown. The floor comparison was deferred. See the [roadmap](ROADMAP.md) and [results](map.md).

## Next three

1. Follow a task from project selection to startup and review. Check the target, visibility during startup and
   the next action when findings remain ([#2174](https://github.com/SUPERD6/relayline/issues/2174), [#2167](https://github.com/SUPERD6/relayline/issues/2167), [#2175](https://github.com/SUPERD6/relayline/issues/2175)).
2. Check a named starting branch ([#2176](https://github.com/SUPERD6/relayline/issues/2176)) and a single follow-up while the job is busy ([#2179](https://github.com/SUPERD6/relayline/issues/2179)).
   Check for omissions and duplicates after restart.
3. Track delivery, reading and explicit acceptance separately, with reasons for blocked handoffs ([#1499](https://github.com/SUPERD6/relayline/issues/1499)).
   Pin the versions and acceptance criteria before comparing outcomes.

## Acceptance checklist

A feature counts as done when each of these is reported on its own:
1. **Tests pass**, including one that fails without the change.
2. **CI is green:** the PR's required checks (`ci-ok`, `personal-data`), then main's run after the merge.
3. **Independent review** by a fresh agent that did not write it; every finding answered.
4. **Real environment: run or not run.** If run, the CLI version and what was run; if not, say so and call it experimental. Fake-CLI tests do not count.

## Decisions and constraints in force

- **Decided 2026-12-08** (the maintainer):
  - The one-line pipeline ([#917](https://github.com/SUPERD6/relayline/issues/917)) may be built: not used unless asked for, experimental, no check command required; the plan is the issue's "定稿版第 3 版" comment; all six PRs (decided 12-09), **not before 12-13**.
  - Live beside OpenAI's codex-plugin-cc, do not move onto it ([#930](https://github.com/SUPERD6/relayline/issues/930)).
  - Security and bug fixes: do not restrict too tightly at the start, leave a way out. Slim down while adding ([#919](https://github.com/SUPERD6/relayline/issues/919)). (Both relayed by the lead.)
- **Decided 2026-12-11** (the maintainer):
  - `ccx report`, `ccx stats --summary`, the `ccx lead` list and `ccx trial report` count Codex's compressed old sessions **by default**; off with `CCX_ZSTD_DECODER=none`; experimental; no new option (#904, option 1, PR #1028; the 12-11 comment on #904). Cost: a 30- or 90-day window can show more tokens and AE$ than before; the first run after upgrading can be slow, later runs read a cache but still price every request one by one, so with a long history they stay somewhat slower than before; the slow-read notice waits for the first result; with a Node too old, results already cached are still counted and each file left unread is reported as not read in full (so a trial run whose lead file is one is `unmeasured`), unlike `none`. A Node that does not pass the built-in two-frame check counts as no decoder (the decoder walks zstd frames itself, because the CI Node 22.23.5 read only the first frame; #995 decision row). Evidence: the decision file says engineering checks only; the one read-only run is from the body of PR #1028.
  - On Linux, processes a timed-out or stopped check started that left its process group are **reported, not ended**: only a count in the check's tail (it can be too low: a process that dropped the mark or cannot be read is missed), pids and start times in `tree_job` in its record; no switch, since nothing is ended (#959, option 1 of 3, PR #1024). Not chosen: ending them (a process a service manager started on someone else's behalf can carry the same mark) and docs only. macOS unchanged; Linux behaviour is checked in CI only (PR #1024 body).
- **`ccx undo` leaves what appeared or changed after the run ended** (listed in `left_alone`; without a usable end record, as before; agreed 2026-12-03, #884); the run's own change to such a file is then named NOT UNDONE. It copies tracked files before putting them back (#869) and refuses on a tracked path that became a folder (#872) or has a non-folder above it (#899). Exceptions: [archive](STATUS-archive.md#statusmd-as-of-2026-12-05-moved-here-on-2026-12-08).
- **Default or behaviour changes merged 12-09 to 12-11** (rows in `changes/*.decision.md`):
  - `ccx undo <first run>` also undoes a resume whose chain broke only because of new untracked files; no switch (#942; maintainer agreed 12-05). Cost: it now also reaches what another session wrote while that resume ran (new files moved aside, tracked files copied then put back); writes by another session *during* a run cannot be told apart from its own.
  - On Windows a timed-out or stopped check ends its whole process tree, build daemons it started included; no switch (#966; maintainer approved 12-10).
  - `relay continue --launch` and a custom provider with no `env` table lose other vendors' logins; `security.env_pass` / `env_scrub = false` are the way out (#952; classed as a security fix by the lead on the maintainer's 12-05 decision for the same switch; the maintainer agreed 12-10 to the behaviour change on these two paths, relayed by the lead; **the six costs in its decision file are not confirmed one by one**).
  - No decision row: `undo` now refuses to move a new file out of a linked folder (#953).
  - `ccx undo` refuses the whole undo when its own untracked list is unusable; it goes on when only a later run's list is unreadable (this second half: maintainer approved 12-10, relayed by the lead; the first half has no such note in its decision file); cost: on Linux a run whose own list holds a non-UTF-8 name still cannot be undone (#964, #982; PR #985).
  - `undo.json` untracked lists now hold real names; a run that spans the upgrade (older ccx starts, this one resumes or ends) with non-ASCII or leading-space untracked files may be judged "changed" once, with an empty chain gap (#980, PR #1004).
  - A check's output pipes are read by ccx's own threads; after ccx gives up, Windows drains to EOF keeping nothing and POSIX closes within 0.2 s as before; the "may still be running" note follows a `gave_up` flag, and a reader error is raised, not reported as giving up (#963, PR #984).
  - `delegate.user_words` / `review.contract_diag` accept only the usual on/off words; a value already saved as `true` stays `true` (#975, PR #986). `mem compact` keeps damaged lines; `ccx reply` refuses a parent with no sender (PR #989). Hook errors go to `ccx/hook-errors.jsonl`, always on, no switch (#971, PR #990). A memory topic with a ccx marker is refused, line breaks in it become spaces, empty becomes `general` (#1010, #1021, PR #1022).
- **12-03 defaults:** `ccx resume` / `--seat` exit 3 while another live run has just claimed the session (#882); a model the account can't use and the price table does not rate fails, exit 2 (#883); the long-conversation hint's gap doubles (#881). Limits: [archive](STATUS-archive.md#statusmd-as-of-2026-12-05-moved-here-on-2026-12-08).
- **Claude read mode is narrower, still not a write barrier** (#761, #767, #795, #768, #803, #806). Open: `git` filter drivers still run (#765, documented limit); user-level MCP tools that write are not denied by default (#778, opt-in `read_deny_mcp_tools`); #805, #777 not verified on real runs; `git --output` (#650, real fix #706). `[claude_subagent] read_guard` is **not in the published 0.8.2**.
- **Spend lines — ask the maintainer first** in either case: (a) more than $15 per group **and** more than $50 per preregistration (both together); (b) more than $450 cumulative. Source: the three-layer plan the maintainer approved (2026-11-25), relayed by the lead. The $450 cap is hard, and at $380 the lead stops and reports ([ROADMAP](ROADMAP.md) "Budget": about $119 spent by 11-30).
- Pushing, merging and releasing permissions, testing on a shared machine, default changes, reporting security problems: [AGENTS](../AGENTS.md).

<details><summary>Historical snapshot with Dec 11 notes and later corrections</summary>

English · [中文](STATUS.zh.md) · updated 2026-12-11 · main is at `4eb433c4`; **0.8.2 is on PyPI** (tag `v0.8.2`; `pip index versions relayline` on 12-11 lists 0.8.2 and 0.6.0); main has 151 commits after that tag (`git rev-list --count v0.8.2..4eb433c4`), **not published**; the GitHub Release page still stops at 0.7.0 (`gh release list`, 12-11)

**Last real run (real CLI and model, not fakes) found in the repository: 2026-12-01**, Claude Code 2.1.316 (haiku, Windows), read-mode measurements; in them `ccx run --mode read --mcp` did not start the repo's `.mcp.json` server ([threat model](threat-model.md)). **Furthest end to end: 2026-11-29**, hand-triggered relay, both directions to a receipt with `ccx`'s own check passing ([demo](relay-demo.md)). Checked again on 12-11 (`docs/`, `changes/`, merged PR bodies since 12-10; issue comments not searched in full, this machine's ledger not read): no newer run of `ccx` with a model. One new read-only measurement of one command: the body of PR #1028 records `ccx stats --summary` run once on one machine's real Codex session directory (320 compressed sessions all read, 40.0 s, then 14.8 s from the cache, the second figure measured before #1031 was merged and not re-measured on real files since); it is not a run of `ccx` with a model, so the dates above stand. The 12-02 measurements (#792) ran a real Claude Code against a fake API and are not counted. A [#930](https://github.com/SUPERD6/relayline/issues/930) comment records OpenAI's plugin (not `ccx`) running a review on 12-09; not counted. This page is as of 12-11, apart from the real quota limit of 2026-12-23, added later, with what waits for it.

**What you can do today (0.8.2 from PyPI):** let Claude Code, Codex or DeepSeek hand a task to another, with a check you chose that `ccx` runs itself, a receipt, a ledger row, shared context and memory, resumable runs. A manual relay across vendors (default off, experimental): a packet saved by hand carries the goal and an explicit `--check`; a new lead is started by hand (#625). It is **not** a natural quota event. **Recorded so far: one job that ccx moved to another vendor at a real quota limit, and none of a lead's own conversations.** The one (2026-12-23, Windows, main, not in 0.8.2): Antigravity's weekly quota was used up, ccx gave the job to Claude Code, and Claude Code finished it. No file had been written yet, and the review was Claude Code reading its own work, so not an independent one. A real limit in the middle of writing is not verified. Install is checked on Linux and macOS in CI with fake CLIs only (#624).

**Merged since the last update** (12-11 UTC, `git log ee868d7d..4eb433c4`, 35 commits; not in 0.8.2; **no real Claude or Codex run for any of it**, apart from the one read-only measurement above); the default changes are under Decisions:

- **Compressed Codex sessions (#904, experimental):** `ccx report`, `ccx stats --summary`, the `ccx lead` list and `ccx trial report` now read them, with a cache, when the machine can decode zstd (Python 3.14+ or Node 22.15+) (#995 decoder, #1028 wiring); `trial report` says how many files it could not read in full (#1036); dsh's compressed sessions are read by zstd frame, a bad frame is counted (#1013, for #994); `ccx doctor` (and the health check of `ccx setup`) now starts Node once without any session file, waits at most 8 s, and says whether it can read zstd (#1042); when a Node fails its own check in a later batch, usage already read in the process is still counted, and the closing note of `report` / `trial report` then says "could not be read in full" instead of "were not read" (#1041); the routing file is looked up once per call, 90k requests take about 2 s instead of 15 s (#1031).
- **Damaged or odd log and session lines no longer break commands:** lines cut at `\n` only, so U+2028 and the like no longer split a record (#1009, #1025, #1014, #1027); a cut-off or non-UTF-8 last line costs only that line (#1001, #1014, #1027) and a new record no longer sticks to it (#996); a very deeply nested line (#1035); a bad board or memory record no longer fails `say`, `mem add` and others (#989); a bad record no longer drops the rest of a hook batch (#981); `mem compact` seq and topic names (#1032, #1022); a pending wake notice is written atomically (#998); `lead --hint` reads hook input as UTF-8 (#999); the project overview reads the end of a long journal (#1012).
- **undo and file names:** names are read with `-z` / as bytes, so a leading space, U+2028, a CR or a non-ASCII name is recorded and compared as it is (#1004, #1015, #1020); `undo` no longer unquotes a name twice or misreads old `quotepath=false` records (#1029, #1038, #1040); an unusable untracked list is refused before any file is touched (#985); `ccx ui` shows "Partly undone" for a failed copy-back and for a `git add`ed new file (#988).
- **check, hooks, config, CI:** a check's output is read by ccx's own threads and kept when ccx gives up waiting (#984); on Linux a timed-out or stopped check reports processes it started that still run, and does not end them (#1024); a swallowed hook error is counted and `ccx doctor` shows it (#990); `delegate.user_words` / `review.contract_diag` set to false are no longer stored as true (#986); one declaration per settable key (#983, no behaviour change); CI `test` job limit 90 to 120 minutes (#1008).

**Merged 12-05 to 12-10, also not in 0.8.2:** other vendors' logins removed from sub-agents (default on, #918, #914, #915), `way` and `stop` fixes, shorter help, a codex-plugin-cc line in `doctor`; on 12-09/10 undo and page fixes, Windows check cleanup, a docs index ([12-09/10 list](STATUS-archive.md#statusmd-as-of-2026-12-10-moved-here-on-2026-12-11); [12-05 to 12-08, and older](STATUS-archive.md#statusmd-as-of-2026-12-08-moved-here-on-2026-12-10)).

**Results** (all earlier): shared context and memory passed; cheap-first is **Unknown**, the floor not tested. Figures, defaults and the evidence table: [archive](STATUS-archive.md#statusmd-as-of-2026-12-04-moved-here-the-same-day); map: [map](map.md).

</details>

<details><summary>Earlier next steps, checks and issue inventory</summary>

1. **Pipeline ([#917](https://github.com/SUPERD6/relayline/issues/917)):** six PRs, A to F, not before 12-13; gives way to launch work.
2. **What is left of #904** (compressed Codex sessions): `find_session` reading compressed sessions for hand-offs needs its own plan; the `codex_parent` shape assumption is looked at together with [#1026](https://github.com/SUPERD6/relayline/issues/1026); the other readers of compressed files (`skillstats`, `recover`, `reqstats`). [#919](https://github.com/SUPERD6/relayline/issues/919) stays open: #983 did "each settable key declared in one place"; no go-ahead is recorded here for its other items.
3. **Waiting for the maintainer to decide:** #888 (the terminal `ccx undo --apply` does not refuse an undo of a running run), #924 (`way` solo total leaves out the first round), #954 (custom provider with no `env` table: `--bare`, Codex apps and plugins), #976 (`config set` range check for number keys).

Dated [ROADMAP](ROADMAP.md) items stand, except the validation post's date: first real quota event (#526, #541; not met by 12-20, so the validation post waits), newcomer walkthrough (#555), validation post (#554, planned for 12-22; no date now, looked at again once a limit in the middle of writing has been verified too and a new version is released), signal gate 01-09, public launch 2027-01-19. The quota event is still open: one happened on 2026-12-23 and another vendor finished the job, but no file had been written yet and the review was not independent. It counts when a limit is met in the middle of writing, another vendor finishes the work and the review is independent.

## How sure we are (short)

- **real (Windows, logged-in CLIs):** delegation both ways, check/review, stop/resume/accounting, archiving, DeepSeek lead, discuss, board, shared-context A/B and round 2, hc1/pg3b/hc2, batch/worktrees/undo, non-ASCII paths/hidden consoles, Codex hooks, temporary Claude marketplace install, hand-triggered relay both ways. Claude Code 2.1.316 (11-30/12-01): read-mode changes #715, #730, #767; #768 only with real git 2.54, not through a real Claude Code run. Undo, stop, check and resumed-cost behaviour changed since 12-01 has not been re-run with a model.
- **fake CLI / engineering only** (some with real git and real local processes): everything merged since 12-05, including all of the 35 commits after the 12-10 page, which ran only on fake CLIs and automated tests; one exception, read-only: #1028's `ccx stats --summary` on one machine's real Codex sessions (320 compressed files, Node v26.14.0, Windows 11; PR #1028 body). Also quota ordering and relay, seats, roles, dashboard, receipt display, stall detection, worktree base, routing reasons, evaluation scripts, the Linux/macOS install walkthrough (#624), `no_cwd_exe` (#760), the #727 PATH lookup (Windows, Python 3.11.9 only). The Codex-side credential guard is partly real (`codex-cli 0.164.0`, fake secret files).
- **not verified:** anything merged from 12-05 to 12-11 on a real Claude or Codex run; #1041 and #1042 on a real Node (fake Node only; PR bodies); #1028 on `report`, `lead` and `trial report` with real files, on the 90-day window, and on corrupt, cut-off, over-limit or timed-out real files; #1024 on a real Linux machine (CI only; containers, WSL, old kernels not run); #966 on other Windows versions or a busy machine; whether real hosts show the hint's stderr line (#968); codex-plugin-cc beyond one `/codex:review` (rescue, transfer, cancel not run); concurrent real Codex/Claude writes (#854, #882); the 12-03 default changes and #899; #853's allow rule on a real Claude; #805 (`--fork`, Linux/macOS, later versions); a real run with an MCP server (#778) or PowerShell allowed (#777); a real quota limit of a lead's own conversation; Linux/macOS live runs (#706, #650); Claude Code older than 2.1.316 in read mode; Gemini CLI; Codex desktop `say --now`; GitHub Codex plugin install; live quota-stop reassignment beyond the one of 2026-12-23, and in the middle of writing; macOS keychain readiness; the benefit of every switch other than shared context and memory, cheap-first (group B) and the floor ([#705](https://github.com/SUPERD6/relayline/issues/705)): **Unknown**; the fat-context cell (smoke only, $2.347, diagnostic).
- **main's tests** (`gh run list --branch main --workflow tests --limit 30`, 12-11 20:41Z): of the 30 newest runs, the 28 completed ones passed, back to `b3c743cc` (12-11 04:10Z) and up to `3c5f0a94`; the run for `e1365780` (#1042) was still running and the one for `4eb433c4` (#1041) was queued; none of the 30 failed or was cancelled. The flaky-test issues #916, #944, #950 and #893 are all closed, and none of those 28 runs failed; PR runs not checked.
- **known issues (94 open, `gh issue list --state open --limit 500`, 12-11 20:41Z):**
  - undo, page: #888, #891, #892, #874, #896, #897, #898, #901, #982.
  - sessions, routing, hooks: #878, #879, #886 (continue races, not reproduced), #885, #887, #842.
  - run, check, state: #800, #801, #824, #825, #826, #827, #829, #832, #835, #837, #840, #843, #852, #941; config: #976; `way`: #924; usage: #904, #961; reading logs and sessions: #1023, #1026, #1037; eval: #1006.
  - security: #650, #706, #751, #765, #774, #777, #778, #805, #845, #954.
  - cost and evaluation: #771, #776, #789, #791, #807, #811, #814, #818, #819, #823, #844; docs: #808; site page looks: #973 (suggestions, not scheduled).
  - tracking: #528, #540 (this page), #541, #544, #526; the rest are roadmap tasks and features. Limit: the evaluation task sets are Windows-biased, not a sample of all Python projects.

</details>

### Pending personal verification

<details><summary>Earlier requests for personal verification. Check each item for updates.</summary>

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
- (2026-12-11) Decide #924: `ccx way`'s total should include the reviews and fix rounds it started, or a field should give the whole chain's cost; whether the meaning of the existing `usd` changes needs a decision first (issue text).
- (2026-12-11) Decide #976: tightening `config set` checks (number ranges, uniform type errors) makes values that could be saved before get refused; it is a behaviour change to decide key by key (issue text).
- (2026-12-11) Decide #888: should the terminal `ccx undo --apply` refuse to undo a run that is still running, or only print a prominent warning.
- (2026-12-11) Decide whether CI gets a Python 3.14 cell (the #904 comments record "not decided"); today the Python 3.14 route of the compressed-session decoder has no CI.

</details>

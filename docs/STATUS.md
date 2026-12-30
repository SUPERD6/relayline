# Status

English · [中文](STATUS.zh.md) · updated 2026-12-30 · checked through [60c4b8a1e](https://github.com/SUPERD6/relayline/commit/60c4b8a1ebff479230857eec0c557a50f6150323)

**0.8.2 is still the published version** (PyPI, tag `v0.8.2`; no GitHub Release for it). Main is 2,490 commits past that tag
at `60c4b8a1e` ([compare](https://github.com/SUPERD6/relayline/compare/v0.8.2...60c4b8a1e)): **none of it is published**.

**Last real run reported: Dec 27, Windows.** On `b4081ee64`, ccx sent a read-only task to Antigravity and received a reply.
The receipt said `UNVERIFIED`. This run did not establish automatic wake-up, a takeover during a write or an independent check.
Its Antigravity version and its record were not found (looked on Dec 30 in `docs/`, `changes/` and the issues and PRs that
name Antigravity or that commit; the ledger of that computer was not read). The only source is the author of this page
([#2207](https://github.com/SUPERD6/relayline/pull/2207)), so do not build on it before it is run again with the version noted.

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
3. Finish [#1499](https://github.com/SUPERD6/relayline/issues/1499). On main `ccx handoff --ack` records that a handoff was read, accepted or blocked,
   with the reason, and `--wake` (off by default) leaves a notice for the next turn of a Claude Code or Codex session; it does not wake an idle window. A reply over
   MCP never counts as accepted ([MCP handoff](mcp-handoff.md)). Still to do: a run between two real clients; so far only automated tests.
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

## How sure we are

- **Run for real (Windows, signed-in CLIs), on main after 0.8.2:** Claude Code and Antigravity took over from each other after a
  sudden stop, three small jobs each way, cut off on purpose, and Claude Code finished one job after Antigravity met its real quota
  limit (Dec 23, `a43cb6ab`; [decision](../changes/crash-fallback-on.decision.md)). Antigravity did read-only reviews and a few small
  write tasks ([features](features.md), "Antigravity CLI"). Older real runs, some with versions: [archive](STATUS-archive.md#statusmd-as-of-2026-12-11-moved-here-on-2026-12-30).
- **Fake CLIs, tests and CI only:** what is named under "On main" above (#2170, #2173, #2181), and the two large rounds of fixes before it
  (#2147, #2161; their PR bodies say "not run against a real CLI"). Passing tests say nothing about how good the work of a real agent is.
- **Not verified, as last written down** (Dec 23 and 24): a quota limit in the middle of writing; Claude Code's limit handed to Antigravity;
  a fix round or a resume after a takeover; Codex after a sudden stop. Already listed on Dec 11: Claude Code and Codex with an account on
  Linux or macOS. The leading conversation itself was never handed over at its own real quota limit (recorded: 0 times). Cheap-first and the floor: **Unknown**.
- **Not looked through for this page:** every PR merged between Dec 11 and Dec 27. One that is not named here is not thereby verified.

Known issues: [open issues](https://github.com/SUPERD6/relayline/issues).

### Pending personal verification

Asked for between Nov 18 and Dec 11, no answer found here. In full: [archive](STATUS-archive.md#statusmd-as-of-2026-12-11-moved-here-on-2026-12-30).
Of that list #888, #924 and #954 are closed (Dec 30).

- (11-18) Pick 2 to 3 projects for real use of ccx.
- (12-05) Newcomer walkthrough from PyPI (#555). Validation post (#554), a GitHub Release for 0.8.2, the date of the next upload.
- (12-05) Whether a real limit in the desktop app fires the relay hook. Real Claude Code on Linux or macOS in read mode.
- (12-05) Budget of the fat-context diagnostic, and whether to run the floor comparison. `PYTHONUTF8=1` (#335). The live Codex login-file check with your own `~/.codex` (#289, #352; it adds lasting ACLs there).
- (12-09) Try `/codex:rescue` once (#930). Go through the six costs of #952.
- (12-11) Decide #976 (range checks in `config set`), and whether CI gets Python 3.14.

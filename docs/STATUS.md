# Status

English · [中文](STATUS.zh.md) · updated 2026-12-05 · main is at `6f29ea26`; **0.8.2 is on PyPI** (tag `v0.8.2`; `pip index versions relayline` on 2026-12-04 lists 0.8.2 and 0.6.0); main has 78 commits after that tag, **not published**; the GitHub Release page still stops at 0.7.0

**Last real run (real CLI and model, not fakes) found in the repository: 2026-12-01**, Claude Code 2.1.316 (haiku, Windows), read-mode measurements; in them `ccx run --mode read --mcp` did not start the repo's `.mcp.json` server ([threat model](threat-model.md)). **Furthest end to end: 2026-11-29**, hand-triggered relay, both directions to a receipt with `ccx`'s own check passing ([demo](relay-demo.md)). Searched on 2026-12-05: `docs/`, `changes/`, and commit messages and merged PR bodies since 12-02; issue comments were not searched in full and this machine's ledger was not read. The 12-02 measurements (#792) ran a real Claude Code against a fake API and are not counted.

One page for hand-off, maintained by the lead. History: [archive](STATUS-archive.md);
changes: [CHANGELOG](../CHANGELOG.md) + [per-PR notes](../changes/README.md); plan: [ROADMAP](ROADMAP.md) (tracker [#528](https://github.com/SUPERD6/relayline/issues/528)).

## Now

**What you can do today (0.8.2 from PyPI):** let Claude Code, Codex or DeepSeek hand a task to another, with a check you chose that `ccx` runs itself, a receipt, a ledger row, shared context and memory, resumable runs. A manual relay across vendors (default off, experimental): a packet saved by hand carries the goal and an explicit `--check`; a new lead is started by hand (#625). It is **not** a natural quota event: **real quota events recorded so far: 0.** Install is checked on Linux and macOS in CI with fake CLIs only (#624).

**On main, not yet in 0.8.2** (main items only; details and limits in `changes/*.md`): the four default changes and the read-mode items below; `ccx undo --apply` refuses before touching anything when something above a tracked path it would put back is no longer a real folder (#899). Runs: busy-session continue, `ccx stop` and receipts, check handling and labels, input-file BOM, `task-checkpoint` hardening (#854, #831, #863, #865, #866, #868, #830, #802, #853, #862, #859, #797, #799). Cost and speed (#790, #812, #846, #822, #820, #877, #876, #875, #816). Windows no longer searches the current directory for programs (#752, #763; check commands only with `[check] no_cwd_exe`, **default off**, #760); `ccx run` stops early on a missing named file (#716).

**Results** (all earlier): shared context and memory passed; cheap-first is **Unknown**, the floor not tested. Figures, defaults and the evidence table: [archive](STATUS-archive.md#statusmd-as-of-2026-12-04-moved-here-the-same-day); map: [map](map.md).

## Decisions and constraints in force

- **`ccx undo` leaves what appeared or changed after the run ended** (listed in `left_alone`; without a usable end record, as before; agreed 2026-12-03, #884). The run's own change to a file edited later is then not undone (named NOT UNDONE). Exceptions: a new file the run made is still moved aside with later edits, a tracked file deleted afterwards is restored, and if git has dropped the end snapshot changed tracked files are put back (copied first). It also names files that are not the run's, copies tracked files before putting them back (#869), and refuses when a tracked path became a folder (#872).
- **Decided, not implemented** (2026-12-05, [#890](https://github.com/SUPERD6/relayline/issues/890)): undoing the first run also undoes, by default and with no switch, a resumed run whose chain broke only because of new untracked files; not one that already has a hard verdict or was merged. After #880.
- **Other 12-03 defaults:** `ccx resume` / `--seat` exit 3 while another live run has just claimed the session (#882; two explicit resumes at once can still miss each other; `ccx run --bg --seat` still prints `started`, exits 0, leaves a `refused` record). A model the account can't use and the price table does not rate fails (exit 2, kind `model`; #883, `dsh` unchanged, #885). The long-conversation hint's gap doubles; background-task notices and ccx's pushed messages get none (#881).
- **Claude read mode is narrower, still not a write barrier:** repo settings not loaded, only listed commands pass a pre-run guard (#761), write tools and PowerShell denied by default (#767, #795), repo git hooks and programs off (#768, #803), start-up git snapshot off (#806). Open: `git` filter drivers still run (#765, documented limit, #815); user-level MCP tools that write are not denied by default (#778, opt-in `read_deny_mcp_tools`); #805, #777 not verified on real runs; `git --output` (#650, real fix #706). `[claude_subagent] read_guard` is **not in the published 0.8.2**.
- **Spend lines — ask the maintainer first** in either case: (a) more than $15 per group **and** more than $50 per preregistration (both together); (b) more than $450 cumulative. Source: the three-layer plan the maintainer approved (2026-11-25), relayed by the lead. The $450 cap is hard, and at $380 the lead stops and reports ([ROADMAP](ROADMAP.md) "Budget": about $119 spent by 11-30).
- Pushing, merging and releasing permissions, testing on a shared machine, default changes: [AGENTS](../AGENTS.md).

## Acceptance checklist

A feature counts as done when each of these is reported on its own:
1. **Tests pass**, including one that fails without the change.
2. **CI is green:** the PR's required checks (`ci-ok`, `personal-data`), then main's run after the merge.
3. **Independent review** by a fresh agent that did not write it; every finding answered.
4. **Real environment: run or not run.** If run, the CLI version and what was run; if not, say so and call it experimental. Fake-CLI tests do not count.

## Next three

1. **#880 (in progress):** `ccx undo` can both restore and move aside the same file; the backup is overwritten and the current content is lost. #890 follows it.
2. **#828 plan B (planning):** `ccx stop` also interrupts the process tree of a running check; not implemented.
3. **#845 (being verified):** is there a regression test that keeps one vendor's login from being sent to another's endpoint.

Dated [ROADMAP](ROADMAP.md) items stand: first real quota event (#526, #541; if none by 12-20 the validation post waits), newcomer walkthrough (#555), validation post 12-22 (#554), signal gate 01-09, public launch 2027-01-19.

## How sure we are (short)

- **real (Windows, logged-in CLIs):** delegation both ways, check/review, stop/resume/accounting, archiving, DeepSeek lead, discuss, board, shared-context A/B and round 2, hc1/pg3b/hc2, batch/worktrees/undo, non-ASCII paths/hidden consoles, Codex hooks, temporary Claude marketplace install, hand-triggered relay both ways. Claude Code 2.1.316 (11-30/12-01): read-mode changes #715, #730, #767; #768 only with real git 2.54, not through a real Claude Code run. Undo, stop and resumed-cost behaviour changed since 12-01 has not been re-run for real.
- **fake CLI / engineering only:** quota ordering and relay, seats, roles, dashboard, receipt display, stall detection, worktree base, routing reasons, evaluation scripts, the Linux/macOS install walkthrough (#624), `no_cwd_exe` (#760), the `#727` PATH lookup (Windows, Python 3.11.9 only). The Codex-side credential guard is partly real (`codex-cli 0.164.0`, fake secret files).
- **not verified:** concurrent real Codex/Claude writes (#854, #882); the 12-03 default changes and #899 on a real Claude or Codex run; #853's allow rule on a real Claude; #805 (`--fork`, Linux/macOS, later versions); a real run with an MCP server (#778) or PowerShell allowed (#777); real quota events; Linux/macOS live runs (#706, #650); Claude Code older than 2.1.316 in read mode; Gemini CLI; Codex desktop `say --now`; GitHub Codex plugin install; live quota-stop reassignment; macOS keychain readiness; the benefit of every switch other than shared context and memory, cheap-first (group B) and the floor ([#705](https://github.com/SUPERD6/relayline/issues/705)): **Unknown**; the fat-context cell (smoke only, one dev task, $2.347, diagnostic).
- **known cost of #884:** the two-step undo (#890); writes by another session *during* a run cannot be told apart.
- **known issues (open, 2026-12-05):**
  - undo: #880 data loss; #890 broken chain; #888, #891, #892, #874, #896, #897, #898, #900, #901, #902.
  - sessions, routing, hooks: #879, #886 (continue races, not reproduced), #885, #889, #887, #878, #842.
  - run, check, state: #826, #827, #828, #852, #832, #800, #801, #824, #825, #829, #835, #837, #840, #843; usage: #904 (compressed Codex sessions not read).
  - security: #650, #706, #751, #765, #774, #777, #778, #805, #845.
  - cost and evaluation: #771, #776, #789, #791, #807, #811, #814, #818, #819, #823, #844; docs, tests, CI: #808, #893, #903.
  - tracking: #528, #540 (this page), #541, #544, #526; other roadmap tasks in [ROADMAP](ROADMAP.md). Limit: the evaluation task sets are Windows-biased, not a sample of all Python projects.

### Pending personal verification (2026-12-05)

- Do the newcomer walkthrough from PyPI with pipx, the plugin and `ccx setup` (#555; only a coding agent has done it so far, about 1 min 08 s, a lower bound).
- Read and post the validation post (#554, target 12-22); decide whether a GitHub Release is made for 0.8.2 and when to upload the next version to PyPI (once, before launch).
- Quota relay: the StopFailure hook works on a simulated event (2026-11-10) and the hand-triggered run (2026-11-29) reached a receipt both ways; whether a real limit in the desktop app fires it is Unknown until one happens ([docs/relay.md](relay.md)).
- Real Claude Code on Linux or macOS, including zsh, for read mode (#706, #650): needs a machine you have. The merged #761 runs the inputs the check allows through bash and zsh on Linux/macOS in tests, but not real Claude Code.
- Decide the budget for the formal fat-context diagnostic ($15–25, after launch) and whether to run the floor comparison after launch.
- Decide whether to set `PYTHONUTF8=1` (Windows, #335) and whether to run the live Codex credential-guard check with your own `~/.codex` (#289/#352; adds lasting ACLs there).
- Pick 2–3 projects to start real use of ccx (stage 2; 2026-11-18).

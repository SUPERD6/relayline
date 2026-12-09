# Status

English · [中文](STATUS.zh.md) · updated 2026-12-08 · main is at `7ff744dd`; **0.8.2 is on PyPI** (tag `v0.8.2`; `pip index versions relayline` on 2026-12-08 lists 0.8.2 and 0.6.0); main has 92 commits after that tag (`git rev-list --count v0.8.2..7ff744dd`), **not published**; the GitHub Release page still stops at 0.7.0

**Last real run (real CLI and model, not fakes) found in the repository: 2026-12-01**, Claude Code 2.1.316 (haiku, Windows), read-mode measurements; in them `ccx run --mode read --mcp` did not start the repo's `.mcp.json` server ([threat model](threat-model.md)). **Furthest end to end: 2026-11-29**, hand-triggered relay, both directions to a receipt with `ccx`'s own check passing ([demo](relay-demo.md)). Searched on 2026-12-05: `docs/`, `changes/`, and commit messages and merged PR bodies since 12-02; issue comments were not searched in full and this machine's ledger was not read. The 12-02 measurements (#792) ran a real Claude Code against a fake API and are not counted. On 2026-12-08 the notes and bodies of the PRs merged since were checked: no newer run with a model.

One page for hand-off, maintained by the lead. History: [archive](STATUS-archive.md);
changes: [CHANGELOG](../CHANGELOG.md) + [per-PR notes](../changes/README.md); plan: [ROADMAP](ROADMAP.md) (tracker [#528](https://github.com/SUPERD6/relayline/issues/528)).

## Now

**What you can do today (0.8.2 from PyPI):** let Claude Code, Codex or DeepSeek hand a task to another, with a check you chose that `ccx` runs itself, a receipt, a ledger row, shared context and memory, resumable runs. A manual relay across vendors (default off, experimental): a packet saved by hand carries the goal and an explicit `--check`; a new lead is started by hand (#625). It is **not** a natural quota event: **real quota events recorded so far: 0.** Install is checked on Linux and macOS in CI with fake CLIs only (#624).

**Merged 2026-12-05 to 12-08, not in 0.8.2** (each reviewed independently and tested with fake CLIs or fake values only, apart from #918's one offline `codex features list`; the 12-08 merges show as 12-09 UTC on GitHub):

- A native sub-agent no longer starts with other vendors' login variables (#918, for #909; **default on**, `security.env_pass` lets names through, `security.env_scrub = false` turns it off). Likewise a provider run (#915) and a Qwen lead's endpoint and key (#914).
- `ccx way` stops, and no longer reports done, when a build or fix round did not finish (#926, for #920); a step of unknown cost is no longer counted as $0 and the total is marked as a floor (#925, for #922).
- `ccx stop` ends a running check and baseline run (#912); `ccx undo` no longer overwrites its own backup of a file it both restores and moves aside (#913).
- Model names the code needs are read from `[tiers]`, same result with the shipped table (#929); shorter help: first screen 15 → 13 commands, experimental entries marked, overlapping ones point to each other, no command or option removed or changed (#927).
- `ccx doctor` says which to use for what when OpenAI's codex-plugin-cc is installed (#931, first step of #930).
- CI and tests only: a closing-keyword check (#906); a flaky Windows test (#932, for #916).
- With a task over 2000 characters the `ccx way` acceptor now sees the whole plan too (#935, for #921; merged last of these).

**Also on main since 0.8.2:** the 12-03 defaults and read-mode items below, and earlier run, cost, speed and Windows fixes ([list](STATUS-archive.md#statusmd-as-of-2026-12-05-moved-here-on-2026-12-08)).

**Results** (all earlier): shared context and memory passed; cheap-first is **Unknown**, the floor not tested. Figures, defaults and the evidence table: [archive](STATUS-archive.md#statusmd-as-of-2026-12-04-moved-here-the-same-day); map: [map](map.md).

## Decisions and constraints in force

- **Decided 2026-12-08** (the maintainer):
  - The one-line pipeline ([#917](https://github.com/SUPERD6/relayline/issues/917)) may be built: not used unless asked for, experimental, no check command required; the plan is the issue's "定稿版第 3 版" comment; implementation **not before 12-13**.
  - Live beside OpenAI's codex-plugin-cc, do not move onto it ([#930](https://github.com/SUPERD6/relayline/issues/930)).
  - Security and bug fixes: do not restrict too tightly at the start, leave a way out. Slim down while adding ([#919](https://github.com/SUPERD6/relayline/issues/919)). (Both relayed by the lead.)
- **`ccx undo` leaves what appeared or changed after the run ended** (listed in `left_alone`; without a usable end record, as before; agreed 2026-12-03, #884); the run's own change to such a file is then named NOT UNDONE. It copies tracked files before putting them back (#869) and refuses on a tracked path that became a folder (#872) or has a non-folder above it (#899). Exceptions: [archive](STATUS-archive.md#statusmd-as-of-2026-12-05-moved-here-on-2026-12-08).
- **Decided, not implemented** (2026-12-05, [#890](https://github.com/SUPERD6/relayline/issues/890)): undoing the first run also undoes, by default and with no switch, a resumed run whose chain broke only because of new untracked files; not one with a hard verdict or already merged. #880, which it waited for, is merged.
- **Other 12-03 defaults:** `ccx resume` / `--seat` exit 3 while another live run has just claimed the session (#882); a model the account can't use and the price table does not rate fails, exit 2 (#883); the long-conversation hint's gap doubles (#881). Limits: [archive](STATUS-archive.md#statusmd-as-of-2026-12-05-moved-here-on-2026-12-08).
- **Claude read mode is narrower, still not a write barrier** (#761, #767, #795, #768, #803, #806). Open: `git` filter drivers still run (#765, documented limit, #815); user-level MCP tools that write are not denied by default (#778, opt-in `read_deny_mcp_tools`); #805, #777 not verified on real runs; `git --output` (#650, real fix #706). `[claude_subagent] read_guard` is **not in the published 0.8.2**.
- **Spend lines — ask the maintainer first** in either case: (a) more than $15 per group **and** more than $50 per preregistration (both together); (b) more than $450 cumulative. Source: the three-layer plan the maintainer approved (2026-11-25), relayed by the lead. The $450 cap is hard, and at $380 the lead stops and reports ([ROADMAP](ROADMAP.md) "Budget": about $119 spent by 11-30).
- Pushing, merging and releasing permissions, testing on a shared machine, default changes, reporting security problems: [AGENTS](../AGENTS.md).

## Acceptance checklist

A feature counts as done when each of these is reported on its own:
1. **Tests pass**, including one that fails without the change.
2. **CI is green:** the PR's required checks (`ci-ok`, `personal-data`), then main's run after the merge.
3. **Independent review** by a fresh agent that did not write it; every finding answered.
4. **Real environment: run or not run.** If run, the CLI version and what was run; if not, say so and call it experimental. Fake-CLI tests do not count.

## Next three

1. **Pipeline ([#917](https://github.com/SUPERD6/relayline/issues/917)):** six PRs, not before 12-13; the three fixes it waited for are merged; gives way to launch work.
2. **More slimming that changes no behaviour ([#919](https://github.com/SUPERD6/relayline/issues/919)):** every settable key on the advanced page, a docs index page, an advanced section in the help of `route`, `propose`, `way`, `handoff`, settable keys declared in one place.
3. **Queued known issues:** #890 (decided above), #923 (`ccx stop` on the other `ccx way` steps), #910 (no credential clean-up in `relay continue` and some custom providers; read from code) with #845 (still open; the check it asked for was posted on 12-05 and #910 is the gap left); then #924, #900, #902, #911.

Dated [ROADMAP](ROADMAP.md) items stand: first real quota event (#526, #541; if none by 12-20 the validation post waits), newcomer walkthrough (#555), validation post 12-22 (#554), signal gate 01-09, public launch 2027-01-19.

## How sure we are (short)

- **real (Windows, logged-in CLIs):** delegation both ways, check/review, stop/resume/accounting, archiving, DeepSeek lead, discuss, board, shared-context A/B and round 2, hc1/pg3b/hc2, batch/worktrees/undo, non-ASCII paths/hidden consoles, Codex hooks, temporary Claude marketplace install, hand-triggered relay both ways. Claude Code 2.1.316 (11-30/12-01): read-mode changes #715, #730, #767; #768 only with real git 2.54, not through a real Claude Code run. Undo, stop and resumed-cost behaviour changed since 12-01 has not been re-run for real.
- **fake CLI / engineering only:** everything merged 12-05 to 12-08 above, quota ordering and relay, seats, roles, dashboard, receipt display, stall detection, worktree base, routing reasons, evaluation scripts, the Linux/macOS install walkthrough (#624), `no_cwd_exe` (#760), the `#727` PATH lookup (Windows, Python 3.11.9 only). The Codex-side credential guard is partly real (`codex-cli 0.164.0`, fake secret files).
- **not verified:** the 12-05 to 12-08 changes on a real Claude or Codex run; codex-plugin-cc (conclusions come from reading its README and source, v1.0.6, 2026-12-08; not installed or run); whether #932 cured the flaky test (#916): it failed once more on main at `0ec938e6`, before the fix (same test, windows 3.13), and of the main test runs after the fix `dcae11ee` and `f12cc9f3` passed while `28bb442e`, `63c037b2`, `7ff744dd` had not finished (12-08); concurrent real Codex/Claude writes (#854, #882); the 12-03 default changes and #899 on a real run; #853's allow rule on a real Claude; #805 (`--fork`, Linux/macOS, later versions); a real run with an MCP server (#778) or PowerShell allowed (#777); real quota events; Linux/macOS live runs (#706, #650); Claude Code older than 2.1.316 in read mode; Gemini CLI; Codex desktop `say --now`; GitHub Codex plugin install; live quota-stop reassignment; macOS keychain readiness; the benefit of every switch other than shared context and memory, cheap-first (group B) and the floor ([#705](https://github.com/SUPERD6/relayline/issues/705)): **Unknown**; the fat-context cell (smoke only, one dev task, $2.347, diagnostic).
- **known cost of #884:** the two-step undo (#890); writes by another session *during* a run cannot be told apart.
- **known issues (open, 2026-12-08):**
  - undo: #890 broken chain; #888, #891, #892, #874, #896, #897, #898, #900, #901, #902.
  - sessions, routing, hooks: #879, #886 (continue races, not reproduced), #885, #889, #887, #878, #842.
  - run, check, state: #826, #827, #852, #832, #800, #801, #824, #825, #829, #835, #837, #840, #843, #911, #928; `way` and review: #923, #924, #933, #934; usage: #904 (compressed Codex sessions not read).
  - security: #650, #706, #751, #765, #774, #777, #778, #805, #845, #910.
  - cost and evaluation: #771, #776, #789, #791, #807, #811, #814, #818, #819, #823, #844; docs and tests: #808, #893.
  - tracking: #528, #540 (this page), #541, #544, #526; other roadmap tasks in [ROADMAP](ROADMAP.md). Limit: the evaluation task sets are Windows-biased, not a sample of all Python projects.

### Pending personal verification (2026-12-05; last item added 12-08)

- Do the newcomer walkthrough from PyPI with pipx, the plugin and `ccx setup` (#555; only a coding agent has done it so far, about 1 min 08 s, a lower bound).
- Read and post the validation post (#554, target 12-22); decide whether a GitHub Release is made for 0.8.2 and when to upload the next version to PyPI (once, before launch).
- Quota relay: the StopFailure hook works on a simulated event (2026-11-10) and the hand-triggered run (2026-11-29) reached a receipt both ways; whether a real limit in the desktop app fires it is Unknown until one happens ([docs/relay.md](relay.md)).
- Real Claude Code on Linux or macOS, including zsh, for read mode (#706, #650): needs a machine you have. The merged #761 runs the inputs the check allows through bash and zsh on Linux/macOS in tests, but not real Claude Code.
- Decide the budget for the formal fat-context diagnostic ($15–25, after launch) and whether to run the floor comparison after launch.
- Decide whether to set `PYTHONUTF8=1` (Windows, #335) and whether to run the live Codex credential-guard check with your own `~/.codex` (#289/#352; adds lasting ACLs there).
- Pick 2–3 projects to start real use of ccx (stage 2; 2026-11-18).
- (2026-12-08, not urgent) Install OpenAI's codex-plugin-cc and try it once on a real machine: needed before ccx adds a check to work the plugin sent (#930, second step).

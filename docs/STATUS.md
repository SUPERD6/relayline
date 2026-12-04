# Status

English · [中文](STATUS.zh.md) · updated 2026-12-04 · main is at `5373311a`; **0.8.2 is on PyPI** (tag `v0.8.2`; `pip index versions relayline` on 2026-12-04 lists 0.8.2 and 0.6.0); main has 76 commits after that tag, **not published**; the GitHub Release page still stops at 0.7.0

One page for hand-off, maintained by the lead. History: [archive](STATUS-archive.md);
changes: [CHANGELOG](../CHANGELOG.md) + [per-PR notes](../changes/README.md); plan: [ROADMAP](ROADMAP.md) (tracker [#528](https://github.com/SUPERD6/relayline/issues/528)).

## Now

**What you can do today (0.8.2 from PyPI):** let Claude Code, Codex or DeepSeek hand a task to another, with a check you chose that `ccx` runs itself, a receipt, a ledger row, shared context and memory, resumable runs. A manual relay across vendors (default off, experimental): a packet saved by hand carries the goal and an explicit `--check`; a new lead started by hand reached a receipt in both directions on 2026-11-29 ([demo](relay-demo.md), #625; Claude Code 2.1.316, codex-cli 0.172.0). It is **not** a natural quota event: **real quota events recorded so far: 0.** Install is checked on Linux and macOS in CI with fake CLIs only (#624).

**On main, not yet in 0.8.2** (main items only; all details in `changes/*.md`).

Four default changes agreed on 2026-12-03:
- `ccx resume` / `--seat` exit 3 when another live run has just claimed the session and is still starting (#882; only the automatic continue leaves that claim, so two explicit resumes at once can still miss each other); `ccx run --bg --seat` still prints `started`, exits 0 and leaves a `refused` record.
- A model the account can't use and the price table does not rate now fails (exit 2, kind `model`) instead of silently becoming the cheapest rung (#883; `dsh` keeps the old behaviour, #885).
- The long-conversation hint's gap doubles (20, 40, 80 turns …) and background-task notices and messages ccx pushed get none (#881); scheduled prompts and other sessions' messages still count.
- `ccx undo` leaves what appeared or changed **after the run ended** (listed in `left_alone`; without a usable end record, as before) (#884). So the run's own change to a file edited later is not undone either (named NOT UNDONE). Exceptions: a new file the run made is still moved aside with later edits, a tracked file deleted afterwards is restored, and if git has dropped the end snapshot changed tracked files are put back (copied first). It also names files that are not the run's, copies tracked files before putting them back (#869), and refuses when a tracked path became a folder (#872).

Also since 2026-12-01:
- **Runs:** an automatic continue whose session is busy starts a new one (#854); after `ccx stop` no further review or fix round starts; a run it ends shows `STOPPED` (`CHECK_FAILED` / `CHECK_BROKEN` if the check failed or broke); an otherwise successful run with no check run and no review begun, due or concluded stays `ok` with a note (#831, #863, #865, #866, #868); a check that starts with a bare program name not on PATH is `check_broken`, no escalation (paths, pipes, missing modules and others stay `check_failed`, #830); on Windows (cmd.exe) a check starting with a bare program name is labelled when the task folder's same-named file is untracked, ignored or changed in this run (#802); a Windows Claude write run may also use the forward-slash spelling of the check (#853, #862); a BOM in input files is dropped (#859); the `task-checkpoint` script's git calls no longer run the task folder's `core.fsmonitor` or git hooks (git 2.31 or later; filter drivers are not covered) and on Windows no longer look for `git` in the current folder first (#797, #799).
- **Cost and speed:** Haiku 5.5 long prompts of the main conversation are priced per request (requests of Claude's built-in sub-agents and the `[subagents] max_usd` watch are not, #814; #790, #812, #846); a resumed Claude session books only the new attempt when its earlier total can be read (not with `--fork`; old ledger rows stay, #822, #820); a published median wall time was corrected from 201.1 s to 187.2 s (#816); the per-turn hook and `report`/`stats` re-read less (#877, #876); `verify --list` says how many older runs it hid (#875).

From 2026-11-30 to 12-01: Windows no longer searches the current directory for programs (#752, #763; check commands only with `[check] no_cwd_exe`, **default off**, #760); `ccx run` stops early on a missing named file (#716).

**Claude read mode is narrower, still not a write barrier:** repo settings not loaded, only listed commands pass a pre-run guard (zsh bypass spellings are refused too, #761), write tools and PowerShell denied by default (#767, #795), repo git hooks and programs off for its git and for ccx's own (#768, #803), Claude Code's start-up git snapshot off (#806). **Open gaps:** `git` filter drivers still run (#765, documented limit only, #815); user-level MCP tools that write are not denied by default (#778; opt-in `read_deny_mcp_tools`, #785); the rest of Claude Code's start-up (#805) and PowerShell (#777) are not verified on real runs; `git --output` (#650, real fix #706). The `[claude_subagent] read_guard` is main only, **not in the published 0.8.2**.

**Results (all earlier; they changed no default; the effect of every other switch is Unknown).** Goal ([engineering standards](engineering-standards.md)): no default regression and one reproducible positive scenario.
- **Unified test, round 1** (2026-11-11 to 11-13, about $5.2, [report](research/2026-11-14-unified.md)): G1 shared context **Pass** (codex gpt-6-luna 4/21 → 20/21; 42 pairs b = 16, c = 0, p = 3.1×10⁻⁵); G2 memory **Pass** (2/18 → 16/18, p = 1.2×10⁻⁴); G3 cheap first round **Fail**; G4 long task **Fail** on both pairs (diagnostic). Correction 2026-11-19 (#468): the dsh arm's `off` units read the answer, so the dsh figures are Unknown; the Pass verdicts stand.
- **Round 2** (2026-11-27, [report](research/2026-11-27-round2.md)): A1, A2, A1x, A2x **Pass** with Holm (shared context and memory on a Claude `haiku` and a Codex `gpt-6-luna` sub-agent; b/c 41–44 / 0; $1.45); the Claude-lead side is one round. **B (cheap-first vs self) is Unknown**: both runs were stopped by other work on the machine (77 and 9 of 120 rows); no claim about cheap-first delegation. The question moves to the floor comparison.
- **Floor comparison (#556/#557) is deferred until after launch** ([#705](https://github.com/SUPERD6/relayline/issues/705)); the floor cell and the [map](map.md) say "not tested". A 2026-11-30 pilot ($4.98, 10 repeat pairs, `self` arm only) estimated $50–193 for power 0.80 (rough; needs a new pilot of at least 20 pairs first); the pre-registration #600 stays a draft. New paid evaluation before launch: **$0**; spent about $119 of the $450 cap ([ROADMAP budget](ROADMAP.md#budget)).
- **Existing defaults:** routing auto, quota awareness/review on; `small_self`, lean switches, memory deduplication, history-free children/batch merging, repro gate, `memory.by_kind`, `run.stall_minutes`, `routing.cold_start`, `review.skip_when_clean`, `brief.slim`, `lead.route_map` off/experimental; worktrees `sibling`, `inside` experimental; budget 0/unlimited, billing `api`.

| Evidence | Result and limit | Source |
|---|---|---|
| hc2 receipts | 0/19 ordinary `ok` false positives, 95% upper bound about 15%; only 6 `done`, insufficient for the 2% bar | [hc2](research/2026-11-04-hc2-holdout.md) |
| pg3b | 15/29 `ok_self_checked` failed hidden tests, review passed all 29 | [pg3b](research/2026-11-03-pg3b-receipts.md) |
| hc1, historical old code | self 29/30 $0.090 21 s; built-in 27/28 $0.103 123 s; ccx 29/30 $0.063 61 s; pointwise, not non-inferiority | [hc1](research/2026-10-29-hc1-holdout.md) |
| Polyglot pg1 | self 25/30 vs ccx2 12/30; small strict-interface tasks | [pg1](research/2026-10-31-polyglot-pg1.md) |
| False "right" after #158, before #223 | 8/209 = 3.8%, above 2%; no sufficient post-#223 retest | [audit](research/2026-10-31-verdict-audit.md) |

## Next three

1. **`ccx undo` loses data (#880, being planned):** a path that is both restored and moved aside has its backup overwritten, and its current content is gone.
2. **An unignored cache stops a resume from joining the chain (#890, being planned):** with an unignored `__pycache__/` the resume does not join the chain, so after "delegate → run tests → resume" undoing the first run is only partial and takes two undos (visible since #884).
3. **`status=partial` still reads as success (#826)** — *this one is the editing agent's suggestion by impact; the lead decides:* a write run can end `ok=true`, exit 0 while the sub-agent says it did not finish or verify. A default change would need the maintainer's agreement.

Dated [ROADMAP](ROADMAP.md) items stand: first real quota event (#526, #541; if none by 12-20 the validation post waits), newcomer walkthrough (#555), validation post 12-22 (#554), signal gate 01-09, public launch 2027-01-19.

## How sure we are (short)

- **real (Windows, logged-in CLIs):** delegation both ways, check/review, stop/resume/accounting, archiving, DeepSeek lead, discuss, board, shared-context A/B and round 2, hc1/pg3b/hc2, batch/worktrees/undo, non-ASCII paths/hidden consoles, Codex hooks, temporary Claude marketplace install, hand-triggered relay both ways (2026-11-29). Measured on Windows with Claude Code 2.1.316 (2026-11-30/12-01): the read-mode changes #715, #730, #767; #768 only with real git 2.54 on Windows, not through a real Claude Code run (`changes/*.md` give the cases and limits). Not re-run for real: the undo, stop and resumed-cost behaviour changed since 12-01.
- **fake CLI / engineering only:** quota ordering and relay, seats, roles, dashboard, receipt display, stall detection, worktree base, routing reasons, evaluation scripts, the Linux/macOS install walkthrough (#624), `no_cwd_exe` (#760), the `#727` PATH lookup (Windows, Python 3.11.9 only). Credential guard on the Codex side is partly real (`codex-cli 0.164.0` with fake secret files).
- **not verified:** concurrent real Codex/Claude writes (#854, #882); the four 12-03 default changes (#882, #883, #881, #884: fake CLIs or fake session files only, no real Claude or Codex); #853's allow rule on a real Claude; #805 (what else runs at Claude Code start-up, `--fork`, Linux/macOS, later versions; #806 measured with 2.1.316 on Windows only); a real run with an MCP server (#778) or with PowerShell allowed (#777); real quota events; Linux/macOS live runs (#706, #650); older Claude Code than 2.1.316 in read mode; Gemini CLI; Codex desktop `say --now`; GitHub Codex plugin install; live quota-stop reassignment; macOS keychain readiness; the benefit of every switch other than shared context and memory (**Unknown**); cheap-first delegation (group B, **Unknown**); the floor ([#705](https://github.com/SUPERD6/relayline/issues/705)); the fat-context cell (smoke only, one dev task, $2.347, diagnostic).
- **known cost of #884:** files changed by a resume that did not join the chain stay when the first run is undone: undo the resume first (#890). Writes by another session *during* a run still cannot be told apart.
- **known issues (open, 2026-12-04):**
  - undo: #880 data loss; #890 broken chain; #888 the terminal command undoes a running run; #891 slow cold read with many records; #892 a partial undo shows as "undone" in `ccx ui`; #874 `.CCX/` slips past the prefix check.
  - sessions, routing, hooks: #879, #886 two continue races (read from code, not reproduced); #885 `dsh` models have no rating lookup; #889 a hint error drops the whole turn's output; #887 the hint's cost and benefit are unmeasured; #878, #842 slow hook.
  - run, check, state: #826, #827, #828 (the check itself is not interrupted), #852 (compound checks), #832, #800, #801, #824, #825, #829, #835, #837, #840, #843.
  - security: #650, #706, #751, #765, #774, #777, #778, #805, #845.
  - cost and evaluation: #771, #776, #789, #791, #807, #811, #814, #818, #819, #823, #844; docs and tests: #808, #893.
  - tracking: #528, #540 (this page), #541, #544, #526; the other roadmap task issues are in [ROADMAP](ROADMAP.md). Limit: the evaluation task sets are Windows-biased and not a sample of all Python projects.

### Pending personal verification (2026-12-04)

- Do the newcomer walkthrough from PyPI with pipx, the plugin and `ccx setup` (#555; only a coding agent has done it so far, about 1 min 08 s, a lower bound).
- Read and post the validation post (#554, target 12-22); decide whether a GitHub Release is made for 0.8.2 and when to upload the next version to PyPI (once, before launch).
- Quota relay: the StopFailure hook works on a simulated event (2026-11-10) and the hand-triggered run (2026-11-29) reached a receipt both ways; whether a real limit in the desktop app fires it is Unknown until one happens ([docs/relay.md](relay.md)).
- Real Claude Code on Linux or macOS, including zsh, for read mode (#706, #650): needs a machine you have. The merged #761 runs the inputs the check allows through bash and zsh on Linux/macOS in tests, but not real Claude Code.
- Decide the budget for the formal fat-context diagnostic ($15–25, after launch) and whether to run the floor comparison after launch.
- Decide whether to set `PYTHONUTF8=1` (Windows, #335) and whether to run the live Codex credential-guard check with your own `~/.codex` (#289/#352; adds lasting ACLs there).
- Pick 2–3 projects to start real use of ccx (stage 2; 2026-11-18).

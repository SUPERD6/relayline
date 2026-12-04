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
- **Runs:** busy-session continue, `ccx stop` and receipts, check handling and labels, input-file BOM, `task-checkpoint` hardening (#854, #831, #863, #865, #866, #868, #830, #802, #853, #862, #859, #797, #799).
- **Cost and speed:** closer cost figures for long Haiku prompts and resumed sessions, faster hook and reports, `verify --list` note, one published median corrected (#790, #812, #846, #822, #820, #877, #876, #875, #816). Limits for both lines: `changes/*.md`.

From 2026-11-30 to 12-01: Windows no longer searches the current directory for programs (#752, #763; check commands only with `[check] no_cwd_exe`, **default off**, #760); `ccx run` stops early on a missing named file (#716).

**Claude read mode is narrower, still not a write barrier:** repo settings not loaded, only listed commands pass a pre-run guard (zsh bypass spellings are refused too, #761), write tools and PowerShell denied by default (#767, #795), repo git hooks and programs off for its git and for ccx's own (#768, #803), Claude Code's start-up git snapshot off (#806). **Open gaps:** `git` filter drivers still run (#765, documented limit only, #815); user-level MCP tools that write are not denied by default (#778; opt-in `read_deny_mcp_tools`, #785); the rest of Claude Code's start-up (#805) and PowerShell (#777) are not verified on real runs; `git --output` (#650, real fix #706). The `[claude_subagent] read_guard` is main only, **not in the published 0.8.2**.

**Results** (all earlier): shared context and memory passed; cheap-first is **Unknown**, the floor not tested. Figures, defaults and the evidence table: [archive](STATUS-archive.md#statusmd-as-of-2026-12-04-moved-here-the-same-day); map: [map](map.md).

## Next three

1. **`ccx undo` can still lose data (#880, plan posted, awaiting the lead's review):** in narrower cases (e.g. a `git rm` committed and the file re-created, or no end record) the backup is overwritten and the current content is gone.
2. **An unignored cache stops a resume from joining the chain (#890, plan posted, awaiting the lead's review):** with an unignored `__pycache__/`, after "delegate → run tests → resume" undoing the first run is only partial and takes two undos (visible since #884).
3. **`status=partial` still reads as success (#826)** — *this one is the editing agent's suggestion by impact; the lead decides:* a write run can end `ok=true`, exit 0 while the sub-agent says it did not finish or verify. A default change would need the maintainer's agreement.

Dated [ROADMAP](ROADMAP.md) items stand: first real quota event (#526, #541; if none by 12-20 the validation post waits), newcomer walkthrough (#555), validation post 12-22 (#554), signal gate 01-09, public launch 2027-01-19.

## How sure we are (short)

- **real (Windows, logged-in CLIs):** delegation both ways, check/review, stop/resume/accounting, archiving, DeepSeek lead, discuss, board, shared-context A/B and round 2, hc1/pg3b/hc2, batch/worktrees/undo, non-ASCII paths/hidden consoles, Codex hooks, temporary Claude marketplace install, hand-triggered relay both ways (2026-11-29). Measured on Windows with Claude Code 2.1.316 (2026-11-30/12-01): the read-mode changes #715, #730, #767; #768 only with real git 2.54 on Windows, not through a real Claude Code run (`changes/*.md` give the cases and limits). Not re-run for real: the undo, stop and resumed-cost behaviour changed since 12-01.
- **fake CLI / engineering only:** quota ordering and relay, seats, roles, dashboard, receipt display, stall detection, worktree base, routing reasons, evaluation scripts, the Linux/macOS install walkthrough (#624), `no_cwd_exe` (#760), the `#727` PATH lookup (Windows, Python 3.11.9 only). Credential guard on the Codex side is partly real (`codex-cli 0.164.0` with fake secret files).
- **not verified:** concurrent real Codex/Claude writes (#854, #882); the four 12-03 default changes (#882, #883, #881, #884: fake CLIs or fake session files only, no real Claude or Codex); #853's allow rule on a real Claude; #805 (what else runs at Claude Code start-up, `--fork`, Linux/macOS, later versions; #806 measured with 2.1.316 on Windows only); a real run with an MCP server (#778) or with PowerShell allowed (#777); real quota events; Linux/macOS live runs (#706, #650); older Claude Code than 2.1.316 in read mode; Gemini CLI; Codex desktop `say --now`; GitHub Codex plugin install; live quota-stop reassignment; macOS keychain readiness; the benefit of every switch other than shared context and memory (**Unknown**); cheap-first delegation (group B, **Unknown**); the floor ([#705](https://github.com/SUPERD6/relayline/issues/705)); the fat-context cell (smoke only, one dev task, $2.347, diagnostic).
- **known cost of #884:** the two-step undo (#890); writes by another session *during* a run cannot be told apart.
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

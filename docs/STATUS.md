# Status

English · [中文](STATUS.zh.md) · updated 2026-12-01 · main is at `d5f20d74`; **0.8.2 is on PyPI** (tag `v0.8.2`; `pip index versions relayline` on 2026-12-01 lists 0.8.2 and 0.6.0); main has 30 merged commits after that tag, **not published**; the GitHub Release page still stops at 0.7.0

One page for hand-off, maintained by the lead. History: [archive](STATUS-archive.md);
changes: [CHANGELOG](../CHANGELOG.md) + [per-PR notes](../changes/README.md); plan: [ROADMAP](ROADMAP.md) (tracker [#528](https://github.com/SUPERD6/relayline/issues/528)).

## Now

**What you can do today (0.8.2 from PyPI):** let Claude Code, Codex or DeepSeek hand a task to another, with a check you chose that `ccx` runs itself, a receipt, a ledger row, shared context and memory, resumable runs. A manual relay across vendors (default off, experimental): a packet saved by hand carries the goal and an explicit `--check`; a new lead started by hand reached a receipt in both directions on 2026-11-29 ([demo](relay-demo.md), #625; Claude Code 2.1.316, codex-cli 0.172.0). It is **not** a natural quota event: **real quota events so far: 0.** Install is checked on Linux and macOS in CI with fake CLIs only (#624).

**On main, not yet in 0.8.2 (2026-11-30 to 12-01; details in `changes/*.md`):**
- **Windows no longer searches the current directory for programs** (#752): agent CLIs, `node`, `git` are looked up on PATH only; `ccx sum` and `bin/ccx.cmd` too (#763); new switch `[check] no_cwd_exe` for acceptance commands, **default off** (#760). `.cmd` shims no longer get text that cmd.exe would re-read (#712, #721).
- **Claude read mode is narrower, still not a write barrier:** repo's own `.claude/settings*.json` not loaded (#730, version gate #756); a pre-run guard that allows listed commands only (#715); Write/Edit/NotebookEdit denied by default (#767); git run with the repo's hooks, fsmonitor, textconv, external diff, signature programs and protocols switched off (#768, #747); with `--check` the check is run by ccx, not the sub-agent (#743); opt-in `read_project_notes` (#758).
- **Other fixes:** `ccx run` stops before start if a file named by the brief or `--check` is missing (#716); `ccx setup` pins the plugin to the tag of the installed version (#726); relay fingerprint reads directory junctions (#748, #720); `sync` writes no config for tools not installed (#714).
- **Evaluation scripts:** cost rule v2 sums several `result` events (#757, #662); a crash-cleared result is cost **unknown**, not a known $0 (#783); the effect on the 2 pilot rows is in `changes/757.md`.

**Open read-mode gaps (all in issues):** `git` filter drivers still run (#765); ccx's own `git` calls in the task folder (#766); with `--mcp`, user-level MCP tools that write are not denied (#778); the PowerShell tool is outside the hook (#777); **zsh bypass spellings (#780): the fix PR #761 is open, not merged**; `git --output` (#650) and its real fix (#706) are open (phase 7 in the roadmap). The `[claude_subagent] read_guard` is main only, **not in the published 0.8.2**. No real Claude Code run on Linux or macOS yet (#706, #650).

**Results (all earlier; no default changed; the effect of every other switch is Unknown).** Goal ([engineering standards](engineering-standards.md)): no default regression and one reproducible positive scenario.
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

Per [ROADMAP](ROADMAP.md) phases 2, 4–6 (dates are soft: validation post 12-22, signal gate 01-09, public launch 2027-01-19).
1. **Relay for real (phase 2):** record the first real quota event (R1, R7 #526; real events: 0; if none by 12-20 the validation post waits) and run the 14-day real-use page (#541).
2. **Finish the audit before launch:** merge #761 (zsh, #780), then decide which of #765, #766, #777, #778, #774 must land before launch; the eval-script issues (#770, #771, #775, #776, #779) are best settled before the next paid run (lead's proposal, not yet in the ROADMAP).
3. **Soft launch (phases 4–5):** the maintainer does the human newcomer walkthrough (#555) and posts the validation post (#554, 12-22); draft the article with the floor as "not tested" (#558); upload the next version to PyPI once before launch.

## How sure we are (short)

- **real (Windows, logged-in CLIs):** delegation both ways, check/review, stop/resume/accounting, archiving, DeepSeek lead, discuss, board, shared-context A/B and round 2, hc1/pg3b/hc2, batch/worktrees/undo, non-ASCII paths/hidden consoles, Codex hooks, temporary Claude marketplace install, hand-triggered relay both ways (2026-11-29). Measured on Windows with Claude Code 2.1.316 (2026-11-30/12-01): the read-mode changes #715, #730, #767; #768 only with real git 2.54 on Windows, not through a real Claude Code run (`changes/*.md` give the cases and limits).
- **fake CLI / engineering only:** quota ordering and relay, seats, roles, dashboard, receipt display, stall detection, worktree base, routing reasons, evaluation scripts, the Linux/macOS install walkthrough (#624), `no_cwd_exe` (#760) and the `#727` PATH lookup (measured on Windows with Python 3.11.9 only; 3.12/3.13 read from source). Credential guard on the Codex side is partly real (`codex-cli 0.164.0` with fake secret files).
- **not verified:** real quota events (0; whether the hook fires in a real limit is Unknown); Linux/macOS live runs, including real Claude Code read mode (#706, #650); older Claude Code than 2.1.316 for read mode (#750 warns); Gemini CLI; Codex desktop `say --now`; GitHub Codex plugin install; live quota-stop reassignment; macOS keychain readiness; the benefit of every switch other than shared context and memory (**Unknown**); cheap-first delegation (group B, **Unknown**); the floor (not tested, [#705](https://github.com/SUPERD6/relayline/issues/705)); the fat-context cell (smoke only, one dev task, $2.347, diagnostic).
- **known issues (open, 2026-12-01):** security: #650, #706, #751, #765, #766, #774, #777, #778, #780 (PR #761), #782; cost/eval: #759, #770, #771, #773, #775, #776, #779; docs: #781; tracking: #528, #540 (this page), #541, #544, #526. Closed since 2026-11-30 (GitHub, 2026-12-01): the audit issues #644–#649, #651–#661 and its follow-ups #681–#686, plus #719, #727, #732–#735, #741, #747, #750, #753, #754, #764; #650 is open. Limit: the evaluation task sets are Windows-biased and not a sample of all Python projects.

### Pending personal verification (2026-12-01)

- Do the newcomer walkthrough from PyPI with pipx, the plugin and `ccx setup` (#555; only a coding agent has done it so far, about 1 min 08 s, a lower bound).
- Read and post the validation post (#554, target 12-22); decide whether a GitHub Release is made for 0.8.2 and when to upload the next version to PyPI (once, before launch).
- Quota relay: the StopFailure hook works on a simulated event (2026-11-10) and the hand-triggered run (2026-11-29) reached a receipt both ways; whether a real limit in the desktop app fires it is Unknown until one happens ([docs/relay.md](relay.md)).
- Real Claude Code on Linux or macOS, including zsh, for read mode (#706, #650, #780): needs a machine you have. PR #761's CI runs the inputs the check allows through bash and zsh on Linux/macOS, but not real Claude Code.
- Decide the budget for the formal fat-context diagnostic ($15–25, after launch) and whether to run the floor comparison after launch.
- Decide whether to set `PYTHONUTF8=1` (Windows, #335) and whether to run the live Codex credential-guard check with your own `~/.codex` (#289/#352; adds lasting ACLs there).
- Pick 2–3 projects to start real use of ccx (stage 2; 2026-11-18).

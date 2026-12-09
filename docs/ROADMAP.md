# Roadmap

English · [中文](ROADMAP.zh.md) · updated 2026-12-08 · tracker [#528](https://github.com/SUPERD6/relayline/issues/528)

**This is a living document.** It records where relayline is going, what is proven and what is not. When a
result changes the plan, a PR updates this file (and [ROADMAP.zh.md](ROADMAP.zh.md)) and adds a line to the
[adjustment log](#adjustment-log) at the end saying why. Every task and every phase hand-off goes through a GitHub
issue or PR; the lead session checks the roadmap once at the end of each phase. The tracker issue
([#528](https://github.com/SUPERD6/relayline/issues/528)) lists phases, milestones and status. Evidence labels follow
[engineering standards](engineering-standards.md): *measured*, *engineering check* (fake CLI or replay), *not run*,
plus *estimate* for numbers derived from few data. Dates are estimates: past schedules slipped, and the one thing
nobody controls is when a real quota event happens.

## Positioning

> When Claude Code runs out of quota, Codex picks up the same task on the same branch and finishes it (and the
> reverse). "Done" means a check you chose actually ran and passed.

This is the **goal, not yet a fact**. Today the relay is manual and off by default; its packet can carry an explicit `--check` that ccx runs and receipts after the handover (R3, [#570](https://github.com/SUPERD6/relayline/pull/570)); whether
a *real* quota event triggers it is *not tested*. Phase 2 exists to make the sentence true.

Two corrections from the phase-0 competitor check ([#534](https://github.com/SUPERD6/relayline/issues/534), 2026-11-25):

- Swapping to another vendor is **not unique** any more: Orca (about 138k stars) offers a manual one-click "continue
  the same session in the other harness", and the official `codex-plugin-cc` has a manual `/codex:transfer`. What no
  one checked is the combination: a handoff packet that carries the check command, an *executed* check, a receipt and a
  ledger entry (R3 [#522](https://github.com/SUPERD6/relayline/issues/522), R5 [#524](https://github.com/SUPERD6/relayline/issues/524)) and "does not take done on faith".
- Claude Code already auto-continues after the quota resets (on by default). The relay does not save "the ability to
  continue"; it saves the hours of waiting. Every demo and article has to say so.

OpenAI's official plugin can already hand work from Claude Code to Codex. relayline does not compete with it on handing
work off; it adds what, as far as we could read, the plugin does not have: running your check and giving a receipt, one ledger for both vendors,
and the reverse direction and other vendors ([#930](https://github.com/SUPERD6/relayline/issues/930), decided
2026-12-08; the ledger holds work sent through `ccx`; what the plugin has was read from its README and source, v1.0.6,
it was not installed or run).

Not promised: faster, cheaper or more accurate on every task. The trade-off map below says which kinds of task are
worth handing off, with the measurements.

## Three layers

| Layer | What it is | Where it is now | Target |
|---|---|---|---|
| 1. Reliability, always on | Four things agents often do are covered: forget, stall, falsely report "done", step on each other | Forget: shared context and memory passed round 1 and the round-2 A groups (Codex two rounds, Claude sub-agent one round). Stall: engineering check only. False "done": executed checks work, but receipt false positives are not yet under the bar. Step on each other: worktrees measured on Windows | ≥ 5 real quota events with ≥ 80% picked up and finished; receipt false positive ≤ 2%; shared context passes a second round on Codex (met in round 2, 2026-11-26/27: A1x, A2x) |
| 2. Trade-off map | A table: which task type + which method wins on which dimension, and how much it may lose elsewhere. The router follows the table; unproven cells default to "do it yourself" | No cell of the 12 is proven | By launch: the floor cell stays "not tested" (the paid comparison is deferred until after launch, see phase 5), the fat-context cell has only a smoke result (formal diagnostic after launch), the rest carry honest status |
| 3. Advanced switches hidden | The default path keeps install, relay, checks and receipts, shared memory, ledger; the experimental switches stay but leave the first screen and the daily command list | `ccx -h` lists daily commands only (13 since [#927](https://github.com/SUPERD6/relayline/pull/927), was 15); `ccx advanced` lists all; install takes three steps | One-line install plus one `ccx setup`; no command to memorise |

Nothing is removed in any layer: "hide" means not on the first two README screens, not in the daily command list,
collected on one page ([T4-2](https://github.com/SUPERD6/relayline/issues/551)) with a label per switch.

## Trade-off map

A **cell** is one task type + one method + the dimension it should win. It counts as *proven* only if all three hold:
it beats both original usages (the lead doing it alone, and the tool's built-in sub-agent) on that dimension; its loss on other
dimensions stays under a limit written beforehand; and the evidence is current-version, fresh tasks, preregistered,
and repeated for two rounds (one round is only a signal). By that bar **no cell is proven today**. Serial delegation
has measured slower every time (2.7–5.5×) and never more accurate, so the realistic goal is "win one dimension per cell".

Thresholds are proposals until written into a preregistration. "Order" is the suggested sequence (1 first).

| Cell | Task type and method | Wins on | Status (evidence) | Gate to prove | How | Spend | Order | Issues |
|---|---|---|---|---|---|---|---|---|
| Floor | Installed, default path | Not worse than doing it alone | **Not tested.** Last related result: Fail (0/30 delegations, 1.27× cost vs bar 1.2). A 2026-11-30 pilot showed the available budget cannot decide it, so the paid comparison is deferred until after launch ([#705](https://github.com/SUPERD6/relayline/issues/705), [pilot](https://github.com/SUPERD6/relayline/issues/557#issuecomment-7270043013)) | Correctness-difference lower bound > −0.10; total-cost ratio upper bound ≤ 1.1 | Count install overhead tokens → offline replay → mixed-task paid comparison (after launch) | $0 before launch; $50–193 after launch (estimate, only after a new pilot of at least 20 pairs: with fewer, #600 §3.1 sets σ = 0.8 and no budget reaches 0.80) | 1 (paid part after launch) | [#531](https://github.com/SUPERD6/relayline/issues/531) [#544](https://github.com/SUPERD6/relayline/issues/544) [#556](https://github.com/SUPERD6/relayline/issues/556) [#557](https://github.com/SUPERD6/relayline/issues/557) |
| 1 | Small tasks (≤ 3–4 requests alone) delegated | — | **Disproved**: 25/30 correct vs 12/30; handover cost ≈ doing it | The right method is to do it alone; what to prove is that routing to "alone" costs nothing | Folded into the floor | $0 | 1 | [#545](https://github.com/SUPERD6/relayline/issues/545) |
| 2 | Medium, short context, same-vendor cheap first (round 2, group B) | Total cost | **Unknown** (round 2 group B: two runs stopped, [report](research/2026-11-27-round2.md)); the question moves to the floor comparison (#556, #600), which is deferred until after launch | As preregistered (all four pass) | Floor comparison (#556), recorded without stopping (#603) | ≈ $26.5 est., B spent $8.64 | after launch | [#536](https://github.com/SUPERD6/relayline/issues/536) |
| 3 | Medium–large, short context, cross-vendor cheap sub-agent | Total cost | **Conflicting leads**: 0.70× (old code), 0.55–0.62× (dev set); also costlier or less correct runs | Total-cost ratio upper ≤ 0.8; correctness lower bound > −0.15 | Oracle upper bound on existing data; no separate eval. The replay script is merged ([#596](https://github.com/SUPERD6/relayline/pull/596)); a replay with a conclusion waits for the new evaluation's rows (after launch) | $0 | 6 | [#544](https://github.com/SUPERD6/relayline/issues/544) |
| 4 | Long task + fat context + cross-vendor | Quota of the vendor that leads | **Lead, not tested under real conditions**: lead's own spend 0.24×, lead tokens −54%. See "What the 225k re-read changes" below. Smoke 2026-11-29 (dev task, n=1, diagnostic only): fatccx and fatself both correct; fatnative not tested | Lead-vendor spend geometric-mean upper ≤ 0.6; guardrails: total ≤ 1.2×, correctness lower > −0.15, wall ≤ 3×; no worse than the built-in sub-agent | Smoke done (2026-11-29, $2.347); formal diagnostic (`--episode-size 4`) and fresh-task confirmation moved after launch | $15–25, then $30–55 | after launch | [#546](https://github.com/SUPERD6/relayline/issues/546) [#547](https://github.com/SUPERD6/relayline/issues/547) [#560](https://github.com/SUPERD6/relayline/issues/560) |
| 5 | A batch of clearly specified mechanical small tasks in one cheap run | Cost, maybe speed | **Lead**: ten blocks in one run all correct, $0.004–0.005, 68–83 s. Versus doing it alone: not tested | Total-cost ratio upper ≤ 0.8; correctness lower > −0.15; wall reported | 10–15 batches, two arms; moved after launch | $5–8 | after launch | [#548](https://github.com/SUPERD6/relayline/issues/548) |
| 6 | ≥ 4 unrelated large blocks in parallel | Speed | **Lead**: 10 paths 29–31 s vs 1 path 68–83 s, 7.4× tokens; baseline was not "alone" and blocks were tiny | Wall-clock median ratio ≤ 0.7, correctness not lower; token multiple reported, no 1.2× guardrail | Wait until real use shows there is parallelisable work | $15–25 | after launch | [#564](https://github.com/SUPERD6/relayline/issues/564) |
| 7 | High-risk change + other vendor's reading review | Accuracy | **Disproved lean**: of 29 self-check receipts 15 were wrong and the review passed all | Struck from the map | Not tested | — | — | — |
| 8 | High-risk change + executed sensitivity check | Accuracy (trustworthy receipt) | **Not tested** (group B ended Unknown, so it has no usable rows) | Receipt false positive point ≤ 2% and upper bound ≤ 5% | Use the rows of the new evaluation (after #600, which is after launch, [#705](https://github.com/SUPERD6/relayline/issues/705)) | $0 | 3 | [#538](https://github.com/SUPERD6/relayline/issues/538) |
| 9 | Hand shared context and memory to the sub-agent | No accuracy drop | **Measured Pass** on round 2's new tasks (Codex and Claude sub-agents) and round 1: context 4/21 → 20/21, memory 2/18 → 16/18 (round 1, Codex); round 2 b/c 41–44 / 0 per group. Codex has two rounds, the Claude side one. It compares with vs without context, not versus doing it alone. See [map](map.md) | Exact McNemar, Holm-corrected | Second round on the Claude sub-agent | ≈ $2 | one round to go | [#536](https://github.com/SUPERD6/relayline/issues/536) |
| 10 | Quota out, continue on the other vendor | Faster (less waiting) | **Not tested; real events so far: 0.** The original behaviour waits for the reset and continues. The pre-launch demo is hand-triggered, labelled so, and does not count toward the 5 ([#620](https://github.com/SUPERD6/relayline/issues/620)) | ≥ 5 real events, ≥ 80% picked up and finished; also report waiting saved | Record natural events (no control arm is possible) | $0 | ongoing | R1–R8 ([#520](https://github.com/SUPERD6/relayline/issues/520)–[#527](https://github.com/SUPERD6/relayline/issues/527)), [#541](https://github.com/SUPERD6/relayline/issues/541) |
| 11 | Lead context too fat → relay to a fresh session | Lead quota | **Not tested.** Lead: 99% of the lead's spend is rereads | Before/after only; at most "lead" | Recompute "reread per request" weekly | $0 | 5 | [#532](https://github.com/SUPERD6/relayline/issues/532) |

### Router (draft, everything off until a cell is proven)

The router is not a new model but a short rule the lead can see before starting, plus checks `ccx` already has.
Three hard requirements: judging "do it yourself" must cost nothing (the lead decides, no `ccx` call); when unsure,
do it yourself; thresholds first, no learned model. Draft rules: quota event → cell 10; lead context above a
threshold → hint to relay (hint only); long task with fat context and a check that can see the new requirement →
cell 4; ≥ 5 clearly specified mechanical tasks → cell 5; ≥ 4 independent large blocks → cell 6; high risk → do it
alone with a sensitivity check; anything else, or any missing input → do it yourself. The thresholds (≈ 10 requests,
context size, 5 tasks, 4 blocks) are provisional and are set by the offline replay and the diagnostic (formal part after launch; only the smoke before). Floor
reasoning: with every cell off the router *is* "do it yourself", so the floor reduces to the install overhead.

## Phase-0 measurements (2026-11-25)

All dollars are **API-equivalent USD**, not bills. Reports are kept locally by the lead; the conclusions are in the
linked closed issues.

| Number | Value | Replaces | Source |
|---|---|---|---|
| Cumulative evaluation spend | **$101.92**: result files $98.10 + `eval-` tagged ledger runs $3.82 | "about $182" | Ledger reconciliation, [#529](https://github.com/SUPERD6/relayline/issues/529) |
| Formal round-2 spend (as of 2026-11-25) | $0 (dry-runs only); later: group A $1.45, group B $8.64, see [Budget](#budget) | — | [#529](https://github.com/SUPERD6/relayline/issues/529), [STATUS](STATUS.md) |
| Real lead re-read per request (cache read, median) | **225,389** tokens; input total median 228,362; p25 152,060, p75 358,902, p90 545,958; 40,242 requests, 706 sessions, 2026-10-23 to 11-25; weekly medians 151k–284k; this repo's main directory median 304,944 | 352k (one week in October) | [#532](https://github.com/SUPERD6/relayline/issues/532) |
| Install-but-not-used overhead (lead's first request) | ≈ 710 tokens fresh default install (600–1,310), ≈ 470 on the maintainer's machine; 0.31% / 0.21% of 225k; worst case ≈ 1,700 = 0.75% (estimate, ±30%) | — | [#531](https://github.com/SUPERD6/relayline/issues/531) |
| Delegation cost split (26 units, estimate) | lead handover 22.7% of cost / 5.2% of time; work 37.3% / 62.5%; check and review 3.3% / 13.9%; repair or escalation 36.7% / 18.0% (sub-agent start 0.4% of time, cost folded into work). Fixed overhead (handover + sub-agent start + check/review) is only about 19.5% of wall time; serial slowness comes mainly from the sub-agent redoing the work and re-checking, not from handover, and the cost shares are pulled by a few escalation events | — | [#530](https://github.com/SUPERD6/relayline/issues/530) |
| Daily A/B samples (10% of delegable tasks done alone) | 0 | — | [#532](https://github.com/SUPERD6/relayline/issues/532) |

**Why $182 was wrong.** It appears in no repository file and the ledger cannot reproduce it. The repository only
holds two lead estimates ($154 on 2026-11-07, about $165 on 2026-11-16). On the evaluation basis the ledger gives
$101.92 ($80.08 less); on an "everything dispatched" basis it gives $358.48 (it includes Codex sub-agent work priced by
token, $237.44, which is not a bill). Neither equals $182; the $17 step from $165 to $182 has no ledger source
(Unknown). We now manage the budget by the evaluation basis and the script-summed result files.

**What the 225k re-read changes.** The earlier plan set the fat-context diagnostic at 352k tokens. The measured
median is lower and moves from week to week, so the diagnostic now fills the lead to a **main tier of about 225k**
(median re-read) with an optional heavy tier of about 360k (p75 of total input), and reports the weekly spread. The
provisional "install overhead ≤ 1% of the median request" bar becomes ≈ 2,250 tokens instead of ≈ 3,500; the measured
overhead still passes it, but only against real lead contexts: in a thin 11–25k evaluation context the same ≈ 470–710 tokens exceed 1%, so every floor comparison must say so up front. A fresh evaluation session re-reads roughly 11–25k, so the baseline-bias claim (the "do it
alone" arm of every earlier evaluation was far cheaper than real use) holds, by roughly an order of magnitude. Limits:
one machine, one user, and the window starts on 2026-10-23, so the week behind 352k cannot be recomputed; Codex-led
sessions were not recomputed (Unknown).

## Budget

| Item | Evaluation spend (API-equivalent USD) | Source |
|---|---|---|
| Spent so far (2026-11-30) | about **$119**: $101.92 (ledger-reconciled; was "about $182") + round 2 group A, four groups, $1.45 + group B, two runs, $8.64 + fat-context smoke $2.35 + floor-comparison pilot $4.98 (conservative accounting) = $119.34 | [#529](https://github.com/SUPERD6/relayline/issues/529), [round-2 report](research/2026-11-27-round2.md), [#547](https://github.com/SUPERD6/relayline/issues/547), [#557 pilot](https://github.com/SUPERD6/relayline/issues/557#issuecomment-7270043013) |
| New paid evaluation spend before launch | **$0**: the floor comparison is deferred ([#705](https://github.com/SUPERD6/relayline/issues/705)) | decision of 2026-11-30 |
| Cumulative at launch | about **$119**; $331 left under the $450 cap | $119.34 + $0 |
| After launch: floor comparison (mixed tasks) | $50–193 (estimate): about 234 tasks / $50–75 at the pilot's point estimate of the spread, about 630 tasks / $125–193 at its upper bound; these use the pilot's spread, and with fewer than 20 pairs #600 §3.1 sets σ = 0.8 so no budget reaches 0.80, hence a new pilot (#629 neutral self arm, at least 20 pairs) comes first; and only if the maintainer decides to run it | [#557](https://github.com/SUPERD6/relayline/issues/557) [pilot](https://github.com/SUPERD6/relayline/issues/557#issuecomment-7270043013) |
| Optional after launch | fat-context formal diagnostic, two groups, $15–25 (the maintainer approves the budget); cell 5 batch experiment $5–8; cell 4 confirmation round $30–45 plus about $10 task selection; the "cheap first" (H-B) exploration inside [#600](https://github.com/SUPERD6/relayline/pull/600), about $17, no Pass/Fail; parallel cell $15–25; default-change confirmations $20–40 | [#547](https://github.com/SUPERD6/relayline/issues/547) [#548](https://github.com/SUPERD6/relayline/issues/548) [#560](https://github.com/SUPERD6/relayline/issues/560) [#564](https://github.com/SUPERD6/relayline/issues/564) [#565](https://github.com/SUPERD6/relayline/issues/565) |

The $450 cap is hard and only the maintainer may raise it. At $380 cumulative the lead stops and reports the rest of
the plan. Every evaluation measures its unit price (smoke or dev tasks) before the full run and stops if over the line.

## Phases

Order of work: the lead only coordinates; each task is its own sub-session; one issue per PR; every PR gets an
independent read-only review. Models: implementation and docs on the mid tier; high-risk review (over 300 lines,
over 3 source files, or touching `ccx/delegate.py` or the relay start path) and paid evaluations on the strongest tier;
read-only sweeps on the cheap tier. While an evaluation window is open the evaluation machine runs no pytest, so
implementation sessions work in the day and evaluations run at night. Each task's issue states its model, acceptance and
dependencies.

| Phase | Dates (estimate) | Goal | Acceptance | Milestone |
|---|---|---|---|---|
| 0. Free groundwork | 11-25 – 11-30 | Get the numbers later decisions need for free; turn the plan into issues | Six read-only results; issues and milestones exist | [Phase 0](https://github.com/SUPERD6/relayline/milestone/2) |
| 1. Round 2 as preregistered (**done 2026-11-29; B = Unknown**) | 11-27 – 12-06 | Five groups each have a verdict | No threshold or task changed; each group archived before the next starts | [Phase 1](https://github.com/SUPERD6/relayline/milestone/3) |
| 2. Relay for real, one-line install | 12-01 – 12-13 | One fully recorded real relay (if no real event comes, a hand-triggered one, labelled so); others can install the latest version in one line | A real quota event page with all fields from real files, or a hand-triggered demo page labelled so; 0.8.2 installable (on PyPI since 2026-11-30) | [Phase 2](https://github.com/SUPERD6/relayline/milestone/1) |
| 3. First map | 12-07 – 12-20 | Every cell has today's status; router rule v0 has offline numbers; cell 4 has a smoke result | Replay, oracle bound, smoke result and `docs/map.md` published | [Phase 3](https://github.com/SUPERD6/relayline/milestone/4) |
| 4. Simplify, first screen, soft launch | 12-14 – 12-22 | README first screen, advanced page, setup question, small validation, hand-triggered relay demo, macOS/Linux install walkthrough in CI | README links stay absolute; no command or switch removed; walkthrough minutes recorded; the demo is labelled "hand-triggered" | [Phase 4](https://github.com/SUPERD6/relayline/milestone/5) |
| 5. Article and signal gate (floor comparison deferred to phase 7) | 12-28 – 01-10 | Honest data article that reports the floor cell as "not tested"; signal gate on 01-09 | Every article number has sample size, version, date, limit and link; the floor cell says "not tested" with the pilot facts | [Phase 5](https://github.com/SUPERD6/relayline/milestone/6) |
| 6. Public launch | 01-11 – 01-24 | Public launch on 01-19 (the confirmation round moved to phase 7) | README, article and map page agree; every external issue answered within 24 h | [Phase 6](https://github.com/SUPERD6/relayline/milestone/7) |
| 7. After launch | 01-25 – 02-28 | Paid floor comparison (if the maintainer decides to run it), formal fat-context diagnostic, cell 5 and cell 4 confirmation, "cheap first" exploration, Gemini / Antigravity, technical report, parallel cell, default decisions, 1.0 | Each default change has a decision record and two reports | [Phase 7](https://github.com/SUPERD6/relayline/milestone/8) |

### Phase 0: free groundwork (done)
[#529](https://github.com/SUPERD6/relayline/issues/529) ledger reconciliation · [#530](https://github.com/SUPERD6/relayline/issues/530) cost split · [#531](https://github.com/SUPERD6/relayline/issues/531) install overhead · [#532](https://github.com/SUPERD6/relayline/issues/532) real use today ·
[#533](https://github.com/SUPERD6/relayline/issues/533) relay gap check (R1–R8, [#520](https://github.com/SUPERD6/relayline/issues/520)–[#527](https://github.com/SUPERD6/relayline/issues/527)) · [#534](https://github.com/SUPERD6/relayline/issues/534) competitor check · [#535](https://github.com/SUPERD6/relayline/issues/535) this roadmap.
T0-1 to T0-6 are closed issues kept as a trace; each holds its conclusion in the body, so the numbers survive without
the lead's local files.

### Phase 1: round 2 as preregistered (done 2026-11-29)
[#536](https://github.com/SUPERD6/relayline/issues/536) run A1 → A2 → A1x → A2x → B one group at a time with the formal pin recorded · [#537](https://github.com/SUPERD6/relayline/issues/537) report ·
[#538](https://github.com/SUPERD6/relayline/issues/538) receipt false positive from group B (now the new evaluation's rows) · [#539](https://github.com/SUPERD6/relayline/issues/539) replay two rules on group B rows (now the new evaluation's rows) · [#540](https://github.com/SUPERD6/relayline/issues/540) STATUS.
**Result (2026-11-29, [report](research/2026-11-27-round2.md)):** A1, A2, A1x, A2x Pass; B is **Unknown** (run 1 stopped at 77 of 120 rows, run 2 at 9 of 120, both by other work on the machine; the user chose not to use the last rerun). #538 and #539 need group B's rows, which do not exist: they wait for the new evaluation after #600 (floor comparison, record-don't-stop mode #603), which is deferred to after launch ([#705](https://github.com/SUPERD6/relayline/issues/705)), so both are after-launch items. #536 (all five groups have a verdict), #537 (report, PRs [#591](https://github.com/SUPERD6/relayline/pull/591) and [#605](https://github.com/SUPERD6/relayline/pull/605)) are done. #540: the STATUS update was done once (2026-11-30); the issue stays open until the lead updates STATUS to the latest state.
How results are handled (decided before any result): A1x/A2x Pass → shared context and memory have two passing rounds
on Codex and may be quoted with limits; A group Fail → the evidence goes back to one round, no re-run with more money;
B Fail (expected: the wall-clock bar is ≤ 2× while every past run was 2.7–5.5×) → "same-vendor cheap first" is marked
*tested, not recommended*, the feature stays, group B's rows feed replay and false-positive work, and the one remaining
improvement chance goes to the cross-vendor version in cell 4; B Pass → recorded as is and the preregistered
confirmation round follows; fewer than 59 ordinary `ok` receipts → Unknown, keep accumulating.

### Phase 2: relay for real
The eight relay gaps: [#520](https://github.com/SUPERD6/relayline/issues/520) real-event record template · [#521](https://github.com/SUPERD6/relayline/issues/521) goal carried automatically · [#522](https://github.com/SUPERD6/relayline/issues/522) check command in the
packet and an executed receipt · [#523](https://github.com/SUPERD6/relayline/issues/523) hint when the other vendor's session opens · [#524](https://github.com/SUPERD6/relayline/issues/524) ledger entry for the relay
path · [#525](https://github.com/SUPERD6/relayline/issues/525) Codex → Claude direction (no quota hook in the Codex hooks docs; only `ccx`-started Codex sessions can be
covered) · [#526](https://github.com/SUPERD6/relayline/issues/526) daily quota-event page matches R1 · [#527](https://github.com/SUPERD6/relayline/issues/527) rewrite the first screen of `docs/relay.md` into three steps.
R1 can start now and only waits for an event; R2 and R3 are required before the validation post; R4 is wanted; R5–R8 may
wait for the signal gate. Also [#541](https://github.com/SUPERD6/relayline/issues/541) daily real-use page · [#542](https://github.com/SUPERD6/relayline/issues/542) release prep (prepared as 0.8.0, then 0.8.1; the maintainer published **0.8.2** to PyPI on 2026-11-30, 0.8.0 and 0.8.1 were never uploaded; agents never touch credentials) · [#543](https://github.com/SUPERD6/relayline/issues/543) setup and Codex plugin walkthrough. Real quota events are 0 so far, so the demo uses one hand-triggered real run (see phase 4). New features are frozen in these two
weeks except this list and problems found in real use. New relay behaviour stays default-off.
**Status 2026-12-01:** R1 only waits for an event (real events: 0); R2–R6 and R8 are merged ([#573](https://github.com/SUPERD6/relayline/pull/573), [#570](https://github.com/SUPERD6/relayline/pull/570), [#574](https://github.com/SUPERD6/relayline/pull/574), [#576](https://github.com/SUPERD6/relayline/pull/576), [#578](https://github.com/SUPERD6/relayline/pull/578), [#579](https://github.com/SUPERD6/relayline/pull/579)); R7 (#526) waits for the first real event; #541's `ccx report --daily --real-use` is merged ([#577](https://github.com/SUPERD6/relayline/pull/577)), its 14-day page run has not been done; #543 is done ([#597](https://github.com/SUPERD6/relayline/pull/597)); the hand-triggered demo is done ([#625](https://github.com/SUPERD6/relayline/pull/625)).

### Phase 3: first map
[#544](https://github.com/SUPERD6/relayline/issues/544) offline replay and oracle bound (script merged in [#596](https://github.com/SUPERD6/relayline/pull/596); a replay with a conclusion waits for the new evaluation's rows, after launch) · [#545](https://github.com/SUPERD6/relayline/issues/545) router rule v0 (merged in [#584](https://github.com/SUPERD6/relayline/pull/584), `lead.route_map`, default off, list of proven cells empty) · [#546](https://github.com/SUPERD6/relayline/issues/546) diagnostic arms ([#583](https://github.com/SUPERD6/relayline/pull/583)) · [#547](https://github.com/SUPERD6/relayline/issues/547) diagnostic run: **smoke done 2026-11-29**, $2.347, one dev task (n=1), diagnostic only: fatccx and fatself both correct; fill costs about $0.88 per arm per episode, so the formal diagnostic must use `--episode-size 4` (about $1.2–1.9 per task); fatnative not tested. The two formal diagnostic groups ($15–25, the maintainer approves the budget) move to phase 7 ·
[#549](https://github.com/SUPERD6/relayline/issues/549) `docs/map.md` (PR [#602](https://github.com/SUPERD6/relayline/pull/602)). Moved to phase 7: [#548](https://github.com/SUPERD6/relayline/issues/548) mechanical-batch experiment and [#607](https://github.com/SUPERD6/relayline/issues/607) its evaluation arm (preregistration PR [#608](https://github.com/SUPERD6/relayline/pull/608) stays a draft).

### Phase 4: simplify, first screen, soft launch
[#550](https://github.com/SUPERD6/relayline/issues/550) README first screen · [#551](https://github.com/SUPERD6/relayline/issues/551) `docs/advanced.md` · [#552](https://github.com/SUPERD6/relayline/issues/552) setup question · [#553](https://github.com/SUPERD6/relayline/issues/553) 60-second demo from a real
event · [#554](https://github.com/SUPERD6/relayline/issues/554) validation-post drafts (a person reads and posts; agents only draft) · [#555](https://github.com/SUPERD6/relayline/issues/555) newcomer walkthrough (the maintainer does it). **Status 2026-12-01:** #550, #551, #552, #620 and #621 are done (PRs [#598](https://github.com/SUPERD6/relayline/pull/598) and [#722](https://github.com/SUPERD6/relayline/pull/722), [#582](https://github.com/SUPERD6/relayline/pull/582), [#581](https://github.com/SUPERD6/relayline/pull/581), [#625](https://github.com/SUPERD6/relayline/pull/625), [#624](https://github.com/SUPERD6/relayline/pull/624)). #555: only a coding agent has walked the README from PyPI 0.8.2 (about 1 min 08 s, a lower bound: no pipx, no plugin, no `ccx setup`), and its findings became #735–#741; the human walkthrough is not done. #554: the drafts are for the maintainer to read and post (target 12-22). #553 waits for a real quota event; no clip is cut as "real" without one.
The demo must record a real event with date, both CLI versions and the commit; no replay passed off as real. Because real events are 0, two items are added before launch: [#620](https://github.com/SUPERD6/relayline/issues/620) a hand-triggered relay demo (one real run, labelled "hand-triggered", not counted in cell 10's 5 real events, not passed off as the "real event" version of #553) and [#621](https://github.com/SUPERD6/relayline/issues/621) a from-scratch install to first receipt walkthrough on macOS and Linux (run in CI; so far only walked through on Windows).

**Added 2026-12-08, alongside the phases and outside their acceptance:**
- Slimming ([#919](https://github.com/SUPERD6/relayline/issues/919), nothing removed): shorter help ([#927](https://github.com/SUPERD6/relayline/pull/927)) and model names read from `[tiers]` ([#929](https://github.com/SUPERD6/relayline/pull/929)) are merged; the items that change no behaviour are left.
- Beside OpenAI's codex-plugin-cc ([#930](https://github.com/SUPERD6/relayline/issues/930)): the `ccx doctor` pointer is merged ([#931](https://github.com/SUPERD6/relayline/pull/931)); adding a check to work the plugin sent waits for a real trial by the maintainer; moving onto the plugin is not planned.
- One-line pipeline ([#917](https://github.com/SUPERD6/relayline/issues/917), experimental, used only when asked for): not before 12-13, gives way to launch work, not a launch selling point; any measurement of it comes after launch.

### Phase 5: article and signal gate (floor comparison deferred)
[#556](https://github.com/SUPERD6/relayline/issues/556) preregistration · [#557](https://github.com/SUPERD6/relayline/issues/557) run · [#558](https://github.com/SUPERD6/relayline/issues/558) article draft · [#559](https://github.com/SUPERD6/relayline/issues/559) signal gate.
**Deferred (decided 2026-11-30, [#705](https://github.com/SUPERD6/relayline/issues/705)):** the paid floor comparison ([#556](https://github.com/SUPERD6/relayline/issues/556) / [#557](https://github.com/SUPERD6/relayline/issues/557)) is not run before the public launch, and #557 moves to phase 7. Why: the 2026-11-30 [pilot](https://github.com/SUPERD6/relayline/issues/557#issuecomment-7270043013) (10 valid repeat pairs of 20 wanted, `self` arm only with the old settings, $4.98 conservative) put the log-cost SD at 0.164 (one-sided 95% upper bound 0.27, discordant 0/10); power 0.80 needs about 234 tasks / $50–75 at the point estimate and about 630 tasks / $125–193 at the upper bound, and within $25 power is only about 0.18–0.25 at the upper bound and 0.27–0.47 at the point estimate ([#600](https://github.com/SUPERD6/relayline/pull/600) §3.4). These figures use the pilot's spread; under #600 §3.1's rule for fewer than 20 pairs (σ = 0.8) no budget reaches 0.80, so a new pilot of at least 20 pairs comes first. With low power the run would give a Fail, not an Unknown, so a cheap pre-launch run would answer nothing. The floor cell is "not tested". The scripts built for it stay and are used if the run happens after launch (#629, #630, #631, #632, #633, #634).
What the first screen may and may not say: it may say the install overhead was estimated (about 710 tokens at the lead's first request, ±30%) and that the floor is not tested; it must not claim "no worse than doing it yourself" or "no worse than the original". Launch no longer depends on a floor verdict. If the comparison is run later and the floor **Fails**, that is the most serious result: stop new features and make the default path conservative (with a decision record).
The preregistration PR [#600](https://github.com/SUPERD6/relayline/pull/600) stays a draft and is not frozen; before any future run it needs a new pilot with the neutral `self` arm ([#629](https://github.com/SUPERD6/relayline/issues/629)) and at least 20 pairs, a new independent review and the PIN. One condition written in the issues is therefore stale: the acceptance line of #561 ("floor comparison has a verdict"). #558 (article) depends on T1-2 (#537, done) and T3-4 (#547): the formal diagnostic only has results after launch, so the matching parts of the article say "not tested"; the article and first screen report the floor as "not tested". The evaluation-script fixes [#616](https://github.com/SUPERD6/relayline/issues/616) and [#617](https://github.com/SUPERD6/relayline/issues/617) stay before launch. The "cheap first" (H-B) exploration inside #600 (about $17, no Pass/Fail) is in phase 7.

### Phase 6: public launch
[#561](https://github.com/SUPERD6/relayline/issues/561) public launch · [#562](https://github.com/SUPERD6/relayline/issues/562) launch-day triage. 0.8.2 was published to PyPI on 2026-11-30 ([#542](https://github.com/SUPERD6/relayline/issues/542)); main has merged more fixes since and the next version is not yet published. Before launch the maintainer also posts the validation post ([#554](https://github.com/SUPERD6/relayline/issues/554), target 12-22) and does the newcomer walkthrough ([#555](https://github.com/SUPERD6/relayline/issues/555), the human part is not done). Dates unchanged: validation post 12-22, signal gate 01-09, public launch 2027-01-19. Moved to phase 7: [#560](https://github.com/SUPERD6/relayline/issues/560) confirmation round (only if the formal diagnostic meets its entry condition: lead-vendor spend ratio ≤ 0.7, correct
count not below "alone" minus 2, not worse than the built-in sub-agent arm; otherwise skipped and cell 4 says "diagnostic
showed no advantage", the efficiency claim shrinks to "does not make things worse").

### Phase 7: after launch
[#563](https://github.com/SUPERD6/relayline/issues/563) technical report (baseline bias in delegation evaluation as the main line; literature search first) ·
[#564](https://github.com/SUPERD6/relayline/issues/564) parallel cell (conditional) · [#565](https://github.com/SUPERD6/relayline/issues/565) default changes (one decision record each) · [#566](https://github.com/SUPERD6/relayline/issues/566) other vendor as lead ·
[#567](https://github.com/SUPERD6/relayline/issues/567) 1.0 (needs two floor passes and 5 real relay events).
Also here: [#538](https://github.com/SUPERD6/relayline/issues/538) and [#539](https://github.com/SUPERD6/relayline/issues/539) (they need the new evaluation's rows), the real replay of [#544](https://github.com/SUPERD6/relayline/issues/544), and [#706](https://github.com/SUPERD6/relayline/issues/706) (the real fix for `git --output` in read mode: the pre-run check of [#715](https://github.com/SUPERD6/relayline/pull/715) is merged, real-Claude tests on Linux and macOS (including zsh) are left, and Windows has to be retested with the narrowed list; [#650](https://github.com/SUPERD6/relayline/issues/650) stays open until it lands). Moved here on 2026-11-30: the paid floor comparison [#557](https://github.com/SUPERD6/relayline/issues/557) (preregistration [#556](https://github.com/SUPERD6/relayline/issues/556) / PR #600 stays a draft; $50–193 estimate, after a new pilot of at least 20 pairs; the maintainer decides whether to run it). Moved here on 2026-11-29: the two formal fat-context diagnostic groups ([#547](https://github.com/SUPERD6/relayline/issues/547), $15–25, the maintainer approves the budget) · cell 5 [#548](https://github.com/SUPERD6/relayline/issues/548) / [#607](https://github.com/SUPERD6/relayline/issues/607) / preregistration PR [#608](https://github.com/SUPERD6/relayline/pull/608) (draft kept) · cell 4 confirmation round [#560](https://github.com/SUPERD6/relayline/issues/560) · the "cheap first" (H-B) exploration inside [#600](https://github.com/SUPERD6/relayline/pull/600) ($17, no Pass/Fail) · Gemini / Antigravity implementation [#609](https://github.com/SUPERD6/relayline/issues/609)–[#614](https://github.com/SUPERD6/relayline/issues/614) (research merged in PR [#615](https://github.com/SUPERD6/relayline/pull/615)).

## Gates and fallbacks

| Gate | Pass | Unclear | No signal |
|---|---|---|---|
| Independent users saying "I need this" or "I hit this" | ≥ 10 | 3–9 | ≤ 2 |
| External users who installed it and ran it once | ≥ 3 | 1–2 | 0 |
| What people ask about | mostly the relay itself | scattered | mostly "I'll just buy another subscription" |
| Stars (reference only) | ≥ 50 | 10–49 | < 10 |

The lines are the lead's proposal, set from the scale of similar small projects, not an external benchmark. At the
01-09 gate: signal → launch on 01-19; unclear → change only the packaging (title, demo, install), post once more
elsewhere, look again after two weeks, once; no signal and "buy another subscription" → stop adding relay features and
fall back to a personal tool plus an honest evaluation report; no signal but questions concentrate elsewhere → use that
question as the next two-week test, at most one change of angle.

Other exit conditions: no real quota event by 12-20 → the validation post waits (replay is never passed off as real; the hand-triggered demo #620 is labelled so and does not stand in for a real event);
the hook never fires in a real event → at most two fix rounds, then a half-automatic "say relay" trigger and drop the
word "automatic"; an official cross-vendor relay appears → re-assess at once; floor Fail (only possible if the comparison is run after launch) → see phase 5; no floor verdict before launch → the first screen says "not tested", never "no worse than doing it yourself"; any real event
with two agents writing the same branch → remove relay from the setup recommendations until fixed and tested;
cumulative $380 → stop and report. If time slips by more than a week, cut scope, not discipline: the mechanical-batch
experiment and the confirmation round are already moved after launch (2026-11-29); the launch date goes last.

## Handoff rules

1. Every task and every phase hand-off goes through a GitHub issue or PR: the issue says what to do, acceptance, the
   model, dependencies, and links the tracker ([#528](https://github.com/SUPERD6/relayline/issues/528)).
2. When a result changes the plan, a PR updates this file and its Chinese twin and adds a line to the adjustment log
   with the reason. Changes to preregistrations, frozen data and registered SHAs follow their own rules, not this file.
3. The lead session checks the roadmap once at the end of each phase and records it in the log (even "no change").
4. Public claims follow the [engineering standards](engineering-standards.md): no number without sample size, version,
   date, limit and report link.

## Adjustment log

| Date | Change | Why | Where |
|---|---|---|---|
| 2026-11-25 | First public version: positioning, three layers, 12-cell map, phases 0–7, issues and milestones | Make the plan adjustable through PRs; tracker [#528](https://github.com/SUPERD6/relayline/issues/528) | [#535](https://github.com/SUPERD6/relayline/issues/535) |
| 2026-11-25 | Spent so far $101.92 instead of about $182; remaining budget $348.08 (cumulative at launch $196–264) | Ledger reconciliation: $182 has no source | [#529](https://github.com/SUPERD6/relayline/issues/529) |
| 2026-11-25 | Fat-context diagnostic filled to a main tier of about 225k (heavy tier about 360k) instead of 352k; install-overhead bar ≈ 2,250 tokens | Measured real lead re-read median 225,389 over 2026-10-23 – 11-25 | [#532](https://github.com/SUPERD6/relayline/issues/532) [#531](https://github.com/SUPERD6/relayline/issues/531) |
| 2026-11-25 | "No high-star project does swap-and-continue" corrected; differentiation narrowed to packet + executed check + receipt + ledger | Orca and `/codex:transfer` found; official changelogs show no automatic cross-vendor relay | [#534](https://github.com/SUPERD6/relayline/issues/534) |
| 2026-11-29 | Phase 1 done with B = Unknown. Group B's question moves to phase 5 (floor comparison, [#556](https://github.com/SUPERD6/relayline/issues/556) / [#600](https://github.com/SUPERD6/relayline/pull/600)); the new evaluation records outside interference instead of stopping ([#603](https://github.com/SUPERD6/relayline/issues/603)). #538 and #539, which depended on group B's rows, now use the new evaluation's rows and are postponed until after it | Both B runs were stopped by other work on the maintainer's machine (77 and 9 of 120 rows); the user decided on 2026-11-29 not to rerun | [round-2 report](research/2026-11-27-round2.md) · [#538](https://github.com/SUPERD6/relayline/issues/538) · [#539](https://github.com/SUPERD6/relayline/issues/539) |
| 2026-11-29 | Pre-launch scope shrunk. Kept before launch: floor comparison [#557](https://github.com/SUPERD6/relayline/issues/557) (preregistration PR #600 still a draft), fat-context smoke (done, $2.347), map page [#549](https://github.com/SUPERD6/relayline/issues/549), script fixes #616 / #617, 0.8.0 on PyPI, validation post #554, newcomer walkthrough #555. Added before launch: a hand-triggered relay demo ([#620](https://github.com/SUPERD6/relayline/issues/620)) and a macOS/Linux install walkthrough ([#621](https://github.com/SUPERD6/relayline/issues/621)). Moved to phase 7: formal fat-context diagnostic, cell 5 (#548 / #607 / PR #608), cell 4 confirmation #560, H-B exploration in #600, Gemini / Antigravity #609–#614. Budget: spent about $114, cumulative at launch about $129–139 (was $196–264); $450 cap unchanged; dates (01-09 gate, 01-19 launch) unchanged | By the planned 01-19 launch no map cell would be formally proven and real relay events would still be 0; adding more evaluation before launch would only crowd out the launch itself. The user decided on 2026-11-29: "按建议收缩" (shrink as recommended) | [#619](https://github.com/SUPERD6/relayline/issues/619) · [#620](https://github.com/SUPERD6/relayline/issues/620) · [#621](https://github.com/SUPERD6/relayline/issues/621) · this PR |
| 2026-11-29 | Public page [map.md](map.md) first version: 12 cells, none proven. Cell 9 now a measured Pass (round 2 A groups); cell 2's "4 dev tasks" ratios are dropped from the table because they have no report to link | Round-2 report: A1/A2/A1x/A2x Pass; a number without a report link is not used on the public map | [#549](https://github.com/SUPERD6/relayline/issues/549) |
| 2026-11-30 | The paid floor comparison ([#557](https://github.com/SUPERD6/relayline/issues/557)) is deferred until after the public launch; the floor cell and the map say "not tested"; new paid evaluation spend before launch becomes $0 (after launch: $50–193 estimate, after a new pilot of at least 20 pairs); spent so far $119.34 (was $114.36 plus the $4.98 pilot) | A 2026-11-30 pilot ($4.98, 10 valid repeat pairs of 20 wanted, `self` arm only, old settings) gave a log-cost SD of 0.164 (95% upper bound 0.27); power 0.80 needs about 234 tasks / $50–75 up to 630 tasks / $125–193 at the pilot's spread (with fewer than 20 pairs #600 §3.1 sets σ = 0.8 and no budget reaches 0.80), within $25 power is about 0.18–0.25 at the upper bound and 0.27–0.47 at the point estimate (#600 §3.4), and low power would give a Fail, not an Unknown. Maintainer, on the lead's recommendation not to run it before launch: "都按你推荐的来" | [#705](https://github.com/SUPERD6/relayline/issues/705) · [#557 pilot comment](https://github.com/SUPERD6/relayline/issues/557#issuecomment-7270043013) · this PR |
| 2026-12-01 | Rows brought in line with the state on 2026-12-01; no plan or date changed. 0.8.2 is on PyPI (2026-11-30); phases 0–4 and 6–7 get status lines (R1 waits for an event, R7 for the first real event, the newcomer walkthrough was done only by an agent, the 12-22 validation post, 01-09 gate and 2027-01-19 launch stand); layer 1 shows the second Codex round passed; the relay packet carries `--check`; the replay of #544 and #538, #539 are after launch; the acceptance line of #561 ("floor comparison has a verdict") is stale and #558 waits only for the formal diagnostic of #547 (after launch); the "round-2 spend $0" row is marked as a 2026-11-25 snapshot | Rows had not followed the round-2 results (A1x/A2x), the 0.8.2 release, the merged relay items R2–R6 and R8, and the floor deferral ([#705](https://github.com/SUPERD6/relayline/issues/705)); the conditions of [#558](https://github.com/SUPERD6/relayline/issues/558) and [#561](https://github.com/SUPERD6/relayline/issues/561); audit note on #540 | [#540](https://github.com/SUPERD6/relayline/issues/540) · [#538](https://github.com/SUPERD6/relayline/issues/538) · [#539](https://github.com/SUPERD6/relayline/issues/539) · [#544](https://github.com/SUPERD6/relayline/issues/544) · [#555](https://github.com/SUPERD6/relayline/issues/555) · this PR |
| 2026-12-08 | A one-line pipeline (plan → build → review → docs, as `ccx way --preset`) is added to the plan: used only when asked for, experimental, no check command required, six PRs, still not before 12-13, though the fixes it waited for are all in (#920, #922 and #921, fixed and merged by [#926](https://github.com/SUPERD6/relayline/pull/926), [#925](https://github.com/SUPERD6/relayline/pull/925) and [#935](https://github.com/SUPERD6/relayline/pull/935)); phases, dates and evidence verdicts unchanged | The maintainer asked for it and agreed on 2026-12-08. Not before 12-13 because phase 2 takes no new features until then. Marked experimental; the one related comparison ([2026-10-25](research/2026-10-25-seven-cores-r2.md), ccx 0.4.0, 7 clearly specified tasks × 2 rounds) had plan → build → accept right 14/14 against 12/14 for one cheap model (difference not significant) at 38.7× the median cost | [#917](https://github.com/SUPERD6/relayline/issues/917) · this PR |
| 2026-12-08 | Live beside OpenAI's codex-plugin-cc rather than move `ccx`'s delegation onto it; the positioning says so | The maintainer agreed with the recommendation: the plugin goes one way only (Claude Code → Codex) and documents no interface for other programs (read from its README and source, v1.0.6, 2026-12-08; not run) | [#930](https://github.com/SUPERD6/relayline/issues/930) · [#931](https://github.com/SUPERD6/relayline/pull/931) · this PR |
| 2026-12-08 | Slimming runs alongside new work: inventory taken, nothing removed, help text and model names done | The surface had grown wide (inventory at `75850eb7`: 57 commands, 432 options, 262 config keys; how to recount is in the issue) | [#919](https://github.com/SUPERD6/relayline/issues/919) · [#927](https://github.com/SUPERD6/relayline/pull/927) · [#929](https://github.com/SUPERD6/relayline/pull/929) · this PR |

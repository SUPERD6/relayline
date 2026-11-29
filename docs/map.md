# Trade-off map

English · [中文](map.zh.md) · state 2026-11-28 · plan: [ROADMAP](ROADMAP.md) (cell definitions, gates, order) · tracker [#528](https://github.com/SUPERD6/relayline/issues/528)

**In one line:** relayline has a map of *when handing work to another agent pays off and when it does not*. Today **no
cell is proven**. Two things are measured and good: handing the sub-agent the shared context or the memory it needs
(cell 9, with a limit below), and two ideas are measured bad (cell 1 small tasks, cell 7 review as the only safety net).
Everything else is a lead, a gap, or **Unknown**, and each row says what evidence would change that.

## How to read a cell

A cell is one task type + one method + the one dimension it should win. It is **proven** only if it beats both original
usages (the lead doing the work alone, and the tool's built-in sub-agent) on that dimension, keeps its losses elsewhere
under a limit written down beforehand, and the evidence is current-version, on fresh tasks, preregistered, repeated for
two rounds. The full rule is in the [ROADMAP](ROADMAP.md#trade-off-map). Until a cell is proven the default is **do it
yourself**.

Status words: **Measured Pass** (a preregistered test passed, with its stated limits) · **Disproved** (measured the
wrong way) · **Lead** (a number exists but not under real conditions or against the right baseline) · **Unknown** (no
usable result) · **Not tested**. Every number below links to the report it comes from; a number without a link is not
used. All dollars are API-equivalent, not bills.

## The map

| Cell | Task type and method | Wins on | Status today | Evidence (link) | What turns it green |
|---|---|---|---|---|---|
| Floor | Installed, default path | Not worse than doing it alone | **Not tested** | The install overhead was measured by token count only: about 710 tokens at the lead's first request, 0.31% of a real 225k request, but in a thin 11–25k evaluation context the same tokens exceed 1% ([#531](https://github.com/SUPERD6/relayline/issues/531)). No mixed-task comparison has been run | Correctness-difference lower bound > −0.10 and total-cost ratio upper bound ≤ 1.1 in the floor comparison ([#556](https://github.com/SUPERD6/relayline/issues/556) preregistration, [#557](https://github.com/SUPERD6/relayline/issues/557) run) |
| 1 | Small tasks (≤ 3–4 requests alone) delegated | — | **Disproved** | Polyglot pg1: right 12/30 delegated through the lead vs 25/30 alone; delegated cost 3.1× alone per success. Small, strict-interface tasks, one setup ([pg1](research/2026-10-31-polyglot-pg1.md)) | Nothing to prove: the right method is to do it alone. What is left to show is that routing to "alone" costs nothing, which is the floor ([#545](https://github.com/SUPERD6/relayline/issues/545)) |
| 2 | Medium, short context, same-vendor cheap first | Total cost | **Unknown** | Round 2 group B: the first formal run was stopped after 77 of 120 rows, and the delegating arm never started a sub-agent (`WinError 206`), so its ratios say nothing about cheap-first. The rerun is approved but has not run ([round-2 report](research/2026-11-27-round2.md#group-b-cheap-first-delegation-vs-doing-the-work-alone)). Round 1's small cheap-first test (G3, 6 tasks, Codex sub-agent) failed: right 2/6 vs 3/6, cost 0.60×, wall 2.72× ([round 1](research/2026-11-14-unified.md)) | The rerun of group B on an idle machine, passing all preregistered conditions: correctness non-inferiority margin 0.15, per-task and total cost ratio ≤ 0.8, median wall ratio ≤ 2 ([#536](https://github.com/SUPERD6/relayline/issues/536), [#537](https://github.com/SUPERD6/relayline/issues/537)) |
| 3 | Medium–large, short context, cross-vendor cheap sub-agent | Total cost | **Lead, conflicting** | On the old code, ccx cost $0.063 per success vs $0.090 for the lead alone (0.70×), right 29/30 both; a pointwise reading, not statistical non-inferiority ([hc1](research/2026-10-29-hc1-holdout.md)). Against it, pg1 above delegated at 3.1× per success. The offline replay script exists ([#544](https://github.com/SUPERD6/relayline/issues/544), script merged in PR 596) and no result from it is published yet | The oracle upper bound and replay on existing rows ([#544](https://github.com/SUPERD6/relayline/issues/544)); a cell stays a lead unless a paid, fresh-task round meets: total-cost ratio upper bound ≤ 0.8 and correctness lower bound > −0.15 |
| 4 | Long task + fat context + cross-vendor | Quota of the vendor that leads | **Lead, not tested under real conditions** | G4 long-task diagnostic (8 reused tasks): counting only Claude's own spend, ccxlong used 24% of self ($0.25 vs $1.03) at the same number right (7 = 7), but total cost was 1.39× and wall time 4.98×, and the formal verdict was Fail ([round 1](research/2026-11-14-unified.md), [rule decisions](research/2026-11-17-eval-rule-decisions.md)). The lead's real re-read per request is a median of 225,389 tokens, so a thin evaluation context understates what a handover saves ([#532](https://github.com/SUPERD6/relayline/issues/532)). The fat-context test has **not been run**: its three arms exist, nothing was executed | The fat-context three-arm diagnostic ([#547](https://github.com/SUPERD6/relayline/issues/547), arms [#546](https://github.com/SUPERD6/relayline/issues/546)), then a fresh-task confirmation ([#560](https://github.com/SUPERD6/relayline/issues/560)): lead-vendor spend geometric-mean upper bound ≤ 0.6, with total ≤ 1.2×, correctness lower bound > −0.15, wall ≤ 3×, and no worse than the built-in sub-agent. Entry condition for the confirmation: lead-vendor spend ratio ≤ 0.7 |
| 5 | A batch of clearly specified mechanical small tasks in one cheap run | Cost, maybe speed | **Lead** | Ten small modules in one Codex run: 10/10 right in both rounds, $0.0049 and $0.0039, 83 s and 68 s. The same ten through its own sub-agents: also 10/10 ([seven-cores r2, section 2.4](research/2026-10-25-seven-cores-r2.md)). Versus the lead doing them alone: **not tested** | The mechanical-batch experiment against an alone arm: total-cost ratio upper bound ≤ 0.8, correctness lower bound > −0.15, wall reported ([#548](https://github.com/SUPERD6/relayline/issues/548), not run) |
| 6 | ≥ 4 unrelated large blocks in parallel | Speed | **Lead** (not run for the real case) | Ten pieces: 1 run 68–83 s, 3 runs 47–52 s, 10 runs 29–31 s; tokens 172k / 132k (1 run, two rounds) → 296k / 316k (3 runs) → 977k / 981k (10 runs), which the report calls 7.4× the tokens; all 10/10 right. The baseline was one Codex run, not the lead alone, and the pieces were tiny; each extra run costs about 93k start-up tokens ([seven-cores r2, section 2.4](research/2026-10-25-seven-cores-r2.md)) | A parallel-cell round on real parallelisable work: wall-clock median ratio ≤ 0.7, correctness not lower, token multiple reported (no 1.2× guardrail). Not scheduled before launch ([#564](https://github.com/SUPERD6/relayline/issues/564)) |
| 7 | High-risk change + another vendor's reading review | Accuracy | **Disproved** (struck from the map) | pg3b: of 29 self-checked receipts, 15 failed the hidden tests, and the review passed all 29 ([pg3b](research/2026-11-03-pg3b-receipts.md)) | Not pursued; cell 8 replaces it |
| 8 | High-risk change + executed sensitivity check | Accuracy (a receipt you can trust) | **Not tested** | hc2: 0 false positives among 19 ordinary `ok` receipts, but the 95% upper bound is about 15% and only 6 were `done`, so the 2% bar cannot be judged ([hc2](research/2026-11-04-hc2-holdout.md)). Group B's rows would be the first real run, and group B has no valid delegating rows yet | Receipt false-positive point estimate ≤ 2% and upper bound ≤ 5% on group B's rows ([#538](https://github.com/SUPERD6/relayline/issues/538)); fewer than 59 ordinary `ok` receipts stays Unknown |
| 9 | Hand shared context and memory to the sub-agent | No accuracy drop | **Measured Pass, with a limit** | Round 2, new harder tasks, 48 pairs per group: shared context (A1 haiku, A1x Codex luna) 43/0 and 44/0 discordant, memory (A2, A2x) 42/0 and 41/0; every Holm-adjusted p ≤ 9.1×10⁻¹³ ([round 2](research/2026-11-27-round2.md)). Round 1, reused tasks, Codex: context 4/21 → 20/21, memory 2/18 → 16/18 ([round 1](research/2026-11-14-unified.md)). The Codex claims now have two passing rounds; the Claude-side claims have one round | A **second round** on the Claude sub-agent before quoting a number for it. Even then, this cell compares with vs without the information, not against doing the work alone or the built-in sub-agent, so it does not meet the full "proven" definition |
| 10 | Quota out, continue on the other vendor | Faster (less waiting) | **Not tested** | No real quota event has been recorded: a simulated event works, whether a real one fires the hook is Unknown ([relay](relay.md), [STATUS](STATUS.md)). The original behaviour is to wait for the reset and continue | ≥ 5 real events, ≥ 80% picked up and finished, with the waiting saved reported ([#520](https://github.com/SUPERD6/relayline/issues/520)–[#527](https://github.com/SUPERD6/relayline/issues/527), [#541](https://github.com/SUPERD6/relayline/issues/541)) |
| 11 | Lead context too fat → relay to a fresh session | Lead quota | **Not tested** | Only the context-size measurement exists: median re-read 225,389 tokens per request over 40,242 requests, 2026-10-23 to 11-25, one machine and one user ([#532](https://github.com/SUPERD6/relayline/issues/532)) | A before/after comparison of re-read per request; at most "lead" is possible ([#532](https://github.com/SUPERD6/relayline/issues/532) weekly recompute) |

## What the map does not say

- It never says "faster, cheaper or more accurate on every task". Serial delegation was slower every time it was
  measured and never more accurate; the realistic goal is to win one dimension per cell.
- Cell 9 is the only cell with a preregistered Pass, and its tasks are built so that the information is necessary (the
  baseline is nearly always wrong by design). It shows the mechanism works when the information is needed; it does not
  say how often real tasks need it, and its effect size will not carry over to real work. Round 2 used a Claude Sonnet
  lead only, on one Windows machine, one pin.
- Dev-task runs that were not analysed, and numbers that have no report here, are not cited; where the ROADMAP once
  carried such a number, the map leaves it out.
- The router (`lead.route_map`) is default off. With every cell off it is "do it yourself", which is why the floor is
  only the install overhead.

## Consistency with the ROADMAP

The status of each cell above is the ROADMAP's, updated with round 2 (cells 2 and 9). Cell state changes go through a
PR that updates [ROADMAP.md](ROADMAP.md), this page and the Chinese twins together.

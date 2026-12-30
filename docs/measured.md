# Measured

English · [中文](measured.zh.md) · back to the [README](../README.md) · all [research reports](research/README.md)

## Later evaluation rounds

The optimization snapshot below is the 2026-11-05 round. Two preregistered rounds came after it, with their own reports:

* [Unified test G1-G4 (2026-11-11 to 11-13)](research/2026-11-14-unified.md): G1 shared context (its dsh arm later corrected to Unknown) and G2 memory Pass; G3 (cheap first round) and G4 (long tasks, diagnostic) Fail. Tables: [round 1](#unified-round-1).
* [Round 2 of the unified evaluation (2026-11-26 to 11-27)](research/2026-11-27-round2.md): all four A groups Pass; group B has no verdict. Tables: [round 2](#unified-round-2).

The "round 2" mentioned in the token-cost section further down is an older run (the 2026-10-25 seven-cores round 2), not this 2026-11-27 round.

<a id="unified-round-1"></a>

## Unified evaluation, round 1 (2026-11-11 to 11-13)

From the [round-1 report](research/2026-11-14-unified.md): pre-registered, every number is an output of
`scripts/eval/unified_summary.py`; Windows, Claude Code 2.1.316, codex-cli 0.164.0. G1 and G2 use a Codex `gpt-6-luna`
low sub-agent; G3 and G4 use a Claude Sonnet medium lead.

| Group | What changed | Verdict | Key numbers |
|---|---|---|---|
| G1 shared context | `--context on` vs `off`; 7 tasks × 3 | **Pass** | Codex right 4/21 → 20/21; 42 pairs, b = 16, c = 0 (all from the Codex arm), McNemar p = 3.1×10⁻⁵; Codex-alone cost per success 0.22× ($0.00285 ÷ $0.01304). The dsh arm is **Unknown** (its `off` arm read the agreed answer, correction of 2026-11-19); the earlier pooled 0.46× and "dsh 21/21 → 21/21" are withdrawn |
| G2 memory | `mem` vs `nomem`; 6 tasks | **Pass** | 18 pairs, b = 14, c = 0, p = 1.2×10⁻⁴; right 2/18 → 16/18 (diagnostic arms hubmem and hubstart: 17/18 each) |
| G3 cheap first round | self vs `dispatch.cheap_first`; 6 tasks | **Fail** | Right: self 3/6, cheap-first 2/6; cost 0.60×; median wall 2.72×; escalated 1/6. All six cheap-first units started on Codex `gpt-6-luna` low (cross-vendor) |
| G4 long task (diagnostic) | self / `ccxlong` (sol medium) / `ccxlongcheap` (luna medium); 8 tasks | **Fail / Fail** | self → ccxlong: right 7 = 7, total cost 1.39×, wall 4.98×; counting only Claude's own spend, ccxlong used 24% of self ($0.25 vs $1.03), which the pre-registration had no bar for. ccxlong → ccxlongcheap: right 7 → 5, cost 0.29×, wall 1.02× |

Limits: all tasks were used before, and the G1 and G2 tasks are built so that the information is necessary (best
case); G3 has 6 tasks and G4 8, one run each, so one task flips a verdict; repeats of a task are not independent, so
the p-values are optimistic. Total spend about $5.2, including the attempts judged Unknown.

<a id="unified-round-2"></a>

## Unified evaluation, round 2 (2026-11-26 to 11-27)

From the [round-2 report](research/2026-11-27-round2.md): new, harder tasks never used before, one run per task per
arm, exact two-sided McNemar test, Holm correction inside each family (A1 + A2 and A1x + A2x), lead Claude Sonnet.
"b / c" = tasks right only with the feature / right only without it.

| Group | Sub-agent | Valid pairs | Right without → with | b / c | Holm-adjusted p | Verdict |
|---|---|---|---|---|---|---|
| A1 shared context (`--context on` vs `off`) | Claude haiku low | 47 | 4/47 → 48/48 | 43 / 0 | 4.547×10⁻¹³ | **Pass** |
| A2 memory (`mem` vs `nomem`) | Claude haiku low | 48 | 4/48 → 46/48 | 42 / 0 | 4.547×10⁻¹³ | **Pass** |
| A1x shared context | Codex `gpt-6-luna` low | 48 | 2/48 → 46/48 | 44 / 0 | 2.274×10⁻¹³ | **Pass** |
| A2x memory | Codex `gpt-6-luna` low | 48 | 4/48 → 45/48 | 41 / 0 | 9.095×10⁻¹³ | **Pass** |
| B cheap-first delegation vs doing it alone | Claude haiku → sonnet | – | – | – | – | **Unknown** |

The two Codex groups (A1x, A2x) repeat round 1's two Codex Passes on new tasks, so the Codex claims have two passing
rounds. The two Claude groups (A1, A2) have one round, so they are a signal and not yet quotable (the pre-registration
says a number is quoted only after a second round). On the 8 neutral tasks both arms were right 8/8, so no harm was
seen, though 8 tasks cannot rule out a small one. The four A groups cost $1.447790 in total.

Group B has no verdict: both formal runs were stopped by other work on the machine, so no ratio from them says
anything about cheap-first delegation.

* Run 1 (`r2-b`): stopped after 77 of 120 rows, $7.578454; its delegating arm never started a sub-agent
  (`could not start claude: [WinError 206]`, issue [#585](https://github.com/SUPERD6/relayline/issues/585)).
* Run 2 (`r2-b2`): stopped after 9 of 120 rows, $0.566015 plus a $0.497037 smoke run, by another project's pytest.

<a id="parallel-scale"></a>

## Parallel and batch runs (seven-cores round 2, 2026-10-25)

From section 2.4 of the [seven-cores round-2 report](research/2026-10-25-seven-cores-r2.md): ten unrelated small
Python modules, Codex `gpt-6-luna` low, two rounds (values are round 1 / round 2). The baseline is one Codex run, not the
lead doing it alone, and the pieces are tiny.

| Arm | Pieces right | Wall time | Total tokens (work only) | Spend (work only) |
|---|---|---|---|---|
| p1: one Codex run does all ten | 10/10, 10/10 | 83 / 68 s | 172k / 132k | $0.0049 / $0.0039 |
| p3: 3 runs in parallel | 10/10, 10/10 | 52 / 47 s | 296k / 316k | $0.0080 / $0.0086 |
| p10: 10 runs in parallel | 10/10, 10/10 | 29 / 31 s | 977k / 981k | $0.023 / $0.025 |
| native: one Codex run told to use its own sub-agents | 10/10, 10/10 | 71 / 71 s | 129k / 126k | $0.0036 / $0.0039 |

The native arm never started a sub-agent in either round (it wrote the ten functions itself). p3 and p10 were faster
and neither was cheaper (2.3× and 7.4× the tokens, per the report); each extra run adds about 93k start-up tokens
(tokens ≈ 45k + 93k × runs). Against the lead doing the same work alone: not tested.

<a id="real-use"></a>

## Real use so far (dogfood, 2026-10-24 to 10-30)

[Report](research/2026-10-31-dogfood.md): real use of one person's hub in the week ccx was being built, not a controlled
experiment. In 7 days the hub recorded 283 runs and 64 reviews ($8.17 API-equivalent), and **only 5 runs were real work
outside ccx's own testing** ($2.88, in 4 folders; 3 to 5 tasks, since two of them look like one task run again). The
other runs were evaluations and trials (245), probes and acceptance checks of fixes (32) and one ad-hoc test. Of the 5,
4 had a check and 4 were reviewed; the lead later judged 3 right and 2 unfinished. With n = 5 this is an example, not a
rate.

<a id="one-ledger"></a>

## One ledger across vendors: the live check (2026-10-30), pending

The README says the ledger counts every sub-agent run and its own child sessions, and that this was checked live on
2026-10-30 with codex-cli 0.164.0. The only record in the repository is one line in the CHANGELOG; the raw run (how many
child sessions a Codex sub-agent started, whether the totals matched field by field) is not kept here. So no count is
quoted, and the check is **pending a write-up** (the unit tests use a made-up run with three child sessions).

<a id="floor-pilot"></a>

## Floor comparison pilot (2026-11-30): unfinished, a diagnostic, no conclusion

**Not a result for the floor cell** (the map's "not worse than doing it alone"; the cell reads "not tested"). A small
pilot to size the real comparison, from the [#557 comment](https://github.com/SUPERD6/relayline/issues/557#issuecomment-7270043013)
and the [decision #705](https://github.com/SUPERD6/relayline/issues/705); the same figures are in the
[ROADMAP](ROADMAP.md).

| Item | Value |
|---|---|
| Spend | $4.98 (conservative accounting: 2 `cost_unknown` rows counted at a reserved $1.5 each; the CLIs reported about $2.44) |
| Valid repeat pairs | 10 (20 wanted), 10 S2 tasks, one machine |
| Arms | `self` only, with the old settings |
| Log-cost SD of the same task run twice | 0.164 (point estimate), 0.27 (one-sided 95% upper bound) |
| Pairs that differed in correctness | 0/10 |
| Tasks needed for power 0.80 | about 234 ($50–75) at the point estimate, about 630 ($125–193) at the upper bound; within $25 the power is about 0.18–0.25 at the upper bound and 0.27–0.47 at the point estimate (rough simulation, #600 §3.4) |

With fewer than 20 pairs #600 §3.1 sets σ = 0.8, under which no budget reaches power 0.80, so a new pilot of at least
20 pairs comes first; the floor comparison is deferred until after the public launch ([#705](https://github.com/SUPERD6/relayline/issues/705)).
The floor cell's only other number is an estimate from character counts (±30%), not a real-CLI measurement: the
install overhead is about 710 tokens at the lead's first request (range 600–1,310), 0.31% of a real 225k request but
above 1% in a thin 11–25k evaluation context ([#531](https://github.com/SUPERD6/relayline/issues/531)).

<a id="lead-reread"></a>

## Lead re-read per request: two windows

How many tokens the Claude lead re-reads (cache reads) per request, median, from real sessions on one machine for one
user. Both figures stay; the second window is longer and newer, and it is the one the [map](map.md) and the
[ROADMAP](ROADMAP.md) use.

| Window | Requests / sessions | Median | Source |
|---|---|---|---|
| 2026-10-17 to 10-24 (7 days) | 2,456 / 164 | 351,853 (about 352k), $0.112 per request | [measurement report](research/2026-10-24-h11-e8-f9-measurements.md) |
| 2026-10-23 to 11-25 (newer, longer) | 40,242 / 706 | **225,389**; input total median 228,362; p25 152,060, p75 358,902, p90 545,958; weekly medians 151k to 284k | [#532](https://github.com/SUPERD6/relayline/issues/532) (the numbers are in the issue body and could change if it is edited) |

The first window is higher than the longer one; [#532](https://github.com/SUPERD6/relayline/issues/532) thinks that week was dense development of this repository (a guess, not tested). It cannot be
recomputed (the longer window starts on 2026-10-23), and Codex-led sessions were not recomputed over the longer window
(Unknown). The "about $0.07 saved per small task" extrapolation below uses the older 352k.

<a id="wall-time"></a>

## Wall time by round, and other negative results

Median wall time per task, ccx against doing it yourself (self) and Claude Code's built-in sub-agent, in every round that
has the comparison. Each row is its own task set and ccx version; they are not pooled.

| Round (date, ccx version) | Tasks | self | built-in | ccx | ccx against self |
|---|---|---|---|---|---|
| seven-cores A/B round 1 (2026-10-24, 0.4.0) | 7 Python tasks of 5–15 minutes, × 3 | 10.9 s | – | 33.7 s | about 3× |
| hc1 hold-out (2026-10-29, old code) | 10 repository tasks × 3 | 21 s | 123 s | 61 s | about 3× |
| [round 3](research/2026-10-25-r3.md) (2026-10-25, 0.5.0) | 10 small-package tasks × 2 that need the code read first, one requirement inferred | 14 s | 41 s | 63 s | about 4.5× |
| [round 4, long lead session](research/2026-10-26-r4.md) (2026-10-26, 0.5.0+) | 5 small tasks, lead with ~110k tokens of history | 19 s | 44 s | 75 s | about 3.9× |
| round 5, dev set (2026-10-26/27) | 10 repository changes × 2 | 94 s | 276–316 s | 236–267 s | 2.5–2.8× |
| polyglot pg1 (2026-10-31) | 30 small exercises | 11 s | – | 57 s | about 5× |
| optimization snapshot, P4 (report dated 2026-11-05; the run date is not stated there) | 8 long-task units | 39.8 s | – | 218.6 s | 5.498× |
| unified round 1, G3 / G4 (2026-11-11 to 11-13) | 6 / 8 tasks | – | – | – | 2.72× / 4.98× |

P4 has a known limit: its acceptance was contaminated by historical line-ending (LF) problems (see the optimization
snapshot below), so its 5.498× is the least reliable row; it is the source of the README's "about 5.5×" upper end.

Against the built-in sub-agent ccx was faster in hc1 (61 vs 123 s) and on the dev set (236–267 vs 276–316 s), and slower
in round 3 (63 vs 41 s) and round 4 (75 vs 44 s). hc2 did not rerun self, so it adds no row.

Other negative results, each in its report:

* **Round 3:** on those 10 tasks all three arms were 20/20 right, and delegating cost about 55% more per success than
  doing it yourself (self $0.045, built-in $0.069, ccx $0.071; paired +$0.023, sign test p = 0.002). ccx used fewer
  lead tokens than the built-in sub-agent, but the total spend was the same.
* **Round 4, long lead session:** delegating did not save: cost per success self $0.567, ccx $0.595, built-in $0.613
  (5 tasks, all right; self → ccx paired +$0.033, p = 0.375), because the lead made as many requests either way.
* **Receipt audit:** after #158, 8 of the 209 receipts that said right failed the hidden tests, 3.8% (Wilson 95%
  2.0–7.4%), above the 2% bar set beforehand ([verdict audit](research/2026-10-31-verdict-audit.md); also in the hc2
  section above).

## Optimization snapshot (2026-11-05)

[Stage report and raw-row reproduction](research/2026-11-05-optimize-results.md): no evidence here supports
promoting a candidate default. Historical results below keep their original versions and limits.

| Run / pin | Right: self / candidate | Cost per success: self / candidate (AE USD) | Median wall: self / candidate | Gate verdict |
|---|---|---|---|---|
| Short round B / `b5c72f026998` | 29/30 / 29/30 | $0.021097 / $0.026744 (1.268×) | 9.35 / 11.3 s | Fail: cost exceeds 1.2×; candidate delegated 0/30 |
| Historical P4 / `5acfa7d76479` | 7/8 / 7/8 | $0.145118 / $0.297706 (2.051×) | 39.7575 / 218.5935 s (5.498×) | Fail: cost and time |

All/clean coincide (short 60/60, P4 16/16); one round each. Short fingerprints record concurrency 2 despite
the single-evaluation protocol; P4 has historical LF acceptance contamination. Do not infer clean causal effects.
P4's $1.958487 child spend has unknown vendor attribution, so low lead cost cannot prove Claude-quota savings.
Review A retry (`f46c993`, known receipts, engineering replay): confirmed catch 0/15, 22/29 Unknown, budget errors
in 20/29 rows; $1.865314 excludes its earlier aborted attempt. Gate verdict Unknown, not evidence of effective review.
The report separates secondary historical summaries, missing raw evidence and unrun stages. No new models were called.

## Role model source check (2026-11-01)

`codex-cli 0.164.0 --help` accepts `-m/--model MODEL` without enumerating models. Official model pages were
opened on 2026-11-01; this confirms documentation, not account access or a live model run.

| Model | Input / cached input / output, USD per 1M tokens (standard short context) | Source |
|---|---|---|
| `gpt-6.1-terra` | $1 / $0.05 / $5 | [Official model/pricing page](https://developers.openai.com/api/docs/models/gpt-6.1-terra), checked 2026-11-01 |
| `gpt-6-astra` | $10 / $1 / $50 | [Official model page](https://developers.openai.com/api/docs/models/gpt-6-astra), checked 2026-11-01; 1,050,000-token context, 128,000 max output |

Terra supports reasoning efforts none/low/medium/high/xhigh/max. The adapter accepts its name; role tests use
fake CLIs. Adding a name does not add calibrated routing priors or an accounting price: installed pricing tables
that do not know Terra keep its cost unknown. The example role workflows and their sources are in
[Features](features.md#reference-assignments-examples-not-shipped-configuration).

## The README's comparison: self, built-in sub-agent, ccx

<a id="hold-out-set-hc1-2026-10-29"></a>

### Hold-out set (hc1, old code, historical experiment, 2026-10-29)

The README's hold-out row, from the [hold-out report](research/2026-10-29-hc1-holdout.md): 10 tasks not used while
building ccx (5 from this repository, 5 from two external repositories) × 3 rounds, a Sonnet medium lead, hidden
tests, pre-registered rules; 90 units counted, totals over the clean rows, true medians. Tasks, rows and a script to
re-run it: [bench/](../bench/README.md) (published there, the set is no longer a hold-out set).

| | Lead does it itself | Claude Code built-in sub-agent (default usage) | ccx → Codex (luna low) |
|---|---|---|---|
| Right | 29/30 | 27/28 (2 rows dropped as unclean; 28/30 with them) | 29/30 |
| Cost per success | $0.090 | $0.103 | **$0.063** |
| Wall time, median | 21.0 s | 123 s | 60.7 s |
| Lead tokens, median | 62k | 56k | 36k |
| External repositories only (5 tasks) | 15/15, $0.036 | 14/14, $0.052 | 15/15, $0.030 |

By the pre-registered rules ccx was not seen to be less right (29 ≥ 29 − 2; a pointwise rule, not a statistical non-inferiority
test: the per-task interval of a difference is about ±3/30) and cheaper: −$0.027 per success against self (95 % CI
−0.054 to −0.004) and −$0.040 against the built-in default usage (−0.086 to −0.015), about 30 % and 39 % less. It
took about 3× self's wall time. Limits that go with these numbers: the built-in arm is its default usage (told to run
the full test suite; the lean builtin2 recipe, cheaper than ccx on the dev set, was not in this run); this
repository's 5 tasks may have their answers in the ccx code ccx ran on, so the external-repository row (−15 % / −42 %)
is the clean one; 10 tasks and one lead model only; API-equivalent prices. All eight limits are in the report.

How the percentages are defined: each is 1 − (ccx's cost per success ÷ the other arm's cost per success), from the
unrounded values in [bench/results/hc1.jsonl](../bench/results/hc1.jsonl): about 30 % and 39 % over the clean rows, and 15 %
and 42 % on the external repositories. Read off the rounded dollars in the table the external saving against self
would be about 17 % ($0.030 against $0.036); the report's 15 % is the right one, because each dollar figure is rounded
to the third decimal. These are ratios of two means, not the paired estimate; the paired differences and their
intervals are the dollar figures above (−$0.027 and −$0.040).

<a id="hc2"></a>

### 0.6.0 candidate recheck: hc2 (2026-11-04)

[hc2 report](research/2026-11-04-hc2-holdout.md): 28/30 overall, 25/27 `env_clean` rows, $0.088 per success (clean rows), median wall 168 s.
**Self and the built-in sub-agent were not rerun.** Historical hc1's $0.063 and “about 30% cheaper” apply to old code only.
Measured cost and wall time were higher than hc1; code and sandbox effects were not isolated, so neither a product slowdown nor loss of savings is established.
**In every round that compared ccx with doing it yourself, ccx was slower** (round by round: [Wall time by round](#wall-time)). hc2 adds no new self comparison because self was not rerun; the candidate's median wall time was higher than hc1 (168 vs 61 s), with causes not isolated.
All 30 rows cost $1.826 → $2.411 (+32%); cumulative wall 2810 → 7212 s (+157%). This was a read-only diagnostic, no pytest; waits were script estimates.
21/30 event streams reported pytest temporary-directory permission failures, absent from hc1; hc1's sandbox type was unrecorded, unelevated was enforced later, and Claude's version changed.

[pg3b](research/2026-11-03-pg3b-receipts.md): 15 of 29 `ok_self_checked` receipts failed hidden tests; independent review passed all 29. Such a pass is not correctness.

The [pre-#223 verdict audit](research/2026-10-31-verdict-audit.md) found 8/209 receipts said right while hidden tests failed: the check passed without testing what the hidden tests required. In the other direction, 47 of 51 receipts that said wrong were actually right, most because review failed.

**hc2 limits.** The 19 ordinary `ok` receipts had zero false positives in this run only (approximate 95% upper
bound 15%, not below 2%); just 6 had `status=done`. The pre-#223 audit was 8/209 = 3.8%; there is still no
sufficient post-#223 done-receipt retest. pg3b had zero ordinary `ok` receipts: insufficient evidence under its
preregistration, unable to measure the 2% threshold. hc2 rule 3 ambiguously says “≤25/30” and “clean rows only”:
all rows were 28/30, clean rows 25/27. The lead judged by proportion (about 27.8/30), not the literal number 25
that would trigger regression. Three `env_clean=False` rows had other local ccx activity writing the real ledger.
The set had been used after hc1 and published, so is no longer wholly unseen; one task type and one lead configuration.
Two `undo-not-verdict` external checks failed with `cost_usd=None`: **preliminary** clues suggest an old test's
hard-coded date (similar to dd88517); only a commit title and code clues were checked. API-equivalent spend:
pg3 $0.148 + pg3b $1.462 + hc2 $2.411 = **$4.02 rounded**.

### Round 5, dev set

The README's dev-set rows, from the [round-5 report](research/2026-10-26-r5.md) §1 and §7 and the r5h row below; r5g's cost and wall come from the result rows, see the note under the table.
**Dev set**: the tasks were also used while fixing ccx; the hold-out run above did not change these rows.

| | Lead does it itself | Claude Code built-in sub-agent | ccx → Codex (luna low) |
|---|---|---|---|
| Runs counted | r5 (one run, older ccx) | r5 builtin, r5d builtin2 (lean recipe), r5f builtin | r5e, r5f, r5g, r5h (after the fixes) |
| Right | 19/20 | 19, 17, 17 of 20 | 19, 20, 18, 19 of 20 |
| Cost per success | $0.211 | $0.155, **$0.114**, $0.202 | $0.131, $0.116, $0.131, **$0.135** |
| Wall time, median | 94 s | 278, 276, 316 s | 251, 267, 265, 236 s |

The lean built-in arm (builtin2, $0.114) beat r5h ($0.135) on cost per success; the first ccx run, before the
round-5 fixes, was 17/20 at $0.248 and 460 s. Wall time on smaller tasks: round 1 self 10.9 s vs ccx 33.7 s, round 3
self 14 s vs ccx 63 s. Total spend against the lead doing it itself: about even in round 1 (ratio 1.02) and round 4
($0.595 vs $0.567 per success), higher in round 3 ($0.071 vs $0.045, fresh short leads; the same as the built-in
sub-agent there, ratio 1.02), lower in round 5 (above).

r5g's cost and wall (third ccx → Codex value, $0.131 and 265 s) are not in the r5 report: its §7 table stops at r5f. They come from
the published result rows ([bench/results/r5-dev.jsonl](../bench/results/r5-dev.jsonl), the 20 rows with `"tag": "r5g"`, lines
221–240), with the definition every cost and wall cell in this table uses: cost per success = the sum of `usd` over all 20 rows,
including the failed ones (`usd` = lead spend + ccx spend, sub-agent and review calls included), divided by the rows with `ok` true (2.350 / 18 = 0.1306); median wall = the median of `wall_s` over all 20
rows (265.05 s). The same script reproduces the other published cells of this table
(`scripts/eval/r5_table_check.py`; `tests/test_r5_table.py` checks it). Nothing was measured again. r6a is a different experiment (per-arm
n = 10; arms in [Other experimental options](#other-experimental)) and is not counted among the four runs, because the
[data notes](../bench/README.md) draw no conclusion from it.

## External benchmark (polyglot pg1, 2026-10-31)

30 Python exercises of aider's polyglot benchmark × 1 round, a Sonnet medium lead, hidden tests with one try:

| | Lead does it itself | ccx → Codex (luna low), lead delegates | Codex luna low direct, no lead |
|---|---|---|---|
| Right (all 30 / clean 29) | 25/30 / 24/29 | 12/30 / 12/29 | 9/30 / 9/29 |
| Cost per success (all / clean) | $0.037 / $0.036 | $0.115 / $0.112 | $0.021 / $0.019 |
| Wall time, median (all 30) | 11 s | 57 s | 44 s |

Over all 30: self was right on 13 exercises ccx2 missed and ccx2 on none that self missed (p = 2.4e-4); ccx2 cost
3.1× self per success (95 % CI 2.2–5.4), 82 % of it on the lead's side; the clean count gives 12 / 0 (p = 4.9e-4) and
3.1× (2.1–5.2). Without a lead (direct) the same tier cost 0.57× self per success (95 % CI 0.37–1.14; 0.51, 0.34–0.99
on the clean pairs) but was right 9/30. The exercises have no tests of their own, so ccx's check was the sub-agent's
own tests; it passed in all 18 ccx2 failures. Small strict-interface tasks are not worth delegating; so far a saving
has been seen only on repository tasks that are costlier to do yourself (hc1, a different version and task set, not
paired with pg1). Method, failures and all 12 limits in the [pg1 report](research/2026-10-31-polyglot-pg1.md).

<a id="experimental-switches"></a>

## Lean sub-agent switches (B3, 2026-10-31)

The three `[subagent]` switches, measured against the person's daily setup, keep their defaults and stay
experimental. Hold-out half (clean pairs; the rule), from the [B3 report](research/2026-10-31-b3-lean-switches.md),
which has the method and all limits:

| Switch | Pairs | Right (baseline / switch) | Total prompt ratio | Ratio of medians (95% CI by task) | Verdict |
|---|---|---|---|---|---|
| `codex_memories = false` | 29 (1 more left out: different daily snapshots) | 29 / 29 | 1.082 | 0.645 (0.443–1.163) | **Unknown**: no reliable saving |
| `clean = true` | 30 | 30 / 27 | 1.100 | 0.565 (0.386–1.006) | **Fail**: 3 lost pairs, at most 2 allowed |
| `codex_lean_tools = true` | 30 | 30 / 29 | 0.882 | 0.538 (0.296–0.987) | **Fail** under the registered rule; post hoc undecided (30 of the 50 registered pairs are clean); no reliable saving |

Only 30 clean pairs per arm instead of the registered 50, and one shared baseline. The ratios of medians are low but the
paired statistics do not support a reliable saving (the report's "The median and the pairs disagree").

<a id="other-experimental"></a>

## Other experimental options in the README table

* **Focused fix-round re-review** (`[review] fix_rereview = "focus"`), 2026-10-28: a paired offline replay of 40
  fix-round reviews, one run each way, $0.70. **Fail** (replay gate not met): paired median saving 2.4 s against a 10 s
  bar; rescues retained 9/10; of 33 recorded must-fix issues focus missed 24 and a full re-run missed 21, so one replay
  each cannot be told from noise. There is no separate report: the method and numbers are in the
  [2026-10-28 row of DECISIONS](DECISIONS.md) (they only appear there and in [features](features.md)).
* **Lead model selection** (`ccx2@auto`, `lead.model_by_task`), run r6a: **Unknown**. n = 10 per arm, one round; all three
  arms right 9/10; total cost `ccx2` $1.0126, `ccx2@auto-medium` $1.499 (about 48% more), `ccx2nc` $0.9122; median wall
  of the auto arm 187.2 s (the ordinary median: with an even number of rows, the mean of the two middle values, as in
  the Round 5 dev-set table above; until 2026-12-02 this page, the README and the feature list said 201.1 s, which is the
  upper median the summary's `wall_med` takes, the sorted value at index n // 2; corrected in
  [#809](https://github.com/SUPERD6/relayline/issues/809)). In the result rows the `ccx2` and `ccx2@auto-medium` arms are both
  written `arm: "ccx2"` and told apart by `lead_pick == "auto"`, 10 rows each (lines 261–290 of
  `bench/results/r5-dev.jsonl`, interleaved), so counting by `arm` alone gives 20 + 10; `scripts/eval/r5_table_check.py`
  counts by `arm` plus `lead_pick` (shown as `ccx2@auto` in the script's output). Only in the raw summary
  ([bench/results/r5-dev-summary.json](../bench/results/r5-dev-summary.json), tag r6a); there is no report and no
  preregistered gate, and the [data notes](../bench/README.md) draw no published conclusion from it.

<a id="best-case-features"></a>

## Best-case numbers of single features (formerly the README's four pillars)

Each comes from an A/B built to test one feature; none of them is the saving a user should expect in general.

| Pillar | Number | Source | Limits |
|---|---|---|---|
| Save money | 63 % less spend in all; 0 reworks vs 29 | [shared-context A/B](research/2026-10-25-shared-context-ab.md) (2026-10-25, Codex luna low + DeepSeek flash low, 42 pairs) | tasks built to need the lead's context: the feature's best case by design |
| More accurate | first try right 36/36 vs 7/36 (McNemar p ≈ 4e-9) | same A/B | same; on the neutral task both arms were 6/6 |
| Split the work | the lead made one request fewer on every task, 21/21 | [seven-cores A/B](research/2026-10-24-seven-cores-ab.md) §2.2 | total spend about even (ratio 1.02), 3.3× tokens, ~23 s slower; a short headless lead |
| Share | project note followed: 9/9 right vs 0/9 (McNemar p = 0.004, Holm 0.016) | [seven-cores A/B](research/2026-10-24-seven-cores-ab.md) §2.1 | 3 tasks × 3; hub memory through start hooks not tested |

## Round 5: large real tasks (2026-10-26/27, dev set)

Ten real changes from this repository × 2, a sonnet-medium lead, hidden tests; details and every arm in the
[round-5 report](research/2026-10-26-r5.md). **Dev set, signal only**: the tasks were also used while fixing ccx,
and this run came before the clean-environment checks ([r5 plan §8](research/2026-10-26-r5-plan.md)). It does not
change the feature numbers above.

| Run | Arm | Right | Cost per success | Wall, median |
|---|---|---|---|---|
| r5h | ccx2 (ccx as the agent-delegate skill teaches it) | 19/20 | $0.135 | 236 s |

The four ccx2 runs after the fixes (r5e–r5h) were 19, 20, 18 and 19 out of 20, at $0.116–0.135 per success; r5h is
not the best of them. For comparison, from earlier runs on older ccx (the lead doing it itself was not re-run after
the first run): the lead doing it itself 19/20, $0.211, 94 s, and the built-in sub-agent 19/20, $0.155, 278 s (both
first run); the built-in sub-agent with the same lean recipe (builtin2, r5d) 17/20, **$0.114**, 276 s, cheaper per
success than r5h ccx2. Right answers also hid harness problems: the
[harness audit](research/2026-10-28-harness-audit.md) found that every right ccx2 unit in r5e–r5h (76/76) failed at
least one harness criterion, none of the 80 passed all of them, and the harness macro was 0.67. The report's §7 table
stops at r5f; the r5h row uses its definitions (total spend of the 20 units / units right; plain median of the 20
walls) on the same results file.

<a id="measured-2026-10-24"></a>

## Measured (2026-10-24, ccx 0.4.0)

All from real runs on a real machine; method, raw tables and limits in the
[measurement report](research/2026-10-24-h11-e8-f9-measurements.md) and the
[seven-cores A/B](research/2026-10-24-seven-cores-ab.md). **The unfavourable results are here too.** The last column says whether a number is
measured or extrapolated.

| Question | Result | How sure |
|---|---|---|
| Does handing small tasks to Codex save anything? ([seven-cores A/B](research/2026-10-24-seven-cores-ab.md) round 1: 7 Python tasks (4 small, 3 medium) × 3, sonnet lead does it itself vs delegates to Codex luna low, paired) | **Total spend about even: ratio 1.02** (median $0.0344 → $0.0351; sign test over tasks p = 1). **Total tokens 3.3×** (35.6k → 119k), **about 23 s slower** (10.9 → 33.7 s). The lead made **one request fewer on every task** (3 → 2, 21/21). Right 21/21 done by the lead, 18/21 delegated (the cheap sub-agent got one medium task wrong 3/3). An earlier batch (PR #6): a haiku lead that reran the tests after delegating saved no request and paid more. | **Measured**; 5–15-minute tasks, a short headless lead |
| And with a real, long-conversation lead? | One request fewer ≈ 352k tokens not re-read (the 7-day median in the next row; the later, longer window gave 225,389, see [Lead re-read per request](#lead-reread)) ≈ **about $0.07 saved per small task at Opus cache-read price, about 23 s more waiting**, possibly wrong; a lead that doesn't save the request pays about $0.003 more. | **Extrapolated, not measured** ([A/B](research/2026-10-24-seven-cores-ab.md) §2.2) |
| Where does the money actually go? (real sessions on this machine, 7 days; a longer window gave a lower median, see [Lead re-read per request](#lead-reread)) | The Claude lead re-reads a median **352k tokens, $0.11 per request**, 99% cache reads; all ccx sub-tasks in the same week: $0.42. So the lead's own re-reading is what to cut. | **Measured** (a reading of session files, 2026-10-17–24) |
| Do Codex's own sub-agents get used? | On gpt-6-luna low, **0 of 5 runs started one**, even when asked explicitly; on vs. off differ within noise. Higher models not tested. | Sure for luna low only |
| From a handoff alone, can the next agent say where things stand? | 3/3 in controlled runs (including one killed midway); a real long session failed at first (the plan was read stale), right after the fix. | One real session |
| Slim start of a Claude sub-agent | Fixed context per request 46k → **13.6k** tokens | Single run |
| Accounting vs. Codex's own weekly quota | **$2.8–4.4** API-equivalent per 1%, stable across 4 windows | 4 windows |
| Tests | Run in CI on Linux, Windows and macOS × Python 3.11–3.13 (the count has grown since 0.4.0 and is not repeated here) | Logic only, not real CLIs |

<a id="how-savings-measured"></a>

## How savings are measured

- **AE$ (API-equivalent USD):** tokens × list price, per bucket (fresh input, cache write, cache read, output).
  Subscriptions don't bill per token, so AE$ is the common yardstick. Against one real run it was 1.5% from
  Claude's own reported cost.
- **Estimated saving per delegated task (a model, not measured):** the task-sized part of the sub-agent's tokens
  (fresh input and output, minus its cache reads and writes (~93k tokens a run in round 2: the run's whole input,
  mostly cache reads, not a one-off start-up; a fixed prefix, Codex median ~18-25k and Claude ~13-15k,
  re-sent on each of a run's ~5 requests), and for Codex, which reports no cache writes, the ~20k tokens a run reads fresh before it touches the task, per
  docs/research/2026-10-25-warm-lanes.md; Gemini is assumed to be the same) at the lead model's price, minus what the task cost with its reviews, minus the brief/review
  overhead. Reported with a bootstrap 95% CI. Until 2026-10-29 all the sub-agent's tokens were priced at the lead's
  price; that put the demo at about $2.97 "saved" on $0.49 spent while the measured totals were about even, so it
  is kept only for comparison (`saving_old_model`, left out when a trial measured the saving). It is not an upper
  bound: a lead with a long conversation re-reads its whole context on every request, so doing a task itself can
  cost more than either figure. `ccx ui`, `ccx report` and `ccx stats --summary` show the spend
  first and this estimate after it, labelled. A `ccx trial` with enough tasks replaces it with a measured value.
- **Measured A/B (off by default):** with `defaults.ab_self_rate` above 0 (e.g. 0.1), that share of the tasks that
  would have been delegated is randomly handed back to the lead. Costs are compared at the same difficulty, which tests the estimate
  above.
- **The lead's own usage** is read from each tool's session logs (Claude `~/.claude/projects`, Codex
  `~/.codex/sessions`). Sub-agent sessions are excluded so nothing is counted twice.

## Tests

```bash
python -m pytest -q tests        # or: python -m unittest discover -s tests
```

The tests drive fake codex/claude/gemini CLIs (`tests/fakes/`). They cover:
- argv and stream parsing;
- escalation, resume, quota fallback and timeouts;
- the depth guard and incremental memory;
- sync idempotence and backups;
- the learning loop and the dashboard.

GitHub Actions runs them on Linux/Windows/macOS × Python 3.11–3.13. **The tests prove the logic, not that the real
CLIs work on your machine.** Run `ccx selftest` there; the acceptance list is in
[docs/DESIGN.md](DESIGN.md#acceptance).

## External facts checked (2026-10-22 to 11-03)

- **Real quota samples (imported 2026-11-03):** scrubbed Claude Code 2.1.316 stream-json refusal from local hub
  `ccx/runs/20261031-223738-d679/events.0.log:6-8` (2026-10-31 local / 2026-11-01 UTC), four probe costs from
  `ccx/quota-refresh.jsonl:1-4` (2026-11-01–03 UTC; $0.0001826–$0.000185 each, below $0.005), and paired window
  readings from `ccx/quota.jsonl:393-394,401-402,411-414` are preserved in `tests/data/real_signals/`.
  Replay checks classification, one fallback, the reset receipt and historical CLI pace arithmetic; it does not
  establish live automatic fallback. No real Codex limit error was found in 477 event logs at the 2026-11-03 import (271 identified as
  Codex); Codex 429 coverage remains **synthetic**. Session/event/message/request IDs were replaced; original
  refusal text, field structure, timestamps and costs were kept. No paths, machine names or emails occur in the
  selected rows.
- **codex-cli 0.164.0** `exec --help`: `--json`, `-m`, `-c`, `--output-schema`, `-o`, `--ignore-user-config`, `--ephemeral`, `exec resume <id>`. A lean start (`--ignore-user-config`) must keep the user's `windows.sandbox`, or read-only rejects every command on Windows.
  `resume` takes no `-s`, so the sandbox is set with `-c sandbox_mode=…`.
- **Claude Code 2.1.309** `--help`: `-p --output-format json|stream-json` (stream-json requires `--verbose`),
  `--model`, `--effort low..max`, `--json-schema`, `--resume`, `--strict-mcp-config`. Measured:
  - the first event carries session_id;
  - the final result event carries `structured_output`, `usage`, `total_cost_usd`;
  - `--resume` reports per-call usage;
    **Clarification (2026-12-02, Claude Code 2.1.309 and 2.1.316, [#817](https://github.com/SUPERD6/relayline/issues/817)).**
    “Per-call” refers only to `result.usage` for the main conversation. If one call spans multiple turns,
    the last `result.usage` covers only the last turn. On resume, `modelUsage` (tokens by model) and
    `total_cost_usd` (cost) include the entire session up to that point. To count just this attempt, ccx
    subtracts the pre-resume `cost-state` from those totals when the figures pass its checks.
  - a headless start with default flags is ~46k tokens, written to the 1-hour cache; with ccx's slim flags ~20k, and a repeat start (any project, within the hour) writes only ~0.65–2k.
- **OpenAI GPT-6 docs:** `gpt-6-astra` / `gpt-6.1-sol` / `gpt-6-luna`; 6.1-sol efforts low/medium/high/xhigh/max.
- **Codex hooks docs:** `[[hooks.SessionStart]]`; stdout is injected as developer context; new hooks must be trusted
  in `/hooks`.
- **Gemini CLI 0.65.0** `--help` and bundled source:
  - `-p` runs headless, appended after stdin;
  - `-o stream-json` emits init / message / tool_use / tool_result / error / result events;
  - also `--approval-mode plan|auto_edit`, `--session-id`, `--resume <uuid>`;
  - model aliases `flash-lite / flash / pro`.
- **DeepSeek docs:** Claude Code uses `ANTHROPIC_BASE_URL=https://api.deepseek.com/anthropic` and the key; ccx passes
  it as `ANTHROPIC_API_KEY` with `--bare`, so the caller's own Claude login never reaches DeepSeek (2026-10-24).
  Peak prices per 1M tokens (input / cache hit / output), off-peak half (read again 2026-12-23: the same; peak is
  01:00-04:00 and 06:00-10:00 UTC, Monday to Friday):
  - deepseek-flash $0.30 / $0.006 / $1.20;
  - deepseek-v4-pro $1.32 / $0.044 / $3.96.
- **DeepSeek Harness** (`dsh`, github.com/deepseek-ai/deepseek-harness, tag dsh-v0.2.1-rc.3, source read 2026-10-24,
  not installed here): `dsh --profile headless "task"` (or `-` for stdin) runs one task; `--json` prints
  session / status (step_end usage, turn_end reason) / text / tool_call / tool_result / final / error events;
  `--session-id <id>` continues a session. Token counts are disjoint (input excludes cache reads). No model or
  permission flag in rc.3: the model goes in a `--patch` overlay (`agent-default-model` row), the sandbox in
  `DSH_PERMISSION_MODE`. The base profile uploads session logs with DeepSeek requests by default.
- **Codex model providers** (Codex config reference, read 2026-10-24): `model_provider` + `[model_providers.<id>]`
  with `base_url`, `env_key`, `wire_api` (only `"responses"`); `openai`, `ollama`, `lmstudio` are reserved. DeepSeek's
  Codex page uses `base_url = "https://api.deepseek.com/"`, `wire_api = "responses"`. Measured with codex-cli 0.164:
  through a custom provider, `apps` and `plugins` send every connector's tool list (219k input tokens for "reply OK",
  10k with `--disable apps --disable plugins`), so ccx disables both, and Codex's own sub-agents, for provider runs.
  Codex warns "Model metadata for `deepseek-flash` not found" and uses fallback metadata; the runs still finish.
- **Smaller APIs** (Anthropic-compatible endpoints for Claude Code, read 2026-10-24; none run for real):
  - Kimi: `https://api.moonshot.ai/anthropic`, `kimi-k3.1-pro`; prices not readable (the table is rendered by script),
    so ccx refuses it until you add a price;
  - GLM (Z.ai): `https://api.z.ai/api/anthropic`; GLM-5.3-Flash $0.15 / $0.03 / $0.50, GLM-5.3 $1.4 / $0.26 / $4.4;
  - Qwen (Alibaba Model Studio, pay as you go): `https://{WorkspaceId}.<region>.maas.aliyuncs.com/apps/anthropic`, so
    ccx reads it from `DASHSCOPE_ANTHROPIC_BASE_URL`; qwen3.7-plus $0.4 / $1.6, qwen3.7-max $2.5 / $7.5 (Singapore,
    no cache price given: counted at the input price);
  - OpenRouter: `https://openrouter.ai/api`; no default model, give `--model` and its price.
  - Their pages set the key as `ANTHROPIC_AUTH_TOKEN`; ccx runs Claude Code with `--bare`, which reads only
    `ANTHROPIC_API_KEY` (sent as `x-api-key`). DeepSeek accepts that; for the others it is not yet confirmed.
- **Gemini pricing** (ai.google.dev/pricing), per 1M tokens (input / cached / output):
  - 3.5-flash-lite $0.30 / $0.03 / $2.50;
  - 3.8-flash $0.75 / $0.075 / $3.75 (until 2026-12-31);
  - 3.1-pro-preview $2.00 / $0.20 / $12.00.

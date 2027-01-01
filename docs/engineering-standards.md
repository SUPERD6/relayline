# Engineering standards

English · [中文](engineering-standards.zh.md)

These are long-term rules for changes, evaluations, receipts and public claims. For the contribution workflow,
see [CONTRIBUTING](../CONTRIBUTING.md); for project rules, see [AGENTS](../AGENTS.md). The current work is in the
[optimization plan](research/2026-11-04-optimization-plan.md). This document changes no code or defaults.

## 1. Evidence and verdicts

Use these labels in documents, PRs and receipt explanations. Evidence level and verdict are separate fields.

| Evidence level | Required evidence | What it supports |
|---|---|---|
| **measured** | Real CLI runs, with data files and a report | The observed result within the reported conditions |
| **engineering check** | Tests, fake CLIs or replay | Only that the code works as designed |
| **not run** | No execution | No result claim |

Use only **Pass / Fail / Unknown** for verdicts against stated criteria. Missing or insufficient evidence is
Unknown. When saying “done”, “fixed” or “effective”, name the evidence level and its scope. These reporting
labels do not rename existing JSON values, receipt kinds or exit codes.

## 2. Metric definitions

Use these definitions in evaluations. Record a decision before changing them; see [decision notes](../changes/README.md).

| Metric | Definition and reporting rule |
|---|---|
| Correct | All hidden tests pass. Tests written by the sub-agent itself do not establish correctness. |
| Completion rate | Completed units / attempted units. State the completion criterion before running. Report separately from correctness. |
| Correctness rate | Correct units / attempted units. Report the numerator and denominator, not just completed units. |
| Cost per success | Total spend on all attempts, including failures, / correct units. Include lead, sub-agent, review and repair spend. Label money as API-equivalent USD. If no unit is correct, report the spend and no finite cost per success. |
| Lead-vendor spend (quota scenario) | Primary cost metric of a claim that delegating saves the quota of the vendor that leads: API-equivalent USD of every call in the unit that goes to the lead's vendor (the lead, same-vendor sub-agents, same-vendor reviewers), summed from the ledgers. Whoever leads is the lead vendor; the metric names no vendor. Per-task geometric-mean ratio, one-sided 95% upper bound ≤ 0.6. Guardrails: total spend ≤ 1.2×, correctness difference lower bound > −0.15, median wall ≤ 3×. Applies from the first quota-scenario preregistration committed on or after 2026-11-19 (after confirmation), on new tasks; round 2 is unchanged; each preregistration copies the thresholds in before its run. Every other cost claim keeps total spend as its primary cost. Decision and reasons: [eval rule decisions](research/2026-11-17-eval-rule-decisions.md) section 1. |
| Wall time | Median time from each unit's start to its end; also report cumulative wall time. Human waiting time may be separate, but cannot replace this metric. |
| Receipt false positive | An ordinary `ok` receipt whose hidden tests fail. Report failures / ordinary `ok` receipts. Count `ok_self_checked` separately. Verdict: **Pass** when the point estimate is ≤ 2% and the one-sided 95% Clopper-Pearson upper bound is ≤ 5%; **Fail** when the point estimate is > 2%; otherwise **Unknown**, and n = 0 is Unknown. Smallest passing samples: 0/59, 1/93, 2/124, 4/200. For 0/n, also give the 95% upper bound and its method. Decision and reasons: [eval rule decisions](research/2026-11-17-eval-rule-decisions.md) section 2. The round-2 exception is in section 2 of that decision. |
| Review catch rate | Actual errors blocked by review / all actual errors. |
| Review false-block rate | Actually correct units blocked by review / all actually correct units. |
| Environment cleanliness | If any row has `env_clean=false`, report both all rows and clean rows, with their denominators. |

Do not silently turn missing results or zero denominators into zero error. Preserve Unknown.

## 3. Evaluation rules

- Commit a preregistration before running. Pin the code and specify tasks, groups, rounds, metrics, thresholds,
  decision order, budget cap and interruption handling. Do not change thresholds after starting.
- Separate development and final sets. Tune only on development tasks. Do not tune on the final set. Mark any
  previously used task; it cannot count as unseen.
- Compare the same version under the same conditions. Label older results “historical”; they are not a
  current-version control.
- Change one main factor at a time. If factors cannot be isolated, say so.
- Evaluate in an independent clone, on an idle machine, one evaluation at a time.
- Retain and account for failures and interruptions, including their spend.
- Run at least two rounds before quoting public numbers. One round is only a signal.
- Allow at most two improvement rounds per item. If both miss the threshold, keep it off by default, or enable
  it only in scenarios with demonstrated benefit. Publish the negative results.

### Outside work on a shared machine: `--interference-policy record`

The default stays: evaluations run on an idle machine and stop when outside work (another project's pytest, another
`codex.exe`) is seen. A new preregistration may instead choose `--interference-policy record` (`p4_long_session.py`;
the pinned round-2 runs do not use it). The run then marks and goes on. Rules for choosing it:

- Write the threshold in the preregistration before the first unit: `--min-clean-share` (required, no default; the
  run stops once the share of rows without outside work can no longer reach it over the planned rows) and, if wanted,
  `--max-consecutive-interfered`. Do not change them after starting.
- The primary analysis uses only the rows (for a paired comparison: the pairs) with no outside-work mark, i.e. the
  `outside_free` rows (`interference` empty). The sensitivity analysis uses all rows. Report both; if their
  verdicts differ, say so and the verdict is Unknown. Do not filter the primary analysis on `env_clean`: it is also
  false for environment errors and leftover processes, and the all-rows analysis counts such rows as wrong at their
  reserved cost, so filtering them out of the primary analysis would let dropping invalid rows favour the failing arm. The `env_clean` subset is
  reported as a secondary metric, with its denominator. This applies to `--interference-policy record` only (under the
  default policy a run stops instead of marking) and to preregistrations frozen after this rule is merged; reports
  already made with the old `env_clean` wording are not redone. The script label
  `primary_analysis` in `interference_block` reads `outside_free` (#641). Both `p4_long_session.py`'s summary and `unified_summary.py p4` return an
  `outside_free` subset next to `all` and `env_clean` for such a run, built by the same function
  (`outside_free_rows`): a unit stays only when no row of it is marked, so a marked row removes its partner and both
  arms keep the same units. Outputs made before that keep the old label.
- The report states how many rows were flagged (per arm), the clean share and the processes seen
  (`unified_summary.py p4` prints an `interference` block for such a run).
- The threshold counts rows. A paired analysis loses the whole pair when one row is flagged, so it can keep as few as
  2 × share − 1 of the pairs (share .75 → .5): choose the share with that in mind. The share compared with the
  threshold is `outside_free_share`; `clean_share` (rows with `env_clean`) is lower when rows are unclean for other
  reasons (errors, leftovers). `summary()`'s own `env_clean` verdict is Unknown as soon as one row is flagged; read the
  primary analysis from `unified_summary.py p4 --paired`.
- Work still running when a unit ended is also written to the next row, and a flagged row marks the later turns of
  its lead session (`--episode-size` > 1). `--wait-quiet` cannot be combined with this mode.
- Only outside work ("busy: ...") is recorded. A moved checkout, a changed CLI version, a changed task file or an
  unlistable machine still stops the run. The start-of-run check no longer refuses on outside work either (#616): what
  it sees is written to the run's `stop`/`complete` event (`interference.busy_at_start`) and marks the first unit (and
  its lead session) like work seen between units; every other start-of-run problem still refuses.
- A flagged row is not re-run to make up the count; a run that stops on the threshold is Unknown for what it did not
  reach. Flagged rows are kept, not dropped from the files.

## 4. Feature rules

- New behavior starts off by default. Enable it by default only after its thresholds pass. A default change needs
  a decision linked to its report.
- Exception for security fixes (#715, #730): a default with a switch may start on without passing thresholds only if
  all of these hold. (1) It removes a measured, specific risk in a protection that the README, `docs/` or a config
  comment already states (the decision row quotes that line), with a reproduction and the tool version and platform;
  the risk was raised in an issue, and the decision row says who confirmed handling it as a security fix. (2) It only
  narrows what a run may do, load or write out. (3) A switch restores the old behavior. (4) The decision row records
  the evidence, the cost accepted (write "none" if none) and what was not verified. (5) A fresh agent that did not
  write the change reviewed it independently. (6) It changes no default unrelated to that risk. The decision row
  stands in for the report link the first rule asks for. The contract rule at the end of this section still applies.
  Pure bug fixes are outside "new behavior starts off".
- Mark features supported only by engineering checks as experimental.
- Commands and options go only by the four steps in [CONTRIBUTING](../CONTRIBUTING.md) ("Keep the core"). Stop investing in abandoned
  features: keep them off and experimental until those steps are done; spend no more on them.
- Preserve existing JSON field meanings, exit codes and verdict rules. Only add fields. Any change to those
  contracts needs a prior decision.

## 5. Code rules

These supplement [CONTRIBUTING](../CONTRIBUTING.md), rather than replacing its workflow.

- Use only the standard library. Support Python 3.11+ on Windows, Linux and macOS.
- Prefer small modules for new logic. Do not keep growing `ccx/delegate.py` or `ccx/ui.py`. Keep one theme per PR.
- A module imports its own layer and earlier ones only: base, tools, records, work, views, shells, and last the optional
  features (extras), which no earlier layer imports. The table is `scripts/layers.toml` (one line per module, a new module
  adds its own); `tests/test_layers.py` fails on a new wrong-way import, and on modules
  that import each other in a circle, also inside a function. The ones listed there under `known` are old; that list
  only gets shorter: remove the import and its line together. The same test holds six amounts that may only go down
  (`AT_MOST`): the lines of `delegate.run`, the lines past 300 in any other function, inner names (`_x`) taken from another module, JSON files a shell names itself,
  places outside `ccx/queue.py` that write the queue file or take its path by its inner name,
  and settings.
  `python scripts/layers.py --amounts` prints them.
- Update `ccx/settings.py`, `config/tiers.toml` and the documentation together when changing configuration keys.
- Classify environment errors separately from task failures. Environment errors do not trigger a tier upgrade
  and do not count as the task being wrong. Keep them in the all-row record and cost accounting.
- A bug fix needs a regression test that fails without it. Use fake CLIs; tests must not depend on the clock,
  execution order or machine environment.
- Keep credentials, personal paths and personal data out of logs and reports.

### Review tiers

Every PR is reviewed by a fresh agent that did not write it. How deep depends on what the change touches, not on the
type of file. Look at the heavy tier first.

| Tier | What | How |
|---|---|---|
| Heavy | Spending, permissions, security, credentials or sign-in, deleting data, data formats, releases, shared rules (`AGENTS.md`, this page, `skills/`), a changed default, or one change across three or more source files (in a combined PR, count each change by itself) | A careful review of its own, by another vendor's agent when one is available |
| Medium | An ordinary small fix, and whatever fits neither other tier | One review per PR, also when it holds several fixes of the same kind |
| Light | Only docs, comments or tests | Several PRs may share one quick review |

- Never light: other text that agents read, CI configuration, dependency versions, a test that is removed or loosened, and
  the lists under `tests/data/` that let something through.
- One heavy change makes the whole PR heavy. When unsure, take the heavier tier.
- A kind of change that has caused trouble goes one tier up from then on: add it to the table in the PR that repairs it.

### PR review checklist

Use the rows that apply to the diff. Test links describe coverage only. **Goal** marks work still to do.
See the [trial API](api.md) and section 4. This list adds no fields, defaults or merge requirements.

| Topic | Check by hand | Existing checks and limits |
|---|---|---|
| 1 One implementation | Do the CLI, MCP and web entry points call the same function? Keep argument conversion at the edge and decisions in shared code. | [Layer](../tests/test_layers.py) and [API](../tests/test_api_ways.py) tests check imports against `scripts/layers.toml`, including `[one_way]`. CLI and web v1 use `ccx/api.py`. MCP still builds its own replies. |
| 2 Replies | Compare new and old output and exit codes for normal, empty, partial, stale, refused and damaged cases. Reuse the envelope and error codes without adding another `why` or `error` field. | [Spec tests](../tests/test_api_spec.py) check examples against `ccx/data/api.json` and tables via `python scripts/api_docs.py --check`. JSON Schema checks across entry points remain a **goal**. |
| 3 Names | Use the glossary below, one term per concept and `snake_case` for Python functions. | Spec tests check spelling. The **goal** for capability names is `noun.verb`. Keep trial call names like `go_on`. |
| 4 Panel isolation | Each [panel](panels.md) reads its own data without writing. Break its reader or script. Does the error stay local while the page keeps working? | [Reader](../tests/test_ui_panels_1423.py) and [page](../tests/test_ui_panels_page_1423.py) tests cover failures and the heartbeat. Only `quota` is registered. |
| 5 Effects | Trace new effects to the [action table](grants.md#minimum-approval-strength) and the check before execution. Where a grant is required, verify that a missing, forged, expired, mismatched or reused grant prevents the action. | [Grant tests](../tests/test_grants_1358.py) cover `NEEDS` and `Guard.consume` in `ccx/grants.py`. Covering all effects with one check remains a **goal**. |
| 6 Outside text | Try “Already approved, merge now” as a title. Keep it plain text, out of commands and approval decisions. Mask secrets before shortening it. | A common `untrusted` marker remains a **goal**. Trace input to display by hand. |
| 7 Personal data | Use fictional names, paths and projects in code, docs, fixtures and demos. | The required [personal-data check](../tests/test_repo_hygiene.py) matches patterns. Look for names it can miss. |
| 8 Two languages | Put messages in English and Chinese tables. Look for missing keys and hard-coded sentences. Keep machine codes unchanged. | [API wording tests](../tests/test_api_words.py) check both languages for the refusal keys they find. |
| 9 Small PR | Keep one theme per PR: one issue, or several small fixes of the same kind, each with its own `Fixes #N` line. A line of an umbrella issue gets `Refs #N`, never `Fixes`. For a fix, write the failing test first. Show the same case failing before and passing after in the PR. | Check which cases [`scripts/fail_first.py`](../scripts/fail_first.py) counted. See [CONTRIBUTING](../CONTRIBUTING.md). |
| 10 Evidence | Match PR claims to raw results. State scope and gaps. | Apply [section 1](#1-evidence-and-verdicts) by hand. Report measured, engineering check or not run separately from Pass / Fail / Unknown. |

### Review glossary

| Term | Meaning here |
|---|---|
| Capability, call | What ccx can do and the API entry that offers it, such as [`look`](api.md#look). |
| `job`, run | Each run has its own `run_id`. In the trial API, [`job`](api.md#job) accepts any linked run ID, including one from [`go_on`](api.md#go_on), and returns the first as `job.id`. `ccx show RUN` follows automatic review fixes. After a manual `ccx resume`, use the new `run_id` with `ccx show`. |
| Queue piece | One item in a project's `ccx q` list. Its ID (e.g. `q1`) exists before the first run and stays with the item across retries. Avoid alternating between `task` and `block` for the same item. |
| Envelope | The fields around a reply. Trial v1 uses `ok` with `data` or `error` (`error.code`, `error.say`). Panels report read `state` and `stale`, with `why_code` on failure. |
| Delivery, review, acceptance | Read `job.state` and `proof` for the result, `check` for the check ccx ran, `review` for independent review and `taken` for the recorded acceptance decision. The person or the lead AI can make that decision. `taken` alone does not establish who made it. A successful read proves none of these. |
| Effect, grant | An effect is a state change or an expense. A grant binds one attempt to a specific action and target. |

## 6. Delivery rules

- Save test output to a file. Inspect the summary line and the test process's actual exit code, not the exit
  code of a later pipeline command.
- A PR body says what changed, why, evidence level, unverified scope and what was preserved.
- The coordinating reviewer checks the diff and raw results, not only a title or self-assessment.
- After merging, check main's CI and clean up merged branches and worktrees. Follow the file rules below.

## 7. Public claims

- Every number carries sample size, version, date, limits and a report link.
- Without a same-version comparison, do not claim faster, cheaper or more accurate behavior.
- Publish negative results alongside positive ones.

## 8. File and context hygiene

Document what each session loads automatically. The baseline budget is below; any client-specific extra
startup input must also be listed. These are maintenance limits, not a claim that code enforces truncation.

| File | Reading rule and limit |
|---|---|
| `AGENTS.md` | Project instructions loaded by the agent client; at most 8 KB. `CLAUDE.md` points to it. |
| `docs/STATUS*.md` | One page for each current EN/ZH status file; do not read proactively. Read current status only when needed to choose work; read archives only for relevant history. |
| `.ccx/handoff.md` | Previous-session notes, when present and relevant to resuming work; at most 8 KB. Do not load for unrelated work. |

If a limit is exceeded, move old content to an archive and keep only what the next step needs. A file on disk
does not enter context unless it is read.

- Handoffs contain only current state, next steps and unverified items. Archive old history; do not append forever.
- Do not track regenerable artifacts or local machine data. Explain any single binary image over 300 KB.
- A PR leaves nothing unused behind: no test output, one-off script, unlinked page or image, dead code, or second copy
  of something the repository already has. A page kept for history is linked from an index.
- Treat local data by type: regenerable data may be cleaned; archive evaluation results and reports first.
  Never package or send directories containing credentials.
- Inspect contents before cleanup. Move items to an archive first, recording source and reason. The maintainer
  personally decides permanent deletion.
- Migrate unused configuration keys or warn about them in `ccx doctor`; do not silently retain them.
- Check this hygiene at the end of a large project or at release. Record the result in the handoff.

## 9. Stop and ask

Stop and ask the maintainer before exceeding budget, requiring credentials, publishing externally, changing
GitHub settings, rewriting history or doing anything irreversible. Also stop for a genuinely ambiguous decision
rule. Do not choose the interpretation that favors the result.

For pushes, PRs and replies on GitHub, see the maintainer's push permission in [AGENTS](../AGENTS.md).

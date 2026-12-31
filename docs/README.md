# Documentation index

English · [中文](README.zh.md) · back to the [project README](../README.md)

One line per page, in three groups: what a new user reads, the pages that explain a single switch or feature, and the
internal and history records. Every page also has a Chinese twin (`x.zh.md`) except the decision log, which is
bilingual in one file. This page moves, renames and removes nothing; it only points.

## 1. A new user reads these

| Page | What it is |
|---|---|
| [install](install.md) | Install, the first commands, and a credential-free walkthrough from a clone |
| [faq](faq.md) | Common questions, and how relayline differs from similarly named projects |
| [settings](settings.md) | The settings used day to day, one line each, and the switches not recommended after measuring |
| [advanced](advanced.md) | Every command, option and config key on one page, each labelled Shipped, Experimental or Measured |
| [features](features.md) | What ccx does and how, feature by feature, with the limits of each |
| [pipeline](pipeline.md) | A fixed pipeline from one sentence (`ccx way --preset`, experimental): set up your own lineup, preview, stop and go on, a spending cap, put it back |
| [split-and-dispatch](split-and-dispatch.md) | Say "split this up and get it done": the two ways to use it, and the split table you see |

## 2. One switch or one feature

Most of these switches are off by default; the [advanced](advanced.md) page says which.

| Page | What it is |
|---|---|
| [api](api.md) | The one interface for the command line, the MCP tools and the web page: calls, fields and words (on trial, not answered yet) |
| [acp](acp.md) | `[acp] agents` (experimental): driving an agent over ACP, how it differs from its own flags, and how to compare the two |
| [agent-modules](agent-modules.md) | `[modules] on` (experimental): adding another AI with one small file, what turning it on shows, and the three levels of proof |
| [swap-official-review](swap-official-review.md) | (experimental) handing the review to Codex's own review command and taking it back, with no change to ccx |
| [brief-check](brief-check.md) | The cheap static check that warns about contradictions in a task brief before an agent starts |
| [capacity](capacity.md) | How a "model is at capacity" failure is told apart from quota, auth and transport errors |
| [check-baseline](check-baseline.md) | `check.baseline` / `check.sensitivity`: rerun a failed `--check` on the clean tree to see if it was already failing |
| [walk](walk.md) | `ccx walk`: go through a changed page's steps in a browser before the review, with pictures (experimental) |
| [check-counts](check-counts.md) | When a `--check` command counts as passed: its tests ran, did not, or nobody can tell |
| [check-shell](check-shell.md) | Which shell runs a `--check` command on Windows, and `check.no_cwd_exe` for untrusted repos |
| [dispatch](dispatch.md) | `dispatch.cheap_first`: start a write task on a cheaper rung when an independent `--check` exists |
| [git-pending](git-pending.md) | The `git_pending` field every run records: conflicts, unstaged resolutions, merge or rebase left open |
| [lead-slim](lead-slim.md) | `lead.slim_small`: shorter guidance for the lead session on small tasks |
| [review-contract-diag](review-contract-diag.md) | `review.contract_diag`: an offline contract diagnostic before review that never changes a verdict |
| [self-first](self-first.md) | `routing.default self_first`: prefer doing the task in the current conversation |
| [small-tasks](small-tasks.md) | Small tasks are done by the AI you are using, not sent out; `routing.small_self_run` also stops an AI's own `ccx run`; `routing.strict_escalate`: an unchecked write skips the cheapest rung |
| [late-review](late-review.md) | `review.late`: work nobody can review now is marked and reviewed later (experimental) |
| [test-review](test-review.md) | `review.mode tests`: an independent reviewer writes tests from the task |
| [timeouts](timeouts.md) | `defaults.timeout_sec` per attempt, and what a timed-out run leaves behind |
| [go-on](go-on.md) | Work that a usage limit, a restart or a power cut stopped goes on by itself (experimental, off) |
| [user-words](user-words.md) | Carry the user's original wording to sub-agents |
| [credential-guard](credential-guard.md) | `security.credential_guard`: deny credential directories to sub-agents |
| [intake](intake.md) | Hand the lead a task from your phone, or use issues as an inbox |
| [board](board.md) | Open Claude Code, Codex and DeepSeek sessions in one project writing to each other |
| [shared-context](shared-context.md) | A short summary of what a session has been doing, passed to the other tools without reading each other's window |
| [relay](relay.md) | The quota relay (experimental, not recommended: use `ccx run --carry-on`, experimental too): continue on the other agent when one hits its limit |
| [relay-demo](relay-demo.md) | A manual-trigger relay demo (not a natural quota event) |
| [quota-event-log](quota-event-log.md) | A template and steps for recording a real quota event |
| [demo-script](assets/demo-script.md) | A 60-second video script for recording a real hand-off by hand |

## 3. Internal records and history

For maintainers and contributors. They describe the project's state, plans and evidence, not how to use it.

| Page | What it is |
|---|---|
| [STATUS](STATUS.md) | One page: where things stand, next three items, how sure we are |
| [STATUS-archive](STATUS-archive.md) | Older STATUS content moved out to keep STATUS to one page |
| [ROADMAP](ROADMAP.md) | The plan, its phases and gates, and the log of why it changed |
| [DECISIONS](DECISIONS.md) | The decision log: date, decision, why, where it is implemented (English and Chinese in one table) |
| [DESIGN](DESIGN.md) | The mechanism, layer by layer, with no personal paths or data |
| [engineering-standards](engineering-standards.md) | Long-term rules for changes, evaluations, receipts and public claims |
| [engineering-regressions](engineering-regressions.md) | Which paths the fake-CLI regression tests cover |
| [maintenance](maintenance.md) | Picking ccx up again after a pause: where the state is written, what is unverified, and how to run an evaluation honestly |
| [map](map.md) | The trade-off map: when handing work to another agent pays off and when it does not |
| [measured](measured.md) | Published measurements, with their limits, plus the [research reports](research/README.md) |
| [threat-model](threat-model.md) | Where text that can steer an agent comes from, what ccx does about it, and what is left to you |

# Small tasks: done by the AI you are using

[中文](small-tasks.zh.md)

As shipped, a small task is not sent to another agent: the AI you are talking to does it. `ccx route` and
`ccx propose` say `do-it-yourself` for a task of at most one source file (`routing.small_self`, on;
`ccx config set routing.small_self off` turns it off). Why: through a lead to the cheapest model, small exercises were
right 12/30 against 25/30 done by the lead itself, at 3.1 times the cost per success
([pg1](research/2026-10-31-polyglot-pg1.md)). Sent by a script with no lead and nobody checking, the same tasks were right
9/30, at 0.57 times the cost per success. The one-file limit itself has not been measured against others.

- **Name who does it and it goes there**, whatever its size: "let Codex do it", or your own `ccx run --to codex`. So does
  a piece of a split you asked for (`ccx q run`). The same holds when your AI names it for you (`ccx run --to codex`, or
  `to` in [the MCP tools](mcp-jobs.md)), with `--project` and `--autonomy` too. Only a very small task that names
  nobody is turned back, and the answer says how to give it out all the same: name who does it, or `--force`.
  A role (`--role`) names nobody.
- **It is one rule for every tier.** `save` and `cheapest` (`policy.picked`) used to send small tasks out as well, and
  `balanced` a one-file task with a long brief; now they do so only when this switch is off or in the cases below.
- It is not applied, and routing goes on as before, when your AI's own quota is nearly used up, when its conversation is
  very long, when only a ccx run gives what is needed (an undo snapshot, a worktree, another vendor), when a reader is
  asked for (`--mode read`), when the work is estimated at 45 minutes or more, and when the number of files is not
  known (a brief that names only a document, such as a plan, does not say it). `small_self.why` in the answer says which, except for an unknown size.

It is advice to the AI, not a lock: an AI that calls `ccx run` without asking first is turned back only when the task
is very small and it named nobody with `--to`. `routing.small_self_run` below also stops it at one file, unless you picked a tier.

## Two experimental switches

Both default to false. Existing commands, options, JSON meanings and exit codes remain available.

| Setting | Opt-in behavior |
| --- | --- |
| `routing.small_self_run` | Also for a task that names who does it: before `ccx run` starts or detaches, reuse the `routing.small_self` sizing rule. A known lead (not a ccx sub-agent, user or unknown caller) receives `state="small_self"`, `delegated=false`, advice and a `--force` hint. Exit 0 means nothing was delegated, as for the existing routing refusal. |
| `routing.strict_escalate` | In `ccx/plan.py`, unchecked writes and briefs matching the strict-interface rule skip the cheapest configured T1 rung (also Codex gpt-6-luna low). Stronger starts stay unchanged. This floor applies even with `--no-escalate`; it is not a retry. |

Run sizing uses `--files` or existing file paths named in the brief (documents alone
do not count), or the existing experimental cost proxy when
`routing.small_self_by=cost`. Unknown size keeps delegating. Existing picked-tier, large-context, tight-quota
exceptions remain; `--worktree` also keeps delegating. Read tasks bypass the small-task gate. `--force` bypasses
the small-task gate, not the independent strict floor. `routing.small_self` remains an advisory-only switch.

Strict-interface detection is a case-insensitive lexical rule: `strict interface` / `strict-interface`,
`exact signature`, `exact output`, `exact match` (space or hyphen), `must return/raise/accept/match`,
or `严格接口`, `精确匹配`, `必须返回`. It can miss paraphrases or match quoted text; it does not prove interface correctness.
An ordinary write with `--check` does not escalate unless this rule matches. The run's route adds
`strict_escalate` with the old/new rung and trigger flags only when applied.

`scripts/eval/r5.py run --arms ccx2small` is opt-in. It uses ccx2's lead and command wording plus an instruction
to implement locally on `state=small_self`. Its own hub sets and asserts both switches before launching the lead.
Rows record `small_self_run.applied` and the ledger decisions, even when no ccx run starts. This bundled arm
changes two controls together and cannot attribute an effect to either one separately. No paid evaluation was run.

Evidence: **engineering check** only; effectiveness **Unknown**. Conservative calibration keeps
`small_self_files=1` and `small_self_overhead_usd=0.035`; see the
[development-data report](research/2026-11-04-small-calibration.md).

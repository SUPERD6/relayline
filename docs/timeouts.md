# Attempt time limits and partial receipts

English · [中文](timeouts.zh.md)

`ccx run` and `ccx resume` already use `defaults.timeout_sec` for each CLI attempt, including retries.
The default remains **1800 seconds (30 minutes)**. It is not a total budget for all attempts, checks and reviews.
Change it through the existing configuration command; subsequent attempts read the setting when their run starts:

```sh
ccx config set defaults.timeout_sec 2400
ccx config get defaults.timeout_sec
```

On a timeout, the receipt adds `timeout_context` to that attempt. Only when the final run kind is `timeout` does it
also appear at the top level of the run record and the result shown by `run`, `resume` and `show`. A successful retry
keeps the earlier timeout evidence inside its original attempt, without a top-level timeout field.
Existing status, kind, exit codes, `result` and `files_changed` meanings stay unchanged.
In particular, the existing `files_changed` still contains the worker's structured report, when available. (A run that
failed otherwise and gave no report, or that another agent finished, also has there what git sees changed and the report
does not name, up to 30 names and then `files_changed_more`; a timed-out one has it here instead, #1860.)

| New field inside `timeout_context` | Meaning |
|---|---|
| `files_changed` | Actual paths relative to the Git root, from `git diff --name-only` against the existing snapshot and `git ls-files --others --exclude-standard`. No diff bodies or untracked file contents are read. Includes tracked edits/deletions and newly untracked files; excludes pre-existing changes and `.ccx/`. Works in both a worktree and the original checkout. `null` means Unknown when no Git snapshot is available or Git evidence cannot be collected. |
| `last_assistant_message` | Last nonempty assistant text in the captured CLI JSON event stream. For messages longer than 4000 characters, retain the last 4000, where the partial result usually appears. Tool output, reasoning and errors are excluded. `null` means no assistant message was captured (Unknown). |
| `last_assistant_message_truncated` | Whether the captured message exceeded the character limit. |

The existing `diffstat` still summarizes changes. Partial files stay in place for inspection and `ccx resume <run_id>`;
the additional evidence does not turn a timeout into success. Git evidence has the same limits as the existing
snapshot logic (for example, ignored files are excluded). No recursive filesystem inventory is performed outside Git.

## Optional reminder (experimental)

```sh
ccx config set defaults.timeout_reminder true
# Restore the default:
ccx config set defaults.timeout_reminder false
```

Default **false** preserves existing prompts. When enabled, each attempt's prompt states its configured limit in
minutes and seconds and asks the worker to write a partial result (changes, checks, next step) as the limit approaches.
This also applies to resumed sessions and retries. This is an **up-front instruction**, not a timed notification:
ccx does not inject a new message into a running CLI. Support for runtime injection is **Unknown** here, and worker
compliance with the reminder is **Unknown**. A CLI killed before emitting any assistant text has no recoverable message.

Evidence: **engineering check** only, using fake CLIs with a one-second limit; no real-agent run or measured benefit.
All commands/options and existing timeout classification rules are retained.

## Stall detection (experimental, off by default)

```sh
ccx config set run.stall_minutes 5
# Restore the default (off):
ccx config set run.stall_minutes 0
```

`run.stall_minutes` (default **0 = off**; fractions allowed) stops an attempt whose CLI printed **no event** — no line
on its stdout JSON stream — for that many minutes. ccx ends the whole process tree the same way as a timeout or
`ccx stop` (`kill_tree`). The attempt and the run are recorded as kind **`timeout`** with `"stalled": true`, and the
error reads `stalled: no event from <agent> for Ns`. Reusing `timeout` is deliberate: every existing timeout rule applies
unchanged — normally no climb to a stronger rung (under `dispatch.cheap_first` a timeout may move to the next rung,
and so does a stall), not learned as the model's failure, `timeout_context` and partial usage recovery,
and `ccx resume <run_id>` continues the same session. One thing differs from a time limit that ran out:

**Another agent goes on**, from the files as they are, between those `defaults.crash_fallback` names (as shipped Claude and
Antigravity), each once a job and under the job's one cap; not with `--no-fallback`. Only when ccx is certain that the stuck one is
over: its program has exited, what it had started was ended or has ended by itself (up to 7 seconds), and ccx could look at
everything it looks at. Otherwise nobody goes on, on another vendor or on the next rung, the run stays a stalled timeout,
and `takeover.not_switched` says what still runs or what could not be looked at. ccx cannot see a program that was given another
environment, or whose environment it may not read (macOS's own programs, another user's), and whose parent had ended before (Linux, macOS), or
that another service of the system started for it. An agent that may delegate itself (`defaults.max_depth` above 1) is never over for
certain: ccx does not follow what it delegated, so nobody goes on.

With 0 (the default) nothing new runs and receipts are exactly as before.

Limits: the only signal watched is the CLI's stdout event stream (all adapters stream JSON events). Session files
(e.g. Codex's rollout) are not watched; in the case that motivated this (#330) they had stopped too. A model that thinks
for a long time without emitting an event looks the same as a stalled one, so pick a threshold well above the longest
quiet stretch you expect (a high-effort reasoning step can take minutes). A single long tool command — a build or a
test suite — also prints no event until it ends, so the threshold must exceed the longest command the task may run.
Set too low, it takes the job from an agent that was at work, and the next one may be stopped at the same command.
`ccx ui` still shows a stalled run with the generic timeout wording.

Evidence: **engineering check** only, using fake CLIs with a three-second threshold; no real-agent run, no measured
rate of false stops. Do not turn it on by default before such a measurement.

## The computer sleeps, has no network, or has almost no disk left (experimental)

**Sleep.** The time limit of a sub-agent and of a `--check`, and stall detection, count only while the computer is awake: a
night with the lid closed neither uses them up nor makes a run look stalled. How long it slept is in the attempt's (or the
check's) record as `slept`, a part of its `seconds`. ccx knows a sleep by its own look at the clock coming
more than 30 seconds late, so a computer that stood still that long for another reason counts the same way.

**No network.** When an attempt lost its connection, ccx opens a connection to each AI tool's service, directly and through
the http proxy of this computer, and closes it; only the services' host names are sent, no login and nothing of the task.
If none answers, it looks once more after 5 seconds (19 seconds together at most), and then the run stops with kind
`env`: no other tool or tier is tried, because it would fail the same way, and nothing is learned about the model. The files
stay as they are; `ccx resume <run_id> --env-fixed` goes on once the network is back. If only one service is down, all is as
before. Codex does not give up by itself without a network: it waits, goes on when the network is back, and otherwise ends
at the time limit; the receipt then says `offline`. A queue and `ccx batch` start nothing more after either. ccx never says
"no network" when it cannot tell: with a SOCKS proxy, for a provider or a [module](agent-modules.md), or when a variable sends Claude Code or Codex to an
address of your own (`ANTHROPIC_BASE_URL`, `OPENAI_BASE_URL`: a gateway, a model on this computer). It can be wrong where a firewall
lets the AI tool out but not Python, or where the tool has a proxy or such an address only in its own settings file; then
switch it off.
Off: `ccx config set run.offline_stop false`.

**Disk.** No run starts while less than `run.min_free_mb` (100) MB is free on the disk of ccx's folder, the project or the
temp folder. The refusal says how much more is needed; nothing was sent or spent, and a one-time yes is not used up. 0 = do not look. 100 is an estimate,
not measured.

Evidence: **engineering check**. Sleep: a clock made to jump by 8 hours, no computer was really put to sleep. No network:
Claude Code 2.1.358 (ends after about 3 minutes) and Codex 0.164.0 and 0.180.0 (keep waiting) were run without a network and
without a login on Linux; what ccx does then was checked with fake CLIs. Antigravity's words for it are Unknown.

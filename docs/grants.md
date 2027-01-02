# One-use grants

English · [中文](grants.zh.md)

**Experimental.** Grants cover dispatch and the named actions below. The [person check](#person-check-windows-hello) that verified ones need is off by default.

A grant binds one random ID to an action kind, project, executor, exact payload and the target seen in the
preview (for example, the commit to merge). The guard builds the summary and a SHA-256 digest from that snapshot.
It also records the approval strength, source and deadline. The default lifetime is 120 seconds from drafting.

## Minimum approval strength

| Strength | Action kinds | Evidence |
|---|---|---|
| `verified` | `spend`, `write_mode`, `merge`, `accept`, `verify`, `undo`, `budget_up`, `say`, `memory` | A trusted verifier returns exactly `verified` in time. The guard records its name. |
| `recorded` | `cli_dispatch` | The guard stores `recorded:` plus a citation. It cannot confirm who approved. |

Unknown kinds are refused. A recorded grant cannot be upgraded.

## Person check (Windows Hello)

**Experimental, off by default, tried on one Windows 11 machine only.** It needs Windows 11 (build 22000
or later) with Windows Hello set up. A PIN, a fingerprint and a face all count. Once it is on, ccx asks in a Windows
window whether it is you:

- **In a terminal,** before a command that [the next start would tell you of](threat-model.md#what-only-you-decide): changing what may
  be spent, what AIs may do, or a setting for checks and reviews, for safety, for what goes to GitHub or for whether a start
  reports in full (`lead.slim_context`, `hooks.antigravity_start`, `hooks.timeout_s`), or landing work in a protected branch. It is the same whether you or an AI at your
  terminal typed it. Naming another AI or model for the work or its review (`ccx roles set`, `ccx models use`) is told, not
  asked. Your answer to what `ccx setup --advanced` asks at its end about going on past your plan changes what may be spent,
  so it is asked too. The window asks in one sentence, then shows the whole command and the folder (a long one
  without its beginning, none when the command names it). A command that does not fit is refused. With `--all-ready` it
  shows that word, not the pieces: a piece that gets ready while the window is open lands too.
- **On the dashboard,** in desktop agent mode, for the protected buttons [below](#dashboard-experimental). In the ordinary mode
  its buttons do not ask, except one that raises a queue's limit, which is a command as above, and starting the [first change of a project](threat-model.md#what-only-you-decide).

No answer is no yes. If you cancel, nobody answers within a minute, the machine cannot ask, or ccx cannot read the switch,
nothing is done (exit 2, `refused: person check`). A settings file that is UTF-8 but not valid TOML does not count as that when it does
not name `hello_verifier`. When the per-user file that says where your hub is cannot be read, no setting is changed and no AI is started, until you
put it right or set `CCX_HUB`. Everyday settings and landing work in an ordinary branch do not ask.
A look at a backup (`ccx setup --restore PACK` without `--yes`) asks as well, though the next start does not tell of it.
A higher cap for a job that goes on, or for a new one above your `[run]` caps (`ccx run`, `ccx resume`, `ccx way`), asks before the job starts,
and so does the [first change of a project](threat-model.md#what-only-you-decide). `ccx q confirm` asks in one case, whoever
types it: when more could be spent after it (a higher limit of the queue or of a piece, less noted as spent, or a
change to what says how the cost of a piece counts). The window says which amount becomes which, or for which piece the count changes. A look, setting lines aside and lines that raise nothing do not ask. Whose queue a folder that was moved has is no higher cap: that answer an AI
can give, and the next session's start tells you.
**With the person check off** an AI cannot give work that goes on a higher cap either: it waits for you to type the line
([what only you decide](threat-model.md#what-only-you-decide)).

A yes counts for one minute, once. The one exception is the `--max-usd` of a list that [goes on by itself](go-on.md): it holds
again each time, for the pieces that were in the list when that run began, and the window says so. After that minute
ccx no longer waits, but the Windows window may stay open, and nothing outside can close it. A PIN typed into it then does nothing: press Cancel in it. While such a window is open, of ccx or of another
program, ccx does not ask, as the new one would come up behind it: nothing is done, and it tells you to cancel that one first.

1. `ccx doctor --person-check check` says whether it is switched on and whether this machine can ask. It opens no window.
2. `ccx doctor --person-check try` asks once and allows nothing.
3. If that worked, add this to `ccx/tiers.toml` in your hub. To switch it off, take it out again; after a restore it may
   also stand in `ccx/settings.toml`, which goes before that file.

```toml
[security]
hello_verifier = true
```

On the machine it was tried on, both windows came to the front by themselves. The dashboard runs in the background, so the
[Windows foreground lock](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-setforegroundwindow) may
keep its window behind: click the new icon in the taskbar (it may look like PowerShell).

It shows that you are there, not that you meant it: an AI on your desktop can bring the window up, and a glance is enough for
your face. Read the text before you agree. It does not hold a program that changes ccx's files or environment.

The PowerShell script is fixed and gets the text as data. Characters other than ASCII and common
Chinese ones, with `，。、：；！？（）…`, are written as `\uXXXX`, and so is a backslash that
would read as part of such a code. A text that is over 512 characters with the words about the
minute is refused before any window opens. Only a finished `Verified` with this call's own number counts; an odd, extra or
late reply does not.

## Recorded dispatch (`ccx run`, `ccx q run`, `ccx q resume`)

Keep using `--approved` or, on `run`, a `--proposal` the person accepted. Such a yes is a note of what was said and no
proof that it is you: the command line cannot prove that. ccx turns down an AI it recognizes as one it gave a
job to. At an autonomy gate, each such
dispatch records the source and immediately consumes a new 15-minute grant. Without a gate these options
create no grant. A tier's automatic decision does not count as a person's yes.

Pass `--grant ID` to use an existing grant once, even without a gate. Only the Python API currently issues
stand-alone grants. No command does so yet.

The grant must match the project, executor and command. Only an explicit `--project` binds a catalog name.
Otherwise the project is the canonical working directory or queue root, independent of the autonomy level.
`run` also binds the mode, brief hash, requested model, effort, tier and check. A queue dispatch grant covers one batch
command at that root. It does not freeze individual items: without `--once` or `--retry`, the batch runs every ready piece until none
is left or it stops early, including pieces added while it runs.

A foreground grant refusal returns `delegated: false` and `grant.refused` in JSON (exit 0). Nothing is dispatched
and there is no fallback to `--approved` or `--proposal`. Each refusal adds a `grant_refused` event to the hub's
run ledger (`ledger.jsonl`) with the ID if available, reason, command and time. A mismatch leaves `grants.jsonl`
unchanged, so the original command can still use the grant.

With `--bg` the parent only preflights an explicit ID. The child checks again and consumes the grant.
If the `run` child refuses it, `ccx show <run_id>` shows a refused run record and `run --bg --wait N` exits 2
when it receives that record. The parent has no `grant.refused` field in this case. For a queue child, see the
batch log. `run --dry-run` leaves grants untouched.

A `cli_dispatch` grant is spent at admission. A later model check, proposal claim, busy session or queue
runner, or `ccx stop` can still stop the dispatch. Check the outcome before requesting another grant.

## Verified dispatch (experimental)

`run`, `resume RUN`, `q run` and `q resume` accept
`--grant ID` as a verified yes at the autonomy gate. Only explicit `run --mode write` requires `write_mode`.
The other cases require `spend`. The preview shows the effective mode, including inferred write access.

Give `run` and `resume` text or `--brief-file`. Neither reads stdin with a verified grant. Approval binds
the project, parsed options, requested agent and effective role defaults. ccx uses the checked copies of
`--brief-file`, `--user-task-file` and `--user-words-file`. `resume` also binds the earlier record and verdict,
plus the original task text and what was asked since if no session started. `run --after RUN` always binds and sends
these, as it opens a new session, and is refused when that text cannot be read; the preview names the review setting it takes from that run. Only a verified grant goes
with `--after`, a recorded `cli_dispatch` one is turned down.

Approval leaves the final `--to auto` choice, ccx settings and other project files open. `run` may reuse
a sub-session from the same lead conversation, folder and agent within the past hour. Use `--new` to start fresh.

With `--bg`, the parent only checks the grant. The child checks again and spends it. A refused child
leaves a run record or batch log. For a single task, the stop, session and model checks precede admission.
A mismatch leaves the grant usable for the original command. A changed target invalidates it. The `--bg` parent
only refuses a changed target and leaves the grant as it was. Another batch at work on the same pieces counts as
a change.
The receipt confirms admission only. Check the run for its result.

Set a total limit with `ccx q budget USD` first. An empty batch or exhausted budget blocks a draft, and so does a budget
with too little left for any ready piece, by what such a piece usually costs in this queue.
One grant covers the ordered batch, including waiting pieces and, for `q resume`, interrupted work.
`--retry` covers only the named failed or stopped piece and requires it to be ready to start again. After taking the runner
lock, ccx checks the full items, total spent and limit under the queue lock before spending the grant.
It rechecks each piece under the same lock when marking it started. New pieces, including split children,
and changed work, including new answers, need fresh approval. The result lists ready pieces held back
in `needs_approval`. Each start uses the lower of the approved and current limits. Concurrent runs can
overshoot the limit because their costs are recorded when they finish.

## Named actions (experimental)

These commands optionally take `--grant ID`.
The acting process checks the exact arguments and the preview again under the lock below. Without the
option they work as before. A grant for dispatch or a recorded yes cannot authorize these actions.

| Command | Kind | What must still match | Lock |
|---|---|---|---|
| `ccx verify RUN --ok 0\|1` | `verify` | Run record including any verdict | Verdict |
| `ccx q done ID… --ok 0\|1` | `accept` | Named items, runs being judged and working tree contents | The runs' verdicts, then the queue |
| `ccx q accept ID…` | `merge` | Destination branch and commit, named items, runs, source commits and contents, each piece's own check | Merge |
| `ccx undo RUN --apply` | `undo` | Undo snapshot, preview and project working tree | Merge |
| `ccx q budget USD` | `budget_up` | Current limit, including whether one exists | Queue |

One grant covers the exact list of named pieces. A merge preflights the entire list before spending it.
With `--grant`, accept a piece worked on in the project folder (no separate worktree) on its own.
Including it in a batch blocks the whole batch before the grant is spent.
If the target changed, even a failed preflight permanently invalidates the grant. An unchanged target that
cannot land yet leaves the grant available until expiry. Before committing each piece, ccx checks its
branch and contents, including any files under `.ccx/` that Git would commit. It rereads the queue item
and runs before landing and again before recording acceptance. A new rejection stands. The piece is
refused before landing or its merge is rolled back after the joint check. Dependents are skipped.
Rollback still counts as an attempt. Undo checks its snapshot, file lists and contents again before writing.
If Git doesn't ignore `.ccx/`, undo includes those files in the project contents. Changes to them
by another session invalidate the grant.

Git and previews run outside the grant ledger and queue locks. Merge and undo hold the merge lock.
`q done` reads working trees before locking the queue, recording a missing tree or non-Git folder explicitly.
The queue lock cannot prevent a file edit between that read and the claim. Under the lock, ccx rechecks
the items and runs. It then lets go of the queue, writes the runs' verdicts under their own locks, takes the
queue again and writes all queue verdicts together, unless a named item changed meanwhile. Cut off in between,
the queue has no verdict yet and the grant is used up: give the verdict again, with a new grant or without one.
Parent and dependency updates follow after release. Each working tree calculation has a 60-second timeout. A timeout during
preflight leaves the grant unused.

Do not combine `--grant` with `--all-ready`, `--dry-run`, `--sweep`, `--sample`, `--list`, `--dismiss`,
`--builtin`, undo preview or `--lower-only`. A grant refusal returns `grant.id`, `grant.refused` and `why`
(exit 2) and attempts to log `grant_refused`. A missing run or undo snapshot gives `invalid`. A grant ledger
read or write failure gives `ledger_io`. A `lock` refusal leaves the grant unused. A busy merge keeps its
usual `busy` response. A refusal after the claim, including loss of the queue lock, gives `outcome_unknown`.
If the action returned but its receipt could not be saved, `grant.state` is `done_unrecorded` and the action's
exit code stands. In both cases the grant is spent. Check the actual outcome before trying again.

## Dashboard (experimental)

With a verifier, desktop agent mode previews protected buttons and chat `ccx run`. Match the eight-character
fingerprint in the system dialog, then verify. The child command spends the grant. A background launch only
confirms startup. Check the run or log before retrying. Chat `discuss` and `say`, board replies, workbench
decisions and replies, and memory approvals remain copy-only. **While the [person check](#person-check-windows-hello) is
off, all protected actions fall back to copying.** The classic page always offers copy-only commands in desktop agent mode.
The preview lists each piece and its checks in separate fields. A newline in one undo path appears as `\n` inside a quoted name. In the system summary, `\u00b7` stands for a literal middle dot. A backslash is shown as it is, and as `\u005c` where it would read as part of such a code.
In a chat command preview, an invisible character such as a zero-width space appears as `\u200b`. A typed backslash followed by `u200b` appears as `\\u200b`.
The system summary shortens long project paths and branch names after accounting for escaped characters. Check the complete ones on the page.
Chat offers manual commands only for ordinary tasks, `ccx run`, `ccx discuss` and `ccx say`.
It uses the selected project and checked options, omits `--confirmed` and never copies a `review` shorthand.
Chat offers no command if the project is missing, a preview has expired, the command would read from standard
input or the arguments cannot be quoted faithfully.
Each `ccx ui` server allows one prompt at a time, so two servers can show two prompts.

Protected previews, including chat, allow 120 seconds for review and verification. Buttons and chat each
have 20 preview slots, including previews in progress. A full list blocks new drafts until a slot opens.
The page shows the 10-second retry delay for a failed identity check. After you cancel, the page says only that you canceled and nothing ran; the delay still applies. A verification error has a separate message.
The server checks the chat role and template before the prompt and again after verification. If either has
changed or the check cannot finish, the server discards the preview before prompting or refuses the grant
after verification. Preview again even if you restore the original settings.
For a button that starts an agent, the server does the same with the folders the agent would work in: the project's, a
resumed run's worktree and its repository, and for `q resume` those of the pieces it goes on with. If one of these
paths now leads to another folder, preview again. A folder replaced after the check and before the agent starts is not
noticed, nor is one on a file system that gives folders no number of their own.
The undo preview lists every file that the command will restore, move aside or remove from the Git index.
One file can appear on two lists. Index-only changes still require a terminal. The server checks the full
plan before the prompt and again before offering a prepared undo command to copy. If you enabled desktop
agent mode after previewing undo, preview again to see the full plan. The child checks the plan before writing.

The ready count is a preview, not a guarantee. `--budget` limits the agent's own sub-agents only.
If confirmation is interrupted, check the result before retrying, even when the command reports an error.

A desktop agent can click both preview and confirm. This cannot prove it is you. With `ui.agent_friendly` on,
the dashboard blocks the following actions while the person check is unavailable. It shows a command to copy
when it can identify the equivalent command. Review it in a terminal before running it.

- Starting or resuming work, including chat, queue resume and granting write mode.
- Verifying or undoing a run, accepting or returning work, and merging a queue item.
- Replying on the board or workbench and accepting a suggested memory. Declining a suggestion still works.

The server checks each request, including direct API calls and confirmations from an earlier preview.
If the verifier is unavailable or fails to load at confirmation, or the server cannot check its availability,
the confirmation code expires immediately. Before offering a protected button or chat command to copy, the
server rechecks the saved draft against the current action and its contents. Chat also rechecks the role and
template, even after a mode switch. Buttons prepared outside protected mode need a fresh preview once
protection is enabled. An earlier verdict still returns HTTP 403 without a command.
If saving the draft fails, content changes or the server cannot confirm a match,
the page clears the command and requests a new preview (HTTP 409). Otherwise an unavailable person check
returns HTTP 403. The page omits commands whose arguments cannot be quoted faithfully.
If verification expires or the outcome is unknown, the receipt stays visible and the previous command is removed.
The server records `person_check_refused` in `ledger.jsonl` with the route, action kind, reason and time.
A failed log write still leaves the action blocked.

If the server cannot read or parse the settings, it still serves the ordinary home page and reports the mode
as off in `GET /api/agent-friendly`. For writes it applies the desktop agent restrictions until it can read
the settings again.

Stop and handoff keep their two clicks. Budget buttons use `ccx q budget USD --lower-only`. Under the queue
lock this can set the first limit or keep or lower the current one. A raise leaves the limit unchanged and
returns `refused: raise` with the current budget and a nonzero exit code.

Only a terminal can turn the mode off with `ccx config set ui.agent_friendly off`. With it off, ordinary
controls work as before.

## One attempt per ID

```text
drafted → verifying → approved → consuming → done or unknown
drafted → approved (recorded only)
drafted, verifying or approved → refused (permanent)
```

The guard locks `grants.lock` and rereads the append-only `grants.jsonl` in the hub state directory for each
update. A damaged line or an unavailable lock blocks the action; a last line that was cut off is set aside (see
Limits). `consume(id)` uses the registered reader to check the live target and checks the deadline again after
the read. A changed target, expiry on either clock or a difference of more than five seconds between the two
remaining times invalidates the grant.

The guard flushes and syncs `consuming` before passing the frozen payload to the registered executor. A crash
can leave `consuming` in the ledger. An executor exception means `unknown`. If the action returns but the receipt
cannot be saved, the caller gets `done_unrecorded`. All three count as used. Check the outcome before requesting
a fresh grant.

## Limits

With the person check on, verified actions can resist desktop agents clicking buttons,
forged text approvals, stale previews and double clicks. Call `consume(id)` while holding the action's own
lock (merge lock, queue lock), so its target read is the recheck under that lock. Lifetimes are capped at
one hour.

A last line that was cut off while it was written (a full disk, a crash) is no record. If it was to come before
an action, the action did not start; if it was the receipt after one, the grant counts as used already. The next
grant update moves the line to `grants-cut-off.jsonl` beside the ledger and says so. The grants before it still
count, except an open one the line could belong to (every open one when no ID can be read in it): it is refused,
so ask again. `ccx doctor` shows the file until you delete it.

Any other damaged line refuses every grant update and names the line; `ccx doctor` names it too. A person then opens
`grants.jsonl`, checks whether that line's action actually happened, and removes or repairs the line. If it happened, or
you cannot tell, do not let the grant go back to `approved`: repair the line, or wait until the grant has expired before
you remove it.

An agent with terminal access under the same OS account can edit the ledger or code. The module cannot protect against
that.

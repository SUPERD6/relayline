# What ccx does, and how

English · [中文](features.zh.md) · back to the [README](../README.md)

Experimental, off by default: [carry original user wording to sub-agents](user-words.md).
Not recommended, off by default: [quota handoff](relay.md); use `ccx run --carry-on` instead (experimental too).

Receipts also report [pending Git steps](git-pending.md); optional parent-side conflict staging is experimental
and off by default.

## Desktop agent mode for `ccx ui` (experimental, off by default)

Run `ccx config set ui.agent_friendly on`, then run `ccx ui`: it opens the overview in this layout instead of the chat page. A home page that is open takes it on after a reload.
To switch in the browser, open the printed address first, then visit `/settings` on the same host and port
in that tab. The agent view also has the setting at the bottom. Reopen the home page to apply a change.
Only a terminal can restore the ordinary overview with `ccx config set ui.agent_friendly off`. Set `ui.lang` to `zh` or `en`
with `ccx config set`, or leave it unset to follow the browser.

The top shows pending decisions, what else waits for you (with the line to type), recent independent reviews and each capped
queue's remaining budget ("at most" when what some step cost is not known).
Select a project and describe a read-only task to see commands for Codex and Claude.
While the [person check](grants.md#person-check-windows-hello) is unavailable, sensitive actions are copy-only and budgets cannot increase.
For a new task or board reply, the page checks the project folder with the local server before showing commands.
The check sends only the project ID and, for a reply, the message number. If the folder or reply target cannot be
confirmed, the draft stays on the open page without a command. Check the folder again in the terminal before
running a copied command. It can change after the page checks it.
A reply stays with its original message, including the sender and the text beyond the first line.
A chat preview requires the same project folder even when a new folder has the old name.
Check the preview before confirming an allowed action. The receipt stays in place until the next action.
Choose **Refresh tasks and progress** at the bottom to update the cards and discard the preview.
The page never moves tasks automatically. A part whose data cannot be read says so on its own; the other parts
and the refresh button keep working (malformed task pieces affect every part that reads them: tasks, decisions,
reviews and progress). Runs at `/runs`, static exports and `--workbench` keep their own views.
No desktop agent has been tested live. ccx does not read the screen or drive the keyboard or mouse.

## See delegated work

`ccx ui --overview` links to **Runs** (`/runs` or `/#/runs`). All saved runs, including live ones, have project/status/date
filters, sender, agent:model:effort, task, API-equivalent cost, wall time and receipt. Lists and details refresh
every five seconds. Each `/runs/<id>` page has five open sections:

- Brief, shared context and a collapsible final prompt.
- Activity from Codex exec JSON/rollout or Claude stream-json: reads, commands with recorded exits, changes and
  messages. While exec stdout is buffered, running runs use their native session file when available. Missing
  times/exits remain unknown; at most 1200 recent events are shown. Artifact truncation is marked.
- Checks, `covers`, `basis_changed`, `added_to`, and the last 800 output characters.
- Reviewer, verdict, original `[must]`/`[should]` items and linked repair rounds.
- Receipt: request count, first input prefix, cost, recorded quota units, wall time and `ccx show` kind. Snapshot
  diff reuses the decision-card reader. Undo and verdict actions open the existing two-step card.

The home and conversation pages include a command composer. Plain text previews a read-only `ccx run`; explicit
commands are limited to `ccx run`, `say`, `review`, `discuss`, `show`, with an option allowlist. `ccx review ID` is
a UI shorthand that previews an actual read-only run; there is no CLI review verb. Its full brief, result and
snapshot diff are saved as a review artifact inside the source run, and argv passes only `--brief-file <path>`
so a large diff does not exceed Windows' command-line limit. Select a project, read the
exact argv and cost estimate (unknown when unavailable), then confirm with a separate click. Its nonce expires
after 60 seconds and works once. Editing the draft clears the preview. Input is capped at 4000 characters.
No shell is involved; arbitrary cwd/file-input options and shell checks are refused. Stop, undo and resume stay
on decision cards. Ledger audit events and board messages carry `via=ui`, without duplicating spending rows.
Demo spending actions confirm as a simulation and start no agents.

While the UI server is open, its observer writes deduplicated `kind: run` start/end board notices, shown beside
ordinary threads with links to details. Finished historical runs are not backfilled; notices are not emitted
while the UI is closed. The delegation engine is unchanged. `ccx demo` enriches its isolated fixtures on opening
the live UI; static export remains read-only.

## Seven things it does

| | What | Where it stands |
|---|---|---|
| **1. Each other's lead and sub-agent** | Claude Code leads and Codex works, or the other way round; DeepSeek leads too (as `dsh`, or as Claude Code on a DeepSeek model) and takes work (through Claude Code, Codex, or `dsh`); Gemini CLI takes work (experimental, untested). One adapter per CLI; `ccx agents` lists what each can do, the version tested, official or community. | Both directions run for real; DeepSeek as lead (dsh, and Claude Code on DeepSeek) and as sub-agent (all three routes) for real; Gemini experimental, untested |
| **2. Two models talking directly** | `ccx ask` gets a quick second opinion from the other vendor; `ccx resume` follows up in the same sub-session; `ccx say --to codex --now` pushes a message into a live Codex session (in the Codex desktop app not run live yet; `ccx send` can also do it); `ccx say` / `ccx board` let open Claude Code, Codex and DeepSeek sessions in one project write to each other (each turn sees what is new for it; Claude Code desktop only sees it on its next turn, a DeepSeek session runs `ccx board` itself); `ccx discuss` lets 2–3 models from different vendors talk a costly decision through (propose, find faults, judge; at most 3 rounds) and shows it as a conversation in `ccx ui --overview`. From outside: Remote Control from your phone, or `ccx intake` takes tasks you file as labelled issues in a private repository and reports back there ([docs](intake.md); `ccx intake` is not recommended, give the lead the issue link instead). | The first three work for real; `ccx discuss` ran for real twice, two vendors and then three (Codex, Claude, DeepSeek; [notes](research/2026-10-25-discuss-three-vendors.md)); `ccx intake` experimental: only with a stand-in `gh`, not real GitHub |
| **3. Shared memory** | A personal layer (your hub: memory, skills, MCP, ledger) and a project layer (`.ccx/`: context, journal, handoffs, checkpoints). The session-start hook brings only the other side's new lines; `ccx handoff` passes the baton, `ccx fresh` moves a long conversation to a fresh one of the same tool. A **shared work context** ([docs](shared-context.md)): what a session has been doing lately, read by code from each tool's session file, goes with delegated tasks (`ccx run --context`), on demand (`ccx peek`) and as one line per turn — each tool still keeps its own context. | Works for real; shared work context: first try right 36/36 vs 7/36 without, on tasks built to need it ([A/B](research/2026-10-25-shared-context-ab.md)) |
| **4. Splitting the work** | A five-question difficulty score → agent, model, effort and the odds; when doing it yourself is cheaper, or the task should be split first, it says so instead of delegating. `ccx batch` / `ccx q` run pieces in parallel (warm lanes are experimental and not recommended; see the results below); `ccx task resume` continues a long task after a stop. | Routing works for real but priors are uncalibrated; the queue only with stand-ins |
| **5. Cheap and fast** | Slim sub-agent start-up; B3 lean switches are separately experimental and not recommended (results below); `ccx lead` shows what every turn of the lead re-reads (`--breakdown` part by part, `--cache` where the prompt cache broke, `--suggest` a model for the lead itself); `ccx sum` gives the lead only what matters of a big output. | The tools exist; their savings depend on use. B3 separately showed no reliable saving |
| **6. Check before you trust** | ccx reruns the acceptance command itself (`--check`); another vendor's model reviews the diff (`--review`); every run gets a verdict (`ccx verify --ok 0 --reason wrong`), and runs nobody judged get a probable one from the evidence after 12 hours; `ccx trial` runs a week-long comparison. | The checks work for real; the automatic verdicts haven't been spot-checked yet. **Not a promise that quality holds:** when the lead delegates, quality can drop (pg1: 12/30 right against 25/30 when the lead does it itself, with a cheap luna-low worker, so part of the drop is the model choice, not only ccx; round 5's first ccx run, before that round's fixes, was 17/20 against 19/20 for self, and its later ccx runs scored 18-20/20; separately, the B3 lean-switch setting `clean = true` lost 3 pairs against the daily setup, 27/30 against 30/30, and failed its registered rule), and a passing check is not proof the work is correct. Numbers: [pg1](measured.md#external-benchmark-polyglot-pg1-2026-10-31), [round 5](measured.md#round-5-dev-set), [B3 report](research/2026-10-31-b3-lean-switches.md) |
| **7. You stay in control** | Config changes are a dry run first and backed up before applying; `ccx undo` reverts a run's edits; `--worktree` keeps Codex's edits (and Claude's Edit/Write) off your working tree; Claude's shell commands can still reach other folders (Codex's `--mode read` is a sandbox; Claude's is not a write barrier); sub-agents can't delegate further; `ccx ui --overview` shows on this machine who works on what and what waits for your call, and its buttons (stop, verify, one more round, budget) show the exact `ccx` command and run it only on a second click. | Works for real; the overview opened in Edge and the app's built-in browser only |

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/architecture-dark.svg">
  <img alt="Architecture: Claude Code, Codex and DeepSeek connect to ccx, each can lead or take work; a lead hands a brief to another, which runs headless and returns JSON; ccx routes, reruns the check, asks another vendor to review, and writes a receipt for every delegated run (cost, check, review, verdict, undo) into the ledger, and reads the other tools' sessions for the shared working context; below: the personal layer (hub: shared memory, skills, MCP, ledger), the project layer (.ccx: context.md, journal, board, handoffs, checkpoints, undo snapshots, queue) and ccx ui, a local page with the receipts and where tokens go. Gemini CLI: a worker adapter, not run for real" src="assets/architecture-light.svg" width="100%">
</picture>

## One job in two repositories

```
cd server
ccx run --also ../client "rename the field user_name to login, in the API here and in the client that calls it"
ccx undo <run_id> --apply
```

One task, one AI, one run; it may change files in the folder it works in and in the one that `--also` names.

- **The result names what changed on both sides**, seen by git, not told by the AI: `"folders": [{"folder", "changed", "new"}, ...]` in the
  receipt and in `ccx show`. `ccx show FILE` knows who changed a file in the second repository too.
- **`ccx undo` puts both back, or neither.** It looks at both first; when one side cannot be put back, it changes nothing and says which one and
  why. `--only FOLDER` takes back one side alone; until the other one is done too, the job counts as partly undone. The pages do not undo such a job; they show the command.
- **Codex and Claude Code only**, by name or by themselves, also when the quota ends and another vendor goes on. Each is let into that one
  folder more: Codex keeps its sandbox (`.git` stays closed on both sides; arguments of your own in `[permissions.codex]` still come after it), Claude Code gets the folder with `--add-dir`.
- **The second repository is asked about like the first one**: the first time an AI is to change files there it waits for your yes
  (`ccx held`), and it does not start while another job is at work there, when that project's autonomy level is L0, or when its own
  settings would start a program. Settings of git that changed there, or a push to its main branch, are reported as for the first.
- **Only you name the folder, on the command that gives the job out.** A file in a project cannot, nor can an AI that ccx sent to work.
  `ccx resume`, `ccx run --after` and a fix round keep it; when it is not as the last run left it (you committed or edited), they stop
  and say so. After a run that was cut off (power, a kill) ccx sees only commits there, not edits: the next AI is told that it cannot tell
  who made them. If you commit in the first folder alone and go on, an undo of the next run goes back to that point in both.
- **A check that passed has to have tested the second side too.** `--check` runs in the first folder. When it passed and files changed in
  the second one, ccx runs it once more in copies of both, without the change there; when a test fails then, and it passes in such copies with the
  change, it counts (`reached_beside: yes`). Otherwise the pass is shown as "unconfirmed", with the reason. That costs one or two more
  runs of the check, no AI. So write a check that goes to the other side, by the way from one folder to the other (`../client`), not by a
  full path or a variable that holds one: `pytest -q && cd ../client && pytest -q`. What the copies do not have leaves it "unconfirmed":
  `npm test` needs `node_modules`, which git ignores: name it in the `.worktreeinclude` of its repository, and the copies get it. So do tests, test settings and check scripts that the job wrote or changed on the second side: they are named, for you to
  look at. The reviewer gets the diff of both. More: [check-baseline](check-baseline.md).
- Both must be separate git repositories, neither inside the other. Not with `--worktree` yet. The queue (`ccx q`), `ccx batch`, `ccx way` and
  the MCP job tools cannot name a second folder yet.

**Experimental**: tried on Linux with the real `codex` 0.180.0 and `claude` 2.1.358 against a stand-in for their services: both changed the
two repositories and `ccx undo` put both back; from Codex's sandbox a third repository and the `.git` of both could not be written. Claude Code
has no sandbox here: what holds its file tools to the folders is `claude_subagent.stay_in_folder` (off by default). The rest with fake
CLIs; not yet with a real model, nor on Windows or macOS with the real tools.

## Show it a picture

```
ccx run --to claude --image shot.png "the button is cut off, as in the picture: find out why"
ccx run --to codex --image before.png --image after.png "make it look like the second one"
ccx resume <run_id> --image now.png "still wrong, look"
```

The model gets the picture itself, not only the name of the file. PNG, JPEG, GIF and WebP, up to 5 MB each, 20 for a job and
20 MB together; what a file is, its first bytes say, not its name. A file that is none of these, is too large or is not there stops the
command before anything starts.

- **Codex and Claude Code can be given pictures.** Gemini CLI, Antigravity, dsh and the providers (DeepSeek and others) cannot, or ccx does
  not know that they can: named with `--to`, they are not started and the message says who can. ccx itself picks one that can for the work,
  also when the quota ends and another vendor goes on. A reviewer that can comes first; when there is none, the review says that it did
  not see them.
- **They stay with the job.** They are copied into the run's folder at the start, so you can move or delete the file. A
  retry, another AI that takes over, the reviewer and `ccx run --after` get them; `ccx resume` sends only what that conversation has not
  seen. If you hand such a job by name to an AI that cannot see them (`--after RUN --to gemini`), it goes on and is told which
  pictures it is missing, so that it asks instead of guessing. The same is said of one whose copy is gone.
- **The receipt says which ones went to whom**: `"pictures": "shot.png; sent to codex, claude"`. `run.json` has their checksums too.
- **A picture may lie anywhere**, not only in the project: screenshots rarely do. It goes to the service of the AI that does the
  work and of the one that reviews it, so name only what they may see.
- If the service itself refuses a picture (a damaged file, a screenshot many thousand pixels long), give the task again with `--new` and a
  smaller one: the old conversation may keep the refused picture.
- The queue (`ccx q`), `ccx batch`, `ccx ask`, `ccx way`, `ccx discuss`, the MCP job tools and the chat page take none yet; `ccx relay continue` hands none on.

**Experimental**: tried with the real `codex` 0.180.0 and `claude` 2.1.358 against a stand-in for their services on the same
computer (the picture's bytes arrived in both), otherwise with fake CLIs; not yet with a real model.

## Commands: everyday first, nothing removed

`ccx -h` lists the eight everyday commands only: `setup`, `doctor`, `run`, `show`, `resume`, `stop`, `undo`,
`ui`. `ccx advanced` (same as `ccx -h --all`) lists every group: memory and context (with `mem` and `handoff`),
accounting and reports (with `verify` and `lead`), between agents (the commands open sessions call: `peek`, `board`, `say`,
`reply`), advanced (the work queue, the hub, several projects, installing: `q`, `init`, `projects`, `where`, `intake`,
`sync`, `mcp`, `config`, `uninstall`, `repair`, `agents`, `ask`, `now`, `demo`), maintenance, and developer last. `ccx dev` lists the developer commands (`trial`,
`ab`, `bench`, `improve`, `namecheck`); `ccx dev trial ...` is `ccx trial ...`. In `ccx run -h`, `ccx resume -h`,
`ccx verify -h` and `ccx lead -h` the rarely used options sit under an "advanced" heading. This is help layout only:
every command and option keeps its name and parses as before (`tests/data/cli_surface.json` froze the full list
and a test checks it).

## Ability table: evidence by vendor, model and task

`ccx ability` (also listed by `ccx advanced`) learns separate cells for `plan`, `code`, `fix`, `test`,
`review`, `docs` and `read` from the hub's ledger and available run records. Review runs (`review:` labels)
are `review`; explicit read mode is `read`; otherwise the first action word in the task, in English or Chinese,
decides ("fix the bug, then test" is `fix`, "add tests" is `test`). Explicit task types take priority over keywords.
With no action word, the recorded five-question rubric's `novelty = new` suggests `plan`; otherwise the fallback
is `code`. File count, coupling and risk alone cannot identify a task type.

`ccx ability set` is not recommended: it does not steer routing; to choose a model pass `--to` / `--model` to
`ccx run`.

```bash
ccx ability show --vendor codex --task fix
ccx ability show --json
ccx ability rebuild                         # backfill old runs / repair the cache
ccx ability set claude.opus plan prefer
ccx ability set codex.gpt-6-luna code avoid
ccx ability set codex.gpt-6-luna code clear  # remove your setting
```

Each local cell has `n`, `ok`, `ok_self_checked`, `unverified`, `failed`, `success_rate` (`ok / n`), median known
cost of independently successful runs, median recorded run seconds, effort counts and the latest run/verdict
timestamp. `ok_self_checked` is **not independently verified**, never added to `ok`, even when its receipt is a
pass; unknown evidence stays unverified. **What counts once:** `n` includes only runs with a non-soft verdict,
excluding partial/running work and machine, quota or user stops. A right run also needs `kind = ok` and a positive
verdict; a negative verdict counts as failed. `ok_self_checked` stays separate and is never right. Runs without
a verdict (or with only a soft one) do not enter the denominator or count as failures; their unverified/self-checked
counts and effort metadata may still be shown outside `n`. A positive verdict with an unknown kind stays
unverified. Excluded stop
kinds match the UI's open outcomes: `env` (including sandbox error 1223), `quota`, `user_stopped`, `over_budget`,
`policy`, `needs_write`, `timeout`, `no_answer`. These stops do not count as failed even with a verdict.
Missing costs/times are `null`, zero stays zero, and each median reports
its known-sample count. Cost medians keep API-equivalent (`ae_usd`) and billed (`cost_usd`) USD separate; the displayed
median prefers API-equivalent costs. This median is not total spend divided by successes. Recorded seconds cover
the run's attempts, not the lead's or reviewer's entire workflow. Cells with **fewer than five local runs** say
**"insufficient data / 数据不足"**; `n = 0` has no success rate. Evaluations, internal probes and dismissed
runs do not train local cells. Each run counts once, attributed to its final model, with its whole recorded run
cost/time (including earlier attempts); effort is retained as a count, not a separate cell.

`median_usd_per_success` remains the median known cost of judged successes; `cost_totals` instead separates
each cost basis's `spend_all_usd` (known spend across all observations, including failed/unjudged runs and recorded
costs of quota/budget/timeout/user stops or partial/running work in the same cell), `right_n`
(judged successes), `missing_cost_n` (observations missing that basis) and `usd_per_success_all = spend_all_usd / right_n`,
with matching top-level fields preferring `ae_usd`, then `cost_usd`, then `usd` (`spend_all_cost_basis` names the basis;
no known costs means `null` spend, and no successes means a `null` ratio).
Cost-only records do not create ability cells or alter success counts; missing costs remain unknown, so the ratio
may be incomplete; the final model bears the entire chain's recorded
cost, which is workflow evidence rather than intrinsic model ability.

`<hub>/ccx/ability.json` is a versioned cache: `cells` holds summaries, `entries` holds a fingerprint and a numeric
observation per run. Briefs are read to infer types, not copied into this cache. CLI verdict paths (`verify`, queue
completion/acceptance, undo-as-wrong, the start-hook sweep) refresh it; unchanged runs reuse their observations and
only changed cells are recalculated. A transient `PermissionError` does not cache the unread file's fingerprint;
the next query retries. `q accept --dry-run` does not refresh or create ability cache/lock files.
Queries also catch verdicts written directly through the Python API.
`rebuild` reconstructs it from the ledger, using run.json/brief.md when still present. Unrecoverable metadata stays
unknown. Repeated verdicts replace that run's observation rather than adding runs.

You can also edit `<hub>/ccx/ability-overrides.toml`:

```toml
[claude.opus]
plan = "prefer"
[codex.gpt-6-luna]
code = "avoid"
[codex."gpt-6.1-sol"]
review = "prefer"
```

Quote model names containing dots. A preference wins over observational advice and is labelled **"user setting /
用户设定"** (`preference_source: "user"`); it does not rewrite counts or evidence. `set` preserves other entries and
comments. Provider names resolve to their configured vendor, so DeepSeek through another CLI is still DeepSeek.

Cold start shows `ccx/data/ability-seed.json` as **separate, sourced workflow measurements**, never synthetic local
runs or pooled model rates. All 16 entries come from [Measured](measured.md): hc1's self/builtin/ccx2 rows (right,
cost per success and median wall); r5 self, builtin, r5d builtin2, r5f builtin and r5e/r5f/r5g/r5h ccx2 rows (same
three columns; r5g's cost and wall are in the table, computed from the published result rows, see the note under it); pg1's all-30 self/ccx2/direct rows (same columns); and r4's two published
cost-per-success numbers, $0.595 ccx2 / $0.567 self. r4's sample count, accuracy, wall and model are unknown;
built-in model identities are also unknown. These are workflow costs (ccx2 includes a lead), from different task
sets and versions; `code` is only a coarse benchmark family. They do not establish a vendor's strength at a
particular type. The cold-start local count stays zero and local medians stay empty.

This change **does not steer routing**: `ccx route` only gains an `ability` JSON field with the inferred type and
candidate summaries; the pick, ladder and other fields remain unchanged. Roles and quota-aware selection will be
combined with this evidence later. The authenticated, read-only `/api/ability?vendor=codex&task=fix` endpoint
provides the same data for UI work; this change adds no page or frontend controls.

`ccx route` prints the answer: the pick (`rung`, `ladder`), why, the odds, about what it costs, and `choice` with `--lead`. In `ability`
it lists only the models this machine has a record of or you said something about. What is empty or said
twice, and the sums behind the pick, are left out; `ccx route --full`, or `output.lead full`, prints every field. What stays has the same name and kind of value.

## Open work in this project: `ccx now` (experimental)

After `ccx run --bg` or `ccx resume --bg` returns an ID, a task may still be preparing its worktree.
For up to ten minutes, `ccx now`, the overview of `ccx ui` and the workbench show the ID as waiting for its first run record. This
does not confirm execution or a queue entry. The API names it in `starting` until the job
can be listed, and the chat page says that it is getting ready. If the local process has gone, check the ID before retrying. A recent start
that cannot be assigned to a project counts towards `incomplete` without exposing its ID. The start marker
contains no task text. The marker is written only after launch succeeds, including for runs started on the
page or resumed automatically. A resume started with a button of the page has none yet. A log alone does not prove a launch. Once the run record exists, it takes precedence.

Run `ccx now` inside a project for a short, read-only card. It puts what waits for you first, then stuck,
running and queued work, then deliveries awaiting acceptance. What waits for you: questions agents ask on the board; jobs an AI
asked for over MCP that need your yes ([docs](mcp-jobs.md)); commands only you may give that a sub-agent typed
([docs](threat-model.md)); a repository or an AI tool's settings ccx stopped at until you have
looked (`ccx held`); questions put on a GitHub issue (`ccx intake`; shown in every project); and what ccx did not write in the
work queue (`ccx q confirm`). The last five are one list that the pages of `ccx ui` and the start's "N wait" line read too. It reads local runs, the queue, board and
unfinished checkpoint tasks afresh, including open work older than seven days. A passed check describes
the recorded run. The current version is unknown. `incomplete` counts unreadable work records plus
one per tool whose session list could not be read in full. A running job's line ends with the command its AI
still runs, else the last thing it was seen to do (`running pytest -q`, `read a.py`; secrets masked), as `ccx show <id>` says in `doing`: read from what its program
prints, and left out where that does not show it and while ccx checks or reviews the work (#1835). A checkpoint task whose last progress entry
(`progress.jsonl`, else the plan's save time) is more than ten minutes older than runs or PRs updated since says
"N runs or PRs updated since its last entry: may be out of date" (JSON: `later`). They need not be about the same
task. Sessions do not count, since the one asking is always newer, and neither does a running checkpoint.
Nothing is rewritten.
A line says of a run only what a person can use: `check passed, no review`, `check failed`. What is as it should be, has not
come yet or is not known is left out; `--json` has every fact (`facts`). One that did not get done has a `why:`, in the
words of its AI or of ccx, cut to 160 characters (JSON: `why`), unless the line says it already (`check failed`).

**Sessions in this folder** covers local main sessions in this directory or its project root whose files
were written in the last 24 hours. Cloud threads are not visible from this machine.
The short card gives counts by tool and the newest activity on one line, prioritizing pending deliveries.
With `--all`, the group follows **Running** and shows each tool, short ID, last write time and
“not linked”, omitting ccx sub-runs and conversation text. “Signs of file edits” means an edit was
attempted, even if it failed. JSON uses `source: "session"`, `group: "active"` and `facts.edit_call`.
`incomplete_sessions` names tools with unreadable sessions, including compressed Codex or DeepSeek
logs without Python's built-in zstd decoder. Other results remain visible.
Antigravity conversations (experimental, checked against Antigravity CLI 1.6.1) come from Antigravity's own index,
`conversation_summaries.db` in `~/.gemini/antigravity-cli` and `~/.gemini/antigravity`, read only: a conversation
counts when its workspace is this folder or its project root and the index says it changed in the last 24 hours. Its status reads
`not linked, idle|busy|stopped`; the conversations themselves are not read, so the card says "edits not read" and
JSON has `facts.edit_call: null`. Sub-conversations are left out; an unreadable row marks Antigravity incomplete.

Only the GitHub source uses the network. For this project's GitHub.com origin (or sole remote),
`gh pr list` fetches up to 100 open PRs, then up to 30 merged in the last seven days. Each call has a
four-second timeout. Only `--all` and `--json` show merged PRs. Among open PRs, failing CI goes to
**Stuck or failed**. Ready PRs with passing CI or no checks (`facts.ci: "none"`) go to **Delivered,
awaiting acceptance**. Other drafts and PRs with pending checks go to **Running**.
If completed checks include a cancellation and no failure, `facts.ci` is `cancelled`.
Open PRs with this result appear under **Stuck or failed**, with cancellations counted separately.
A successful check with the same name may belong to another workflow. Check the runs before accepting.
A failure takes priority over a cancellation, and an unfinished check keeps the result pending if none failed.

`ccx now` uses the first fetch URL declared directly in the repository's Git config for `origin`
or the sole remote. It reads the common config for linked worktrees. An empty `url` on the selected remote
can reset the list, so the card skips the GitHub lookup and cache (`not applicable`) even if another URL follows.
It also skips both for `include` or `includeIf`, enabled `extensions.worktreeConfig`, a matching
`url.<base>.insteadOf` prefix, or syntax it cannot interpret safely. Push-only rules do not change the fetch
URL. It does not run Git or read included files, `config.worktree`, user or system settings to resolve the
remote. Rewrites outside the repository's config are therefore invisible to the card.

A PR links to local work when its body says `Fixes #N` or `Refs #N` for an issue the item names, or its
branch contains a run or queue ID. Even `release/q1-report` links to queue item `q1`. “External, not
linked” means no explicit reference matched. Similar titles never count.

The top-level JSON field `github` reports `live` for fresh results, `cached` for a hub cache hit, or
`not applicable` when no GitHub remote can be identified. Three states add one to `incomplete`:
`limited` when the open-PR limit (100) is reached or the merged query fails (open PRs stay visible). The merged list is capped at 30 by design, the most recently created first (GitHub search has no sort by merge time); that does not count as incomplete, and `github_merged_capped: true` says older merges may be missing, `stale` when
showing a previous snapshot after a failed refresh or an expired snapshot offline, and `unavailable`
when no snapshot can be shown. A cached snapshot must be a JSON object with a `pulls` array.
`--offline` reads only the cache. A failed lookup delays retries for five minutes even if the cache was damaged.
`--refresh` bypasses both the five-minute cache and the retry delay.

`ccx now --all` lists every item beyond the 1,200-character preview. `ccx now --json` returns all items (merged PRs within the cap above)
with their group and evidence (board messages have no run evidence). A run that ccx stopped at git settings has `"told": true` there: the item with what to type says the same thing. No model or read receipts.
Tested offline with synthetic projects and a fake `gh`; the two `gh pr list` queries were also run read-only against a real repository with gh 2.106.1 (2026-12-19).

`ccx config set lead.now_inject true` enables experimental hook summaries (off by default, untested in a real desktop app).
`ccx mem delta` adds up to 1,200 characters at session start, or just group counts with `lead.slim_context`.
`ccx turn` adds up to 300 characters of changes since that session's last card. It adds nothing when the session ID
is missing or nothing changed. Both limits include the printed line endings. A change to a short session ID
alone triggers no alert. Both hooks omit the reader's own session when the hook knows its id, and use only cached GitHub data.
The card runs after startup maintenance within the hook's time limit (2 seconds by default). A turn's first
change too long for its card is cut to fit; use `ccx now --all` for omitted items.
If another hook for the same reader is still busy after 100 ms, the new hook skips the card
and leaves pending changes for the next turn. Active readers refresh their saved state after a day even without
changes. Periodic startup maintenance removes reader files in the hub's `ccx/now-readers/` older than 7 days
and temporary writes older than one hour.
For tools without a start hook, `ccx sync --only memory --apply` updates the managed block to suggest running `ccx now` at startup.
After `ccx config set lead.now_inject false`, the next applied memory sync removes that line.

A damaged record in the shared hub can mark every project's card incomplete, while a custom `CHECKPOINT_ROOT`
or a subfolder's `.ccx/queue` can hide checkpoint tasks without warning.
Only the `ccx.py` and `bin/` launchers suppress `__pycache__` writes for `now`.

## See it live: `ccx ui`

`ccx ui` opens the [chat page](chat-page.md) (experimental): one box to say what you want done, and who is doing what. This section is about the overview,
behind its *Overview* button or opened with `ccx ui --overview`.

The home page's **Today** line keeps the weekly totals and adds recorded delegation spend in API-equivalent
dollars (plus quota units in `[billing] mode = "subscription"`), each vendor's quota use, and the count from
`needsyou.waiting()` (cached in the page's Reader until the ledger or recent run files change). Links open today's
token view with **all projects** selected, quota details and the waiting-work overview. Totals cover all
projects by the run's local start date, including its review; they exclude lead conversations, tests and
evaluations and do not split a run across midnight.

At 720 CSS pixels or less, **Overview** (`#/all`) puts waiting work before **Today**. **Quota** opens all
vendor windows, including unavailable readings. Open **Menu** for projects, tasks, team conversations and
display controls. Typing in search also opens it. Press Esc in the menu or search to close it. Esc in a reply
keeps the cursor in the editor. Selecting **Overview** focuses the page heading even if you are already there.
The next Tab reaches the first waiting link when there is one.
When conversations, token usage or runs finish loading, focus stays on the heading if you left it there.

When lines of the ledger, a board or a queue cannot be read (damaged, not UTF-8, or without the fields every line has), the home
page and the overview say how many are left out (`unreadable_lines` in `/api/data`), and the workbench counts them in
its notice. `ccx now` counts them in `incomplete`. A board message with an id but no thread, sender or addressee is
shown on the home page, so it is not counted there; the workbench and `ccx now` cannot list it and count it.
When queue commands refuse a queue because of such a line, the workbench still lists its items but offers no accept or
return for them, and `ccx verify` on a run of that queue stops before it writes anything.

Run lists and details show a `max_usd` budget stop and the review that did not run, `review.error`, and quota
substitutions from the recorded `quota_fallback` or quota attempt. The requested agent comes from the first
attempt and the actual agent from the final `to`, including saved old records. `substituted_for` by itself does
not establish a quota cause, even across vendors: without explicit cause or quota evidence its reason remains
`unknown`. Original status filters remain available alongside budget/review display filters.
The overview's quota panel reads `GET /api/panel/quota` ([panels](panels.md)). The side bar reads quota from
`/api/data`; the read-only, authenticated `GET /api/quota` exposes the same cached
readings without blocking for the first scan: use, reset, `read_at`, `freshness` (minutes), `stale`,
`auto_refresh_min`, `unknown`, `loading`, `read_error`, `reader`, `refresh_command`, and the last probe's
`error` / `probe_at`. Readings older than
`[quota] auto_refresh_min` are grey and marked stale (60 minutes when automatic refresh is disabled). Missing
or reset readings stay **Unknown**: Claude suggests `ccx quota --probe`, Codex `ccx quota --refresh`. Other
vendors show **no quota reader** with no command. Every vendor remains visible during the first scan with
**reading…**, or with a short error if the scan fails; these states do not suggest a probe. Opening the page
never probes. Today's quota windows use the panel's localized names and quota units
show at most two decimal places.

Role buttons send a structured JSON `task`, `role`, and optional `mode`; multiline text reaches one argv
argument verbatim, without shell parsing. Editing the generated role wrapper or changing projects keeps this
structured path; replacing it with a different command such as `ccx say` returns to command preview.
The preview labels **Read only (read)** or **Write (write)** and lets
you switch. A configured role mode wins; otherwise `modes.py` infers edit requests, with the matched words shown
as the basis and ambiguous tasks defaulting to read in the UI. Switching mode requires a fresh preview and
nonce. The existing I1 allowlist, same-origin checks, length limit and one-time confirmation still apply;
the confirmed argv is the argv executed. CLI mode inference and existing command input are unchanged.

**The home page is one project on one map** (P2-10): in the middle the agents and what went between them (who sent
work to whom, the board threads, `ccx discuss` talks; a thread stopped by the machine-message cap or a message that
asks you is a to-do); on the left the shared memory, linked to the runs whose brief carried a note (read from the
brief itself) and how those runs ended (your verdicts; a run that failed counts wrong, one stopped by you, a budget or the machine stays open); on the right one receipt per run (who sent it to whom, tier
and rung, cost, what the check covered and whether the run edited its own tests, the review, the verdict); on top
this week's API-equivalent spend (the recorded tokens × the price table, not a bill; tests and evaluations left out), split by the rung each run used (other ways only as the published table measured
them, never estimated); at the bottom who is good at what, which says "not enough data yet" until enough work is
judged. Every page below stays where it was: the overview with every to-do and button is at `#/all`.

<img alt="ccx ui home page: one project on one map — spend on top, shared memory, the agents and their conversation, receipts (demo data)" src="assets/ui/map-en.png" width="100%">

`ccx ui --overview` opens a page on this machine: what waits for you (red = your call, amber = check the result, teal = a question for you; also
jobs, stops, issues and queue entries that belong to no run, each with what to do or type, since the page cannot answer those),
who works on what (one column per agent, new agents get their own), and how the quota windows are going. Click a
block for the reason, the evidence and its buttons (a run stopped by the machine itself, `kind: env`, shows its fix
hint and `ccx doctor` instead of "Try again"; an empty hub says what to run first). It is also the manager's board: every project in the `ccx projects`
catalog (a work queue there shows even without a recent run; quiet projects are one line; a project's approval rules
are quoted on its page), and what this month's sub-agents spent; how much was saved appears only once `ccx trial` has
measured it (measured totals so far about even, docs/measured.md; the same rule as `ccx report`). A button that changes something — stop a run, record right or wrong, one more fix round,
continue, let it edit, change a queue's budget — first shows the exact `ccx` command it will run and runs it only
on a second click; one that starts a sub-agent says it costs money and runs in the background. The page sends only
which button, never a command; the server runs only a fixed list of ccx commands, as an argument list, from this page
only (same origin, a token, a one-time confirmation). Suggested notes have a yes / no button. Showing the page reads
only files ccx and the tools already write — no model is called — listens on 127.0.0.1 only, and exits about a minute after
the page is closed (up to 5 minutes if it was a background tab).
A review card shows, side by side, what the agent says (its summary and how it says it verified) and what ccx ran
(the check command, its exit code and the last ~800 characters of output), then the files actually changed and the
diff, computed from ccx's own snapshots of the run (the tree before it, `undo.json`, to the tree it left, `end.json`
or `undo.json`'s `after`), never from the folder as it is now; when the files the agent named and the files actually
changed differ, a red box lists the difference. Long diffs are cut with a visible "truncated" note; runs from before
these snapshots show the agent's own list with a note. The overview (`#/all`) lists every run going on now (agent, time so
far, tokens when known) with its stop button, which asks for the same second click. A background tab says so in its
"still open" signal, and the server then waits 5 minutes instead of one before it exits. To-do chips are buttons
(keyboard reachable) and new to-dos are announced to screen readers.
Each to-do on the overview (`#/all`) starts with what you need to do (a coloured chip: your call, check the result, a
question for you), then the agent's own words, then where it is. A finished write run's card has **Undo this run**
next to the diff (`ccx undo <id> --apply`: puts back the files from ccx's snapshot, moves new files aside, starts
nothing, and is not a verdict by itself; all of the run or nothing, see "Copies of the files around a write run"; while the run, or a run that goes on from it, is running, or is over and its agent still runs by itself, the button and the terminal command both refuse (#888): `ccx stop` it first (it usually also closes a record whose ccx process is gone; a case it does not is #1045); the confirm box lists the files, and when `ccx undo`'s dry run would also
put back files the run did not change, or would also undo a later resume of it (`also_undone`, #890), the page refuses and points to `ccx undo <id>` in a terminal; it also refuses, and names the files, when what the run changed was changed again since in the same place; after an undo the card says **Undone**, or **Partly undone** with the names when the run's `undone.json` lists files that were not put back or not moved aside (an older ccx could leave more), or says that the record cannot be read; records written by older versions do not carry all of these, so such a card may still say Undone), and a run whose independent review still finds problems has **The review is
wrong: accept** (`ccx verify <id> --ok 1` with a note saying so). A queue piece in a worktree goes in one order, in the
page and in `ccx q ls` alike: your verdict on its run first (`ccx verify <run> --ok 1`: the queue then knows it, and what waits on the piece waits for the merge, #1219), then **Accept into the project** (`ccx q accept`, in
the background, after its `--dry-run` says it would merge: a protected branch checked out is said on the page; it merges the branch the piece's worktree has checked out
and refuses a detached or moved worktree, see [Safety](#safety)). After a verdict the side panel moves on to the next piece that waits for you (also j / k). Each
project card says who leads it, with a link to its switch-lead panel; text meant for your lead (not a command) is
labelled "paste this to your lead".
Its **Agent conversation** page shows what the agents wrote to each other on the board (`ccx say`), newest thread first; a thread stopped by the machine-message cap and a message that asks you (`@person`) show as to-dos, and you can reply from the page: shown first, written on a second click as you (via ui), at most 4000 characters, never run ([board](board.md#seeing-it-and-answering-in-ccx-ui---overview)). `ccx ui --export snapshot.html` writes a static copy, with `[redacted]` in place of what looks like a key or a password (and of a commit's full number); read it before you hand it on; `ccx config set ui.lang zh|en` picks the language.
Its **Measured & where tokens go** page (read only) has three parts. (1) The published numbers (the hold-out and round-5 tables: arm, right, cost per success, wall median; the hold-out's external-repository rows, the clean ones, as their own small table; each table's limits in one line and a link to [measured](measured.md); a test checks every cell, by arm and run, against the tables in measured.md and measured.zh.md), then your own numbers from your ledger (runs, ok rate, API-equivalent $ per ok run, by mode and by agent), labelled "your runs, not a controlled comparison". (2) Where tokens go: one ledger across Claude and Codex, grouped by task (else label, else run); each run shows its fresh, cached, cache-write and output tokens and API-equivalent $ (and, when its logs say so, how many requests its own conversation made, the input of its first request and the mean input of one: the prefix re-sent each time, which is what a token-saving change has to lower; child sessions' requests are not counted there, while the token columns do include them; and "paid again": what its conversation had already sent and a later request did not read back from the cache, the first request after a pause included, counted where it is more than 5,000 tokens and a tenth of the request before, and not where the request is shorter by over a tenth (a compacted history); an estimate, usually low; not shown when a log does not say, or the work went on in a session whose earlier requests cannot be read), then its own child sessions (Codex children from the run record's `codex_children`, Claude ones from the sub-run's `<session>/subagents/*.jsonl`) and their share of the run; a run's own total already includes them. A run that resumes or continues an earlier one shows only what its children added (the earlier run's record is taken off, whatever the filter or group), and a Claude session taken up by several runs gives each run only the helper turns of its own time window. The share is not capped: above 100 % the page says the counts disagree. Filters: today / 7 days / all, and a project ("All projects" shows all of them even when `ccx ui --project` was used). Totals by agent come biggest first. The newest 40 tasks are listed and the page says how many were left out, with their tokens and $. (3) Lead conversations: the lead sessions that delegated, newest first; opening one reads its session file then (not before) with the same functions as `ccx lead --breakdown` and `ccx lead --cache`: what every turn re-reads, part by part, the advice, and the turns where the prompt cache broke with the likely cause. Only a session the ledger names is read; answers are capped in size; every label and line of session text is escaped; an empty hub says what to run.
**Who leads**, on each project page (and under a task's history): the lead now, when each lead worked (from the
handoff records in `.ccx/handoffs/`), and "Continue with Codex" / "Continue with Claude" (and DeepSeek where `dsh` is
installed). The button runs `ccx handoff --to <other> --by <current> --cwd <project>` through the same second click,
adding `--from-transcript <current> --no-model` when the current lead's conversation file for that folder exists (by
code, never a model); the answer is the handoff file and one line for the other tool. A new
conversation of Claude Code or Codex there is shown the handoff at its start, so saying "go on" is enough; DeepSeek is not, and needs the line, which tells it to read the file.
Without that conversation file the handoff is a blank template, and the page says so before and after: fill it in
first. A handoff written for one tool that has not been shown to it at a session start yet is also shown when Claude
Code or Codex starts in that folder: whole, marked "if you are taking this work over, it is for you", when nothing is
addressed to the tool starting, else as one line under its own (so a sudden stop can be picked up by the other tool).
Each tool is shown it once and the tool named still gets it; one written by the tool starting is shown only in a new
conversation (not on resume or compact), and not once the tool named has answered it with a handoff back. DeepSeek
and Gemini CLI have no start hook, nor has Antigravity while `hooks.antigravity_start` is off: they are not shown these, and
never mark one as shown, so one written to them keeps appearing once for each of Claude Code and Codex. The task timeline marks who was leading when the task was asked and every switch since. This is the only new
write path on the page.
**`ccx demo`** (or `ccx ui --demo`) shows all of this without an account: it writes made-up data (two projects, runs
in every state with a real snapshot diff, one hand-off's full receipt — cost, the check ccx ran, the other vendor's
review — the reviews as runs of their own, a work queue, a stopped board thread and an `@person` question, a month of
costs, per-request numbers and a Codex helper session for the token page) into a new folder in the system's temporary folder, points only its own process there, and serves the same
page, marked "demo data". It works offline and starts no agent: a button that would start one shows its command
only; a verdict or a handoff is written into the demo folder, which is removed when the page closes (`--keep` or
`--dir` keeps it; `--export FILE` writes a static copy and then deletes the folder too). `--dir` takes only a new or
empty folder, or an earlier demo folder.
Evaluations and tests (eval-* labels, `--no-ab`, ccx's probes, runs in the temporary folder or a project's `.ccx`
folder) stay hidden until you press "show evaluations and tests"; `ccx verify RUN --dismiss --note why` clears a
leftover from "waits for you" without counting it right or wrong, and routing never learns from it afterwards (what it taught routing when the run ended stays).

After you confirm **Let it edit**, the page checks the dispatch receipt. If the command is refused, the page
shows the reason. When a run record is available, use its link to check progress. If the page cannot confirm
the outcome, it retries the lookup and keeps any existing run link. Check **Runs** before trying again.
A status check never resends the task.

Screenshots: `ccx demo`'s data, taken by `python scripts/make_shots.py`.

<img alt="ccx ui overview: what waits for you across projects (questions, your calls, results to check), what is running (demo data)" src="assets/ui/overview-en.png" width="100%">

<img alt="ccx ui task page: a task as an org chart, one column per worker; the side panel is one hand-off's receipt: who, cost, the check ccx ran again, the review, the verdict, the files actually changed (demo data)" src="assets/ui/task-en.png" width="100%">

<img alt="ccx ui decision card: a run whose review still finds problems, what the agent says beside what ccx ran (demo data)" src="assets/ui/judge-en.png" width="100%">

<img alt="ccx ui as the manager's board: projects, the current leads, this month's spend (spend only until a saving is measured), who is reliable at what (demo data)" src="assets/ui/month-en.png" width="100%">

<img alt="ccx ui, where tokens go: one ledger across agents, requests per run, a Codex helper session under its run (demo data)" src="assets/ui/tokens-en.png" width="100%">

<details><summary>Chinese interface; dark theme</summary>

<img alt="ccx ui overview in Chinese (demo data)" src="assets/ui/overview-zh.png" width="100%">

<img alt="ccx ui task page in Chinese, with the receipt (demo data)" src="assets/ui/task-zh.png" width="100%">

<img alt="ccx ui manager's board in Chinese: projects and this month's spend (demo data)" src="assets/ui/k6-month-zh.png" width="100%">

<img alt="ccx ui task page in English, dark theme (demo data)" src="assets/ui/task-en-dark.png" width="100%">

</details>

The screenshots above come from `ccx demo`'s made-up data (`python scripts/make_shots.py`); `python scripts/ui_demo.py`
still builds a throwaway hub with real ccx runs on stand-in CLIs, nobody's real work.

## Silent desktop notifications (`ccx notify`, experimental, off by default)

Add this section to your own `<hub>/ccx/tiers.toml`, then run `ccx notify` in a terminal. Leave it running
until Ctrl+C. To disable it, stop it and set `enabled = false`. Restart after changing settings.

```toml
[notify]
enabled = true
hold_seconds = 300
hold_programs = []
hook_file = ""
```

The first scan remembers existing events without replaying them. Every five seconds the watcher checks
the same recent runs, boards and queues as `ccx ui --changes`. It reports finished work, failed checks,
requests for a decision and low quota (at least 90% used, once per window and reset, local readings
checked every 30 seconds). It never probes an account, connects to the network, marks a message read,
dispatches work or opens inbox attachments. The desktop sees only fixed labels and counts. More than two
new alerts in one scan become one line of counts.

If you already log Claude Code or Codex hook summaries, set `hook_file` to the absolute path of that
local UTF-8 JSONL file. The default is `<hub>/ccx/notify-hooks.jsonl`. Each complete line needs `who`
(`claude` or `codex`: the tools whose adapter has a `start_hook`; other rows are skipped), `session` (an opaque ID), `t` (Unix seconds, a whole or decimal number) and `event` (`PermissionRequest`,
`Stop`, `StopFailure` or `Notification` with `kind` set to `permission_prompt`, `elicitation_dialog` or
`agent_needs_input`). The watcher does not install hooks. Omit body text and skip delegated sessions
already covered by ccx run records.

Full screen or a foreground app in `hold_programs` delays alerts until exit or the hold time, then
one line gives the counts. Use executable names on Windows, process names on macOS or WM_CLASS on X11.
Windows uses a hidden PowerShell child for silent toasts (RemoteSigned for that child only), shown under
the app ID Windows registers for Windows PowerShell. macOS uses
Notification Center and may require Accessibility permission for full-screen detection. Linux needs
`notify-send` and a desktop that honors the silence hint. Detection needs `xprop` on local X11 and
may miss Wayland or borderless windows. On Windows 11 one send was checked on a real machine (it reached the notification history, silent); a full run (a real sub-agent finishing while `ccx notify` watches) and macOS/Linux delivery are not verified yet.

`ccx notify --once` scans once. Under `<hub>/ccx/notify/` each machine has its own lock, PID and process
start marker while running, plus event hashes and pending counts by category across restarts. Hashes of
events no longer in any scan are dropped after seven days. If that state file is damaged, the watcher
renames it to `state.json.broken-<number>`, prints its full path and starts again from a baseline
without replaying anything. A definite send failure is retried, waiting twice as long after each failure
in a row (10 seconds up to 5 minutes), and the first failure prints likely causes (on Windows: an
execution policy that blocks scripts, a script marked as downloaded after unpacking a ZIP, or no
`powershell.exe`). Other errors, such as a file that cannot be read, are printed and the watcher keeps
going; with `--once` they stop it. To avoid duplicates, a crash or timeout during handoff can lose an alert.

## How it works (one example)

In Claude Code you say: "make `loader.py` accept a custom delimiter and add tests."

1. **Score and brief.** Claude (lead) scores the task on 5 items: 2 files, one module, clear goal, low risk, an
   existing pattern to follow. It writes a brief of under 200 words: the goal, the files to look at, and what
   "done" means.
2. **Pick a model.** It runs `ccx run --from claude --files 2 --coupling one --clarity goal "…"`. ccx asks the
   **task-routing** skill for each agent:model:effort's success probability and cost per success. Here it picks
   `codex:gpt-6.1-sol:medium`. If doing it yourself is cheaper, or the task should be split first, ccx says so and
   delegates nothing. `ccx run --dry-run …` shows the pick without running anything (no sub-agent, no ledger row,
   no A/B sample): the rungs it would try, `planned_first_rung` (routing's pick), `first_rung` (where the run starts)
   and `rung_why`, one short reason each for the vendor, the model and the effort, from the signals the pick
   actually used (what you named with `--to` / `--model` / `--effort` / `--tier` / `--provider`, the role table,
   task-routing's difficulty, learned pass rate and candidates, the tier table or keywords, quota), plus `changes`
   when the start moved before running (the `strict_escalate` floor, cheap-first dispatch, a model this account
   lacks, the daily budget). It does not combine with `--bg`. Unlike `ccx route`, which shows routing's pick only,
   it goes through the run's own pre-start steps (strict floor, cheap-first, model swap, provider key, budget), so its
   `first_rung` is where a run started now would begin. It runs no quota probe (the pick uses the readings already
   saved) but may update the local login-check cache, as `ccx route` does. With an A/B self-run rate
   (`ab_self_rate`) or an H11 trial on, a real run may be drawn as do-it-yourself; the dry run shows the pick
   without that draw. A real run records the same `planned_first_rung` and
   `rung_why`, and `actual_first_rung`: the first rung that really took the task. Attempts stopped by capacity,
   quota or a missing model, which ccx replaced with another rung, do not count, so the two differ after such a
   switch or a moved start (`null` when no rung took it); a climb after a failed attempt keeps them equal and shows
   in `escalated`. The run's record and `ccx show --full` carry all three; the answer names the two rungs only when
   they differ, and of `rung_why` only `changes`.
   A person's terminal also gets a `Rung: …` line. Nothing here changes a default or the pick itself.
3. **Run headless.** ccx runs `codex exec -m gpt-6.1-sol -c model_reasoning_effort="medium" …`. The session id is
   saved the moment it appears. Codex reads the files, edits and runs the tests on Codex's own quota.
4. **Return a summary.** Codex must answer in a JSON schema (`status / summary / files_changed / verification / …`).
   When the check passed, the review passed (or none ran) and nothing needs the lead (no hint, open question, next step, review
   note, L2 merge or project answer, weak or unknown-coverage check, ...), the lead is handed one JSON line (summary,
   files, diffstat, check, recap; `"view": "line"`; after a `--worktree` run also a short `commit_state`: state,
   the commit command in `next`, the first 5 uncommitted files and a count, with "N files uncommitted, see
   commit_state.next" at the end of the recap) instead of the whole result, which it re-reads on every later
   turn; `ccx show <run_id>` gives the whole one, and `ccx config set output.lead full` restores it everywhere.
   Files that git sees changed since the run (or the job it goes on with) began and that are not in the agent's `files_changed` are
   in `changed_not_said` (up to 30, then a count in `changed_not_said_more`; for merged pieces that count is in `merged`), and the recap names five: "also changed, not in the
   agent's list: b.py". In a shared folder somebody else may have written them, or the check; caches such as `__pycache__/`, what git
   ignores and the old name of a file whose new one is in the list do not count. It changes no `ok` and no label.
   The whole one, and each of `ccx batch`, leaves out what is empty, what only repeats another field and how the model was picked (#1852); a
   failed or missing check, a missing review, something pending in git and every hint stay. `ccx show <run_id> --full`
   prints the record with all of it, and `output.lead full` leaves nothing out either.
   By default, serialized one-line JSON starts with the new additive `headline` field, for example
   `{"headline":"DONE",...}`. `CHECK_FAILED` / `CHECK_BROKEN` take precedence over completion; other cues
   include `REVIEW_ISSUES`, `PARTIAL`, `STOPPED`, `SELF_CHECKED`, `UNVERIFIED` and `WAITING_FOR_YOU` (not started until you have looked, `ccx held`). They summarize existing
   evidence, not a new verdict. Native line mode still expands attention-worthy results into full JSON.
   Full run output, `ccx show` (including `--full`, `--wait` and `--any`) and `ccx ui` also expose
   `headline`, separately from execution status. A finished execution without an independent passing check
   or a passing review is `UNVERIFIED`, never `DONE`. Self-authored checks remain `SELF_CHECKED`;
   weak, unknown-coverage or changed-basis checks alone do not establish `DONE`.
   `DONE` means the recorded check/review evidence passed, not proof of general correctness.
   **`ok=true` only means that nothing is known to have gone wrong; it does not mean the task was done correctly.**
   Edited existing tests or undefined-name hits do not support `DONE`. "Edited" (`edited_tests`) also covers a line that
   switches an existing test off (skip, xfail, `.only`) and test settings (`pytest.ini`, `pyproject.toml`,
   `conftest.py`, `package.json`, `jest.config.*` ...) where a line that chooses which tests run or what counts as a
   failure changed (in a new settings file: only what leaves tests out: a pytest option, `collect_ignore`,
   a collecting or reporting hook, a skip for every test, `testIgnore`, `grepInvert`), and an `.only` in a new test file, and an
   old test with a new name by which this project may not find it any more (its `python_files`; the check's `-k`, `--ignore`, `--deselect` or file patterns; what the settings
   or the command of a JavaScript test runner pick or leave out), or a file that is a test only by those rules and was deleted or moved by hand; such a
   run is reviewed like one that edited a test. It is recognised by the words in the changed lines, so a rule kept
   elsewhere (a Makefile, a CI file, a script), a changed entry of a list over several lines and what is past the first
   4000 characters of a new file are not seen. In UI task cards, an explicit
   human verdict takes precedence; probable (`soft`) verdicts retain their qualified label.
   Check output retention is also a default addition: `stdout_path`, `stderr_path`, `stdout_truncated`,
   `stderr_truncated`, and `failed_cases`, with at most 2 × 256 KiB of stdout/stderr per check, even with
   baseline comparison off. The existing `tail` is unchanged; see [check records](check-baseline.md).
   `ok` is false for whatever is known to have gone wrong: a failed check (`kind` `check_failed` or
   `check_baseline_failed`) as well as review issues, failed reviews, broken checks, no changes, no answer, worker
   statuses `blocked` / `failed` and environment failures (`receipt_ok()` in `ccx/assessment.py`). Until v0.8.2 a run
   with a failed check still said `ok=true`. `ccx show`, with `--full` too, gives the same `ok` for old runs as well;
   the stored `run.json` and the ledger keep what they had there: whether the sub-agent ended well.
   A run whose sub-agent reports that only part is done ends with exit code 0 and `"ok": true` in the JSON as well,
   but its last line says `status=partial ok?`, never `ok=true` (#826).
   The exit code of `ccx run` / `ccx resume` did not change: it is 0 for a run whose check failed, so a script reads
   `ok` or `kind`, not only the exit code. `status` is the worker's report with
   existing receipt adjustments; it is not an independent correctness verdict either. Acceptance requires
   reading `check`, `kind`, review and outstanding work; `ok=true` alone never establishes it.
   The P4-only wrapper also puts the headline first in execution-ok task receipts; see the
   [eight-receipt audit](research/2026-11-05-receipt-audit.md).
   Every receipt (whole and one-line, `ccx batch` results included), `ccx show`, `ccx autonomy merge`, `ccx q accept` (each refused or planned
   piece) and the rows of `ccx q run` / `q resume` also carry `assessment` (#1134), read from the run record when
   shown and never written back: `{"version": 1, "execution", "delivery", "check", "review", "decision",
   "revision"}`, the same seven keys as `ccx/assessment.py`'s `assess` (`revision` is `same` / `changed` only where
   the command already read the worktree's fingerprint, as the merge preview does; elsewhere `unknown`). It is the
   one field a script reads for "did it pass": `ok`, `status`, `state` and exit codes keep their meaning. A piece of a
   merged dispatch (`ccx batch --merge`) has no run record of its own, so its result has no `assessment`: read its
   `ok`, `piece_state` and `check`; a piece run again on its own (`spun_off`) carries its own run's. The
   queue, both merge previews and `headline` take their reading from it as well as from their own fields, the
   stricter of the two, so a clean run's output gains only this field. Kept as before on purpose: a check
   on tests the sub-agent wrote or edited still counts for the queue and `q accept`, and one on tests it edited still
   counts for the automatic merge. A probable (`soft`) verdict is shown as `provisional` and moves nothing. For a step that should run only after the previous one passed, `assessment.why_stop(assessment,
   ok=receipt_ok)` gives `None` or the reason to stop.
   Claude reads only that, glances at `git diff`, and records its verdict with `ccx verify <run_id> --ok 1`.
   A passed check says what it passed on: `check passed (covers: tests/test_x.py)` lists the test files the
   pytest / unittest command names (folders expanded; "not known" for other commands), adds `(only -k …)` when a
   filter or a node id runs part of them, `(without …)` for what `--ignore` leaves out and `(a list in … may leave some
   out)` for a `conftest.py` with `collect_ignore`, and flags `basis changed` when the sub-agent edited one of them or a
   `conftest.py` above them, "tests added by the sub-agent in …" when it only added tests to one, and "written by
   the sub-agent" / "only tests the sub-agent wrote" for new test files. It is shown in the result, the recap line,
   `ccx show` and the ledger. When every test file the check ran was written or changed by the sub-agent in that
   run, the run is not plain ok: kind `ok_self_checked` (still exit 0; `check.basis` and `needs_lead` say "not
   independently verified", `ccx ui` asks the person, it is never auto-judged right). `[escalate] on_self_checked`
   decides what else happens: `review` (default) has it reviewed against the task text, `rung` has one stronger
   rung redo it first, `off` only labels it. A read run that answers nothing (an empty summary) is
   not ok: kind `no_answer`, with a hint to ask again on a stronger tier.
   Receipts use `agent` / `model` / `effort` for the final executor (`model` remains `model/effort` in compact output),
   retain the initial pick as `requested_agent` / `requested_model`. When the job went to another agent or model than the one
   it was given to, `who_changed` right after `headline` (and the `Result:` line in a terminal) says so and why, as in
   `given to claude sonnet, went to codex gpt-6.3-astra: claude was out of quota`. They also add `reassigned claude→codex (quota)` to the
   one-line result and recap after a quota reassignment; old records without the new fields remain readable.
   Budget stops say `stopped: budget $X reached, review not run` (or name the fix round when review already ran),
   review errors say `review not run (<reason>)`, and these summaries use `stopped` / `partial` and `ok?` instead
   of plain ok while preserving the existing `ok_self_checked` wording and command exit codes.
   Role receipts, `route` and compact `ccx show` retain `effort=auto → xhigh: <basis>`, including the difficulty
   score and triggered rubric items or keyword reasons.
   Failure keeps its original status and `ok=false` even when a notice is present; only successful work reported
   as done becomes `stopped` for a budget stop, or `partial ok?` for quota reassignment or an unavailable review
   (including `verdict=not-run` without an error field).
   Same-vendor model substitution adds a `(model)` note without changing success status; terminal summaries use
   the same notices/status as the recap and direct uncertain results to inspection rather than a positive verdict.
   Review fix rounds inherit the initial `requested_*` and quota reassignment, recovered attempts update the
   top-level executor, and compact receipts retain the worker's original status as `reported_status` when their
   displayed status changes; `ok` and exit codes retain their execution meaning, and a budget-stopped
   `ok_self_checked` still says its check is not independent.
5. **Recover from problems.**
   - Codex reports `blocked`: ccx continues **in the same Codex session** one rung up (high), with no re-briefing.
   - Codex says done but ccx's own `--check` fails: it climbs a rung too (in the same session when the agent stays
     the same), told the lines of the output that look like errors, when its end does not show them, and its last 400 characters
     ([why](research/2027-01-01-check-errors.md)). With `ccx config set defaults.focused_retry true` that attempt is handed the failing command and the
     last ~2000 characters of its output and told to fix only that (default off until a measured round backs it).
     Exception (#827): if the check's first word is a program that is not on PATH, the check could not run, which says
     nothing about the work: the result is `check_broken` ("check program not found: <name>"), with no climb; see
     [check-shell.md](check-shell.md#check-program-not-found).
   - Codex is out of quota: Claude takes over (experimental: this way round tested with stand-ins only; the one real switch was Antigravity to Claude).
   - The account can't use a model: if the price table rates it, ccx remembers that and moves to the cheapest usable
     model of the same agent at least as able (the best one left when none is). If the price table does not rate it
     (a new or mistyped name, from `--model` or your own tiers.toml), ccx cannot tell what is as able, so it swaps
     nothing: the run fails (exit code 2, kind `model`) and says which model, what the CLI answered and which models
     of that agent it rates (#841). Where the price table rates no model under the agent's name at all (`dsh`), nothing
     is swapped either, and the run ends with the CLI's own error. Tested with stand-ins only.
   - Another agent (or the same one in another mode) should go on with a job ccx ran: `ccx run --after <run_id> --to codex "what to do
     now"` (experimental, fake CLIs only). It gets the task as first given, what was asked since and a page on what is there now,
     and works in the same folder. It stays the same job: label, check, review and mode go on unless you name others, and the review
     and `ccx undo` cover the work of all its runs, as with a resume. A named reviewer that now does the work itself is
     replaced. What was said of the job on the chat page of `ccx ui` holds as well, also after `ccx resume`,
     with `--carry-on` of a conversation ccx had in that job, and in an AI's `ccx_run`: an agent that is to take no part neither
     works, takes over nor reviews until you name it, at the page or with `--to` in a terminal (`ccx_run` refuses it, as does a
     `--model` of its without `--to`; an AI that types the command in your terminal cannot be told from you for certain, so it is not stopped);
     the reviewer and the check named there stay, and so does "no review", until you give `--review on` or a `--reviewer`. For a conversation ccx did not start, see `--carry-on`.
   - A timeout or crash: `ccx resume <run_id>` continues (as does `ccx task resume` for a checkpointed task),
     keeping the run's label, acceptance check and review setting (`ccx resume` takes `--check` / `--review` to
     change them; `ccx task resume` always keeps them). When somebody committed or edited in the folder since, its review
     and undo count from its own start; what the run before it had changed and nobody committed or put back is then named
     in `files_before`, as for `ccx run --carry-on`, unless that run was `DONE` with a review that passed, or you accepted it (`ccx verify`). With
     files named there a passed review alone does not make it `DONE`, only a passed check does. Accepting the run that is
     named clears its files from the next resume on; what others left is then named. What a run that took over with
     `--carry-on` had found clears when you accept that run itself. When ccx cannot tell, the
     receipt says so (`files_before_error`), and a review alone is not enough either. ccx looks at the run you
     resume, those before it, and what went on from them in this folder since
     (not a message that was answered in the session).
   - What is said of a run that went on is said of the whole job, not only of its last part, in the receipt, `ccx show`, `ccx now`,
     the pages, `ccx_show` and `ccx q accept` alike:
     - After a run that only read (a question about the work), the check and the review are still those of the last run that
       changed files; `work_run` names it. When that question itself failed, it stays failed, and problems a review found in the work
       are still listed. A word on that work (`ccx verify`) goes to that run.
     - When somebody edited or committed in between, the next review sees only the new part. Problems found before that stay
       open (`open_issues`, `ok: false`) until a review sees that work again; accepting the newest run (`ccx verify`) settles them as it does those of any review. A pass while
       `files_before` names files is `assessment.review: "part"`, which counts as no review of the whole.
     - The reviewer is given the task as first asked and what was asked since, not only the last words; when it sees only the
       new part, only what was asked for that part.
   - `ccx stop --all` (experimental, fake CLIs only) first pauses dispatch in this hub, then stops
     running delegations and queues (on Linux and macOS up to 8 unrelated ones side by side). Its JSON groups evidence under `stopped` and `stop_unknown`.
     Any unconfirmed stop gives exit 2. Follow each `hint`. On Linux and macOS a run that had already been stopped or cut
     off is under `stop_unknown` too while a program it started still runs on this computer (`left_running.others`, with
     the limits given there), each time you ask (#2078). So is one that may write and went on with another agent after a limit, for what
     the first had left running. A server that a run left when it ended by itself is not. `note` says when ccx could not
     look at all programs. The `unreachable` list covers four kinds of work
     you must stop yourself. Stop threads and scheduled tasks in their apps, sessions started outside ccx in
     their app or terminal, and agents already launched by `ccx relay continue <packet> --launch` in their terminal.
     Even after a restart or an unconfirmed stop, new dispatch (including resume, queue, batch, relay
     launches, `ccx send` and live board pushes) stays blocked. `ccx say --now` still posts once to the
     board and exits 0 with `now.paused: true`. You can still use `ccx show`, `ccx q ls`,
     `ccx ui` and `ccx stop`. If a sub-agent calls `--all`, its own run and its ancestors stay alive so it
     can return the results. They appear under `stop_unknown`. The lead should run `ccx stop --all` again
     from outside that delegation.

     The pause applies only to the current hub. It guards against mistakes. An agent deliberately trying
     to bypass it can change its environment or use another hub. To allow new dispatch, confirm
     `ccx stop --lift` in a terminal or use `ccx stop --lift --yes`. The web UI and processes identified
     as sub-agents cannot lift the pause. Lifting does not restart any work.
   - `ccx stop <run_id>` asks the run to stop and tries to end its recorded sub-agent and process tree.
     It also stops active delegations the run started through ccx, reporting each under `children`.
     To stop one whole queue run, use the `q-...` ID in `ccx q ls --long` (`runner.run_id`).
     The runner stops taking new pieces. Each active piece has its own stop result. These links are
     experimental and available for runs started with this version.
     With a live sub-agent, `stopped: true` (exit 0) requires proof of exit (#1340). If the local process has
     exited but ccx is still writing the record, the answer includes `process_exited: true` and `state: running`.
     Check `ccx show <run_id>` for the final record. With a shared hub and a sub-agent on another machine,
     ccx waits up to `--wait` seconds (default 15) for that machine to record `stopped` or `finished`.
     Both success and timeout keep `requested: true` for that remote request.

     A live or unreadable process, surviving descendants, or a remote timeout give `status: stop_unknown`,
     `stopped: false` and exit 2. Follow `hint` to check the run and PID on the host. A run's own ccx may
     already have recorded `stopped` for its child while descendants listed in `left_running.others` still run.
     The same checks apply to the active stage of `ccx stop w-<id>`.

     On Linux and macOS a sub-agent is asked to end first (`SIGTERM` to its process group), however ccx stops it; what
     is still in that group after 3 seconds is killed. That gives its CLI the chance to end commands it runs in sessions
     of their own, which no signal to the group reaches (#2037). Then ccx looks for up to 2 seconds for programs this
     run started that still run: those with this run's `CCX_PARENT_RUN` in the environment they were started with, and
     those that ran under the sub-agent when it was stopped. ccx names them and never ends them, since a server may be
     meant to stay. `ccx stop` then answers `status: stop_unknown` (exit 2) with the numbers and names in
     `left_running.others`, also when you stop the same run again later or a run that had ended by itself (where the
     run's own ccx was gone, only what has this run's number in its environment is found again). After a time limit, a
     cap or a stop they are in `left_running` of that attempt in the run record, and the receipt's `needs_lead` says so.
     For a run of another computer, `ccx stop` passes on what that record says. `ccx resume` does not wait for them. A
     tool that keeps a helper running for the next time (a build daemon) is named as well: nobody can tell from here
     that it does no harm. A `ccx run` the agent began is not among them: `ccx stop` stops it as a run of its own, a
     time limit, a cap or Ctrl-C does not (its own `ccx stop` does). Not found: a program that was given another
     environment and whose parent had already ended, and one of another user. macOS hides the environment of its own
     programs (`/bin/bash`), so those are found only when they ran under the sub-agent at that moment. When ccx could
     not look at everything, `note` says so, and `tree_job` of that attempt does. A program that still holds the
     sub-agent's own output keeps the run from closing until it ends. Tried with stand-in agents only; how the real CLIs
     act on `SIGTERM` has not been measured.

     On Windows a sub-agent and what it starts are held in a Job Object (#1885), as a check is (#911). Every way ccx stops
     it (`ccx stop`, a time limit, a spending cap, no output for `run.stall_minutes`, Ctrl-C) then also ends a program
     whose parent has already exited, and ccx waits up to 5 seconds until they are gone, so that nothing keeps the
     folder's files open. That includes a background service it started and a delegation it began with `ccx run --bg`.
     `ccx stop` on the parent closes that one's record as `stopped`; after any other stop the next
     `ccx show <run_id> --wait` or session start closes it as `interrupted`, and `ccx resume` goes on with it. One that
     was still preparing is closed only after 10 minutes, and until then `ccx stop` says `stop_unknown` (exit 2) for it;
     one that had no record yet stays without one. A sub-agent that ends by itself leaves what it started running. If such a service still holds the sub-agent's output, though,
     ccx waits for it until the time limit, as before, and then ends it. The job lets no process leave it: a program that
     asks to break away (`CREATE_BREAKAWAY_FROM_JOB`) and does not fall back fails to start (error 5). Not covered: a run
     whose own ccx has died (the job is gone with it, the process tree is still ended), a program another service starts
     for the sub-agent, and one that left the process tree in the moment before the job held it. If the job cannot be made
     or joined, or something in it is not gone after 5 seconds, `tree_job` in that attempt of the run record says why
     (not after Ctrl-C, which leaves no such note).

     During preparation, both `ccx stop <run_id>` and `ccx stop <run_id> --abandon` cancel the pending launch.
     If ccx has already created the child process but has not recorded its process ID (PID), ccx ends that
     process without sending the task. If the PID could not be written down just then (another process held the run
     record for 5 seconds, or the disk was full), the agent begins without a recorded PID until its session is known.
     A stop in that time, with `--abandon` too, ends it. A plain stop also cancels a task still waiting to be sent
     after registration.

     `--abandon` (experimental, run IDs only) marks the run `abandoned`. Once the PID is recorded, this leaves the
     agent running without checking for exit. Its own ccx still enforces timeout and cost limits. Use plain
     `ccx stop <run_id>` to end an identified surviving agent. The record stays `abandoned`.

     Once the sub-agent is done, how a stop ends the run depends on how far ccx got (#828):
     - A check was running or had run, or the review began: the run ends as `user_stopped` (`state` stopped, `ok`
       false, `stop_requested: true`, exit code 2), and no review after the check and no fix round start. A running
       check (and the baseline comparison) is ended with its process tree within about a second and has no verdict:
       `check.passed` is `null` and `check.stopped` is `true` (`check.started: false` when the stop came before it
       began, so it was never started); what it had printed stays in its logs. A check that had finished keeps its
       result. A review is not interrupted; its verdict stays in the record. After at most a couple of seconds
       `ccx stop` during this check or review answers `stopped: true` if the run has closed by then, else
       `requested: true` (exit 0 both).
       The kill is a hard one: the check's own cleanup does not run. On Windows the check also runs in a Job Object, so a
       stop or a timeout ends a process whose parent had already exited too (#911); a check that ends by itself leaves
       what it started running. The job lets no process leave it, so a program in a check that asks to break away
       (`CREATE_BREAKAWAY_FROM_JOB`) and does not fall back fails to start (error 5); Git Bash falls back. If the job
       cannot be made or joined, the kill is the tree alone and the run record's `check.tree_job` says why. A process the kill misses (on POSIX one that started a session or process group of
       its own, #959; on Windows one that left the tree before the job held it, or any under that fallback) keeps
       running. If it still holds the check's output pipes, ccx stops waiting about 5 seconds after the kill: what
       the check printed until then stays in its logs (#963), and the check's `tail` says some of its processes may
       still be running (a timeout: after its usual `timed out after Ns`).
       On Linux (#959) ccx does not end such a process either, but says it is left. Each check's environment carries a
       variable of its own, `CCX_CHECK_TREE` (a new random value every time; a check run by a ccx inside another check
       keeps the outer value and adds its own after a colon). After a timeout or a stop ccx looks through `/proc`, read
       only and for at most 2 seconds, for processes started since the check began that still carry this check's value
       and are not in the process group the kill reached, and the `tail` says how many: `at least N process(es) it
       started are still running (ccx did not end them; pids and start times under tree_job in this check's record)` (or
       `ccx could not finish checking for processes it started`, when it found none and the look did not finish). The
       number can be too low: a process is missed when it dropped the variable (`env -i`, `sudo`, a tool such as tox
       that passes on only some variables, a unit started with `systemd-run`), when ccx may not read it (another user's,
       or not dumpable) or when it overwrote its own initial environment. Their pids, start times and program names
       (`comm`, at most 15 characters) are only in the check's record, never in the `tail`, which also goes into a
       sub-agent's retry prompt, and not in ccx's receipts (only `ccx show --full`, which prints the whole run record,
       shows them): `check.tree_job` in a run's `run.json` (also for the checks `ccx merge` runs),
       `check_result.tree_job` in the relay record file (not in what `ccx relay continue` prints), and `check.tree_job`
       in the `q_accept` ledger event (not in what `ccx q accept` prints). The list may hold a process this check did
       not start (one that a service manager, or a server the check started, launched for someone else with the check's
       environment), so the count in the `tail` may be too high as well as too low, and a pid may have been reused
       since: check the start time and name (`ps -o pid,lstart,comm -p <pid>`) before ending any. Costs: a timeout or a
       stop may take up to 2 seconds longer; the check sees one more environment variable whose value changes every run
       (a tool that snapshots the environment or keys a cache on all of it sees a change); ccx reads the environment of
       the same user's processes started during the check (read only; with AppArmor this may log denials). To leave a
       process out on purpose, start it with `env -u CCX_CHECK_TREE <command>` (a whole shell line: `env -u
       CCX_CHECK_TREE sh -c '...'`). Where `/proc` cannot be read as ccx's own (another pid namespace's `/proc`, no
       `NSpid` line before Linux 4.1, no `dir_fd`), nothing is looked at, the `tail` is as before, and `check.tree_job`
       says why on every check, also one that ends normally. Other POSIX systems (macOS) are as before.
     - No check ran and the review had not begun: the finished work stands as it was (`finished`, `ok`, exit code 0,
       result as the sub-agent gave it), no review starts, and the record says so (`stop_requested: true`,
       `review_skip.stopped`).
       The receipt's `hint` (and the `Next:` line of `ccx run`) says a stop was requested near the end and what was
       skipped (#867); `ok`, `kind`, `state` and the exit code do not change.
     - No review was going to run at all (`--review off`, or it decided not to): the same as the line above.
     When the run ended `user_stopped` after a passed check, `ccx stop`'s answer adds `why` (the receipt's "look at the
     result first" sentence) before `resume`, which stays (#867).
     `stop_requested: true` (or a `stop.request` file in the run's folder) makes L2 auto-merge refuse the run in
     every case; the person decides.
     If the run already ended because its review found problems and ccx is running the fix round (a run of its own,
     with a new id), `ccx stop` on the first run's id applies the same stop checks to that fix round. Its answer carries the fix round's
     `run_id`, `followed_from` (the id you gave) and says so in `why`. The fix round's own record can appear up to 30 s
     after the first run ended, so while that is still possible (its ccx is alive) `ccx stop` looks for it for as long
     as it waits; if none shows up it answers `not running` (exit 2) with a note that it may still start: stop again
     or watch with `ccx show <id> --wait`. When no fix round is running or due it answers `not running` as before
     (#847).
     Whether a run's own ccx process is still there is no longer decided by its process number alone (#1045): a
     number that another program took over after the run's ccx ended made `ccx stop` (and the sweep behind `ccx show`,
     `ls` and `stats`) wait for a ccx that was gone, and the record stayed `running`. A run now also records when its
     ccx process (`ccx_start`) and its sub-agent (`pid_start`) started: Windows creation time, on Linux the boot id,
     pid and time namespace and start ticks (read only when /proc is this process's own pid namespace's, else nothing
     is recorded). Only when both can be read and differ is the number taken as reused: then `ccx stop`
     closes the record as before and does not end that process. Anything else counts as "still there": nothing
     recorded, not readable, another platform. macOS: the start time the kernel keeps, to the microsecond (#1273;
     checked in CI only). Records written
     before this have no start, so they behave as before too: such a record stays `running` until the process holding
     its number ends (for example a restart of the machine), then `ccx stop` closes it. A `running` record from
     another machine older than 14 days has no way out here either; this change does not give one. The same judgment
     is used by the session-busy check of `ccx resume` and by the wait for a review fix round; a record written on
     another machine is judged by its process number alone, as before.
     A run that is still preparing (its record is on disk but has no `ccx_pid` and no sub-agent `pid` yet: those are
     written when the sub-agent starts) is no longer taken for dead (#1046): `ccx stop` writes the request and, while
     the run's `beat` / `run.json` is newer than 10 minutes, answers `requested: true` (exit 0) without closing it.
     This also applies if the sub-agent starts during the wait. The request alone makes no claim of exit.
     Normally the run sees it before starting the sub-agent and ends as `user_stopped`. A run
     whose ccx died while preparing (for example Ctrl+C during the snapshot) stays `running`; only after 10 minutes
     without any change in it does `ccx stop` close it (or the sweep behind `ccx show` / `ls` / `stats` has closed it as
     `interrupted` by then): the answer says so. A run that has just started and has not written its record yet (its id
     is already out: `ccx run --bg` prints it, `ccx q ls` shows it as `live`) can be stopped too (#1049): `ccx stop`
     writes the request and answers `requested: true`, and it starts no sub-agent; no record is closed here. If no
     record ever appears, its ccx ended before writing one and nothing is running. The `stop.request` left in that
     folder also stops a later run given the same id by hand (`CCX_RUN_ID`) as soon as it starts.
     The `beat` file is written from the moment the record is, also while the run prepares (#1050), so a slow
     preparing step (the undo snapshot, a check baseline) is not taken for a dead run after 10 minutes, as long as the
     heartbeat can be written (if the machine sleeps for more than 10 minutes, the sweep can still run before the
     next beat and close the record as `interrupted`; the run then starts no sub-agent); the
     "10 minutes without any change" above is counted from the last heartbeat, which goes on until the run's ledger
     row is written (#1132) and stops when the ccx process ends or the run is left. The tradeoff: a ccx process that is still there but stuck (git hanging, say) keeps
     the run alive; end that process first, and 10 minutes later `ccx stop` or the sweep closes the record. A run
     the sweep closed while it prepared starts no sub-agent.
     **A run that ended without its ledger row (#1132).** A run is closed by writing its final record and then its
     ledger row. If the closer (the run's own ccx, the sweep, `ccx stop`) dies between the two, the sweep behind
     `ccx stats` / `show` / `resume` / `q` now writes that row, once, so `ccx stats` and the spending caps count the
     run. This is on by default. A row is written only when the run's `final.lock` is from this version (it names
     `host` and `start`), its holder is gone, and the run folder has no `final.row` (an empty file left after the row
     is written), so a row you take out of the ledger by hand, or a ledger you replace, does not come back. The holder
     is gone when, on this machine, its process number and start say so; from another machine, when the claim (for the
     run's own ccx also its `beat`) has not changed for 10 minutes. Only runs of the last 14 days are looked at, and
     runs closed before this change get no row. If run folders are copied to another hub by a tool that drops empty
     files, those of the last 14 days that the new ledger does not have are written into it. When the row cannot be
     written (a field of `run.json` of an unexpected shape), the sweep skips that run only and `ccx show <id>`
     (without `--wait` or `--full`) says so in `ledger_row_missing`.
     **A run whose closer died before the final record (#1132).** If the closer dies after claiming `final.lock` and
     before the final record, the record used to stay `running` for good. Now the sweep and `ccx stop` judge the
     holder the same way as above and, when it is gone, take the claim over by creating `final.lock.1` beside the old
     one (nothing is moved or removed; of several callers only one wins). The taker then closes the run as
     `interrupted` (`user_stopped` under `ccx stop`) and writes its row once. A taker that dies too can be taken over
     once more (`final.lock.2`): at most 2 takeovers per record. After that ccx stops trying, the record stays
     `running`, and `ccx show <id>` and `ccx stop <id>` carry a `closing_failed` field that gives the likely cause and
     the way out: fix the field of `run.json`, delete `final.lock.2`, and the next sweep tries once more (`closed_by`
     of `ccx stop` keeps its old meaning). `ccx stop` also answers, as before (`stopped: false`, exit 2), when closing
     fails under it before the final record is written, with `closing_failed` naming the error type and saying that
     the next sweep or `ccx stop` tries again; the command whose own attempt used the last takeover shows the "no
     longer retries" text at once. When the final record was written and only the ledger row failed, `ccx stop`
     answers as for a normal stop (`stopped: true`, exit 0) and adds `ledger_row_missing` (the next sweep writes the
     row). The price:
     a run that had in fact finished and passed its check is shown as `interrupted` (its check and review results
     lived in the dead process). A closer on another machine can be taken over while it is alive when that machine
     slept or was slow for more than 10 minutes, the two clocks differ by that much, the shared folder reports file
     times late, or it runs a version from before this change and its closing took more than 10 minutes; then the
     record ends as `finished` and the ledger can hold two rows for it, or the record says `interrupted` while the
     ledger says it succeeded. Only the sweep takes over another machine's run. Plain `ccx stop` never closes a run of
     another machine (it asks that machine's ccx to stop it).
   - You want a spending limit: `ccx run --max-usd 0.5` (or `ccx resume --max-usd`; default `[run] max_usd`, 0 = no
     limit, which holds every job, whichever command starts it) stops the whole delegation once its attempts, review and fix round together have spent that much
     (API-equivalent $, as on the receipt): the next rung, a review that was due or the fix round does not start,
     and the result says `max_usd: {cap, spent, stopped_before, note: "budget cap reached"}` with a `needs_lead`
     (`needs_lead=max_usd` in the recap). Such a run gets no automatic "probably right" and is no evidence for an L2
     merge: you decide. It is checked between steps, and every 5 s while an attempt works (#1616): the attempt is stopped after
     the request that reaches the cap (kind `max_usd`, `stopped_before: "rest of the attempt"`), nothing it changed is
     undone, and `ccx resume` goes on in its session once it is given a higher cap (below). So the total can go over by the requests that were under way. How the usage
     of finished requests is read: Claude Code and Codex, their session files, those of
     their own sub-agents included (so a one-off question to Codex, `ccx ask` say, keeps its session file when it has a cap); Antigravity and `dsh`, their output. Gemini CLI
     reports only at its end, and a model without a price (most Antigravity ones) cannot be counted in dollars at all: ccx says so
     before it starts, in `--dry-run` and on the receipt (`max_usd_late`, `max_usd_unpriced`), and only the time limit
     (`defaults.timeout_sec`, 30 min) ends a long attempt there. A running review finishes (a review stage of `ccx way --preset` is stopped like any attempt). Cache reads count at their own lower
     price, a sub-agent of Claude Code's at its own model's (without a price: at the attempt's), Codex's at the attempt's. The cost of an attempt that ended by itself is counted the same way (#1650).
     The cap counts the whole job: what `ccx resume`, `ccx run --after`, a hand-over and a later review spent on it, too, whichever
     AI did it. The cap named last with `--max-usd` or `--max-tokens` stays with the job, so a resume need not name it again; one that
     comes from the settings is read anew each time. When the job has used it up, nothing is started, and the message says
     how much was used: go on with a higher `--max-usd` (0 = no limit), which only you can give, no AI ([what only you decide](threat-model.md#what-only-you-decide)). `ccx task resume` keeps a cap that was
     named for the step it goes on with. Another task given to a session that had finished
     (without `--new`) and a message (`ccx send`) start at zero. A queue piece is a job: all its runs count, also those that failed. At its cap it
     is `blocked`, no `ccx q run` starts it by itself, and `ccx q run --retry ID --max-usd N` goes on with it (the command that ccx suggests also has `--if-run RUN`: when that piece has another run by then, or the folder has another queue, nothing is started or changed, #2301; `ccx q run --max-usd` caps
     each piece that run starts; the piece keeps it, and when it is split its parts share what is left of it, also when it is the usual
     `[run] max_usd`: what one leaves is there for the next, and parts that are split again use the same cap. The N of a later `ccx q run --max-usd N` is for all of them together, until another is typed: it takes the place of the usual cap, and of the piece's own one when it is lower; 0: no limit of the list's. A part stopped at it goes on with `--retry ID --max-usd N` for that part, and N is its own cap from then on: when it is no more than the part could have used anyway, what it spends is still paid from the amount they share; a lower one typed for the list after that holds for it too).
     `--max-tokens N` (experimental, tested with fake CLIs only; default `[run] max_tokens`, 0 = no limit) is the same cap counted in tokens: fresh input, cache writes,
     cache reads and output, each once. It also holds for a model without a price. With both, the one reached first stops it. The
     result is the same `max_usd` stop, with `unit: "tokens"`. A CLI's own total may be lower: Antigravity's leaves cache reads out. With either cap the receipt has
     `cap_used: {usd, tokens, cache_reads}`; `usd` counts only what has a price, and `unknown_attempts` (when there are any) says how many attempts' tokens could not all be read and are missing from it (#1769). `ccx run` and `ccx resume` take `--max-tokens` (else `[run] max_tokens`); `ccx way`, `batch`, `q run` and `task resume` do not. The amount in dollars, `[run] max_usd`, holds what each of these starts: every piece, step, version or turn is a job. `ccx way --preset`
     (experimental) takes `--max-usd` (else `[run] max_usd`) as the cap of the whole pipeline, looked at before each stage
     (`way` without `--preset` refuses `--max-usd`). Not the same as `--budget`, which caps only the sub-agent's own sub-agents.
   - The queue's own budget (`ccx q budget USD`): while pieces run side by side (`ccx q run --max N`, `--lanes N`), what
     each may still cost is held out of the budget until it ends (#1571). That is what is left of its own `--budget`, else
     the cost of the dearest piece of the same mode (read or write) this queue has finished, else of the dearest among the
     last 20 such runs of queue pieces in the ledger, else of this queue's dearest of the other mode. When nothing is
     known, one piece runs first; if its cost cannot be told either (no price, no usage), others of its mode no longer wait. A piece that does not fit waits for a running one to
     end, with a line on stderr. Writers that take turns because of the budget still get a worktree each, as parallel ones do.
     With nothing else running, a piece is not started when what is left is less than such a piece usually costs here: the
     median cost of the pieces of the same mode this queue has run (one that failed counts, and so do a piece's earlier tries; one
     that cost $0 or was stopped does not), and no more than its own `--budget` leaves it. The
     queue then ends with `stopped: "budget reached"`, `left_usd`, `next_usd` (that estimate) and an `ask`: raise the budget if it is
     worth it. Nothing stops a piece that has started, so the queue can still go over: by the first piece of its mode,
     whose cost nothing here tells yet (it starts as long as anything is left), or by what a piece costs above the estimate;
     side by side, by what each of them costs above what was held for it. A budget of 0 means that nothing
     may be spent: no piece starts (unlike `--max-usd 0`, which is no limit).
     Work on a piece that `ccx q run` does not start itself has the same money: `ccx resume`, `ccx run --after` or `--carry-on` and a late review
     do not begin once the budget of the list or the piece is used up (the message names it; `ccx q budget N` raises the list's),
     and what they cost is added to the piece. A `--max-usd` named there does not lift that budget. A part of a split piece goes on with its share
     of the cap, not with the cap of the whole. A late review also waits while its list is stopped. Nothing is held out of the budget
     for a run started this way while it works.
   - How to use a preset, step by step: [pipeline](pipeline.md).
   - The docs stage of `ccx way --preset` (experimental, effect Unknown; e.g. the built-in `full`) starts only after
     every stage before it passed. It is handed the task, the plan, what was built and the review, and may change
     documentation files only: by default `*.md`, `*.rst`, `*.adoc` (not `.txt`); `paths` on the docs stage
     replaces that list. ccx compares the whole working tree before and after it (new, deleted and renamed files
     count). Any other file changed stops the pipeline, names the files and says how to put them back (`ccx undo
     <docs run id> --apply`); changing nothing is "nothing to change", not a failure. What this does not see:
     `.gitignore`d files, `.ccx/` and `.git/`, anything outside the repository, uncommitted changes inside a
     submodule or a nested repository, and a file changed and changed back within the stage. Files you edit yourself
     while it runs count as its changes, and the undo it suggests puts those back too, along with the docs it wrote
     correctly: don't edit the folder while it runs. With `--check`, ccx runs the check again after it. `--dry-run` and the receipt say which files it may
     change and which it did.
   - For a `ccx way --preset` pipeline (experimental, effect Unknown), `ccx stop w-<id>` requests a stop for the
     current stage and prevents later stages from starting. It names the stage or reports that nothing is running.
     If ccx cannot confirm the process has exited, it returns `status: stop_unknown` (exit 2) and a `hint` on how
     to check. `ccx resume w-<id>` skips stages that passed, so you do not pay for them again. An interrupted stage
     continues with the same session, model and effort. If its run had already ended when ccx was cut off,
     ccx uses the recorded verdict and docs check to judge the stage without running it again.
     The plan, the review's verdict, the cost so far, the cap and the pinned models
     carry over. The pipeline's record (`<hub>/ccx/ways/<id>/pipeline.json`) is written at the start and the end of
     every stage, so this works after Ctrl+C, a closed window or a killed process too. Before it goes on it compares
     the working tree, HEAD and the branch with how the pipeline left them and, for a stage not started yet, who would
     do it now with what you agreed to; if any differs (or git cannot compare) it lists what and stops at $0. Changes
     you committed yourself are said as commits, with "the files are as the pipeline left them" when that is so.
     `--yes` accepts that list (with `--check` given, the check runs once on the tree as it is first; if it fails,
     nothing goes on) and the receipt records what was accepted. `ccx stop w-<id>` works at any point of a resume,
     that first check included; a stop request left from before does not stop the next resume. The cap
     (`--max-usd` or `[run] max_usd` when it started) is kept: `ccx resume` uses it and counts what was spent; a
     pipeline stopped at its cap goes on only with `ccx resume w-<id> --max-usd <more>`, and a cap not above what was
     spent stops at $0. The docs stage's "documentation only" adds up what each of its runs changed, across resumes:
     an edit by hand between two runs does not count, a file put back since no longer stops it. The snapshots it
     compares are written down (path, mode and content hash of each file) in the pipeline's own folder under the
     hub, not in the repository, until the pipeline is over; if one is gone anyway, it says so and `--yes` lets the docs stage pass without that check. A stage stopped by a usage limit
     says when it resets, where the CLI said so, and the command to go on; ccx does not wait and does not hand the
     stage to another agent. Only one ccx runs a pipeline at a time (an OS lock, freed when its process ends however
     it ends): a second `ccx resume` of the same id is refused. Where the file system takes no locks, it goes on
     without one and says so (`lock_note` on the answer and the receipt, `no_lock` on that resume); `ccx stop`
     then says it cannot confirm whether it still runs, instead of "not running". A `ccx stop` that comes as the
     last stage ends says it had already ended and how, and stops nothing. `--yes` with a run id, or a `ccx resume` option other
     than `--yes` and `--max-usd` with a pipeline id, is an error. Not seen: files `.gitignore`d or in `.ccx/`; never
     run with a real agent.
6. **Learn and report.** Every run goes into a ledger. The ledger itself, and the `ccx ability` evidence (see "does not steer routing" above), do not steer routing. What does: a run that has a difficulty (`--b`, rubric flags or `--minutes`) and ends in a definite failure, or a success that was checked (by a passing ccx check, or a self-report whose every line is a passing pytest summary such as "8 passed in 0.12s") with no unresolved review, also updates `ccx/routing-state.json` (`learn.record_outcomes`), and `ccx verify` corrects it. A success nobody judged is recorded by a probable verdict about 12 hours later (`verdicts._soft_verdict`) unless you judge it first, but only when ccx's own check passed and any review passed, was skipped or could not run because no usable reviewer from another vendor exists; a sub-agent's self-report alone, a check on existing tests the sub-agent edited without a review that really ran and passed, a check on tests it wrote without a review that held it against the task, or an unfinished review leaves it for you. Later picks by task-routing read that file, so such a past run can change the next pick. Runs without a difficulty, `--dismiss`ed ones (from the dismissal on; what it taught routing when it ended stays) and runs ccx judges unrelated to the model's ability or untrustworthy (such as quota, capacity, auth, timeout, env, a broken check, no changes, no answer) do not teach routing.
   `ccx report` builds a dashboard: who spent how many tokens of which kind, quota use and spend; a saving only once `ccx trial` has measured one.

The other way round, run the same command inside Codex with `--to claude`: Codex leads, Claude Code is the sub-agent.
Codex's sandbox decides whether that works: ccx writes its run records into the hub and the sub-agent needs the
network. `ccx doctor --codex-lead` checks it (row "Codex as lead (sandbox)"; plain `ccx doctor` shows it as one info line). On Windows only `danger-full-access` worked in real
runs (codex-cli 0.164): in `workspace-write` the commands run as a separate sandbox account, and a Claude sub-agent
started there refused every edit, even with the hub and `~/.claude` as writable roots and the network on.
**Safety:** full access means every command the Codex lead runs has your rights, with no sandbox (your files, the
network, your credentials); use it only for a lead you would trust at your own keyboard. A narrower way, by Codex's
docs but **not yet checked on a real run**: keep `workspace-write` and let only ccx's hand-out commands
(`run`, `ask`, `resume`, `discuss`) run outside the sandbox with a Codex rule: `ccx doctor --codex-rule >>
~/.codex/rules/ccx.rules` (rules are experimental in Codex; `ccx doctor` then says Unknown, not ok).

**What if the same task is started twice?** While a `ccx run` is still at work, a second one with the same task (folder,
text, names of the files with the person's words, agent, provider, model, effort, tier, mode, role, seat, label, check, worktree or not, `--task` and `--step`) starts nothing: it answers
with the first run, in the form `--bg` uses (`run_id`, `state: running`, or `finished` when it ended at that very moment, `next`), so whoever asked goes on with that one;
`"delegated": false`, `same_task` and `why` say that it was not given out again (#1588). `--again` runs it all the
same (a run started beside another one does not keep a third one out). Once the first has ended (its ccx process: it may tidy up for a moment after its result), the task may be given
again without it; within an hour of that end a line on stderr (and `done_before` in the answer of `--bg`, `ccx batch`, `ccx q run` and the MCP tools) says that this task already ran, as which run and how it
ended (#1836; of one that was cut off, the `ccx resume` that goes on with it; of one whose AI still runs without its ccx, that); it is not held back for that. The first is known by a file lock that ends with
its ccx process; where the file system cannot lock, both run as before. `ccx batch` and `ccx q run` ask in the same way: a piece that
somebody else is doing right now is not started, its row has `skipped` and `same_task`, and a piece of a list stays open
for the next `ccx q run` (the one at work does not look at it again; under a yes the next starts by itself where `run.go_on` is on). The same work twice, word for word, in one plan of `ccx batch` is done once (`done_once`), and `ccx q add` of a piece the list has already and will still do adds nothing (`already_queued`); `"again": true` in the plan, or `ccx q add --again`, has it done again. `ccx task resume` starts nothing while that
step is being done, and a `ccx run` or a `ccx batch` task for a step that `ccx task resume` is doing starts only with `--again` (`"again": true`), and `ccx resume` of a run of that step waits for it (exit code 3). Two `ccx run` for one step are two parts of it: both run.

**Does the sub-agent know what you discussed with the lead?** Not directly: copying a long conversation into every
sub-agent would be expensive, and Claude and Codex can't share a context window anyway. The sub-agent gets the
brief (the lead's distilled summary), the project background, shared memory and the files themselves. What gives
continuity is the **sub-session**: the next task from the same conversation, folder and agent within an hour
continues the same sub-session automatically, so it remembers what it already read and did (`--new` for a fresh one). If another run is working in that
sub-session right then (tasks started in parallel), the new task gets a new session instead (it re-reads the repo, like `--new`), with a note on stderr
and in `brief_warnings` (`continue_skipped_session_busy`); `ccx resume` and `--seat` still fail (exit code 3) when their session is busy,
also when another run has just taken it and is still starting (an automatic continue marks the session it takes, for
at most 30 minutes). Every run that continues a session also holds it from before it prepares until it ends (#1216), so
of two `ccx resume`s started at the same moment the second exits 3 too; the hold ends with its ccx process however that
ends, so a crashed one keeps nobody out (a resume waits up to a second for a hold that is only a quick look; where the
lock file cannot be written or the file system cannot lock, the run goes on as before and the receipt says
`session_not_held`). `ccx resume` also exits 3 while a sub-agent its killed ccx left behind still runs in that session
(#1213). For a run already closed (the sweep's `interrupted`): when the process is matched by its number and start
time, `ccx stop <run_id>` ends that one process and the ones it started; when its start cannot be compared (not
readable, older records), ccx only names the number and how to look at it, `ccx stop` ends nothing, and after checking it is not
the sub-agent `ccx resume <run_id> --not-agent <pid>` goes on (give `--not-agent` once per number). Such a guess is not
made for a record older than 14 days. The sweep's `interrupted` note says the same. The same two kinds hold for a record
still `running` whose ccx is gone (#1233). If ccx cannot identify the surviving process, the CLI leaves the
record open and the process alone. It returns `status: stop_unknown`, `stopped: false` (exit 2) and no `resume`.
This includes an unverified live PID on records with no `host` or older than 14 days. The answer's `left_running`
gives the PID, recorded command and `ended: false`. See `why` and `hint` for how to inspect it. A
sub-agent that ended itself while processes it started still run counts as still running (#1236). Linux: those in
its process group; an unreaped leader whose start matches is ended with its group, a reaped one is only named. macOS
(experimental): the same group, read through libproc (written without a Mac to run it on; CI on main is the first place it runs).
Windows has no group to ask for, so ccx follows the parent each process names (still named after that parent has
ended), from the recorded sub-agent down through parents still running, and keeps a process only when it began after
its parent did; with the sub-agent's recorded start missing, nothing is judged. A number can be reused, so on Windows
and macOS these are only ever named, never ended: `ccx resume` exits 3 listing them (number, program, start), `ccx
stop` ends nothing and its answer's `left_running.others` lists them, and `--not-agent <sub-agent's number>` goes on
once they were looked at. A process whose own parent has ended too is not linked to the sub-agent any more, and is
not found. A run that ended without a session (cut off, or failed before it began one) is continued in a new session
that is sent the task as first given (its `brief.md`), what was asked since and the new words, and the receipt says so (`fresh_session`);
without that text `ccx resume` refuses and says how to send the task again, and once a run has been started anew that
way, resuming the old one again points to the new one (#1215). When the project has another branch checked
out than the run being continued, the receipt says which (`branch_note`); ccx switches nothing (#1217).
With `--bg`, `resume` itself exits 3, while `run --seat` still prints `started` and exits 0,
and its run record ends as `refused`.
From Claude Code to a Claude sub-agent, `--fork` can start it from a copy of your whole conversation.

## Where shared things live

Everything personal lives in **your hub** folder. `ccx init --hub <path>` sets it and stores it in
`~/.ccx/config.toml`. The default is `~/.ccx-hub`, and `CCX_HUB` overrides it. The repo holds no personal content.
When the folder that the file names is not there (a drive that is not connected, or it was moved), no AI is started and no
setting is changed: ccx says which folder it looks for. Put it back, or name another with `ccx init --hub <path> --force`.
`ccx init --hub <path>` with the same path begins an empty one there. After a move, start again what was open
(`ccx ui`, a connected program).

| What | Where | How both tools see it |
|---|---|---|
| memory snapshot "1" | `memory/MEMORY.md` | Claude: `@import` in `~/.claude/CLAUDE.md`; Codex: a managed block in `AGENTS.md` |
| memory increments "+2" | `memory/journal.jsonl` + `ccx/cursors.json` | a SessionStart hook runs `ccx mem delta --as <me>`: only the other side's new lines, once |
| skills | one copy each (`hub/skills/`) | linked into both tools (junction / symlink) |
| MCP servers | `mcp/servers.json` | `ccx sync` registers them with `claude mcp add-json` / `codex mcp add`; one whose command seems to hold a key or a password, or that is one tool's connection to ccx, it only names |
| project background | `<project>/.ccx/context.md` | every brief points to it; the sub-agent reads it itself |
| runs / ledger | `ccx/runs/`, `ccx/ledger.jsonl` | `ccx show` / `ccx stats` / `ccx report` |
| learned estimates | `ccx/routing-state.json`, `ccx/split-state.json` | shared by both agents; updated after a run that has a difficulty (`--b`, rubric flags or `--minutes`) and a definite or checked result, by `ccx verify`, and by a probable verdict. A `routing-state.json`, `cursors.json` or `context-hints.json` that is damaged is kept as `<name>.bad-<time>` and a new one is started |
| settings | `ccx/settings.toml` | `ccx config set ...` |
| work queue | `<project>/.ccx/queue/`; what counts is ccx's own copy in `<hub>/ccx/queues/` ([threat model](threat-model.md)) | `ccx q tree`; open work is shown at session start |

**Which memory for what.** A standing rule the user states ("always commit each change") belongs in the user's
shared instructions file, added only once the user agrees. A fact about a project goes into `ccx mem add --project`
(with `--source` where it came from). A note that is no longer true is replaced (`--supersedes N`), not left next
to the new one; one nobody has checked for 30 days is shown as "to check" (`ccx mem stale`, `ccx mem verify N`);
`ccx mem search` finds older ones, and a session start carries at most ~600 tokens of new lines. Each tool's own
automatic memory stays its own: ccx doesn't copy one into the other.

**Handling suggested notes.** `ccx mem suggestions` shows the first three pending notes; `--all` shows every pending
note. Accept or reject several at once: `ccx mem accept 15 16 18` / `ccx mem reject 15 16 18`. A single ID keeps its
existing output fields; several IDs return a `results` list. An unknown or already handled ID is listed as an
error; the other IDs are still processed, and the command exits nonzero. `accept --text` / `--topic` require
exactly one ID; combining either option with several IDs fails before any suggestion or note is written.
Pending suggestions older than `[memory] suggest_expire_days` (default 14 days; 0 = never expire) are marked
`expired` when suggestions are read, including at session start. Set it with
`ccx config set memory.suggest_expire_days N`; this needs no background task. Their records remain and still
prevent duplicate suggestions, but they no longer count as pending or appear in start-up hints or
`suggestions --all`. `suggestions` reports an `expired` count alongside `pending`; changing the limit does not
revive suggestions already marked expired.

**Finding and sorting notes.** `ccx mem search` ranks notes by BM25: a rare word counts more than a common one and a
note needn't contain every word (`--all-words` keeps the old filter, `--limit N`). Every note has one of five kinds —
preference, constraint, fact, pitfall, event (偏好 / 约束 / 事实 / 坑 / 事件), else other: `ccx mem add --kind`, and
an older note's kind is guessed from its topic or words when it is read (`ccx mem kinds --list`; the journal is never
rewritten). With `[memory] by_kind = true` a session start carries only new preferences and constraints, a
sub-agent's brief picks pitfalls, facts and others by BM25, and events are found by search only. It is off by default,
so starts and briefs carry what they did; whether to turn it on is decided by measurement (the confirmation
run), since the week-long H11 trial was voided on 2026-10-26. `ccx mem compact --by project`
writes one short block per project to `memory/scenes.md`; `[memory] start_scene = true` adds the current project's
block at a session start (off by default: a start's notes are already capped at ~600 tokens).

**Hooks never hold up a turn.** The session-start hook (`ccx mem delta`) and the per-turn hook (`ccx turn`) stop at
`[hooks] timeout_s` (default 2 s; `ccx config set hooks.timeout_s N`, at least 1, 0 = no limit): the hook checkpoints complete
hints between steps, skips later steps when its budget is exhausted, and exits 0. A stuck read still triggers the
hard deadline, which emits the last complete checkpoint (nothing if none exists). Both ways of running out of time log
one line to `ccx/hook-timeouts.jsonl`: the command, for which tool (`as`), seconds, the step it was in, the parts it left out
(`left_out`; such a part may have had nothing to say) and whether the hook noticed it by itself (`by_itself`). `ccx doctor`
shows their count over 7 days, and for the last one the parts left out. What a start or a turn says (memory
and project notes, board messages, finished runs, changes of the shared document, the other tools' work) is marked as seen
only once it is in the saved output, so a hook that is cut off repeats it next time instead of losing it (or
another conversation of the same tool has said it by then). What a turn cannot mark, because the file is locked or cannot be
written, waits for a later turn, so it is not said every turn. Session-start archival runs in a detached, windowless worker; overlapping workers use an OS lock and skip
busy work. Its failure does not affect hook output. The two steps at the end of a start that read the whole history
(probable verdicts for old unjudged runs, and the `ccx ability` table) run at most once every 10 minutes per hub
(#1288): their time grows with the ledger. The one visible effect: a run that has just passed the 12-hour line is
counted as waiting for you (the start's "N runs wait" line, the page) for up to 10 minutes longer than before; `ccx verify
--sweep` judges at once. Since #1689 that upkeep (with the expired `ccx now` reader files), the benchmark, catalog and new-models checks,
and the start's two counts
(runs waiting for you, projects in the catalog) run in a second small detached process with its own lock, started
as the hook begins; the hook reads what it wrote (the waiting count's cache, `ccx/start-summary.json`) and each count
says when it was taken ("counted 14:05"). So a count can be one start late. The waiting count is taken again on the
spot, as in #1520, when the ledger changed since or it is over 10 minutes old (the process counts it again after
every start, so it rarely is; since #1746, when a process counts after this start and there is an earlier count, counting it
on the spot may take 0.6 s of the 2 s, past which the start shows the last count with its time and the process
writes the next one; run for real on 2026-12-22 on a copy of a real hub, numbers in
`changes/fix-1746-waiting-share.decision.md`); the project count when the catalog changed or the summary is over 6 hours old (the
upkeep still runs in the process). While the process is still running, the next start leaves it be. It gives up
after 5 minutes; when the one an earlier start began left without writing, the hook does the upkeep itself, as
before. In those three cases one line says why, and which numbers this start counted itself. The process's
failures and files it cannot write go to `ccx/hook-errors.jsonl` as "start summary" (`ccx doctor`); a second one
that finds the lock still held after half a second just leaves.
`CCX_NO_START_SUMMARY=1` keeps all of it in the hook. `CCX_NO_AUTO_ARCHIVE=1` disables only after-run archival;
`CCX_NO_START_ARCHIVE=1` disables the session-start archive worker. Settings, command options and JSON fields
are unchanged.
These paths have offline engineering checks; live-client behavior is not verified. Reproduce the synthetic timing
check with `python scripts/benchmark_hook_report.py`; see [the results](research/hook-report-speed.md).

**The other tool stopped mid-task: the next one is told (experimental, #1201).** When Codex stops halfway through
a task in a folder (usage limit, an error, a crash, a closed window) and the person opens Claude Code in the same
folder, or the other way round, the session-start hook says so once, without the person naming ccx. It reads only the
end of the other tool's main session files for this workspace, newest first and at most 12 of them (Codex `sessions/` from the last 30 days by start
date; Claude Code `projects/<folder>/`; Antigravity's `brain/<conversation>/.system_generated/logs/transcript.jsonl`,
found through its summary index, which says which folder a conversation belongs to (#1220, written from record shapes,
not yet seen on a real stop); never a session ccx or a headless run started, told by ccx's own prompt header or the `entrypoint` Claude Code writes, not by how its first message reads, #1790; not when this tool was started by the other one). This workspace is the folder itself and, inside a repository, the top of this working tree: never the
main checkout of a worktree, another worktree, a repository further up, or the home folder. A session counts when it
began in exactly one of those folders (its recorded `cwd`), or when it was opened in a folder further up (as far as the
home folder) and its unfinished turn last worked in this workspace: the folder it stood in when it stopped, or, when
that is still the folder it was opened in or one outside it, where the files it changed are (#1790). When the new tool is opened in that
folder further up as well, the notice names the project (its folder all the way, not only the first one on the way there); conversations opened in a project below are not looked for from there. The deciding part at
most 1 s, no model, no network (one search back in a file reads at most 16 MB); when that time (or the hook's own limit) runs out first, it says so (after a stop it did find, if any) in
one line with the read-only `ccx handoff --from-transcript ... --print` commands to look, each ready to run, rather than nothing (#1741); for this tool's own earlier conversation the command adds `--skip-session <this conversation>`, so it reads that one and not the conversation just started. It speaks only when a session's last turn changed files or ran
commands (Codex reads files by running commands, so a Codex turn that read files counts) and then ended on a
usage limit or an error ("stopped mid-task": read, check `git status` / `git diff`, continue when the person says
continue), or has no finish mark at all ("crashed, closed, or still running": read only, and ask whether that session
is stopped before changing files; a full usage window is said, but without a finish mark it is never taken as
stopped). Requests after that turn which did no work of their own (the limit hit again at once) do not hide it, unless one was
answered or stopped by the person (#1790; in Codex, where a stop by the person looks like a closed window, the notice asks). Two such stops are listed in a line each and the person picks; when more were seen, or older ones not looked at, the notice says so and gives
`ccx handoff --unfinished` (read-only, marks nothing), which lists all of the last 72 hours; the rest also come at the next start. The two places go to
the newest that stopped at work here; of several that stopped within minutes of each other, the one that stood in this very folder comes first.
An older one with no finish mark, and one opened here whose commands, reads and changed files were all somewhere else (the notice then names that place; the temp folder does not count), get a place only when no other needs it. When a
newer conversation exists here, the notice says that it may have gone on with the work. An older conversation with no finish mark counts only
once quiet for 30 minutes. A turn that ended with words while a command in the background, a sub-agent or a timer it had started itself
(since the last turn that was finished or that the person stopped) was not seen to end counts as unfinished too, and for one that stopped on a limit or an error meanwhile the notice says so and asks first: if that
conversation is still open, Claude Code and Antigravity wake by themselves when it ends and go on (#1842; Codex does not, so about its
own there is no notice). For this the notice looks at the last 256 KB of the log; `ccx run --carry-on` reads all of it.
A finished turn, a turn the person stopped (Esc / Ctrl+C; Codex writes a closed window the same way, so
there the notice says it cannot tell and asks), one waiting on the
person's answer, one that only read files, and a stop older than 72 hours say nothing. The notice quotes the person's
last request there (redacted, one line, marked as data) and gives one read-only command:
`ccx handoff --from-transcript <tool> --session <id> --to <this tool> --print` (assembles goal, plan, last messages, changed files and
git state, and how to hand the work back when the person asks for that, #1828; writes nothing, never starts a model; when that session's first message only said "continue", the goal is taken from the
session it continued, #1694). The same tool's own earlier conversation counts too when a new one starts: the one starting is left out by the
id in the hook's input, so a run without one (by hand) looks only at other tools; its own unfinished turn counts
only once its file was not written for 2 minutes (it may be another window still working), and the notice says it may
be another window (#1693). So a conversation reopened within 2 minutes of a crash is not told; a later start is, once the
crashed one is quiet for 30 minutes. A stop on a usage limit or an error is offered at once. A stop is shown once to a conversation of the tool that stopped and once to one of another tool
(#1827), whichever opens first. When the first was told of this one stop alone, the second is not told if the first one's tool has handed
something over to it since (`ccx handoff`, whatever it is about), or if that first conversation has itself stopped midway:
then that one is shown, and its page leads to the one before. Only when a conversation starts
(not on `resume` / `compact`), and marked as shown only when it was shown (a start where a handoff to this tool or to
`any`, or a relay notice, covers it leaves it for the next start); a
sub-agent ccx started never sees it (a CLI started by hand inside a session is not one). This passes the person's words from one vendor's session to the other's model; switch it
off with `ccx config set hooks.takeover false` (`[relay]` is separate and unchanged). That switches off the automatic
notice only: when the person says "continue", the task-checkpoint skill still has the model run the read command. Claude Code gets it from the
plugin's hook or `ccx sync`; Codex from `ccx sync` (Codex can carry plugin hooks only after the person trusts them, so
the plugin leaves Codex's hooks to `ccx sync`); Antigravity, which cannot lead, from its own SessionStart hook once
the person turns it on (`ccx config set hooks.antigravity_start true`, then `ccx sync --apply`: ccx adds only its own
`ccx-takeover` group to `~/.gemini/config/hooks.json`; set back to `false` and synced again, or `ccx uninstall`, takes
it out; experimental, #610, not yet run by a real Antigravity). That hook shows only the notice, a handoff to
Antigravity or `any`, and one line when a handoff to another tool is unread, as `injectSteps`, and prints nothing at
all when there is nothing to take over; its input has no `source`, so a conversation id it has
seen before counts as resumed (see below). Without a hook, the task-checkpoint skill tells the model to run the
same command when the person says "continue".

**An old conversation is told too** (#1829, experimental: made-up session files only). Someone works in Claude Code, goes on in
the same folder with Codex, and writes in the old Claude Code window the next day: before it answers, that conversation is told which tool
worked here since you last wrote in it, what you asked there, the files it changed inside this workspace (six named, the rest counted; as its log says, so
an edit that failed counts too), and whether it finished, stopped midway or may still be at work, with the same read-only command for more. It is
asked to begin its answer with one line about that and to read those files again. When the other tool only ran commands and finished, it is asked to
mention it only if that matters. It works both ways between Claude Code and Codex, in a window that was never closed as in one opened again,
with or without a `.ccx/` in the project. A handoff the other tool left counts, and so does its answer to one of yours (taken over, or
blocked and why). At most six sessions of each tool are told of at once (it says when there may be more). Each session of the other tool is told once in a conversation; again, with everything not said yet, only when you were away from
that conversation for 30 minutes and the other one worked on. Nothing is said when the other tool only answered in words, or changed only files
elsewhere, nor to a sub-agent. What the tool did by itself meanwhile (a task in the background that woke it, one long turn) hides nothing. The first
time in a conversation begun before this version, ccx goes by the last thing the tool itself wrote there, by the time in the record.
The step has half a second. What it could not finish it looks at again at your next message, and if that fails as well it says so. For
Antigravity it comes from its start hook, together with a handoff written to it since; whether that hook runs when an old conversation is opened
again is not known. Its own other windows, and tools without a reader (DeepSeek), are not looked at. This too passes your words
from one vendor's session to the other's model; `hooks.takeover false` turns it off.

Two layers: the rules above live once in `ccx/takeover.py`; each tool
only says where its sessions for a folder are and where the last turn stands (a reader named by `takeover` in its
adapter, see `ccx/agents/_template.py`). Claude Code, Codex and Antigravity have readers; a tool without one is skipped, and a
new tool needs only its reader (a test registers a made-up third tool that way). The read command reads a tool whose
adapter names `sessions`, or `handoff` alone (Antigravity: its usage is not read). Antigravity's reader cannot yet
tell a turn waiting on the person's approval, or one the person cancelled, from an unfinished one, and no stop record
has been seen, so it only ever gives the read-only "may still be running, ask first" notice; on one machine's 51
logs (2026-12-22, numbers only) nothing the person started was offered. The stop marks follow real files: on 2026-12-16 the local
sessions of one machine were read without changing them (numbers only): Codex Desktop ends a usage-limit stop with
`task_complete` carrying `error.codex_error_info = "usage_limit_exceeded"` (7 such stops in 26 sessions), and Claude
Code's API-error record carries `error: "rate_limit"`. Run over that machine's main sessions of the last 14 days:
Codex 10 sessions, 1 judged stopped (its end mark was that usage-limit stop), 9 finished; Claude Code 563 sessions, 0
stopped, 1 with no finish mark (older than 72 hours, so never shown), 527 finished, the rest no work or stopped by the
person; under 6 ms a session. The notice reaching the model and the model acting on it were not tried in a real
session. A terminal opened from inside the other tool's own session (a window its shell started) counts as started
by it, so no notice.

**Another AI goes on with it as a run (experimental).** `ccx run --carry-on claude --to codex` gives Codex, as its task,
the conversation of Claude Code's that stopped midway in this folder. The task is put together by code: what you asked for
there (secrets masked; over about 24,000 characters the middle is left out and it says so), then, as information only, the
page the read-only command above makes, and your own words when you write some (as text, `--brief-file`, or without
`--bg` also `-` for stdin).
It is a run like any other (check, review, `--bg`, undo). What the check is marked with (`edited_tests` and the like), the
review and the undo count from the moment it took over: what the conversation before it had changed is not in them. Test
files and test settings that one had changed or written are named in the result (`edited_tests_before`, so no `DONE`),
count as edited tests when ccx decides on a review, and are named to a reviewer who reads the change (not with `[review]
mode = "tests"`); only those changed with an editing tool, since a command (`sed -i`) does not say which files it changed. When runs of
ccx's worked in it here, whatever changed since the first of them began and was not committed is named in
`files_before` (that run, and the files; your own edits in between are among them; all that is not committed when git
cannot tell since when): look at those yourself. A reviewer who reads the change is told their names, and with them there a passed review alone does not make it `DONE`, only a passed check does
(#1860). When that conversation could only read (a read run of ccx's,
Codex in its read-only mode, Claude Code's plan mode), the next one only reads too; else, or when it is not known, it may
change files. ccx says which before it starts, and `--mode read` or `--mode write` decides it. Rather than guess, it starts nothing and says what to give
when:
- somebody is at work in the folder: another `--carry-on` (or `ccx resume` of one), a run that may change files, or an AI
  whose ccx was ended while it goes on by itself. Only one goes on in a folder at a time: a repository's working tree (a
  worktree is one of its own), else the folder with all below it. The hold ends with the process that has it, so a crash
  keeps nobody out; where the folder cannot be locked, nothing starts. When ccx cannot tell whether a process left over
  is such an AI, it names it: look, then add `--not-agent PID`;
- it is not clear which conversation: none, several, or a newer one that may have gone on with it. The list comes with
  the answer; name it as `--carry-on claude:SESSION`, with the whole id;
- a run has gone on with it already: `ccx resume` that one, or add `--again`;
- the conversation may not have stopped: no end is written (a killed window, too), it waits for your answer, or a command, sub-agent
  or timer it started at any time was not seen to end (#1842: it may still change files, and Claude Code and Antigravity, if still
  open, go on by themselves when it ends; a server left running counts as well, and so does what ended
  without an end being written, as when the program was closed). Make sure, then add `--old-stopped`. Not seen: a sub-agent of
  Codex's, a process a command left behind, and what another conversation may yet tell this one when it is itself a sub-agent. A worker of an Antigravity swarm counts until it is killed, because any post wakes it;
- it was at work in another folder (another worktree of the same project is one): the answer names it and the command that
  goes on there;
- ccx cannot tell in which one folder it was at work. It looks at the files changed and the commands run since the last
  turn that was finished, leaving out those that only look (`cat`, `rg`, `git status` and the like). They must all have
  been in one folder, name nothing in another repository (one a tool lives in, such as `~/.nvm`, aside), and go nowhere that is gone or that only the shell knows
  (`cd $DIR`, unless the same command gave `DIR` a fixed value, once and for certain); when it did nothing at all since then, there is nothing to tell by. The answer gives the
  one or two folders most of the work seems to have been in, this one first when it is among them, each with the whole command to go on there (a short one that says what to add, when yours is long, holds a secret or quotes that bash and PowerShell read differently; in place of `--project` it names the project's autonomy level, L1 at most, or L0 where that folder has it; naming the conversation and `--cwd` says that you know it). Not seen: a program that
  changes files elsewhere without its command saying so, a folder outside any repository that is only named by its path,
  what a sub-agent did beyond its brief, other tools that write (an MCP server's), and a place written without a slash
  (`cp a.py $OUT`). So the next AI is given the last commands that may have changed something (when there were none, the last that only looked), with the folder each began in, and told to look at them and
  at the folder first, and to change nothing when the work was somewhere else;
- it does not say what the work is.

Ordinary `ccx run`s do not take the folder (several at once stay the lead's choice), and a window you open yourself is
not known to ccx: keep the old one closed, since some tools go on by themselves when the limit is reset. Outside a
repository, two that begin at the same moment in a folder and in one below it are not told apart. It does not go with
`--worktree`, `--role`, `--seat`, `--fork`, `--proposal` or `--grant`. Tried with fake CLIs, and once each on a real
Claude Code and a real Antigravity session whose process was ended on purpose; not at a real quota limit, and not yet on
a real Codex session that was cut off.

**State files are written in one step.** Each JSON file ccx keeps is written next to its place and then put in place, so a
killed process or a full disk leaves the file before or the file after, never half of one. ccx waits until it is on the disk
first, against a power cut, except for what it can work out again or does as well without (caches, notices). Where something is
allowed by such a file and it cannot be read (damaged by something else, or refused), ccx takes the strictest: a project catalog
that cannot be read makes every folder L0 until `ccx projects scan` has made it again, and a file of levels that cannot be read
makes each project L0 until it is put right; the record of a `ccx q accept` that was cut off stays, and the next accept into that branch stops and says
what to look at; a folder held for the person stays held. Other files that cannot be read (a board, a catalog guess, a cache)
count as empty. `ccx doctor` has a `state files` row that names what cannot be read (shown when there is one, always with
`--verbose`; of the runs it looks at the newest 200, and not at caches). Tried on Linux and on GitHub's Windows, not with a real
power cut.

**Swallowed hook errors are counted.** A step of `ccx turn`, `ccx mem delta` or `ccx lead --hint` that fails and is
skipped, and damaged records a hook skips, add one line to `ccx/hook-errors.jsonl` in the hub: time, hook command,
step, exception type name, count. Never the exception's words, the record or a path. `ccx doctor` then shows a
`hook errors` row for the last 7 days (`info`: the exit code does not change; `whole turn` in a step means that turn
got nothing from ccx). `ccx setup` ends with a `ccx doctor` run, so the row can show there too. The command line
decides what is a hook, so running one of them by hand records too (and counts again). To see the stderr line some
steps print, run `ccx mem delta --as claude --peek`; `ccx turn --as claude` also works but marks unread messages
read. `--peek` leaves out the four start-up upkeep steps (implicit verdicts, archive scheduling, project catalog and
benchmark refresh): to try those again run `ccx mem delta --as claude`, which marks unread notes read; they print
nothing, so look for a new line in the log. The file stops growing at 1 MB (the row says the counts are a lower bound) and starts again
once its last write is over 7 days old. Writes take a short OS lock; a line that cannot get it in 0.2 s is dropped,
and a hook cut off mid-write can lose that line and the next. Checked offline only, not in a live client.

**Which shared skills are used.** `ccx skills stats [--days N] [--json]` counts, from the Claude Code and Codex
session files, how often each shared skill (hub `skills/` plus this repo's) was loaded in each tool and when last,
and lists the ones never loaded with an estimate of the tokens their descriptions take every turn (from characters,
not a tokenizer). Read only: it suggests, it deletes nothing. A first `ccx setup` also offers, once and only on a
terminal, to look through the last 7 days of sessions with `ccx mem suggest`'s rules (no model) and asks about each
preference or pitfall it finds; only the ones you say yes to are written (`ccx mem accept`'s path).

## Two accounting bases

The ledger keeps **API-equivalent USD** (`ae_usd`, based on API list prices; `cost_usd` remains the billed
amount when known) alongside **quota units** (`quota_units`). In `hub/ccx/tiers.toml`:

```toml
[billing]
mode = "api"              # default; "subscription" puts quota units first in ccx report
quota_unit = 1.0          # units per token

[billing.vendors.anthropic]
quota_unit = 1.0
models = { opus = 2.0 }   # exact model name; replaces the base weight

[billing.providers.codex]
quota_unit = 0.5
```

The default is one unit per fresh input, cache-write, cache-read or output token, counted once each. The 1-hour
cache-write subset and reasoning-output subset are not counted twice. This is a neutral proxy because subscription
limits have no stable published token conversion; units are neither remaining quota nor a subscription bill.
Weights must be finite, non-negative numbers. Precedence is provider model, provider base, vendor model, vendor
base, then `billing.quota_unit`. Vendor names are `anthropic`, `openai`, `google`, etc.; provider names are the
agent names (such as `claude` or `codex`, or a custom `[providers.NAME]`). Model keys match the recorded model
exactly, including aliases; `opus` does not also match `claude-opus-5-5`.

Each new run records units per attempt's provider/model and their total, regardless of display mode. Existing
dollar fields keep their names and meaning. Older ledger rows without units are read as the unweighted token
total (zero when no tokens are known), without rewriting the file or applying today's weights. Stored units,
including zero, stay unchanged when weights change. Legacy cross-provider rows lack per-provider token counts;
their inferred units belong to the provider that finished the run.

`ccx report` keeps its existing dollar presentation in `api` mode. In `subscription` mode its main totals, daily
chart and tables put quota units first with AE$ alongside. Summary JSON includes both bases in totals, streams
and runs, plus `quota_days_series` and `billing.mode`; `ccx stats --summary` includes the new totals and stream
fields. UI JSON adds units and mode for the frontend to consume; the UI layout is unchanged. This changes
accounting and presentation only, not routing, USD budget caps or measured-savings calculations.

Switch with `ccx config set billing.mode subscription` (or `api`); other values are rejected. Plain `ccx stats`
keeps its existing columns in API mode. Subscription mode adds `quota_units` first, then `api_equivalent_usd`
and the existing billed `cost_usd`. `ccx stats --summary` includes both bases in `spend`, with the selected one
first, and reports `billing.mode`. `ccx lead --breakdown` similarly orders its per-part estimates: quota units
per 100 turns first in subscription mode, API-equivalent USD first in API mode. Its advice follows the same
choice; the original dollar fields and API-mode advice are retained.

**Compressed Codex sessions (#904, experimental).** Codex compresses old session files to `rollout-*.jsonl.zst`.
Four commands read them into their numbers, when the machine can decode zstd (Python 3.14+, or a Node with zlib zstd,
22.15+: `CCX_NODE`, else `node` on PATH, else the Electron that ships with dsh): `ccx report`, `ccx stats --summary`, the `ccx lead` list (no `--hint`,
`--breakdown`, `--cache` or `--suggest`) and `ccx trial report` (the lead's usage of delegated runs). So a 30- or
90-day window can show more tokens and AE$ than before.

- A file is decoded once. What it says about usage (numbers, session ids, model names, times; no session text, no
  absolute path) is kept in `<hub>/ccx/codex-zst-usage/`. The first read of many files is slow and says so on stderr; the
  folder can be deleted at any time.
- `ccx report` and `ccx stats --summary` also work out the latest trial, which reads back to the start of its earliest
  delegated run, so the first read can go further back than `--days`. The 15-minute limit is per decoding call: in all
  usually at most about twice that, in some cases more.
- Off switch (experimental): `CCX_ZSTD_DECODER=none` ([advanced](advanced.md)). Without a decoder, or with the switch
  set, these commands read what they read before. A Node too old for zstd counts as no decoder; each of these commands
  still starts it once to find that out. Files an earlier, working decoder read are still counted from the cache then,
  so this is not quite the same as `CCX_ZSTD_DECODER=none`, which reads no cache.
- A file that could not be read in full (damaged, cut off, over a limit, out of time, no decoder) is counted in
  `codex_compressed_unread`; what was read of a cut-off one is used. `ccx trial report` also lists a delegated run whose
  lead session was not read in full under `unmeasured` (that file is counted in `codex_compressed_unread` too).
- A plain session file whose usage is in a form this ccx does not know (a newer Codex that renamed a field, #1564) is
  counted in `codex_format_unread` by the same reports: what could be read is used, and the rest is said to be missing,
  not counted as 0. A run with such usage is of unknown cost. When only a sub-agent of the run's own cannot be read, the
  attempt keeps the known part, marked `usage_partial`, and the caps count that part; `subagents_unread` in the run's
  record, and a line on stderr while it runs, say that no spending cap counts such a session.
- A line of a Claude session file that is damaged, nested too deep or in a form this ccx does not know costs the turn it
  tells of, not the file or all of Claude's usage (#1026). `ccx report`, `ccx stats --summary`, `ccx lead` and `ccx trial report`
  count the files with such a line about usage in the time asked for as `claude_format_unread`; `ccx trial report` lists a run
  led by such a conversation under `unmeasured`, and `ccx ab done` and a relay write Claude's part of its usage down as unknown.
  `ccx lead --breakdown`, `--suggest` and `--cache` leave such lines out and say how many (`unreadable_lines`). A last line without its end is not counted: it may be in the middle of being written.
  Neither is one cut off before it says that it is an answer. A damaged usage line in a Codex file is not said yet: a
  running total after it makes up for it, and when it was the last one its usage is missing.

These outputs say how many compressed files they did not read in full (`codex_compressed_unread`):

- `ccx report` (also a line on the dashboard), `ccx stats --summary`, `ccx lead`: files changed inside the report's
  time window. The count is of files: it leaves out the ccx runs the ledger knows. Without a decoder it may include
  sessions a run spawned itself, whose usage is already counted with that run.
- `ccx trial report`: files changed since the start of each delegated run, up to now (a file in several runs' windows is counted
  once), only for runs led by Codex (a Claude-led run reads no Codex files). The field and a line in `--markdown` appear only when the count is above 0.
- `ccx send --to codex --list`: files changed in the last 48 hours, headless `codex_exec` runs included.
- `ccx handoff --from-transcript codex` and `ccx fresh` (also a line in the handoff, or in the "no session file
  found" error): only files newer than the session that was picked (all of them when none is picked; with `--session`,
  only the ones named after it). With a decoder they can now pick a compressed session (#904): the one named after
  `--session`, else the newest of up to 20 compressed files newer than the newest plain one, whose first line says this
  folder. The decoder cannot stop after the first line, so each is decoded whole: at most 10 s a file, and all the
  decoding of one handoff (picking and reading) within 30 s; each file is decoded once per handoff, kept in memory only
  and dropped when the handoff is done (a failed read is never kept). Files not looked at, or that cannot be read, are
  counted. A line that is damaged or in a form this ccx does not know is left out, in Claude's files too, and the handoff says
  how many there were (`ccx peek` does the same, but not for a last line that is still being written, #1026). The handoff is written from what could be read and says so in a "Not read in full" section near its top,
  next to a line saying the file is zstd-compressed (the one-page cut does not reach them). When the file was found
  but nothing of it could be read, the error names the file, why (time ran out, damaged, too large) and what to do
  (decompress a copy elsewhere); the exit code is the same as before. The notes suggested after a handoff are skipped
  for a compressed file. The session-start hook and the other callers of the session search do not decode.

**Archived Codex sessions (#961).** Codex moves an archived conversation to `<CODEX_HOME>/archived_sessions/`. The
commands above (and the quota reading, `ccx setup`'s scan, request counts by session id) now look there as well as in
`sessions/`, through one finder (`usage.codex_rollouts`): one file per session name, `sessions/` before
`archived_sessions/`; of a plain and a compressed copy, the one changed last (the plain one when their times are within
2 s; when the plain one's time cannot be read, the compressed one, read or counted as not read). Sessions of ccx's own runs are still left out by the ledger. Numbers that
can grow because of this: `ccx report`, `ccx stats --summary`, the `ccx lead` list and `ccx trial report` (lead and
built-in sub-agent tokens, AE$, quota readings over a window that holds archived sessions). `ccx stats --summary` and the
`ccx lead` list add `codex_unread_note`, a sentence saying that the Codex numbers are low by the files not read.
The session-start hook and `ccx send --to codex --list` still look in `sessions/` only.

Everything else that reads Codex session files does not decode and still skips compressed ones silently, for example
hooks (`ccx turn`, `ccx mem delta`, `ccx lead --hint`), `ccx route --lead`, `ccx ab done` (the lead's usage), relay
accounting, `ccx verify` of a built-in sub-agent's work, `ccx lead --breakdown` / `--cache` / `--suggest`,
`ccx mem suggest`, `ccx skills stats`, the quota readings, finding a Codex session for `ccx say`, `ccx setup`'s look
at recent sessions, usage recovery for a run that died, and `ccx ui`. Plain `ccx stats` reads ccx's own ledger and is
not affected.

### Where a run's cost figure comes from (#759)

Two numbers are kept per attempt and they are not the same thing:

- `ae_usd` is **ccx's own estimate** from its price table (`skills/task-routing/data/priors.toml`): fresh input,
  cache writes (5-minute 1.25x, 1-hour 2x of the input price), cache reads and output tokens times the model's price.
  The `cost=~$...` in the `recap` line, `--max-usd`, `ccx report` and `ccx stats` all use it, so every vendor is
  measured on one yardstick.
- `cost_usd` is **what the CLI reports itself** (Claude's `total_cost_usd` in the final `result` event; the last
  `result` of a stream is the one read). Codex and DeepSeek print no dollar figure, so theirs is empty and only the
  estimate exists. A run through a provider keeps it empty too, since the CLI would price it with its own vendor's
  table. When a Claude session is resumed it is the attempt's own part, not the session's running total (below).

**A resumed Claude session (#817).** After `--resume` (a retry or escalation inside a run, `ccx resume`, an automatic
continue, `--seat`, a `ccx task` queue step) the CLI's `modelUsage` and `total_cost_usd` are the **whole session's**
running totals, so counting each attempt's numbers as its own added the session's earlier part again on every link
(three links with running output 1,145 / 1,823 / 2,594 were booked as 5,562; a real chain showed 2.1 to 2.5 times the
CLI's last total). Before the attempt starts, ccx now reads the session's last `cost-state` line from its transcript
(`<CLAUDE_CONFIG_DIR>/projects/<folder>/<session>.jsonl`, found by the working folder, else by session id in any project
folder) and, when the attempt ends, subtracts it from the CLI's totals: `usage`, `cost_usd` and so `ae_usd`, `--max-usd`,
the receipt, the ledger, `ccx stats` / `ccx report` and routing learning see only this attempt. The numbers stay exactly
as the CLI reported them (the running total, as before this change) whenever the earlier total is not certain:

- the session file or its `cost-state` line is not found, cannot be read (including a Windows path too long to open),
  is cut or broken, or has a different shape (`cost-state` is Claude Code's own bookkeeping, not a documented
  interface; it matched the CLI's result in 8 of 8 attempts of three chains on Claude Code 2.1.309 and 2.1.316);
- any token count or the cost in the CLI's report is **smaller** than the earlier total (not one session's running
  count): nothing is clamped to zero, the whole difference is dropped;
- the CLI's report has no `modelUsage` (then its `usage` can be one round alone, and subtracting a session total from
  that gives too little), or the reported total is smaller than the earlier total plus the report's own last request
  (field by field);
- the run is a `--fork` (the copied session's counting is not known), or the CLI answers with another session id.

Only `--fork` is left out. Every other path that resumes a Claude session subtracts in the same way, because it
resumes the same session file: the fix round, merge fix, the `discuss` second round, and a session whose built-in
sub-agents ran (their use is in `modelUsage` and in `cost-state` alike). Those paths have **not been checked on a real
run**; the mechanism is the same and the guards above apply to them. Not verified either: a session id that has a
file in two project folders (the one under the working folder is taken first), Windows paths too long to open (the
numbers stay as reported), and any Claude Code version other than 2.1.309 and 2.1.316. A session that another process
(e.g. an interactive `claude --resume`) resumes at the same time is not handled: the total is read once, just before
the CLI starts, so spend written in between is counted for this attempt. Ledger rows written before this change are
not rewritten: a resumed attempt in an old row still shows the running total. When the earlier total could not be read,
the number is the session's running total, and there is no marker saying so.

The caps and the ledger use the estimate because it exists for every vendor and for runs the CLI never finished (a
killed run has no `result` event), and because routing and `--max-usd` need one yardstick across vendors. The CLI figure
is the vendor's own count and is kept as `cost_usd`. When the CLI reported one and it shows differently from the
estimate, the `recap` appends it after the estimate, e.g. `cost=~$0.10 (cli $0.52)`; when they show the same, or the CLI
reported none, nothing is appended. (After a fix round the chain total has no matching CLI sum, so nothing is appended.)

Why they once differed five-fold (#759): Claude Haiku 5.5 is priced per request by prompt length; a request whose
prompt (fresh + cache writes + cache reads) is over 100,000 tokens pays 5x on every line (input $0.50, 5-minute write
$0.625, 1-hour write $1.00, read $0.05, output $2.50 per MTok; pricing page checked 2026-12-01). A `--mcp` run that
loads hundreds of MCP tool definitions writes a prompt of about 490k tokens in one request: the flat rate gave
490,000 x $0.20 = $0.098, the long tier gives 490,000 x $1.00 = $0.49 (the CLI said about $0.52). The exact token mix
of that run is not known; whenever every request is over 100k tokens the long tier is exactly 5x the flat price, whatever
the mix. The estimate now
prices each request of the run's own conversation by its own prompt length (`learn.price_usd(requests=)`;
`[prices.haiku] long_prompt_tokens / long_prompt_mult`). Sub-agent requests inside a run are not itemised and stay at
the flat rate, so the estimate can still be low for a run with long-prompt helpers; the note above shows it.

Where the per-request numbers are read from (#811). The stream-json stdout gives each assistant message's input
fields correctly but its `output_tokens` is a placeholder written when the message starts (three Haiku streams: 264 /
309 / 364 output in the stream against 65,852 / 54,227 / 66,769 in `modelUsage`), so a long request's output surcharge
was almost entirely missed and the estimate came out low (about 17% on the first of them; about 23% median over the
Haiku runs that had a request over 100k, an estimate that assumes the output is spread evenly over the requests). The
transcript's rows hold the final numbers (906 sessions, 59,338 messages: a message id never has two different outputs;
78 of 78 single-attempt runs matched `modelUsage` exactly), so right after an attempt ends, ccx reads that attempt's
requests from the session transcript, only the rows stamped at or after the attempt's start (`reqstats.attempt_lines`,
the same window as #813, so a resumed session's earlier requests do not count), and prices the long ones with their
real output. The transcript's requests are merged by message id with the stream's: a message in both is taken from the
transcript, one only in the stream (the transcript's last row was not written yet) is kept as the stream has it, so
no request, and no input surcharge, drops out and the estimate is never lower than before this change. This happens
before `sessions.archive=after_run` moves the file. One check guards it: the window's
main-conversation requests must not add up to more than the attempt's own totals (`modelUsage`, or its growth over the
earlier total, #817), on every field; if they do, the two sides do not count the same thing and the stream's requests
are used instead, exactly as before this change. With the check held, the surcharge cannot exceed 4x the flat price of
the attempt's totals, so the estimate stays between the flat price and "every request long". Only Haiku 5.5 attempts
with a request over 100k can change, and only upward. Unchanged: no transcript to read (an `ephemeral` run such as
`ccx ask`, an independent review or the quota probe, `--no-session-persistence`; a file that is missing, unreadable or
has nothing in the window; a Windows path too long for plain `open` is now opened through `usage._scan_path`), runs
through a provider, Codex and DeepSeek, other Claude models, and Haiku requests under 100k. Still limited: a built-in
sub-agent's requests are not itemised (they live in other files and are priced at the flat rate; a run whose Haiku
requests are all a sub-agent's, like the three streams above, is not changed by this, #814), an attempt stopped
(`over_budget`, a timeout, `ccx stop`, out of quota on the way) or gone mid-run has its totals read back from the transcript and its own sub-agents' files only,
never from the stream's placeholders (#1734). With no transcript (an ephemeral run, a review, `ccx ask`) its cost is unknown, not 0: the
attempt keeps what its stream surely shows (input and cache counts; output 0) as a known lower bound, marked
`usage_partial`; Codex with no session file has none (one whose own sub-agent's usage cannot be read is marked the
same, #1564). Spending caps (`--max-usd`, the queue's budget) count that lower bound and never stop a run because a
cost is unknown; the receipt's `max_usd_unpriced` says the cap holds for the known part only. A failure the CLI itself explained
(an API 400 at once) spent nothing, as before (#818, #1214; ledger rows count such attempts in `ae_unknown`; `ccx stats` shows `cost_unknown_runs`, runs of the whole ledger with some cost
unknown, and `--summary` `runs_cost_unknown`, the same count within `--days`). An attempt whose usage could not be read
(a CLI's new release names a field in a way ccx does not know, a killed attempt without a transcript) is never shown as 0 tokens or
$0 (#1564): the receipt's `tokens` are `null` (or the known part) with `usage_unread` beside them and `recap` says `cost=unknown` or `cost=~$0.0026 + unknown`; `ccx stats` leaves it
out of the averages and counts it in `usage_unread_runs`; `ccx report` makes up no saving and `ccx trial` no comparison from a run of unknown cost; the page says "usage not read". A process killed
hard may not have flushed the transcript's last rows (that message is then missing from the count), the Claude Code versions checked are 2.1.308 to 2.1.316, and the
real output of a long Haiku request was never checked against a retained transcript (none was kept).

Which paths price by request (#794): a finished run's attempts (including one stopped inside a live ccx process), a run
closed after its ccx process died (closed by `stats`/sweep or `ccx stop`; usage read back from the session transcript),
and the lead and built-in sub-agent events in `ccx report`/`stats` (each event is one request). The `[subagents] max_usd` spend
watch prices each built-in helper request by its own prompt length too (#814: a Haiku helper request over 100k tokens is
counted at the long tier, so it is cut off at the right time) and counts only the helper requests stamped at or after
the attempt's start (#819: a resumed session's earlier attempts no longer count; a row with no usable timestamp is
kept, as in #813; a message logged on several lines counts once, with its last line's output). The watch runs with
the default $2 cap when `max_usd` is unset, so this applies there too. So do `ccx verify --builtin --agent-id`, the
self-run rows of `ccx ab done`, `ccx trial`, `ccx lead` (every form of it), the helpers' cost on the
token page, the "do it yourself" estimate of `ccx route`, and "one model rung down" in `ccx report`. Still at the flat
rate, because no per-request usage is at hand: what `ccx discuss` expects a turn to cost (`discuss.py`), the plan's cost
estimate per rung (`plan.py`), and the saving in `report.py` (a sub-agent's work at the lead's price). The quota probe
is one small request far below 100k tokens, so it needs no tier. None of these changes a pass/fail verdict, only dollar figures; a ledger row written before #794 is not
rewritten. Since #813 the dead-run close counts only the killed attempt: it reads the session transcript's rows stamped at or
after that attempt's start (`current.t0`, `time.time()` seconds on this machine), so a run that continued an earlier
session no longer counts that session's earlier requests (a row with no readable timestamp is kept; no transcript or
nothing in the window gives no usage). Still limited: a process killed hard may not have flushed the
transcript's last rows, which cannot be checked; an `ephemeral` run has no transcript; and `sessions.archive=after_run`
moves the transcript away once a run is final, so only a close right after the kill finds it.
The evaluation's lead cost (`LeadCost` in `scripts/eval/p4_long_session.py`, #791) is the CLI's own `total_cost_usd`,
not `price_usd`, so it already includes the tier and is not affected; a part of the start-up in `ccx lead --breakdown`
is priced as a part of the first request, by the length of all of it.
Other models and vendors have no such tier in the table and are priced exactly as before.

`--mcp` loads the machine's MCP tool definitions into every request (the run in #759 loaded about 351 of them).
On a machine with many MCP servers one request can become several hundred thousand tokens long and raise the cost of
every run a lot; clear `tools_write`, use `--new`, or use a narrower MCP config when that matters.

### Handover timings (#392)

So the cost of handing work over can be measured, run.json and the ledger also keep a few times. Wall-clock moments
are UTC ISO 8601; durations come from a monotonic clock, so a clock change does not move them. Each attempt records
`started_at` (the CLI process started), `first_event_at` (its first stdout line arrived) and `startup_seconds` (the
gap; `null` when no line came). That first line is usually the CLI's own start event (Claude's `system` init, Codex's
`thread.started`), so `startup_seconds` is process start-up and does not include the first model request's latency;
a non-JSON warning line printed first counts as the first event too. Every check on an attempt records `check_started_at` and `check_seconds`, passed ones
too (before, only a failed check kept `check_seconds`). A recorded review gets `started_at`, `ended_at`, `seconds`
and `background` (it ran beside the check). The ledger row sums them as `startup_seconds` and `check_seconds`, lists
each check in `check_timing` and copies `review_timing`. `scripts/eval/handover_overhead.py` uses these for the
startup and check/review wall time; rows written before have none and stay `Unknown`. Receipts (the one line and the
whole result) are unchanged, and no default changes.

### A read-only run after which files are different

A read-only run (`--mode read`) is held to that by its CLI's own settings, and not every CLI's are a guarantee. So ccx
also looks itself (#1228): before the CLI starts and once it ended, it compares size and time of the files git knows of
(tracked, or untracked and not ignored) and the commit HEAD is at. When something is different, the receipt's last line
says `N files were written or removed (…) while this read-only run worked: by it, or by someone else here`, and
`changed_meanwhile` in the receipt and in `run.json` names up to eight of them. It is a notice only: ccx cannot tell who
did it, since you or another session may be at work in the same folder, so it puts nothing back and `ok` stays as it is.
The repository's own git settings and hooks (`.git/config` without its branch entries, `config.worktree`,
`info/attributes`, `info/exclude`, `hooks/`) are among them. A changed hook, or a setting that makes git start a program, is no longer a notice only: the run ends and
git waits for a person, as after a write run (`.git/config` under "Safety"); an ordinary setting, `info/attributes` and
`info/exclude` stay a notice. When the run ended that way, only the files known at its start are looked at again: the line
then says that new ones and HEAD were not looked at (`known_only`). A file saved again
with the same content counts as written; one only added to the index, committed or newly ignored does not. What ccx's own
check writes comes later and is not counted. Not seen: files `.gitignore` leaves out, a submodule's or another inner
repository's files, `.ccx/`, a change or a moved-in file that keeps size and time, hooks in a `core.hooksPath` folder git ignores, anything outside the repository, a folder that is no git
repository, and the reviews ccx starts itself. When git does not answer within 20 seconds, nothing is said.

### Who can independently review a change after a handover? (#1475)

Normal reviews, confirmations and test reviews exclude every vendor that contributed to the patch. Each attempt
records its configured `vendor` in `run.json`, so changing a provider alias later leaves earlier attempts intact.
If a resumed run or an automatic fix cannot identify all those vendors, a read-only review can still run with
`independent: false`. A test review returns `unknown` without starting a reviewer.
If an older run record is missing or incomplete, saved writer summaries still exclude known vendors from the
independent candidates. If an interrupted attempt has conflicting vendor records, ccx retains both. If the agent
name is missing, ccx still excludes the recorded vendor. In both cases the history is incomplete.
If a writer's vendor reviews a change with incomplete history, the receipt and merge preview give both reasons.
A read-only verdict counts as independent only if ccx can identify who gave the accepted answer.
When another agent answers, the review's `by` field names the returning agent and `requested_by` keeps the
original `agent:model:effort` request in `run.json` and the full result. Missing details for a different agent
are `unknown`. A confirmation that replaces the verdict also replaces `by`. Test reviews keep each call's
identity, model and effort in `reviewer_calls`. A failed attempt cannot establish who returned a successful answer.
If a test has both an unknown author and a known contributor from the implementation vendor, ccx reports both reasons.
Before running generated tests, ccx checks the returning reviewer and every vendor that contributed to the tests.
A missing launch time does not erase an author when the attempt shows usage or other evidence of execution.
If ccx cannot establish that the test authors are independent of the implementation, the review stops with `unknown`.

A vendor can review if the handover shows it left no changes. Not so in a review's fix round: whoever gave the answer
that stood counts as a writer, also when it only argued against the review and left the files alone. When the tree
verifiably matches the review base, later resumes and fixes stop tracing writers there. The diff and undo still use the
original base. Of an
existing untracked file at most a hash is recorded, so this handover check does not clear its possible writer.
Git can hide edits to files marked `assume-unchanged` or `skip-worktree`. While either flag is present in the
reviewed tree, the handover cannot establish that a writer left no changes. The same applies when staged content
differs from both HEAD and the file on disk. For example, a staged new file deleted from disk (`AD`) can still
be restored by the next writer. A matching file snapshot alone cannot clear a writer if HEAD moved or the starting
commit is missing from the snapshot. On resume, even a complete snapshot cannot show whether an older handover
checked file contents. For an attempt that started, ccx honors `contributed: false` only with a recorded
`contribution_check`. A comparison of the full tree before and after the attempt covers that attempt alone.
Clearing earlier runs also requires a complete base and a matching `writer_base_reset_check` on the reset.
A failed launch still counts as no work.

Git can report a same-size edit as clean when the modification time is restored. Before clearing a writer at a
cross-vendor handover, ccx checks the files on disk against the proposed baseline or handover snapshot using
a fresh temporary index. This also applies to direct local submodules. If Git cannot verify the contents or
times out, ccx keeps the possible writer. A single-vendor run skips these extra checks.

The parent repository can look clean while a submodule contains ignored files. At handover ccx checks each direct
local submodule at its tracked path, even if `core.worktree` points elsewhere. It keeps possible writers if a
submodule has hidden edits or ignored files, is uninitialized, uses a link or an unrecognized Git directory, or
contains another submodule. Each visibility check shares a 10-second budget across its Git commands.
Each Git command comparing the base has a 10-second timeout. Building a full tree and rechecking its contents
each have their own 10-second budget. Submodule checks share the visibility check's budget.
A handover can therefore take longer than 10 seconds. Writer attribution was checked with fake CLIs.

## Tiers (`config/tiers.toml`, override in `hub/ccx/tiers.toml`)

Fixed tiers are the fallback. With rubric flags, task-routing picks by success probability and cost per success,
and calibrates itself from real outcomes.

`[routing] require_ready = true` (default) demotes explicitly logged-out or missing CLIs before the existing
quota/cost ordering; `false` disables readiness ordering. Rubric picks, keyword-only runs
and role `other` use this preference. Explicit `--to X` stays on X and refreshes only X.
`quota_routing.why` names explicit negative evidence, e.g. `codex: installed, not logged in`. With no login
file and no fresh doctor result, readiness `state: "unknown"` means Unknown, not logged out:
`no login file found; keychain or env login possible`. Unknown keeps its original priority, including role `other`.
Ordinary routing retains its existing last-resort fallback when every login result is negative, saying
`no login evidence for X, trying anyway`; quota pressure still applies.
For role `other`, if every eligible review vendor has an explicit negative doctor result, use the existing
same-vendor, different-model fallback. Its `why` says `reviewer vendor claude: no login evidence → same-vendor other model`
(with the corresponding vendor). A role's model from the old vendor (e.g. `other:haiku:auto` falling back to Codex)
is replaced by a model from the fallback vendor's tier table, with the actual model and tier explained in `why`.
Explicit CLI/model choices remain explicit.
Route's added readiness rows expose only `state` (`ready`, `unknown`, `not_logged_in`, `broken`) and `why`, without
cache timestamps, file paths or probe metadata. Existing quota fields and decisions retain main's live
projections and expiry checks; unchanged evidence does not imply identical quota values at different times.
Readiness checks only file existence: `CODEX_HOME/auth.json`, `CLAUDE_CONFIG_DIR/.credentials.json`,
and `~/.gemini/oauth_creds.json` (experimental adapter). DSH checks whether `DEEPSEEK_API_KEY` is set,
as its adapter has no known login-status command or credential-file signal.
Fresh boolean login results from `ccx doctor` also count, including OS keychain logins; credential contents are
never read and routing sends no login request. Snapshots live in `<hub>/ccx/agent-readiness.json`;
only doctor's results are reused for `quota.auto_refresh_min` (no reuse when 0/false), tied to the canonical
tool home. File-existence checks run on every call; a file modified after the doctor result invalidates even a
negative cache immediately. For a tool without a login file (Antigravity) a "logged out" counts 5 minutes at most, then
the login is Unknown again. Doctor timeouts/launch errors are Unknown and never cached as logged out. File presence does
not prove that a token remains valid. Configured providers retain their environment-key and budget gates.

| Tier | Work | Codex | Claude Code | Gemini CLI (experimental) |
|---|---|---|---|---|
| T0 | two or three steps | don't delegate | don't delegate | don't delegate |
| T1 | mechanical | gpt-6-luna · low | haiku · low (no MCP loaded) | flash-lite |
| T2 | routine development | gpt-6.1-sol · medium | sonnet · medium | flash |
| T3 | hard | gpt-6.1-sol · high | opus · high | pro |
| T4 | critical / research | gpt-6-astra · xhigh | opus · max | pro |

Gemini uses the CLI's aliases, so new model releases need no config change. Gemini CLI has no effort flag.

**A new model without a new ccx (experimental).** `ccx models` shows which model each tool runs per tier.
`ccx models use gpt-7-sol --for gpt-6.1-sol` runs the new one wherever a table that starts a model names the old one:
the tiers above (your own tiers.toml included), the routing table a pick by difficulty uses, `[review] by` and `also`,
and the models of a provider. `ccx models back` takes the last change back, and again the one before it; `--agent
codex` limits it to one tool. The choice lives in `<hub>/ccx/models.json`, apart from the program; without that file nothing changes.
- The new model starts from the ability guess of the one it replaces, with nothing learned yet. What was learned about
  the old one is kept and counts again after `back`.
- Its price comes from ccx's table; if that does not have it, from your own prices (`[providers.<name>] prices` for a
  provider such as `deepseek`, `[pay_per_token.dsh] prices` for `dsh`; the others have none), then from the published
  list task-routing already keeps (models.dev), looked up again each time that list is refreshed. Until one of them
  has it, the cost of its runs shows as unknown, and only two places estimate with the old model's price: the pick, and
  the cap on what a sub-agent's own sub-agents spend. A tool paid per token refuses to run it, and a pick by difficulty
  stays on its old model. A full Claude name (`claude-opus-5-5`) is priced as its alias until then, as before.
- While the new model cannot be used (Codex's own list does not have it, or the account was refused it), a pick by
  difficulty and a swap go back to the old one (not `dsh`, which has no rungs of its own: there you see its own error).
- Whether it does worse than the old one is read from your judged runs: the pieces not right the first time since the
  change, next to the old model's in the 90 days before it, each kind of work and effort with its like. `ccx verify`
  looks once at every tenth judged piece, needs 20 of the old model, waits for work from the last 12 hours that nobody
  judged yet, and warns when equally good models would differ that much less than one time in 20 (`model_note`; again
  only when a larger share went wrong). Finished work older than those 12 hours is first given the same "probably right"
  verdicts a session start gives (other runs of the project too). `ccx models` shows the last look and how to go back;
  ccx never does that by itself. All work of the new model counts, also what the tables gave it before the change.
  Computed for one kind of work, not measured: by chance alone, up to about 1 in 10 equally good models is called worse
  within 200 pieces (40 old pieces; about 3 in 20 with several hundred); one that fails 30 % instead of 10 % is caught
  within 60 pieces in about 6 of 10 cases (20 old pieces) to 8 of 10 (40).
- A model you name yourself (`--model`, a role) runs as named. Where you set `security.allowed_models`, only a model on
  that list can be put in use, and only you add one to it. An AI that ccx started cannot run `ccx models use` or `ccx models back`; when the AI you lead with
  does, the next session's start tells you.
- Not followed: `[lead]` and `[lead_by_task]` (what your own conversation runs on) and task-split's time estimates per
  model (`ccx plan size --rung` does not know a new one); `[review] tests_model` and the stages of your presets, where
  you named a model yourself.
- `opus`, `sonnet` and `haiku` always mean Claude Code's newest. `ccx models use claude-opus-5-5 --for opus` stays on
  one version.

**Finding new models (experimental).** `ccx models --check` asks the tools' own programs which models your account has:
Codex (`codex app-server`, model/list) and Antigravity 1.6.1 or newer (`agy models`). No model is asked. `ccx models` then
shows under each tool a model that was not in an earlier list, or only hidden there, as "to try" for 30 days, and the
other ones ccx does not use. Nothing found is ever used by itself: you try it with `--model`, or on five fixed small
tasks next to the old one ([bench/try_model.py](../bench/README.md#is-a-new-model-worth-using-experimental)), and put it in use with
`ccx models use`.
- `ccx config set routing.find_models on` does the check once a day at session start, in the background (the session does
  not wait), and the next session start says once that there is a new one (not with
  `lead.slim_context`: look at `ccx models` there). Off as shipped.
- The first list is the starting point: what is in it is not called new. A tool you are not known to be logged in to is
  not asked. Claude Code and Gemini CLI have no such list; `opus`, `sonnet`, `haiku` and `pro`, `flash` follow the
  newest by themselves.
- `ccx agents --now --refresh` reads the lists too, once a day. A list counts for up to 8 days: a tool with none of its
  configured models in it, and none that has worked here, is `unknown` in `ccx agents --now` and a later choice to take over.
- The lists are kept in `<hub>/ccx/agents-asked.jsonl`. Codex's answer was built from its published source and tested
  with a fake, not on a real account yet.

DeepSeek Harness (`--to dsh`): deepseek-flash at low / high / max for T1-T3, deepseek-v4-pro · max for T4.

**Pay-per-token agents** (the providers in `[providers.*]`, `dsh` and modules billed `per_token`) spend real money, so each has a `daily_usd` cap
(default $1, also for a provider you added without one; from 0 to 10000: with anything else nothing starts
with that agent, or for `paid_daily_usd` with any that is billed per token; ccx and `ccx doctor` say which setting it is). Every `[providers.*]` entry counts as billed per token, one that
uses a sign-in or a server of your own too: its models need a price (`prices."<model>"`; 0 for a free server), and
`daily_usd` can say more. Agents that use the same key are one account: `deepseek`, `deepseek-codex` and `dsh` cost at most one
`daily_usd` together (with different ones, each stops at its own). ccx tells by the name of the key's variable and the
address it goes to, never by the key; `account = "a name"` in the agent's table says otherwise, and `ccx agents` shows
`daily_usd_shared_with`. A run takes its part before it starts, so that several at once stay within the cap: what its own
`--max-usd` asks for, else at most half of what is left that day. A quarter of each cap (`daily_usd` and `paid_daily_usd`) is
kept for the request a run is in when the rest is used up, whose cost is known only afterwards: with 2 USD, runs stop and none
begins at 1.50. A request that costs more than that quarter by itself, or several runs in their last request at once, can still
go over. `ccx ask` and other one-off questions to such an agent keep their session file, which is where ccx reads what they use;
`sessions.archive` treats it like any other. While the record of a run that was at work today cannot be read (locked or damaged),
all of the day's money counts as taken and nothing billed per token begins (a damaged one: until midnight); the message names the run.
A cap that an MCP connection or `ccx q run --max-usd` without `--retry` puts on every job is not its own. A run
is stopped after the request that uses the part up, with its changes kept; `ccx resume` takes a new part. What it did not
use is free again when it ends, or when its ccx process is gone. When an attempt's cost cannot be told, or its agent worked
on after ccx was gone or `ccx stop --abandon`, its whole part counts until midnight (a module: its `unknown_run_usd`).
Not held while it works, so that one attempt can pass the cap: an agent that reports its usage only at its end
(Gemini CLI, a module without `usage_log`; ccx says so when it starts), one whose session file is not found, cannot be opened or records
usage in a form ccx does not know, and one that works on after its ccx is gone. What it reports at its end counts for the next run;
when it reports nothing, or its ccx is gone, its whole part counts, and what it spent above that is not known and not counted. Not counted at all: what is
spent with that key outside ccx, or by a ccx with another hub (on another computer, say).
`[run] paid_daily_usd` (0 = none) is one amount a day for all of them together, whatever their keys; each account's own cap holds beside it.
Subscriptions do not count here: `[run] max_usd` caps each job at what its tokens would cost at API prices, which is not what you pay.
A provider whose key isn't in your environment takes part in nothing (`ccx agents` shows `ready`). A
model without a known price is refused, since its spend couldn't be counted against the cap. They are never picked as
a quota fallback or as a reviewer on their own; automatic routing leaves them out
as shipped, and with `ccx config set routing.auto_paid true` takes only DeepSeek through Claude Code (it has calibration
and prices); the others need `--provider` / `--to` until they are calibrated.

`[run] max_usd` takes a plain number, 0 for no limit. With anything else (`"$5"`, `"5 USD"`, `[]`, `true`, `false`, an empty text, a
negative number) no job starts, and `ccx doctor` and `ccx config get run.max_usd` say so. Only a new `ccx run` or `ccx way --preset`
with a `--max-usd` of its own still does; a queue and a job that goes on wait until the setting is right. The same holds where
a file's `[run]` is no table, as long as no later file names a `max_usd`. `[run] max_tokens` is read the same way by what uses it (`ccx run`, `ccx resume`).
An AI that puts another amount in the place of one that cannot be read asks you first, as for a higher cap.

If the shared daily cap is invalid, `ccx config get run.paid_daily_usd` reports the error. `ccx config list` keeps
the other settings visible and adds `error` to the affected entries. `ccx agents --now` marks affected tools
unavailable. If `[run]` is malformed in `settings.toml`, repair the table there with the intended daily cap first.
`ccx config set` leaves the file untouched when you try to change a run setting. If only `tiers.toml` has a malformed
`[run]`, repair it there or explicitly set `run.paid_daily_usd`. Changing another run setting does not lift the restriction.
Restoring paid work requires the same approval as raising a cap. `ccx setup --restore` refuses while the total here is invalid.

**Antigravity CLI (`agy`, experimental).** Sub-agent only, but it can [give work out with ccx when you say so](install.md#give-work-out-from-antigravity). Tested with stand-ins, and run on Linux with the real `agy`
1.6.2 against a stand-in for the model. With an account, on Windows, it did read-only reviews on its own flags (#613) and
a few small write tasks, given to it or taken over; nothing over ACP has been run with an account. It can also be driven over ACP, off
as shipped ([what that is, how it differs, how to switch it on](acp.md)). Install and sign in to `agy` yourself, then
`ccx run "task" --to antigravity`: it runs on the account's own model; `--model <slug>` (from `agy models`) picks one, and
`antigravity = { model = "<slug>", effort = "default" }` rows under `[tiers.T1]` .. `[tiers.T4]` in your
own tiers.toml set one for good. Without such rows ccx does not pick it on its own (`ccx way`, `ccx discuss`, the `other` role, `ccx
selftest`); with a T1 row alone it may be asked to review, `ccx selftest` runs it, and it takes over T1 jobs (below). A row at a tier also lets it take over a job of that tier or below, write jobs included, when the agent that had it stops without a result or runs out of quota ([between whom](#quota-awareness)); to keep it to reviews, leave it out of `defaults.crash_fallback` and `quota.routing` on (`ccx config set defaults.crash_fallback false` stops every takeover after a sudden stop). Naming an agent task-routing has no price rows for (this one, and `dsh`, whose models are rated under another name) together with a difficulty (`--b`, the rubric flags or `--minutes`) runs it on the tier that difficulty maps to in the `[cold_start]` bands (read whether or not `routing.cold_start` is on; provisional bounds, see below), with the model `[tiers]` gives it there; `route.unrated` says so. When it has none for that tier, the nearest tier that has a model is used; `security.allowed_models` still limits the model (a tier whose model it leaves out is skipped; none left: refused, exit code 3). ccx looks for the program `agy` only, never an `antigravity` command (which may be the
IDE's launcher). A read run passes `--mode plan --sandbox` (plan is not a
read-only guarantee; ccx says so when files were written while a read run worked, see [below](#a-read-only-run-after-which-files-are-different)). In that mode `agy` refuses every
command, `git status` included, and on its own flags stops with an empty answer (seen on 1.6.1), so ccx tells it to read with its file
tools only: give a task that needs a command to another agent. Those tools open files; since 1.2.7 `agy` has by default
none that searches text or lists a folder, so name the files in a read task, and for now leave reviews of
changes to large files to Claude: `--reviewer claude:sonnet:medium` on the write run, `--to claude` for a review that is a read task of its own. A write run passes `--mode auto`: `accept-edits` would deny every command, tests included, and
`--dangerously-skip-permissions` approves everything. `auto` needs the CLI's terminal sandbox and a personal account,
and it also edits other git repositories outside the task's folder; set
`[permissions.antigravity] write = ["--mode", "accept-edits"]` to keep edits inside it. ccx looks only at the
task's folder, so it neither shows, reviews nor undoes a change made elsewhere. If a write run changes nothing,
read `stderr.<n>.log` in its run folder: a warning that `auto` was not available lands there. A tool call that is not approved
is denied, never approved by ccx, so give write tasks a `--check`. An API-key setup (`GEMINI_API_KEY`) needs that
name in `security.env_pass`. A `ccx` command that Antigravity's own agent types counts as an AI's, as one of Claude Code or
Codex does, and the record of a job it gives out names `antigravity` (seen with `agy` 1.6.7 on Linux and a stand-in for
the model; not yet on Windows, nor in the desktop app or the IDE). Another tool started from a command of Antigravity's is
taken for Antigravity too, unless `CCX_LEAD` names it (`CCX_LEAD=claude`).

## Experimental, measured, not recommended

These options remain available for reproduction, but are not recommended for routine use: the measured
candidates did not clear their gates, or the published evidence is insufficient (Unknown). Defaults are unchanged;
all experimental behaviors below remain opt-in. These are historical results, not a test of today's main.
Costs are API-equivalent unless the source says otherwise; dates, pins and limitations are in each source.
Pass/Fail labels apply only to items with preregistered gates; recommendations without a gate are not labelled Fail.

| Option / experiment | What was tested | Verdict, numbers and source |
|---|---|---|
| `ccx way --risk visible` (plan → build → accept); instead: `ccx run --review on` | Against one cheap model, 7 clearly specified medium tasks × 2 rounds, 2026-10-25, ccx 0.4.0 | **Not recommended** (no preregistered gate): right 14/14 vs 12/14, not significant; median spend 38.7× ($0.0916 vs $0.0024). In a separate experiment in the same report (not a head-to-head on the same runs), a cheap model plus the other vendor's cheapest review was as often right at about 7% of what `ccx way` cost. [Report](research/2026-10-25-seven-cores-r2.md) |
| B3: `[subagent] codex_memories = false` | Codex memories off vs daily setup, 2026-10-31 | **Unknown**: 29 valid pairs, right 29/29 on each side; one snapshot-mismatched pair excluded. Total prompt ratio 1.082; no reliable saving. [Report](research/2026-10-31-b3-lean-switches.md) · [preregistered plan](research/2026-10-30-b3-lean-switches-plan.md) |
| B3: `[subagent] clean = true` | Clean sub-agent vs daily setup, 2026-10-31 | **Fail**: 30 pairs, right 27/30 vs baseline 30/30; 3 lost pairs, at most 2 allowed. Total prompt ratio 1.100. [Report](research/2026-10-31-b3-lean-switches.md) · [preregistered plan](research/2026-10-30-b3-lean-switches-plan.md) |
| B3: `[subagent] codex_lean_tools = true` | Fewer Codex tools vs daily setup, 2026-10-31 | **Fail** under the registered rule: 30 pairs, right 29/30 vs 30/30; post-hoc reading undecided (30 of 50 registered pairs clean). Total prompt ratio 0.882; no reliable saving. [Report](research/2026-10-31-b3-lean-switches.md) · [preregistered plan](research/2026-10-30-b3-lean-switches-plan.md) |
| Focused fix-round re-review: `[review] fix_rereview = "focus"` | Full vs focused replay, 40 pairs, 2026-10-28 | **Fail** (replay gate not met): paired median saving 2.4 s, below the 10 s bar; rescues retained 9/10. Focus missed 24/33 recorded must-fix issues, full replay 21/33; one replay each, not distinguishable from noise. [Decision and method: 2026-10-28 row](DECISIONS.md) |
| Lead model selection: `ccx2@auto` / `--lead-model auto`; `lead.model_by_task = true` | Per-task lead selection vs fixed models, r6a | **Unknown**: n=10 per arm, one round, all three right 9/10; total cost ccx2 $1.0126, ccx2@auto-medium $1.499, ccx2nc $0.9122. Auto cost about 48% more than ccx2, median wall 187.2 s. [Raw summary and paired comparisons](../bench/results/r5-dev-summary.json); the [data notes](../bench/README.md) draw no published conclusion for r6a, and no preregistered gate was located. The [2026-10-28 decision row](DECISIONS.md) and [CHANGELOG](../CHANGELOG.md) warn that difficulty from reference-change size is an oracle upper bound; only tasks with pre-estimated minutes count for enabling it. Distinct from normal `ccx route` selection. |
| Warm lanes: `ccx batch --lanes N` / `[lanes] default` | 2/3 lanes vs ten parallel runs and one combined run, 2026-10-25 | **Default adoption not recommended** (report recommendation, no preregistered gate): 2 rounds per arm, all 10/10 right. Sub-agent cost about 40% below ten fresh runs, but 4–5× one combined run; wall 82–101 s vs parallel 28–43 s. Descriptive, one task type; not a formal preregistered Pass/Fail gate. [Report](research/2026-10-25-warm-lanes.md) |
| Task-derived test review: `review.mode = "tests"` | Preregistered R2 (final round), replay of 29 pg3b receipts (15 wrong, 14 correct), pin `b7f9463`; figures here come from the post-hoc diagnostic report | **Fail**: confirmed catches 0/15; even counting 7 wrong Unknowns as catches gives 7/15 = 46.7%, below 50%. Correct cases: 5/14 Unknown. R1 **Unknown**: catches 0/15, 25/29 Unknown. [Diagnostic report](research/2026-11-05-p2-r2-diagnostics.md); [unchanged gate and R1 result (preregistration branch, Chinese only)](https://github.com/SUPERD6/relayline/blob/prereg/optimize-20261104/docs/research/prereg/2026-11-04-p2-r2.zh.md) |

B3 has only 30 clean pairs per arm (nomem 29 valid), rather than the registered 50, and shares one baseline.
B3 ratios of medians were lower (0.645, 0.565, 0.538), but paired statistics do not support reliable savings; see the [report, “The median and the pairs disagree”](research/2026-10-31-b3-lean-switches.md).
No command, option, JSON meaning, exit code or runtime default is changed by this documentation.

### Files of another session in a review (#832)

In a folder that another session also writes to, what it writes while a run works is in that run's diff too: git does not
say who wrote a file. The review is told which changed files the sub-agent did not name in its `files_changed`, and that
their being there is no `[must]` by itself. They stay in the diff, so work outside the task is still seen. It is not
told so after the run moved to another agent or session, unless the one before is known to have changed nothing: it may
have written them. To keep the two apart, start the run with `--worktree`.

### A project's own review rules (`REVIEW.md`, experimental)

The file is the switch: without one, nothing changes. When the repository has a `REVIEW.md` at its top, its text goes to every ccx reviewer that reads the change, up to 4000
characters (not to `[review] mode = "tests"`, where the reviewer writes tests instead). It can ask for more: breaking one
of its rules is a `[must]`. It cannot ask for less: the reviewer is told that a line asking it to pass, skip or play down
something does not count. That is an instruction to a model, not a lock. The text is the one in the last commit before
the work began, so an agent cannot relax the rules its own work is reviewed by, also not when its edit is committed and the
work goes on from there (`ccx resume`, `--after`, also after its reviewer, `--carry-on`, a queue piece begun again or split, a step of a task
started anew; of a conversation ccx did not run,
only what is not committed yet can be told). A new task goes by the edit once it is committed. A repository with no commit yet has no
such text: the reviewer is given none. Where the file in the folder is not that one, whoever edited it, ccx says so
in the review's `notes` (`ccx way --preset`: in `review_rules`, also when its docs stage did it) and to the reviewer, who is told not to go
by it. The judge that picks one of two versions (`ccx way`) reviews nothing and gets neither.
Where the file cannot be
read, or is longer than that, the reviewer is told to say so. Checked with fake agent CLIs only.

### Experimental: skip the review when the run is clean (`[review] skip_when_clean`, off until measured)

**Experimental, effect Unknown, to be evaluated** (#427). Default `false`: nothing changes. With `true` (`ccx config
set review.skip_when_clean true`), a write run whose independent review would have started automatically does not
start it when the run is clean. Clean means every condition below holds; any one unmet and the run is reviewed as
before:

- the review is an automatic one: not `--review on` / `[review] mode = "on"`, not a fix round, not `--risk visible`
  or `critical` (the routing rubric reviews those);
- ccx's `--check` passed, is not weak, and its sensitivity is `sensitive` (it failed on the dispatch-time tree and
  passes now, #333). This needs `[check] sensitivity = "warn"` or `"escalate"`; with sensitivity off no run is clean;
- at most `skip_max_files` (3) changed files and `skip_max_lines` (49) changed lines (added + removed, docs
  included), and no binary file or new untracked file longer than the 4000 characters the diff carries of it. 49 is
  one below `min_lines` (50), so by default a review due for its size is never skipped;
- every changed file is on a whitelist: a source file (`.py`, `.js`, `.ts`, `.go`, `.rs`, `.java`, `.cs`, `.c`,
  `.cpp` ... as in `CODE_SUFFIXES`) changed in place or added, or a test file only when it is new. Not on it: any
  deleted or renamed file (judged with `--no-renames`, so a rename's old name counts as deleted), any other file
  (`.json`, `.toml`, `.ini`, `.cfg`, `.yaml`, `.lock`, `.snap`, `Makefile`, `package.json` ...), `conftest.py`,
  `noxfile.py`, `setup.py`, anything under `testdata/` or `__snapshots__/`, and a changed pre-existing test file
  (also under a `*.Tests/` directory). No pre-existing test edited (`edited_tests` empty) and no line added to one
  (a skip / xfail marker is only added lines);
- the check basis is not only the sub-agent's own tests (not judged when `[escalate] on_self_checked = "off"`);
- the sub-agent raised no `open_questions`, reported the files it changed and they match the diff (a run that
  reported no files is not clean either), and did not commit: in a `--worktree` run as `commit_state` sees it,
  elsewhere HEAD differs from the run's snapshot.

A skipped review is recorded as `review.verdict = "skipped"` with `review.skipped` (why it is clean) and
`review.reason` (the review it replaced); the one-line receipt keeps `verdict` and `skipped`, and the recap says
`review=skipped`; `ccx ui` shows it in a neutral colour as "skipped (clean)" with the reason. run.json also keeps
`review_skip.unmet` (empty when skipped) for later evaluation; a skipped review has no `review_timing`, and its
ledger row says `review_skipped: true`, so it is told apart from a run that needed no review. With the switch on and
sensitivity on, an automatic review that could be skipped waits for the check instead of running beside it
(`--review on`, a fix round, `--risk visible` / `critical` and `[review] mode = "on"` keep it beside the check).
The saving and any missed problems have not been measured.

What it cannot judge: inline tests inside source files (Rust `#[cfg(test)]` with an added `#[ignore]`, doctests)
look like ordinary source changes, and the conditions do not stop an adversarial source or new-test change (a new
test file that monkeypatches at its top level, say). That is why the effect is Unknown and the switch is off by
default.

### Experimental: lean sub-agent switches (`[subagent]`, off until measured)

Three switches in `config/tiers.toml` (override in `hub/ccx/tiers.toml`) change what a delegated sub-agent loads at
its start. Each ships at today's behaviour and stays there until a before / after measurement shows the right-rate does
not drop ([plan and arms](research/2026-10-30-b3-lean-switches-plan.md)). There is no per-run flag. Every run records
the switches it ran with in run.json (`subagent_switches`); a ledger row names the ones away from the default.

**Measured 2026-10-31: all three keep their defaults and stay experimental**
([report](research/2026-10-31-b3-lean-switches.md)). `codex_memories = false` Unknown; `clean = true` Fail (3
hold-out pairs lost); `codex_lean_tools = true` Fail under the registered rule (right 29 vs 30), undecided in a
post-hoc reading. No switch showed a reliable token saving in the paired comparison.

| Key (default) | When changed | Risk |
|---|---|---|
| `codex_memories = true` | `false`: every Codex rung gets only the three memory settings the evaluation's clean room uses (`features.memories`, `memories.use_memories`, `memories.generate_memories` = false); never `--ignore-user-config`, which would also drop provider and sandbox settings | low: the hold-out run hc1 ran with memories off |
| `clean = false` | `true`: Codex / dsh get an empty HOME of their own per run (`hub/ccx/agent-home/<run>`, emptied at the start, others removed after a day). That removes only `~/.agents/skills`: CODEX_HOME stays, so `~/.codex/AGENTS.md`, `~/.codex/skills` and memories still load; DSH_HOME, the git config and toolchain homes that exist (`~/.rustup`, `~/.cargo`, `~/.local`) stay pinned to the person's own, but other tools a test command runs see the empty HOME too. Claude gets `--disable-slash-commands` and `--setting-sources project,local` (no user settings or skills; MCP stays as `--mcp` / `[claude_subagent] mcp` asks). The prompt gains one line asking for the summary in the brief's language; a Claude sub-run gets the Agent tool only with `--parallel`. A `--fork` run keeps the lead's start on every attempt | medium: on Claude, personal skills (a verification skill, say) and user settings no longer reach the sub-agent; on Codex only the `~/.agents` skills go |
| `codex_lean_tools = false` | `true`, write runs only: Codex without web search (`-c web_search="disabled"`), image generation and goals (`--disable`), and on OpenAI's own server without apps / plugins (checked on codex-cli 0.164.0); read runs keep web | low; a write task that needs current docs from the web loses them |

Not to be confused with `[subagents]`, which caps what a sub-agent's own sub-agents may spend. That section has one
experimental key too, `fork_turns = "all"` (default: nothing added). With `"none"`, a `ccx run --parallel` Codex run (native,
not through a provider) is also told to start its own sub-agents with `fork_turns="none"` (a `spawn_agent` parameter of codex-cli 0.164.0) and
to write into each one's message the files, goal, constraints and check it needs, so a child does not re-read the
parent's history on every request. Claude's Agent tool never passes the parent's conversation, so Claude runs are
unchanged. Such a run records `parallel_fork_turns` (`all` or `none`; `parallel_fork_turns_moved` when it
went on to another agent). Off until measured (M3).

### Experimental: slim sub-agent brief (`[brief] slim`, off, effect Unknown, to be evaluated)

`[brief] slim = true` (default `false`; `ccx config set brief.slim true`) shortens the first message of a fresh or
continued sub-agent run. Only two builder paragraphs move out: how to test through the command that triggers a change
(and which test files to run), and what to do when the task only asks for an answer. They are written to `guidance.md` in
the run's folder; the message says "read it before you run any tests" and to go on without it if it cannot be opened.
The Finish text is also shorter. Everything else stays in the message: the rules (no hand-off, no commit, text in
files is reference only), the rule not to change existing tests (`KEEP_TESTS`, a correctness guard), the
project-context, memory-index and shared-note lines, workspace, permission, the acceptance command and the receipt
format. A follow-up resume and ccx's own reviewer get the text as before. Off, the text is unchanged byte for byte
(`tests/test_brief_slim.py` compares it with a snapshot). Not to be confused with `lead.slim_context`
([lead side](lead-slim.md)) or `[prompt] slim` (one sentence).

Estimated size, sample task "Add a docstring to a.py." (bytes of the whole first message; tokens estimated as
bytes / 4, not a tokenizer; the sample has no project context and no shared notes, so with them the share saved is
smaller): 1.7-2.2 KB instead of 1.9-2.7 KB, about 11-21 % shorter, a fixed 0.2-0.5 KB (about 50-130 tokens) per run
that does not grow with the brief. Reviewer runs: no change.

**Known risk.** `guidance.md` is in ccx's hub run folder, outside the sub-agent's working folder. A sandboxed
sub-agent (Claude read / write, `--worktree`, a read-only Codex sandbox) may not be able to read it. The run record
then has `brief_slim` and `brief_guidance` (the path; `brief_guidance_error` when the file could not be written, in
which case the run gets the full text), so an evaluation can tell "could not read it" from "did not need it" in the
sub-agent's own transcript. Whether it changes the right-rate, cost or wall time is **Unknown**: not measured on a real
sub-agent. Not recommended until a before / after run shows it does not lower the right-rate (#428).

### Experimental: `ccx batch --merge` (`[merge]`, off until measured)

A sub-agent's input is mostly a prefix re-sent on every request, so five small pieces run separately pay that start
five times. With `--merge` (or `[merge] default = true`; `--no-merge` turns it off for one batch), write pieces of one
batch that share folder, agent, model rung or tier, worktree and namecheck setting, carry an estimate of at most
`piece_minutes` (5; a piece without `minutes` is never merged) and declare no common path (`paths`, a list; in a batch
plan `files` stays the routing estimate) run as one run of up to `max_pieces` (5) pieces and `total_minutes` (15).
That run never escalates and starts no sub-agents of its own. Afterwards each piece is judged on its own: by its
`check` when it has one (whatever the run's overall status), else by its own `[id] done|partial|failed` line in the
summary; a piece with neither is `unconfirmed` (not done, not redone: look at the diff). A piece whose check
passed but ran no test (`--collect-only`, say), does not show that one ran, or reports one that failed ([when a check counts](check-counts.md)), is
`unverified`: not done unless a review passed the whole diff, and not redone; what
its own line calls failed or partial stays that and is redone. (A piece that found no other to be merged with runs and is told of like any run.) Pieces not done get one
follow-up in the same session; a piece whose check still fails, or that still reports failed or partial, becomes a
run of its own on the usual ladder. If the run stopped for a reason a retry would meet again (quota, login, `ccx
stop`, timeout, the machine, budget), nothing more starts: those pieces are `not_run`, for `ccx resume` of the run
that stopped. If the review (after its fix round) or ccx turns the merged diff down as a whole (`review_issues`,
`review_failed`, `no_changes`, `check_broken`), no piece counts as done, whatever its own check said. After a follow-up
or a spun-off run, checks that had passed are run again and the last result counts. `results`
keeps one entry per piece (with `merged_run`, `merged_with`, `piece_state`), and `ccx undo <run> --piece <id>` puts
back only the paths that piece declared (no verdict; only for a merged run in the project folder; separate worktree
runs keep their own undo snapshots). Follow-up and spun-off runs carry `merge_of` in run.json and the
ledger, and a `merge` ledger event lists every piece's outcome. Costs: reviews judge the whole diff (the 50-line
trigger counts every piece; a follow-up and a spun-off run may be reviewed again), wall time is longer, and the exit
code is 2 when any merged piece is not done (a piece run alone keeps `ccx run`'s exit code). An explicit `--merge`
wins over `[lanes] default` and an explicit `--lanes` over `[merge] default`; both on the command line is an error.

### Experimental: cold-start table (`routing.cold_start`, off until measured)

Off by default (`routing.cold_start = false`); with it off, every pick is byte for byte what it was before (locked
by `tests/test_cold_start.py`). Switch it on with `ccx config set routing.cold_start on`. It acts only on
task-routing's pick (a run given the rubric, `--minutes` or `--b`) and only when task-routing has no learned outcome
yet of this kind of work for any candidate vendor, so its pick would rest on priors alone. Then the first rung's tier comes from the
`[cold_start]` table in `config/tiers.toml` (override in `hub/ccx/tiers.toml`): one row per kind of work (`code`,
`read`, `research`, `write`; a kind with no row uses `default`), difficulty b at most the bound gives that tier, above
every bound T4. The table names tiers, never a vendor: the vendor is still task-routing's pick, and its model and
effort for that tier come from `[tiers]`. Escalation then climbs only the same vendor's next tiers (from T4 there is
none), not the cross-vendor rungs task-routing's own ladder may hold. The shipped bounds are provisional, not measured. The same bands are read, with the switch off, for one other purpose: the tier of a named agent task-routing has no price rows for (#1235, see Antigravity CLI).

"No history" is per kind of work and candidate vendor (#437): each learned outcome now also records its kind
(`kind_counts` {kind: {rung: n}} in the routing state, and `kind` on the outcome; only added, the skill's `counts`
are unchanged). A candidate vendor with only `code` runs is still cold for `read` work; once a `read` outcome is
recorded, `read` work gets task-routing's pick again. Runs the state holds with no recorded kind (a state file written
before #437, or a run recorded without one, such as task-routing's own `record` command) count as history for every kind, so an old
state file is never taken for "cold" and behaves as before. The kind is `--kind` when given, else `read` for a
read-only run and `code` for the rest; a run whose pick was fixed with `--tier`, `--model` or `--provider` records
its kind from the run's mode the same way (its `--kind` is not kept). If the kind of work were unknown, the check
would fall back to per vendor (any recorded run counts); that branch is defensive only, the kind is always known
today. The candidates are those left after quota and readiness filtering.
Recording the kind happens whether the table is on or off; it changes no pick.
Old history can be put under its kind once (#440): `ccx doctor --backfill-kinds` reads the run records
(`runs/*/run.json`, never changed) of runs that were learned from, and adds their ability-counting attempts to
`kind_counts` under the run's `route.kind`, else the kind of its mode (`read` / `code`). A run with neither (a missing mode stays unknown here, unlike
`record_outcomes`, which takes `code`), or an attempt without agent/model/effort, stays "no recorded kind". Runs
learned once kinds were recorded are skipped, as they are in `kind_counts` already, so nothing counts twice: a run record
with `kind_noted: true` (written when the run was learned from) is skipped; without that mark, when the state holds any
`kind_counts`, a run is skipped if it was learned (start + attempt time, or verdict time) within an hour before, or after,
`kind_since` / the time #437 was committed (whichever is earlier), or if it has no usable start time `ts`. The #437
commit time is not when you installed it, so runs between the two stay "no recorded kind" (conservative). An old run
that a later `ccx verify` or probable verdict learned again carries `kind_noted` from then on, so the backfill skips it
whole: it stays unknown, never counted twice. Run
records are read before the state lock is taken. It never adds more per rung than the skill's `counts`
holds, and it does not spread what it cannot place, nor drop it. It runs once (`kind_backfill` in the state marks it;
repeating prints "already done" and changes nothing) under the same lock as recording, and only adds. It is an explicit
option, not done on first read, so a state file is never rewritten by a command that looked read-only.

A choice the person fixed is left alone: `--to`, `--model`, `--tier`, `--provider`, `--effort` together with
`--model` or `--provider` (alone it is ignored, see the note `ccx run` prints), or a role (any role, even one set to
`auto:auto:auto`). The table changes none of it, and `rung_why.user_fixed` says so (`user-fixed / 用户固定: --to
codex; automatic selection keeps them as given`). For `ccx run` that line appears whenever something was fixed, with
the table on or off; for `ccx batch` and queue runs only while the table is on (it comes from the table's note). When the table is on,
the run's and the dry run's `route.cold_start` says whether it applied and why (`applied`, `why`, and when applied
`kind`, `b`, `tier`, `from`: task-routing's rung; `by_kind` and the `why` text name the kind the history was judged
by, e.g. `judged by kind read: no learned outcome of kind read for codex, claude (2 of other kinds)`), and `rung_why.model` / `rung_why.effort` name the table. The dry
run's first rung and the real run's are the same.

## Quota awareness

Before a large task, run `ccx quota --refresh`. Claude's windows come from `rate_limit_event` /
`rate_limit_info.unifiedWindows` in stream-json (kept in `<hub>/ccx/quota.jsonl`); Codex's come from
`token_count.rate_limits` in its latest session files. They are the CLI's reported subscription windows,
not a billing API or a promise that the next request will succeed. Missing readings stay Unknown; a window
that reset since its reading has `used: null` and `projected_at_reset: null`. `freshness` is the reading's age in minutes, not the age of
the refresh attempt. `projected_at_reset` (also `projected`) extrapolates the recent pace only after six hours
of history; before then it equals current use.

`sources` says, per agent, how the read went. `state`: `ok`; `partial` (some files could not be read, the readings
from the others are used); `empty` (read, but no usable reading); `unreadable` (nothing could be read). `bad_lines`
counts the quota records of the wrong shape that were skipped, so `empty` with `bad_lines` above 0 means there were
records but none was usable; for Codex only the parts of the files that are read count. The quota line of
`ccx doctor` then says `quota could not be read` or adds `(partial read)`.

Refresh sends one history-free, tool-free `claude -p` request on your T1 Claude model (haiku by default) at low
effort, with a $0.005 CLI budget; Codex reads disk for free, and when its readings are missing, stale or already
reset sends one read-only `codex exec` on your T1 Codex model (gpt-6-luna by default) at low effort
from an empty temporary directory. The Codex probe has no spend cap, so a costlier T1 model makes it cost more.
Probes target less than $0.005 each; the real startup cost and this bound
are **not yet measured**. Claude's reported `cost_usd`, token usage and the API-equivalent estimate `ae_usd`
are recorded only in `<hub>/ccx/quota-refresh.jsonl` and the latest-attempt state
`<hub>/ccx/quota-refresh.json`; unavailable cost stays
null. Codex's estimate is not a charge to a subscription. A failed probe preserves the old reading, records
its error and is cooled down for the refresh interval. Re-reading an old Codex file does not make it fresh.
Flags were checked with Claude Code 2.1.316 and codex-cli 0.164.0 `--help`; model requests were tested only
with fake CLIs. Probes strip inherited API credentials and endpoint overrides and use the CLI's own login.

Defaults in `<hub>/ccx/tiers.toml` (or the user config):

```toml
[quota]
auto_refresh_min = 60  # 0 or false disables automatic refresh; --refresh still works
probe_timeout = 15    # seconds per probe
avoid_above = 0.8     # a share, 0 to 1
routing = "on"        # "off" disables the new quota ordering
```

These keys also support `ccx config set/get`, for example `ccx config set quota.routing off`.
Without `--to`, runs and routes consider both Claude and Codex for refresh, in that order, even if the chosen
model/tier uses only one vendor. Explicit `--to X` or a role constrained to X refreshes only X; role `other`
considers the builder and its other-vendor candidates. Login ordering does not narrow the refresh scope.
`other` is a role assignment, not a `--to` value. Before a probe, stderr says
`refreshing codex quota…` (or the corresponding CLI); failure prints a warning and keeps the old reading.
Each probe uses `quota.probe_timeout` (default 15 seconds) and kills its process tree on timeout, including
Windows npm/cmd shim descendants; the default 60-minute retry cooldown remains, so a second automatic command
does not probe either vendor again during that interval. A named keyword route keeps its original per-vendor
output fields while narrowing probes.
`ccx route` and `ccx run` refresh a subscription automatically only when it has an existing reading and its
latest reading is older than `auto_refresh_min`. A subscription with no readings is never probed automatically;
use `ccx quota --refresh` to initialize it. Per-agent `freshness` is the latest reading's age; each window
also keeps its own age. The existing
`probe_claude = false` and `CCX_NO_QUOTA_PROBE=1` opt-outs still disable automatic probes. An automatic pick
puts a vendor last if **any** window is over 80% used or projected over 100% at reset; its `quota_routing`
and `quota_note` name the reason and alternative. When every candidate is tight, the advice is to do it
yourself or wait for the earliest known usable reset (Unknown if unavailable). Explicit targets/models stay
as requested; `--quota` readings override disk values. This ordering does not remove the existing quota
shadow pricing in the cost model.
Quota pressure does not opt into Gemini or dsh; dsh still requires an explicit `--to dsh`. Only the existing
Claude/Codex candidates, and with `routing.auto_paid = true` the eligible configured providers, can be picked automatically. Keyword routing
keeps its original candidates; `quota.routing = "off"` restores the original selection behaviour.

#### Paid use past the plan

Some subscriptions do not stop when the plan is used up: Claude's extra usage, Codex's credits and Antigravity's AI
credits go on for real money, without an error. So a tool whose switch is on, or not known, gets no new work once a window of
the quota its model uses is over `quota.avoid_above` (0.8: less than a fifth left). `--to auto`, a take-over and a review go to
another tool; a run, `discuss` turn, `relay` or `send` that names the tool starts nothing and says why (a piece of a batch or the
queue is left out, the others run). `--force` and `quota.routing = "off"` do not open this. With the switch off, the tool is used as
before, to the end. A tool without any quota reading is not stopped: nothing says that little is left. Your yes is for work you start:
what goes on by itself after a limit or a restart ([go-on.md](go-on.md)) waits for the reset instead.

| tool | where ccx reads it (never a key or a login file) |
|---|---|
| Claude Code | `overageStatus` and `overageDisabledReason` in the `rate_limit_event` of its own runs. One value was seen on a real run, the others are from the Agent SDK's types (0.3.353) |
| Codex | `credits` in the quota snapshot of its session files and of `codex app-server` (types of codex-cli 0.180.0). Codex uses credits by itself, so having some counts as on |
| Antigravity | `useG1Credits` in `~/.gemini/antigravity-cli/settings.json`; no such key = off, the CLI's default; no such file = not known. The desktop app has a switch of its own. Its quota is asked for (`agy usage`, no model) before it gets work |

What ccx cannot read counts as on until you looked. `ccx setup` names those tools and where to look, and `ccx agents --now`
shows the state of each. Then say it, all tools in one command:

```bash
ccx config set quota.paid_overflow "claude=off;codex=2026-12-31"
```

`off` / `on`: you looked at the switch. The stricter one holds: `on` before what ccx read, a reading that says on before `off`. `ok`: it may go on for real money, always.
A day: until the end of that day; the refusal prints this form with the day of the reset. Only you agree to it: typed by an AI that ccx
started, the command waits for you instead ([threat model](threat-model.md)). A run under way is not cut off at the line: when it ends over it, the receipt's
`paid_overflow` says so, and with the quota used up also that it may have cost real money. Every further attempt of a run is looked at again when its turn comes, of the same tool too:
one that would go on for money is passed over (`passed_over` in the receipt) or, with nobody after it, the run ends there. Tested with fake CLIs only.

A quota-classified stop records `quota_stop` evidence and goes on with another eligible vendor,
unless `--no-fallback` was set. Naming an agent (`--to`, or `to` in the MCP job tools) says who starts, not that nobody else may go
on: a lead gives `--no-fallback` (`only_to`) only when the person said "only this one", or "only this model, or wait" (then `--no-escalate` too). `--no-escalate` alone
is for "X only with this model". After a failure, ccx will not step up to a stronger model or raise the effort.
Another agent may still take over. Whoever goes on with the job keeps to `--no-escalate`, `--no-subagents` or `--subagents N`, and `--context off`: `ccx resume`,
`ccx run --after` and `ccx task resume` alike. As with the caps, what was named last holds for the whole job, whichever of its runs
you go on from. `ccx resume --auto-escalate`, `--subagents auto` and `--context auto` lift them; `ccx run --after`
takes `--subagents N` and `--context on`. Neither limit stops the swap of a model the account lacks;
`security.allowed_models` says which may be used at all. `quota_fallback` in both full and compact receipts names both vendors and the known reset time.
When nobody goes on, `quota_no_switch` (in the record, the receipt and `not_moved` of the MCP job tools) says why, each
other agent with its own reason. The rules:

- **Each vendor has one turn.** When the next one is out of quota too, stops midway or finds its model at capacity, the one after
  it goes on, until one does the job or all have had their turn; nobody gets it twice, the review's fix round included. It stays
  one job with one cap (`--max-usd`): a move gives no new one. The first line says who had it and why each stopped:
  `reassigned claude (out of quota)→codex (out of quota)→antigravity` (`went_through` in the receipt, `moved` of the MCP job
  tools). When all are out, `quota_no_switch` gives how each ended and the earliest reset among those that had the job. Without a cap a job may
  in the worst case be tried by every tool you have set up. Tried with fake CLIs only. With `run.go_on = true` (off as shipped) a job that waited
  for a limit to come back goes on by itself, and each vendor may then have one more turn ([go-on](go-on.md)); so may it when you type `ccx resume`.
- **One that is logged out is passed over.** Its turn is over and the next one is asked, as after a quota stop, the first one of
  the job included. Only you can log in, so the receipt says for whom: `needs_login`, also in the first line (`codex looks logged
  out: log in once with ...`), also when another agent did the job. A program of the one that stopped that still runs keeps the job
  where it is, and so does a stop where only its log has a word about logins: `hint` then says that ccx was not sure. An agent that was still
  at work when its time was up (`defaults.timeout_sec`) is not left: the job may just be too long, and it stops there and says so.
- **One that is stuck without output is replaced** when you set `run.stall_minutes` (0 = off as shipped): ccx ends it, and when it is certain that
  nothing of it is at work any more another agent goes on, between those `defaults.crash_fallback` names, as after a sudden stop
  (`stuck without output` in the first line). Not certain: a program it started still runs, or ccx could not look at everything
  (`tree_job`). Then the job stops there and `takeover.not_switched` says why. What ccx cannot know is under
  [stall detection](timeouts.md#stall-detection-experimental-off-by-default). Tried with fake CLIs only.

- **Never weaker than the model you named.** The next agent's has to be at least as able by task-routing's values and think
  at least as hard: `opus` / `xhigh` goes on with `gpt-6-astra` / `xhigh`, not with the cheap model a short task would get.
  An agent those values do not rate (Antigravity) takes over what you set a model for in tiers.toml: the model you put in a
  tier counts as good enough for that tier. The named one belongs to the lowest tier whose model of its own agent is no
  weaker (one model in several tiers: to the highest of them); filled in at T4, Antigravity can take over whatever T4 covers. With no model there, the reason names the line to add.
  Nobody able enough, or a model whose ability nothing says: no switch. What counts is the model that was at work when the
  quota ran out, also when it had climbed or stood in for one the account lacks; in a fix round, and in a job that goes on by
  itself, the one its first agent had, or the stronger one it climbed to since. When the account turns out not to have
  the next agent's model either, another one of it that is as able is used, or the run stops (a job picked by its difficulty
  gets the best one left).
- A job given a tier gets that tier's model of the next agent (a resumed one: one as able as it had). One picked by its
  difficulty is picked by it again, unless it had climbed above that. `security.allowed_models` holds in every case. The
  switch when a model is at capacity follows the same rules, but neither a resume (a fix round is one) nor a model named without a difficulty
  moves away from the first agent for that, as before (`why` in `capacity_recovery` says so); once the job has moved, it moves on for that too.
- **A `ccx resume` goes on elsewhere too**, with the task as first given, what was asked since and what the last run
  reported. `--no-fallback` of the first run is kept (`no_fallback` in `run.json`) and holds for every later resume; a
  record from before that was written down stays with its agent. `ccx resume --no-fallback` sets it from there on.
  `ccx task resume` after a quota stop is a command to hand the step over: the other tool does it at T2, and `weaker` in
  the answer says when that is less able than who had it. Being your command, it does so for a step started with
  `--no-fallback` too; `--same` keeps the agent.
- `defaults.crash_fallback` says between whom a job may move after a sudden stop, a resume included: as shipped Claude
  and Antigravity (`["claude", "antigravity"]`), `true` for every agent, `false` for none. A quota stop then asks those
  as well as Claude and Codex, whoever can take work now; with `false` only Claude and Codex
  (with `quota.routing` off it asks every agent, whatever is named here). A review's fix round moves after a
  sudden stop only when the agent that writes it is named, after a quota stop to any of those a quota stop asks (with `false`
  it does not move). Who reviewed the job comes last: a job that goes on matters more than a review in place. When it does go on,
  its review counts no more (`review_void`), and the fix is reviewed by one that wrote nothing of it, or counts as not reviewed.
  Antigravity goes on only when `tiers.toml` has a model for it at the job's tier or above; as shipped it has none, so
  until you add one a job can move from Antigravity to Claude and not back. After one took over from the
  other, both have usually written part of the change, and a review by either is then marked not independent. To change who is named:
  `ccx config set defaults.crash_fallback "claude;antigravity;codex"`. `dsh`,
  the agents in `[providers.*]` and modules billed `per_token` never take over (they are paid per token). A
  name written by hand that ccx does not know counts for nothing, and `ccx doctor` says so. When an agent's program ends
  midway and nobody takes over (Codex, as shipped), the failed receipt gives in `next` the whole
  `ccx run --carry-on ...` command that lets another agent go on from there, for an agent that can take the job now, and
  says in `hint` what to make sure of first. What it left changed is in `files_changed`, as git sees it (#1860). The check, caps and reviewer asked for are in it, except one that no shell
  reads alike or that holds a secret (`hint` names it); the caps count anew. Without a command, `hint` says why: nobody
  can take it, no conversation to read, a piece of the queue (`ccx q run` starts it again), a run told to stay with its
  agent (#1853; tried with fake CLIs only).
- **What the first one left running.** Before another agent goes on, ccx gives programs the first one started up to 5 seconds
  to end. After a sudden stop, or one that was stuck, nobody goes on while one still runs: `takeover.not_switched` names it. After a quota
  stop or with a model at capacity the job goes on all the same, as a server left running must not hold it up: the next
  agent is told which programs still run and to look at them before it edits, and they are in `left_running` of the
  first one's attempt and in the receipt's `needs_lead`, also after a fix round; when a later agent then stops suddenly, they
  keep nobody from going on. ccx ends none of them, so after a sudden stop a helper that stays for the next time (a build
  daemon) holds the job up until somebody looks. On Linux and macOS those in a session of
  their own are found by this run's number in their environment (macOS hides that of its own programs); on Windows only
  those of the last attempt whose chain of parents is unbroken. Not looked for: when a ladder goes on on another vendor after `blocked` or
  `failed`, or in a read run after a limit (#2064; tried with fake CLIs only).
  The agent itself is another matter: no other vendor's agent starts before it is over, whatever the reason and also in those
  two cases. ccx waits for the program it started to end; when one named like that CLI still runs after 5 seconds (Codex from npm
  is a small program that starts the real one), nobody goes on, and `quota_no_switch`, `capacity_recovery` or
  `takeover.not_switched` names it. The same when ccx could not look at all programs. While it still runs, `ccx resume`,
  `ccx task resume`, `--carry-on` and the queue do not go on with that job either; `--not-agent PID` (with `ccx resume` and
  `--carry-on`) says that you looked and it is another program. In a write run its own next step (a stronger model, say) does not
  start either when ccx sees it at work, nor do the later runs of `ccx batch --merge` or the docs stage of `ccx way --preset`. The receipt's `needs_lead` names
  an agent that still runs, and the rows of `ccx q run` have the same words (#2148; tried with fake CLIs only).
  On Windows a program of its own that ccx may not read is passed over.
- **An automatic review** whose reviewer is out of quota is not tried again on another model of the same quota: the next
  vendor's reviewer is asked, and without one the review is `not-run` and says so. (Antigravity's two quotas count as two.)
  Not yet with `[review] mode = "tests"`: there only the first reviewer is asked.

Auth errors, timeouts and other errors do not count as a quota stop; a sudden stop, and one that was stuck, go by
`defaults.crash_fallback` above. Every run stores a `quota_at_start`
snapshot only in `run.json`. Taking the snapshot adds no ledger row, edits no existing run and never writes the
Codex reading cache. Route/run share readings for one call, dropping them at its end; a probe replaces the
refreshed vendor's readings. Probes are
not delegations: they create no run directory or ledger row, and do not enter ledger attempt/request statistics.
`ccx doctor` prints one read-only quota line. The UI data's existing `quota` array adds
`freshness` and `projected_at_reset`, keeping usage/reset fields; showing the UI never probes. The page
itself is unchanged. Live limit recovery and the refresh cost still need the lead's next real quota-stop
check; no improvement in task success or savings has been measured here.

### Self-check after an update (experimental)

An update of Claude Code or Codex can drop an option ccx uses, print its answers in another form, or change what
read-only means. `ccx doctor --self-check` finds that out before real work does: it runs each of the two twice (once
allowed to write, once read-only), started by `ccx run` with your permission settings, but with a folder and a home of
their own, a made-up key and a pretend service on this computer. No login is read and no quota is used; the service is
also set as the proxy, and refuses whatever the tool tries to reach through it. About 2 to 3 seconds per tool on
Linux, 7 to 15 on Windows. Looked at with the real Claude Code 2.1.358, Codex 0.164.0 and 0.180.0, none of them logged
in, on Linux, on GitHub's Windows machines and, Codex only, on its macOS ones; not on a person's own Windows machine.

- It happens by itself (`routing.self_check`, on as shipped; `ccx config set routing.self_check off`): at session start
  and at `ccx run`, ccx looks at the program files (nobody waits) and, when one changed or was last looked at a day ago,
  checks it in the background (a day later, the same version that passed is only asked for its version;
  the whole check runs again when its version could not be read, now or last time, or its read-only limit could have been looked
  at and was not). `CCX_NO_SELF_CHECK=1` or `CCX_NO_QUOTA_PROBE=1` leaves it out for one environment.
- A tool that clearly failed, twice in a row (a file written in read-only work counts at once), gets no new work: `--to auto`, a takeover and the choice of a reviewer go to
  the others, and the receipt, `ccx agents --now` and the next session start say why. One you name (`--to codex`) still
  runs, with a warning; only when its read-only limit did not hold is read-only work refused, named or not. When all
  that could take the work failed, it is handed out as before. (With `routing.require_ready` off, only that refusal stays.)
- That refusal does not depend on the switch: a check you ran by hand counts too. It holds for a resume, a takeover, a later
  step of the same run, a question, a discussion and a named reviewer as well. When nothing starts, the error says it; when
  a run went on without that tool, the receipt does, in `not_read_only` or, when nobody took over, `quota_no_switch`.
- It ends by itself: another version of the program counts as not checked, and a failed one is looked at again each day or
  with `ccx doctor --self-check codex`. A timeout, a start that failed for another reason, a
  full disk or another problem of this computer, or a pretend service the tool does not understand is "not checked" and
  changes nothing: it does not clear what an earlier check of the same version
  found, and only a check that saw the read-only limit hold clears that it did not.
- An option the tool calls deprecated is noted in `ccx doctor`; the work goes on.
- It looks at one way of starting each tool: the model of your highest tier, without MCP servers and sub-agents. What
  changed only elsewhere (the lean start of Codex's lowest tier, say) it does not see.
- Not checked: Gemini CLI, Antigravity and dsh (no pretend service), Claude Code on macOS (it may look into the keychain),
  and on Windows Codex's read-only limit (setting up its sandbox may ask for an administrator). It cannot see whether the
  real service, your login or your quota works.
- What it found is kept in `<hub>/ccx/cli-check.json`.

### Which AI can take work now (`ccx agents --now`)

One line per installed tool: version, login, quota and the models ccx would use, each with where it was read and
when, and at the end who can take work, with a reason. A share is always what is left ("weekly quota 36% left, resets
12-26 17:33"), and an old reading is called one. `--json` gives the same as rows (`ccx/available.py`: `rows`,
`pick`, for code that needs to know who can take over).

- `usable` is `no` when it cannot run: not installed, logged out, no model configured (Antigravity can do without one, below),
  or a quota window used up.
  It is `unknown` when the login or the quota is not known, or a window's reading is older than
  `quota.auto_refresh_min` (60 minutes when that is off): an unknown quota is never taken as quota left. The one
  exception: a tool that answered within that time (a ccx run, or your own Claude Code conversation) and has not failed
  or refused since can be used, so it is `yes`, and the reason says that nobody knows how much is left. One whose quota
  is known is picked before it. (A Claude model reached through a gateway or an API key looks the same to ccx.)
  When your own Claude Code conversation says that the limit is reached, after the last reading and the last answer, it
  is `no` until a newer reading or answer, or until that window resets; when the reset is not known, for as long as a
  reading counts (at least an hour, at most five for the five-hour one). When a run met one
  limit and your own conversation the other, the one that ends later counts, as far as both
  resets are known. A refusal in words ccx does not know makes it `unknown`. That and a refused login
  count only when the last answer before it in that conversation came from a Claude model: another vendor's model can sit behind Claude Code.
  `tight: true` is routing's own line (`quota.avoid_above`, or on course to run out): still usable, picked last. `paid_overflow`:
  does it go on for real money past the plan ([above](#paid-use-past-the-plan))? If so, or not known, over that line is `no`.
- The login is the newest of: the tool's own login-status command, a login file (looked for, never opened) or key
  variable, and the last run or answer in your own conversation (one that worked counts for 7 days; one refused for its
  login means logged out, after
  `auto_refresh_min` unknown). When it is logged out, log in with the tool itself; ccx takes no password.
- It asks no model. The tools' own `--version` and login-status commands are started when the last answer is
  missing, older than `auto_refresh_min`, about another program file, followed by a login error, or was "logged out".
  Antigravity leaves no quota on this computer, so its own quota command is started too when its last answer is that old
  (and its list of models, once a day); not when `auto_refresh_min` is 0.
- `--refresh` reads the quota now. Codex (`codex app-server`) and Antigravity (`agy usage`, 1.6.1 or newer) say it
  themselves, without a model, in 2 to 5 seconds; and, once a day, their list of models.
  Only where that is not possible (Claude), or failed for Codex, and the reading is missing or old, is the tiny quota
  request described above sent; the output says to whom (`requests`). The answers are kept in `<hub>/ccx/agents-asked.jsonl`,
  without account, plan or address.
- The last line says when the one it names is only worth a try (`pick.usable: unknown`). An unknown one comes before
  a tight one, as in routing.
- `ccx route` and `ccx run` still choose as before: they share the "tight" line and the login answers, not `usable`.
  Only a takeover (`defaults.crash_fallback`, with it a quota stop too) asks here, at the moment it happens: one with `usable: no` is not started,
  and one that is unknown or tight only when none with quota left can go on (a reviewer you named with `--reviewer`
  is asked last, whatever its quota). With `quota.routing` or `routing.require_ready` off it chooses as before. The
  result says what was known about the one chosen (`takeover.chosen`), or about each when nobody could.
- Whoever takes over gets its own model by the rules under a quota stop, above: never a weaker one than you named; by the
  job's difficulty; or from its tier or the nearest stronger one that has a model for that agent (one filled tier is
  enough, but such a tool comes after those with a model in every tier).
- What it was sent is kept as `prompt-takeover.md` (`prompt-takeover-2.md` after a second move) beside the run's `prompt.md`, with secrets masked (`takeover.prompt`, `quota_fallback.prompt`).
- Antigravity has two quotas, one for Gemini models and one for the others (`group` in the rows). Only those of the
  models in your settings count; when one of two is used up, it stays usable and `tight` (whoever takes over there gets a
  model of the other one), and when one could not be read it is `unknown`. An Antigravity older than
  1.6.1 is not asked anything but its version, and Gemini CLI has no such commands: `unknown`.
- A Claude model can also be at a limit of its own ("You've hit your Opus limit") while the others still run. Only the
  models of that name are left out then, until that limit resets or one of them has worked again: `models_stopped` in the
  rows. The tool is `no` when that is all of the models in your settings. (Read from the documented message; not yet seen on a real run.)
- The models come from your settings; `verified` says that each is in the tool's own list or has worked on this
  computer, `at` when that list was read. With none configured the rows list what the tool offers (`source: official_cli`), and it stays `no` until
  you configure one or name one with `--model`: the line then says "no model set" instead of "not usable", with how to set
  one below it (`set_model` in the rows; "some tiers have no model" when others have one). Antigravity without one can still be named: it then runs on the account's own model
  (`by_name` in the rows; the last line never names it). Which of its two quotas that model uses is not known beforehand, so it
  is `yes` only when both have some left, and `no` when both are used up, or
  when `security.allowed_models` does not list `antigravity:default`.

### Real-use extras in the daily page (`ccx report --daily --real-use`, #541)

Off by default; without the option the page and its JSON are unchanged. It adds a `real_use` object and a section, read
from the ledger only: the relay-check receipts written that day (`relay_check` rows: pass / fail / broken / unconfirmed), how many of
that day's delegations had their hard verdict (`ccx verify`) flipped, and the running count of comparable real
delegations up to that day (not evaluation, review or internal runs, not still running; how many carry a person's
verdict) against the bar of 20 from #541. Whether a relay was picked up is judged per event by `--quota-events`; the two
options can be combined. The bar counts samples, not days.

### Quota events in the daily page (`ccx report --daily --quota-events`, #480)

Off by default; without the option the page and its JSON are unchanged. It applies decision 3 of
[the eval-rule decisions](research/2026-11-17-eval-rule-decisions.md) ("quota run-out does not stop work", maintainer-confirmed
2026-11-19) to real use, for events from 2026-11-19 on, read-only. It adds a `quota_events` object to the JSON and a section to the page: the event
list, a verdict per event (`success` / `failure` / `not_attempted` / `unknown`, with a reason and whether each field was
judged by the machine or came from a person's note), and a summary (combined and per role, per vendor pair, the
one-sided 95% Clopper-Pearson lower bound, whether there are at least 5 counted events and a rate of at least 80%, and
the two-period rule for quoting numbers: `--quota-split DAY` splits the events into a period before DAY and one from DAY).
Counted events are all events except `not_attempted`; with fewer than 5, or events still undecided, the verdict is Unknown;
one lost uncommitted change makes the whole claim Fail. One original task counts once: a resume chain (or a lead packet and the packet its
continuation wrote when it hit the limit too, or a same-session packet captured after the continued packet's `captured_at` and before its continuation started) is one event judged by the chain's last
result. Only a packet's first real continuation is judged. A missing `done` or `intact` once its window is over is a failure labelled
`failure_basis: "missing_human_record"`; the summary counts these apart and prints a sensitivity line ("if these were successes the rate would be ...",
not quotable), and the page lists events still inside their window that wait for a note. Same-session `quota_stopped` packets that were never continued join the earliest-continued one; if two were both continued, the earlier one counts as having
switched (a failure). A chain whose head cannot be counted (unconfirmed with no `confirm`, before 2026-11-19, excluded) starts at its first countable member;
a chain with none is listed. A `wait` note on any member makes the whole chain not attempted; an `exclude` note on any run of a sub-agent chain excludes
the chain. Limits, not tracked further: for a sub-agent also only the first continuation run is judged; each leg's 4 hours run from its own hit; a same-session sibling packet that was excluded still takes part in the "switched to another packet" judgement; chains that
span several workspaces, sessions that restart under a new id, and sub-agent chains whose head is before 2026-11-19 are not merged. Also listed, not counted: `capacity_recovery` runs, limit hits
inside the evaluation hub, events excluded by a note, unreadable note or packet files. When no lead event is counted the page says the lead side is Unknown.

- Sub-agent events (machine): a run whose `run.json` has `quota_stop`, `quota_fallback` or an attempt of `kind == "quota"`; a
  continuation that only inherited the earlier run's fields is not a new event. Success needs a continuation within 4 hours
  on another vendor or model (the same run through `quota_fallback`, or a run with `resumed_from`) that finished `ok` and was not
  later marked wrong by `ccx verify`, and no run of the same label started afresh in between. A `quota_stop` with neither a
  reroute nor a continuation within 4 hours is a failure (still `unknown` while the 4 hours run).
- Lead events (machine): a relay packet in `<workspace>/.ccx/relay/` with `state = quota_stopped`, judged from its
  `.continue-*.json` records. Workspaces are those of the ledger's runs plus each `--quota-workspace DIR`. Times come from the packet's
  `captured_at` and the record's `started_at` (the file modification time when a field is missing). A `rate_limit_unconfirmed` packet is
  listed but counted only with a `confirm` note (below). Codex as lead has no quota hook, so its limit hits are not recorded and that side is Unknown.
- Notes file `<hub>/ccx/daily/quota-notes.jsonl`, one JSON object per line, written by hand; `ts` is epoch seconds or ISO 8601 (an ISO time without a zone is read in the page's time zone: `--tz`, this machine's local time when not given),
  `id` a run id or a packet id: `{"kind":"wait"}` (the person chose to wait for the reset, within 4 hours of the event: not attempted,
  not counted), `{"kind":"confirm","basis":"window_full"|"reset_ge_1h"}` (a usage reading or reset time, written within an hour of the packet and
  before the continuation started), `{"kind":"intact"}` (checked that no uncommitted change was lost, needed when `workspace_changed` is not
  false or the fingerprint is Unknown), `{"kind":"done"}` (marked the continued lead work finished, within 4 hours of its end; only this file counts, `ccx verify` does not),
  `{"kind":"lost"}` (uncommitted work was lost: the claim is Fail), `{"kind":"exclude"}` (simulated, replayed or deliberate: not counted).

## Safety

- Sub-agents **may edit files** by default:
  - Codex: `workspace-write` sandbox, for the task's folder (and the temporary folder) without network, whatever your
    own `~/.codex/config.toml` opens. For a task that installs or downloads something:
    `ccx config set codex_subagent.write_reach network` ([more](threat-model.md)).
  - Claude: `acceptEdits` plus a tool allow-list; only git/python/pytest/npm/node commands are allowed.
  - Gemini: `auto_edit` approval mode.
  - DeepSeek Harness: `DSH_PERMISSION_MODE=workspace-write` (`read-only` with `--mode read`); ccx also turns off its
    default session-log upload to DeepSeek and its telemetry for these runs.
  - `.git/config` can still be written: `git push -u`, `git checkout --track` and `git branch -m` need it, so ccx does
    not block it (Codex's `workspace-write` sandbox keeps `.git` read-only by itself). A run, a read-only one too, compares it before and
    after instead, and names the keys that changed in the receipt (`git_config_changed`, with `needs_lead`), without the
    ones these commands, `git submodule` and editors write: it is in no diff, and `ccx undo` does not put it back. Names
    only, never values (#1656). What somebody else, or the check command (an install that sets up hooks), changes in the
    same minutes counts the same (ccx cannot tell who it was), once for every run at work there then, also for one that
    ends after a person said it is all right; and so does a change in a file the config includes (not one
    behind `includeIf`). A settings file that ccx may not find in the same place as git counts as one it cannot read, as a
    hook does. Not compared: your global git config, a script
    outside the hooks folder itself that a hook calls, the hooks folder `core.hooksPath` names in a repository around the
    one a run starts in, in another worktree of a submodule, in the main folder of a bare repository or of one with its
    git folder elsewhere when the run starts in a linked worktree, in a worktree moved by hand (its entry in `.git/worktrees`
    does not lead to it), or, anywhere but where the run is, behind `includeIf` or with
    a prefix of git's own (`%(prefix)`), and a run whose ccx was killed, closed with `--abandon`, or ended
    with Ctrl+C during its check or review.
  - Some of those settings make git **start a program by itself** or read from another place: `core.hooksPath`,
    `core.fsmonitor`, `core.sshCommand`, `credential.helper`, an alias, a filter, diff or merge driver, `include.path`,
    `url.*.insteadOf` and the others in git's documentation (the whole list is `RISKY` in `ccx/gitconfig.py`). When one of
    them was added, changed or taken out, the next git command there could run what the sub-agent wrote. So the run ends
    there with kind `env` and `git_held`: no check, no review, no other agent takes over, nothing is accepted or merged,
    and ccx starts **no git and no sub-agent in that repository** (its linked worktrees included) until a person has
    looked. The same goes for the **hooks** git starts with no setting at all (#1674): a file added, changed or taken
    out in `.git/hooks` or in the folder `core.hooksPath` names, samples aside, is named as `hooks/<name>`; and for the
    settings and hooks of the submodules (kept in `.git/modules` or elsewhere) and of any other repository the index names, which `git status` out here goes into.
    The folder is looked up in every working tree of the repository the run is in and in their submodules: a relative
    `core.hooksPath` is another one in each (the one of your global config counts even where a repository has its own). A hook that one of these folders of the same repository had before the run,
    word for word, does not count: `npm install` with husky in a new worktree stops nothing. It has to be the same file,
    too, or the one in the same place of its own working tree: a link in place of a hook, or of a hooks folder, counts
    although the text there is the same, and so does a link that leads elsewhere now. A folder that became one is named
    `hooks`; for a folder among the project's own files, the hooks in it are named instead. A link both have, to what a new
    working tree has not installed yet, does not. husky's hooks only call the
    scripts in `.husky/`, which each working tree has its own of: those are files of the project, so look at them in the
    diff (another working tree's: with `git status` there). Where the hooks are files of the
    project (`core.hooksPath = .githooks`), another version of one, by a change of branch in any of these working trees or in a new one, stops a run too. Installing hooks
    (`pre-commit install`, `git lfs install`) stops a run once. Open the file `ccx held` names, most often `.git/config`, in an editor (run no git there before), put right what you do not want, and type
    `ccx held --kind git --ok` in a terminal; `ccx resume <run>` then goes on and checks the work. An agent cannot say it for
    you: the command wants a terminal with no agent around it. When ccx can write nowhere in its hub that it stopped (a
    full disk), it says so at once and on the receipt: the process it happened in still starts no git there, but the next
    one would not know. ccx never changes the file back. `npm install` in a project
    with husky sets `core.hooksPath` the first time: that stops a run once too. Git that you, the lead or an already
    running sub-agent start yourselves is not stopped, and neither is the first git of a review that starts while the
    check command is still running, nor git that ccx starts for another run in the same repository before the turn of the
    sub-agent that wrote it has ended. A repository the run itself makes counts too, and so do these settings in a repository around
    this one, where git would go on to. The checks ccx runs outside a
    run (a pipeline, a merged batch, `ccx q accept`, `ccx relay continue`) and a relayed session are compared the same
    way; such a check does not pass. Another run that is at work in the repository when that happens ends the same way:
    it keeps its receipt, and nothing of it is checked or accepted before the OK.
  - `--mode read` makes any of them analysis-only by request; Codex's is its read-only sandbox, Claude's is an allow-list with a pre-run command check (#706) and partial deny rules (#672), still not a write barrier (#650, #682); Gemini's plan mode and DeepSeek's read-only mode have not been tested as write barriers. Parallel writers go to separate git worktrees.
- **Settings a repository brings itself** (hooks, MCP servers, command rules) can start programs. Read runs of Claude and
  Codex leave them out. Antigravity and Gemini cannot, so ccx does not start them in a read run there until you have
  looked at the files and typed `ccx held . --kind <tool> --ok`; a changed file asks again. A write run prints one line
  with what they name; settings that an earlier run of ccx changed wait for your look first. Details:
  [threat model](threat-model.md#settings-a-repository-brings-itself).
- Worktree placement: `[worktree] location = "sibling"` keeps the existing default,
  `<repo parent>/.ccx-worktrees/<repo name>/<run_id>`. Set `ccx config set worktree.location inside` to put new
  worktrees in `<repo>/.ccx/worktrees/<run_id>`, within the project folder; set it back to `sibling` to restore the
  default. The usual hub overrides (`ccx/tiers.toml`, then `ccx/settings.toml`) apply; there is no project-level
  `.ccx/config.toml` override. Ignore `.ccx/` in the repository's `.gitignore`: ccx warns before creating an inside
  worktree when Git does not ignore it, and never edits `.gitignore` for you. An ignored inside worktree does not
  appear in the main checkout's `git status`. Agent arguments and permissions stay the same (Codex still receives
  `--skip-git-repo-check`). `ccx doctor` shows the selected placement. Existing runs keep their recorded paths, so
  changing the setting does not move them or change where undo, stop, resume or session archiving act; remove a
  finished worktree with `git worktree remove <path>` when its changes are safe to discard.
  **A folder of your own, and what the branch is called (experimental, tested with fake agents).**
  `ccx config set worktree.location <your folder>` (the full path of a folder that is there) puts new worktrees of all your
  projects in `<your folder>/.ccx-worktrees/<repo name>-<8 characters>/<run_id>`. The characters keep two projects of one name
  apart, and the file `.project` beside the worktrees says whose they are: leave it there, ccx finds the project by it.
  `ccx run --mode write --worktree --branch team/ "edit the parser"` calls the new branch `team/<run_id>`;
  `--branch fix-login` makes it `fix-login-<run_id>`. The run id is always at the end, so the name is a new one and ccx
  knows the branch again when it merges or clears away. Pieces of a list and of `ccx batch` stay on `ccx/<run_id>`. Add
  `--dry-run` to see the folder, the branch (with `RUN_ID` in it) and the commit it starts from; nothing is made. A folder
  that is not there, one inside the project and a name git does not take are refused before anything starts. While the
  folder is not there or takes nothing (its drive is not plugged in or is locked), a list stops with its pieces still to do, none counted as
  failed, and a half-done one waits for the drive; `ccx batch` skips the pieces that need it and does the others; a one-time yes
  is not used up. On a drive
  that can be unplugged name a folder on it, not the empty folder it is mounted at: that one is there without the drive
  too, and `git worktree lock` the worktrees on it, or git forgets them after some months; `ccx project prune` leaves a locked one alone until `git worktree unlock`. With `--base upstream` the run fetches first, so it can start from a newer commit than `--dry-run` showed.
  **Start on another branch (experimental, tested with fake agents).** Use
  `ccx run --mode write --worktree --from-branch topic/next "edit the parser"` or name a remote-tracking
  branch already here, such as `origin/topic`. This option excludes `--base`. It uses local refs only, even
  with fetching enabled. It creates a fresh `ccx/<id>` branch without tracking or switching your checkout.
  The push guard and the usual read-only remote main branch checks still apply. A run can therefore contact
  remotes even though choosing the starting point never fetches. For `ccx run`, file preflight looks up recognized
  relative inputs in that commit. Explicit Python test paths under a `tests/` folder, including
  `pkg/tests/test_parser.py`, must match exactly. This check skips globs and cannot validate arbitrary shell
  commands. ccx runs the original `--check` in the worktree.
  A missing or ambiguous name stops dispatch. Use `refs/heads/origin/topic` or `refs/remotes/origin/topic` to
  disambiguate. Changes that are not committed where that branch is checked out (a single run leaves its work so) are not
  taken along: ccx warns and names the folder. Tags, symbolic refs and revision expressions are not starting branches.
  `ccx q add --mode write --from-branch topic/next "edit the parser"` requests isolation even for one writer.
  In `ccx batch` and `ccx q add --plan`, set `"from_branch": "topic/next"` on a write task. It implies
  `"worktree": true`. What an earlier item changed is in the new worktree only as far as the named branch has it; the
  brief says so. The queue saves the full branch reference at entry and selects its current commit at
  dispatch. A missing or replaced reference leaves the item pending without counting a failure, and the other items go on. For an old experimental
  item with a name like `team/next` but no saved reference, re-add it using the full reference. A read-only part
  split off automatically stays blocked with its original permissions. Independent work can continue.
  Foreground runs, background runs and batches pin the commit at preflight. A final check just before waiting
  for the worktree lock stops the task if the reference or commit has changed. If the branch moves after
  that check, the new worktree still starts at the pinned commit. The run record and short receipt include
  `worktree_base: "branch"`, the full
  `base_ref` and the pinned commit `base_sha`. Inspection and undo
  use that starting snapshot even if the name moves. Both merge commands require the target to contain that commit.

  For the usual `head` and `upstream` bases, ccx fetches only the current branch's upstream (default `[worktree] fetch = true`,
  `fetch_timeout = 15` seconds), warns if the local branch is behind, and still starts from the local HEAD;
  a failed or timed-out fetch prints one warning and does not stop the run; timeouts stop Git and its helper
  processes together. Upstream lookup uses the full branch reference even when a tag has the same name.
  Set `ccx config set worktree.fetch false` to skip the network request (distance then uses the cached upstream),
  or `ccx config set worktree.fetch_timeout 30` to change the timeout.
  The run receipt records `base_behind` when the distance is known (including zero; omitted without an upstream
  or after a failed fetch), and results retain this field, including the lead's one-line output.
  When behind, the lead's recap adds `base: N behind upstream`, including `--bg --wait` and `ccx show <id> --wait`.
  `ccx run --worktree --base upstream` (or `ccx config set worktree.base upstream`) starts the worktree from the
  current branch's upstream instead (`git worktree add --no-track`, so the new branch does not track it); default
  `--base head` / `[worktree] base = "head"` is unchanged. Without an upstream or on a detached HEAD it falls back
  to HEAD with a note, never an error; after a failed fetch it uses the last-fetched upstream and records no
  distance; local commits not in the upstream get a warning (`local_ahead`). The worktree starts from the
  upstream's commit, recorded as `base_sha` beside `base_ref`. The record gains `worktree_base` (and
  `worktree_base_fallback` on a fallback) when upstream was asked for (flag or config). Every warning comes
  before the sub-agent starts; with `--bg`, the parent says it before detaching (stderr, and `base_preview` in the receipt), from
  local refs only, since the fetch happens in the detached child. ccx never fetches more than that one upstream
  and never pulls. Merging such a run back (`ccx autonomy merge`, `ccx q accept`) counts lines and files from
  `base_sha`, so only the sub-agent's change is measured, and is refused while the local branch lacks that commit
  (`<branch> is missing N commit(s) that this run started from ... pull first`; when the branch has diverged from
  it, the note says to bring the upstream in with `git pull --rebase` or `git pull`): merging would otherwise bring
  those commits in too, an implicit pull. A resumed run uses the base of the run it continued; when that resume
  chain breaks (a record missing or unreadable, a loop, over 20 resumes), the merge is refused with `cannot tell
  where this run started` rather than measured from the merge-base.
  Both merges take the branch the run's worktree has checked out, and
  only when it is `ccx/<id>` (or the name begun with `--branch`) of the run or of a run up its resume chain; a worktree on a detached HEAD or moved to
  another branch is refused (`the worktree is not on a branch` / `the worktree is on X, not ...`) rather than merged
  by the branch name the queue noted when the run ended; `ccx q accept` then says to switch the worktree back
  (`git -C <worktree> switch ccx/<id>`, given only when that is the branch ccx made for this work) and accept again,
  or to merge it by hand and `ccx q done <id> --ok 1`.
  `ccx autonomy merge` also wants that branch to grow straight from where the run started, without merge commits of its
  own, and takes a resumed run only when its worktree had no changes before it that its review did not look at; anything
  else is refused with the steps to merge it by hand. When only the project moved meanwhile, or git could not read the
  commit's content just then, the refusal says to run the same merge again.
  The size of the change, and the diff a review is given, go by the `.gitattributes` the run started from (git 2.41
  or newer; an older git goes by the files as they are now). The size is never less than by the current ones. A new
  file longer than the 4000 characters a review is given of it, and a diff over `[review] max_diff_chars`, end with a
  line that says how much is shown. The files that this leaves out, wholly or in part, and those whose text no diff gives (a picture,
  a file behind a link), are named to the reviewer, who is asked to
  open them and to end with `NOT OPENED: none`, or with those it did not open; a pass that does not say so is taken as in doubt, not as
  reviewed, in the stages of `ccx way` too: the next stage still runs, and the receipt says that the pass is in doubt. What was
  taken out of a file is not seen by opening it: for a long change that mostly removes, raise `max_diff_chars`. When git cannot give the change, the review is recorded as `not-run` with the
  reason.
  A file that git did not track before the run counts too when the run changes or deletes it (#1558). Its earlier text
  is not in the record the review goes by, only a hash (or its size and write time), so the reviewer is given the whole file as it is now, up to the
  same 4000 characters, with a line that says so. The same goes for one that the run changed and then added to git (`git add` or a
  commit), which git calls a new file; of that one all of the text is given. A test among them counts as an edited test, and the
  undefined-name check leaves such files out. When the run only added it to git, a line says that the run
  left its text as it was, and a test among them is neither a new nor an edited one.
  The review, the name check and what is said of the check's coverage do not open a named pipe that a run left in a file's place: one
  that git does not track counts as a file whose text the reviewer was not given; in the place of a tracked file git gives no diff, and the
  review is recorded as `not-run`. Git itself waits for one in the place of `.gitattributes` or `.gitignore`.
  Of a file whose name looks like a key or a password file (the list below, `ccx/keyfiles.py`) the reviewer is told only
  that it is new, changed, renamed or gone (in most reviews also how many lines changed), not what is in it or was in it, and is asked not to open it and to say when you
  should look at it yourself: a review says nothing about what is in such a file. The same goes for the diff that `ccx way`
  hands on, for a review that comes later, for the pages of `ccx ui`, and for the change you ask the chat page or the MCP for. What looks like a key
  in the output of the check is taken out before it is kept or handed on (`[redacted]`), and for the reviewer passwords and the like
  too. Names and shapes are all it goes by: a key written into an ordinary file is in the diff like any text, and a
  reviewer can read what is in the folder. Text that was copied or moved from a key file to an ordinary name is known
  again only when it is still exactly the same and comes from a key file that changed or went away in the run, or that
  git did not have and does not ignore.
  A review that was asked for (`--review on` or `[review] mode = "on"`, or a task marked `visible` or `critical`) and
  finds no change is recorded as `not-run` with the reason. Such a run is then reported as `PARTIAL` where it used to
  say `DONE`; its exit code stays the same. It is no evidence that the work is right either: ccx does not learn from such a run that it
  went well, does not note it as probably fine by itself, and a piece of a list that you had rejected and that was done again
  this way stays open until you say `ccx verify RUN --ok 1`. ccx does not see files that `.gitignore` leaves out, untracked files outside
  the folder of the run, anything outside the repository or in a repository nested in it, or anything in a folder
  without git. Check those yourself.
  `ccx q accept` first compares what landing the piece would change in the project with the piece's own diff, from where
  its work started, and does not merge when they differ; it names the files and the steps to merge by hand (`--dry-run`
  says so too). A clean sync or rebase in the worktree passes. After a conflict, merge the project's branch into the
  worktree and resolve it there yourself, then accept again; when a run resolved it (a `ccx resume` too), or changed a
  line again that it had taken in from the project, look at it and merge it by hand. The same goes when the record of
  the start is gone, and, with a git older than 2.38, for a sync made during the run.
  When a part of the piece was merged before and reverted since, it is not merged either: the files are named, and the
  way on is to revert that revert and accept again. A part that somebody took out
  again on purpose, with a later piece say, reads the same: then merge the rest by hand.
  When ccx commits a piece's worktree (`ccx q run`, batch lanes, `ccx autonomy merge --apply`, `ccx q accept`), it
  leaves out new files whose name looks like a key or a password file (`.env`, `*.pem`, `id_rsa`,
  `credentials.json` and the like; the list is in `ccx/keyfiles.py`). They stay in the worktree, and the answer names
  them in `left_out` (`ccx q done` too, after a merge by hand); when one does belong in the project, add it there
  yourself. The title of such a commit has the run's number and up to three of the files, not the name the lead gave the
  work. The run and its check could use the file while it was there. A file git has already is committed as before,
  also one that was only moved, and so are `.env.example` and public keys; a copy, or one that was moved and changed,
  counts as new (the commit then has the old place deleted and not the new one).
  When such a file is in a commit of the piece's branch all the same, made by the sub-agent or by hand, `ccx q accept` and
  `ccx autonomy merge` do not merge the branch: they name the file, for you to look at first. One that a later commit took
  out again counts too, since a merge brings the history along. The answer has both ways on: put the work back to
  uncommitted and accept again, which leaves the file out, or merge by hand when it does belong in the project.
  Only names are looked at: a key written into an ordinary file is not noticed. When a piece cannot be committed,
  `not_committed` says why.
  Files in the worktree that are not as the last run there left them come in too, since you may have put something right by hand:
  `changed_after` names them, or says that it cannot be told. On the page such a piece is not taken in; the answer has the command for the terminal.
  Two pieces in one worktree (warm lanes) share a branch: accept the first one before the second, or both in one call.
  The first one comes in as it ended: `not_with_it` names the later run whose work stays out until its own piece is accepted.
  The merge must be what git computed for it beforehand; when `branch.<name>.mergeOptions` or a merge hook made it
  something else, it is taken back; the row then names it in `project_moved`, though the project did not move. This
  check needs git 2.38 or newer (`merge-tree --write-tree`). Accepting a `--base head` piece
  into an older branch brings the commits up to where its run started along, as a plain `git merge` of it does.
  `--dry-run` looks before anything is merged, so it can pass a piece that the real acceptance then refuses: one after
  an earlier piece of its worktree that is not judged yet and not in the same call, say.
  When a run left a merge unfinished in its worktree, accepting that piece is refused also after you resolved the merge
  again yourself: merge it by hand. The same goes for a run of which ccx has no note on this point, when the piece and
  the project both changed a file and merging it conflicts there.
  An ordinary `q accept` rechecks the queue and verdicts before merging and before recording acceptance.
  If you reject the latest run of a piece or one of its prerequisites during the joint check, ccx stops
  that piece and tries to take back only its new merge. Earlier accepted commits stay in place.
  This also applies when you explicitly name an unverified piece after `ccx resume`. A new task in the same
  session is separate. If ccx loses access to a run record it matched to the piece or a prerequisite
  during this command, it stops that piece. Restore access to the named record before retrying.
  A rejection saved only in a run record still counts. A later repair can pass without overwriting it.
  After such a rejection, `q done` and its preview also target the latest repair. Before saving your verdict,
  `q done` rechecks the queue item and its runs under lock. If the target changed or ccx cannot confirm it,
  check the run records and retry. The command leaves the earlier run's verdict alone.
  ccx records a queue resume's ID in its parent run folder so that it can detect a missing record even
  before the resume reaches the ledger. A manual decision preview can also save this link for an older
  resume. The link alone never counts as approval.
  A dependency must still refer to the same delivery after the joint check. Queue decisions name the run
  they cover (`verdict_run`). A separate verdict on another run cannot transfer that approval. Older queue
  entries still apply to the original run. Check a replacement and use `ccx q done <id> --ok 1` to approve it.
  One exception: a piece that was rejected with `ccx verify` is also approved by
  `ccx verify <the resumed run> --ok 1`. If a run between the two cannot be read, it stays rejected and
  `not_updated` says so. Only a yes to the newest of its resumes counts: after a yes to an older one the piece stays
  rejected and `not_updated` names the newer run to look at, or the one that cannot be read (#1652). A piece rejected with `ccx q done <id> --ok 0` needs `ccx q done <id> --ok 1`.
  A yes to a worktree piece (`ccx verify <run> --ok 1` or `ccx q done <id> --ok 1`) is about its work: what waits on the
  piece starts once that work is merged: by `ccx q accept`, or by hand before you say `ccx q done <id> --ok 1`. If you
  said yes first and merged by hand afterwards, or git cannot show the merge (a squash that you edited, work you did
  yourself, files in its worktree that are not committed), say `ccx q done <id> --ok 1` once more; when the piece's
  worktree is gone, once is enough for its first delivery, not for a repair. After that second word what waits starts
  whether the work is in the project or not, so do not say it before the merge. A repair of a piece that was merged
  before lands on its own: say yes to it, then `ccx q accept <id>` merges what is new on its branch, with the joint check, and
  takes only the repair back when that fails (#1649). Merged by hand instead, ccx counts it as merged when a commit made
  since the repair began is in the project, or when the repair changed nothing. (Where ccx did not write down that
  beginning, a commit after the merge that it recorded is enough.)
  A yes is to the run that you looked at. When the work went on after it (`ccx resume`, also under another label, before or after your yes, finished or
  still at work), what waits with `--gate` does not start until you say yes to the last run as well
  (`ccx verify <that run> --ok 1`), and `ccx q accept` does not take that piece in, with or without `--gate`. `ccx q ls`, the
  answer to your yes (`not_looked_at`) and `ccx q run` name both runs. An answer to a question about a change, other work in
  the same conversation, a run that never began and one in the piece's worktree that could write, ended well and changed nothing are no later version of the work (#2296, #2303, #2322).
  When a piece only read and stopped because files have to change, the run that was let do so (`ccx run --after`) is its last run, and
  what only reads after that is an answer about it, unless that change was taken back and put aside, or it changed nothing (#2335).
  A piece that you said nothing about yet is taken in by what its last run shows (its check, its review), when that
  run ended well and nothing was found in the first run (what was found there is settled by your yes to the last one); the yes of
  `ccx q accept` is written down for its first run, the answer names the run that nobody looked at, and with `--gate` what
  waits starts after your yes to that one. In two cases `ccx q done <id>` is to the run that
  went on and ended, and the answer names it (`judged_run`): the queue still has the piece as at work, because ccx itself was cut
  off while it went on with it; or the piece is to change files and its first run's AI could not do the task or said nothing, git shows no changed file, nobody
  judged it and exactly one run went on with it. A first run that a time limit, a cap or you stopped after it changed files did
  leave something to look at: when you went on with it by `ccx resume`, your yes is to that one, and the answer names the run after it (`not_looked_at`).
  After `ccx q done <id> --ok 0` for a piece that was done, everything built on it waits, also behind a piece in between
  that is done. If that piece in between is right without it, merge it by hand first when its work is still in a worktree, then
  say `ccx q done <that piece> --ok 1` again, and what comes after it can start. A piece that never got done and was given up holds nobody who did the next one without it. The answer of `ccx q done` (`not_merged`) says what still waits and what does not
  (#1219).
  For the final write, ccx locks the verdicts for the piece and its prerequisites,
  including runs that resumed those tasks. It then rechecks the queue and run records.
  If another command cannot acquire a verdict lock, it reports
  that no verdict was written for that run. Check the current state and retry. A background sweep skips a busy run.
  If saving the verdict fails, ccx checks the record before unlocking. An unchanged record lets ccx try to
  undo the current merge. A possible partial write leaves the merge in place for recovery. Inspect the branch,
  verdict and queue before retrying.
  Something in the project folder that is not in git, ignored or not, is never written over: when the piece brings a file of that name, the
  accept is refused, names it and touches nothing; move yours away and ask again. Do not make one
  while the merge runs: between that look and git's writing there is a moment.
  A check speaks for the code as it was when its piece landed. When `ccx q accept` takes several pieces and something landed
  after a piece's check, that check runs once more at the end, on the final code: each command once, and none when the last
  piece's check was the same one and still showed its tests (so `--check CMD` costs nothing more). `checked_together` names the pieces that still pass.
  `broken_together` (exit 2) names the ones that do not any more (`ids`) and what landed after them (`landed_after`).
  Nothing is taken back then, as each of them passed what it was asked for: `next` gives the `ccx undo` of the later ones, or
  put it right on top. A piece that replaces an earlier one's work on purpose is named here too. `not_checked_together` (exit 2) says why a check gave no answer there (the batch had stopped, somebody
  moved the project). A plan's `changed_only` is judged only when its piece lands.
  `ccx q accept` merges in the project folder and then runs the joint check there, so leave the project alone until it
  is done. If somebody switches it to another branch or commits on the same branch meanwhile, the piece is not
  accepted, also when the check passed, the merge is taken back from the branch it was confirmed for (no other branch
  is moved; a commit that was in the branch before stays) and the batch stops; the row has `project_moved` (what
  happened) and `warning` (what to do). Only edited or staged files: the piece is accepted and the batch stops, as
  before. `rolled_back` means the merge is out; `rollback_failed` that it, or its changes, are still in a branch or
  the files: do what `warning` says. Two short windows stay open and are told afterwards, not prevented: a switch or
  commit in the moment before `git merge` starts (the merge then sits on that branch or commit), and a commit while
  `git merge` or the taking back has the piece staged (its changes are then in that commit; a slow merge hook makes
  this longer). No commit is dropped in either. One commit that a `post-merge` hook makes is part of the merge, as it
  is there before the check (when the hook makes more than one, ccx does not know them as the hook's, and the piece is
  `rollback_failed`); when that check fails the merge stays, under the hook's commit, with the steps to revert it.
  `ccx q accept <run id>` takes a run nobody queued (`ccx run --worktree`) into the project the same way, with the check the
  run was given: it gets a row in the project's queue (one per worktree) when it is really merged, and a look or a refusal
  leaves none. It is refused when it was given from another folder, when a run is still writing in its worktree, or when a
  later one there has not been looked at or was judged wrong (one that changed nothing does not count). `ccx verify <run id> --ok 1` on such a run records that it is right and moves no
  file: its answer has `not_in_project` with the accept to type, and `ccx now` and the page keep it under what waits for you
  until it is in, with what stood in the way of the last try. Merged it yourself: the verdict notices (its commits are in
  the branch), or accept it once more. Not wanted after all: `ccx verify <run id> --dismiss` takes it off the list, the
  verdict stays, and neither `ccx autonomy merge` nor `ccx q accept --all-ready` puts it in.
  Before an automatic merge, ccx rechecks decisions on the same job in this worktree. That includes other runs
  resumed from the same starting point, even if they changed nothing. A dismissal stops the merge unless you
  explicitly approved a later run after that dismissal. An automatic merge waits for you to retry if a write
  continuation is still running or ccx cannot check the decisions. A write continuation cannot start in that
  copy while the merge is in progress. Retry it once the merge has finished.
  The merge record lists the runs whose changes came in together. If ccx cannot save a link in an earlier run,
  it warns you that the merge already succeeded. Dismissing that run cannot undo the merge.
  Verifying it again reports the merge even when the worktree has newer edits. If the link is missing,
  ccx checks the recorded branch. It reports a reversal as `not_in_project` and an inconclusive check as
  `project_status_unknown`, for example when the branch has been renamed.
  A yes to the answer of a question about the work is none to the work:
  it goes on waiting for yours. A later run takes its place in the lists only when it went on with that work and still counts; another
  version of the task, in a copy of its own, does not. Runs of an older ccx are not brought up. Each time `ccx q accept` gets as far
  as merging is a line `accept` in the run's `events.jsonl` (a look, or a refusal before that, leaves none): by whom (`page`, `line`, `ai`, `ccx` for an automatic merge, `unknown`), into which branch, from which commit, or what stood in the way.
  After a `git revert` of a merge git still counts the piece as merged: when you run `q accept` again on a piece with
  no new commits, it refuses it when its changes are gone (revert the revert first) or when ccx cannot tell (see for
  yourself, then `ccx q done <id> --ok 1`; git before 2.40 cannot tell once one of its files was changed later). A
  branch in the middle of a rebase is left as it is: finish or abort the rebase, then run `q accept` again
  (an old rebase that was never finished: `git rebase --quit`, as an abort puts the branch back to an old commit).
  One accept or merge at a time in a project (#1212): a second `ccx q accept`, `ccx autonomy merge --apply`, or
  `ccx undo <id> --apply` of a run in that project or in a copy of it (#1234) meanwhile is refused at once with `busy` (exit 2) and
  changes nothing; `--dry-run` and `ccx undo` without `--apply` only look (a file that a killed
  undo or accept had moved away for a moment is put back even then). An accept cut off after its merge and before
  its records (killed, window closed, power gone; #1229) leaves that merge in the branch, unchecked: the next accept
  into that project stops (`unfinished`: the piece, `prev` the branch's commit before the merge, `head` the merge;
  exit 2) and merges nothing on top of it. Its `next` gives both ways on, for you to choose: run `ccx q accept` of that
  piece again, which checks the merge as it is and takes it back to `prev` when the check fails (without `--check` it
  runs the check the cut-off accept was running, from its record, and `check_from` says so, also in a `--dry-run`
  plan; with none recorded either, `check_from` says that no check runs); or take the merge out yourself with the git
  lines given. After line 1 (`revert`) git still counts the piece's commits as merged, so accepting that piece again is
  refused until you revert that revert; after line 2 (`reset --keep`) it lands anew. To keep the merge without a check, delete the
  record file it names. The record is per branch: an accept into another branch goes on and says in a line
  (`unfinished_elsewhere`) that one is left there; the commands name the branch to switch back to. When that branch has
  commits after the merge (somebody's, or a post-merge hook's), a failing check cannot take it back by itself, and
  `next` says so; the record then stays, and the piece is reported under `rollback_failed` (nothing was taken back)
  with the lines to take it out. Nothing new of that piece is merged on top of it either: when its worktree
  has new commits since, its accept is refused until the merge is settled (take it out with the lines given, then
  accept it again: old and new changes land and are checked together; after a revert, revert that revert first). A renamed branch keeps its record.
  A verdict given before the accept (`ccx q done --ok 1`) does not settle it: only `merged` in the queue does. Nor does
  one given after it was cut off (`ccx q done` or `ccx verify`, #1521): it is written, `not_merged` says that the check is
  still to be run, and what waits on the piece starts only once `ccx q accept` has run it. A
  record that no longer matches (the merge was taken out or reverted, the piece recorded as merged since, the branch
  gone) is dropped, with `unfinished_cleared` saying so once. The workbench's Merge button shows the same `next`.
  `ccx autonomy merge --apply` (so L2's auto-merge, and `--auto` after a run) looks at the same records, holding the
  same lock, before it commits or merges anything (#1254): one for the branch the project is on stops it (exit 2,
  nothing committed or merged, the same `unfinished`); its preview (not while an accept is running) says so and
  deletes nothing; a record that no longer matches is dropped once with `unfinished_cleared`, as in an accept.
  Two ccx projects in one repository merge into the same branch, so such a merge of one stops an accept in the other too:
  `unfinished.queue` and `next` name the folder to settle it in (#1290).
  `ccx autonomy merge` merges into the working tree the run was given from, a linked worktree or a submodule too; when it
  cannot tell which one that was, it merges nothing and says so (#1289).
  Into a protected branch it never merges. With `--apply`, typed by an AI that leads, the request goes on the person's list
  (`ccx now`, `kept_for_the_person`) with the line `ccx q accept RUN --into-protected` and with what speaks against it (no check, a stop
  that was asked for). Typed by them, that line lands it as any accept: a joint check that fails takes it back. What it would
  refuse now is not put there, and `next` says what is in the way. A run given in a linked worktree whose queue is in the main checkout
  cannot be taken in like that: the person merges its branch by hand.
  It goes by the strictest of every project from the folder the run was given in (`asked_in` in its record where that is not its `cwd`) up to the top
  of that working tree (in its main checkout too, when it is a linked worktree): level, leave to merge, rules on approval.
  `--project NAME` asks NAME as well, never instead. A submodule that is not listed itself goes by the nearest project
  around it, once a project is named; with no listed project there, nothing is merged. The merge at the end of
  `ccx run --project` asks the same.
  Both layouts are recognized in run results, queues and acceptance, lane commits, automatic merging, check-trust
  grouping and UI project grouping, even after the setting changes. Inside placement is experimental: checked
  with fake agent CLIs and Git, not yet with real agent CLIs or Codex project trust inheritance.
- What a new worktree brings along (experimental: tried with stand-in AI tools only): git leaves ignored files such as
  `node_modules` out of a new worktree, so the project's tests cannot run there. Name what the work needs in a file called
  `.worktreeinclude` in the project's top folder, in `.gitignore` syntax. Claude Code reads the same file for its own
  worktrees. **Without that file nothing is brought**, as before; only what git ignores is ever brought.

  ```gitignore
  node_modules/
  .venv/
  config/local.json
  ```

  - `node_modules` and Python virtual environments are linked, not copied: a real folder whose folders lead to those of
    the main checkout. Removing the worktree removes the links and leaves the originals. What `npm install` or
    `pnpm install` adds, updates or removes there stays in the worktree (tried with npm 10 and pnpm 9). `pip install`
    into a linked environment, or a tool that writes into a package's own folder (`prisma generate`), does reach the
    original: the sub-agent is told to use the packages and not to
    install or remove any, but ccx does not stop it.
  - Only what is in the project's folder can be named. A link that leads anywhere but to a dependency folder of the project
    is left out; links deeper inside a package are not looked at.
  - A dependency folder that leads back into the checkout (npm or pnpm workspaces, `pip install -e .`) is not linked:
    tests in the worktree would run the checkout's code instead of the change.
  - Everything else is copied: at most 500 files, 5 MB each and 50 MB in all.
  - **What may hold a key is left behind**, by its name (`.env`, `*.pem`, ...) or by what is in it: the AI that works
    there may be another company's. A test that needs such a file cannot pass in the worktree; run that one in your own
    checkout after you have accepted the work.
  - What was named but not brought is printed at the start, told to the sub-agent and kept on the receipt as `not_brought`;
    the run goes on without it. On Windows links need Developer Mode (or an administrator); without it dependency
    folders are not linked, and it says so.
  - The clean copies made for `[check] baseline` and `sensitivity` get the same files, by the list as it was before the
    work.
- One command that gets every new worktree ready before its agent starts (experimental: tried with stand-in AI tools only):
  `ccx project prepare "npm ci"`. `ccx project prepare` shows it, `--off` stops it. **Without one nothing runs**, as before.
  It holds for the repository: said in one worktree, it runs in every new one, also of a bare repository.
  - It is kept in ccx's own folder, not in the project: nothing in a repository can switch one on. A sub-agent cannot set
    it; when the AI you talk to does, you are asked or told, as for other settings that let more happen by themselves.
  - It runs in the new worktree as a check does: without the keys that checks do not get, for at most 15 minutes, and `ccx stop`
    ends it, and `ccx stop --all` names what it left running when a stop ended it
    (not after the 15 minutes; not on Windows, where that is ended too; not macOS's own programs such as `/bin/bash`, nor the
    others that `ccx stop` cannot find after an agent). What it prints is kept in the run's folder as `prepare.stdout.log` and `prepare.stderr.log`.
  - When it does not end well, no agent starts and nothing is spent; it says what the command printed. A piece of a list
    stays waiting. The new worktree stays there to look at; `ccx project prune` lists it. A yes for this one run is used up by then.
  - The same when it changed files that git does not ignore: they would be taken for the agent's work and committed with it.
    `npm install` may rewrite the lock file, `npm ci` does not.
  - Not where the new worktree would be inside a checkout of the project: with `worktree.location = "inside"`, or when you start ccx
    in a worktree that is in the main checkout itself (`.claude/worktrees/...`). `npm ci` and its like look for a project in the
    folders above too, and from a branch without a `package.json` they would empty the main checkout's `node_modules`. No agent
    starts then; `ccx config set worktree.location` with a folder outside puts it right.
  - Plain `pip install` goes where it goes for you: into the environment that is switched on, not into the worktree. Give it one
    there, in one line: `python -m venv .venv && .venv/bin/pip install -e .` (Windows: `.venv\Scripts\pip`). With
    that, a change to any script of the project asks you again.
  - A piece of a list that goes on from pieces nobody has accepted yet (`ccx q nod`) gets the command run on their work. When they
    changed a list of packages (a lock file, `requirements.txt`, the dependencies in `package.json` and their like, or a file the
    command itself names), it does not run: look at them and accept them first. Such a piece waits by itself, the others go on. With
    `--from-branch` you name the branch yourself, so its lists of packages are not compared.
  - When the project makes something else of the command than when you gave it (the script it starts was changed, or this
    branch has another one), it does not run and no agent starts. The message names what differs and how you agree to it as it is
    there (`--cwd` with that worktree); what you agreed to before still holds for the other branches.
  - Of `npm ci`, `yarn`, `pnpm install`, `uv sync`, `pip install -e .` and their like only what they start of the project's own
    counts, in every folder of it that can be installed: scripts such as `postinstall`, `setup.py`, how `pyproject.toml` says it is
    built, settings such as `.npmrc`, and the files that these name. When such a script starts a tool that may run any other
    script of the project (`turbo run build`), those count too. Not looked at: what such a file loads in its turn, the
    module that setuptools takes the version from (`attr`), and the packages that a changed lock file, list of dependencies or `requirements.txt` names, nor
    where that says to get them (the lists of packages do count after pieces of a list that nobody has accepted yet, see above).
  - A program that the command leaves running, such as a build daemon, is taken for one that the agent left
    running: when the agent was cut short, a list does not start that piece again until the program has ended.
  - husky and simple-git-hooks are told to leave git's hooks alone there (`HUSKY=0`; tried with real npm and husky 9). Another tool
    that sets hooks up makes ccx hold the repository until you have looked, as after a check.
  - The clean copies made for `[check] baseline` and `sensitivity` do not get it: a check that fails there says `unknown`.
  - With such a command, dependency folders named in `.worktreeinclude` are not linked: `npm ci` would empty the main
    checkout's through the links. The other files are brought.
  - `ccx run --worktree --dry-run` shows it. A resumed run goes on in its worktree; it runs there again only when it did not end well before.
- A sub-agent cannot delegate again (`CCX_DEPTH`, and the processes above the command). `[defaults] max_depth = 2`
  (experimental: checked with stand-in CLIs only) lets it hand parts on once more, and its task then says so: only
  with `ccx run`, and how many levels are left. A read run and one with `--no-subagents` are still told not to. ccx
  opens nothing else for it: with the permissions as shipped, a Claude sub-agent may not run `ccx` (add `Bash(ccx:*)`
  to `[permissions.claude] write`), and Codex's sandbox keeps `ccx run` from ccx's own folder and the network. When it
  is refused, it is told to do the part itself.
- `ccx sync` is a dry run unless `--apply`:
  - Each changed file is backed up once a day.
  - Codex's `config.toml` only gets one marked hook block, validated with a TOML parser before writing.
  - MCP servers are added only through each tool's own CLI.
- ccx never reads or copies account credentials. Provider keys are read from your environment and never stored.
- A sub-agent starts without other vendors' logins: a fixed list of variable names (`ccx/childenv.py`), on by
  default. A native Claude / Codex / dsh / Gemini sub-agent keeps its own vendor's; a provider run (and a Claude
  sub-agent of a lead that runs on a provider, when ccx recognises that lead's address) starts without anyone's. Each
  attempt in run.json says which rule applied (`env_rule`) and lists the names withheld (`env_withheld`).
- A provider run takes no variable names from your Codex `config.toml`, a custom provider with no `env` table included:
  a listed key (another provider's, or `OPENAI_API_KEY`) whose name is only written there has to be in the provider's
  own `env` table too (a provider key can also be passed with `security.env_pass`).
- An agent is a provider when its name is in `[providers.*]`, with an `env` table or without: how it is started, what
  it is given and how its cost and limits are booked follow from that alone (#954). One that says neither in `env` nor
  in `args` (for the `claude` CLI: a `--settings` file) which server and key to use is refused before it starts: write
  them in its `env` table. On the `codex` CLI the server is chosen by `-c model_provider=...` in `args`, as in
  `[providers.deepseek-codex]`; without it (or a `CODEX_HOME` of its own in `env`) it is refused too. Or use
  `--to claude` / `--to codex` if you mean that tool itself.
- A provider on the `codex` CLI may be set up to use Codex's OpenAI sign-in (`requires_openai_auth = true` and no key of
  its own, or only a `CODEX_HOME`). That is your choice and it runs; before it starts, one line on stderr says which
  folder's sign-in it uses (or that it is the key in `CODEX_API_KEY`, which comes first) and which server gets it, and
  `run.json` keeps it as `provider_login` (#954). It is read from `args`, that folder's `config.toml` and the profile
  named with `--profile`; with a relative `CODEX_HOME` those files are not read and the line may be missing.
- The new lead of `ccx relay continue --launch` gets the same cleanup as a native sub-agent of its CLI, and its
  launch record the same two fields ([relay](relay.md)).
- `security.env_pass` names variables to pass on anyway: `ccx config set security.env_pass "GEMINI_API_KEY;ZAI_API_KEY"`
  (the whole list is replaced; names only, no wildcards; it applies to every sub-agent; with `env_scrub = false` it
  does nothing, since nothing is withheld then beyond what was before). A provider run, and Claude
  under a provider lead, never get a Claude or OpenAI login or address this way. A task or an MCP server inside a
  sub-agent that needs another vendor's key (say, tests that call OpenAI from a Claude sub-agent) needs it here; such
  tests may otherwise skip silently.
- The acceptance command (`--check`) gets no AI login at all, the sub-agent's own neither: it runs code the sub-agent
  wrote. Addresses, `GH_TOKEN` and everything else not on the list stay. When a check fails and its output is about a
  login, or passes and names one of these variables, the receipt says so and how to pass one (`check.login_hint`), so
  that it is not taken for a fault in the code; the check's record names what was taken out (`env_withheld`), and
  output that names one is kept with a line that ccx took it out. A check that really calls an AI service needs its
  variable in `security.env_pass`; tests that skip without a key now skip here too, and the check can pass without
  them. Checked on made-up keys only.
- The check runs with your rights. When ccx's own settings, holds, approvals or queue records are not as they were before it
  (`ccx/own_files.py` says which files), the result does not count (`check_broken`, `check.own_files_changed` names
  the file); the work need not be done again, only the check run once more; approvals added meanwhile are pointed
  out (`check.own_files_longer`). This notices a change, it does not prevent one ([threat model](threat-model.md)).
  The same files, the main branch here and the records of earlier jobs are compared around the whole job too (`changed_outside`, [what ccx looks at](threat-model.md#what-only-you-decide)).
  For a check that is not pytest / unittest the receipt names the files the sub-agent wrote or changed that it may
  have run: those the command names, a `Makefile` or `package.json` behind it, and tests.
- Native Codex also gets what `env_key` / `env_http_headers` of any provider in your Codex `config.toml` (in
  `CODEX_HOME`, else `~/.codex`) or on its command line point to, and `AWS_BEARER_TOKEN_BEDROCK` when the selected
  provider is Amazon Bedrock. Not read: the task directory's `.codex/config.toml`, a relative `CODEX_HOME`, profile
  files, and the user config in runs that start Codex with `--ignore-user-config` (low effort). A config that cannot
  be parsed passes nothing extra, with a warning. Known cost: if Bedrock is chosen only in a profile file
  (`<name>.config.toml`, `--profile`), put `AWS_BEARER_TOKEN_BEDROCK` in `security.env_pass` yourself; the receipt
  does not name it.
- The receipt of a run that did not finish (quota, timeout and the like aside) names the withheld Gemini and provider
  keys, never a Claude or OpenAI login: for a native sub-agent it prints the `security.env_pass` command; for a
  provider run, add `NAME = "$NAME"` to that provider's `env` table (it then goes to the provider's server; never put
  your own Anthropic or OpenAI login there). `ccx config set security.env_scrub false` restores the old inheritance
  for every run (run.json then says `env_scrub: "off"`). Checked with fake CLIs only.

### Copies of the files around a write run

`ccx undo` goes by a copy ccx makes before a write run in a git project. Git used to clean those copies up after about
two weeks, and an old run could then not be undone (#1872). They now stay: each is a small pack in the project's own git
folder with a `.keep` file beside it, which `git gc` and `git prune` leave alone. No branch or tag points at one, so
`git log --all`, a push and a fetch do not see them.

- A copy holds the whole folder: what git tracks, as it is on disk, and new files too. Files git has already take no
  room, and over 50 packs become one (not those that `git maintenance` has put into git's own list of packs).
- At the end of a run ccx also keeps the state the run left for the undo, so that weeks later `ccx undo` can still tell
  what *you* changed after the run.
- **All of it or nothing.** `ccx undo` never takes back a part of a run. A file that you or a later run changed again in *other lines* is no
  obstacle: only what this run did is taken out of it, every later line stays, and `joined` names such files (nobody has checked that what stays still
  works without it; run your tests). When it was changed again in the same line or the one right next to it, when a file the run made was written in
  since (other line ends count too, which `git diff` does not show, as long as git does not track the file; `git stash -u` and `pop` can change them), when it is no text, when nobody can tell any more which line end was whose (a file with both kinds that was saved with one), when it has rules of its own in `.gitattributes` (`merge`, `filter`, `ident`, `working-tree-encoding`), or when one cannot be put back safely (no copy of what is there now, a changed git index, a file that cannot be read), it touches
  nothing at all, says which files and why (`changed_since`, `refused`), records nothing as undone and ends with exit code 2. When it has to
  stop half-way (a file is in use, a full disk, Ctrl+C), it puts back what it had done already; what it could not, it names (exit code 3). When a later
  run went on from this one, it names the order that takes both back. Files that others changed and this run did not are no reason to
  refuse: they stay as they are (`left_alone`). A new file of the run that you only gave to git since (`git add`, a commit) with the same text
  goes along; one that you wrote in does not. `--wrong` is about the work, not the files: it is recorded even so when the run's files were
  changed since or there is nothing to undo, not after another refusal or with `--grant` (`ccx verify RUN --ok 0` records it then).
- Two kinds of files are named and do not stop the rest, for they would make the undo impossible for good: those ccx has no copy of
  (`cannot_undo`: one that looks like it holds a key, one over 20 MB) and those git was told not to look at (`hidden_from_git`). Exit code 2 as well.
  So is a git repository inside the project, also one that the run made (`left_ignored`): git does not say what is in it, so undo never moves it. One that surely came after
  the run is only listed (`left_alone`).
- `ccx undo` works in the copy the run worked in (`--worktree`), and says so (`only_its_copy`). Once ccx put the work into the
  project (`ccx q accept` or `ccx autonomy merge`, by itself or along with a later run of the same copy), `ccx undo RUN --apply`
  takes it out of the project instead: one new commit on the branch it was put into takes back all that this merge brought,
  other runs of the same job in it too (`with`), and nothing else. Work that came in before and after stays, the history stays as it
  is, nothing is pushed, and the copy stays. Without `--apply` the answer lists the `files`. No check is run on the project after it; `built_on_it`
  names the pieces of the queue that went on from it, `will_not_go_on` the later write runs in its copy that wait for a usage limit (docs/go-on.md): they do not go on by themselves unless it is put back by then. In the queue the piece is not accepted any more, what waits on it
  waits again, and `ccx q accept` says how to have it back (`git revert` of the new commit, `commit` in the answer). `--wrong`
  records the verdict once it is out. `left_on_disk` names files that git could not delete or change, because another program has them open, say:
  the branch does not have them any more, the folder does.
- It takes nothing out, and `in_project` says why, when the project has changes that are not committed;
  when the same places were changed since; when the project is on another branch, or in the middle of a merge, a rebase or
  an accept that was cut off; when a run is writing in the project's folder; when the branch is protected (`main` and the like); when only an earlier run that this one went on from was put there (the answer names it); when the merge brought
  another job or a submodule too; when a file of it that was changed since has a `merge=` way of its own in `.gitattributes`; when the work was put in more than once; with `--piece`; and with git before 2.40. When git itself stops half way (a full disk, a file that cannot be written), the answer names the
  files that are changed already and how to put them back, and so does the next `ccx undo`. `take_out` has the git
  commands that do it by hand when ccx can tell which merge it was. `--apply` ends with exit code 2 then. A grant and the page's Undo never take work out of
  the project: they say that `ccx undo` in a terminal does it. What was merged or copied by hand ccx has no
  record of (until a `ccx verify RUN --ok 1` after a merge finds it): the copy is put back, and `still_in_project` names the
  files that the project's folder has as the run left them.
- What it puts back is byte for byte what was there when the run started, whatever line ends git would write
  (`core.autocrlf`, `eol=`), and it is read again to make sure. Files where ccx cannot say that are put back too and named
  (`not_compared`): their text is back, their line ends are as git writes them. These are runs that an older ccx started,
  files that a filter such as git-lfs writes, files that have both kinds of line ends in a project too big to read in 4 seconds,
  files over 20 MB, files that git was told not to look at when the run started, repositories inside this one, and all of them when the whole folder could
  not be copied at the start. Files that only got other line ends, which `git diff` does not show, are put back too; those whose
  line ends were changed after the run stay (`line_ends_left`). A file that git was told to take for unchanged (`skip-worktree`,
  `assume-unchanged`) is not put back; when the run changed it, it is named (`hidden_from_git`), and the page leaves that undo to
  the terminal. Not seen on Windows: a file with CRLF that got LF in only some lines, by a program that then gave it its old time back.
  Only an undo in the project folder or in a copy works like that. When merged work is taken out of the project with a new
  commit (see above), git writes the files.
- A file that was there before the run and that git does not track is put back from that copy too, also when the run deleted it
  (`untracked`). What was there is kept in `.ccx/undo/<run>/` first. To fetch one of them alone by hand, save what is
  there now under another name, then run `git --literal-pathspecs -c core.autocrlf=false restore --source=<tree> -- <file>` in the project's
  top folder. Where git changes line ends, the bytes as they were are in the copy's second tree, `exact` in
  `events.jsonl`: try that one first.
- The receipt of a run that went on from another one, a fix round after a review say, has what the earlier ones said
  under `earlier_runs`. Of one that was cut off, nobody looked at what it changed outside git; it says so.
- With `ccx config set snapshots.end true` ccx also copies how the run left the whole folder, and writes down which files changed,
  which commits came in meanwhile and which of them were made there. In a folder the run shares with you, that is what
  changed *while* it ran, not proof of who did it. Experimental, off.
- `ccx show RUN --full` ends with what happened in the whole job, from the first run to the last: who started it (you at the
  command line, you on the page, an AI and which, or ccx itself for a review, a fix round or work it went on with by itself), each attempt and by whom, each
  check, the review, who had it stopped, who judged it, who put it into the project and who took it back. Used with an
  approval of yours, the line names that approval. `not known who` means just that: ccx saw neither a person's terminal nor an AI around
  the command. It is a note for later, not proof: an AI can type in a terminal too. When a run's record is damaged, `ccx show RUN` still tells this,
  under `what_happened`. A piece of a merged batch that was done again on its own is a job of its own. Runs of an older ccx have no such lines; queues (`q-…`) and pipelines (`w-…`) as such have none either, only the runs in them.
- All this and the two copies are lines in `events.jsonl` in the run's own folder in ccx's hub, a file that is only ever added
  to: no task text, no answer, no command, only names, numbers and codes, and why a change could not be put into the project
  (which can quote git). A line cut off by a crash costs only itself, and
  `ccx doctor` says so. A list on a line stops at 200 names and says how many more there are.
- Not copied, only named in the run's record: new files that look like they hold a key (`ccx/keyfiles.py`), files over
  20 MB, files that are not on this disk or cannot be read, and repositories inside this one (submodules are not looked
  into). They are named before the run; the receipt says under `copies` which of them the run changed, for those cannot
  be put back; `ccx undo` names them again. Of what `.gitignore` names, only files that look like they hold a key are named, and none inside a folder
  that is ignored as a whole. A file that a filter of the project changes on its way into git (git-crypt, Git LFS) is
  copied only as the filter leaves it.
- A key you staged (`git add`) without committing it is part of what the undo goes by. ccx then does not keep that part
  for good: the receipt says so, and the undo works for about two weeks, as it used to.
- A folder with more than 50,000 files, or with over 2 GB that git does not have, is not copied whole; the receipt says
  so, and the undo works as before. When no copy could be kept, the receipt says that too and the run goes on.
- **What was in your files stays in the copies.** Zipping, syncing or copying the project with its `.git` folder (a
  `git clone` from a folder on the same disk too) takes
  old versions along, also of files you never committed. A push does not. A key written into an ordinary file is not
  recognised and is copied like any text. So is a file git has already, whatever its name: it is in the copies and in
  the commits ccx makes. A new file that looks like it holds a key is in neither, but what was in it can stay among
  git's own loose objects in `.git` until git clears them away (`git gc`, as a rule after about two weeks): to tell what a run changed, ccx has git take in the whole folder. If you hand on the
  whole folder, leave `.git` out or make a fresh clone from where you push to.
- ccx never deletes a copy, and tells you once when they pass 500 MB. To let git clean them up, delete the
  `pack-*.keep` files whose text begins with `ccx-snapshot` in the folder `git rev-parse --git-path objects/pack` names;
  `git gc` drops the rest in time. Do not delete the `.pack` files: git may keep files of your own commits only there.
- Limits: a run cannot be undone once the commit it started from was rewritten and cleaned up by git. Inside submodules,
  and of Git LFS files, only what git itself records is kept. A folder that is not in git: see below.


### Undo in a folder that is not in git

As shipped, a write run in a folder without git starts all the same and cannot be undone. With
`ccx config set snapshots.no_git true` ccx first copies the whole folder, and `ccx undo` then works there as in a git
project: it puts back what the run changed, deleted or renamed, moves the files it made into `.ccx/undo/` in the folder,
and touches nothing when you changed the same places after the run. Experimental, checked with fake CLIs on Linux only.

- Nothing is put into the folder for the copies. They are in ccx's hub, `folders/<number>/`, one place for each folder; a `README.txt`
  there names it. ccx uses git for them (you need git installed, not a git project), so a file that stays the same is kept
  once. In a made-up folder of 2,000 files (20 MB) the first copy took 0.6 s, a later one 0.3 s, and 100 runs took 5 MB.
- **No copy, no run.** When the disk is full, git is missing, the folder has over 50,000 files or 2 GB to copy, or the hub
  cannot be written, the sub-agent is not started and the message says why. A one-time yes for `ccx run` or `ccx resume` (`--grant`) is not used up by that and is good until it expires, unless the copy fails half way; one for a whole queue is. `ccx run --no-copy` (and `ccx resume
  --no-copy`) starts it all the same: its receipt then says that it cannot be undone, and so does `ccx undo`. What goes on from
  such a run, a fix round or a resume, starts without a copy too. A queue, a batch and a pipeline have no such option.
- Files that look like they hold a key, files over 20 MB, files that cannot be read, what is behind a link to another folder
  (a Windows junction) and git repositories inside the folder are not copied. They are named once before the run starts, and at the end the receipt says which of them the run changed:
  those cannot be put back, and `ccx undo` and the page's Undo say it again.
- Folders that tools make again are left out without a word: `node_modules`, `.venv`, `venv`, `__pycache__`, `.tox` and
  the caches of mypy, pytest and ruff. An empty folder is not noted. A new file that a `.gitignore` in the folder names stays
  where it is after an undo.
- `snapshots.end` does nothing here. Of a file that a run made larger than 20 MB the text from before is put back.
- A run in a folder that holds ccx's hub leaves out ccx's own records; in the folder of those records none is started.
- ccx never deletes these copies. The receipt says so once when those of a folder pass 500 MB.
- Runs that only read, and folders in a git project, are as before.

### Which jobs changed this file

`ccx show src/app.py` (a file instead of a run id) lists the jobs that changed the file, newest first: what each was asked,
who did it, when, in which runs, and what became of it (put into a branch, still in its own copy, taken back). ccx compares
the file as each run found it with the file as it left it; it does not go by the agent's own list. Experimental, checked
with fake CLIs on Linux only.

- `changed` is `yes` for a run that had a copy of the project to itself and left the file different from how it found it. It
  is `maybe (可能)`, with `why_maybe`, for a run that worked in the project folder itself (you or another program can have been
  at the file meanwhile), when commits that touch the file came into its branch while it was at work or a merge was left open,
  and when only the agent's word is left. With `snapshots.end` on ccx also knows which of those commits the run made itself;
  with it off such a run is a maybe. A text that a run fetched from another branch without committing it or a plain merge
  (`git checkout other -- file`, a squash, a cherry-pick that is not committed) counts as its own change: ccx does not see
  where it came from.
- Runs of which it cannot be told any more (cut off, from before ccx kept copies and cleaned up by git, or given in a folder around
  the project) are named under `not_checked`, those still at work under `still_running`.
- Only jobs that ran through ccx. Your own edits and an app's own conversations are in `git log --follow -- src/app.py`.
- Whole files, not lines. A renamed file has two names: ask for the old one too. A change of its mode alone does not count.
  Of files that git ignores and of ccx's own `.ccx/` it cannot tell, and says so. ccx does not go online for
  this: in a partial clone the answer can be only "maybe" and can miss a run. A run that began in a repository without
  any commit is not found any more once that folder was moved.
- Works for a file that is gone, from a subfolder or a worktree, and in a folder without git where `snapshots.no_git` kept copies.

## Role table: assign once, delegate in one sentence

[中文](features.zh.md#角色表一次指定一句话派活). Roles are opt-in; the shipped `[roles]` is empty. No role flag
means the existing routing and output stay unchanged. Use any simple role name, including `plan`, `build`,
`review`, `test`, `lead`, `fix` or `analyze`:

```toml
[roles]
build = "codex:gpt-6.1-sol:auto"
review = "other:auto:auto"

[roles.defaults.build]
mode = "write"
worktree = true
review = "on"
check = "python -m pytest -q tests/test_parser.py"
```

Put global assignments in `<hub>/ccx/tiers.toml`; `.ccx/roles.toml` uses the same `[roles]` format and overrides
individual assignments for this checkout; its defaults count only where they are stricter (below). Names use letters, digits, `_` or `-`, starting
with a letter. `defaults` is reserved. Supported defaults: `mode`, `worktree`, `review`, `check`; none are enabled
implicitly. Explicit CLI flags win, including `--no-worktree`, `--review off`, `--mode read`, and `--check`.
`--to` naming another agent also releases the role's old model assignment unless `--model` is given.
Argparse's accepted abbreviations (such as `--che`) have the same precedence; `route.explicit_flags` records
their full option names. `roles set/unset` preserve every byte outside role sections, including array tables.
An AI that ccx started cannot run `ccx roles set` or `ccx roles unset`; when the AI you lead with does, the next session's
start tells you.

**A project's file can only make a run stricter.** It comes with the repository, so of `mode`, `review` and `worktree` it
adds only what is at least as strict as your own default, or as ccx without one: `mode = "read"`, a review that is `on`
instead of `auto` or `off`, `worktree = true`. Anything looser is not taken: `ccx roles` lists it under `looser`, and a run
that would have been different says so on stderr and in its receipt. If you do want it, give the option on the command
line or put the default into the hub's file. Which agent and model a role uses may still come from the project.

**Check authority:** a check executes in ccx's host shell, outside the worker's sandbox. Project `check` values
remain visible with their source in `defaults`, but are not adopted automatically. `effective_defaults` keeps
only a global check (if configured); the CLI notice/receipt and UI preview identify the ignored project source.
After reviewing a project command, pass it explicitly with `--check` or put a trusted default in the hub.
Templates include only the effective check. UI confirmation alone does not authorize a project-supplied check.

- `agent:model:effort`: each part may be `auto`. With a named model and `effort=auto`, route the original task
  by the existing rubric/minutes or keyword sizing; use that agent's selected effort (the configured T1–T4
  effort for tier routing), then replace only the model. No rubric flags still uses the existing text heuristic.
  The receipt marks this as “按难度”. Escalation keeps a named role model and raises its effort.
- `model=auto` keeps the ordinary model routing and do-it-yourself advice within the selected agent. A named
  effort overrides its initial effort. Tier-based escalation still advances to the next tier (T1 → T2 changes
  Luna to Sol), rather than pinning the initial model. `auto:auto:auto` uses ordinary routing throughout.
- `other` means a different vendor from the latest `build` run in this checkout, or the configured build agent
  when there is no such run. Build history includes sibling/inside worktrees after removal; role run records
  retain `source_cwd`, and the last executed attempt identifies the builder after a quota fallback, rather than
  its initial dispatch target. `other:auto` is shorthand for `other:auto:auto`. Only installed, quota-eligible
  other-vendor CLIs qualify. If none qualify, use the build vendor with a different configured model and say why
  in the receipt; refuse if no different model/CLI exists. No role bypasses `routing.mode`, budget or autonomy.

```text
ccx roles
ccx roles set build codex:gpt-6.1-terra:auto --project
ccx roles unset build --project
ccx route --role build --b 5 "Implement the parser"
ccx run --role build "Implement the parser"
```

`roles` / `roles show` list the merged values and each source file. `set` / `unset` target the global file unless
`--project` is supplied; unsetting an override reveals the lower-priority assignment. Defaults remain available
for later reuse. Remove assignments at both scopes to turn roles off.

When the merged role table is empty, JSON stays on stdout; stderr adds three copyable `roles set` / `run --role`
examples and a reminder that `--project` saves project-level assignments. Nonempty tables keep their output.

An optional `.ccx/briefs/templates/build.md` can contain `Implement: {task}` and an explicit “Only change” scope.
Only literal `{task}` is substituted, so JSON/code braces survive; a template without it gets the task at its end. A
template that leads out of the project (a link) is not read, and ccx says so. The expanded brief says which file the words
around the task come from and that they cannot ask for more than the task. It includes the project's
`AGENTS.md` path, a scope reminder and the effective check. Explicit `--brief-file` supplies a complete brief and
skips templating. With no template the task is passed unchanged. Templates are sized after the original task is
routed, so their boilerplate does not inflate difficulty.

The UI composer shows one **By role** button per merged role. It prefills `ccx run --role <name>`; preview then
shows the template and defaults. The existing second confirmation, 60-second one-use nonce, 4000-character
limits, same-origin/token checks and `via=ui` audit remain. Changing a role or template invalidates the preview.
`GET /api/roles?project=<server-known-id>` is read-only; change configuration through CLI or the TOML files.

Records and ledger rows carry `role` (null for ordinary runs). Role runs add a first receipt line such as
`角色 build → codex gpt-6.1-sol high（按难度）`. Reports append a role column and role totals only when there are
role runs. `ccx roles --ability` and `GET /api/ability?by_role=1` (or `?role=build`) add role as a fourth optional
ability grouping dimension. They reuse #230's verdict exclusions, medians and Unknown values; workflow seeds
stay separate, with no assigned role. The ability table remains advisory; a user's role assignment takes priority
over its suggestions, and quota eligibility still gates the choice.
Route explanations state the chain **角色 > 配额 > 难度 > 能力表（建议）**. Fixed-model difficulty sizing does not
mark a real task as `no_ab`; an explicit `--no-ab` keeps its existing evaluation exclusion.

### Reference assignments (examples, not shipped configuration)

These are the maintainer's reported workflow observations in the **2026-11-01 P0-16 brief**, not fresh model
evaluations performed for this feature. “Measured” means the listed workflow was used; it does not compare
models on held-out tasks. The role feature itself is checked offline with fake CLIs.

| Role | Assignment | Evidence / source |
|---|---|---|
| lead | `claude:opus:medium` | Measured: coordinating this project; maintainer P0-16 brief, 2026-11-01 |
| build | `codex:gpt-6.1-sol:auto` | Measured: T2/T3 work in [#230](https://github.com/SUPERD6/relayline/pull/230)–[#233](https://github.com/SUPERD6/relayline/pull/233); same brief |
| review | `other:auto:auto` | Measured: Claude's second-round review found real bugs; Codex found P1s in all four 11-01 assignments; same brief, observational reports |
| test | `codex:gpt-6-luna:low` | Measured: T1 workflow; [published measurements](measured.md), same brief |
| fix | `claude:fable:high` | **Unmeasured**: brief reports $10 input / $50 output per 1M tokens and 2× Claude quota; reserve for the final escalation rung; not independently verified here |
| analyze | `codex:gpt-6-astra:medium` | **Unmeasured** workflow. [Official model page](https://developers.openai.com/api/docs/models/gpt-6-astra), checked 2026-11-01: 1,050,000-token context, 128,000 max output |

`gpt-6.1-terra` is an accepted Codex model name; documented prices and verification limits are in
[Measured](measured.md#role-model-source-check-2026-11-01).

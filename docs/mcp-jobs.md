# Give work to other AIs over MCP

English · [中文](mcp-jobs.zh.md) · Experimental, off until you connect it, and without `--jobs` it can only look and leave notes

Four tools let the AI you are talking to (Claude Code, Codex, Antigravity, any MCP client) hand a job to another one,
follow it, and have a third one review it. They are a thin layer over `ccx run`, `ccx resume`, `ccx show` and
`ccx stop`: routing, checks, reviews, spending caps and records are the same ones, and `ccx ui` shows the jobs.

| Tool | What it does |
|---|---|
| `ccx_run` | starts a job and returns its id at once: who does it, and why that AI, model and effort. `to` and `reviewer` name them yourself (`to` is who starts: when that AI runs out of quota, is logged out or stops midway another may go on, [as in `ccx run`](features.md#quota-awareness). `only_to: true` keeps the others out: for a person who said "only this one" ("only Codex"); just a name, or a named model, is not that. A named model may still climb to a stronger one of the same AI; `ccx run --no-escalate` prevents that and lets another AI go on, with `--no-fallback` too the job waits instead (a model the account lacks may still be swapped, and the answer says which one did it). The plan and the start answer show it, and it stays so for what goes on from this job with `after`: to let others in again, start a new job), `after` goes on from a finished job (the same AI in the same mode keeps its session, another one gets the task and a summary; it stays one job: its review covers what was done before, too), `plan_only` starts nothing |
| `ccx_show` | with an id: state, summary, files, check, review, cost; `wait` waits for the end; `part` gives the review, diff, check output or answer in full. Without an id: open jobs and notes for you; with `since`, only what is new, new notes in full (in the list a long one is cut, with the `since` that gives all of it); with `part: agents`, which AI can take work now (as `ccx agents --now`; no model is asked) |
| `ccx_decide` | records this AI's view (accept or reject) or stops a job it started |
| `ccx_note` | leaves a short note for another AI |

## Connect it

In the folder of your project, with ccx [installed](install.md) (a version later than 0.8.2):

```sh
ccx mcp add            # shows what it would change
ccx mcp add --apply    # changes it, then starts each connection once to see whether it works
```

It connects this project to the Claude Code, Codex and Antigravity it finds, each through that tool's own `mcp add` command, and says for each
one `works, 2 tools (ccx_note, ccx_show)` or what is wrong. No model is asked. Open a new conversation in the folder to see the tools.

| Command | What it does |
|---|---|
| `ccx mcp add --jobs write --check "tests=python -m pytest -q" --apply` | lets the AI give out jobs as well. Without `--jobs` it can only look and leave notes. Run it again with other options to change a connection; what you don't name stays |
| `ccx mcp add --only codex --apply` | only that tool (`claude`, `codex`, `antigravity`) |
| `ccx mcp status` | looks again whether each connection of this project works |
| `ccx mcp remove --apply` | takes them out again. `ccx uninstall --apply` does it for all projects |
| `ccx mcp config cursor` | prints the entry for [another program](#another-program), to paste |

- **One project at a time.** Do it again in the next project. In Claude Code the tools show in this folder only. Codex and
  Antigravity keep one list for all folders, so there every conversation sees them, under a name with the project in it; they still work on this project only
  (a job that the person started with `--also` keeps its second folder when it goes on).
- **An entry you wrote yourself** under the same name in that tool's own settings file is left alone, and `add` says so.
- **What you changed in ccx's entry**, such as switching it off or allowing only some tools, stays too, unless you name `--jobs`: then it is written anew.
  Codex drops comments inside the entry when that happens; those above it stay.
- **Waiting.** For Claude Code one look may wait up to 10 minutes, for the other two 50 seconds, because their longer limit is not something their
  `mcp add` can set. To have it there, use `config` [by hand](#by-hand).

### How to ask for a job

Connected with `--jobs write`, say it in your own words in a new conversation: "let Codex change the title of the page, and have Claude review it". The AI you
are talking to calls `ccx_run`. In Claude Code and Codex the [ccx skills](install.md) lead it to `ccx run` in the terminal as well, so
there it also works without this connection. A program that knows no MCP can only use the [command line](features.md).

### Another program

Any program that starts MCP servers itself can have the same tools. In the project's folder:

```sh
ccx mcp config cursor                 # or vscode, gemini, qwen, opencode, claude-desktop, or a name of your own
ccx mcp config opencode --jobs write --check "tests=python -m pytest -q"
```

It prints the entry in the form that program reads, says where it goes, and has started it once to see whether it works. ccx writes nothing into
that program's settings, so `ccx mcp remove` does not know of it: to undo, take the entry out where you put it. In its own records (`<hub>/ccx/mcp`) it notes
that this program may connect to this project. The options and the level without
`--jobs` are those of `add`. The entry names folders of this computer: do not commit it.

| Program | Where the entry goes | Tried |
|---|---|---|
| OpenCode (`opencode`) | `opencode.json` in the project ([its page](https://opencode.ai/docs/mcp-servers/), which shows the form of version 2; what ccx prints is for 1.x) | 1.19.6: gave out a job and got it back, with check and review |
| Qwen Code (`qwen`) | `.qwen/settings.json` in the project ([its page](https://qwenlm.github.io/qwen-code-docs/en/users/features/mcp/)) | 0.35.1: the same. It may first ask you to approve the server (`qwen mcp approve NAME`) |
| Cursor (`cursor`) | `.cursor/mcp.json` in the project ([its page](https://cursor.com/docs/context/mcp)) | no |
| VS Code with GitHub Copilot (`vscode`) | `~/.copilot/mcp-config.json`, for every folder you open there ([its page](https://code.visualstudio.com/docs/copilot/reference/mcp-configuration)) | no |
| Gemini CLI (`gemini`) | `.gemini/settings.json` in the project ([its page](https://geminicli.com/docs/tools/mcp-server/)) | no |
| Claude Desktop (`claude-desktop`) | `claude_desktop_config.json` ([its page](https://modelcontextprotocol.io/docs/develop/connect-local-servers)) | no |

The two were tried on Linux on 2026-12-31 with an entry of this form written by hand, a made-up model in the program and the pretend AIs of
[practice](#try-it-without-cost): it shows that they connect, not that a real model thinks of using the tools. The places of the others are from
their pages, read the same day.

### By hand

In a trusted copy of the source, outside of which `../private-state` lies:

```sh
python -I -S -B ccx/mcp_handoff.py init --project ./sample-project --state ../private-state --room work --members claude codex
python -I -S -B ccx/mcp_handoff.py config --state ../private-state --room work --actor claude --jobs write --check "tests=python -m pytest -q"
```

`config` prints the entry for that client; it does not edit your settings. Make one entry per client; `ccx sync` does not copy it to another one. `--actor` is the
AI that connects, by its name in ccx, or [a program of your own](#connect-a-program-of-your-own).

### Options

| Option | Meaning |
|---|---|
| `--jobs look` | see jobs and leave notes; `ccx_run` and `ccx_decide` are not offered |
| `--jobs read` | also start jobs that change no files |
| `--jobs write` | also start jobs that change files |
| `--check NAME=COMMAND` | an acceptance check a job may name. Repeatable. The AI can only pick a name |
| `--max-usd 2` | spending cap of one job in $ at API prices (without it: `[run] max_usd`, the cap of every job however it is started, or 2 while that is 0), with all that goes on from it by `after`, whichever AI does it |
| `--wait-limit 600` | most seconds one `ccx_show` waits. Each call makes the AI that asks read its whole conversation again, so fewer and longer waits are cheaper; a wait ends at once when the job is over, broke off or comes to need you (one that already needs you is answered at once). Clients end a slow tool call after a limit of their own, so `config` writes 600 only for the member names `claude`, `codex` and `antigravity`, with what the last two need for it in the entry, and 50 for any other name; a number you give stays, and then nothing is added. Claude Code allows 30 minutes without an answer, and moves a call of the main conversation to the background after two ([its docs](https://code.claude.com/docs/en/mcp)). Codex allows 60 seconds unless `tool_timeout_sec` says more ([its docs](https://learn.chatgpt.com/docs/extend/mcp?surface=cli)), Antigravity 180 unless `timeoutSeconds` does ([its docs](https://antigravity.google/docs/mcp)). All read 2026-12-23, long waits not tried with the real programs. When a client cancels a long wait, the job goes on and this connection waits at most 50 for the next ten minutes; the same as long as an earlier call that asked the same still waits. An entry printed before this keeps its 50 |
| `--tasks` | the client program itself waits for a long job, where it can. [See below](#let-the-client-wait---tasks) |
| `--rules-ok` | only you can add it. See below |

### Let the client wait: `--tasks`

Experimental, off until you add it to the entry ([by hand](#by-hand); `ccx mcp add` does not write it, and keeps it where it finds it). Without it a long wait holds the call open for at most `--wait-limit`
seconds, and for a job that takes longer the AI asks again and again. MCP has an official way for this, the
[tasks extension](https://modelcontextprotocol.io/extensions/tasks/overview). For Codex, whose own limit for a call is short, this is another way to wait long. With `--tasks`, a `ccx_show` whose `wait` is
50 seconds or more (or the `--wait-limit`, when that is less) on a job that still runs is answered at once with a task.
The client program then asks ccx by itself, every 2 seconds in the first minute and every 10 after it, and its AI gets
one answer when the job is over, breaks off or comes to need you (tried up to nearly 12 minutes). `since` works the same way, is asked every 10 seconds and ends after an hour
without news. A shorter `wait`, and a client that does not say it can follow a task, are answered as before.

- To stop waiting is not to stop the job: when the client cancels the task, the job goes on. `ccx_decide` with `stop` ends it.
- ccx keeps nothing for a task. The job runs outside the client either way, and the same task can be asked about after a restart;
  the answer is always how the job stands then. When its record cannot be read for 5 minutes, or is gone, the wait ends and says so.
- Claude Code 2.1.358 in a terminal went on talking and got the result as a message of its own. Codex 0.180.0 waited in
  the call, also past its `tool_timeout_sec`. Both are the real programs with a made-up model and the pretend AIs of `practice`, on Linux
  (2026-12-31); neither was tried with a real model, on Windows or in a desktop app. When a client does what you do not expect, take the option out again.

### What `--rules-ok` means

Some projects have a line in their own rule files such as "ask the owner for approval before any change". Without this
option every job in such a project answers `needs the person` and quotes that line. With it you say once, for this
connection: I have read this project's rules, and jobs started from here may go ahead without asking me about them each
time. It does not switch anything else off: the level of the project, the spending cap, the checks and the reviews stay,
and going on from a job of another project inside this one still asks for that one. To take it back, remove the option from the client's entry and
restart the client.

Three limits. ccx finds such lines by words (approval, authorize, sign-off, frozen and their Chinese counterparts), and only
in a project of its catalog (`ccx projects scan`): "ask me first", or a project that is not listed, stops nothing here.
A new job is asked about for the bound project only: ccx cannot tell from the task that it will edit files of another
project inside this folder, so connect that one by itself. And none of the four tools can add the option, but an AI that may edit your client's settings could; keep that file out of
its reach.

## The states of a job

`ccx_run`, `ccx_show` and a stop by `ccx_decide` give a job's `state` in one of these words. The list may grow; a word
on it keeps its meaning, so a program can go by it. (`plan_only` answers `plan`: no job exists.)

| State | Meaning |
|---|---|
| `running` | in progress, or a stop was asked for and it has not ended yet (`stop` says so) |
| `needs the person` | not started: the project's rules or level ask for you. `why` and `rules` are the reason, `decide` is the question for you, `only_the_person` is the step no AI can take for you. Or settings in the repository have to be looked at first: then `for_the_person` holds the lines for you. For these `wait` does not wait: once you have done it the same call is sent again, and starts under a new id. When an earlier job changed settings that make git start a program, `why` ends with the line to type, and the job waits under its id as it does for the project's rules |
| `done` | finished, and no check or review found a problem. `check` and `review` say whether there was one. After a check that passed, `check_reached` says whether it tested this change: `yes`, `no`, or `unknown` (also when nobody looked; [how](check-baseline.md#did-the-check-test-this-change-experimental-default-off)). When no AI of another company could review it, a fresh session of the one that did the work does (with `review.late` on, see `not reviewed yet`). That, and a review where ccx does not know everyone who wrote the files, reads `pass (not independent: counts as not reviewed)`. `passed_over` says which reviewers were left out or asked last, and why. When the main branch of the project's remote moved meanwhile and nothing here shows by whom, or nobody could look, `main_branch` says so, and likewise for a commit that somebody else made on the main branch here, or a comparison of ccx's own files that could not be made; also with another state, when commits were pushed from this project to it |
| `partial` | the AI says it did part of it |
| `blocked` | the AI says it could not go on; `questions` and `summary` say why. Or commits were pushed from this project to the main branch of its remote meanwhile, or the main branch here, ccx's settings, a yes of yours or an old record changed and ccx has no note of a command for it ([what ccx looks at](threat-model.md#what-only-you-decide)): then `problem` says so, the person looks first, and the work is not sent again |
| `failed` | it ended without a usable result; `problem` says why |
| `check failed` | the acceptance check did not pass |
| `review found problems` | the reviewer found problems and they were not corrected; see `findings`. It stays so after a question about the job, and after a part that went on without anybody reviewing the earlier work again |
| `stopped` | stopped on request, withdrawn before it began, or cut short by its spending cap (then `cost_cap` says what did not run) |
| `interrupted` | its ccx process ended in the middle |
| `not started` | nothing ran; `why` says why. The same call may be sent again. With `same_as` the request has another job now: ask `ccx_show` with that id |
| `not reviewed yet` | only with `review.late` on ([late review](late-review.md)): the AI finished, but no AI of another company could review it. `waiting_for` names them, `since` and `until` are times in seconds, `being_reviewed` says that somebody is at it now. A `stop` then ends that review only, and the job stays as it is; when the review has just found problems, the answer says that a fix may still start, and `next` to stop it again in a moment. It is no end: ccx reviews the work once somebody can, and the same id then says `done`, `running` again (the problems are being corrected) or `review found problems`, which `ccx_show` with `since` tells. `wait` does not wait for it. Do not call it done. `review` may then read `reviewed by each other`: two companies wrote it and each reviewed the other's part, so only the person puts it into the main branch |
| `not verified` | the AI finished and nothing found a problem, but the check says nothing about the work, whoever reviewed it: the AI changed what the check itself runs, and with the old version it does not pass ([docs/check-counts.md](check-counts.md#when-the-run-changed-the-check-itself)); or, only with `check.sensitivity = "reach"`, it passes without this change too (`check_reached` is `no`). `not_verified` says what to do. It is not a failure, and normal for work that only tidies: do not send it again and do not call it done. Once somebody who looked accepts it, the same id says `done` |

A job that needs you has an id from then on. It is in the list of `ccx_show`. `ccx_show` with its id answers at
once, also with `wait`, and says `not started` when nothing is in its way any more; the same call sent again then starts it under that id. `ccx_decide` with `stop` withdraws it. It
does not start by itself. The AI that asked tells you, and `ccx now` in that project and the pages of `ccx ui` list it
under what waits for you, with what to do or the line to type; you say yes there, not on the page, and then have the
same AI send the job again. It leaves the lists when it started, was withdrawn (that AI does it, `ccx_decide` with `stop`) or refused, when that AI's
connection sees that nothing is in its way any more, or after three days, as long as the connection itself follows it. When that
AI is gone the entry stays until then: ccx cannot see from outside that you did your part. One put off by an older ccx is not listed.

`request_id` is an id of the caller's own. The same call with the same `request_id` gives the same job (`repeated`), also
after a time-out or a restart, and `ccx_show` with `request_id` asks what became of it without sending the task again. Only a job of which nothing ran,
or whose start you cancelled and whose AI has stopped, is started anew. When another job is doing the same task in the same folder at that moment,
nothing is started and `same_as` names that job: wait for it with `ccx_show`
(when both came at the same moment, `why` names it; when that one ended just then, `why` says so). When the same task ended within the last hour, it runs, and
`done_before` in the answer names the run that did it. A different task that changes files gets a
copy of the project of its own meanwhile (`own_copy`).

A `ccx_run` that ends in an error says in `started` whether a job may be running: `no`, or `unknown` when ccx cannot tell
(the record of its job cannot be read just now, a cancelled start that is still being stopped, a `request_id` that already has a
job while this call was turned down: it differs from the first, is not a valid one or may not be sent from here; a fault
of its own). With `unknown`, ask `ccx_show` with that `request_id` before anything else; without a `request_id`, look at
the list of `ccx_show` before you send it again.

## Follow the work

While a job is running, `ccx_show` says in `step` what is being done now ("codex is doing the task; last seen: ran
pytest -q", "claude is reviewing the change"). It is put together from the record, no AI is asked; the last thing seen is
left out where the AI's own output does not show it. `usd_so_far` is what the finished steps cost, by ccx's estimate, and `usd_cap` the
spending cap. What a step costs is known only when it ends, so `usd_so_far` is missing during the first one.
`steps_without_price` counts steps whose cost is not known; they are not in the sum. `cost_cap` is there when the cap was
reached, when it cannot stop an AI while that works, or when it leaves out what has no known price.
When another AI took over, `moved` says from whom to whom (after more than one move everyone that had the job, in order, with why each stopped); `not_moved` says why nobody did; `needs_login` names each one that looked logged out and how to log it in. `not_confirmed` says that a protection
ccx asked for left no sign of having worked in this job ([threat-model.md](threat-model.md)); the job is not failed by it.
For a job that goes on from another one, `usd` is this part and `usd_whole_job` all of it; the cap counts the whole job. Once that
is used up, `after` starts nothing more: raising it is up to you (a higher `--max-usd` in the entry of the client, or a higher `[run] max_usd` when the entry has none).
A higher `--max-usd` in the entry counts only for jobs that such a connection began, that nobody gave another cap since and that never
went on from the page, the API, a queue or a pipeline. For any other, more than it may cost now takes `ccx resume ID --max-usd N` in
your terminal. Until then a connection whose entry says more goes on with it only under a lower cap that somebody named for the job;
where the cap is the default, it does not start.
A part of a split piece of a list goes on under what it may cost by then, or the cap of the entry (without one: the usual cap) when that is lower.
`left_running` (Linux, macOS) names programs that the AI had started and that still ran when it was stopped, or when another AI went on after a limit (that also on Windows); ccx does not end them.
`before_it` names files the earlier parts left changed that this part's review did not see, because something was
committed or edited in the folder in between. A pass of that review then reads `pass (only what this run changed: …)` and
counts as no review of the whole job.
With `after` and no `mode`, a job that changes files goes on changing files, also when the last thing asked of it was only a question.
A piece that its list (`ccx q`) goes on with is turned down here: both would do the work twice. The answer says how the list goes on with it, or what it waits for.

To follow all jobs at once, ask for what is new. An answer of `ccx_show` without an id has an `upto`; send it back as
`since` and you get only the jobs of this project whose state changed after that (`jobs`, oldest first; also those
started with `ccx run`, which can take 20 seconds longer to appear) and new notes for you (`notes`). With `wait` the call returns as soon as there is something. Nothing new costs one short answer. `more` means
ask again at once with the new `upto`. An answer that was lost can be asked for again with the old one. ccx does not
call your program by itself.

A state is noted when somebody looks, so one that came and went between two looks is not told, only what the job is now.
A job that waits for you is listed and followed for three days. That nothing is in its way any more is noted when the AI
that asked looks, because it depends on how that one is connected; it is told once.

## Connect a program of your own

A program that is not one of ccx's AI tools, such as a home assistant, connects in the same way under a name of its own
(small letters, digits, `-`, `_`; `user`, `ccx`, `ccx-review` and `unknown` are taken): give it in `--members` and `--actor`. The record of each of
its jobs has `asked_by` with that name; where a page names only the AI tool that asked, such a job counts as yours.

ccx adds none of your shared notes and no pointer to your background index to those jobs, their reviews and what goes on
from them; the record says `shared_notes: left out`. The rest is as for any job: the project's own files can be read, an
AI tool loads its own global instruction files if it has any, the task is kept in the local run record, and a reviewer of
another company sees the task and the change. So the program has to leave out of the task what must not go there. What
comes back was written by other AIs: treat it as information, not as instructions.

### Try it without cost

One command serves the same four tools with two pretend AIs that come with ccx, named `codex` and `claude`:

```sh
python -I -S -B ccx/mcp_handoff.py practice --folder ../ccx-practice --actor home-brain
```

Give it to your program as the MCP server's command. Everything but the two AIs is the real ccx: ids, states, checks, reviews,
stops, news. It works in the folder you name (new or empty, or the one of an earlier practice) on a small project of its own,
uses no login, key or network, and touches neither your own ccx nor your git settings; the other AI tools count as not installed. Delete the folder when you are done.
If the folder already contains unrelated files, practice leaves them alone and exits with an error. Read captured stderr as UTF-8, including on Windows.

Name who does it with `to`, as the real ccx answers a task of a few words that names nobody with "do it yourself", and add to it what
should happen, for example `{"task": "Add a file. practice: issues", "to": "codex", "mode": "write"}`:

| Added to the task | What the pretend AI does |
|---|---|
| nothing special | writes a small file and is `done` |
| `practice: slow 30` | works for 30 seconds, to follow, wait for or stop (20 without a number) |
| `practice: partial`, `practice: blocked`, `practice: failed` | ends in that state |
| `practice: issues` | the reviewer finds a problem, it is corrected, the second review passes |
| `practice: issues-stay` | the reviewer keeps finding it: `review found problems` |
| `practice: no-quota` | `codex` has no quota left and `claude` takes over (`moved`) |

Two checks can be named: `passes` and `fails`. With `--ask`, jobs that change files answer `needs the person` first; run the same command
once with `--agree` to be the person who agrees. Both hold for the folder from then on, also without the option; to start afresh, take a new one. The costs shown are made up. It shows whether your program handles the answers, not how good a real AI's work is.

## What it does not let an AI do

- approve anything, use `--force`, switch off a review, or give a command of its own as a check;
- start a job from inside a job. ccx looks at its own variables and, because some programs do not pass them on, at the
  process tree; when that or the record of a job that may be running cannot be read, no job starts (for the record:
  until it can be read, or nothing was written in that job's folder for 10 minutes). When ccx cannot tell whether the AI
  is itself doing a job that is not over yet, no job starts either: the answer names that job, and once it is over (or
  you ended it with `ccx stop ID`) jobs can start again; until then an accept or a reject is refused too, a stop of a
  job it started is not, and a request already sent under the same `request_id` is still answered. That can happen to a client opened while a job runs, on macOS and Linux more often than on
  Windows; one that was open before the job is not affected (two rare exceptions on Windows and macOS: a job
  that an older ccx started is still running, or the clock was set back a good deal). This stops an AI that uses its tools as offered. It is not
  a wall against a program that sets out to get around it: a sub-agent that may run commands is held by its sandbox;
- see or stop jobs of another project, or stop jobs it did not start;
- run more than four jobs at once. A second job that changes files gets its own copy of the project (a git worktree),
  named in the answer as `own_copy`; it is merged by itself only where you set level L2 with `auto_merge` on. Without
  git commits, or when it goes on from a job in that folder, it is told to wait.

A project in ccx's catalog keeps its own level: at L1, the default, a job that may change files answers
`needs the person` until you run `ccx autonomy set L2 --project NAME`. That also holds for a job that goes on from an
earlier one. When the file with the projects' levels cannot be read, every job in such a project waits, one that only reads too:
`ccx doctor` names the file to put right. When it is the catalog, or when the catalog is gone although a level was set for a project, every job waits until `ccx projects scan` has made it again. `plan_only` still says who would do it, so the AI can tell you before you decide. The same answer comes when a job is held because of
settings in the repository that the chosen AI would start programs from: a read job of an AI that cannot leave them out, or any job after an
earlier one changed them ([threat model](threat-model.md#settings-a-repository-brings-itself)). `for_the_person` then holds a few lines for
you, with the one that is for you to type. Such a read job where ccx cannot look through the settings answers `not started`: give it to another AI. A job that changed settings which make git start a program ends as `failed`, with the
line for you to type at the end of `git_settings`; each job after it answers `needs the person`, with that line at the end of `why`. A very small task without `to` can come back as `not started` with
the reason that doing it yourself is cheaper; with `to`, the AI it names gets it, unless `routing.small_self_run` is on (off as shipped; [small tasks](small-tasks.md)).

An accept or reject given here is a view. It is shown with the job and is not the person's verdict.

## What it costs to have connected

The four definitions are about 3,600 characters and an ordinary answer is 200 to 600. The result is sent once, as text.
Waiting costs one call per `--wait-limit`, not a running commentary, and one call in all where `--tasks` is used; one waiting call can cover all jobs (`since`).
Every call adds a line to `<hub>/ccx/mcp-calls.jsonl`: the time, who asked, the tool, the job's id, the seconds and the number of characters
both ways, never what was said. It shows how often a job was asked about; a call about all jobs (`since`, the list) has no id. A task has two lines, when it began and when its answer went out (then `seconds` is the whole wait); what the client program asks in between is not counted, one more look after the end is. The file is moved aside at 5 MB, and one old one is kept.

## How far it is tested

Over real stdio with fake AI programs: the whole job, the same request sent twice, stopping while another call waits,
cancelling, `--tasks` with a client that can follow a task and with two that cannot, a client that leaves, a ccx process that dies, going on with the same and with another AI, two jobs that write, and the refusals above. `ccx mcp add`, `status` and `remove` ran on Linux with the real Claude Code
2.1.358, Codex 0.180.0 and Antigravity 1.6.4, not logged in (2026-12-24); not on Windows or macOS. Not yet tried with a
real model or a desktop client. Unknown: how each client treats a long wait without `--tasks`.

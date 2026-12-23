# Give work to other AIs over MCP

English · [中文](mcp-jobs.zh.md) · Experimental, off until you connect it with `--jobs`

Four tools let the AI you are talking to (Claude Code, Codex, Antigravity, any MCP client) hand a job to another one,
follow it, and have a third one review it. They are a thin layer over `ccx run`, `ccx resume`, `ccx show` and
`ccx stop`: routing, checks, reviews, spending caps and records are the same ones, and `ccx ui` shows the jobs.

| Tool | What it does |
|---|---|
| `ccx_run` | starts a job and returns its id at once: who does it, and why that AI, model and effort. `to` and `reviewer` name them yourself, `after` goes on from a finished job (the same AI in the same mode keeps its session, another one gets a summary), `plan_only` starts nothing |
| `ccx_show` | with an id: state, summary, files, check, review, cost; `wait` waits for the end; `part` gives the review, diff, check output or answer in full. Without an id: open jobs and notes for you; with `part: agents`, which AI can take work now (as `ccx agents --now`; no model is asked) |
| `ccx_decide` | records this AI's view (accept or reject) or stops a job it started |
| `ccx_note` | leaves a short note for another AI |

## Connect it

In a trusted copy of the source, outside of which `../private-state` lies:

```sh
python -I -S -B ccx/mcp_handoff.py init --project ./sample-project --state ../private-state --room work --members claude codex
python -I -S -B ccx/mcp_handoff.py config --state ../private-state --room work --actor claude --jobs write --check "tests=python -m pytest -q"
```

`config` prints the entry for that client; it does not edit your settings. Make one entry per client. `--actor` is the
AI that connects, by its name in ccx.

| Option | Meaning |
|---|---|
| `--jobs look` | see jobs and leave notes; `ccx_run` and `ccx_decide` are not offered |
| `--jobs read` | also start jobs that change no files |
| `--jobs write` | also start jobs that change files |
| `--check NAME=COMMAND` | an acceptance check a job may name. Repeatable. The AI can only pick a name |
| `--max-usd 2` | spending cap of one job |
| `--wait-limit 50` | most seconds one `ccx_show` waits. Clients end a slow tool call after a limit of their own. Claude Code's is 30 minutes without an answer ([its docs](https://code.claude.com/docs/en/mcp), read 2026-12-22), so 600 should do there and saves calls (not tried); Codex's documented default is 60 seconds (`tool_timeout_sec`, [its docs](https://developers.openai.com/codex/mcp)) and Antigravity's 180 (`timeoutSeconds`, [its docs](https://antigravity.google/docs/mcp)), so 50 fits both |
| `--rules-ok` | only you can add it. See below |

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

## What it does not let an AI do

- approve anything, use `--force`, switch off a review, or give a command of its own as a check;
- start a job from inside a job. ccx looks at its own variables and, because some programs do not pass them on, at the
  process tree; when that or the record of a job that may be running cannot be read, no job starts (for the record:
  until it can be read, or nothing was written in that job's folder for 10 minutes). When ccx cannot tell whether the AI
  is itself doing a job that is not over yet, no job starts either: the answer names that job, and once it is over (or
  you ended it with `ccx stop ID`) jobs can start again; until then an accept or a reject is refused too, a stop of a
  job it started is not. That can happen to a client opened while a job runs, on macOS and Linux more often than on
  Windows; one that was open before the job is not affected (two rare exceptions on Windows and macOS: a job
  that an older ccx started is still running, or the clock was set back a good deal). This stops an AI that uses its tools as offered. It is not
  a wall against a program that sets out to get around it: a sub-agent that may run commands is held by its sandbox;
- see or stop jobs of another project, or stop jobs it did not start;
- run more than four jobs at once. A second job that changes files gets its own copy of the project (a git worktree),
  named in the answer as `own_copy`; it is merged by itself only where you set level L2 with `auto_merge` on. Without
  git commits, or when it goes on from a job in that folder, it is told to wait.

A project in ccx's catalog keeps its own level: at L1, the default, a job that may change files answers
`needs the person` until you run `ccx autonomy set L2 --project NAME`. That also holds for a job that goes on from an
earlier one. `plan_only` still says who would do it, so the AI can tell you before you decide. The same answer comes when a job is held because of
settings in the repository that the chosen AI would start programs from: a read job of an AI that cannot leave them out, or any job after an
earlier one changed them ([threat model](threat-model.md#settings-a-repository-brings-itself)). `for_the_person` then holds a few lines for
you, with the one that is for you to type. Such a read job where ccx cannot look through the settings answers `not started`: give it to another AI. A job that changed settings which make git start a program is held the same way; the
line to type is then at the end of `git_settings`, or of `why` for the jobs after it. A small task can come back as `not started` with
the reason that doing it yourself is cheaper.

An accept or reject given here is a view. It is shown with the job and is not the person's verdict.

## What it costs to have connected

The four definitions are about 3,300 characters and an ordinary answer is 200 to 600. The result is sent once, as text.
Waiting costs one call per `--wait-limit`, not a running commentary.

## How far it is tested

Over real stdio with fake AI programs: the whole job, the same request sent twice, stopping while another call waits,
cancelling, a client that leaves, a ccx process that dies, going on with the same and with another AI, two jobs that write, and the refusals above. Not yet tried with a
real model or a desktop client. Unknown: how each client treats a long wait.

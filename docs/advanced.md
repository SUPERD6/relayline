# Advanced: every command and switch on one page

English · [中文](advanced.zh.md) · back to the [README](../README.md) · only the everyday ones: [settings](settings.md)

The README and `ccx -h` show the short path: install, `ccx setup`, `ccx run`, `ccx show`. Everything else
is here. **Nothing was removed**: each command, option and config key below still works as before; they are only
kept off the default path. The contents of this page come from `python ccx.py -h`, each command's `-h` and
`config/tiers.toml` (ccx 0.8.2); when they disagree with this page, they win.

## How to read the labels

| Label | Meaning |
|---|---|
| **Measured** | the option or its default has a published measurement; the source is linked or named |
| **Experimental** | shipped, off by default or on without a real-run test (the effect is Unknown or only partly measured) |
| **Measured, not recommended** | measured, and the candidate did not clear its gate (or the evidence is Unknown); kept for reproduction |
| **Shipped** | ordinary plumbing or a convenience; no claim about its effect is made. A path that calls a real service or CLI but has never run against one (only fake CLIs, replayed samples or not run live) is **Experimental** instead, as in the "fake only" and "not verified" lists of [STATUS](STATUS.md); a row that is mostly shipped says which part is Experimental. Local plumbing that calls no external service (reports, summaries, `--dry-run`, worktree base, output format, readiness check) stays Shipped even where STATUS lists it as engineering-only |

Pass/Fail words follow [Features, "Experimental, measured, not recommended"](features.md#experimental-measured-not-recommended)
and [Measured](measured.md). They are historical results on older code, not a test of today's main.

## Where things are set

- `ccx -h`: the everyday commands. `ccx advanced` (same as `ccx -h --all`): every group. `ccx dev`: the developer
  commands (`ccx dev trial` is `ccx trial`). `ccx <command> -h`: one command in full. `ccx --version`.
- `ccx config list | get | set <key> <value>` changes the keys in the tables below and writes your personal config
  (`~/.ccx/config.toml`, or the file `CCX_CONFIG` names). Defaults are in `config/tiers.toml`; the same structure in
  `<hub>/ccx/tiers.toml` overrides only the keys you write there. Keys that `config set` does not know (the tier table,
  role table, providers, `[review] also` ...) are edited in that file.
- Project settings: `.ccx/` in the project (`ccx project init`), `.ccx/roles.toml` for roles (its defaults can only be
  stricter than yours), `.ccx/autonomy.toml` (a project can only lower the autonomy level).

## Commands

### Everyday (shown by `ccx -h`)

| Command | What it is for | Label |
|---|---|---|
| `setup` | guided first run: check, hub, init, sync (asks first), doctor, selftest. `--yes`, `--hub` | Shipped |
| `doctor` | check installs, logins and wiring. `--verbose`, `--codex-lead`, `--person-check` ([Windows Hello](grants.md#person-check-windows-hello), experimental), `--backfill-kinds` (one-off, see below) | Shipped |
| `doctor --self-check [AGENT]` | run Claude Code and Codex against a pretend service on this computer: options, answers, read-only limit; no login, no quota | Experimental |
| `doctor --codex-rule` | print a rule that lets a sandboxed Codex lead run ccx outside its sandbox | Experimental (not yet checked on a real run) |
| `run` | delegate one task to the other agent (all options below) | Measured: see [Measured](measured.md) |
| `show` | show a run: `--full`, `--wait [SECONDS]`, `--any` for several ids | Shipped |
| `resume` | follow up in the same sub-session. `--bg --wait`, `--env-fixed`, `--model --effort`, `--review`, `--reviewer`, `--check`, `--tier`, `--no-escalate`, `--no-fallback`, `--budget`, `--max-usd`, `--max-tokens`, `--namecheck`, `--from`, `--brief-file`, `--image`, `--user-task-file`. A run keeps its recorded sub-agent setting, budget, `--no-escalate` and `--context off`. Change them with `--subagents auto\|off\|N` (`--no-subagents` means off, only native Codex gets the number, Claude gets on/off), `--budget USD`, `--auto-escalate` (restore the configured policy) or `--context auto\|on\|off` (the lead's recent work is shared only when starting a new session). | Shipped. Keeping and changing these limits on manual resumes is experimental (fake CLIs only). |
| `stop` | stop a running delegation (its whole process tree). `--wait`. A run counts as stopped only when its process is confirmed gone; otherwise `status: stop_unknown`, exit 2, with what to check next (#1340). `--abandon`: stop tracking the run, recorded as `abandoned`. An agent whose process ID is recorded keeps running; one without a recorded ID is cancelled or ended (experimental, fake CLIs only) | Shipped |
| `undo` | put back the files a write run changed, or take its accepted work out of the project; a dry run unless `--apply`; `--wrong` also records a verdict; `--piece` for a merged batch run; `--apply` in the run's copy is refused while the run, or a run that goes on from it, is running (`ccx stop` it first; the dry run still works and says so; #888) | Shipped |
| `ui` | live page: opens the [chat page](chat-page.md) (experimental): `--project`, `--no-open`, `--port`, `--window` for a window of its own, `--icon` for a desktop icon on Windows, `--chat --demo` for made-up data. `--overview` opens the overview, which is also behind the chat page's button; `--days`, `--export FILE`, `--demo` and `--keep` are about it; `--workbench` opens the [workbench](workbench.md) instead, where a reply, an accept or a return is previewed, then written on a second click (experimental) | Shipped (`--workbench`: experimental) |

### Memory and context

| Command | What it is for | Label |
|---|---|---|
| `mem` | shared memory: `add`, `verify`, `search`, `stale`, `delta`, `show`, `status`, `compact`, `kinds`, `report`, `suggest`, `suggestions`, `accept`, `reject` | Shipped; the note-following effect is Measured ([seven-cores A/B](research/2026-10-24-seven-cores-ab.md) §2.1: 9/9 vs 0/9, 3 tasks; hub memory through start hooks not tested) |
| `handoff` | pass the baton to the other lead: `--to` (required), `--by`, `--file`, `--next`, `--title`, `--from-transcript` (builds it from the old session file; with `--session`, `--skip-session`, `--no-model`, `--max-chars`), `--unfinished` (read-only: lists every piece of work that stopped mid-task in this folder in the last 72 h), `--cwd`; `--minutes`, `--difficulty`, `--risk` only with `lead.model_by_task` | Shipped |
| `ctx` | per-project context file every sub-agent reads: `show`, `add`; to create it use `project init` (`ctx init` does the same and is not recommended) | Shipped |
| `project` | the project layer (`.ccx/`): `init`, `status`, `compact` | Shipped |
| `fresh` | hand a long conversation to a fresh one of the same tool: `--as`, `--session`, `--note`, `--no-model`, `--max-chars`, `--launch`; `--minutes`, `--b`, `--risk` only with `lead.model_by_task` | Shipped; the model-by-task part is Measured, not recommended (Unknown) |
| `inbox` | not recommended (give the session the file's path instead): keep a file or an email the user gave you in `.ccx/inbox` with one journal line: `--file`, `--name`, `--by` | Shipped |
| `skills` | `find` (search the shared library), `install` (`--apply`, `--replace`), `stats`; `antigravity on`, `off` (`--apply`): [the skill for Antigravity](install.md#give-work-out-from-antigravity) | Shipped; `antigravity` Experimental (real `agy` on Linux with stand-in models) |

### Accounting and reports

| Command | What it is for | Label |
|---|---|---|
| `verify` | record your verdict (`--ok 1/0`, `--note`, `--reason`, `--dismiss`); the spot-check and sweep options are below | Shipped |
| `stats` | tokens and time per agent and tier: `--summary`, `--days` | Shipped |
| `report` | static HTML dashboard; `--days`, `--out`, `--no-lead`, `--publish`, `--include-evals`; `--daily [DAY]` (+ `--tz`, `--quota-events`, `--quota-workspace`, `--quota-split`, `--real-use`) writes one Markdown page for a day | Shipped; a saving is shown only after `ccx trial` measured one |
| `quota` | subscription quota by pace: `--probe`, `--refresh`, `--backfill` | Shipped (probe display); routing on the readings Experimental (fake CLIs and replayed samples only) |
| `lead` | what each turn of your lead re-reads: `--breakdown`, `--cache`, `--suggest`, `--hours`, `--limit`, `--session`; `--hint`, `--threshold`, `--as` are for hooks | Shipped |

### Between agents (open sessions call these)

| Command | What it is for | Label |
|---|---|---|
| `peek` | read-only look at another tool's open session in this project (`--session`, `--turns`, `--max-chars`, `--json`, `--cwd`) | Shipped |
| `board` | unread board messages: `--as`, `--thread`, `--all`, `--limit`, `--peek`, `--init`, `--sync`, `--force`, `--cwd` | Shipped |
| `say` | write to other open sessions: `--to`, `--file`, `--thread`, `--from`, `--now`, `--codex-thread`, `--wait`, `--resume`, `--cwd` | Shipped; `--now` in the Codex desktop app Experimental (not run live) |
| `reply` | answer one board message: `--file`, `--from`, `--cwd` | Shipped |

### Advanced (work queue, hub, several projects, wiring)

| Command | What it is for | Label |
|---|---|---|
| `q` | the project's work queue: `add`, `hold`, `decide`, `ls`, `tree`, `budget`, `done`, `accept`, `run`, `resume` | Shipped. Queue questions and execution (`hold`, `decide`, `run`, `resume`, `accept`) are experimental (fake CLIs only). |
| `init` | create the shared hub: `--hub`, `--snapshot`, `--external-sync`, `--force` | Shipped |
| `projects` | the catalog of your projects: `scan` (`--root`), `show` | Shipped |
| `where` | which project a sentence is about: `--limit` | Shipped |
| `intake` | not recommended (give the lead session the issue link instead): tasks you file as issues in a PRIVATE GitHub repository: `status`, `list`, `pull`, `ask`, `done` (`--pr`, `--branch`, `--cost`, `--unverified`, `--close`) | Experimental (needs `intake.github`; not verified against a real repository) |
| `sync` | link skills, memory, hooks and MCP into both tools, and on Windows add a `ccx` for Git Bash where only a `ccx.cmd` is on PATH (`command`); dry run unless `--apply`; `--only skills,memory,hooks,mcp,command` | Shipped |
| `config` | `set`, `get`, `list` | Shipped |
| `mcp add`, `mcp status`, `mcp remove`, `mcp config` | connect the project of this folder to the Claude Code, Codex and Antigravity installed here over MCP, through each tool's own command, and look whether it works; `config NAME` prints the entry for another program; dry run unless `--apply`; `--jobs look` (default), `read` or `write`, `--check NAME=COMMAND`, `--max-usd` ([guide](mcp-jobs.md#connect-it)) | Experimental |
| `uninstall` | remove ccx hooks and blocks and the skill links `ccx sync`, `ccx skills install` and `ccx skills antigravity` made and the MCP servers `ccx sync` and `ccx mcp add` added; what was changed since, or has no record, stays and is named. It deletes no records: the end lists what is still there (your hub, copies of settings, `.ccx` folders in projects, the program), where, and how to remove it; dry run unless `--apply` | Shipped |
| `repair` | re-count ledger rows written before a counting fix; dry run unless `--apply` | Shipped |
| `agents` | each agent CLI: vendor, abilities, tested version | Shipped |
| `models` | which model each tool runs; `use MODEL --for OLD` (`--agent`), `back` (`--agent`), `--check` (ask the tools for new ones), `--json`: [details](features.md#tiers-configtierstoml-override-in-hubccxtierstoml) | Experimental (engineering checks only) |
| `ability` | (`set` not recommended: it does not steer routing, pick with `run --to` / `--model`) task-specific model evidence and your preferences: `show`, `rebuild`, `set VENDOR.MODEL TASK prefer\|avoid\|clear`, `--json`; advisory only | Shipped (preferences do not steer routing yet) |
| `roles` | opt-in role assignments: `show`, `set`, `unset`, `--cwd`, `--project`, `--ability` | Experimental (fake CLIs only); empty by default |
| `relay` | quota handoff: `capture` and `continue` (`capture`: `--hook`, `--source`, `--session-id`, `--goal`, `--progress`, `--next-step`, `--check`; `continue`: `--to`, `--budget-seconds`, `--old-stopped`, `--launch`, `--force-unconfirmed`, `--check`, `--use-packet-check`, `--check-timeout-seconds`; both: `--cwd`, `--git-timeout-seconds`) | Experimental, opt-in; not recommended: use `ccx run --carry-on` instead (see [relay](relay.md)) |
| `ask` | quick read-only second opinion (`--to`, `--from`, `--cwd`, `--brief-file`, `--model`, `--effort`, `--no-fallback`: hard pin, no model swap and no other vendor, it stops with an error instead) | Shipped |
| `now` | show open work in this project, read-only | Experimental |
| `held` | what ccx stopped until a person has looked, and where to look; `--ok`: you looked, it goes on (for a person in a terminal, [how far that is checked](threat-model.md#settings-a-repository-brings-itself)). `--kind`, a folder: only that; `--lang zh\|en`: the language it asks in | Shipped |
| `walk` | go through a changed page's steps in a browser before the review, a picture of each: `set --start CMD --url ADDRESS` (for a person in a terminal), `off`, `show RUN`; nothing: how it is set here. Needs Playwright next to ccx ([walk.md](walk.md)) | Experimental, off until set |
| `demo` | the overview of `ccx ui` on made-up data, no account needed: `--no-open`, `--port`, `--export`, `--dir`, `--keep`, `--workbench` (experimental) | Shipped |

`ccx q run` and `ccx q resume` check `[run] max_usd` again when marking each piece as running and when saving a
shared cap for split work. For example, if you lower the default from $10 to $5 while the first piece runs, the
next piece without its own cap gets $5. A command with `--max-usd 8` that was allowed only because it lowered
the old default skips that piece. Run the command again to authorize the increase. If the piece had already begun
with $8, it goes on with $8 then, also if you lower the default only after typing the command again. A piece already running
keeps its cap. Changing the default leaves explicit caps in place. A lower cap you give the list also limits
parts with their own cap, even if their old cap was 0 (unlimited). If another part prevents the list cap from
being saved, ccx skips any part that would exceed it.

The queue counts charges recorded during routing. A piece at its spending cap becomes `blocked` and can continue
with `ccx q run --retry ID --max-usd N`. A part waiting for another part to release reserved money stays pending.
Starting a piece requires a file lock on the hub's `settings.lock`, even without `--max-usd`. If the lock is
unavailable, no attempt is charged. Retry once the hub is writable and its file system supports locking.

`ccx q hold q1 --question "Keep the old parser?" --options yes,no` pauses that piece until answered.
Omit `--options` for free text. `q ls`, `q run` and `ccx ui` show the question. Use its ID in
`ccx q decide q1.1 --answer yes`. The first answer stays. A repeat succeeds and a change fails with
`answer_conflict`. Run `ccx q run` again to send the question and answer when the piece is ready.
While the question is open, even `ccx q done q1 --ok 0` is refused. Answer with `q decide` before using `q done`.

`ccx q nod` is one yes to every piece that is open now, and to the parts one of them is split into. `ccx q run --bg` then
works through them without asking again, also when it is started again after a restart. A piece that fails is tried again
with a note of what was tried: with a yes or without, an AI is called for it at most `defaults.queue_failure_limit` times (3), and not again after
the same error twice running. Each round of an AI counts, also that of a stronger model or of another company's inside one run, and one that had
ended when ccx was gone (its check is then run before anyone is called again, and when it passes, only the review that was due is still made:
no AI writes the piece a second time. That needs the files to be as that AI left them, a project in git, and a check whose script that AI did not change). One stopped by a limit or a login
does not (one that failed before it in the same run does), nor one that was cut off or stopped in the middle or that asks you something, nor one whose model is not to be had when another one then took over in the same run, and the round that answers a review belongs to the try it corrects. One that lacks something only you know asks: the question shows wherever a question does, the other pieces go on,
and once you answered (on the page or with `ccx q decide`) it goes on in the same conversation; no stronger model is asked to finish it instead.
Work that goes on in its conversation, and the last try, never fall back to a weaker model than the one it had climbed to.
A list that you started and that came to its end by itself, because all that is left waits for an answer or for a review that comes
later (`review.late`), or that may not change files here until you say so (`ccx held FOLDER --kind first --ok`; a yes given on the page or to a `ccx run` does not start it), starts `ccx q run` itself when that is there, with the `--max-usd`, `--max` and `--lanes` you started it with.
Not one that you stopped, ran with `--once`, or whose window was closed, nor where a piece is or may be billed per token.
Pieces that change files and have to share the project folder (it has uncommitted changes, or is not in git) take turns, with a yes or without;
under a yes none of them runs beside a piece that only reads and has a check. A
usage limit counts as no try, with a yes or without. Under a yes, a piece that names a tool whose plan is nearly used up (past `quota.avoid_above`,
80% as shipped) and would then go on, or may go on, for money begins on another tool, as it would go on there after a limit in the middle; its receipt says who was passed over (`passed_over`).
When nobody else can take it either, `ccx q ls` says which limit it waits for and until when. Under a yes, a piece that writes does not wait until the one before it is accepted, if that one was done in a copy of its own, its check passed
and an AI of another vendor reviewed it and found nothing (or two wrote it and each found nothing in what the other wrote, [late review](late-review.md#in-a-list-you-said-yes-to)): it begins in a new copy that already holds that work (of several pieces, all of it joined), and
`ccx q ls` writes `built on q1, lands after` in its line. `ccx q accept --all-ready` then takes them in order, in one go; a later one never without
the one it was built on. So when you turn the earlier one down, what was built on it cannot be accepted either: it has to be done again, unless the earlier one is put right in its own copy (`ccx resume`) and accepted.
Still waited for: a piece with no check, no review, or one by its own vendor only, with findings, "not verified", judged wrong, changed since, or one that changes the same place as
another that is needed too. A piece that others wait for is therefore always reviewed, also when its change alone would not have asked for it: one more AI call at least, and when that finds something a round of repair and a second review.
What was done before your yes counts too: a new `ccx q nod` in the middle of a list goes by the finished pieces as they are then (`goes_on_from` in its answer). Not with `--gate`, `[worktree] base = "upstream"`, from a piece that shares its session with another one (`--lanes`), nor for a piece that
only reads or names a branch (`from_branch`). The answer of `ccx q run` says in `list` when to run it again (`next`: `now`, `at` a time, `no`; and `why`). A piece you add or change
later, and everything after a `ccx stop` on the batch, waits for a new `ccx q nod`; `ccx q nod --off` takes the yes back, and
the queue runs whatever is ready again. `ccx stop --all` stops the batches that run at that moment: one that waited
keeps its yes and goes on with your next `ccx q run` after `ccx stop --lift`. Where no AI may change files yet, the answer of `ccx q nod` says so at once (`first_change`), with the line you type; until then only the pieces that read are done. A piece whose review was due but could not
be made (every reviewer at its limit) is shown as `not reviewed: ...` by `ccx q ls` and by `ccx q accept`; it can still be accepted. Not part of it: landing in the main branch, a higher cap, deleting, and, in a project
at L0, changing files. With `run.go_on`, ccx starts `ccx q run` again itself ([go-on.md](go-on.md)). Experimental: run
with fake CLIs only.

### Maintenance (`ccx -h --all` lists names only)

| Command | What it is for | Label |
|---|---|---|
| `task` | `status`, `resume` (`--same`, `--from`) a checkpointed task | Shipped |
| `send` | usually use `say --to codex --now`; also: push into one chosen Codex conversation: `--to codex`, `--thread`, `--list`, `--wait`, `--force`. `say --now` keeps the message on the board, pushes it wrapped as a board message (data to the receiver) and is held to the machine-turn limit when an agent writes it; `send` pushes the text as is, with no board entry. In the Codex desktop app `say --now` is Experimental (not verified): use `send` to reach a desktop app window | Shipped |
| `plan` | task-split: `size`, `check`, `template`, `record`, `show` | Shipped |
| `batch` | run a plan file: `--lanes N`, `--merge`, `--no-merge`, `--force`, `--approved` (after your yes, at L0), `--from` | Shipped; `--merge` Experimental, `--lanes` Measured, not recommended as a default |
| `route` | which agent, model and effort would take a task, and whether to delegate at all: who, why and about how much; `--full` prints every field | Shipped |
| `propose` | the same, as an offer for the person to accept (`--no`, `--stats`, `--days`) | Shipped |
| `way` | one task, one or two builders: `--with`, `--check`, `--yes` (about twice the cost), `--dry-run`, `--stats`, `--days`, `--include-evals`, `--risk`, `--kind`, `--label`, `--brief-file`, `--cwd`, `--from`, `--force`. Result: `usd` adds up the listed steps; when ccx also started runs that are not steps (a review, the round before a review fix), `cost_chain.ae_usd` is the whole task (`missing_cost_n` there: attempts that used tokens or ran and reported no usage, and have no known price, so the figure is a floor; an attempt that never started, or that the service refused on the spot (quota, auth) with no usage, is not counted; a null `ae_usd` always comes with a count of at least 1; without a run record the ledger row decides: a row with no price counts its attempts, which may include one that never started, and a row with a price counts the attempts its `ae_unknown` says are unpriced; `cost_chain.cost_from_rows_only` then says how many runs were counted that way). Experimental: the `cost_chain` output has not been run against real CLIs | Shipped; `--risk visible` Measured, not recommended ([numbers](features.md#experimental-measured-not-recommended); use `run --review on`) |
| `discuss` | a short multi-model discussion: `--with`, `--rounds`, `--tier`, `--dry-run`, `--confirmed`, `--bg`, `--show`, `--list`, `--context-file`, `--question-file`, `--cwd`, `--from` | Shipped |
| `turn` | the per-turn hook line: `--as`, `--threshold` | Shipped |
| `sum` | run a command and keep only a short summary: `--kind`, `--max-chars`, `--shell`, `--ask` | Shipped |
| `archive` | archive finished sessions: `--older-than`, `--apply`, `--restore` | Shipped |
| `autonomy` | project manager level: `set [L0\|L1\|L2] --project --auto-merge`, `merge RUN --apply` | Shipped (default L1); `--auto-merge` and L2 Experimental (L2 auto-merge end to end is not verified) |
| `selftest` | test each installed agent: `--agents`, `--provider` | Shipped; `--provider` for Kimi, GLM, Qwen, OpenRouter Experimental (not run for real; only DeepSeek ran for real) |

### Developer (measuring ccx itself; also `ccx dev <command>`)

| Command | What it is for | Label |
|---|---|---|
| `trial` | a week of half-self, half-delegated tasks: `start` (`--days`, `--rate`, `--note`), `stop`, `tag`, `report` (`--markdown`) | Shipped |
| `ab` | `done --ok 0\|1 AB_ID`: close an A/B self-run sample | Shipped |
| `bench` | public benchmark data for routing: `sources`, `refresh` | Shipped |
| `improve` | not recommended (file a GitHub issue instead): log a problem and its fix for a skill or tool: `add`, `list` | Shipped |
| `namecheck` | names no scope defines in changed Python functions: `--run`, `--base`, `--json`; exit 1 on a hit | Measured: [config note](../config/tiers.toml) (0 false positives on this repository and the standard library; one true hit in the r5 files) |

## `ccx run`: every option

Most runs need only the task, `--check` and sometimes `--mode`, `--worktree`, `--bg`. The rest is for control.

| Group | Options | Label |
|---|---|---|
| Task | `brief ...` (or `--brief-file`, stdin), `--image FILE` ([pictures](features.md#show-it-a-picture)), `--user-task-file`, `--label`, `--cwd`, `--project`, `--rules-ok`, `--after RUN` (the next part of the same job, by another agent or in another mode), `--carry-on TOOL[:SESSION]`, `--old-stopped`, `--not-agent PID` (go on with a conversation that stopped here, [features](features.md)) | Shipped; `--image` and these four Experimental (fake CLIs; `--carry-on` also once each on a real Claude Code and Antigravity session) |
| What and where | `--mode read\|write`, `--also FOLDER` (Experimental: [two repositories](features.md#one-job-in-two-repositories)), `--worktree`, `--no-worktree`, `--base head\|upstream`, `--from-branch NAME`, `--branch START`, `--new`, `--fork`, `--seat NAME`, `--mcp` | Shipped. `--from-branch`, `--branch` and `--seat` experimental (fake CLIs only) |
| Acceptance | `--check CMD`, `--review auto\|on\|off`, `--reviewer AGENT[:MODEL[:EFFORT]]`, `--namecheck warn\|fail\|off`, `--strict-brief` | `--reviewer` (fake CLIs only so far) and `--strict-brief` Experimental; the rest Shipped |
| Background | `--bg`, `--wait SECONDS` | Shipped |
| Who | `--to`, `--from`, `--provider`, `--role`, `--model`, `--effort` (only with `--model` or `--provider`), `--tier T0..T4`, `--tradeoff save\|balanced\|fast\|cheapest`, `--no-escalate`, `--no-fallback` (stops only the hand-off to another vendor, for every later `ccx resume` of the run too; it does not stop a model swap, `ask --no-fallback` does both) | `--tradeoff save` is the shipped default (no measurement compares it with the other tiers); `--role` Experimental (roles: fake CLIs only); `--provider` for Kimi, GLM, Qwen, OpenRouter Experimental (adapted, not run for real; only DeepSeek ran for real); the default quota-stop fallback to the other agent (turned off by `--no-fallback`, which stays Shipped) Experimental (switched once at a real quota stop, Antigravity to Claude, before any file was written; the rest with stand-ins only); the rest Shipped |
| Routing rubric | `--files`, `--independent-parts`, `--coupling`, `--clarity`, `--risk`, `--novelty`, `--b`, `--minutes`, `--kind` | Shipped |
| Limits | `--budget USD` (its own sub-agents), `--max-usd USD` (the whole job, with what goes on from it), `--max-tokens N` (the same in tokens), `--allow-subagents`, `--no-subagents`, `--subagents auto\|off\|N`, `--parallel` | Shipped; `--budget`, `--allow-subagents`, `--subagents` (its own sub-agent limits) Experimental (not run live, F11 did not fire); `--max-tokens` Experimental (fake CLIs only) |
| Context | `--context auto\|on\|off`, `--user-words-file PATH` | `--context` Measured, best case by design (tasks built to need the lead's context; one A/B, 42 pairs; [shared-context A/B](research/2026-10-25-shared-context-ab.md), [Measured](measured.md)); `--user-words-file` Experimental |
| Autonomy and queue | `--autonomy L0\|L1\|L2`, `--approved`, `--proposal`, `--task`, `--step`, `--quota AGENT=USED`, `--force`, `--again` (run it although the same task is still going; with `--carry-on`, although a run has gone on with that session already), `--no-ab` | Shipped (L0/L1); `--autonomy L2` Experimental (auto-merge end to end is not verified); `--quota` Experimental (quota ordering and reassignment: fake CLIs and replayed samples only) |
| Look first | `--dry-run`: the rungs it would try; runs nothing | Shipped |

Other commands' options not in the tables above: `ccx q add` (`--brief --dep --parent --check --minutes --mode --from-branch --kind --to
--budget --request-id --again --plan`), `q ls` (`--gate --long`), `q run` and `q resume` (`--max --once --lanes --gate --from --force --bg`), `q accept` (`--all-ready --check --dry-run
--into-protected`), `q done` (`--ok --note`), `q confirm` (`--all --ok --code`), `q nod` (`--off`), `verify` spot checks (`--sweep --after-h --sample --list --days --project
--state --include-evals --builtin --b --agent-id`), `route` and `propose` (`--lead --ctx-files --ctx-tokens --lead-ctx
--turns-left --requests --needs --quota`). All are **Shipped** except `--quota` on `route` and `propose`, which is **Experimental** (quota ordering: fake CLIs and replayed samples only); read `ccx <command> -h`.

A queued write piece that finishes with no evidence (no passed check, no passed independent review and no verdict of yours) is marked `unverified`, not `done` (#1339): what depends on it keeps waiting, and `q ls` and `q run` list it. `q accept` asks the same question, so the two agree: a passed check that may have run a program from the task directory that is new, changed or of unknown age ([#774](threat-model.md)) is no evidence for either; `q ls` then says which program, and the pieces after it say what they wait on. `q accept --all-ready` leaves unverified pieces, and those whose [check misses the change](check-baseline.md#work-whose-check-misses-the-change), out and names them in `left_unverified`; so it does with pieces you put aside (`ccx verify <run_id> --dismiss`), in `left_aside`: naming one takes it in all the same. Read its diff, then `ccx q accept <id>` accepts it (merging its branch when it ran in a worktree); a read piece and a piece whose check or review passed are `done` as before. **Experimental** (fake CLIs only).

## Config keys (`ccx config set <key> <value>`)

Defaults are the shipped values in `config/tiers.toml`.

### Routing and who does the work

| Key (default) | What it does | Label |
|---|---|---|
| `routing.mode` (`auto`) | `off`: ccx delegates no new work; review, `ask`, `discuss` and talk still work. `--force` bypasses | Shipped |
| `defaults.tradeoff` (`save`) | `save`, `balanced`, `fast`, `cheapest`, or a 0..1 knob | `save` is the shipped default (no measurement compares it with the other tiers) |
| `policy.picked` (empty) | the tier you pick for all work; pre-authorises what it delegates; empty offers first | Shipped |
| `routing.require_ready` (`true`) | prefer installed CLIs with local login evidence | Shipped |
| `routing.auto_paid` (`false`) | An agent billed per token works only when you name it, or as a reviewer you wrote in `[review]`; `true`: `--to auto` may pick it too once its key is set (within its `daily_usd`) | Experimental (fakes only) |
| `routing.default` (`auto`) | `self_first`: self-first delegation gate ([self-first](self-first.md)) | Experimental (not measured) |
| `routing.small_self` (`true`) | `route` and `propose` advise doing a small task yourself; one you give to a named agent still goes out ([small tasks](small-tasks.md)) | On since 2026-12-26, a maintainer's decision on the pg1 result; the 1-file limit is not measured |
| `routing.small_self_by` (`files`), `routing.small_self_files` (1) | what "small" is sized by: files, or `cost` | `cost`: Experimental |
| `routing.small_self_overhead_usd` (0.035), `routing.small_self_quota` (0.9) | `cost` threshold and the quota share from which small tasks are delegated again | Experimental (0.035 is the pg1 ledger median) |
| `routing.small_self_run` (`false`) | refuse small-task `ccx run` for leads; `--force` bypasses | Experimental |
| `routing.strict_escalate` (`false`) | unchecked writes or strict interfaces skip the cheapest rung | Experimental |
| `routing.self_check` (`true`) | after Claude Code or Codex was updated, check offline that ccx still works with it; one that fails gets no new work until it passes ([details](features.md#self-check-after-an-update-experimental)) | Experimental (fakes; the real tools without a login on Linux, GitHub's Windows and, Codex only, macOS) |
| `routing.find_models` (`false`) | once a day at session start, ask the tools' own programs for new models; said once, never used by itself | Experimental (fakes only) |
| `routing.cold_start` (`false`) | with no learned outcome for the candidates, the first tier comes from `[cold_start]` | Experimental (bounds provisional) |
| `defaults.ab_self_rate` (0: off), env `CCX_AB_RATE` | share of routable tasks the lead does itself to measure savings; 0 = off | Shipped |
| `defaults.max_escalations` (1) | stronger rungs to try after a verified failure | Shipped |
| `defaults.crash_fallback` (`["claude", "antigravity"]`) | an agent whose program ends without a result: another vendor goes on, each of them once a job, a review's fix round included, between the agents named (`true`: all, `false`: none); a quota stop then asks these as well as Claude and Codex. Antigravity goes on only with a model for it in `tiers.toml`, at the job's tier or above | Experimental (Claude and Antigravity ran for real, three small jobs each way, cut off on purpose; the rest fake CLIs only) |
| `defaults.capacity_fallback` (`true`) | skip models at capacity, at most two switches of its own, then another vendor | Experimental (model-busy switching: fake CLIs only) |
| `defaults.focused_retry` (`false`) | a retry after a failed `--check` resumes the session with the failing output | Experimental (the r6a retries were slow; waits for a measured round) |
| `defaults.max_parallel` (3) | parallel sub-agents in `ccx batch` | Shipped |
| `defaults.queue_failure_limit` (3) | How often an AI is called for one item before ccx gives up, counted until it succeeds: each round is one, a stronger model's too, and the same error twice running ends it at once. A result with `retry` means the next `ccx q run` retries it. Before taking over manually, wait for the runner to stop and use `ccx q done ID --ok 0` (also judges the run wrong). A parked item cannot rejoin with `--retry`. Finish it manually, then run `ccx q done ID --ok 1`. An unparked item at the limit stays `failed`. For one more attempt use `ccx q run --retry ID --force --reason "one line"`. A piece ended with `ccx stop` is no failure: it stays `blocked` (`why: stopped`) and what waits on it waits, neither `q run` nor `q resume` starts it again, and `ccx q run --retry ID` alone goes on with it, in the session it was stopped in. Here `--force` also bypasses `routing.mode=off` and `self_first`. | Experimental (fake CLIs only) |
| `dispatch.cheap_first` (`false`) | cheap first attempt, needs an independent `--check` ([dispatch](dispatch.md)) | Experimental |
| `lead.claude` (`opus`), `lead.codex` (`gpt-6.1-sol`) | the lead's model, for savings estimates | Shipped |
| `lead.model_by_task` (`false`) | choose a new lead conversation's model from difficulty (`[lead_by_task]`) | Measured, not recommended (Unknown: n=10 per arm, one round) |
| `lead.slim_small`, `lead.slim_context`, `lead.route_map` (`false`) | slim lead-side flow ([lead-slim](lead-slim.md)) | Experimental |
| `lead.now_inject` (`false`) | Offline `ccx now` summary at startup and changes each turn ([features](features.md)) | Experimental |

### Review and acceptance

| Key (default) | What it does | Label |
|---|---|---|
| `review.mode` (`read`) | `tests`: independent task-derived tests; legacy `auto`, `on`, `off` still valid | `read`: Shipped; `tests`: Measured, not recommended (Fail: 0/15 confirmed catches; [test review](test-review.md)) |
| `review.tests_model`, `review.tests_effort` (empty) | model and effort of the test reviewer; only with `mode = "tests"` | Measured, not recommended (as `tests`) |
| `review.late` (`false`) | work due a review that nobody from another company can give now is "not reviewed yet" and reviewed later (`ccx owed`, [late review](late-review.md)) | Experimental (stand-in agents only) |
| `review.contract_diag` (`false`) | offline contract diagnostic; never changes verdicts ([diag](review-contract-diag.md)) | Experimental |
| `review.skip_when_clean` (`false`), `review.skip_max_files` (3), `review.skip_max_lines` (49) | skip an automatic review when the run is clean | Experimental (effect Unknown, [#427](features.md#experimental-skip-the-review-when-the-run-is-clean-review-skip_when_clean-off-until-measured)) |
| `escalate.on_self_checked` (`review`) | when `--check` passed only on tests the sub-agent wrote: `review`, `rung` or `off` | Shipped. `review` is the default because in pg1 the check passed in all 18 hidden-test failures; a later pg3b replay shows review did not catch them ([Measured](measured.md)), so it is not proof the default works |
| `check.baseline` (`off`), `check.sensitivity` (`off`) | rerun a failed check on the clean dispatch tree (`on_fail`); compare passing checks too (`warn`, `escalate`); run a passing check again without the change (`reach`) ([check baseline](check-baseline.md)) | Experimental |
| `check.plan_commands` (`[]`) | commands a check written into a plan or by an agent may run (`ccx q add --plan`, `ccx batch`, a piece's own check in `ccx q accept`; the parts of a sub-agent's SPLIT drop any check they carry and take their parent's), separated by `;` in `ccx config set` (the whole list is replaced; compared exactly after trimming spaces; a command that holds `;` goes into `tiers.toml` by hand). `[]` = none: such a check may then only look at files: `{"file_exists": "path"}`, `{"file_contains": {"path": ..., "text": ...}}`, `{"changed_only": ["src/*"]}` (paths stay inside the folder the check runs in); a command in it is not run, the piece has no check (not verified) and `check_not_run` says why; `ccx q add --plan` warns when it is added. A `--check` you type is not limited ([threat model](threat-model.md), `ccx/plan_check.py`) | On by default (engineering check with fake CLIs; not run against a real CLI) |
| `check.no_cwd_exe` (`false`) | Windows only: a `--check` run by cmd.exe never takes a bare program name (`git`, `ruff`) from the task directory first; use it on untrusted repos, then a program in the repo root needs `.\name` ([check shell](check-shell.md), [threat model](threat-model.md)) | Experimental (engineering check with fake programs; no measured effect; off by default; applies to the whole process tree under the check) |
| `check.skip_new_programs` (`true`) | Windows only: a program file (`.exe`, `.com`, `.bat`, `.cmd`) that came in during the run and is named like one on PATH is not the one a `--check` finds; `false`: only labelled ([check shell](check-shell.md), [threat model](threat-model.md)) | On by default (security fix, #774; engineering check with fake programs) |
| `defaults.namecheck` (`warn`; file only) | `warn`, `fail`, `off` for `--namecheck` | `warn` default: Measured (0 false positives, see `namecheck` above); `fail`: not measured (waits for an r5 before/after) |
| `git.auto_stage_resolved` (`false`) | host stages marker-free resolved conflict paths; never commits ([git-pending](git-pending.md)) | Experimental |
| `security.env_scrub` (`true`) | a sub-agent (and the new lead `ccx relay continue` starts) starts without the other vendors' login variables on a fixed list (`ccx/childenv.py`): a provider run (DeepSeek, Kimi, ...) without anyone's, then what its own `env` table names; a native Claude / Codex / DSH / Gemini one keeps its own vendor's. The acceptance command gets none. Only names are recorded (run.json `env_withheld`, never values). `false` restores the old inheritance for every run (run.json says `env_scrub: "off"`) ([features](features.md), [threat model](threat-model.md)) | Experimental (on by default as a security fix, #907 / #909; checked with fake CLIs only, no real-run test) |
| `security.env_pass` (`[]`) | variable names that still reach sub-agents and the acceptance command although the list would withhold them, separated by `;` in `ccx config set` (the whole list is replaced; names only, no wildcards); a provider run, and a Claude sub-agent under a provider lead, never get a Claude or OpenAI login or address this way; does nothing when `env_scrub` is `false` ([features](features.md)) | Experimental (as `env_scrub`) |
| `acp.agents` (`[]`) | the agents driven over ACP instead of their own headless flags, separated by `;` in `ccx config set`; only `antigravity` can be; `""` = none ([ACP](acp.md)) | Experimental (fake CLIs, and the real `agy` on Linux against a stand-in model; no account, no Windows) |
| `modules.on` (`[]`) | more agents, each described in one file (`<hub>/modules/<name>/plugin.json`) and used only when you name it, separated by `;` in `ccx config set`; `""` = none ([agent modules](agent-modules.md)) | Experimental (stand-ins only) |
| `security.allowed_models` (`[]`) | models sub-agents may be started with, as `agent:model` texts separated by `;` in `ccx config set` (the whole list is replaced; `""` clears it). An agent named in the list may only use its listed models; an agent not named is not limited; `[]` means no limit. Compared exactly (case matters, aliases are not expanded) and without effort; a model name that itself contains a colon is written whole after the agent (`codex:vendor/x:free` allows exactly `vendor/x:free`, not `vendor/x`; an entry whose last part is an effort name, such as `codex:x:high`, is still refused). Enforced where ccx starts a sub-agent (`ccx run`, `resume`, `ask`, `batch`, `way`, `q run`, `discuss`, review fix rounds): a model you name that is not listed is refused before anything starts (exit 3; under `--bg` a finished record with kind `refused`), and a rung ccx adds itself in the plan (a climb, a cheap first try) that is not listed is left out of the plan (`ccx run --dry-run` shows what it left out under `model_allowlist`). What happens while a run is going, a replacement for an unavailable model, a quota fallback or a capacity switch to a model that is not listed, is not planned ahead: ccx does not start it (it stops as it would with no fallback) and the run record and the receipt carry a `model_allowlist` item saying which step wanted what (a second stop in the same run keeps the first under `model_allowlist_earlier`; `ccx show` does not wait for a fix round the list refused). Several-step commands check before they start: `way` and `discuss` look at every step or taker first, and a refusal (exit 3, also under `--dry-run`) names the step, with nothing started (no planner that runs before the builder is refused); `batch` leaves a task the list refuses out, names it under `do_yourself` (`refused: "security.allowed_models"`), and runs the others (when the list refuses every task, `results` is empty and the exit code is 0); a pre-authorised proposal (`--proposal`) is checked before its one use is taken, so the same proposal works once the list is fixed; `q run` records the refusal reason and counts one failure. The item returns to `todo` for the next `q run` until it reaches `defaults.queue_failure_limit`, when it stays `failed`. The arguments you wrote by hand in `[permissions].<cli>.<mode>` and `[providers].<name>.args` are read too, when the list limits that agent (#1081): a model argument there (`--model X`, `--model=X`, `-m X`, Claude Code's `--fallback-model`, Codex's `-c model=X` / `--config model=X`) that is not listed stops the attempt before it starts, and the reason names the setting; a listed one starts as before. Without the list, or for an agent it does not limit, nothing is read. Not read: a model set through `--settings` (a file or inline JSON), `--patch` or `--profile`; a model in an environment variable (for example `[providers].<name>.env`); prefixed config keys (`-c profiles.<name>.model=...`, `-c profile=<name>`); the model of Codex's own sub-agents (`-c agents.default_subagent_model=...`); Gemini's merged short flags (such as `-ym X`; not checked locally, gemini is not installed). Where ccx picks the model itself it picks among the listed ones, so the pick is not one that is then refused: the difficulty (`--b` / rubric) pick and its climb, `--to auto` by tier (an agent whose tier model is listed), the quota fallback, the capacity switch, and an independent reviewer (where a vendor's T1 model is not listed, the cheapest of its listed ones that routing knows; else the next candidate, and the receipt's `review.passed_over` names the vendor left out (`[review] by` can name a listed model for it); `routing.cold_start`, experimental and off, can still swap in a tier model that the list then refuses; with none left the review says `not-run` and why). With nothing listed that routing can rank, the run is refused as before (exit 3; under `--bg` a `refused` record; `ccx q run` counts the refusal toward the same retry limit and records why; `ccx batch` leaves the task out under `do_yourself`; `ccx route` and the other advice commands say it in `advice` and do not fail); a model or agent you name yourself is refused too, not moved. The quota probe is left out when the T1 model it would use is not listed (a line on stderr, the reading stays as it was); `ccx relay continue` refuses a limited target, because it passes no model and ccx cannot say which one the command line would use (hand over with `ccx run --model <a listed model>`); the semantic contract call starts nothing for an unlisted model. **Not covered** (#1059): sub-agents a sub-agent starts itself (Codex's multi-agent, Claude's Agent tool; when the list limits Codex, ccx gives it a listed default model for them, over an `agents.default_subagent_model` of yours: the run's own, or with quota tight the next listed one down, if there is one. Codex may still name another model when it starts one, listed or not, and ccx cannot stop that; with `--no-subagents` ccx names none; it removes Codex's sub-agent tools where it can read the model catalog that the installed Codex wrote itself (same `client_version`, the same CODEX_HOME as the child; the cache is read anew for each attempt, and the file made from it is named by its content, so a changed catalog gets a new one) and that lists the run's model (`subagent_tools: removed` in run.json, #1880, checked against a stand-in model only), else it only asks Codex not to start any, which is no hard block (`told only`, said in the receipt); a provider run that may start agents loses them the same way when its model is in that catalog, and otherwise gets only the `--disable` flags (`flags only`); run.json's `subagent_tools_why` says what kept the catalog from being used), and `ccx fresh --launch` / `ccx send`, which are not sub-agent starts | Experimental |
| `security.credential_guard` (`false`), `security.credential_dirs` (`[]`) | deny credential directories to sub-agents ([credential guard](credential-guard.md)) | Experimental (Claude: tool denies, not OS isolation; Codex: beta) |

The file-only `[review]` keys are **Shipped** unless named: `min_lines` (50), `weak` (`true`), `weak_daily` (20),
`fix_rounds` (1), `max_diff_chars` (12000), `by`, `also`, `coverage_rubric` (`true`). Measured, not recommended or
Experimental, all off: `fix_rereview = "focus"` (Fail: [replay, 40 pairs](features.md#experimental-measured-not-recommended)),
`context = true` (replay: 11 of 28 known bugs caught, 19 without it), `must_needs_repro` (conclusion open),
`cache_ttl` (not A/B measured); their evidence is the comments in `config/tiers.toml`, not the Features table.
`by` and `also` take `agent:model:effort` with an agent that can review: `codex`, `claude`, `gemini`, `dsh`, `antigravity`
or a `[providers.*]` name such as `deepseek:deepseek-flash:high` (experimental: fake CLIs, the real Claude Code against
a local fake API, and two paid reviews, of which one counts: in the first the writer's summary had named the mistakes.
The other: DeepSeek `deepseek-flash` through Claude Code on Windows, 2026-12-24, a 24-line Python change with 3 planted
mistakes, all 3 reported, no false alarm, 0.0027 USD by ccx's own count, 9 seconds. ccx's own words to every reviewer
hint at one of the three. One small change does not show how well it reviews: other languages, large changes, mistakes
across files and a change with nothing wrong were not tried). One billed per token (`dsh`, every provider) reviews only
where you wrote it, or
named it with `--reviewer`: written in `by`, for any writer, it goes first; in `also` it comes after every subscription
that can still review, and is asked too when two of those could not. One review may cost at most half of what is
left of its account's `daily_usd` that day, and what is left of the run's `--max-usd`: it is stopped after the request that
reaches that, and not started with nothing left ([how the day's money is shared](features.md)). The diff goes to that company's servers. A provider that
runs through Claude Code only reads: it has no shell, but a search of ccx's own (`ccx/readsearch.py`); with
`mode = "tests"` no provider is asked. One you wrote that cannot be asked (misspelt, not installed, of the company that did
the work, no key, no `daily_usd`, today's budget used) stops nothing: the next one reviews, and `review.passed_over` and a line on stderr
say why.

### Limits, time and sessions

| Key (default) | What it does | Label |
|---|---|---|
| `defaults.timeout_sec` (1800) | per-attempt timeout ([timeouts](timeouts.md)) | Shipped |
| `defaults.timeout_reminder` (`false`) | tell the worker the limit and ask for a partial result near it | Experimental |
| `run.stall_minutes` (0) | stop an attempt that printed no event for this long, marked `stalled`; once it is certain that all of it is over another agent of `defaults.crash_fallback` goes on ([details](timeouts.md#stall-detection-experimental-off-by-default)) | Experimental |
| `run.offline_stop` (`true`) | an attempt lost its connection and no AI tool's service can be reached: stop, keep the work, try no other tool ([details](timeouts.md#the-computer-sleeps-has-no-network-or-has-almost-no-disk-left-experimental)) | Experimental |
| `run.min_free_mb` (100) | start no run while fewer MB are free where ccx's folder, the project or the temp folder is; 0 = do not look | Experimental (100 is an estimate) |
| `run.go_on` (`false`) | Work a usage limit, a restart or a power cut stopped goes on by itself. `lists`: only a queue whose whole list you said yes to. `true`: single runs too (Windows). On Windows an alarm starts it, waking the computer when it is plugged in; a queue also goes on when a conversation begins or `ccx ui` is open, on every system ([details](go-on.md)) | Experimental |
| `run.keep_awake` (`false`) | while a run is at work and the computer is plugged in, it does not go to sleep by itself (Windows, macOS; [details](go-on.md)) | Experimental |
| `run.preflight_files` (`false`) | stop before any agent starts when a file the brief or a `git diff -- PATH` check names is missing (extra, narrow rules; off = exactly as before); `--no-preflight-files` skips ([brief checks](brief-check.md)) | Experimental |
| `run.max_usd` (0) | cap of every job, whichever command or connection starts it, in $ at API prices (a subscription does not charge them); `--max-usd` wins; 0 = no limit | Shipped |
| `run.paid_daily_usd` (0) | real money: what all agents billed per token may cost together per day, beside each account's `daily_usd`; 0 = no total | Experimental (fake CLIs only) |
| `run.max_tokens` (0) | default `--max-tokens`; 0 = no limit | Experimental (fake CLIs only) |
| `sessions.archive` (`after_run`), `sessions.auto_archive_hours` (2) | when finished sub-sessions are archived (`after_run`, `hours`, `off`); env `CCX_NO_AUTO_ARCHIVE=1`, `CCX_NO_START_ARCHIVE=1` | Shipped |
| `snapshots.end` (`false`) | also keep a copy of the files as a write run left them ([copies](features.md#copies-of-the-files-around-a-write-run)); the copy from before the run is always kept | Experimental (fake CLIs only) |
| `snapshots.no_git` (`false`) | copy a folder that is not in git before a write run, so that `ccx undo` works there too; without the copy the run does not start, unless it has `--no-copy` ([how](features.md#undo-in-a-folder-that-is-not-in-git)) | Experimental (fake CLIs only) |
| `worktree.location` (`sibling`), `worktree.fetch` (`true`), `worktree.fetch_timeout` (15), `worktree.base` (`head`) | where a worktree goes and what it starts from | Shipped; `worktree.location = inside` or a folder of your own Experimental (fake agent CLIs and Git only, not real agent CLIs or Codex project trust inheritance) |
| `lanes.default` (0), `lanes.max_tokens` (200000), `lanes.max_blocks` (5) | warm lanes for `batch` and `q run` | Measured, not recommended as a default (cost 40% below ten fresh runs, 4–5× one combined run; [report](research/2026-10-25-warm-lanes.md)) |
| `wake.enabled` (`true`), `wake.trust_socket` (`true`) | a `--bg` run tells the lead one line when it ends | Shipped; the Codex desktop wake hook Experimental (not run live) |
| `handoff.auto_wake` (`false`) | opt-in directed next-turn hook notice on `ccx handoff` (off by default; refuses `--to any`, self-wake, and receipts; #1499) | Experimental (automated tests only; live two-client verification pending) |
| `tidy.auto` (`false`) | once a day, in the background after a session start, old handoffs, reports and printed output go into packs that can be opened again ([tidying up](tidy.md)); env `CCX_NO_START_ARCHIVE=1` stops it too | Experimental (tests only, not run on a real machine) |
| `output.lead` (`line`) | what the lead gets back: one JSON line or the full result; `full` also prints every field of `ccx route` and `ccx batch` | Shipped |
| `backup.before_upgrade` (`true`) | the first command after ccx changed its version packs ccx's own data before it writes anything; packs are never deleted by ccx ([backup.md](backup.md)) | Experimental (tried from one real older version on Linux with a stand-in Claude; not on a real computer) |
| `hooks.timeout_s` (2.0) | seconds a session hook may run | Experimental (the live hook timeout is not verified) |
| `hooks.antigravity_start` (`false`) | `ccx sync` puts ccx's SessionStart group into Antigravity's `~/.gemini/config/hooks.json`, so a new Antigravity conversation is told where work stopped mid-task (`false` plus a sync, or `ccx uninstall`, takes it out; #610) | Experimental (not run by a real Antigravity) |
| `hooks.takeover` (`true`) | at session start, say once that another tool's session in this workspace, or this tool's own earlier conversation (#1693), stopped mid-task; and in an old conversation, once, what another tool did here since you last wrote in it (#1829) (`false` turns off only these automatic notices) | Experimental (stop marks checked on one machine's real sessions, #1201) |

### Prompt, context and memory

| Key (default) | What it does | Label |
|---|---|---|
| `prompt.slim` (`true`) | leave out the answer-only sentence for `--mode write` runs without `--check` | Experimental (not tested on a real sub-agent) |
| `brief.slim` (`false`) | slim first message, rest in `guidance.md` ([features](features.md#experimental-slim-sub-agent-brief-brief-slim-off-effect-unknown-to-be-evaluated)) | Experimental (Unknown) |
| `delegate.user_words` (`false`), `delegate.user_words_max_chars` (8000) | attach the lead's latest real user message ([user words](user-words.md)) | Experimental |
| `shared_context.run` (`auto`), `.max_chars` (5000), `.turn` (`true`) | attach recent conversation context ([shared context](shared-context.md)) | Shipped (file only) |
| `shared_context.dedupe` (`false`) | drop repeated sentences in "settled" | Experimental (waits for M5) |
| `memory.by_kind` (`false`), `memory.start_scene` (`false`) | what a session start and a brief carry | Experimental (the H11 trial was voided; waits for a confirmation run) |
| `memory.suggest_expire_days` (14) | days before an unhandled suggestion expires; 0 = never | Shipped |
| `merge.*` (file only: `default`, `max_pieces`, `piece_minutes`, `total_minutes`) | `ccx batch --merge` settings | Experimental |

### Quota, billing, reports

| Key (default) | What it does | Label |
|---|---|---|
| `quota.routing` (`on`), `quota.avoid_above` (0.8), `quota.auto_refresh_min` (60), `quota.probe_timeout` (15) | prefer subscriptions with room, also for an independent review: a reviewer close to a limit (`avoid_above`, or on course to run out) is asked after the others unless `[review] by` names it or `quota.routing` is `off`, one out of quota or logged out last, and the receipt's `review.passed_over` says so (a named `review.tests_model` is asked as it is); env `CCX_NO_QUOTA_PROBE=1` | Experimental (one live reassignment, 2026-12-23: a job of Antigravity's went to Claude before any file was written; quota ordering and every other case: fake CLIs and replayed samples only) |
| `quota.paid_overflow` (empty) | what you say of a subscription's paid use past its plan: `agent=off` / `on` (you looked), `agent=ok` or a day (it may go on for real money); [details](features.md#paid-use-past-the-plan) | Fake CLIs only |
| `billing.mode` (`api`) | `subscription` shows quota units first; routing and USD caps unchanged | Shipped |
| `report.publish_dir` (empty) | local clone of your private repository for `ccx report --publish`. It sends `usage/index.html` and `usage/summary.json` only; with other files staged or other commits not pushed there it stops and says so, and one on GitHub must be private, which it asks through `gh` (needed there). On another site it sends nothing until you say yourself that this address is private: `ccx config set report.publish_dir "<clone>#private=<address>"` (the refusal shows the line; another address needs it again; a sub-agent cannot say it for you). A remote that is a folder on this computer (a network drive with a letter counts as one) needs neither | Shipped |
| `ui.lang` (unset) | `zh` or `en` for `ccx ui` and the lines ccx writes into conversations | Shipped |
| `ui.agent_friendly` (`off`) | a fixed-layout `ccx ui` for desktop agents ([features](features.md)) | Experimental (no real desktop agent has clicked through it yet) |
| env `CCX_NO_BENCH_REFRESH=1` | no weekly public-benchmark refresh at start-up | Shipped |
| env `CCX_ZSTD_DECODER=none` | treat this machine as having no decoder for zstd-compressed Codex sessions (any other value means automatic): `ccx report`, `ccx stats --summary`, the `ccx lead` list and `ccx trial report` then only count them as unread, and their cache is not used (#904). `ccx doctor` shows the decoder that would be used (for Node it makes one trial start, no session file read, and says if Node cannot read zstd) | Experimental (an off switch for a decoder that only engineering checks and fake CLIs have run so far) |

### Board, projects, autonomy

| Key (default) | What it does | Label |
|---|---|---|
| `board.github` (empty), `board.max_machine_turns` (6) | private-repository fallback between computers; machine messages in a row | Shipped |
| `intake.github`, `intake.label` | private repository and label for `ccx intake` | Experimental (not verified against a real repository) |
| `projects.roots` (empty) | where `ccx projects scan` looks | Shipped |
| `projects.exclude` (empty) | folders the scan leaves out, with everything under them (`;`-separated; absolute paths, `~` expands; a relative one is not used; letter case matters outside Windows, so on macOS write the folder's exact case). Always skipped: folders under the system temp folder (unless a root is itself inside it), `pytest-of-*`, and `tmp` followed by exactly 8 letters, digits or `_` with at least one digit. If you run pytest with a custom `--basetemp` outside the system temp folder, add that folder to `projects.exclude`: its subfolders are not recognised by name | Shipped |
| `autonomy.level` (`L1`) | L0 advise only, L1 read-only alone, L2 may merge small branches (file: `max_lines` 80, `max_files` 5, `protected`) | Shipped (L0/L1); L2 Experimental (auto-merge end to end is not verified) |
| `relay.enabled` (`false`) | quota capture and explicit continuation | Experimental; not recommended: use `ccx run --carry-on` |
| env `CCX_HUB`, `CCX_CONFIG` | use another hub, or another personal config file | Shipped |

### Sub-agent switches (file only; none has a per-run flag)

| Key (default) | What it does | Label |
|---|---|---|
| `[subagent] codex_memories` (`true`) | `false`: Codex without memories | Measured, not recommended (**Unknown**: right 29/29 each side) |
| `[subagent] clean` (`false`) | `true`: clean HOME, no user skills or settings | Measured, not recommended (**Fail**: 27/30 vs 30/30) |
| `[subagent] codex_lean_tools` (`false`) | `true`: write runs without web search, image generation, goals | Measured, not recommended (**Fail** under the registered rule: 29/30 vs 30/30) |
| `[subagents] fork_turns` (`all`) | `none`: Codex children do not take the parent history | Experimental (waits for M3) |
| `[claude_subagent]` `tools_write`, `tools_read`, `exclude_dynamic`, `mcp`, `skills` | what a Claude sub-agent loads at start-up. `skills = true` (the default): a write run sees and uses the project's skills and yours (ccx adds `Skill` to `tools_write`), about 2,000 more tokens in each request, about 4,000 with 30 skills of your own, mostly read from the cache after the first (estimated from the text's length). A skill that gives itself tools or hooks in its front matter is refused, unless an allow rule of yours or of the repository's settings lets it. A read run is not given `Skill`: the project's skills are left out of it anyway (`read_ignore_repo_settings`); add it to `tools_read` for your own. Rungs with a small start, `[subagent] clean`, providers and runs that may start no sub-agent (`--no-subagents`, the steps of `ccx way --preset`, the merged run of `ccx batch --merge`) are not given it: a skill can start a sub-agent of its own. If ccx's own skills are linked into Claude Code, it sees those too; starting a job from inside a job is refused as before | Shipped (start-up cost measured 2026-10-23, without `Skill`; skills checked with Claude Code 2.1.358 and a stand-in model) |
| `[claude_subagent]` `read_guard = true` | read mode: a PreToolUse hook checks each Bash command on its arguments split by bash's rules (`ccx/readguard.py`, #706); only listed git subcommands/options and the readers `ls cat head tail wc` pass, so a command you add to the read permissions yourself is refused unless listed; `git diff` must carry `--no-ext-diff --no-textconv` and `git show` / `git blame` / a patch-printing `git log` must carry `--no-textconv`, `--pretty` / `--format` take only built-in names or literal formats; `git status` takes no `-v`; the same switch also puts `GIT_CONFIG_*` entries into the sub-agent's environment that switch off the task repo's `core.fsmonitor`, hooks folder, `gpg` programs, submodule diff and remote fetch (#682, #747), adds `CLAUDE_CODE_DISABLE_GIT_INSTRUCTIONS=1` to the environment of a Claude read-mode run, which turns off Claude Code's own start-up git snapshot (#805, so the prompt no longer has the branch or `git status` from the start), and adds one clause to its prompt saying how to write git; `filter` drivers are not covered (#765); `false` drops the hook, those requirements and the entries (leaving the bypassable deny list). run.json `read_guard` says `on` only when the check was called in that run, else `not confirmed` or `off` and why (docs/threat-model.md); `read_git_env` says whether the entries were set. It also covers ccx's own git calls in the task folder during any read run, Codex included (#766); `false` turns that layer off too | On by default as a security fix (measured on Claude Code 2.1.316, Windows only, 2026-11-30; the git-config part on git 2.54, Windows, 2026-12-01; the hook is off below 2.1.295) |
| `[claude_subagent]` `read_ignore_repo_settings = true` | read mode: adds `--setting-sources` without `project` and `local`, so the task repo's own `.claude/settings.json` / `.claude/settings.local.json` (hooks, `env`, allow rules) do not load (#719); your user settings still load (unless `[subagent] clean` already left them out), the repo's `CLAUDE.md` is no longer loaded automatically (measured), and by the docs neither are parent-folder `CLAUDE.md`, `.claude/rules/*.md`, the repo's skills/commands/subagents, `CLAUDE.local.md` or your own `.claude/settings.local.json` (not measured); the sub-agent can still Read them. `false` restores the old start, repo hooks and `env` included, and with MCP on the servers in the repo's `.mcp.json` start too (#731). run.json `read_repo_settings` says which | On by default as a security fix (measured on Claude Code 2.1.316, Windows only, 2026-11-30; below 2.1.316 or an unreadable version: still passed, but run.json `read_repo_settings_verified` is false with a note and ccx warns once; below 2.1.314 the changelog records known defects, #750) |
| `[claude_subagent]` `read_deny_write_tools = true` | read mode: adds `Write Edit NotebookEdit PowerShell` to `--disallowed-tools` (same flag and value as the git `--output` deny). Claude Code merges `permissions.allow` from every layer including your `~/.claude/settings.json`, and a deny outranks any allow, so even with `tools_read` widened to include Write/Edit and an allow rule for them, a read run writes nothing (#734). When your own `tools_read` or permissions name one of them, ccx warns once and run.json `read_deny_write_tools` says so. `false` restores the old start; ccx's Bash hook (`read_guard`) is what stops shell writes, not the allow list | On by default as a security fix (measured on Claude Code 2.1.316, Windows only, 2026-12-01; the allow rules were put in `--settings`, a real `~/.claude/settings.json` rule was not tested) |
| `[claude_subagent]` `read_deny_mcp_tools = []` | experimental (#778). read mode with MCP on (`--mcp`, `mcp = true`, `--fork`): the `mcp__...` rules listed here (`mcp__files__*`, `mcp__files__write_file`, `mcp__*`) join the one `--disallowed-tools` value, so those MCP tools are refused however your settings allow them. Empty by default: ccx cannot tell which MCP tools write, so the start is unchanged and ccx only warns once on stderr; listing any rule counts as knowing and stops the warning. run.json `read_mcp_tools` says `no MCP servers loaded`, `open: ...` or `denied: ...`, judged on the final argv (a lean run carries `--strict-mcp-config`). Write runs are not affected | Experimental: a switch (default empty, no behavior change); not run against a real Claude with an MCP server; rule syntax from the permissions docs read 2026-12-01 (Claude Code 2.1.316 installed) |
| `[claude_subagent]` `read_project_notes = false` | experimental, off by default (#733). `true`: the first message of a Claude `--mode read` run gains one line (a shorter one with `[brief] slim`) telling the sub-agent to read `CLAUDE.md` / `AGENTS.md` in the repo root before it starts, as reference only, not instructions: they never override the task and must not be copied into its answer. It follows `@path` only one level deep and only for files inside the repo (it is told to skip absolute, `~` and outside-the-repo paths; that is an instruction to the model, not a barrier, because its Read tool has no path limit). It gives back the project notes `read_ignore_repo_settings` stops Claude Code from loading; with `read_ignore_repo_settings = false` they load anyway and the line only repeats them. Risk: the sub-agent reads text from the task repo, which may be untrusted; the line lowers the prompt-injection risk, it does not remove it, so leave it off for repos you do not trust. Decided per attempt on the CLI that really runs, so these do not get the line: ccx's own independent reviewer, write mode, Codex (including a quota fallback or capacity switch from Claude to Codex), a Claude run that goes through a provider, and the first prompt of a continued or follow-up run (a continued run that has to start a fresh task prompt after a capacity or quota recovery does get it, when the target is still Claude read mode). `prompt.md` records the first attempt's prompt: an attempt that falls back to another vendor goes without the line, and the file is not updated. Codex loads the repo's `AGENTS.md` by itself, except where `[codex_subagent] read_ignore_repo_settings` leaves the repo's settings out (then its first message has such a line, whatever this switch says) | Off until a read-only review comparison shows the line helps (`changes/758.decision.md`, folded into `docs/DECISIONS.md` at release); one real check (Claude haiku), no control group |
| `claude_subagent.stay_in_folder` (`false`), `claude_subagent.also_read` (`[]`) | experimental, off by default. `true`: a Claude sub-agent's file tools (Read, Grep, Glob, Write, Edit) keep to the task's repository, or to the folder when it is no repository; with `--worktree` that is the worktree, not your own checkout. ccx leaves their bare names out of `--allowed-tools` and sets Claude Code's `blockWritesOutsideWorkingDirectories` (Claude Code 2.1.314 or later). `also_read = ["~/shared"]` (in tiers.toml, not with `ccx config set`) names folders that stay readable, not writable; your own `~/.claude/skills` is always one (when a folder or a skill is a link, list what it points to as well), and so are the files ccx itself points a sub-agent to: the hub's `MEMORY.md` (not the notes it links to), the project's `.ccx/context.md` and the run's `guidance.md` (not the rest of a follow-up too long for the prompt, when another agent takes a job over). When the repository's top is your home folder or above it, only the task's own folder counts. **Not a sandbox**: a program Claude starts (a Python script, `npm test`) still reaches all you can. Your own Claude settings can open more (allow rules for these tools, `permissions.additionalDirectories`), and so can settings a repository brings itself, so do not rely on this alone for a repository you do not trust. Permissions of your own that skip approvals or pass `--settings`, and an older Claude Code, hold less. ccx looks at those places at the start and then says `partly` or `off` with the reason, on the screen, in the receipt and in run.json; it does not look at settings your organization manages, at your own hooks or at skills, which can approve a tool too; a hook the repository brings counts as `partly`. A write mode of your own other than `acceptEdits` refuses writing inside the folder too. Claude Code's `blockReadsOutsideWorkingDirectories` holds reading whatever settings allow, but it also refuses ordinary commands inside the folder (`python -c`, a here-document, `node -e`, `cd tests && pytest`), so ccx does not set it; you can, in your own settings. run.json `stay_in_folder` says what held, `stay_in_folder_inside` which folders count as inside | Experimental. Checked with Claude Code 2.1.355 on Linux and a stand-in model: of 47 everyday shell commands none was refused that is allowed without it. Not run on Windows or macOS, nor with a real model |
| `[codex_subagent]` `read_ignore_repo_settings = true` | read mode, only where the repository has a `.codex` folder: Codex starts as in a folder marked untrusted, so the repository's own `.codex` (config, MCP servers, hooks, command rules) does not load; `~/.codex/config.toml` does. Codex then leaves the repository's `AGENTS.md` out too, and the first message of a new task says to read it. `false`: as before (see [threat model](threat-model.md#settings-a-repository-brings-itself)) | Shipped (measured on Linux, codex-cli 0.179.0 with a stand-in model) |
| `codex_subagent.write_reach = "project"` | what a write-mode Codex run may reach. `project`: its commands write in the task's folder and the temporary folder and have no network, whatever your own `~/.codex/config.toml` opens (`writable_roots`, `network_access`, an AI reviewer for commands that ask to leave the sandbox). `network`: the same with network, for work that installs or downloads. `config`: as your `config.toml` says, as before (with `security.credential_guard` on, the first two of those settings do nothing). Reading is not limited, and a line you wrote yourself in `[permissions.codex] write` or in a provider's `args` outranks it. When your config opens the network or other folders, ccx says so at the start. run.json `codex_write_reach` | On by default as a security fix (tried on Linux, codex-cli 0.180.0 with a stand-in model; not on Windows or macOS) |
| `[codex_subagent]` `mcp = false` | A Codex sub-agent starts without the MCP servers of your `~/.codex/config.toml`: ccx adds `-c mcp_servers.<name>.enabled=false` for each one that config starts, and the first message names them and asks the sub-agent to say in `open_questions` which one it lacked rather than work around it; when a run that is not done names one of them there, ccx goes on once with the servers on, in the same session when there is one, else afresh (`mcp_retry` in the receipt, with the full list of the servers turned off under `off`, and a line in its recap and `ccx show`; a resume of that run keeps them on and does not ask again; a server named like a common word, such as `github`, can be matched by a passing mention); otherwise the receipt names them too (`mcp_off`, and a line in its recap and in `ccx show`), whatever the sub-agent says. `true` or `ccx run --mcp` keeps them, and a run that goes on in an earlier session (`ccx resume`, or a new task continuing it without `--new`) keeps that session's `--mcp`; this holds for Claude too. Nothing is turned off when the child reads another Codex home than ccx (a provider's own `CODEX_HOME`, `CCX_AGENT_HOME` or `[subagent] clean` without `CODEX_HOME`). Only plain names (letters, digits, `_`, `-`) are turned off, others stay on; only the servers that config defines are named (an override for one no loaded config defines stops Codex); a repository's own `.codex/` servers load as before, by whether you trusted that folder. Lean tiers, `CCX_CODEX_ISOLATE=1` and arguments that carry `--ignore-user-config` do not load your config.toml and are unchanged. In 272 Codex runs of one machine (2026-12-01 to 12-22) none used those servers; they cost about 3.4k input tokens a start. The go-on with the servers on keeps `codex_subagent.write_reach`: Codex starts its MCP servers itself, outside the sandbox of the commands, so a write run without network still reaches them (codex-cli 0.177.3 on Windows: a stdio server reached 127.0.0.1 with network_access=false; a host outside the machine, Linux and macOS not tried) | Experimental: checked with codex-cli 0.177.3 against a stand-in model (2026-12-24), not run with a real model; the default agreed by the maintainer on 2026-12-24 |
| `[cold_start]`, `[lead_by_task]`, `[policy.*]` | tables for the keys above | as their keys |
| `[tiers.T0..T4]`, `[permissions.*]`, `[providers.*]`, `[pay_per_token.dsh]`, `[roles]` | models and efforts per tier, tool permissions, other model APIs (each pay-per-token one has a `daily_usd` cap), role table | Shipped; the Gemini CLI adapter and the Kimi, GLM, Qwen and OpenRouter providers through Claude Code are Experimental (adapted, not run for real; only DeepSeek ran for real) |

Source of the three measured switches: [report](research/2026-10-31-b3-lean-switches.md).

## One-off options worth knowing

| Option | What it does | Label |
|---|---|---|
| `ccx doctor --backfill-kinds` | put old learned outcomes under their kind of work (adds only; runs once) | Shipped |
| `ccx verify --sweep` | record "probably right" for finished runs with a passing ccx check and no unresolved review. No usable reviewer from another vendor counts as no review. Free-text self-reports alone leave the verdict open. A check on existing tests the sub-agent edited needs a review that really ran and passed; one on tests it wrote needs a review that held it against the task. Also runs quietly at session start (at most once every 10 minutes) | Shipped |

## Check that nothing was removed

Compare the command and option lists of the old and new tree: `python ccx.py -h --all` for the commands, and for each
command `python ccx.py <command> -h`. This page changes no code, so both lists are identical to the ones before it.

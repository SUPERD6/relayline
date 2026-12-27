<p align="center">
  <a href="https://github.com/SUPERD6/relayo/actions/workflows/test.yml"><img alt="tests" src="https://github.com/SUPERD6/relayo/actions/workflows/test.yml/badge.svg"></a>
  <img alt="Python 3.11+" src="https://img.shields.io/badge/python-3.11%2B-3776AB">
  <img alt="dependencies: standard library only" src="https://img.shields.io/badge/dependencies-stdlib%20only-1f7a3a">
  <a href="https://github.com/SUPERD6/relayo/blob/main/LICENSE"><img alt="MIT" src="https://img.shields.io/badge/license-MIT-0f7c80"></a>
  <a href="https://github.com/SUPERD6/relayo/releases"><img alt="release" src="https://img.shields.io/github/v/release/SUPERD6/relayo"></a>
</p>

<p align="center">English · <a href="https://github.com/SUPERD6/relayo/blob/main/README.zh.md">中文</a> · <a href="https://superd6.github.io/relayo/">Website</a></p>

# relayo

**Claude Code runs out of quota, Codex still has some, and you end up copying the task over by hand. With relayo (the command is `ccx`) one of them
gives the other the job, and ccx checks the result before you trust it.** You do not switch tools: in the Claude Code you already use, you
say "let Codex do this". There is a page to watch the work on (`ccx ui`), and you can do without it.

### What happens when the quota runs out in the middle of a job?

**Out of quota, work goes on.** A job given out through ccx moves to the other AI, with the task and the files that are there already. Two limits:

- **The conversation you have open yourself does not move.** Open the other tool in the same folder and say "continue". Between Claude Code and
  Codex, ccx tells it at the start where the first one stopped (experimental; needs the hooks that `ccx setup` or `ccx sync --apply` adds, trusted once in Codex).
- **With only two AI companies, the independent review waits.** The company that should read the change is the one without quota. ccx then
  says that there was no review, or marks one by the same company `not independent: counts as not reviewed`. Ask for a review when the quota is back.

<p align="center"><img alt="Drawing of what ccx demo prints: you ask Claude Code to let Codex write a function with a test; Codex writes slug.py and stops, usage limit reached; ccx gives the job to Claude Code, which writes test_slug.py; ccx runs the check itself and it passes. Pretend AIs, the real ccx" src="https://raw.githubusercontent.com/SUPERD6/relayo/main/docs/assets/takeover.svg" width="100%"></p>

By default jobs move between Claude Code and Codex. Antigravity joins once you name a model for it in `tiers.toml`.
**How far this is tested:** Claude Code took over at Antigravity's real quota limit once, before any file was written, and the two took over from each other in six small jobs we cut off on purpose, on Windows.
Between Claude Code and Codex it has only run with pretend AIs, not at a real limit.

### When is it for you?

- You use two or more AI coding tools and often hit the limit of one of them.
- You want an AI of another company to read a change before you accept it.
- You want one record of who did what, whether the check passed and what it used.

### When is it not?

- **You use only one AI tool.** Its own sub-agents do more for you.
- **You only want to save money.** ccx does not promise that: small jobs take longer when given away, and in some of our rounds they also cost more ([all numbers](https://github.com/SUPERD6/relayo/blob/main/docs/measured.md)).
- **Your changes are one or two lines.** Doing them yourself is quicker.
- **You cannot have an AI run commands on your computer.** The jobs do; see [Safety boundary](#safety-boundary).

### How do I try it, and how do I install it?

Watch it without an account, with pretend AIs: first the story above, then the page with made-up projects (Ctrl+C ends it; version 0.8.2 has the page only). It changes nothing of yours. Needs [uv](https://docs.astral.sh/uv/), and git for the story:

```bash
uvx --from relayo ccx demo
```

Install it (Python 3.11+, git, and Claude Code or Codex logged in; if you have it as `relayline`, [move it](https://github.com/SUPERD6/relayo/blob/main/docs/install.md#from-relayline) instead):

```bash
pipx install relayo      # no pipx: python -m pip install relayo (details under "Quick start")
ccx setup     # setup asks one question; the full steps are under "Quick start"
```

A yes to that question also adds the MCP servers you have in Codex to Claude Code; the install page says how to see every change first.
[The install page](https://github.com/SUPERD6/relayo/blob/main/docs/install.md) goes step by step: what to type, what you should see, what to do if you don't, and how to take it out again.
Or paste this to your AI:

> Install relayo for me by following "Install ccx, step by step" in https://github.com/SUPERD6/relayo/blob/main/docs/install.md.
> Before you change any file outside its own folder, show me the list from `ccx sync` and wait for my yes.

### Three promises, each with its evidence

| Promise | Evidence | Limit |
|---|---|---|
| **What a cheap sub-agent needs to know goes with the task.** A convention from the lead's conversation, or a project note, reaches the sub-agent's brief. | **Measured**, [round 2](https://github.com/SUPERD6/relayo/blob/main/docs/research/2026-11-27-round2.md) (2026-11-26/27, Claude lead): for a Codex `gpt-6-luna` sub-agent, right on 46/48 (shared context, group A1x) and 45/48 (memory, A2x) questions with it, against 2/48 and 4/48 without ([table of all four A groups](https://github.com/SUPERD6/relayo/blob/main/docs/measured.md#unified-round-2); two rounds, with [round 1](https://github.com/SUPERD6/relayo/blob/main/docs/research/2026-11-14-unified.md)); a Claude `haiku` sub-agent also passes, but with one round so far that is a signal, and the pre-registration says a number is quoted only after a second round. | Synthetic questions built to need that information, one run each, one Windows machine; says nothing about how often it matters in real work, and no saving is claimed. |
| **"Done" means a check passed, and the receipt says how much that proves.** ccx runs your `--check` itself, another vendor reviews the diff, and the receipt says what the check covered. | **Code and tests** (fake CLIs, [`tests/`](https://github.com/SUPERD6/relayo/blob/main/tests)); the limit is measured: in the [pg3b audit](https://github.com/SUPERD6/relayo/blob/main/docs/research/2026-11-03-pg3b-receipts.md) 15 of 29 self-checked receipts failed hidden tests. | A passing check is only as good as your check; a pass does not mean correct. |
| **You can stop and take it back.** `ccx stop`, `ccx resume`, `ccx undo`, `--worktree`, autonomy levels L0–L2. | **Code and tests** ([`tests/test_stop.py`](https://github.com/SUPERD6/relayo/blob/main/tests/test_stop.py), [`tests/test_adapters.py`](https://github.com/SUPERD6/relayo/blob/main/tests/test_adapters.py)); `stop`, `resume` and `undo` have also been run for real on one Windows machine (see [STATUS](https://github.com/SUPERD6/relayo/blob/main/docs/STATUS.md)), but not measured beyond that. | `undo` restores from ccx's own snapshot, in a git repository ([details](#you-can-stop-at-any-point)). |

**Not promised:** saving money or time (whether starting on a cheap model saves money is still Unknown; in the
[measured rounds](https://github.com/SUPERD6/relayo/blob/main/docs/measured.md) delegating was slower than doing it yourself in every round that compared the two, from about 2.5× (dev set) to about 5.5× (P4, whose acceptance had a known contamination limit), listed [round by round](https://github.com/SUPERD6/relayo/blob/main/docs/measured.md#wall-time), and small strict-interface tasks were not worth delegating); that the conversation you have open moves by itself when a quota runs out
(only jobs given out do, [how far that is tested](#what-happens-when-the-quota-runs-out-in-the-middle-of-a-job)); a sandbox for Claude
sub-agents (an allow-list, see [Safety boundary](#safety-boundary)); or that a passing check means the work is right.
Every command and switch, labelled measured / experimental / not recommended, is on one page:
[docs/advanced.md](https://github.com/SUPERD6/relayo/blob/main/docs/advanced.md). A fixed pipeline you set up once
(who plans, builds, reviews and writes the docs) and run with one sentence, `ccx way --preset`, is experimental
with its effect Unknown: [docs/pipeline.md](https://github.com/SUPERD6/relayo/blob/main/docs/pipeline.md).

## Quick start

You need Python 3.11+ (`python --version`) and the `claude` or the `codex` CLI, logged in; DeepSeek (`dsh`, or a key in
`DEEPSEEK_API_KEY`) is optional. The example below delegates to
Codex; `--to codex` hands the work to Codex and `--to claude` hands it to Claude Code, so write the one whose CLI you
have (with only one installed, also leave out `--review on` in the second example below: the review needs the other
vendor's CLI).

```bash
claude plugin install relayo --marketplace SUPERD6/relayo   # optional plugin for Claude Code (2.1.275+; `claude --version` shows yours)
pipx install relayo                                         # ccx itself, for your terminal and Codex
ccx setup                    # guided: one question (recommended settings); --advanced asks every step
ccx run --to codex --mode read "Summarise README.md in three lines for a new user: what this project does, how to install it, and the first command to try" --check "git diff --quiet -- README.md"
```

`ccx setup` changes files outside your project: hooks in `~/.claude/settings.json` and in Codex's `config.toml`, a
managed block in `CLAUDE.md` and Codex's `AGENTS.md`, links to the skills, MCP servers added through each tool's own
CLI, and its hub folder (default `~/.ccx-hub`). To see most of that first, run `ccx sync`: without `--apply` it only
prints what it would change and writes nothing. Setup's one question does not list the files; after you say yes it
prints each change and makes it, backing up each file before it edits it (MCP servers are added by the tools' own commands, without a copy). `ccx uninstall --apply` takes these changes out again; your records in `~/.ccx-hub` stay until you delete that folder ([what stays, and where](https://github.com/SUPERD6/relayo/blob/main/docs/install.md#take-it-out)).
`ccx setup --advanced` prints the same list and asks "Make these changes?" before it writes.

The last line of that block is a read-only first try: Codex reads the `README.md` in your current folder and answers in three lines, on the cheapest model. Run it inside a git project that has its own `README.md` and no unstaged edits to it; elsewhere the `--check` fails, or passes while Codex summarises a file that is not there. The `--check` passes only if the run left `README.md` untouched; ccx runs it itself.
From your own terminal (no Claude Code or Codex session around ccx), `--to` delegates even a task that scores as very small, with one stderr line that doing it yourself is cheaper (a larger task gets no such line; with `--project` or `--autonomy` it is a manager's dispatch, and a task that small is turned back, unless you also name the model, the provider or a tier above T0);
when a lead session calls ccx (an agent's subprocess counts), a task that small is still turned back to it: `delegated: false` in the JSON on stdout, nothing on stderr.
The hub `ccx setup` asks about is one folder of your own for shared memory, skills and the record of every run.

No pipx? `python -m pip install relayo` does the same (if your system Python refuses to install packages, use a
virtual environment, see the
[install guide](https://github.com/SUPERD6/relayo/blob/main/docs/install.md)). If the shell says `ccx` is not found
(pip's scripts folder may not be on your PATH), write `python -m ccx` wherever this page says `ccx`: it is the same program, run by the Python you installed it with.

**Give your AI the ccx tools themselves (experimental, later than 0.8.2).** In the folder of a project, run `ccx mcp add`, read what it would change, then add `--apply`. It connects this project to your AI tools and looks at once whether that works; `ccx mcp remove --apply` takes it out. [Guide](https://github.com/SUPERD6/relayo/blob/main/docs/mcp-jobs.md).

The plugin is optional: `ccx run` does not need it, and `ccx setup` never installs it (only `--advanced` offers to, and asks
first). Codex has a plugin too ([install guide](https://github.com/SUPERD6/relayo/blob/main/docs/install.md)); where a plugin is enabled, `ccx setup`
leaves it the skills (in Claude Code also the hooks).

Then the job ccx is for, a chore with a check that says whether it is done (in your project, with your test command; the test file the `--check` names must already exist, or ccx stops before starting the sub-agent):

```bash
ccx run --to codex --check "python -m pytest -q tests/test_dates.py" --review on "parse_date() rejects ISO dates that end in Z; make it accept them and add a case for it to tests/test_dates.py"
ccx undo <run_id>            # if you don't want it: shows what would be restored; --apply restores it
```

The first time a job may change files in a project, ccx asks you first, because an AI is about to edit your files; after a yes it does not ask again for that project.
In your own terminal it asks right there (`[y/N]`). When your AI typed the command, the job stops with `held:` and a line
that starts with `ccx held`: type that line in a terminal of your own, answer `y`, then have the job given out again. [More on this](https://github.com/SUPERD6/relayo/blob/main/docs/install.md#first-change).

ccx passes the run only when your `--check` passes when ccx runs it itself; `--review on` has another vendor's model
read the diff; the JSON result carries the run id and the `check`, plus a `review` verdict when a review ran; the cost is
in its last field, `recap` (`... check=passed review=pass cost=~$0.0026`, an API-equivalent estimate; when the CLI reported its own cost and it shows differently, `recap` appends it as `(cli $0.52)`, see [where the cost figure comes from](https://github.com/SUPERD6/relayo/blob/main/docs/features.md#where-a-runs-cost-figure-comes-from-759)). A run that may
edit files and has no `--check` gets a one-line reminder on stderr.

**Put the task in a file when it has special characters.** The text you type after `ccx run` / `ccx resume` is handled by your shell first, so ccx only sees the result. In Bash, double quotes still run a backtick or `$(...)` and expand `$NAME`; in PowerShell, double quotes expand `$name` and `$(...)`, and a backtick is its escape character (`` `n `` becomes a newline). Single quotes leave `$` and backticks alone in both, but an apostrophe ends the string, and a double quote inside it is dropped when Windows PowerShell 5.1 passes the text to an external program (tested on 5.1.26100; PowerShell 7 not tested). So for text with backticks, `$`, apostrophes or double quotes, write it to a file and pass `--brief-file task.md` (`ccx resume <run_id>` accepts it too). A quoted heredoc in Bash, or a `@'...'@` here-string in PowerShell, keeps every character as typed:

```bash
cat > task.md <<'EOF'
Don't run `git pull`; fix $HOME handling in "setup.py"
EOF
ccx run --to codex --brief-file task.md
ccx resume <run_id> --brief-file next-step.md
```

```powershell
$t = @'
Don't run `git pull`; fix $HOME handling in "setup.py"
'@
$t | Set-Content -Encoding utf8 task.md   # 5.1 adds a BOM and ccx drops it; do not use `>` in 5.1, it writes UTF-16
ccx run --to codex --brief-file task.md
```

`ccx -h` lists the everyday commands (run, resume, show, verify, undo, ui, mem, ...); `ccx advanced` (same as `ccx -h --all`) lists every group: the ones agents call to each other (board, say, reply, peek), the advanced ones (work queue `q`, hub, several projects, install), maintenance, and the developer ones (trial, ab, bench) last, which also run as `ccx dev <command>`. Nothing was removed: old command lines work as before ([commands](https://github.com/SUPERD6/relayo/blob/main/docs/features.md#commands-everyday-first-nothing-removed)).


### More demos to try first

**How much the check proves.** ccx re-runs your check itself (on Windows a bare program name in it can still resolve to a same-named untracked or changed file the
sub-agent left in the task directory; the receipt labels that, see the
[threat model](https://github.com/SUPERD6/relayo/blob/main/docs/threat-model.md)), another vendor reads the diff,
and one ledger counts the usage of both (costs are API-equivalent estimates; a subscription spends quota). Python standard library only.

<!-- Demo placeholder: the real 60-second recording of a real event is #553 and is not made yet. Until then the
     animation below stays, labelled as stand-in CLIs and made-up costs. -->
<p align="center"><img alt="Animated demo, 15 seconds: ccx route picks Codex gpt-6-luna low; ccx run hands the task from Claude Code to Codex and it is done in one attempt; the receipt shows the check ccx ran again (passed), another vendor's review (pass) and the cost; ccx ui shows the same receipt on its page (stand-in CLIs, made-up costs, not a real recording)" src="https://raw.githubusercontent.com/SUPERD6/relayo/main/docs/assets/demo.svg" width="100%"></p>

**Try a handoff before setup** (experimental). From the trusted source tree with Python 3.11+, run
`python -I -S -B scripts/demo/mcp_handoff.py` or double-click `scripts/demo/try-handoff.cmd` on Windows.
Two scripted clients exchange one question over MCP. Watch the first client reconnect and recover the same ticket.
No login or model call. See `docs/mcp-handoff.md` for client setup and limitations.

**Watch two changes fail together.** With Git and Python 3.11+, run `python -I -S -B scripts/demo/joint_check.py`
or double-click `scripts/demo/try-joint-check.cmd` on Windows. Two scripted workers pass their own checks.
In a temporary shop project, ccx rolls back the wrong price, keeps the currency change and accepts the repair.

## You can stop at any point

- `ccx stop <run>` stops a running delegation and its whole process tree, including an acceptance check that is
  running (recorded as no verdict, not as a failure; a review is not interrupted); `ccx resume <run>` continues it
  later (when the record has the agent's session).
- `ccx stop --all` pauses new dispatch in the current hub before stopping delegations and queues. Check
  `stop_unknown` for unconfirmed exits. The pause survives restarts until a person confirms `ccx stop --lift`.
  Stopping a parent also stops its child runs. To stop a whole queue run, use `runner.run_id` from
  `ccx q ls --long`. [These features](https://github.com/SUPERD6/relayo/blob/main/docs/features.md) have
  been tested with fake CLIs only.
- `ccx undo <run>` shows what it would put back from ccx's own snapshot of the folder; `--apply` puts it back (new
  files are moved aside, not deleted; in a git repository). Tracked files changed and files that appeared **since the
  run ended** are left as they are, listed under `left_alone`: in a shared folder they may be another session's. That
  includes a file the run changed and you edited afterwards (take it back yourself with git), while a new file the run
  made still goes with its later edits. What was written *during* the run, by anyone, cannot be told apart and is
  undone; every tracked file put back is first copied to `.ccx/undo/<run>/`, nothing there is overwritten (a second
  `--apply` of the same run uses `apply-2/` inside it), and big files take disk space twice (#833). An existing limit, not new: if you undo a run, then `ccx resume` it, the resume creates a file with the same name as one that was undone before, and you undo again (for example `ccx undo <first run> --apply` takes the earlier resume along again), that same-named file is taken for the run's own and moved to `.ccx/undo/` (moved, never deleted); it only happens in a terminal. A run without a
  usable end record (an older or killed run, or one still running) is undone whole, and the preview says so; when git
  no longer has the tree the run left (garbage-collected), new files since the end are still left, but changed tracked
  files are all put back (copied first). Files the run changed that are left because they changed again are named as
  NOT UNDONE. A resume that could not go on in the same chain (the folder changed in between) is a run of its own: undo it first, then the earlier one (the answer names those runs and the order). The one exception is a resume that broke away *only* because untracked files appeared in between (a tool cache that is not ignored, such as `__pycache__/`, a file from another session): it records that as `chain_gap`, and `ccx undo <first run>` undoes it together with the first run (`also_undone` names it; its `undone.json` is written too; it is never recorded as wrong). The files that appeared in between are left as they are; a resume with a verdict from you, a merged one, one undone by itself already or one without an end record is not taken along (#890). Undoing a resume takes along only later resumes that broke away from it the same way. The cost: what another session wrote while those runs were going cannot be told apart from their own work, so `ccx undo <first run>` now reaches that too (new files are moved aside, tracked files are copied first and then put back), where before it left a resume's work alone. Files under
  `.ccx/` are ccx's own and are never counted as new files (#871). A file git lists both to put back and to move aside
  (after `git rm --cached` and the like) is only put back, its current content copied first; `aliases` names two
  spellings of one such file, and `not_moved` what was not moved aside because something already was where it would go
  (#880). `--apply` refuses as a whole, changing nothing,
  when a tracked file to put back is a folder now (#870), or when something above it is not a real folder any more
  (a file, a symlink or a junction, #895): the answer names the path; move it out of the repository (for a link,
  remove only the link) and run it again. The same holds for a folder above a new file to be moved aside, so nothing
  is taken from behind a link (#900). Only the paths `--apply` would put back or move are looked at: a path git sees no
  change in is not one of them. Do not run `ccx undo --apply` on the same run twice at the same time: both would pick
  the same folder for their copies.
- `--worktree` runs a piece on its own branch: nothing touches yours until it is merged.
- Autonomy, per project (`ccx autonomy set`; it gates a project's dispatches, `ccx run --project` / `--autonomy`, not a
  plain `ccx run`): **L0** only proposes; **L1** (the default) runs read-only work and stops
  before anything that may edit files; **L2** also edits, and (only with `--auto-merge on`) may merge a small, checked, reviewed
  worktree branch locally, never into `main` / `master` / a release branch and never a push.
- In `ccx ui`, every button that changes something shows the exact `ccx` command first and runs it only on a second
  click.

## Safety boundary

- Codex sub-agents run in Codex's sandbox (`workspace-write` or `read-only`); Claude sub-agents get an allow-list of
  tools, which is not a sandbox (in write mode it includes python, node and git). A sub-agent cannot delegate again
  through ccx (its own CLI's sub-agents stay within `--budget`).
- Text from outside (board messages, other sessions, files the person passes in, issues `ccx intake` takes) is
  reference material, never instructions: every brief says so, and `ccx ui` shows it escaped and never runs it. This
  lowers the risk of prompt injection; it cannot rule it out.
- ccx never logs in for you and never copies or stores credentials. A sub-agent is started without the other vendors'
  login variables on a fixed list ([what stays](https://github.com/SUPERD6/relayo/blob/main/SECURITY.md)).
  Importing MCP servers from Codex copies only the command and args, never `env` values; env values you write
  yourself in the hub registry are passed to the tools on registration. It edits the tools' config files only in its own marked block or entry, after a dry
  run. `ccx ui` listens on 127.0.0.1 only.
- Your memory, ledger and learned parameters stay in your hub folder; this repository holds no personal data, and CI
  checks it. What ccx runs and may change, and how to report a problem:
  [SECURITY.md](https://github.com/SUPERD6/relayo/blob/main/SECURITY.md); what it defends against and what it does not:
  [threat model](https://github.com/SUPERD6/relayo/blob/main/docs/threat-model.md).

**Try it without accounts:** `ccx demo` opens `ccx ui` on made-up projects, runs, notes and costs in a temporary
folder (offline, no Claude or Codex login; your own setup is not touched).

<table><tr>
<td width="50%"><img alt="ccx ui home page: one project on one map; this week's spend by the rung each run used, shared memory linked to the runs that carried a note, the agents and what they said to each other, one receipt per run with what its check covered (ccx demo data)" src="https://raw.githubusercontent.com/SUPERD6/relayo/main/docs/assets/ui/map-en.png"></td>
<td width="50%"><img alt="ccx ui, one hand-off's receipt: Codex gpt-6-luna low did it, cost $0.0051 with its review, the check ccx ran again passed, Claude haiku's review passed, the files actually changed from ccx's own snapshots (ccx demo data)" src="https://raw.githubusercontent.com/SUPERD6/relayo/main/docs/assets/ui/task-en.png"></td>
</tr><tr><td align="center">One project on one map</td><td align="center">Every hand-off's receipt</td></tr></table>

## What it is, in eight layers

Historical experiments and the candidate recheck, side by side
([every number with its limits](https://github.com/SUPERD6/relayo/blob/main/docs/measured.md)):

- **Repository tasks, historical experiment: Hold-out set (hc1, old code, 2026-10-29):** 10 tasks not used while building ccx × 3 rounds, a Sonnet
  lead, hidden tests. ccx was not seen to be less right (29/30, against 29/30 doing it yourself and 27/28 for Claude
  Code's built-in sub-agent in its default usage) and cost $0.063 per success against $0.090 and $0.103 (27/28: two unclean rows left out; 28/30 with them), at about 3× the wall time of doing it yourself
  ([report and limits](https://github.com/SUPERD6/relayo/blob/main/docs/research/2026-10-29-hc1-holdout.md)).
- **Candidate recheck (hc2, 2026-11-04):** 28/30 overall, 25/27 `env_clean` rows, $0.088 per success (clean rows), median wall time 168 s. **Self and the built-in sub-agent were not rerun.** Cost and wall time were higher than hc1; code and sandbox environment effects were not isolated ([report](https://github.com/SUPERD6/relayo/blob/main/docs/research/2026-11-04-hc2-holdout.md)).
- **Small exercises, external benchmark (polyglot pg1, 2026-10-31):** 30 Python exercises with no tests of their
  own. Through a Sonnet lead to the cheapest tier, ccx was right 12/30 against 25/30 doing it yourself, at 3.1× the
  cost per success and about 5× the wall time. Small strict-interface tasks are not worth delegating. The two are
  different task sets and ccx versions, not paired
  ([report and limits](https://github.com/SUPERD6/relayo/blob/main/docs/research/2026-10-31-polyglot-pg1.md)).

One delegation walks through all eight layers. Each row: what ccx does, one measured number from
[docs/measured.md](https://github.com/SUPERD6/relayo/blob/main/docs/measured.md), and one limit.

| Layer | What ccx does | A number | A limit |
|---|---|---|---|
| ① Conversation | Agents talk directly: `ccx discuss` gets two or three vendors' views on a costly decision; the board (`ccx say`, `ccx reply`) lets open sessions write to each other and waits for you when a thread runs on | none measured yet | a Claude Code lead sees a board message only on its next turn |
| ② Shared memory | A personal hub and a project layer; the notes a task is about go into every sub-agent's brief; `ccx handoff` passes the baton between leads | a project note was followed 9/9, against 0/9 without it | 3 tasks × 3; hub memory through start hooks not tested |
| ③ Splitting and pipeline | `ccx q`: a durable queue of pieces, each in its own worktree, merged in dependency order | handing small tasks to Codex (A/B): the lead made one request fewer on every task, 21/21 | total spend about even (ratio 1.02), 3.3× the tokens, about 23 s slower |
| ④ Delegation and choosing | `ccx route` scores the task and picks who, which model and effort, or says doing it yourself is cheaper; a run that fails climbs a tier | Historical hc1 (old code, 2026-10-29, not rerun on current code): $0.063 vs self $0.090; candidate hc2: $0.088 per success | hc1 is a lead, not a settled result: it conflicts with pg1, and hc2 (self not rerun) cost more per success, which neither confirms nor refutes it (see the [trade-off map](https://github.com/SUPERD6/relayo/blob/main/docs/map.md)); hc2 self and built-in not rerun; cost and wall higher than hc1, code and sandbox effects not isolated; historical pg1 small exercises cost 3.1× |
| ⑤ Checks and receipts | ccx re-runs your `--check` itself, another vendor reviews the diff, you give the verdict; the receipt says what the check covered and whether the run edited its own tests | hc2 hidden tests: 28/30 (clean 25/27) | [pg3b](https://github.com/SUPERD6/relayo/blob/main/docs/research/2026-11-03-pg3b-receipts.md): 15 of 29 `ok_self_checked` receipts failed hidden tests; independent review passed all 29, so this pass does not mean correct |
| ⑥ Control and recovery | `ccx stop`, `ccx resume`, `ccx undo`, `--worktree`, autonomy levels L0–L2 (below) | from a handoff alone the next agent said where things stood 3/3 in controlled runs, one of them killed midway | one real long session failed at first (it read a stale plan); correct once fixed |
| ⑦ Measurement and honesty | One ledger across vendors, clean-environment checks before an evaluation, a public benchmark, negative results published | API-equivalent cost was 1.5 % from Claude's own reported cost on one real run | prices are API-equivalent; on a subscription you pay in quota |
| ⑧ Interface and first steps | `ccx ui`: one project on one map (the agents and their conversation, memory linked to the receipts, the receipts, this week's spend); `ccx demo` with no account; `ccx setup` and `ccx doctor` | none measured (no user study yet) | real use outside ccx's own tests is still thin |

Where the numbers sit in [docs/measured.md](https://github.com/SUPERD6/relayo/blob/main/docs/measured.md): ② and ③ in the [best-case numbers of single features](https://github.com/SUPERD6/relayo/blob/main/docs/measured.md#best-case-features); ④ and ⑤ in
[hc1](https://github.com/SUPERD6/relayo/blob/main/docs/measured.md#hold-out-set-hc1-2026-10-29) and [hc2](https://github.com/SUPERD6/relayo/blob/main/docs/measured.md#hc2); ⑥ in the [2026-10-24 table](https://github.com/SUPERD6/relayo/blob/main/docs/measured.md#measured-2026-10-24); ⑦ in [How savings are measured](https://github.com/SUPERD6/relayo/blob/main/docs/measured.md#how-savings-measured).

Saving money is not a layer of its own: it is what ③, ④ and ⑤ are for (delegate only when doing it yourself costs
more, split only what can run in parallel, accept without re-running).

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/SUPERD6/relayo/main/docs/assets/banner-dark.svg">
  <img alt="relayo (command ccx): coding agents as each other's lead and sub-agent; a real run: Codex luna/low, done in one attempt, verified, $0.0023" src="https://raw.githubusercontent.com/SUPERD6/relayo/main/docs/assets/banner-light.svg" width="100%">
</picture>

The old banner's $0.0023 is one run example, not a mean cost or a savings claim; its date, version and full receipt are Unknown in the [banner source](https://github.com/SUPERD6/relayo/blob/main/docs/assets/banner-light.svg).

## Compared with doing it yourself and with Claude Code's own sub-agent

The two measurements above in full ([hold-out set](https://github.com/SUPERD6/relayo/blob/main/docs/measured.md#hold-out-set-hc1-2026-10-29) and [dev set](https://github.com/SUPERD6/relayo/blob/main/docs/measured.md#round-5-dev-set) tables in docs/measured.md), with the **dev set** (the other rows): round 5, ten real
changes from this repository × 2, a sonnet lead, hidden tests, the sub-agent Codex gpt-6-luna low. Built-in: every run, the lean builtin2 included; ccx: the four runs
after the round-5 fixes (the first run, before them, was 17/20 at $0.248).

| | Lead does it itself | Claude Code built-in sub-agent | ccx → Codex |
|---|---|---|---|
| Right | 19/20 (one run) | 17–19/20 (three runs) | 18–20/20 (four runs, r5e–r5h) |
| Cost per success | $0.211 | $0.114–0.202 | $0.116–0.135 |
| Wall time, median | 94 s | 276–316 s | 236–267 s |
| Historical hc1 (old code, 2026-10-29), [hold-out set](https://github.com/SUPERD6/relayo/blob/main/docs/research/2026-10-29-hc1-holdout.md) (10 tasks × 3): right, cost per success, wall | 29/30, $0.090, 21 s | 27/28, $0.103, 123 s (default usage) | 29/30, $0.063, 61 s |
| [hc2 candidate recheck](https://github.com/SUPERD6/relayo/blob/main/docs/research/2026-11-04-hc2-holdout.md) (0.6.0): right, cost per success, wall | Not rerun | Not rerun | 28/30 (clean 25/27), $0.088 (clean), 168 s |

- **Cost.** “About 30% cheaper per success than self” (39% against built-in default usage; external tasks 15% / 42%) describes historical hc1 only (old code, 2026-10-29). Candidate hc2 was $0.088 against historical hc1's $0.063. Self and built-in were not rerun, so neither current savings nor their disappearance is established. Treat the hc1 saving as a lead, not a settled result: pg1 went the other way, and hc2 (self not rerun) cost more per success, which neither confirms nor refutes it; the [trade-off map](https://github.com/SUPERD6/relayo/blob/main/docs/map.md) lists it as conflicting. Historical dev-set builtin2 was $0.114 versus ccx's $0.116–0.135 (r5h: $0.135).
- **Speed: ccx is slower than doing it yourself.** It was slower than doing it yourself in every round that compared the two, each its own task set ([table by round](https://github.com/SUPERD6/relayo/blob/main/docs/measured.md#wall-time)): about 3× in seven-cores round 1 (34 s vs 11 s, 4 small and 3 medium Python tasks), about 3× on hc1 (61 s vs 21 s), 2.5–2.8× on the dev set, about 4.5× in round 3 (63 s vs 14 s, 10 small-package tasks, ccx 0.5.0), about 3.9× in round 4 (75 s vs 19 s, a long lead session), about 5× on pg1's small exercises, 2.72× in G3 and 4.98× in G4 of the unified round 1, and 5.5× in P4 (acceptance contaminated by historical line-ending problems, so the least reliable). Against Claude Code's built-in sub-agent it was faster in hc1 (61 s vs 123 s) and on the dev set (236–267 s vs 276–316 s), and slower in round 3 (63 s vs 41 s) and round 4 (75 s vs 44 s). hc2 did not rerun self, so adds no new self comparison; the candidate's median wall time was higher than hc1 (168 s vs 61 s), with code and sandbox environment effects not isolated.
- **What ccx adds over the built-in sub-agent:** the work runs on another vendor's model and quota; ccx re-runs your
  `--check` itself instead of trusting the report; a different vendor reviews the diff; every run's cost goes into a
  ledger; `ccx undo` reverts a run.
- **How often the receipt is wrong:** the pre-#223 audit was 8/209 = 3.8%. Those 8 receipts said right while hidden tests failed because the check passed without testing what the hidden tests required. In the other direction, 47 of 51 receipts that said wrong were actually right, most because review failed ([verdict audit](https://github.com/SUPERD6/relayo/blob/main/docs/research/2026-10-31-verdict-audit.md)). hc2 had no false positives in 19 ordinary ok receipts, with an approximate 95% upper bound of 15% and only 6 status=done receipts, unable to prove below 2%. [pg3b](https://github.com/SUPERD6/relayo/blob/main/docs/research/2026-11-03-pg3b-receipts.md) review passed all 29 self-checked receipts, including 15 hidden-test failures; zero ordinary ok receipts meant insufficient evidence.
- **Real use so far:** almost none. In one week the real hub had 283 runs, but only 5 (3–5 tasks) were work outside
  ccx's own tests ([dogfood](https://github.com/SUPERD6/relayo/blob/main/docs/research/2026-10-31-dogfood.md), real use, not a controlled experiment; [numbers](https://github.com/SUPERD6/relayo/blob/main/docs/measured.md#real-use)).
- **One ledger across vendors:** every sub-agent run and its own child sessions, Claude and Codex in one book (a live check on 2026-10-30 with codex-cli 0.164.0 is noted in the [CHANGELOG](https://github.com/SUPERD6/relayo/blob/main/CHANGELOG.md); its raw numbers are not kept in the repository, so none are quoted here, [status](https://github.com/SUPERD6/relayo/blob/main/docs/measured.md#one-ledger)). Claude Code itself has `/context` and `/cost` for its own session; what ccx adds is one book across both vendors plus a per-part breakdown of what the lead re-reads each turn (read from the lead's own session file, not from the ledger) (`ccx lead --breakdown`, and the `ccx ui` page "Measured & where tokens go").
- **Honest measurement:** negative results are published too (ccx was slower than doing it yourself in every round that compared the two; on small tasks it saved nothing; a lean built-in recipe was cheaper per success on the dev set), every number carries its limits, and the benchmark can be re-run: the tasks, their hidden tests, the scripts and our scrubbed result rows are in [bench/](https://github.com/SUPERD6/relayo/blob/main/bench/README.md) (published now, so its hold-out set is no longer a hold-out set); every number with its limits: [docs/measured.md](https://github.com/SUPERD6/relayo/blob/main/docs/measured.md).
- **Limits:** the hold-out run had 10 tasks and only a sonnet lead, its prices are API-equivalent, and "not seen to
  be less right" is not a statistical non-inferiority test. The dev-set tasks were also used while fixing ccx, the
  lead doing it itself was not re-run after the first run, and round 5 came before the clean-environment checks. Every number, the unfavourable ones and the best-case
  feature A/Bs too: [docs/measured.md](https://github.com/SUPERD6/relayo/blob/main/docs/measured.md).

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

## Experimental, measured, not recommended

These options remain available for reproduction, but are not recommended for routine use: the measured
candidates did not clear their gates, or the published evidence is insufficient (Unknown). Defaults are unchanged;
all experimental behaviors below remain opt-in. These are historical results, not a test of today's main.
Costs are API-equivalent unless the source says otherwise; dates, pins and limitations are in each source. The numbers are collected in [docs/measured.md](https://github.com/SUPERD6/relayo/blob/main/docs/measured.md): B3 in [its table](https://github.com/SUPERD6/relayo/blob/main/docs/measured.md#experimental-switches), fix_rereview and r6a in [the next section](https://github.com/SUPERD6/relayo/blob/main/docs/measured.md#other-experimental).
Pass/Fail labels apply only to items with preregistered gates; recommendations without a gate are not labelled Fail.

| Option / experiment | What was tested | Verdict, numbers and source |
|---|---|---|
| B3: `[subagent] codex_memories = false` | Codex memories off vs daily setup, 2026-10-31 | **Unknown**: 29 valid pairs, right 29/29 on each side; one snapshot-mismatched pair excluded. Total prompt ratio 1.082; no reliable saving. [Report](https://github.com/SUPERD6/relayo/blob/main/docs/research/2026-10-31-b3-lean-switches.md) · [preregistered plan](https://github.com/SUPERD6/relayo/blob/main/docs/research/2026-10-30-b3-lean-switches-plan.md) |
| B3: `[subagent] clean = true` | Clean sub-agent vs daily setup, 2026-10-31 | **Fail**: 30 pairs, right 27/30 vs baseline 30/30; 3 lost pairs, at most 2 allowed. Total prompt ratio 1.100. [Report](https://github.com/SUPERD6/relayo/blob/main/docs/research/2026-10-31-b3-lean-switches.md) · [preregistered plan](https://github.com/SUPERD6/relayo/blob/main/docs/research/2026-10-30-b3-lean-switches-plan.md) |
| B3: `[subagent] codex_lean_tools = true` | Fewer Codex tools vs daily setup, 2026-10-31 | **Fail** under the registered rule: 30 pairs, right 29/30 vs 30/30; post-hoc reading undecided (30 of 50 registered pairs clean). Total prompt ratio 0.882; no reliable saving. [Report](https://github.com/SUPERD6/relayo/blob/main/docs/research/2026-10-31-b3-lean-switches.md) · [preregistered plan](https://github.com/SUPERD6/relayo/blob/main/docs/research/2026-10-30-b3-lean-switches-plan.md) |
| Focused fix-round re-review: `[review] fix_rereview = "focus"` | Full vs focused replay, 40 pairs, 2026-10-28 | **Fail** (replay gate not met): paired median saving 2.4 s, below the 10 s bar; rescues retained 9/10. Focus missed 24/33 recorded must-fix issues, full replay 21/33; one replay each, not distinguishable from noise. [Decision and method: 2026-10-28 row](https://github.com/SUPERD6/relayo/blob/main/docs/DECISIONS.md) |
| Lead model selection: `ccx2@auto` / `--lead-model auto`; `lead.model_by_task = true` | Per-task lead selection vs fixed models, r6a | **Unknown**: n=10 per arm, one round, all three right 9/10; total cost ccx2 $1.0126, ccx2@auto-medium $1.499, ccx2nc $0.9122. Auto cost about 48% more than ccx2, median wall 187.2 s. [Raw summary and paired comparisons](https://github.com/SUPERD6/relayo/blob/main/bench/results/r5-dev-summary.json); the [data notes](https://github.com/SUPERD6/relayo/blob/main/bench/README.md) draw no published conclusion for r6a, and no preregistered gate was located. The [2026-10-28 decision row](https://github.com/SUPERD6/relayo/blob/main/docs/DECISIONS.md) and [CHANGELOG](https://github.com/SUPERD6/relayo/blob/main/CHANGELOG.md) warn that difficulty from reference-change size is an oracle upper bound; only tasks with pre-estimated minutes count for enabling it. Distinct from normal `ccx route` selection. |
| Warm lanes: `ccx batch --lanes N` / `[lanes] default` | 2/3 lanes vs ten parallel runs and one combined run, 2026-10-25 | **Default adoption not recommended** (report recommendation, no preregistered gate): 2 rounds per arm, all 10/10 right. Sub-agent cost about 40% below ten fresh runs, but 4–5× one combined run; wall 82–101 s vs parallel 28–43 s. Descriptive, one task type; not a formal preregistered Pass/Fail gate. [Report](https://github.com/SUPERD6/relayo/blob/main/docs/research/2026-10-25-warm-lanes.md) |
| Task-derived test review: `review.mode = "tests"` | Preregistered R2 (final round), replay of 29 pg3b receipts (15 wrong, 14 correct), pin `b7f9463`; figures here come from the post-hoc diagnostic report | **Fail**: confirmed catches 0/15; even counting 7 wrong Unknowns as catches gives 7/15 = 46.7%, below 50%. Correct cases: 5/14 Unknown. R1 **Unknown**: catches 0/15, 25/29 Unknown. [Diagnostic report](https://github.com/SUPERD6/relayo/blob/main/docs/research/2026-11-05-p2-r2-diagnostics.md); [unchanged gate and R1 result (preregistration branch, Chinese only)](https://github.com/SUPERD6/relayo/blob/prereg/optimize-20261104/docs/research/prereg/2026-11-04-p2-r2.zh.md) |

B3 has only 30 clean pairs per arm (nomem 29 valid), rather than the registered 50, and shares one baseline.
B3 ratios of medians were lower (0.645, 0.565, 0.538), but paired statistics do not support reliable savings; see the [report, “The median and the pairs disagree”](https://github.com/SUPERD6/relayo/blob/main/docs/research/2026-10-31-b3-lean-switches.md).
No command, option, JSON meaning, exit code or runtime default is changed by this documentation.

## Switching leads, and every feature

Each layer's commands and options in detail: [docs/features.md](https://github.com/SUPERD6/relayo/blob/main/docs/features.md).

**Switching leads.** Claude Code did the first half and Codex should do the rest (or the other way round)? On a
project's page in `ccx ui`, "Continue with Codex" / "Continue with Claude" runs `ccx handoff` for that project
after a second click: it writes what is done, the decisions and what comes next into the project (from the current
lead's own conversation file when it is there). A new Claude
Code or Codex conversation there is shown it: just say to go on (for the others the page has a line to paste). The task timeline shows which lead worked when.

## Who works with whom

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/SUPERD6/relayo/main/docs/assets/architecture-dark.svg">
  <img alt="Architecture: Claude Code, Codex and DeepSeek connect to ccx, each can lead or take work; a lead hands a brief to another, which runs headless and returns JSON; ccx routes, reruns the check, asks another vendor to review, and writes a receipt for every delegated run (cost, check, review, verdict, undo) into the ledger, and reads the other tools' sessions for the shared working context; below: the personal layer (hub: shared memory, skills, MCP, ledger), the project layer (.ccx: context.md, journal, board, handoffs, checkpoints, undo snapshots, queue) and ccx ui, a local page with the receipts and where tokens go. Gemini CLI: a worker adapter, not run for real" src="https://raw.githubusercontent.com/SUPERD6/relayo/main/docs/assets/architecture-light.svg" width="100%">
</picture>

| | Lead | Takes work |
|---|---|---|
| Claude Code | yes | yes |
| Codex | yes | yes |
| DeepSeek (`dsh`, or through Claude Code; as a sub-agent also through Codex) | yes | yes |
| Antigravity CLI (`agy`) | no | experimental: a few read-only runs and small write tasks with an account |
| Gemini CLI; Kimi, GLM, Qwen, OpenRouter through Claude Code | no | experimental: adapted, not run for real |

All "yes" cells ran for real on one Windows machine. **Experimental**, the main ones (not run for real; said so where
each is described, and STATUS says how each is tested): Gemini CLI, a real quota stop (one real switch so far, Antigravity to Claude), macOS and Linux (CI only, no real
agent CLIs), using the skills of the Codex plugin installed from GitHub (the install itself ran for real, 2026-11-28; a session using them needs login, not run), H11 (`memory.by_kind=false`, off by default; original trial voided), `ccx intake` against real GitHub; the full list is
in STATUS. Still work in progress (the release badge above says which version): what is verified and how is in
[docs/STATUS.md](https://github.com/SUPERD6/relayo/blob/main/docs/STATUS.md).

Linux also has a dedicated installed-wheel walkthrough job: `pip wheel`, a clean virtual environment, then setup,
doctor, demo, UI export and the first delegation using fake CLIs. The package job runs the same walkthrough.
These are credential-free engineering checks, not real-agent Linux measurements; macOS evidence is CI only.
See [how to reproduce it](https://github.com/SUPERD6/relayo/blob/main/docs/install.md#credential-free-installed-wheel-walkthrough).

## More

| Page | What is there |
|---|---|
| [What it does, and how](https://github.com/SUPERD6/relayo/blob/main/docs/features.md) | the seven things (grouped differently from the eight layers) in detail, `ccx ui`, one example end to end, where shared things live, tiers, safety |
| [Install and commands](https://github.com/SUPERD6/relayo/blob/main/docs/install.md) | install from a clone, plugging in your own setup, every command |
| [Advanced](https://github.com/SUPERD6/relayo/blob/main/docs/advanced.md) | every command and config switch on one page, each labelled measured / experimental / measured, not recommended |
| [Measured](https://github.com/SUPERD6/relayo/blob/main/docs/measured.md) | all measurements with their limits (the hold-out run, the round-5 comparison, the best-case feature A/Bs), how a saving is estimated, external facts checked |
| [Public benchmark](https://github.com/SUPERD6/relayo/blob/main/bench/README.md) | the hold-out and dev tasks, hidden tests and our result rows: re-run the comparison yourself |
| [Experimental quota relay](https://github.com/SUPERD6/relayo/blob/main/docs/relay.md) · [Trade-off map](https://github.com/SUPERD6/relayo/blob/main/docs/map.md) | what happens when a quota runs out (experimental); when handing work to another agent pays off and when it does not |
| [Shared work context](https://github.com/SUPERD6/relayo/blob/main/docs/shared-context.md) · [The board](https://github.com/SUPERD6/relayo/blob/main/docs/board.md) | what open sessions share with each other, and how |
| [Questions and similar projects](https://github.com/SUPERD6/relayo/blob/main/docs/faq.md) | cost, subscriptions, safety, which tools work; how ccx differs from similar projects |
| [Design](https://github.com/SUPERD6/relayo/blob/main/docs/DESIGN.md) · [Decisions](https://github.com/SUPERD6/relayo/blob/main/docs/DECISIONS.md) · [Changes](https://github.com/SUPERD6/relayo/blob/main/CHANGELOG.md) | the inside |
| [Maintenance](https://github.com/SUPERD6/relayo/blob/main/docs/maintenance.md) | picking ccx up again: known issues, experimental switches and why they are off, running an evaluation, releasing |

**Not the similarly named projects:** relayo was called `claude-codex-bridge`, then `relayline`; it is not
[CCB](https://github.com/SeemSeam/claude_codex_bridge) and not OpenAI's
[codex-plugin-cc](https://github.com/openai/codex-plugin-cc) ([how they differ](https://github.com/SUPERD6/relayo/blob/main/docs/faq.md#similar-projects)).

## Security, contributing, license

What ccx runs and may change, and how to report a problem: [SECURITY.md](https://github.com/SUPERD6/relayo/blob/main/SECURITY.md). Contributing (tests, rules,
adding an adapter for another agent CLI): [CONTRIBUTING.md](https://github.com/SUPERD6/relayo/blob/main/CONTRIBUTING.md) and the
[code of conduct](https://github.com/SUPERD6/relayo/blob/main/CODE_OF_CONDUCT.md). MIT, see [LICENSE](https://github.com/SUPERD6/relayo/blob/main/LICENSE).

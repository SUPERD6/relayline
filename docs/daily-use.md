# Day to day, in detail

English · [中文](daily-use.zh.md) · back to the [README](../README.md)

The README shows one way to install and one way to work. This page holds what stood there before: the small print of the
first run, how to pass a task with special characters, what stop and undo do exactly, and the commands beyond the everyday
ones. Every command and option on one page: [advanced](advanced.md).

## What `ccx setup` changes

`ccx setup` changes files outside your project: hooks in `~/.claude/settings.json` and in Codex's `config.toml`, a
managed block in `CLAUDE.md` and Codex's `AGENTS.md`, links to the skills, MCP servers added through each tool's own
CLI, and its hub folder (default `~/.ccx-hub`). To see most of that first, run `ccx sync`: without `--apply` it only
prints what it would change and writes nothing. Setup's one question does not list the files; after you say yes it
prints each change and makes it, backing up each file before it edits it; MCP servers are added by the tools' own commands, without a copy.
`ccx uninstall --apply` takes the hooks, the blocks and the links and MCP servers it added out again, if they are as it made them; what was changed since, or was added by an older ccx, stays and is named. It deletes no records: the end of what it prints lists what is left, the hub folder first, where it is and how to remove it.
`ccx setup --advanced` prints the same list and asks "Make these changes?" before it makes them; the hub folder and the optional plugin come earlier, each after a question of its own.

The plugin is optional: `ccx run` does not need it, and `ccx setup` never installs it (only `--advanced` offers to, and asks
first). Codex has a plugin too ([install guide](install.md)); where a plugin is enabled, `ccx setup`
leaves it the skills (in Claude Code also the hooks).

In Claude Code (2.1.275+; `claude --version` shows yours):

```bash
claude plugin install relayo --marketplace SUPERD6/relayo
```

## The first run, line by line

The first command of the README's Quick start is a read-only first try: Codex reads the `README.md` in your current folder and answers in three lines, on the cheapest model. Run it inside a git project that has its own `README.md` and no unstaged edits to it; elsewhere the `--check` fails, or passes while Codex summarises a file that is not there. The `--check` passes only if the run left `README.md` untouched; ccx runs it itself.
From your own terminal (no Claude Code or Codex session around ccx), `--to` delegates even a task that scores as very small, with one stderr line that doing it yourself is cheaper (a larger task gets no such line; with `--project` or `--autonomy` it is a manager's dispatch, and a task that small is turned back, unless you also name the model, the provider or a tier above T0);
when a lead session calls ccx (an agent's subprocess counts), a task that small is still turned back to it: `delegated: false` in the JSON on stdout, nothing on stderr.
The hub `ccx setup` asks about is one folder of your own for shared memory, skills and the record of every run.

No pipx? `python -m pip install relayo` does the same (if your system Python refuses to install packages, use a
virtual environment, see the
[install guide](install.md)). If the shell says `ccx` is not found
(pip's scripts folder may not be on your PATH), write `python -m ccx` wherever this page says `ccx`: it is the same program, run by the Python you installed it with.

## What a run with a check tells you

ccx passes the run only when your `--check` passes when ccx runs it itself; `--review on` has another vendor's model
read the diff; the JSON result carries the run id and the `check`, plus a `review` verdict when a review ran; the cost is
in its last field, `recap` (`... check=passed review=pass cost=~$0.0026`, an API-equivalent estimate; when the CLI reported its own cost and it shows differently, `recap` appends it as `(cli $0.52)`, see [where the cost figure comes from](features.md#where-a-runs-cost-figure-comes-from-759)). A run that may
edit files and has no `--check` gets a one-line reminder on stderr.

## A task with special characters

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

## Give your AI the ccx tools themselves

**Give your AI the ccx tools themselves (experimental, later than 0.8.2).** In the folder of a project, run `ccx mcp add`, read what it would change, then add `--apply`. It connects this project to your AI tools and looks at once whether that works; `ccx mcp remove --apply` takes it out. [Guide](mcp-jobs.md).

## Finding a command

`ccx -h` lists the everyday commands; `ccx advanced` (same as `ccx -h --all`) lists every group: the ones agents call to each other (board, say, reply, peek), the advanced ones (work queue `q`, hub, several projects, install), maintenance, and the developer ones (trial, ab, bench) last, which also run as `ccx dev <command>`. Nothing was removed: old command lines work as before ([commands](features.md#commands-everyday-first-nothing-removed)).

What the README speaks of without naming the command:

| What | Command |
|---|---|
| your verdict on a finished run | `ccx verify` |
| shared memory | `ccx mem` |
| two or three vendors discuss a costly decision | `ccx discuss` |
| open sessions write to each other | `ccx say`, `ccx reply` |
| the baton between leads | `ccx handoff` |
| the queue of pieces | `ccx q` |
| who and which model a task would go to | `ccx route` |
| what the lead re-reads each turn, part by part | `ccx lead --breakdown` |
| a fixed pipeline from one sentence (experimental) | `ccx way --preset` |
| issues from GitHub as tasks (experimental, not recommended) | `ccx intake` |

<a id="stop-and-undo"></a>
## Stop, go on, undo: what each does exactly

- `ccx stop <run>` stops a running delegation and its whole process tree, including an acceptance check that is
  running (recorded as no verdict, not as a failure; a review is not interrupted); `ccx resume <run>` continues it
  later (when the record has the agent's session).
- `ccx stop --all` pauses new dispatch in the current hub before stopping delegations and queues. Check
  `stop_unknown` for unconfirmed exits. The pause survives restarts until a person confirms `ccx stop --lift`.
  Stopping a parent also stops its child runs. To stop a whole queue run, use `runner.run_id` from
  `ccx q ls --long`. [These features](features.md) have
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

## Switching leads

Claude Code did the first half and Codex should do the rest (or the other way round)? On a
project's page in `ccx ui`, "Continue with Codex" / "Continue with Claude" runs `ccx handoff` for that project
after a second click: it writes what is done, the decisions and what comes next into the project (from the current
lead's own conversation file when it is there). A new Claude
Code or Codex conversation there is shown it: just say to go on (for the others the page has a line to paste). The task timeline shows which lead worked when.

<a id="more-demos"></a>
## More demos to try first

**How much the check proves.** ccx re-runs your check itself (on Windows a bare program name in it can still resolve to a same-named untracked or changed file the
sub-agent left in the task directory; the receipt labels that, see the
[threat model](threat-model.md)), another vendor reads the diff,
and one ledger counts the usage of both (costs are API-equivalent estimates; a subscription spends quota). Python standard library only.

<!-- Demo placeholder: the real 60-second recording of a real event is #553 and is not made yet. Until then the
     animation below stays, labelled as stand-in CLIs and made-up costs. -->
<p align="center"><img alt="Animated demo, 15 seconds: ccx route picks Codex gpt-6-luna low; ccx run hands the task from Claude Code to Codex and it is done in one attempt; the receipt shows the check ccx ran again (passed), another vendor's review (pass) and the cost; ccx ui shows the same receipt on its page (stand-in CLIs, made-up costs, not a real recording)" src="assets/demo.svg" width="100%"></p>

**Try a handoff before setup** (experimental). From the trusted source tree with Python 3.11+, run
`python -I -S -B scripts/demo/mcp_handoff.py` or double-click `scripts/demo/try-handoff.cmd` on Windows.
Two scripted clients exchange one question over MCP. Watch the first client reconnect and recover the same ticket.
No login or model call. See `docs/mcp-handoff.md` for client setup and limitations.

**Watch two changes fail together.** With Git and Python 3.11+, run `python -I -S -B scripts/demo/joint_check.py`
or double-click `scripts/demo/try-joint-check.cmd` on Windows. Two scripted workers pass their own checks.
In a temporary shop project, ccx rolls back the wrong price, keeps the currency change and accepts the repair.

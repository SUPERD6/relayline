# A fixed pipeline from one sentence (`ccx way --preset`)

English · [中文](pipeline.zh.md) · back to the [documentation index](README.md)

**Experimental, effect Unknown.** Nothing measured shows that a pipeline gets work more often right, or cheaper,
than one agent doing it alone with a review. The one comparison of a similar split (2026-10-25, ccx 0.4.0, clearly
specified medium tasks) spent 38.7x what one cheap model did alone, and got 14/14 right against 12/14, a difference
that is not significant. Presets themselves have only run with fake CLIs in the tests, never with real agents.
For most work, `ccx run --review on` is the cheaper default.

## What it is

You write down once who does each step of a job, and from then on one sentence runs it: a **plan** stage, a
**build** stage, a **review** stage (with one fix round in the build's own session) and a **docs** stage that may
change documentation only. Each stage is pinned to one `agent:model:effort`: no other model is picked on the way, no
fallback. A stage that does not pass stops the pipeline, and the receipt says where, why, what changed, what it cost
and how to go on or put it back. Every step happens in the folder you run it in, which must be a git repository.

Before you start: every agent a lineup names must be installed and logged in on this machine (`claude`, `codex`,
`gemini`, ...). `ccx way --dry-run` says which ones it found no login for.

## Set up your own lineup

A few words used below:

- **hub**: the folder where ccx keeps its records and your settings, `~/.ccx-hub` unless `CCX_HUB` or
  `ccx init --hub` says otherwise.
- **lead**: the assistant you are talking to, which starts the pipeline (Claude Code, Codex, ...).
- **tier table**: the `[tiers]` table in ccx's settings, which says which model and effort each agent uses for each
  size of task.
- **`[roles]`**: an optional table in the same settings that names who does a kind of work, e.g. `build =
  "codex:gpt-6.1-sol:medium"` (`ccx roles set build ...` writes it).
- **effort**: how hard the model thinks: `low`, `medium`, `high`, `xhigh`, `max` (what each CLI accepts differs),
  or `auto` / `default` to leave it to the tier table or the CLI.

Add a preset to `<hub>/ccx/tiers.toml` (a preset of the same name there replaces a built-in one). The stages come in
the order plan, build, review, docs; build is required, the others are optional. Each stage has:

- `kind`: `plan`, `build`, `review` or `docs`;
- `use`: `agent:model:effort`, or a list of them (the first that can start now is taken). Left out: the `[roles]`
  entry with the stage's name, else build goes to another vendor than the lead and the rest to the lead's own;
- `note`: a line added to that stage's brief;
- `paths` (docs only): the files it may change, from the repository root (default `*.md`, `*.rst`, `*.adoc`).

The built-in presets `code` (plan, build, review) and `full` (also docs) choose everyone this way, from the lead. In
a plain terminal ccx cannot tell who leads: add `--from claude` (or `--from codex`, ...) to use them there. A lineup
that sets `use` on every stage, as below, needs no `--from`.

Once you have a lineup of your own, the session start tells your assistant its name and the command (one line,
about 100–110 tokens; nothing for the built-in ones or a lineup written wrong), so "use my lineup" is enough.

Example 1, Claude and Codex both installed:

```toml
[presets.mine]
stages = [
  { kind = "plan",   use = "claude:opus:high" },
  { kind = "build",  use = "codex:gpt-6.1-sol:medium" },
  { kind = "review", use = "claude:sonnet:medium" },
  { kind = "docs",   use = "claude:haiku:low", paths = ["*.md", "docs/**"] },
]
```

Example 2, no Claude: GPT through Codex builds, Gemini CLI reviews and writes the docs. **Gemini has never run on a
real machine with ccx** (only its fake CLI in the tests); `ccx way --dry-run` says so too.

```toml
[presets.gpt-gemini]
stages = [
  { kind = "plan",   use = "codex:gpt-6.1-sol:high" },
  { kind = "build",  use = "codex:gpt-6.1-sol:medium" },
  { kind = "review", use = "gemini:pro" },
  { kind = "docs",   use = "gemini:flash" },
]
```

Use the model names your CLIs accept; `gemini:pro` (no effort) means effort `auto`.

## Look first

```sh
ccx way --preset mine --dry-run "change x to 2"
ccx way --preset gpt-gemini --dry-run "change x to 2"
```

The dry run costs nothing: it lists who does each stage, where that choice came from, what past runs of the same
models cost here (or "unknown"), and why it could not start (an agent not installed or not logged in, a model not
allowed by `security.allowed_models`, not a git repository).

## Set a spending cap

**By default there is no cap.** Give one for this pipeline alone with `--max-usd` (0 = no cap), or set a default for
every pipeline with `[run] max_usd`; `--max-usd` wins when both are there:

```sh
ccx way --preset mine --yes --max-usd 2 "change x to 2"
ccx config set run.max_usd 2
```

It is the whole pipeline's cap in API-equivalent dollars, looked at before each stage, between the steps inside
one, and every 5 s while a stage's agent works, a review stage's too: it is stopped once the cap is reached, what it changed
stays, and `ccx resume w-...` goes on in its session. A stage whose CLI reports its usage only at the end (Gemini CLI)
runs to its end or its time limit, so the total can go over by that stage. An attempt with no known price is said as unknown, never as $0,
and the cap cannot hold that part back. The cap must be 0 or a plain amount: a negative number, `nan` and `inf` are
refused before anything starts. Without `--yes`, `--dry-run` and the preview that asks for your yes both show the cap
and where it comes from (`--max-usd on ccx way` or `[run] max_usd`). The cap is kept with the pipeline, with that
source: a resume uses it and counts what was already spent. Stopped at the cap, it goes on only with a higher one, which you type, no AI:

```sh
ccx resume w-<id> --max-usd 5
```

## Run it

`--yes` is your agreement to the cost (with the cap above, or with none if neither `--max-usd` nor `[run] max_usd` is set):

```sh
ccx way --preset mine --yes --check "<your test command>" "change x to 2"
ccx way --preset gpt-gemini --yes --check "<your test command>" "change x to 2"
```

`--check` is run by the build stage and again by ccx after it, and once more after the docs stage. The answer has
the pipeline's id (`w-...`), one line per stage run (who, the model that really ran, the result, the cost) and the
total.

## Stop it, and go on later

```sh
ccx stop w-<id>
ccx resume w-<id>
```

`ccx stop w-<id>` requests a stop for the current stage and prevents later stages from starting.
If ccx cannot confirm the process has exited, it returns `status: stop_unknown` (exit 2).
Follow `hint` to check the process before resuming. `ccx resume w-<id>` skips stages that passed, so you do
not pay for them again. An interrupted stage continues the same conversation.
This works after Ctrl+C, a closed window or a killed process too. Before going on it looks at what
changed meanwhile, and lists these and runs nothing ($0):

- a file, HEAD or the branch is not as the pipeline left it, or it cannot be compared (a commit you made counts, and
  is said as one);
- a stage still to come would now be done by another agent or model;
- the last stage stopped on a problem with the machine or the tool's version (kind `env`): go on only once that is fixed;
- a snapshot the docs check compares with is gone, so "documentation only" cannot be checked.

After looking:

```sh
ccx resume w-<id> --yes
```

With `--check`, the check runs first on the folder as it is now; if it fails, nothing goes on. A stage stopped by a
usage limit says when the limit resets; ccx does not wait and does not hand the stage to anyone else. A pipeline that
ended on a result (the review still found problems after the fix round, a plan with no step) is not resumed: it
would end the same way. Only one ccx runs a pipeline at a time (an OS lock). Where the file system takes no
locks, it runs without one and says so (`lock_note`); `ccx stop` then answers that it cannot confirm whether the
pipeline still runs. A `ccx stop` that comes just as the last stage ends says the pipeline had already ended, and
how, and stops nothing.

If you edited files while it was stopped and went on with `--yes`, the stage that goes on is not blamed or credited
for them. ccx writes down each run of a stage that changes files, from how the folder was when it started to how it
left it (`progress.spans` in the pipeline's `pipeline.json`): what changed during a run is the stage's, what changed
between two of its runs is yours. A run that never started (refused before it began) is not counted as a run. When
the last run changes nothing more, the stage passes if files it changed in its runs still differ from how they were
at its first start (`this_run: changed nothing more`, with those files as `stage_changed`); its own run record still
says what that run did (`no_changes`). A change it made that you put back does not count. Your files are listed as
`hand_edits`; the review is told they are yours, a file only you changed is left out of the diff it gets, and one
both changed stays in and is named. Files are `unclear` (its or yours, nobody can tell) only for a run that did start
and whose end ccx did not see (ccx itself was killed): where that run's own record says how it left the files git
tracks, that is used, and only the files untracked then stay unclear. The same goes for a run that ended with git
held (`ccx held`): after your OK its files are unclear, it goes on first, and only then the check runs, or the look
at whether a docs stage changed documentation only. With only unclear files the stage goes on and
the receipt says to look at them (`look_at`); with neither its own nor unclear files it fails, whatever you edited.
A file the stage changed, you also edited, and that still differs from the start gets an `undo_note`: `ccx undo` of that
stage changes nothing then (all of a run or nothing) and says so in its preview, so take the stage's part back by hand. A receipt names at
most 20 files per list (each name at most 120 characters) and gives the rest as a count; the full lists are in
`pipeline.json` (`progress.parts`).

## What the docs stage cannot see

It starts only after every stage before it passed, and may change only the files its `paths` allow. ccx compares
the whole working tree before and after it; any other file changed stops the pipeline and names the files. Not seen:
files `.gitignore`d, `.ccx/` and `.git/`, anything outside the repository, uncommitted changes inside a submodule,
and a file changed and changed back within the stage. A file you edit yourself while it runs counts as its change:
don't edit the folder while it runs.

To compare, ccx takes a snapshot of the working tree (path, mode and content hash of every file) when each stage
starts and ends, kept in the pipeline's own folder under the hub (nothing is left in your repository) until the
pipeline is over. In a project with tens of thousands of files that takes tens of seconds per snapshot. Measured
once, on 2026-12-16: Windows 11, a local NTFS disk, a new repository of 30,000 small files none of them committed
yet (each file's content has to be hashed); one snapshot took 37 s, the listing it writes was 2.2 MB, writing it
took 0.11 s and comparing two 0.02 s.

## Put it back

The receipt lists `ccx undo` commands in the order to run them (the docs runs first, then the build chain). Look
first, then apply:

```sh
ccx undo <run id>
ccx undo <run id> --apply
```

New files are moved aside, not deleted. Commits are not undone. Undoing only the docs runs keeps the build's change.

## What is not known

Whether a preset beats one agent with a review, on correctness or cost: no data. The wording a stage cut off in its
run is sent when it continues has only run against fake CLIs. More detail on each part: the `ccx way --preset`
items in [features](features.md); every option: [advanced](advanced.md).

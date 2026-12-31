# Swapping one part for the official one, and back

English · [中文](swap-official-review.zh.md)

**Experimental.** When a maker's own tool does a job better than ccx, you should be able to use it without waiting for a new
ccx. This page does that with one part, the review: it hands ccx's reviews to `codex exec review`, Codex's own review command, then
takes them back. No file under `ccx/` changes. It uses the door for other AIs, [agent modules](agent-modules.md).

## Swap it in

1. Put [plugin.json](swap-official-review/plugin.json) in `<hub>/modules/officialreview/` (`ccx doctor` names the hub).
2. Keep [official_review.py](swap-official-review/official_review.py) anywhere and set `CCX_OFFICIALREVIEW_BIN` to its full path.
   `codex` itself is found on PATH; `OFFICIAL_CODEX` names another one.
3. Turn it on, read what is printed, and name it:

```sh
ccx config set modules.on "officialreview"        # the whole list: keep the names you already had, separated by ";"
ccx run "task" --to claude --worktree --reviewer officialreview:gpt-6.3-astra:high
```

The model is one of those `plugin.json` offers (`"--offer"` in `args`). Turning it on says "written from its
documentation, never run": the steps that [agent modules](agent-modules.md) asks for before a file may say more were not all done (what was
tried is at the end of this page). Sign in with `codex login`: a key kept only in an
environment variable is [not handed to a module](agent-modules.md).

In a repository that brings its own Codex settings the work is done first and its review is `not-run`, with a
`ccx held` line for you to type. After that the next reviews are made.

## Swap it out

```sh
ccx config set modules.on ""                      # or the list without it
```

Name another reviewer, or none. The settings are what they were. Reviews it made can still be shown.

## What changes while it is in

| | ccx's own review | the official one |
|---|---|---|
| What it is told | the task, the change, the result of the check | "review what is not committed here", in Codex's own words |
| What it can miss | | that the task asked for something the change leaves out: it does not see the task |
| What it looks at | the change of this run | everything not committed in the folder, so use `--worktree` or a clean folder. Was part of the change committed meanwhile, or had its files been edited before, there is no verdict |
| Files that by their name may hold a key | ccx says that they changed, not what is in them, and tells the reviewer to leave them closed | Codex gets no such word: what is in one may go to its model. Do not use it on a change that touches one |
| What stops the change | `[must]` | Codex's P0 and P1, one without a priority, and any change Codex calls incorrect. Its other P2 and P3 become notes. With `[review] must_needs_repro` on, its problems become notes too: it gives no `repro:` |
| A change longer than the brief (`[review] max_diff_chars`, or a new file of more than 4,000 characters) | the reviewer opens the rest and says so | Codex does not say what it opened, so its pass is `not all seen` and does not count as a clear one; the problems it finds do |

The verdict is read from the record Codex keeps of the review, because the text it prints does not say whether the change is
correct. No record, no quota, an error: no verdict, never a pass. For work that Codex wrote it counts as a review by the same
vendor. How much it used is told with a verdict; without one it is not.

## How far it was tried

Codex 0.180.0 on Linux, 2026-12-31, against a made-up model: the real program was started by ccx, got the model and effort asked for, and a
change it called correct and one it did not came back as `pass` and `issues`. No account and no real model yet, and not on Windows or
macOS, so nothing here says which of the two reviews finds more. `tests/test_swap_official_review.py` does the round trip (before, in, out) with a
stand-in for Codex.

What the swap showed about ccx: the review is one of the parts that can be exchanged from outside. A tool that does not speak ACP
needs a small program in between, here about 210 lines.

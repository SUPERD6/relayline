# Tidying up a project

English · [中文](tidy.zh.md)

Handoffs, reports and what sub-agents printed grow with every run. `ccx project prune` puts the old ones into packs
(zip files) and gives them back. It deletes nothing that is not in a pack, except worktrees whose work is merged
([what stays](install.md)).

```
ccx project prune                              # only looks: what would go, what stays and why, the packs there are
ccx project prune --apply                      # old handoffs and reports into .ccx/archives/tidy-<date>.zip
ccx project prune --apply --run-output         # also what the tools of old finished runs printed
ccx project prune --restore tidy-20261224-091500.zip
ccx project prune --restore <run id>           # the printed output of that run
```

**What goes**

| | when | where to |
|---|---|---|
| handoffs, with their `.items.json` | beyond the newest 50 (`--keep-handoffs`) and really received | one pack in `.ccx/archives/` |
| files in `.ccx/reports/` | older than 30 days (`--keep-reports-days`) | the same pack |
| `events.N.log`, `stderr.N.log` of a finished run, 64 KB or more together | with `--run-output`: quiet for 30 days (`--keep-output-days`); when the project has more than 500 MB of it (`--max-output-mb`), the oldest first, from 2 days on | `raw-output.zip` in that run's folder |

The run's record, brief, review, verdict, costs and undo copy are not touched: `ccx show`, `ccx stats`, `ccx report`,
routing and `ccx undo` work as before. The workbench says that the output of a run was put away and shows the command that
brings it back.

**By itself**

`ccx config set tidy.auto true` (off by default) does the same, printed output included, in the background after a session start,
at most once a day per project; the start does not wait for it. It is more careful than the command, since nobody looks at the list
first: files that are in git stay, the newest handoff between each two tools stays, handoffs go only when 20 or more can,
and worktrees are not touched (nor does a session that starts in a worktree with its own `.ccx/context.md` set it off). `ccx project prune` shows under `auto` whether it is on and what it last did. The limits are
those of the command (50 handoffs, 30 days, 500 MB of printed output).

**How it is kept safe**

- A pack is written under another name, read back and compared with the originals, then named. Only then are the
  originals removed, each one only if it still equals its copy. Cut off at any point, the files are there or in the pack.
- A file that is in use, changed meanwhile, or has a name no pack can hold (one with `:`, `?` or a backslash, or in a `.git` folder: Windows could not write it, or git would run what it says) stays, and is listed under `errors`; the
  others go. So does a handoff that was answered `blocked` while the pack was being written.
- `--restore` never writes over a file, and the pack stays. What comes back is a plain file: a script loses its execute bit. A handoff or report brought back is left alone for 30 days,
  and a handoff that had been shown is not shown again as a new one. A run id works in any folder.
- A damaged pack is refused as a whole; nothing is removed or written. The same for one that holds anything but
  handoffs and reports (or, in a run's folder, printed output): it did not come from ccx.
- Two at the same time: the second one packs no handoff and no report and says `busy` under `errors`. Printed output has a
  lock per run, so with `--run-output` it may take the runs the first has not come to; worktrees are looked at all the same.
- A pack can hold what a handoff or report says, a key someone pasted too. On Linux and macOS only you can read it; on
  Windows whoever may read the project folder can, as with the originals. `.ccx/archives/` has its own `.gitignore`, so packs do not get into git
  unless someone adds them by force.

**Do not use `--run-output` or `tidy.auto` on a hub for evaluations**: the scripts in `scripts/eval/` and `scripts/research/` read
the printed output of old runs. `ccx quota --backfill` also reads it, and passes over what is in a pack. Bring a run back first where you need it.

Files an older version moved to `.ccx/archives/handoffs/` and `.ccx/archives/reports/` stay there as they are.

Not run on a real Windows machine yet, so experimental there.

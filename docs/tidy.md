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

**How it is kept safe**

- A pack is written under another name, read back and compared with the originals, then named. Only then are the
  originals removed, each one only if it still equals its copy. Cut off at any point, the files are there or in the pack.
- A file that is in use or changed meanwhile stays, and is listed under `errors`.
- `--restore` never writes over a file, and the pack stays. A handoff or report brought back is left alone for 30 days.
- A damaged pack is refused as a whole; nothing is removed or written.
- Two at the same time: the second one stops with `busy` and changes nothing.
- A pack can hold what a handoff or report says, a key someone pasted too. On Linux and macOS only you can read it; on
  Windows whoever may read the project folder can, as with the originals. `.ccx/archives/` has its own `.gitignore`, so packs do not get into git
  unless someone adds them by force.

Files an older version moved to `.ccx/archives/handoffs/` and `.ccx/archives/reports/` stay there as they are.

Not run on a real Windows machine yet, so experimental there.

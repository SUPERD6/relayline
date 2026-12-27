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

**A project that is over**

```
ccx project close                    # only looks: how much there is, what is unfinished, what cannot be taken back
ccx project close --apply            # puts it away
ccx project close --apply --anyway   # although something is unfinished: that stays where it is
ccx project reopen                   # gives it back
```

- With experimental `worktree.location = "inside"`, the checkout's `.ccx/worktrees` can link outside the repository.
  Projects in that checkout share the worktree list. The original request folder (`asked_in`) selects the project.
  A request from an independent subproject counts there alone. A run without a source is never assigned to a
  subproject. For the selected project, ccx checks the folder and Git's registration even if the folder is gone.

  | Worktree evidence | Requested here | No source recorded | Requested outside this repository |
  | --- | --- | --- | --- |
  | `.git` and Git's link back agree, no conflicting registration | Here | Here | Uncertain |
  | Missing folder, still registered | Here | Uncertain | Uncertain |
  | Missing folder, no registration | Here | Uncertain | Elsewhere |
  | Ordinary or foreign folder, no registration | Uncertain | Elsewhere | Elsewhere |
  | Conflicting or insufficient evidence | Uncertain | Uncertain | Uncertain |

  An invalid or redirected request path also leaves ownership uncertain. ccx keeps the output and conversation
  of an uncertain run in place. If it is active, even `--anyway` refuses to close and asks you to check and retry.

- **It refuses while a run is at work**, also one whose ccx is gone while its sub-agent still works or that was stopped while a program it had started goes on (Linux, macOS), and while a late review is being made. Without `--anyway` it also
  refuses when something is unfinished: a run that was cut off and nobody went on with (or set aside with `ccx verify RUN --dismiss`), one that stopped to ask something or before it was done (quota, a model that is full or not there, login, budget, time, a crash, or something on this computer) and nobody went on with, judged or set aside, a run that waits for its review (`ccx owed`), one in which a later review found problems and nobody said since what is to become of it, a piece in the
  queue, a question nobody answered, a worktree with changes or commits that are not merged, a handoff nobody read. With
  `--anyway` those stay where they are, the worktrees they need too.
- **What goes into packs**: all handoffs that were read but the newest, all reports, what the tools of runs that are over printed (of
  one that was cut off too);
  no 30 days to wait. Files that are in git stay. The conversations of finished runs go where `ccx archive` puts them.
- **What is cleared**: worktrees ccx made whose work is merged (and pushed, when the project has a remote) and that hold nothing else. **This cannot be taken back: the runs that
  worked in them can no longer be undone or gone on with.** The preview counts every run recorded in a folder
  to be cleared or below it, even if ccx cannot confirm the run's project. `--no-worktrees` leaves those folders in place.
- **Worktrees you decide on** are listed under `worktrees_you_decide` (`ccx project prune` shows them too): those on a branch, or in
  a place, that ccx did not make, so also those another program made. ccx clears none of them. It says how big each is and what is in
  it. `merged` means: nothing in it that is not in git elsewhere, and no run and no piece of the queue needs it. Another program may
  still be at work in it, which ccx cannot tell: remove it in the program that opened it, or with `git worktree remove`. For a project that is a folder inside a repository all worktrees are listed here: they belong to the whole repository.
  "Needs" goes by the runs of all your projects and by this project's queue. A piece still needs its worktree until it is accepted
  (also one judged wrong that is to be put right) or given up, and so does any later run that worked in that worktree
  and could change files (`ccx resume`, `ccx run --after`), whatever its label, until someone says yes to it, sets it aside or says yes to the run that took it over. A worktree made for a piece of another project's queue stays: whether that piece was accepted is not known here. So does one whose run has no record that can be read.
  When the queue cannot be read, all worktrees stay. After you moved the project and its worktrees to another folder, those made before stay for good, because the records name the old place: remove them yourself with `git worktree remove` once you need them no more. A run that was not for a queue needs no yes: merged and pushed is enough, unless its review is still to be made or found problems nobody has answered, or it stopped like that and nobody went on with it, judged it or set it aside. One you stopped yourself (`ccx stop`) is not kept. `--no-worktrees` leaves the list out.
- **A project inside this one** (a folder below it with its own `.ccx/context.md`) is left alone; close it by itself.
- **What is not touched**: your own files, your git, `.ccx/context.md`, the records and costs of runs, what `ccx undo` needs
  (`.ccx/undo/` and the snapshots in git are only listed with their size). `reminders` says what in your git is not committed or not pushed.
- **Your own conversations** are only listed, with how to archive them in each app. ccx archives none of them. Those of Codex
  and Antigravity are not counted.
- `ccx projects` leaves a closed project out (`--closed` lists those) until `ccx project reopen`, or until work goes on there:
  a run is started in it or in one of its worktrees, or the next `ccx projects scan` finds newer files.
- ccx never deletes a pack. To be rid of them for good, delete `.ccx/archives/` yourself.
- When the list of closed projects was damaged, `reopen` says so and how to get everything back by hand.
- `reopen` brings back all packs made since the closing, the newest first. Something that cannot come back is named (a file whose
  place is taken by another one too: that one is not written over; packs older than one that cannot be read wait, so that no old
  copy stands in for a new one), and the project stays closed so that you can try again
  (`--anyway` lists it again all the same, and takes what the older packs have: of a file whose newest copy is in the damaged pack
  you then get the one before it). One closing or reopening of a project at a time; the second is told to try later.

**How it is kept safe**

- A pack is written under another name, read back and compared with the originals, then named. Only then are the
  originals removed, each one only if it still equals its copy. Cut off at any point, the files are there or in the pack.
- A file that is in use, changed meanwhile, or has a name no pack can hold (one with `:`, `?` or a backslash, or in a `.git` folder: Windows could not write it, or git would run what it says) stays, and is listed under `errors`; the
  others go. So does a handoff that was answered `blocked` while the pack was being written.
- `--restore` never writes over a file, and the pack stays. What comes back is a plain file: a script loses its execute bit. A handoff or report brought back is left alone for 30 days,
  and a handoff that had been shown is not shown again as a new one. When the list of what came back (`.ccx/archives/restored.json`) is damaged,
  `tidy.auto` puts nothing away until that is 30 days ago, and `ccx project prune` says so and names the file (`restored.json`, or the copy
  `restored.json.bad-<time>` that ccx keeps of it). It goes on earlier once you remove that file, and may then put away again what you brought back.
  A list that cannot be read is waited for in the same way. The command itself names it under `errors` and goes on. A run id works in any folder.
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

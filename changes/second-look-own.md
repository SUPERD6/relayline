- task-checkpoint: on a disk that has no file locks a change of a task writes nothing and says so; it went on without a lock,
  so two windows there could still undo each other's steps. No new task is made there either. Reading (`brief`, `status`) works there as before (#2094).
- A hand-over keeps a message of the person's that is one `<external_…>` tag (an interface, a list of requirements). What a
  program using Codex adds beside their words, which looks the same, is still left out: Codex writes it to another place (#2103).
- `scripts/build_site.py` still replaces what it built in a folder of OneDrive, which is no link (#2102).
- `ccx uninstall` takes away only the skill links ccx noted when it made them (`ccx skills install` now notes its own, too), and
  those to a skill of this ccx for which `--replace` put a folder aside, which comes back. A link of yours to one of ccx's skills, one that leads elsewhere by now and one
  an older ccx made stay and are named, also one that leads nowhere once ccx's own link is gone (#2109).
- Before another vendor's agent starts, the one before must be over itself, whatever the reason for the change: when a program
  of its own name still runs after 5 seconds nobody goes on, and the receipt names it; the same when ccx could not
  look at all programs. Nor does a later run go on with that job while it runs (`ccx resume`, `ccx task resume`, `--carry-on`,
  the queue). What it left running (a server) still
  keeps nobody from going on after a limit. Tried with fake CLIs only (#2064).
- Kept: every command and option (none is touched in the parsers; tests/test_cli_help.py).

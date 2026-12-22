### Fixed
- `ccx verify RUN --ok 0` (or `--ok 1` again) after its queue piece was accepted with `ccx q done` or in the workbench reaches the queue too: the queue no longer keeps saying "accepted" about a run that was rejected later, and the workbench shows the piece as rejected instead of as records that contradict each other. A piece closed with `ccx q done --ok 0` stays closed (#1626).

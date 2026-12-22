- The ledger, the ability table and their locks no longer import the web UI (#1527, first step). The stop reasons
  that say nothing about the work moved to `ccx/stopreasons.py`, the ability table's lock (also taken for the ledger,
  hook errors and archiving) to `oslock.wait_lock`, and `project_root` to `ccx/runroot.py`; `ui.NOT_WRONG`,
  `ui.project_root` and `ability._lock` are the same objects as before. Writing a ledger row and importing
  `ccx.ability` or `ccx.sessionguard` no longer load `ccx/ui.py` (http.server, email, ssl). Same lock files, waits
  and messages. The `ccx` command itself still loads the UI while it registers every command; that is the next step.

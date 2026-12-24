- `ccx --version` and the hooks start faster: a command line registers only the command module that defines its
  command, and `--version` none (#1686, second step after #1527). `ccx/commands/__init__.py` no longer imports the
  fourteen modules; a fixed table (`BY_MODULE`, checked by a test against what each module registers) says which
  module a command lives in. The top-level help, `advanced`, `dev`, an unknown command or an option first still
  build the whole parser, so every help text and error message is the same; a test compares each command's help,
  and its subcommands', built alone and with all modules. `commands/ui.py` imports the web UI only to serve or
  export the page, and the session start's waiting count moved to `ccx/waitcount.py` (`ui.waiting_hint` is the
  same function), so `mem delta`, `turn`, `lead --hint` and the StopFailure relay hook no longer load `ccx/ui.py`
  (http.server, email, ssl) unless the waiting count is due again. No command or option changed. When the count is
  due, the web UI is imported inside the start hook's 2 s: measured on a hub with 1,200 run records, no bytecode
  cache, the waiting count 15 minutes old, `mem delta` took 0.95 s (median of 5; 1.22 s before this change, which
  imported the UI on every start).
- `ccx held --ok` run on its own keeps the yes again: `ccx/commands/held.py` imports `ccx/repofiles.py`, which fills
  the table that says what a hold's content is; before, only another command module happened to (#1760). A test
  builds the parser for each command module alone and checks every ccx table is as full as with all of them.

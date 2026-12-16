- `ccx ui --workbench` (experimental) can now reply to a board question, accept a delivery and return it. Each is
  previewed first (project, item, to whom, the text, the records it touches, that no agent starts, the equivalent
  command) and written on a second click with a one-time confirmation that lasts 2 minutes. Before writing, the server
  takes a hub lock and reads everything again; a newer attempt, another session on the step, a changed queue binding,
  a new message or answer in the thread, a verdict from elsewhere, a changed working tree (accepting a run that wrote
  files) or a running `ccx q run` refuses the write and keeps the draft. It writes the same records as `ccx reply`,
  `ccx verify` and `ccx q done`, reads them back and says when it cannot tell whether the write happened, without
  retrying. Accepting without a passed check of ccx's own, or with a working tree that differs from the checked one,
  needs a note. Every other POST on the workbench server is still refused; the overview without `--workbench` is
  unchanged.
- Board: a reply to a message (`reply_to`) answers that message only; a plain message from the person still answers
  every earlier `@person` question in the thread. An older thread where `ccx reply` answered a later message can show
  an earlier question as waiting again; `ccx say` in the thread clears it.
- `ccx demo --workbench` adds two deliveries to practise accepting on, and the demo environment now also points
  `CODEX_SQLITE_HOME` into the demo folder.

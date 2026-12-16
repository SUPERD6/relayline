- Fewer leftover files under `.ccx/` (#824, #825). The per-turn cursor in `.ccx/seen/` is no longer written when there is
  nothing to remember or nothing changed, and that folder now carries its own `.gitignore` (`*`, like `.ccx/relay/`),
  so it stays out of `git status` in a repository that does not ignore `.ccx/`. A `StopFailure` hook that fires again
  for the same session within 30 minutes now updates that session's relay packet and its notification (`repeats`
  and `first_captured_at` are new optional packet fields) instead of writing a new pair. A packet that `continue` has
  used, a confirmed quota stop, and fields that already have content are never replaced by something worse; two hooks
  firing together take a short lock and still end with one packet. `ccx relay` output and meaning are unchanged,
  and old files are not deleted.

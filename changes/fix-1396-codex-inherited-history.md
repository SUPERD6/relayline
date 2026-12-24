- Codex usage no longer counts inherited history again when a resumed or forked session file carries several copied
  records: every record older than the file's own session start only sets the baseline. The fold cache version goes
  up so files folded by the old rule are read again once (#1396).

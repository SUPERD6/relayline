- Codex usage keeps the current session's ID, parent and start time when older session metadata appears later in
  the file. Copied usage only sets the baseline, and newer sessions can still take over. Compressed files cached
  under the old rule are read again once (#1407).

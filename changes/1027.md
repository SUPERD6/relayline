- fix: a byte that is not UTF-8 in the hand-written quota notes file (`daily/quota-notes.jsonl`) or in the archive log
  (`archived.jsonl`) no longer makes the whole file unreadable (`UnicodeDecodeError` out of `ccx report --daily
  --quota-events` and the archive commands). Only the line with the byte is a damaged record: `load_notes` counts it in
  its bad-line count, `archive._entries` skips it, and its content is never printed. A leading BOM in the notes file is
  still accepted. Same method as #1000 (`read_log_text`, `log_lines`, `loads_line`); neither reader writes the file
  back, and ordinary files read exactly as before (#1017).

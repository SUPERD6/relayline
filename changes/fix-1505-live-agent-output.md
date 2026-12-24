- The workbench's live output now shows what a sub-agent prints while it works, in foreground and `--bg` runs. ccx wrote
  `events.<n>.log` only when an attempt had ended and the page never read it, so a foreground run stayed at "No output
  yet". The file is now written line by line, and the page shows all attempts as one stream. After a `--bg` run ccx's own
  output (`bg.log`) follows. A page that is behind catches up at once instead of 120 lines every 2 seconds.

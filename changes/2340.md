- **Fixed:** Automatic local merges now respect dismissals across continuations of the same job in one copy,
  including forks that changed nothing. A running continuation or an unreadable decision in that copy stops
  the merge, and so does a damaged record that no longer tells which copy it belongs to. The answer names that run.
  The merge records which changes came in together, so a later verdict or dismissal can report the merge even if an
  earlier run could not save its link.

- `ccx autonomy merge --apply` (and L2's auto-merge) no longer stacks a merge on top of one that a killed `ccx q accept`
  left unchecked (#1254). Holding the merge lock it now looks at the same records (#1229) before it commits or merges
  anything: when one belongs to the branch the project is on, it stops with exit code 2, merges nothing and prints the
  same `unfinished` as `q accept` (which piece, `prev`, `head`, the record file, the two ways on). A dry run says so
  and keeps the record; a record that no longer matches is dropped once with a note (`unfinished_cleared`), one of
  another branch is told in a line (`unfinished_elsewhere`). Without a record the answer and exit code are unchanged.
  New records also name the queue folder (`root`) so any command can judge them; older records are judged against
  the project's own queue.

- `ccx q run`, `ccx q resume`: a piece whose own copy of the project somebody deleted is begun anew in a new copy.
  Before, that counted as a failed try ("could not start a process on this machine"), and with `--lanes` the whole
  command failed (#2053).
- `ccx q nod`: a piece that changes files is no longer overtaken by all the checked pieces that only read and come
  after it in the list. And a question in the fix after a late review (`[review] late`) no longer goes to a stronger
  model first.
- A queue piece that has to begin again after an answer meant for another task goes on in its own copy without
  waiting for the pieces in the project folder. In a project that is itself a ccx worktree, a piece that worked in
  the project folder is no longer said to be in a copy.
- After a review with findings, files that ccx wrote under `.ccx/` no longer count as a change of the project: a fix
  that passed its check and review ends the piece also where `.ccx/` is not ignored. A piece that ends `unverified`
  over an earlier finding names it (`open_issues`).
- The output of a check that has the first line of a private key without its last line keeps the words after it, so
  two different errors no longer look the same. Lines of the key are taken out also behind a line's number or a
  time.
- `ccx q run`, not on Windows: when a piece that changes files was ended before its AI had answered (its time limit, a
  crash) and a program that the AI had begun still runs, the piece is not tried again until that program has ended.
  Under `ccx q nod` the other pieces that write in the same folder wait too, unless a later attempt finished the piece.
  The answer names the program. Before, both wrote in one folder at the same time. So a server left by an AI that was
  cut off holds them up until somebody ends it; one left by an AI that had answered does not, nor does a usage limit or
  a missing login.
- `ccx q nod`: a question goes to the person also when the piece's check did not pass or the AI had done a part;
  before, a stronger model went on first. Where nobody was asked for a yes, the next model is told the question.
- `ccx q run --retry ID --force`: the one more try is not used up by a usage limit or a restart.
- `ccx q nod`: "the same error twice" now sees what a review said only in its summary, tells apart two long outputs
  that differ only in their first line, and takes no notice of Go's `(cached)`.

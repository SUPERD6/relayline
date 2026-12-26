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

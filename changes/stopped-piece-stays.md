- A queue piece whose run was ended with `ccx stop` is not started again by `ccx q run` or `ccx q resume` any more. It
  stays `blocked` (`why: stopped`), counts as no failure, and what waits on it waits. `ccx q run --retry ID`, without
  `--force` and `--reason`, goes on with it in the session it was stopped in; the button on the page does the same. This
  also holds when the stop came after the work, before a fix round, or when `q run` died before it could write it down.

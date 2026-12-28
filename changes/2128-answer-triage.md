- The shared interface shows why a read-only run needs to edit files and how to allow the change. A reply cannot
  grant write access. If the question or the round has changed, the old answer is refused. When a job has used up its
  cap, `ccx project close` suggests a higher one in the command to answer its question. A blocked run with a broken check,
  a failing baseline or no question keeps its worktree without asking for an answer (#2128).

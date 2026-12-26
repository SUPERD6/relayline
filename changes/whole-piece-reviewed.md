- A job that went on is reported as a whole. After a question about work whose review had found problems (or whose check had
  failed), the receipt, `ccx show`, `ccx now`, the MCP tools and the pages still say so (`work_run` names the run that changed
  the files); they called the job done. A reviewed job stays reviewed after a question, and going on with it through
  `ccx_run after` or the chat page changes files again without having to say `mode`. On the chat page a question that broke off
  and is gone on with in one press, or that asks something back and is answered, stays a question.
- When somebody edited or committed between two runs of a job, a passed review of the second no longer hides what the first
  one found: it stays open (`open_issues`, `ok: false`; `ccx q accept` refuses and names the run) until a review sees that work
  again; accepting the newest run settles it as usual. `files_before` now also names what an earlier run left that was
  `DONE` by its check only, with no review, and what others left that went on from the run you name (#1861). A pass with `files_before` is the new `assessment.review` value `part`: it counts as no review.
- The reviewer of a run that went on is told the task as first given and what was asked since, not only the last words (only the
  new part's words when it sees only that part).

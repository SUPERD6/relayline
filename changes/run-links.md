- Long chains of resumes and review rounds now share a single history walk when computing work statistics or ordering
  queue entries. A malformed resume link no longer interrupts either reader. Statistics list the affected record as
  unreadable and leave the incomplete chain out of the rates (#2169, #1179).
- Reviews, undo snapshot lookups and queue fix rounds stop at a malformed `resumed_from` link. Reviewers get a
  warning if this prevents them from seeing the original task. Undo names the running job and the broken link.
  When a broken link hides earlier attempts in a fix round, the queue stops automatic retries even after a manual
  retry and marks the count as incomplete. Partly finished work and unanswered questions still hold other tasks on
  the same files even when a check also failed. A retry keeps the fix's job limits even if the fix had no session.
  If ccx cannot recover the job's limits, it refuses to continue without counting an attempt and the
  queue explains how to finish by hand. A stopped session keeps the unsent follow-up even if its parent link is
  unreadable. Quota statistics no longer match a broken link to an unrelated job. After a malformed link,
  cost and token totals keep the recorded subtotal and mark the missing history as unknown (#1179).

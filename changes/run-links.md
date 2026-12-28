- Long chains of resumes and review rounds now share a single history walk when computing work statistics or ordering
  queue entries. A malformed resume link no longer interrupts either reader. Statistics list the affected record as
  unreadable and leave the incomplete chain out of the rates (#2169, #1179).
- Reviews, undo snapshot lookups and queue fix rounds stop at a malformed `resumed_from` link. Reviewers get a
  warning if this prevents them from seeing the original task. An unreadable link in a running job
  blocks undo until it is safe. Quota statistics no longer match a broken link to an unrelated job (#1179).

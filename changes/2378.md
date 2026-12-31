- When the record of an earlier run is damaged or its link leads nowhere, going on with the job now stops for a person
  where it used to go on as if nothing had been said: `ccx resume`, `ccx run --after`, the queue and the alarm start
  nothing if what was said of the job (who takes no part, who reviews) cannot be checked. With sound records nothing
  changes. The absence of such limits is noted in each run, so a parent that is deleted later stops nothing (#1179).
- A piece of the queue whose fix round has lost its link is not tried again by itself: a person looks at it and marks it
  done, or gives it one more try with `--retry`. It keeps its files to itself while its answer or a partial result is
  open, and its words that were not sent yet (#1179).
- Costs before a damaged link still count toward the cap, and the total is marked unknown (#1179).
- Going on with a write after a damaged link first looks for another writer in the folder and then holds the folder.
  Reviews say which part of the history they could not see, and undo names the run where the trail ends (#1179).
- A piece whose start was refused before its run was written down (no key, say) goes on from the run before it. The limits
  of that run used to be lost there (#1179).
- Long chains of resumes and review rounds are walked once for the statistics and the order of the queue. A malformed link
  no longer stops either; the statistics list that run as unreadable and leave it out of the rates (#2169, #1179).

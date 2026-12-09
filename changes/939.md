- fix(review): when the task is longer than 2000 characters, the review brief now says it was cut (its full length and
  what to do about the missing rest), the same way it already does for a cut diff. Before, the reviewer could not tell
  that later requirements existed and could answer `REVIEW: pass` on the part it saw. The 2000 limit is unchanged and a
  task that fits gives a byte-identical brief. Applies to `ccx run`'s review, `ccx way` acceptance and the focus
  re-review (#933).

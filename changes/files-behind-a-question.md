### Fixed
- A question about work that changes files, which then waits for an answer or runs out of quota: the page no longer says
  "Got it" for a button that takes the files, also when you had accepted them in their copy before you asked. It says what the button takes, shows what the review found, and the verdict goes to
  the work, not to the question. Accepting the files also drops the question; a word on the question alone (`ccx verify`) takes nothing.
- Runs recorded by an earlier ccx that went on after somebody had edited or committed: problems which a review had found
  before that are looked up in the runs before (in memory; no record is rewritten), so `ccx q accept`, the receipt and the
  pages hold them back as they do for new runs, and ccx does not call such work "probably right" by itself. When those
  records are gone, the work counts as reviewed in part only.
- A run whose own review is still owed (`[review] late`) and that goes on from work with open problems is not accepted by
  `ccx q accept` without your word.
- The reviewer is told what was asked when another AI took the job over (`--after`) and somebody edited before that, and the
  late review of a fix round is told what was asked when the work went on.
- In a folder that is not in git the plan no longer promises a review: nobody could see what changed. New word `no_git` for
  `why_review`.
- The chat page said "Checked" for work that another AI had reviewed and no test had run on. It now says "Reviewed", and says apart from
  that whether tests ran and passed; "No tests were run" when none did. With `[check] sensitivity = "reach"` it also says whether they
  cover the change. In the trial interface the word `checked` of `proof` is now `reviewed`, and a job has `reached`.

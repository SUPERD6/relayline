- `ccx q run`: a piece that goes on in its conversation keeps it when its start fails before its run was written down,
  so before an AI was asked (a lock held too long, a file that cannot be read for a moment). It still counts as a try;
  before, the piece was done again from the start. Only for the first failure of a piece: after that it begins anew,
  as it does with a `queue_failure_limit` below 3 (#2145).
- `ccx q run --retry`: a piece that had been given up and whose new start fails at once is given up again; before, it
  stayed `doing` with nobody at work on it (#2146).
- `ccx q run`: a piece that is not started because somebody else is doing the same task right now says what to do:
  wait for that run, then give the same command again. Before, it named `ccx run --again`, which leaves the piece
  open.
- `ccx q run`: a list no longer comes to a stop when a piece is split while two later ones name the same file or port
  and one of them waits for it. The parts stand in line where the piece stood, and no piece stands before what it
  waits for.
- `ccx q run`: `src/a.py` in one piece and the full path of the same file in another are one file: the two wait for
  each other.
- `ccx q run` without a yes: pieces that change files and have to share the project folder take turns, as those of an
  approved list and of `ccx batch` do. They wrote in it at the same time.
- The same work given twice is done once: `ccx q add` of a piece that asks for the same, word for word, as one that is
  still to be done names that one and adds nothing, and so does a plan (`ccx batch`: `done_once`); two parts of a piece
  that an AI splits are one part then. `ccx q add --again`, or `"again": true` in the plan, has it done again.
- `ccx task resume` sees a run of that step at work also while ccx prepares it (its copy of the project, its files),
  before its AI starts. In those seconds it started a second AI on the same step. The other way round too: `ccx run` and
  a `ccx batch` task for a step that `ccx task resume` is doing start nothing, unless with `--again` (`"again": true`),
  nor does `ccx resume` or `ccx run --after` of a run of that step.
- `ccx q run`: an AI is called for one piece at most three times (`defaults.queue_failure_limit`), and not again after
  the same error twice running, with a yes to the list or without. Without one, a run that went on with a stronger model
  counted once, so a piece could call six. Rounds that had ended when ccx was killed were forgotten; now they count, and
  the check that was cut off is run before anyone is called again. A run no longer goes on with a stronger model, or
  one of another company, when that would be one too many or its check fails as it did the last time.

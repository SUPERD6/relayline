- `ccx q nod`: a piece that asks something only you know goes to you at once. Before, a stronger model was first told to finish
  it, and could guess. Without that yes a stronger model is still asked, and now it is told the question.
- `ccx q nod`: pieces that change files and have to share the project folder take turns. Before, they ran side by side, and a
  half-written one could fail the check of the one beside it. For the same reason nobody changes files there beside a piece
  that only reads and has a check.
- `ccx q run` started again after only its own process had ended (its window was closed, say) no longer starts a second AI
  beside the one that is still at work on that piece: it stays as it is, with what to do, and that is no failed try. Another
  one gets a copy of its own where the project is clean; where it is not, it waits under a yes, and without one it shares
  the folder as before, which `shared_folder` says.
- A usage limit, a missing login or a lost network is no failed try of a queue piece, also without `ccx q nod`: it goes on in
  the same conversation and folder with the same tool, after the pieces that met no limit. A try that starts in a new copy
  is told where the earlier one left its work.
- Why a queue piece failed is what went wrong: the finding of a review, also after its last fix, and for unittest, go, cargo
  and node the error itself, not the summary below it. Two errors count as the same only when all
  that is kept of the output (its last 800 characters) says the same, not just its last lines.
- The answer about a piece that failed for the last time names, in `try_again`, the command that tries it once more.

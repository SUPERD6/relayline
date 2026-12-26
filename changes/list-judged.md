- `ccx q nod`: a piece that asks something only you know goes to you at once. Before, a stronger model was first told to finish
  it, and could guess. Without that yes a stronger model is still asked, and now it is told the question.
- `ccx q nod`: pieces that change files and have to share the project folder take turns. Before, they ran side by side, and a
  half-written one could fail the check of the one beside it.
- `ccx q run` started again after only its own process had ended (its window was closed, say) no longer starts a second AI
  beside the one that is still at work: the piece stays as it is, with what to do, and that is no failed try.
- A usage limit, a missing login or a lost network is no failed try of a queue piece, also without `ccx q nod`: it goes on in
  the same conversation and folder. A try that starts in a new copy is told where the earlier one left its work.
- Why a queue piece failed is what went wrong: the finding of a review, also after its last fix, and for unittest, go, cargo
  and node the error itself, not the summary below it. Two errors count as the same only when the whole output does.
- The answer about a piece that failed for the last time names the command that tries it once more.

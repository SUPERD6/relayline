- fix: a turn that is cut off at its time limit no longer loses what it had read: board messages, project notes, changes
  of the shared document, notices of finished runs and the line on what the other tools did are marked as seen only once
  they are in the saved output. A cut costs a repeat at the next turn. What cannot be marked (a file
  that is locked or cannot be written) waits for a later turn, so no turn repeats it over and over; before, project notes
  and the line on the other tools were repeated then, and a board that could not be written took the whole turn with it.
  In a hook with a time limit a file that Windows refuses to replace is tried for half a second at most, not 3 s, and never past half of
  the time left, so several of them do not use up the limit. The log of a cut turn names board messages, project
  notes and the shared document one by one (#2018).

- fix: a turn that is cut off at its time limit no longer loses what it had read: board messages, project notes, changes
  of the shared document, notices of finished runs and the line on what the other tools did are marked as seen only once
  they are in the saved output. A cut costs a repeat at the next turn. A message, note or change that cannot be marked waits
  for a later turn, as before, so no turn repeats it over and over (#2018).

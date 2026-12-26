- When a file is saved at the very moment that undo, bring back or an accept on the chat page changes it, what was saved stays: the call stops, puts the
  rest back and names the file. ccx moves what it replaces away first and looks at it then. A call that was killed at that very step is finished or put
  back by the next one. Not covered: a tracked file that `ccx undo` has git itself put back, a new file of the run that is moved aside (what was saved
  goes along to `.ccx/undo`), and an editor that goes on writing in the file it has open after that last look.

- `ccx verify RUN --dismiss` (the button that says a change is not wanted) also stops a merge that is under way, when the run had been judged right before; a change put aside is
  never merged automatically, and `ccx q accept` leaves out one that is put aside while it works. Accepting it afterwards puts it in after all, as before.

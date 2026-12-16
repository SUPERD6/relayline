- Fix: a queue piece whose run was said to be wrong (`ccx verify <run> --ok 0`) no longer releases what builds on it.
  The item stayed `done`, so `ccx q run` started the next pieces from a wrong result, and `ccx q accept` landed a piece
  that depended on one rejected in the project folder. Now those pieces are not started or accepted (directly or
  further down, and pieces naming the same files), and `ccx q ls` shows the piece as `rejected` with what to do:
  `ccx resume <run>`, or `ccx verify <run> --ok 1`. The newest run of the piece decides: after a `ccx resume` outside
  the queue, a redo that passed lifts the old rejection (also in `q accept`, which then goes by the redo's own check,
  review or verdict), and `ccx q done` records your verdict on that run. ccx's own "probably wrong" changes nothing,
  and a queue with no rejection behaves as before (#1224).

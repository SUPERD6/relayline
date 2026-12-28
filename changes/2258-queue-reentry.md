- Experimental `ccx q run` and `ccx q resume` check the original checkout and branch before continuing a piece,
  including a stopped piece named with `--retry`. A branch switch during a queue run also stops automatic checks
  and commits. Manual `ccx resume` still reports an intentional branch switch. Deleting an automatic copy allows
  a fresh start as before, subject to the spending cap. Moving or replacing a checkout does not.
  When recovery cannot verify a live run, the queue marks its cost incomplete until it can settle the run once.
  Tested with local Git and fake agents (#2258).

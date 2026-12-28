- Experimental `ccx q run` and `ccx q resume` check the original checkout and branch before continuing a piece,
  including a stopped piece named with `--retry`. A branch switch during a queue run also stops automatic checks
  and commits. Recovery compares the previous and latest receipts before committing. A piece interrupted
  before its session started keeps its original copy. Manual `ccx resume` still reports an intentional
  branch switch. Deleting an automatic copy allows
  a fresh start as before, subject to the spending cap, even if no session started. Recovery checks for a
  replacement, a Git move, a branch change and a manual rename in the same folder. A manual move outside
  that folder that leaves Git's registration unchanged can still look like a deletion.
  When recovery cannot verify a live run, the queue marks its cost incomplete until it can settle the run once.
  Tested with local Git and fake agents (#2258).

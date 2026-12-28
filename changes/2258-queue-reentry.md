- Experimental `ccx q run` and `ccx q resume` check the original checkout and branch before continuing a piece,
  including a stopped piece named with `--retry`. A branch switch during a queue run also stops automatic checks
  and commits. Recovery compares the previous and latest receipts before committing. A piece interrupted
  before its session started keeps its original copy. Manual `ccx resume` still reports an intentional
  branch switch. Deleting an automatic copy allows a fresh start as before, subject to the spending cap.
  Recovery checks for a replacement, a Git move, a branch change and a manual rename in the same folder. A manual move outside
  that folder that leaves Git's registration unchanged can still look like a deletion.
  Recovery separates the live dispatch from earlier attempts and waits for unreadable receipts,
  including review fixes, before settling its cost. Until then the total is marked incomplete.
  Tested with local Git and fake agents (#2258).

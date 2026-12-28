- Experimental `ccx q run` and `ccx q resume` check the original checkout and branch before continuing a piece,
  including a stopped piece named with `--retry`. A branch switch during a queue run also stops automatic checks
  and commits. Recovery compares the previous and latest receipts before committing. A piece interrupted
  before its session started keeps its original copy. Manual `ccx resume` still reports an intentional
  branch switch. Deleting an automatic copy allows a fresh start as before, subject to the spending cap.
  Recovery checks for a replacement, a Git move, a branch change and a manual rename in the same folder. A manual move outside
  that folder that leaves Git's registration unchanged can still look like a deletion.
  Recovery separates the live dispatch from earlier attempts. A review fix cannot stand in for
  the original run. The total stays incomplete until both known receipts are available, even if
  they disappear in turn. Unrelated unreadable files no longer delay recovery once the fix receipt
  is found or the original run records why no fix could start, including a spending cap or model allowlist.
  If a late fix ran but attaching its receipt failed,
  recovery waits for the unreadable receipt and counts the two runs once. Older late reviews without
  a clear refusal can still wait for missing receipts. If a worker returned a stale answer, the queue recovers
  the cost and session from its own run record without accepting the answer or committing the work.
  A branch switch as a fix starts leaves the original copy for the lead, even if the queue
  cannot save that refusal in the original run's receipt. The queue reports that write error.
  Tested with local Git and fake agents (#2258).

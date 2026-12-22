- A plan (`ccx q add --plan`) and the parts of a split piece are written to the queue in one step (#1639). Before, they
  went in one at a time: when Windows refused a write half way, the first pieces were in, and a second try added them
  again. After an error none of them is in the queue.
- A run that finished is no longer counted as a failure of its piece when the queue file or its lock is out of reach at
  that moment (#1632). The next `ccx q run` did the finished work again. Now the piece stays `doing` with its run, no
  failure is counted, and `ccx q resume` takes the finished result over; when it cannot read that run's record it leaves
  the piece as it is. A piece that could not be marked as started has not failed either.
- `ccx q run` no longer deletes the lock of another live `ccx q run` because it could not read it (#1633): two runs could
  then hand out the same piece. A lock that stays unreadable for a second means "not known": nothing is started, the lock
  stays, and the message says which file is held. The same for a lock its owner has just made and not filled in yet.

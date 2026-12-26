- Before a job goes on with another vendor's agent after a limit or a sudden stop, ccx looks at what the first one left
  running (up to 5 seconds, so that it can end by itself). After a quota stop, or with a model at capacity, the job goes on as before, but the next agent is
  told what still runs, and the record (`left_running` of that attempt) and the receipt name it. After a sudden stop,
  where nobody goes on while such a program runs, one in a session of its own now counts too (Linux, macOS). ccx ends
  none of them. Tried with fake CLIs only (#2064).

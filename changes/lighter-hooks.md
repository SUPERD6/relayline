- Every message you send costs less time in ccx's own hook. It no longer loads what only `ccx say --now` needs (the check
  for `ccx stop`, with the queue's rules behind it), it finds the project with one git process instead of two, and in a
  sub-agent's conversation, where it has nothing to show, it stops before loading anything else (#1379).

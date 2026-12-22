- A work queue file that is there but cannot be read for a moment (Windows, another program has it open) no longer counts
  as an empty queue (#1580). `ccx q add` then gave the new piece an id that was already in use, and the earlier piece was
  lost. ccx now asks again for up to 3 seconds; if the file stays unreadable, the command says so, exits with an error and
  writes nothing. The session-start line says that the queue cannot be read instead of saying nothing.

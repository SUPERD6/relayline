- When an agent's program ends midway and nobody takes over (Codex, as shipped), the failed receipt gives in `next`
  the whole `ccx run --carry-on ...` command that lets another agent go on from there, and says in `hint` what to
  make sure of first (#1853). The check, caps and reviewer asked for go with it (the caps count anew); one that no
  shell reads alike, or that holds a secret, is named to give again. Where there is no command, `hint` says why: nobody
  can take it, no conversation to read, a piece of the queue (`ccx q run` starts it again), a run told to stay with
  its agent.
  `defaults.crash_fallback` is as it was. Tried with fake CLIs only.

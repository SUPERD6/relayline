- A queue whose whole list you said yes to (`ccx q nod`) also goes on by itself once somebody is there: when a conversation
  begins (through ccx's start hook), and while ccx's page (`ccx ui`) is open. So it goes on after a usage limit or a restart on
  Linux and macOS too, and on Windows where the Task Scheduler refused the alarm; `ccx q ls` says which. New value of the switch:
  `ccx config set run.go_on lists` does this for queues only and leaves single runs alone; `true` is both, `false` (as shipped)
  is none. Whoever has `true` on Linux or macOS, where it did nothing until now, gets it for queues. Caps, permissions and the
  checks before a start are the ones the alarm goes by. Tried with fake CLIs only; not after a real restart (Refs #2354).

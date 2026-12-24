- Experimental, off as shipped, Windows: with `run.go_on`, a queue whose whole list you said yes to (`ccx q nod`) goes on by itself too, after a usage
  limit, a restart or a power cut; `ccx q ls` says when, `ccx q nod --off` ends it ([docs/go-on.md](docs/go-on.md)).
- `ccx q run` no longer takes a queue for busy because another program got the process number of a `q run` that is gone, after a restart say.

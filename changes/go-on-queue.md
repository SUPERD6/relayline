- Experimental, off as shipped, Windows: with `run.go_on`, a queue whose whole list you said yes to (`ccx q nod`) goes on by itself too, after a usage
  limit, a restart or a power cut; `ccx q ls` says when, `ccx q nod --off` ends it ([docs/go-on.md](docs/go-on.md)).
- `ccx q run` no longer takes a queue for busy because another program got the process number of a `q run` that is gone, after a restart say.
- `ccx q run`: when the list got further and then met a usage limit, `list.next` is `at` with the time to try again, no longer `now` (not with
  `--once`, which leaves work it did not come to).

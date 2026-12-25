- Experimental, off as shipped, Windows: with `run.go_on`, a queue whose whole list you said yes to (`ccx q nod`) goes on by itself too, after a usage
  limit, a restart or a power cut; `ccx q ls` says when, `ccx q nod --off` ends it ([docs/go-on.md](docs/go-on.md)).
- `ccx q run` no longer takes a queue for busy because another program got the process number of a `q run` that is gone, after a restart say.
- `ccx q run`: when the list got further and then met a usage limit, `list.next` is `at` with the time to try again, no longer `now` (not with
  `--once`, which leaves work it did not come to).
- With `run.go_on`: work whose plan is nearly used up waits for the plan's reset instead of giving up. With nobody there nothing is spent beyond a
  plan, also where `quota.paid_overflow` allows it (first point of #1981).
- A stop of a project, or of everything, through the page or `ccx api` also calls off the queues there that wait to go on by themselves.

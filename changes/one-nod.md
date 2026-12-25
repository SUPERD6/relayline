- `ccx q nod` (experimental): one yes to every open piece of a queue. `ccx q run` then goes on with them until each is
  done or cannot be, also after a restart. A failed piece is tried again with a note of what was tried, at most
  `defaults.queue_failure_limit` times and not after the same error twice running; a part that is done goes on with
  the rest; a usage limit counts as no try. A piece that lacks something only the person knows asks, the others go on,
  and after `ccx q decide` it goes on in the same conversation. `ccx q run` says in `list` when to run it again:
  tomorrow, when a tool billed per token has no money left today. `--off` ends it. It covers the pieces as they were
  then: one added later, changed or taken over since asks anew, and so does a part that changes files of a piece that
  only reads. Landing in the main branch, a higher cap, deleting, and changing files in a project at L0 are no part of
  it. Without `ccx q nod` a queue goes on, stops and asks as before.
- Every queue piece keeps what each failed try came to (`tries`), and the brief of the next try tells it.
- A yes to a list is no review: with `[review] late` on, a piece that nobody could review yet stays `unverified`, what
  waits on it does not start, and the list goes on once the later review has passed. Problems found by such a review
  are left to you, with no fix begun, once the list was stopped or its budget or the piece's is used up.
- The page and `ccx api` beside a list: a question of one of its pieces is asked once, and a piece that its list will
  take up again (one that failed and is to be tried again, with or without a yes; one that was cut off under a yes) is
  gone on with there only: the job says with which command.
  "Stop" there also ends what `run.go_on` would have taken up later, and stopping a project stops a list that is
  between two pieces.

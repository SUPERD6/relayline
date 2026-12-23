- With a queue budget (`ccx q budget USD`), a piece is not started when what is left is less than such a piece usually
  costs in this queue (the median of those of its mode it has run, and no more than its own `--budget` leaves it). The
  queue ends with `stopped: "budget reached"`, `left_usd`, `next_usd` and an `ask`. Before, the last piece started
  as long as anything was left, and money for 1.5 pieces bought 2. A grant for a batch none of whose ready pieces fits
  is not drafted.

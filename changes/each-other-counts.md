- `ccx q nod` with `review.late` on: a piece that two companies wrote one after the other, with no third one to review it, counts as
  reviewed under your yes to the list once each part passed with a company that did not write it (a fix after such a review too) and
  the piece's check passed. It is done, the next piece goes on from it and `ccx q accept --all-ready` takes it; before, the list
  stopped there. No third company has seen the whole then: `ccx q ls` and the answer of `ccx q accept` (`reviewed`) say so, also in
  a list without a yes. Without a yes, with `--gate`, where the record does not say who reviewed which part, or where an earlier run
  of the piece left changes that nobody reviewed, it waits for you as before.

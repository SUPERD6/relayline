- Going on with a job in another company's agent (`ccx run --after`) after a question was asked about it: the hand-over now says how far the work itself is,
  not how the question ended, and keeps the questions the work left open. The same for what a piece of a queue hears of the pieces before it.
  Work whose review found problems, or that changed nothing, is not handed over as done. A question asked with `ccx resume`, which may change files but changed none, does not finish what
  the work said it left undone, and does not make work that is done undone. The same after work that was cut off (a quota, a kill), and when the later run alone was undone.

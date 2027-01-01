- Inside only: `review.review_run`, which decides whether a change is reviewed, by whom, and writes down what came of it, was one
  function of 345 lines. Its steps (why a review is due, a clean run that needs none, the cap, a reviewer of the same company,
  the second look at a fix, findings without a repro) are functions of their own now, and a reviewer is asked in one place
  instead of two. Who reviews, what they are told and what is recorded is the same.

- Inside only: what `ccx run` does before and after the run itself was one function of 418 lines. It is 216 now, and
  its parts are functions of 5 to 29 lines beside it in `ccx/commands/delegation.py` (the branch it starts from, the
  look at the brief, who does it, the yes it was given, the run, the answer). The two places that detach a run made the
  same call, word for word: it is one function now. What `ccx run` prints, refuses and exits with is the same.
